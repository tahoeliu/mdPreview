"""Isolated AppKit split-view outline sidebar for a pywebview WKWebView window."""
import json
import logging

import AppKit as AK
from Foundation import NSIndexSet, NSInsetRect, NSMakePoint, NSMakeRect, NSMakeSize, NSObject, NSThread
from PyObjCTools import AppHelper
import objc

from mdpreview_core import native_motion

DEFAULT_SIDEBAR_WIDTH, MIN_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH = 204.0, 168.0, 280.0
MIN_CONTENT_WIDTH, ROW_HEIGHT, TOP_PADDING, FOOTER_HEIGHT, MAX_TEXT_LEN = 360.0, 28.0, 12.0, 34.0, 512
SECTION_HEADER_HEIGHT = 22.0
_SIDEBAR_WIDTH_KEY = 'MDPreviewSidebarWidth'


def _load_saved_sidebar_width(default=DEFAULT_SIDEBAR_WIDTH):
    try:
        ud_cls = __import__('Foundation', fromlist=['NSUserDefaults']).NSUserDefaults
        val = float(ud_cls.standardUserDefaults().doubleForKey_(_SIDEBAR_WIDTH_KEY))
        if MIN_SIDEBAR_WIDTH <= val <= MAX_SIDEBAR_WIDTH:
            return val
    except Exception:
        pass
    return float(default)


def _save_sidebar_width(width):
    try:
        ud_cls = __import__('Foundation', fromlist=['NSUserDefaults']).NSUserDefaults
        clamped = max(MIN_SIDEBAR_WIDTH, min(MAX_SIDEBAR_WIDTH, float(width)))
        ud_cls.standardUserDefaults().setDouble_forKey_(clamped, _SIDEBAR_WIDTH_KEY)
    except Exception:
        pass
MAX_ID_LEN, MAX_HEADINGS = 4096, 5000
_KEY_ACTIVATE, _KEY_ESCAPE = (36, 49, 76), 53
_BLOCKING_MODAL_SELECTOR = '.modal-overlay.visible, .image-lightbox.visible, .goto-overlay:not([hidden])'


def _set(obj, **kw):
    for method, value in kw.items():
        getattr(obj, method)(value)
    return obj


def _rgb(hx, alpha=1.0):
    return AK.NSColor.colorWithSRGBRed_green_blue_alpha_(
        ((hx >> 16) & 255) / 255.0, ((hx >> 8) & 255) / 255.0, (hx & 255) / 255.0, alpha)


def _make_palette():
    factory, dark = getattr(AK.NSColor, 'colorWithName_dynamicProvider_', None), 'NSAppearanceNameDarkAqua'

    def dyn(lh, dh, la=1.0, da=1.0):
        return (factory(None, lambda ap: _rgb(dh, da) if ap.bestMatchFromAppearancesWithNames_(
            [dark, 'NSAppearanceNameAqua']) == dark else _rgb(lh, la)) if callable(factory) else _rgb(lh, la))

    return {'sidebar': dyn(0xFFFFFF, 0x1E1E1F), 'source_canvas': dyn(0xF7F8FA, 0x191A1D),
            'ink_primary': dyn(0x1D1D1F, 0xF0F0F2),
            'ink_secondary': dyn(0x55555B, 0xB6B6BF), 'ink_tertiary': dyn(0x6E6E73, 0xA1A1AC),
            'footer_muted': dyn(0x000000, 0xFFFFFF, 0.36, 0.40),
            'section_title': dyn(0x000000, 0xFFFFFF, 0.40, 0.44),
            'accent': dyn(0x0066D6, 0x4DA2FF),
            'selection': dyn(0x191919, 0xFFFFFF, 0.045, 0.075)}


def _sanitize_state(state):
    if not isinstance(state, dict):
        return None
    safe = {}
    if isinstance(state.get('headings'), (list, tuple)):
        entries = [(x['id'], ' '.join(str(x.get('text') or '').split())[:MAX_TEXT_LEN],
                    max(1, min(6, x.get('level', 1))) if type(x.get('level', 1)) is int else 1)
                   for x in state['headings'][:MAX_HEADINGS]
                   if isinstance(x, dict) and isinstance(x.get('id'), str) and 0 < len(x['id']) <= MAX_ID_LEN]
        depth = {lvl: idx for idx, lvl in enumerate(sorted({lvl for _, _, lvl in entries}))}
        safe['headings'] = [(hid, text, lvl, depth[lvl]) for hid, text, lvl in entries]
    if 'activeId' in state and (isinstance(state['activeId'], str) or state['activeId'] is None):
        aid = state['activeId']
        safe['activeId'] = aid if (aid is None or len(aid) <= MAX_ID_LEN) else None
    if type(state.get('sidebar')) is bool:
        safe['sidebar'] = state['sidebar']
    if type(state.get('modalOpen')) is bool:
        safe['modalOpen'] = state['modalOpen']
    if isinstance(state.get('footerText'), str):
        safe['footerText'] = ' '.join(state['footerText'].split())[:MAX_TEXT_LEN]
    cm = state.get('countMenu')
    if isinstance(cm, dict):
        mode = cm.get('mode') if cm.get('mode') in ('words', 'chars', 'charsWithSpaces', 'tokens') else 'words'
        safe['countMenu'] = {
            'mode': mode,
            'words': max(0, int(cm['words'])) if type(cm.get('words')) is int else 0,
            'chars': max(0, int(cm['chars'])) if type(cm.get('chars')) is int else 0,
            'charsWithSpaces': max(0, int(cm['charsWithSpaces'])) if type(cm.get('charsWithSpaces')) is int else 0,
            'tokens': max(0, int(cm['tokens'])) if type(cm.get('tokens')) is int else 0,
            'hidden': bool(cm.get('hidden')),
        }
    return safe


def _build_jump_js(heading_id):
    return (f"((id)=>{{if(document.querySelector({json.dumps(_BLOCKING_MODAL_SELECTOR)}))return;"
            "if(typeof scrollToHash==='function'){scrollToHash('#'+encodeURIComponent(id));return;}"
            f"if(typeof scrollToTocTarget==='function')scrollToTocTarget(id,true);}})({json.dumps(heading_id)})")


def _build_sidebar_sync_js(visible):
    return ("(()=>{if(typeof toggleToc!=='function')return;const t=document.getElementById('tocSidebar');"
            f"if(!!(t&&!t.classList.contains('hidden'))!=={'true' if visible else 'false'})toggleToc();}})()")


def _build_ready_js(width, expanded_width=None):
    w = round(float(width), 2)
    ew = round(float(expanded_width if expanded_width is not None else width), 2)
    return (f"(()=>{{window.__nativeOutlineAvailable=true;window.__nativeOutlineWidth={w};"
            f"window.__nativeOutlineExpandedWidth={ew};"
            f"if(typeof window.__nativeOutlineActivate==='function')window.__nativeOutlineActivate({w});"
            f"else window.dispatchEvent(new CustomEvent('native-outline-ready',{{detail:{{width:{w}}}}}));}})()")


def _build_width_js(width, expanded_width=None):
    w = round(float(width), 2)
    ew_js = ''
    if expanded_width is not None and float(expanded_width) > 0:
        ew = round(float(expanded_width), 2)
        ew_js = f'window.__nativeOutlineExpandedWidth={ew};'
    return (f"(()=>{{window.__nativeOutlineWidth={w};{ew_js}"
            f"if(typeof window.__nativeOutlineSetWidth==='function')window.__nativeOutlineSetWidth({w});}})()")


def _build_footer_click_js():
    return (f"(()=>{{if(document.querySelector({json.dumps(_BLOCKING_MODAL_SELECTOR)}))return;"
            "if(typeof window.__nativeOutlineToggleCountMenu==='function')window.__nativeOutlineToggleCountMenu();})()")


def _style_label(label, palette, level, depth, selected):
    if selected:
        color = palette.get('accent', palette['ink_primary'])
        weight = AK.NSFontWeightSemibold if level == 1 else AK.NSFontWeightMedium
    else:
        deep = level > 2 or depth >= 2
        color = palette['ink_secondary'] if deep or depth > 0 else palette['ink_primary']
        weight = AK.NSFontWeightMedium if level == 1 else AK.NSFontWeightRegular
    size = 12.5 if depth >= 2 else 13.0
    _set(label, setTextColor_=color, setFont_=AK.NSFont.systemFontOfSize_weight_(size, weight))


class _OutlineItem(NSObject):
    pass


class _OutlineCell(AK.NSTableCellView):
    pass


class _SidebarSurface(AK.NSView):
    def drawRect_(self, dirty_rect):
        fill = getattr(self, '_fill', None)
        if fill is not None:
            fill.setFill()
            AK.NSRectFill(self.bounds())
    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _OutlineContainerView(AK.NSView):
    """Stationary full-width WKWebView container with a GPU-composited sliding overlay sidebar."""
    def dividerThickness(self):
        return 0.0

    def isSubviewCollapsed_(self, view):
        return bool(view is None or view.isHidden())

    def adjustSubviews(self):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._layout_container()

    def setPosition_ofDividerAtIndex_(self, pos, idx):
        ctrl = getattr(self, '_controller', None)
        if ctrl is None:
            return
        ctrl._sidebar_width = max(MIN_SIDEBAR_WIDTH, min(MAX_SIDEBAR_WIDTH, float(pos)))
        ctrl._layout_container()
        ctrl._report_width_if_changed()

    def setDelegate_(self, delegate):
        self._controller = delegate

    def setVertical_(self, flag):
        pass

    def setDividerStyle_(self, style):
        pass

    def resizeSubviewsWithOldSize_(self, old_size):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._on_container_resize()


class _SidebarResizeHandle(AK.NSView):
    """Invisible 6pt right-edge drag handle for resizing the overlay sidebar smoothly."""
    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'resizeLeftRightCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.resizeLeftRightCursor())

    def mouseDown_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is None or ctrl._modal_open:
            return
        self._drag_start_x = float(event.locationInWindow().x)
        self._drag_start_w = float(ctrl.sidebar.frame().size.width)

    def mouseDragged_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is None or ctrl._modal_open or not hasattr(self, '_drag_start_x'):
            return
        dx = float(event.locationInWindow().x) - self._drag_start_x
        total_w = float(ctrl.split_view.bounds().size.width) if ctrl.split_view is not None else 0.0
        max_w = MAX_SIDEBAR_WIDTH if total_w <= 0.0 else min(MAX_SIDEBAR_WIDTH, max(MIN_SIDEBAR_WIDTH, total_w - MIN_CONTENT_WIDTH))
        new_w = max(MIN_SIDEBAR_WIDTH, min(max_w, self._drag_start_w + dx))
        ctrl._sidebar_width = new_w
        ctrl._layout_container()
        ctrl._report_width_if_changed()

    def mouseUp_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None and hasattr(self, '_drag_start_x'):
            _save_sidebar_width(ctrl._sidebar_width)
        if hasattr(self, '_drag_start_x'):
            del self._drag_start_x
        if hasattr(self, '_drag_start_w'):
            del self._drag_start_w


class _RightFadeOverlay(AK.NSView):
    def hitTest_(self, point):
        return None
    def drawRect_(self, dirty_rect):
        palette = getattr(self, '_palette', None)
        if palette is None:
            return
        base = palette['source_canvas'] if getattr(self, '_source_mode', False) else palette['sidebar']
        grad_cls = getattr(AK, 'NSGradient', None)
        if grad_cls is None or not hasattr(grad_cls, 'alloc'):
            return
        clear = base.colorWithAlphaComponent_(0.0) if hasattr(base, 'colorWithAlphaComponent_') else AK.NSColor.clearColor()
        grad = grad_cls.alloc().initWithStartingColor_endingColor_(clear, base)
        if grad is not None:
            grad.drawInRect_angle_(self.bounds(), 0.0)
    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _OutlineRowView(AK.NSTableRowView):
    def interiorBackgroundStyle(self):
        return AK.NSBackgroundStyleNormal
    def drawBackgroundInRect_(self, dirty_rect):
        return None
    def drawSelectionInRect_(self, dirty_rect):
        return None
    def setSelected_(self, selected):
        objc.super(_OutlineRowView, self).setSelected_(selected)
        palette = getattr(self, '_palette', None)
        for view in (self.subviews() or ()) if palette else ():
            if hasattr(view, '_outline_level') and (label := view.textField() if hasattr(view, 'textField') else None) is not None:
                _style_label(label, palette, view._outline_level, view._outline_depth, bool(selected))


class _OutlineView(AK.NSOutlineView):
    def acceptsFirstResponder(self):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None and ctrl._modal_open:
            return False
        return objc.super(_OutlineView, self).acceptsFirstResponder()
    def becomeFirstResponder(self):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None and ctrl._modal_open:
            return False
        return objc.super(_OutlineView, self).becomeFirstResponder()
    def mouseDown_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None and ctrl._modal_open:
            return
        if ctrl is not None:
            ctrl._jumped_on_selection = False
            ctrl._mouse_jumped = False
            ctrl._in_mouse_down = True
        try:
            objc.super(_OutlineView, self).mouseDown_(event)
        finally:
            if ctrl is not None:
                jumped = ctrl._mouse_jumped
                ctrl._in_mouse_down = False
                ctrl._mouse_jumped = False
                if jumped:
                    ctrl._restore_webview_focus()
    def keyDown_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None and ctrl._modal_open:
            return
        code = event.keyCode() if event is not None else -1
        if code in _KEY_ACTIVATE:
            if ctrl is not None and 0 <= (row := int(self.selectedRow())) < len(ctrl._items):
                ctrl._dispatch_jump(ctrl._items[row].heading_id)
            return
        if code == _KEY_ESCAPE and self.window() is not None and getattr(self, '_webview', None) is not None:
            self.window().makeFirstResponder_(self._webview)
            return
        objc.super(_OutlineView, self).keyDown_(event)


class MDPreviewOutlineController(NSObject):
    @objc.python_method
    def configure(self, browser, window=None, translate=lambda en, zh: en, default_width=DEFAULT_SIDEBAR_WIDTH,
                  initially_visible=False, on_jump=None, on_sidebar_change=None, on_footer_click=None, notify_web=False):
        self.browser, self.pywebview_window, self.translate = browser, window, translate
        initial_w = _load_saved_sidebar_width(default_width) if float(default_width) == DEFAULT_SIDEBAR_WIDTH else float(default_width)
        self._sidebar_width = max(MIN_SIDEBAR_WIDTH, min(MAX_SIDEBAR_WIDTH, initial_w))
        self._visible, self._on_jump, self._on_sidebar_change = bool(initially_visible), on_jump, on_sidebar_change
        self._on_footer_click, self._notify_web = on_footer_click, bool(notify_web)
        self._palette, self._items, self._signature, self._active_id, self._pending_state = None, [], None, None, {}
        self._footer_text, self._last_reported_width = '', None
        self._count_menu = None
        self._modal_open = False
        self._top_inset = TOP_PADDING
        self._top_panel_height = 0.0
        self._animating = False
        self._anim_token = 0
        self._inset_anim_token = 0
        self._syncing = self._jumped_on_selection = self._in_mouse_down = self._mouse_jumped = self.installed = False
        self.split_view = self.sidebar = self.outline = self.scroll_view = self.header_label = self.section_label = self.empty_label = self.footer_button = None
        self.fade_overlay = None
        self._resize_handle = None
        self.content_host = None
        return self
    @objc.python_method
    def right_pane_view(self):
        return self.content_host if self.content_host is not None else getattr(self.browser, 'webview', None)
    @objc.python_method
    def set_right_pane_host(self, host):
        if not self.installed or self.split_view is None or host is None:
            return False
        old = self.right_pane_view()
        if old is host and host.superview() is self.split_view:
            return True
        if old is not None and old is not host and old.superview() is self.split_view:
            old.removeFromSuperview()
        if host.superview() is not None and host.superview() is not self.split_view:
            host.removeFromSuperview()
        _set(host, setFrame_=self.split_view.bounds(), setAutoresizingMask_=AK.NSViewWidthSizable | AK.NSViewHeightSizable)
        if host.superview() is not self.split_view:
            if (self.sidebar is not None and self.sidebar.superview() is self.split_view
                    and hasattr(self.split_view, 'addSubview_positioned_relativeTo_')):
                self.split_view.addSubview_positioned_relativeTo_(
                    host, getattr(AK, 'NSWindowBelow', -1), self.sidebar)
            elif self.sidebar is not None and self.sidebar.superview() is self.split_view:
                self.split_view.addSubview_(host)
                self.sidebar.removeFromSuperview()
                self.split_view.addSubview_(self.sidebar)
            else:
                self.split_view.addSubview_(host)
        self.content_host = host
        self._layout_container()
        return True
    @objc.python_method
    def install_into_window(self):
        if self.installed:
            if self._notify_web:
                self.notify_web_ready()
            return True
        ns_window, webview = getattr(self.browser, 'window', None), getattr(self.browser, 'webview', None)
        if ns_window is None or webview is None:
            return False
        old_content, old_superview, old_frame = ns_window.contentView(), webview.superview(), webview.frame()
        old_mask = webview.autoresizingMask() if hasattr(webview, 'autoresizingMask') else None
        split = sidebar = outline = scroll = header = footer = None
        try:
            self._palette = _make_palette()
            rect = old_content.bounds() if old_content is not None else ns_window.contentLayoutRect()
            total_w, total_h = max(0.0, float(rect.size.width)), max(0.0, float(rect.size.height))
            full, sw = AK.NSViewWidthSizable | AK.NSViewHeightSizable, self._clamped_width(total_w)
            scroll_h = max(0.0, total_h - self._top_inset - FOOTER_HEIGHT)
            split = _set(_OutlineContainerView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, total_w, total_h)),
                         setAutoresizingMask_=full, setDelegate_=self)
            if hasattr(split, 'setClipsToBounds_'):
                split.setClipsToBounds_(True)
            sidebar = _set(_SidebarSurface.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, sw, total_h)),
                           setAutoresizingMask_=AK.NSViewHeightSizable, setAccessibilityLabel_=self.translate('Outline sidebar', '大纲侧栏'))
            if hasattr(sidebar, 'setClipsToBounds_'):
                sidebar.setClipsToBounds_(True)
            if hasattr(sidebar, 'setWantsLayer_'):
                sidebar.setWantsLayer_(True)
            sidebar._fill = self._palette['sidebar']
            scroll = _set(AK.NSScrollView.alloc().initWithFrame_(NSMakeRect(0.0, FOOTER_HEIGHT, sw, scroll_h)),
                          setDrawsBackground_=False, setHasVerticalScroller_=True, setAutohidesScrollers_=True,
                          setBorderType_=AK.NSNoBorder, setAutoresizingMask_=full)
            if hasattr(scroll, 'setAutomaticallyAdjustsContentInsets_'):
                scroll.setAutomaticallyAdjustsContentInsets_(False)
            if hasattr(scroll, 'setAllowedPocketEdges_'):
                scroll.setAllowedPocketEdges_(0)
            fade_w = 36.0
            fade = _set(_RightFadeOverlay.alloc().initWithFrame_(
                NSMakeRect(max(0.0, sw - fade_w), 0.0, fade_w, total_h)),
                setAutoresizingMask_=getattr(AK, 'NSViewMinXMargin', 1) | AK.NSViewHeightSizable)
            fade._palette = self._palette
            fade._source_mode = bool(getattr(self, '_source_mode', False))
            resize_handle = _set(_SidebarResizeHandle.alloc().initWithFrame_(
                NSMakeRect(max(0.0, sw - 6.0), 0.0, 6.0, total_h)),
                setAutoresizingMask_=getattr(AK, 'NSViewMinXMargin', 1) | AK.NSViewHeightSizable)
            resize_handle._controller = self
            col = _set(AK.NSTableColumn.alloc().initWithIdentifier_('heading'), setEditable_=False, setWidth_=sw,
                       setResizingMask_=AK.NSTableColumnAutoresizingMask)
            outline = _set(_OutlineView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, sw, scroll_h)),
                           addTableColumn_=col, setOutlineTableColumn_=col, setColumnAutoresizingStyle_=AK.NSTableViewLastColumnOnlyAutoresizingStyle, setHeaderView_=None, setRowHeight_=ROW_HEIGHT,
                           setBackgroundColor_=AK.NSColor.clearColor(), setAllowsEmptySelection_=True, setAllowsMultipleSelection_=False,
                           setIntercellSpacing_=NSMakeSize(0.0, 0.0), setIndentationPerLevel_=0.0, setDataSource_=self, setDelegate_=self,
                           setTarget_=self, setAction_='performOutlineClick:', setAccessibilityLabel_=self.translate('Document outline', '文档目录'))
            outline._controller, outline._webview = self, webview
            if hasattr(outline, 'setStyle_'):
                outline.setStyle_(4)
            scroll.setDocumentView_(outline)
            # AppKit defaults columns to 100pt. Fill the clip view, including after divider drags.
            outline.sizeLastColumnToFit()
            footer = _set(AK.NSButton.alloc().initWithFrame_(NSMakeRect(14.0, 6.0, max(20.0, sw - 22.0), 22.0)),
                          setBordered_=False, setTitle_='',
                          setFont_=AK.NSFont.systemFontOfSize_weight_(11.0, AK.NSFontWeightRegular),
                          setTarget_=self, setAction_='performFooterClick:', setHidden_=True,
                          setAutoresizingMask_=AK.NSViewWidthSizable | AK.NSViewMaxYMargin,
                          setAccessibilityLabel_=self.translate('Word count', '字数统计'))
            if hasattr(AK, 'NSTextAlignmentLeft') and hasattr(footer, 'setAlignment_'):
                footer.setAlignment_(AK.NSTextAlignmentLeft)
            if hasattr(footer, 'setContentTintColor_'):
                footer.setContentTintColor_(self._palette['footer_muted'])
            section_label = None
            if hasattr(AK, 'NSTextField') and hasattr(AK.NSTextField, 'labelWithString_'):
                sec_txt = self.translate('OUTLINE', '目录')
                section_label = AK.NSTextField.labelWithString_(sec_txt)
                if hasattr(section_label, 'setFont_'):
                    section_label.setFont_(AK.NSFont.systemFontOfSize_weight_(10.5, getattr(AK, 'NSFontWeightSemibold', 0.3)))
                if hasattr(section_label, 'setTextColor_'):
                    section_label.setTextColor_(self._palette['section_title'])
                if hasattr(section_label, 'setSelectable_'):
                    section_label.setSelectable_(False)
                if hasattr(section_label, 'setDrawsBackground_'):
                    section_label.setDrawsBackground_(False)
                if hasattr(section_label, 'setBordered_'):
                    section_label.setBordered_(False)
                if hasattr(section_label, 'setHidden_'):
                    section_label.setHidden_(True)
                if (sec_txt and all(ord(ch) < 128 for ch in sec_txt)
                        and hasattr(AK, 'NSAttributedString') and hasattr(AK, 'NSKernAttributeName')
                        and hasattr(section_label, 'setAttributedStringValue_')):
                    try:
                        attrs = {
                            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(10.5, getattr(AK, 'NSFontWeightSemibold', 0.3)),
                            AK.NSForegroundColorAttributeName: self._palette['section_title'],
                            AK.NSKernAttributeName: 0.6,
                        }
                        section_label.setAttributedStringValue_(AK.NSAttributedString.alloc().initWithString_attributes_(sec_txt, attrs))
                    except Exception:
                        pass
                sidebar.addSubview_(section_label)
            empty_label = None
            if hasattr(AK, 'NSTextField') and hasattr(AK.NSTextField, 'labelWithString_'):
                empty_label = AK.NSTextField.labelWithString_(self.translate('No headings yet', '暂无标题'))
                if hasattr(empty_label, 'setFont_'):
                    empty_label.setFont_(AK.NSFont.systemFontOfSize_weight_(12.5, getattr(AK, 'NSFontWeightRegular', 0.0)))
                if hasattr(empty_label, 'setTextColor_'):
                    empty_label.setTextColor_(self._palette['ink_tertiary'])
                if hasattr(empty_label, 'setSelectable_'):
                    empty_label.setSelectable_(False)
                if hasattr(empty_label, 'setDrawsBackground_'):
                    empty_label.setDrawsBackground_(False)
                if hasattr(empty_label, 'setBordered_'):
                    empty_label.setBordered_(False)
                if hasattr(empty_label, 'setHidden_'):
                    empty_label.setHidden_(bool(self._items))
                sidebar.addSubview_(empty_label)
            sidebar.addSubview_(scroll)
            sidebar.addSubview_(fade)
            sidebar.addSubview_(footer)
            sidebar.addSubview_(resize_handle)
            if webview.superview() is not None:
                webview.removeFromSuperview()
            # WKWebView ALWAYS occupies 100% of container bounds; sidebar slides smoothly on top.
            _set(webview, setFrame_=NSMakeRect(0.0, 0.0, total_w, total_h), setAutoresizingMask_=full)
            split.addSubview_(webview)
            split.addSubview_(sidebar)
            ns_window.setContentView_(split)
            self.split_view, self.sidebar, self.outline, self.scroll_view = split, sidebar, outline, scroll
            self.header_label, self.section_label, self.empty_label, self.footer_button, self.fade_overlay = None, section_label, empty_label, footer, fade
            self._resize_handle = resize_handle
            self.content_host = webview
            self.installed = True
            self._apply_modal_state()
            self._apply_sanitized({'sidebar': self._visible}, animate=False)
            if self._pending_state:
                pending, self._pending_state = self._pending_state, {}
                self._apply_sanitized(pending, animate=False)
            if self._notify_web:
                self.notify_web_ready()
            return True
        except Exception:
            logging.exception('native outline installation failed')
            self._teardown(ns_window, webview, split=split or self.split_view, outline=outline or self.outline,
                           footer=footer or self.footer_button, old_content=old_content, old_superview=old_superview,
                           old_frame=old_frame, old_mask=old_mask)
            return False
    @objc.python_method
    def notify_web_ready(self):
        if not self.installed or getattr(self.browser, 'webview', None) is None:
            return False
        w = round(self.sidebar_width(), 2)
        self._last_reported_width = w
        self.browser.webview.evaluateJavaScript_completionHandler_(_build_ready_js(w, self._clamped_width()), None)
        return True
    @objc.python_method
    def _set_web_animating(self, flag):
        if not self._notify_web or not self.installed:
            return
        wv = getattr(self.browser, 'webview', None)
        if wv is not None and hasattr(wv, 'evaluateJavaScript_completionHandler_'):
            wv.evaluateJavaScript_completionHandler_(
                f'window.__nativeOutlineAnimating={"true" if flag else "false"};', None)

    @objc.python_method
    def _report_width_if_changed(self):
        if (not self._notify_web or not self.installed or self._last_reported_width is None
                or getattr(self.browser, 'webview', None) is None):
            return
        w = round(self.sidebar_width(), 2)
        if w != self._last_reported_width:
            self._last_reported_width = w
            self.browser.webview.evaluateJavaScript_completionHandler_(_build_width_js(w, self._clamped_width()), None)
    @objc.python_method
    def _clear_refs(self):
        for owner in (self.pywebview_window, self.browser):
            if owner is not None and getattr(owner, '_native_outline', None) is self:
                delattr(owner, '_native_outline')
    @objc.python_method
    def _clamped_width(self, total_w=None):
        if total_w is None and self.split_view is not None:
            total_w = float(self.split_view.bounds().size.width)
        max_w = MAX_SIDEBAR_WIDTH if not total_w or total_w <= 0 else min(MAX_SIDEBAR_WIDTH, max(MIN_SIDEBAR_WIDTH, total_w - MIN_CONTENT_WIDTH))
        return max(MIN_SIDEBAR_WIDTH, min(max_w, self._sidebar_width))
    @objc.python_method
    def top_inset(self):
        return float(self._top_inset)

    @objc.python_method
    def _layout_scroll_for_insets(self, animate=False, duration=0.20):
        if not self.installed or self.sidebar is None:
            return
        b = self.sidebar.bounds()
        sw, total_h = float(b.size.width), float(b.size.height)
        show_section = self._top_panel_height > 0.0
        sec_h = SECTION_HEADER_HEIGHT if show_section else 0.0
        scroll_h = max(0.0, total_h - self._top_inset - self._top_panel_height - sec_h - FOOTER_HEIGHT)
        empty = getattr(self, 'empty_label', None)
        if empty is not None:
            if hasattr(empty, 'setFrame_'):
                empty.setFrame_(NSMakeRect(16.0, FOOTER_HEIGHT + max(0.0, scroll_h - 32.0), max(40.0, sw - 32.0), 18.0))
            if hasattr(empty, 'setHidden_'):
                empty.setHidden_(bool(self._items))
        scroll_frame = NSMakeRect(0.0, FOOTER_HEIGHT, sw, scroll_h)
        fade_w = 36.0
        fade_frame = NSMakeRect(max(0.0, sw - fade_w), 0.0, fade_w, total_h)
        sec_frame = NSMakeRect(14.0, total_h - self._top_inset - self._top_panel_height - 18.0, max(40.0, sw - 28.0), 15.0)
        self._inset_anim_token += 1
        token = self._inset_anim_token
        sec = getattr(self, 'section_label', None)
        if sec is not None and show_section:
            if hasattr(sec, 'setFrame_'):
                sec.setFrame_(sec_frame)
            if hasattr(sec, 'setHidden_'):
                sec.setHidden_(False)
            if not animate and hasattr(sec, 'setAlphaValue_'):
                sec.setAlphaValue_(1.0)
        elif sec is not None and not show_section and not animate:
            if hasattr(sec, 'setAlphaValue_'):
                sec.setAlphaValue_(0.0)
            if hasattr(sec, 'setHidden_'):
                sec.setHidden_(True)

        empty = getattr(self, 'empty_label', None)
        if empty is not None:
            if hasattr(empty, 'setFrame_'):
                empty.setFrame_(NSMakeRect(16.0, FOOTER_HEIGHT + max(0.0, scroll_h - 32.0), max(40.0, sw - 32.0), 18.0))
            if hasattr(empty, 'setHidden_'):
                empty.setHidden_(bool(self._items))
        def _run(use_anim):
            if self.scroll_view is not None:
                native_motion.anim(self.scroll_view, use_anim).setFrame_(scroll_frame)
            if self.fade_overlay is not None:
                native_motion.anim(self.fade_overlay, use_anim).setFrame_(fade_frame)
            if sec is not None and hasattr(sec, 'setAlphaValue_'):
                native_motion.anim(sec, use_anim).setAlphaValue_(1.0 if show_section else 0.0)

        def _done():
            if self._inset_anim_token != token or not self.installed:
                return
            if self.scroll_view is not None:
                self.scroll_view.setFrame_(scroll_frame)
            if self.fade_overlay is not None:
                self.fade_overlay.setFrame_(fade_frame)
            if sec is not None:
                if hasattr(sec, 'setFrame_'):
                    sec.setFrame_(sec_frame)
                if hasattr(sec, 'setAlphaValue_'):
                    sec.setAlphaValue_(1.0 if show_section else 0.0)
                if not show_section and hasattr(sec, 'setHidden_'):
                    sec.setHidden_(True)

        native_motion.animate(duration, _run, _done, allow_animate=bool(animate))

    @objc.python_method
    def set_source_mode(self, is_source):
        flag = bool(is_source)
        if getattr(self, '_source_mode', False) == flag:
            return
        self._source_mode = flag
        if self.fade_overlay is not None:
            self.fade_overlay._source_mode = flag
            if hasattr(self.fade_overlay, 'setNeedsDisplay_'):
                self.fade_overlay.setNeedsDisplay_(True)
        if self.sidebar is not None and hasattr(self.sidebar, 'setNeedsDisplay_'):
            self.sidebar.setNeedsDisplay_(True)

    @objc.python_method
    def set_top_panel_height(self, height, animate=False, duration=0.20):
        self._top_panel_height = max(0.0, float(height))
        self._layout_scroll_for_insets(animate=animate, duration=duration)

    @objc.python_method
    def set_top_inset(self, inset, animate=False, duration=0.20):
        self._top_inset = max(0.0, float(inset))
        self._layout_scroll_for_insets(animate=animate, duration=duration)
        fc = getattr(self.browser, '_native_find', None)
        if fc is not None and hasattr(fc, '_layout'):
            fc._layout()

    @objc.python_method
    def _sync_right_pane_children(self):
        pane = self.right_pane_view()
        wv = getattr(self.browser, 'webview', None)
        if pane is not None and wv is not None and wv is not pane and wv.superview() is pane:
            wv.setFrame_(pane.bounds())

    @objc.python_method
    def _layout_container(self):
        if not self.installed or self.split_view is None:
            return
        b = self.split_view.bounds()
        total_w = max(0.0, float(b.size.width))
        total_h = max(0.0, float(b.size.height))
        pane = self.right_pane_view()
        if pane is not None:
            pane.setFrame_(NSMakeRect(0.0, 0.0, total_w, total_h))
            self._sync_right_pane_children()
        if self.sidebar is None:
            return
        sw = self._clamped_width(total_w)
        sx = 0.0 if self._visible else -sw
        self.sidebar.setFrame_(NSMakeRect(sx, 0.0, sw, total_h))
        show_section = self._top_panel_height > 0.0
        sec_h = SECTION_HEADER_HEIGHT if show_section else 0.0
        sec = getattr(self, 'section_label', None)
        if sec is not None:
            if hasattr(sec, 'setFrame_'):
                sec.setFrame_(NSMakeRect(14.0, total_h - self._top_inset - self._top_panel_height - 18.0, max(40.0, sw - 28.0), 15.0))
            if hasattr(sec, 'setHidden_'):
                sec.setHidden_(not show_section)
            if hasattr(sec, 'setAlphaValue_'):
                sec.setAlphaValue_(1.0 if show_section else 0.0)
        scroll_h = max(0.0, total_h - self._top_inset - self._top_panel_height - sec_h - FOOTER_HEIGHT)
        empty = getattr(self, 'empty_label', None)
        if empty is not None:
            if hasattr(empty, 'setFrame_'):
                empty.setFrame_(NSMakeRect(16.0, FOOTER_HEIGHT + max(0.0, scroll_h - 32.0), max(40.0, sw - 32.0), 18.0))
            if hasattr(empty, 'setHidden_'):
                empty.setHidden_(bool(self._items))
        if self.scroll_view is not None:
            self.scroll_view.setFrame_(NSMakeRect(0.0, FOOTER_HEIGHT, sw, scroll_h))
        if self.fade_overlay is not None:
            self.fade_overlay.setFrame_(NSMakeRect(max(0.0, sw - 36.0), 0.0, 36.0, total_h))
        if self.footer_button is not None:
            self.footer_button.setFrame_(NSMakeRect(14.0, 6.0, max(20.0, sw - 22.0), 22.0))
        if self._resize_handle is not None:
            self._resize_handle.setFrame_(NSMakeRect(max(0.0, sw - 6.0), 0.0, 6.0, total_h))
        if self.outline is not None:
            self.outline.sizeLastColumnToFit()
        fc = getattr(self.browser, '_native_find', None)
        if fc is not None and getattr(fc, '_docked_outline', None) is self and hasattr(fc, '_layout'):
            fc._layout()

    @objc.python_method
    def _on_container_resize(self):
        if self._animating:
            self._anim_token += 1
            self._animating = False
        self._layout_container()
        if self.sidebar is not None:
            self.sidebar.setHidden_(not self._visible)
            if hasattr(self.sidebar, 'setAlphaValue_'):
                self.sidebar.setAlphaValue_(0.45 if self._modal_open else 1.0)

    @objc.python_method
    def _set_sidebar_visible(self, visible, animate=True):
        if self.split_view is None or self.sidebar is None:
            return
        visibility_changed = self.sidebar.isHidden() == visible or self._animating
        if not visible and not self.sidebar.isHidden() and not self._animating:
            if (w := float(self.sidebar.frame().size.width)) >= MIN_SIDEBAR_WIDTH:
                self._sidebar_width = min(MAX_SIDEBAR_WIDTH, w)
        bounds = self.split_view.bounds()
        total_w = max(0.0, float(bounds.size.width))
        total_h = max(0.0, float(bounds.size.height))
        sw = self._clamped_width(total_w)
        rest_alpha = 0.45 if self._modal_open else 1.0
        shown_frame = NSMakeRect(0.0, 0.0, sw, total_h)
        hidden_frame = NSMakeRect(-sw, 0.0, sw, total_h)

        # Ensure full-width stationary webview never moves or resizes.
        pane = self.right_pane_view()
        if pane is not None:
            pane.setFrame_(NSMakeRect(0.0, 0.0, total_w, total_h))
            self._sync_right_pane_children()

        ctx_cls = getattr(AK, 'NSAnimationContext', None)
        can_animate = (
            animate
            and visibility_changed
            and ctx_cls is not None
            and hasattr(ctx_cls, 'runAnimationGroup_completionHandler_')
            and hasattr(self.sidebar, 'animator')
        )
        if not can_animate:
            self._anim_token += 1
            self._animating = False
            self._visible = visible
            self._layout_container()
            self.sidebar.setFrame_(shown_frame)
            self.sidebar.setHidden_(not visible)
            if hasattr(self.sidebar, 'setAlphaValue_'):
                self.sidebar.setAlphaValue_(rest_alpha)
            if visibility_changed:
                self._invalidate_sidebar_transition()
            self._report_width_if_changed()
            return

        self._anim_token += 1
        token = self._anim_token
        self._animating = True
        self._visible = visible
        self.sidebar.setFrame_(shown_frame)
        if visible:
            self._layout_container()
            self.sidebar.setHidden_(False)
            duration = 0.28
            from_dx, to_dx = -28.0, 0.0
            from_alpha, to_alpha = 0.0, rest_alpha
        else:
            duration = 0.28
            from_dx, to_dx = 0.0, -24.0
            from_alpha, to_alpha = rest_alpha, 0.0

        def finish():
            if self._anim_token != token or not self.installed:
                return
            self._animating = False
            self.sidebar.setHidden_(not visible)
            native_motion.reset_layer_slide(self.sidebar)
            self.sidebar.setFrame_(shown_frame)
            if hasattr(self.sidebar, 'setAlphaValue_'):
                self.sidebar.setAlphaValue_(rest_alpha)
            if visible:
                self._layout_container()
            self._invalidate_sidebar_transition()
            self._report_width_if_changed()

        if hasattr(self.sidebar, 'setAlphaValue_'):
            self.sidebar.setAlphaValue_(rest_alpha)
        used_layer = native_motion.animate_layer_slide(
            self.sidebar,
            from_dx=from_dx,
            to_dx=to_dx,
            from_alpha=from_alpha,
            to_alpha=to_alpha,
            duration=duration,
            curve=native_motion.EASE_OUT,
            completion=finish,
        )
        if used_layer:
            return

        if visible:
            self.sidebar.setFrame_(NSMakeRect(-28.0, 0.0, sw, total_h))
            if hasattr(self.sidebar, 'setAlphaValue_'):
                self.sidebar.setAlphaValue_(0.0)
            end_frame = shown_frame
            end_alpha = rest_alpha
        else:
            end_frame = NSMakeRect(-24.0, 0.0, sw, total_h)
            end_alpha = 0.0

        def run(use_anim):
            native_motion.anim(self.sidebar, use_anim).setFrame_(end_frame)
            if hasattr(self.sidebar, 'setAlphaValue_'):
                native_motion.anim(self.sidebar, use_anim).setAlphaValue_(end_alpha)

        native_motion.animate(duration, run, finish, allow_animate=True, curve=native_motion.EASE_OUT)

    @objc.python_method
    def _apply_sanitized(self, safe, animate=True):
        if not self.installed:
            self._pending_state.update(safe)
            return True
        self._syncing = True
        try:
            changed = False
            if 'headings' in safe and (sig := [(h[0], h[1], h[2]) for h in safe['headings']]) != self._signature:
                self._signature, self._items = sig, []
                for hid, text, lvl, depth in safe['headings']:
                    obj = _OutlineItem.alloc().init()
                    obj.heading_id, obj.text, obj.level, obj.depth = hid, text, lvl, depth
                    self._items.append(obj)
                self.outline.reloadData()
                empty = getattr(self, 'empty_label', None)
                if empty is not None and hasattr(empty, 'setHidden_'):
                    empty.setHidden_(bool(self._items))
                changed = True
            if 'activeId' in safe or changed:
                if 'activeId' in safe:
                    self._active_id = safe['activeId']
                row = next((i for i, item in enumerate(self._items) if item.heading_id == self._active_id), -1)
                if row >= 0:
                    self.outline.selectRowIndexes_byExtendingSelection_(NSIndexSet.indexSetWithIndex_(row), False)
                    self.outline.scrollRowToVisible_(row)
                else:
                    self.outline.deselectAll_(None)
            if 'sidebar' in safe:
                self._set_sidebar_visible(safe['sidebar'], animate=animate)
            if 'countMenu' in safe:
                self._count_menu = safe['countMenu']
            if 'footerText' in safe and self.footer_button is not None:
                text = safe['footerText']
                if text != self._footer_text:
                    self._footer_text = text
                    self.footer_button.setTitle_(text)
                    attr_cls = getattr(AK, 'NSAttributedString', None)
                    fg_key = getattr(AK, 'NSForegroundColorAttributeName', None)
                    font_key = getattr(AK, 'NSFontAttributeName', None)
                    if (text and attr_cls is not None and fg_key is not None and font_key is not None
                            and hasattr(self.footer_button, 'setAttributedTitle_')):
                        light_w = getattr(AK, 'NSFontWeightLight', AK.NSFontWeightRegular)
                        attrs = {
                            fg_key: self._palette['footer_muted'],
                            font_key: AK.NSFont.systemFontOfSize_weight_(11.0, light_w),
                        }
                        self.footer_button.setAttributedTitle_(attr_cls.alloc().initWithString_attributes_(text, attrs))
                    self.footer_button.setHidden_(not bool(text))
                    if hasattr(self.footer_button, 'setToolTip_'):
                        self.footer_button.setToolTip_(text or None)
                    if hasattr(self.footer_button, 'setAccessibilityLabel_'):
                        self.footer_button.setAccessibilityLabel_(text or self.translate('Word count', '字数统计'))
            if 'modalOpen' in safe:
                self._modal_open = safe['modalOpen']
                self._apply_modal_state()
        finally:
            self._syncing = False
        return True
    @objc.python_method
    def _invalidate_sidebar_transition(self):
        # Repaint the container and right-pane host after collapsing the sidebar,
        # without forcing a redundant WKWebView backing-store redraw.
        self.split_view.setNeedsDisplay_(True)
        pane = self.right_pane_view()
        if pane is not None:
            pane.setNeedsDisplay_(True)
    @objc.python_method
    def sync(self, state):
        if (safe := _sanitize_state(state)) is None:
            return False
        if NSThread.isMainThread():
            return self._apply_sanitized(safe)
        AppHelper.callAfter(self._apply_sanitized, safe)
        return True
    @objc.python_method
    def _apply_modal_state(self):
        enabled = not self._modal_open
        for control in (self.outline, self.footer_button):
            if control is not None and hasattr(control, 'setEnabled_'):
                control.setEnabled_(enabled)
        if self.sidebar is not None and hasattr(self.sidebar, 'setAlphaValue_'):
            self.sidebar.setAlphaValue_(0.45 if self._modal_open else 1.0)
        if self._modal_open:
            ns_window = getattr(self.browser, 'window', None)
            webview = getattr(self.browser, 'webview', None)
            if (ns_window is not None and webview is not None
                    and hasattr(ns_window, 'firstResponder') and hasattr(ns_window, 'makeFirstResponder_')):
                responder = ns_window.firstResponder()
                if responder is self.outline or responder is self.footer_button:
                    ns_window.makeFirstResponder_(webview)
    @objc.python_method
    def _restore_webview_focus(self):
        ns_window = getattr(self.browser, 'window', None)
        webview = getattr(self.browser, 'webview', None)
        if ns_window is not None and webview is not None and hasattr(ns_window, 'makeFirstResponder_'):
            ns_window.makeFirstResponder_(webview)
    @objc.python_method
    def _dispatch_jump(self, heading_id):
        if self._modal_open:
            return
        self._active_id = heading_id
        if callable(self._on_jump):
            self._on_jump(heading_id)
        elif getattr(self.browser, 'webview', None) is not None:
            self.browser.webview.evaluateJavaScript_completionHandler_(_build_jump_js(heading_id), None)
    @objc.python_method
    def sidebar_width(self):
        if not self.installed or self.sidebar.isHidden() or self.split_view.isSubviewCollapsed_(self.sidebar):
            return 0.0
        return float(self.sidebar.frame().size.width) + float(self.split_view.dividerThickness())
    @objc.python_method
    def _teardown(self, ns_window, webview, *, split=None, outline=None, footer=None,
                  old_content=None, old_superview=None, old_frame=None, old_mask=None):
        self.installed = False
        self._last_reported_width = None
        if outline is not None:
            _set(outline, setDataSource_=None, setDelegate_=None, setTarget_=None)
            outline._controller = outline._webview = None
        if footer is not None:
            footer.setTarget_(None)
        if split is not None:
            split.setDelegate_(None)
        if webview is not None and ns_window is not None:
            target = webview if old_content is webview else old_content
            if target is webview:
                if webview.superview() is not None:
                    webview.removeFromSuperview()
                if old_frame is not None:
                    webview.setFrame_(old_frame)
                if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                    webview.setAutoresizingMask_(old_mask)
                ns_window.setContentView_(webview)
            else:
                if split is not None and webview.superview() is split:
                    webview.removeFromSuperview()
                if old_frame is not None:
                    webview.setFrame_(old_frame)
                if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                    webview.setAutoresizingMask_(old_mask)
                if old_superview is not None and old_superview is not split and webview.superview() is not old_superview:
                    old_superview.addSubview_(webview)
                if old_content is not None:
                    ns_window.setContentView_(old_content)
                elif split is not None and ns_window.contentView() is split:
                    ns_window.setContentView_(None)
        self.split_view = self.sidebar = self.outline = self.scroll_view = None
        self.header_label = self.section_label = self.empty_label = self.footer_button = self.content_host = None
        self._clear_refs()
    @objc.python_method
    def uninstall(self):
        if not self.installed:
            return
        ns_window, webview = getattr(self.browser, 'window', None), getattr(self.browser, 'webview', None)
        old_frame = self.split_view.bounds() if self.split_view is not None else None
        pane = self.content_host if self.content_host is not None else webview
        if pane is not None and pane is not webview and ns_window is not None:
            if pane.superview() is self.split_view:
                pane.removeFromSuperview()
            if old_frame is not None:
                pane.setFrame_(old_frame)
            self._teardown(ns_window, None, split=self.split_view, outline=self.outline,
                           footer=self.footer_button)
            ns_window.setContentView_(pane)
            return
        self._teardown(ns_window, webview, split=self.split_view, outline=self.outline,
                       footer=self.footer_button, old_content=webview, old_frame=old_frame)
    def outlineView_numberOfChildrenOfItem_(self, outline, item):
        return len(self._items) if item is None else 0
    def outlineView_child_ofItem_(self, outline, index, item):
        return self._items[index]
    def outlineView_isItemExpandable_(self, outline, item):
        return False
    def outlineView_rowViewForItem_(self, outline, item):
        row = _OutlineRowView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, 200.0, ROW_HEIGHT))
        row._palette = self._palette
        return row
    def outlineView_viewForTableColumn_item_(self, outline, col, item):
        col_w = float(col.width()) if col is not None else self._sidebar_width
        cell = _OutlineCell.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, col_w, ROW_HEIGHT))
        cell._outline_level, cell._outline_depth, indent = item.level, item.depth, min(72.0, 16.0 + item.depth * 14.0)
        clip_mode = getattr(AK, 'NSLineBreakByClipping', AK.NSLineBreakByTruncatingTail)
        label = _set(AK.NSTextField.labelWithString_(item.text),
                     setFrame_=NSMakeRect(indent, 5.0, max(20.0, col_w - indent - 2.0), 18.0),
                     setLineBreakMode_=clip_mode, setSelectable_=False, setToolTip_=item.text,
                     setAutoresizingMask_=AK.NSViewWidthSizable | AK.NSViewMinYMargin | AK.NSViewMaxYMargin)
        _style_label(label, self._palette, item.level, item.depth, int(outline.rowForItem_(item)) == int(outline.selectedRow()))
        if hasattr(cell, 'setAccessibilityLabel_'):
            cell.setAccessibilityLabel_(item.text)
        return _set(cell, setTextField_=label, addSubview_=label)
    def outlineView_shouldSelectRow_(self, outline, row):
        return self._syncing or not self._modal_open
    def outlineViewSelectionDidChange_(self, notification):
        if self._modal_open:
            return
        if not self._syncing and 0 <= (row := int(self.outline.selectedRow())) < len(self._items):
            self._jumped_on_selection = True
            self._dispatch_jump(self._items[row].heading_id)
            if self._in_mouse_down:
                self._mouse_jumped = True
    def performOutlineClick_(self, sender):
        if self._syncing or self._modal_open:
            self._jumped_on_selection = False
            return
        if self._jumped_on_selection:
            self._jumped_on_selection = False
            if self._in_mouse_down:
                self._mouse_jumped = True
            else:
                self._restore_webview_focus()
            return
        if 0 <= (row := int(self.outline.clickedRow())) < len(self._items):
            self._dispatch_jump(self._items[row].heading_id)
            if self._in_mouse_down:
                self._mouse_jumped = True
            else:
                self._restore_webview_focus()
    def performFooterClick_(self, sender):
        if self._modal_open:
            return
        if callable(self._on_footer_click):
            self._on_footer_click()
            return
        cm = getattr(self, '_count_menu', None)
        if cm and hasattr(AK, 'NSMenu') and hasattr(AK, 'NSMenuItem') and self.footer_button is not None:
            menu = AK.NSMenu.alloc().initWithTitle_('')
            if hasattr(menu, 'setAutoenablesItems_'):
                menu.setAutoenablesItems_(False)
            on_val = getattr(AK, 'NSControlStateValueOn', 1)
            off_val = getattr(AK, 'NSControlStateValueOff', 0)
            specs = (
                ('words', self.translate('Words', '字数'), cm.get('words', 0), ''),
                ('chars', self.translate('Characters (no spaces)', '字符数（不计空格）'), cm.get('chars', 0), ''),
                ('charsWithSpaces', self.translate('Characters (with spaces)', '字符数（计空格）'), cm.get('charsWithSpaces', 0), ''),
                ('tokens', self.translate('Est. tokens', '估算 Token'), cm.get('tokens', 0), '~'),
            )
            for tag, (key, label, num, prefix) in enumerate(specs):
                title = f'{label}  {prefix}{num:,}'
                item = AK.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    title, 'performCountMenuAction:', '')
                item.setTarget_(self)
                item.setTag_(tag)
                item.setEnabled_(True)
                if hasattr(item, 'setState_'):
                    item.setState_(on_val if cm.get('mode') == key else off_val)
                menu.addItem_(item)
            menu.addItem_(AK.NSMenuItem.separatorItem())
            hide_item = AK.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                self.translate('Hide word count', '隐藏字数统计'), 'performCountMenuAction:', '')
            hide_item.setTarget_(self)
            hide_item.setTag_(4)
            hide_item.setEnabled_(True)
            menu.addItem_(hide_item)
            menu.popUpMenuPositioningItem_atLocation_inView_(None, NSMakePoint(0.0, 26.0), self.footer_button)
            return
        if getattr(self.browser, 'webview', None) is not None:
            wv = self.browser.webview
            if getattr(self.browser, 'window', None) is not None:
                self.browser.window.makeFirstResponder_(wv)
            wv.evaluateJavaScript_completionHandler_(_build_footer_click_js(), None)

    def performCountMenuAction_(self, sender):
        if self._modal_open:
            return
        modes = ('words', 'chars', 'charsWithSpaces', 'tokens', 'hidden')
        tag = int(sender.tag()) if hasattr(sender, 'tag') else -1
        if not (0 <= tag < len(modes)):
            return
        wv = getattr(self.browser, 'webview', None)
        if wv is not None:
            js = f"(()=>{{if(typeof window.__nativeOutlineSetCountMode==='function')window.__nativeOutlineSetCountMode({json.dumps(modes[tag])});}})()"
            wv.evaluateJavaScript_completionHandler_(js, None)
    def splitView_canCollapseSubview_(self, split_view, subview):
        return subview is self.sidebar
    def splitView_shouldHideDividerAtIndex_(self, split_view, idx):
        return bool(self.sidebar.isHidden() or split_view.isSubviewCollapsed_(self.sidebar))
    def splitView_constrainMinCoordinate_ofSubviewAt_(self, split_view, proposed, idx):
        return MIN_SIDEBAR_WIDTH
    def splitView_constrainMaxCoordinate_ofSubviewAt_(self, split_view, proposed, idx):
        return min(MAX_SIDEBAR_WIDTH, max(MIN_SIDEBAR_WIDTH, float(split_view.bounds().size.width) - MIN_CONTENT_WIDTH))
    def splitView_resizeSubviewsWithOldSize_(self, split_view, old_size):
        self._on_container_resize()
    def splitViewDidResizeSubviews_(self, notification):
        if not self.installed or self._animating:
            return
        self._sync_right_pane_children()
        collapsed = bool(self.sidebar.isHidden())
        if not collapsed and (w := float(self.sidebar.frame().size.width)) >= MIN_SIDEBAR_WIDTH:
            self._sidebar_width = min(MAX_SIDEBAR_WIDTH, w)
        if not self._syncing and (visible := not collapsed) != self._visible:
            self._visible = visible
            self._invalidate_sidebar_transition()
            if callable(self._on_sidebar_change):
                self._on_sidebar_change(visible)
            elif getattr(self.browser, 'webview', None) is not None:
                self.browser.webview.evaluateJavaScript_completionHandler_(_build_sidebar_sync_js(visible), None)
        self._report_width_if_changed()


def install(browser, window=None, *, translate=lambda en, zh: en, default_width=DEFAULT_SIDEBAR_WIDTH,
            initially_visible=False, on_jump=None, on_sidebar_change=None, on_footer_click=None, notify_web=False):
    """Wrap browser.webview in a per-window NSSplitView + native outline sidebar."""
    if browser is None or getattr(browser, 'window', None) is None or getattr(browser, 'webview', None) is None:
        return None
    existing = getattr(window, '_native_outline', None) if window is not None else getattr(browser, '_native_outline', None)
    if existing is not None:
        if notify_web:
            existing._notify_web = True
            if existing.installed:
                existing.notify_web_ready()
        return existing
    ctrl = MDPreviewOutlineController.alloc().init().configure(
        browser, window=window, translate=translate, default_width=default_width,
        initially_visible=initially_visible, on_jump=on_jump, on_sidebar_change=on_sidebar_change,
        on_footer_click=on_footer_click, notify_web=notify_web)
    if window is not None:
        window._native_outline = ctrl
    browser._native_outline = ctrl
    if NSThread.isMainThread():
        return ctrl if ctrl.install_into_window() else None
    AppHelper.callAfter(ctrl.install_into_window)
    return ctrl


def sync(target, state):
    """Synchronize headings, activeId, and sidebar visibility onto a window's outline."""
    ctrl = target if isinstance(target, MDPreviewOutlineController) else getattr(target, '_native_outline', None)
    return False if ctrl is None else ctrl.sync(state)
