"""AppKit floating Find/Replace overlay for a pywebview WKWebView document pane.

All search, match highlighting, and undoable source replacement stay inside the
existing web DocumentFind + EditorFeatures pipeline. This module only hosts the
native AppKit overlay chrome and forwards actions safely across the boundary.
"""
import json
import logging

import AppKit as AK
import Foundation
from Foundation import NSMakeRect, NSObject, NSThread
from PyObjCTools import AppHelper
import objc

from mdpreview_core import native_motion

DEFAULT_WIDTH = 344.0
MIN_WIDTH = 280.0
SIDEBAR_PANEL_HEIGHT = 166.0
ROW1_HEIGHT = 38.0
ROW2_HEIGHT = 34.0
TWO_ROW_HEIGHT = 74.0
RIGHT_MARGIN = 16.0
TOP_MARGIN = 12.0
EDGE_PADDING = 12.0
MAX_COUNT_LEN = 64
MAX_LABEL_LEN = 96
MAX_TOP_OFFSET = 120.0

_KEY_ESCAPE = 53
_SHIFT_MASK = getattr(AK, 'NSEventModifierFlagShift', 1 << 17)
_CMD_MASK = getattr(AK, 'NSEventModifierFlagCommand', 1 << 20)
_CTRL_MASK = getattr(AK, 'NSEventModifierFlagControl', 1 << 18)
_OPT_MASK = getattr(AK, 'NSEventModifierFlagOption', 1 << 19)
_MOD_FILTER = _CMD_MASK | _SHIFT_MASK | _CTRL_MASK | _OPT_MASK


def _make_point(x, y):
    fn = getattr(Foundation, 'NSMakePoint', None)
    if callable(fn):
        return fn(x, y)
    return Foundation.NSPoint(x, y) if hasattr(Foundation, 'NSPoint') else (x, y)


def _set(obj, **kw):
    for method, value in kw.items():
        getattr(obj, method)(value)
    return obj


def _rgb(hx, alpha=1.0):
    return AK.NSColor.colorWithSRGBRed_green_blue_alpha_(
        ((hx >> 16) & 255) / 255.0,
        ((hx >> 8) & 255) / 255.0,
        (hx & 255) / 255.0,
        alpha,
    )


def _make_palette():
    factory = getattr(AK.NSColor, 'colorWithName_dynamicProvider_', None)
    dark = 'NSAppearanceNameDarkAqua'

    def dyn(lh, dh, la=1.0, da=1.0):
        if callable(factory):
            return factory(
                None,
                lambda ap: _rgb(dh, da)
                if ap.bestMatchFromAppearancesWithNames_([dark, 'NSAppearanceNameAqua']) == dark
                else _rgb(lh, la),
            )
        return _rgb(lh, la)

    return {
        'surface': dyn(0xFFFFFF, 0x1E1E1F, 0.98, 0.98),
        'border': dyn(0x000000, 0xFFFFFF, 0.10, 0.13),
        'divider': dyn(0x000000, 0xFFFFFF, 0.065, 0.09),
        'section_title': dyn(0x000000, 0xFFFFFF, 0.40, 0.44),
        'input_bg': dyn(0x000000, 0xFFFFFF, 0.035, 0.065),
        'input_hover_bg': dyn(0x000000, 0xFFFFFF, 0.055, 0.085),
        'input_focus_bg': dyn(0xFFFFFF, 0x252528),
        'input_border': dyn(0x000000, 0xFFFFFF, 0.08, 0.11),
        'focus_border': dyn(0x0066D6, 0x4DA2FF, 0.85, 0.85),
        'focus_ring': dyn(0x0066D6, 0x4DA2FF, 0.12, 0.18),
        'pill_btn_bg': dyn(0x000000, 0xFFFFFF, 0.045, 0.08),
        'pill_btn_hover': dyn(0x000000, 0xFFFFFF, 0.08, 0.12),
        'pill_btn_press': dyn(0xDCDCE1, 0x434349),
        'replace_all_bg': dyn(0x0066D6, 0x4DA2FF, 0.10, 0.16),
        'replace_all_hover': dyn(0x0066D6, 0x4DA2FF, 0.16, 0.24),
        'replace_all_ink': dyn(0x0066D6, 0x4DA2FF),
        'count_bg': dyn(0xE5E7EB, 0xFFFFFF, 0.85, 0.10),
        'count_zero_bg': dyn(0xDC2626, 0xF87171, 0.09, 0.16),
        'count_zero_ink': dyn(0xB91C1C, 0xF87171),
        'ink_primary': dyn(0x1D1D1F, 0xF0F0F2),
        'ink_secondary': dyn(0x48484D, 0xC4C4CC),
        'ink_muted': dyn(0x6E6E73, 0x9A9AA4),
        'ink_placeholder': dyn(0x8E8E93, 0x6E6E76),
        'button_bg': dyn(0xF0F0F2, 0x2E2E32),
    }


def _symbol(names, size=12.0, weight=0.0):
    if isinstance(names, str):
        names = (names,)
    cfg_cls = getattr(AK, 'NSImageSymbolConfiguration', None)
    cfg = None
    if cfg_cls is not None and hasattr(cfg_cls, 'configurationWithPointSize_weight_'):
        try:
            cfg = cfg_cls.configurationWithPointSize_weight_(size, weight)
        except Exception:
            cfg = None
    for name in names:
        img = AK.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
        if img is not None:
            if cfg is not None and hasattr(img, 'imageWithSymbolConfiguration_'):
                styled = img.imageWithSymbolConfiguration_(cfg)
                if styled is not None:
                    img = styled
            if hasattr(img, 'setTemplate_'):
                img.setTemplate_(True)
            return img
    return None


def _draw_tinted_symbol(img, rect, color):
    if img is None or color is None:
        return
    try:
        sz = img.size()
        tw, th = float(sz.width), float(sz.height)
        rx, ry, rw, rh = float(rect.origin.x), float(rect.origin.y), float(rect.size.width), float(rect.size.height)
        if tw <= 0.0 or th <= 0.0:
            return
        scale = min(rw / tw, rh / th, 1.0)
        dw, dh = tw * scale, th * scale
        dst = NSMakeRect(rx + (rw - dw) / 2.0, ry + (rh - dh) / 2.0, dw, dh)
        tinted = AK.NSImage.alloc().initWithSize_(sz)
        tinted.lockFocus()
        img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            NSMakeRect(0.0, 0.0, tw, th), NSMakeRect(0.0, 0.0, tw, th),
            getattr(AK, 'NSCompositingOperationSourceOver', 2), 1.0, True, None)
        color.set()
        AK.NSRectFillUsingOperation(NSMakeRect(0.0, 0.0, tw, th), getattr(AK, 'NSCompositingOperationSourceAtop', 5))
        tinted.unlockFocus()
        tinted.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            dst, NSMakeRect(0.0, 0.0, tw, th),
            getattr(AK, 'NSCompositingOperationSourceOver', 2), 1.0, True, None)
    except Exception:
        pass


def _attach_tracking(view):
    if not hasattr(AK, 'NSTrackingArea'):
        return
    for area in list(view.trackingAreas() or ()):
        view.removeTrackingArea_(area)
    opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 1)
            | getattr(AK, 'NSTrackingActiveInKeyWindow', 64)
            | getattr(AK, 'NSTrackingInVisibleRect', 512))
    view.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
        view.bounds(), opts, view, None))


def _measure_ns_text(text, size=11.5, weight=0.23):
    try:
        attrs = {AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(size, weight)}
        return float(AK.NSString.stringWithString_(str(text or '')).sizeWithAttributes_(attrs).width)
    except Exception:
        return sum(size * (0.98 if ord(ch) > 0x2E80 else 0.58) for ch in (text or ''))


def _set_placeholder(field, text, color, size=12.5):
    try:
        attrs = {
            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(size, getattr(AK, 'NSFontWeightRegular', 0.0)),
            AK.NSForegroundColorAttributeName: color,
        }
        astr = AK.NSAttributedString.alloc().initWithString_attributes_(str(text or ''), attrs)
        field.setPlaceholderAttributedString_(astr)
    except Exception:
        field.setPlaceholderString_(str(text or ''))


def _sanitize_state(state):
    if not isinstance(state, dict):
        return None
    safe = {}
    for flag in ('visible', 'source', 'hasMatches', 'selectAll', 'disabled', 'canReplace'):
        if type(state.get(flag)) is bool:
            safe[flag] = state[flag]
    for text_key in ('query', 'replace'):
        if isinstance(state.get(text_key), str):
            safe[text_key] = state[text_key]
    if isinstance(state.get('countText'), str):
        safe['countText'] = state['countText'][:MAX_COUNT_LEN]
    if 'focus' in state:
        val = state['focus']
        if val in ('find', 'replace', None):
            safe['focus'] = val
    if 'topOffset' in state:
        raw = state['topOffset']
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            safe['topOffset'] = max(0.0, min(MAX_TOP_OFFSET, float(raw)))
    if isinstance(state.get('labels'), dict):
        labels = {}
        for k in ('findPlaceholder', 'replacePlaceholder', 'replace', 'replaceAll',
                  'prevTitle', 'nextTitle', 'closeTitle'):
            v = state['labels'].get(k)
            if isinstance(v, str) and v.strip():
                labels[k] = ' '.join(v.split())[:MAX_LABEL_LEN]
        if labels:
            safe['labels'] = labels
    return safe


def _build_action_js(action, value=None):
    if action == 'query':
        arg = json.dumps(str(value or ''))
        return (
            f"((q)=>{{if(window.NativeFind&&typeof NativeFind.setQuery==='function'){{NativeFind.setQuery(q);return;}}"
            f"const el=document.getElementById('findInput');if(el){{el.value=q;if(typeof doFind==='function')doFind();}}}})({arg})"
        )
    if action == 'replace_text':
        arg = json.dumps(str(value or ''))
        return (
            f"((r)=>{{if(window.NativeFind&&typeof NativeFind.setReplace==='function'){{NativeFind.setReplace(r);return;}}"
            f"const el=document.getElementById('replaceInput');if(el)el.value=r;}})({arg})"
        )
    if action == 'next':
        return (
            "(()=>{if(window.NativeFind&&typeof NativeFind.next==='function'){NativeFind.next();return;}"
            "if(typeof findNext==='function')findNext();})()"
        )
    if action == 'prev':
        return (
            "(()=>{if(window.NativeFind&&typeof NativeFind.prev==='function'){NativeFind.prev();return;}"
            "if(typeof findPrev==='function')findPrev();})()"
        )
    if action == 'replace':
        arg = json.dumps(str(value or ''))
        return (
            f"((r)=>{{if(window.NativeFind&&typeof NativeFind.replaceOne==='function'){{NativeFind.replaceOne(r);return;}}"
            f"const ri=document.getElementById('replaceInput');if(ri)ri.value=r;"
            f"const btn=document.querySelector('.replace-action[data-replace-all=\"false\"]');if(btn)btn.click();}})({arg})"
        )
    if action == 'replace_all':
        arg = json.dumps(str(value or ''))
        return (
            f"((r)=>{{if(window.NativeFind&&typeof NativeFind.replaceAll==='function'){{NativeFind.replaceAll(r);return;}}"
            f"const ri=document.getElementById('replaceInput');if(ri)ri.value=r;"
            f"const btn=document.querySelector('.replace-action[data-replace-all=\"true\"]');if(btn)btn.click();}})({arg})"
        )
    if action == 'close':
        return (
            "(()=>{if(window.NativeFind&&typeof NativeFind.close==='function'){NativeFind.close();return;}"
            "if(typeof closeFindBar==='function')closeFindBar();})()"
        )
    if action == 'focus':
        focused = 'true' if value else 'false'
        field = json.dumps(value if isinstance(value, str) else None)
        return (
            f"(()=>{{if(window.NativeFind&&typeof NativeFind.setNativeFocus==='function')"
            f"NativeFind.setNativeFocus({focused},{field});}})()"
        )
    return ''


def _build_ready_js():
    return (
        "(()=>{window.__nativeFindAvailable=true;"
        "if(window.NativeFind&&typeof NativeFind.activate==='function')NativeFind.activate();"
        "else window.dispatchEvent(new CustomEvent('native-find-ready'));})()"
    )


def _measure_button_width(text, min_w=58.0, max_w=136.0):
    # Conservative width estimate for system 12pt medium buttons across EN/ZH/DE/FR/JA/KO.
    est = 22.0 + sum(11.5 if ord(ch) > 0x2E80 else 6.8 for ch in (text or ''))
    return max(min_w, min(max_w, round(est, 1)))


class _FieldPillView(AK.NSView):
    """Sleek rounded input container matching native_settings.py aesthetic."""
    def updateTrackingAreas(self):
        objc.super(_FieldPillView, self).updateTrackingAreas()
        _attach_tracking(self)

    def mouseEntered_(self, event):
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        ctrl = getattr(self, '_controller', None)
        kind = getattr(self, '_field_kind', 'find')
        if ctrl is not None and not getattr(ctrl, '_disabled', False):
            ctrl.focus_field(kind)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        focused = bool(getattr(self, '_focused', False))
        hovered = bool(getattr(self, '_hovered', False))
        if focused:
            ring_rect = NSMakeRect(0.0, 0.0, float(b.size.width), float(b.size.height))
            ring = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(ring_rect, 9.5, 9.5)
            p['focus_ring'].setStroke()
            ring.setLineWidth_(2.0)
            ring.stroke()
        inset_rect = NSMakeRect(0.5, 0.5, max(0.0, float(b.size.width) - 1.0), max(0.0, float(b.size.height) - 1.0))
        pill = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(inset_rect, 9.0, 9.0)
        if focused:
            p['input_focus_bg'].setFill()
        elif hovered:
            p['input_hover_bg'].setFill()
        else:
            p['input_bg'].setFill()
        pill.fill()
        (p['focus_border'] if focused else p['input_border']).setStroke()
        pill.setLineWidth_(1.0)
        pill.stroke()

        icon = getattr(self, '_icon', None)
        if icon is not None:
            _draw_tinted_symbol(icon, NSMakeRect(9.0, 8.0, 14.0, 14.0),
                                p['ink_primary'] if focused else p['ink_muted'])

        count_rect = getattr(self, '_count_rect', None)
        if count_rect is not None:
            bg = p['count_zero_bg'] if getattr(self, '_count_zero', False) else p['count_bg']
            bg.setFill()
            AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(count_rect, 5.0, 5.0).fill()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _FlatPillButton(AK.NSButton):
    """Borderless flat pill button with crisp hover/press states and zero shadow."""
    def acceptsFirstResponder(self):
        return False

    def updateTrackingAreas(self):
        objc.super(_FlatPillButton, self).updateTrackingAreas()
        _attach_tracking(self)

    def mouseEntered_(self, event):
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self._pressed = False
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        if not self.isEnabled():
            return
        self._pressed = True
        self.setNeedsDisplay_(True)
        objc.super(_FlatPillButton, self).mouseDown_(event)
        self._pressed = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            objc.super(_FlatPillButton, self).drawRect_(dirty_rect)
            return
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        enabled = bool(self.isEnabled())
        hovered = bool(getattr(self, '_hovered', False)) and enabled
        pressed = bool(getattr(self, '_pressed', False)) and enabled
        variant = getattr(self, '_variant', 'pill')
        radius = float(getattr(self, '_radius', 7.0))

        if variant == 'ghost':
            if pressed or hovered:
                (p['pill_btn_press'] if pressed else p['pill_btn_hover']).setFill()
                AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, radius, radius).fill()
        elif variant == 'accent' and enabled:
            bg = p['replace_all_hover'] if (hovered or pressed) else p['replace_all_bg']
            bg.setFill()
            AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, radius, radius).fill()
        else:
            if pressed:
                bg = p['pill_btn_press']
            elif hovered:
                bg = p['pill_btn_hover']
            else:
                bg = p['pill_btn_bg']
            bg.setFill()
            AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, radius, radius).fill()

        sym = getattr(self, '_symbol', None)
        if sym is not None:
            if variant == 'ghost':
                ink = p['ink_primary'] if hovered else p['ink_muted']
            else:
                ink = p['ink_secondary'] if enabled else p['ink_muted']
            if not enabled:
                ink = ink.colorWithAlphaComponent_(0.38)
            sw = min(12.0, w - 6.0)
            sh = min(12.0, h - 6.0)
            _draw_tinted_symbol(sym, NSMakeRect((w - sw) / 2.0, (h - sh) / 2.0, sw, sh), ink)
            return

        title = str(self.title() or '')
        if title:
            ink = p['replace_all_ink'] if (variant == 'accent' and enabled) else p['ink_primary']
            if not enabled:
                ink = p['ink_muted'].colorWithAlphaComponent_(0.45)
            fsize = float(getattr(self, '_label_size', 11.5))
            font = AK.NSFont.systemFontOfSize_weight_(fsize, getattr(AK, 'NSFontWeightMedium', 0.23))
            attrs = {AK.NSFontAttributeName: font, AK.NSForegroundColorAttributeName: ink}
            ns_s = AK.NSString.stringWithString_(title)
            sz = ns_s.sizeWithAttributes_(attrs)
            ns_s.drawAtPoint_withAttributes_(
                _make_point((w - float(sz.width)) / 2.0, (h - float(sz.height)) / 2.0), attrs)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


def _make_section_label(text, color):
    tf = AK.NSTextField.labelWithString_(str(text))
    tf.setFont_(AK.NSFont.systemFontOfSize_weight_(10.5, getattr(AK, 'NSFontWeightSemibold', 0.3)))
    tf.setTextColor_(color)
    tf.setSelectable_(False)
    if hasattr(tf, 'setDrawsBackground_'):
        tf.setDrawsBackground_(False)
    if hasattr(tf, 'setBordered_'):
        tf.setBordered_(False)
    if text and all(ord(ch) < 128 for ch in text) and hasattr(AK, 'NSAttributedString') and hasattr(AK, 'NSKernAttributeName'):
        try:
            attrs = {
                AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(10.5, getattr(AK, 'NSFontWeightSemibold', 0.3)),
                AK.NSForegroundColorAttributeName: color,
                AK.NSKernAttributeName: 0.6,
            }
            tf.setAttributedStringValue_(AK.NSAttributedString.alloc().initWithString_attributes_(text, attrs))
        except Exception:
            pass
    return tf


class _FindOverlayView(AK.NSView):
    def drawRect_(self, dirty_rect):
        palette = getattr(self, '_palette', None)
        if palette is None:
            return
        bounds = self.bounds()
        if getattr(self, '_docked', False):
            # Quiet inset hairline separating Find & Replace from TOC below.
            div = palette.get('divider')
            if div is not None:
                div.setFill()
                line_w = max(0.0, float(bounds.size.width) - 32.0)
                rect = NSMakeRect(16.0, 18.0, line_w, 0.5)
                op = getattr(AK, 'NSCompositingOperationSourceOver', 2)
                if hasattr(AK, 'NSRectFillUsingOperation'):
                    AK.NSRectFillUsingOperation(rect, op)
                else:
                    AK.NSRectFill(rect)
            return
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, 10.0, 10.0)
        palette['surface'].setFill()
        path.fill()
        palette['border'].setStroke()
        path.setLineWidth_(1.0)
        path.stroke()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)

    def performKeyEquivalent_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is None or self.isHidden() or event is None or getattr(ctrl, '_disabled', False):
            return objc.super(_FindOverlayView, self).performKeyEquivalent_(event)
        if not ctrl.has_native_focus():
            return objc.super(_FindOverlayView, self).performKeyEquivalent_(event)
        flags = int(event.modifierFlags()) & _MOD_FILTER
        key_code = int(event.keyCode()) if hasattr(event, 'keyCode') else -1
        chars = (event.charactersIgnoringModifiers() or '').lower() if hasattr(event, 'charactersIgnoringModifiers') else ''
        if key_code == _KEY_ESCAPE and flags == 0:
            ctrl._dispatch('close')
            return True
        if flags == _CMD_MASK and chars == 'g':
            ctrl._dispatch('next')
            return True
        if flags == (_CMD_MASK | _SHIFT_MASK) and chars == 'g':
            ctrl._dispatch('prev')
            return True
        if flags == _CMD_MASK and chars == 'f':
            ctrl._dispatch('close')
            return True
        return objc.super(_FindOverlayView, self).performKeyEquivalent_(event)


class MDPreviewFindController(NSObject):
    @objc.python_method
    def configure(self, browser, parent=None, window=None, translate=lambda en, zh: en,
                  notify_web=False, on_action=None):
        self.browser = browser
        self.parent_host = parent
        self.pywebview_window = window
        self.translate = translate
        self._notify_web = bool(notify_web)
        self._on_action = on_action
        self._palette = None
        self.installed = False
        self._syncing = False
        self._visible = False
        self._source = False
        self._has_matches = False
        self._can_replace = True
        self._disabled = False
        self._top_offset = 0.0
        self._focused_field = None
        self._anim_token = 0
        self._full_replace_all_title = translate('Replace all', '全部替换')
        self._labels = {
            'findPlaceholder': translate('Find', '查找'),
            'replacePlaceholder': translate('Replace with', '替换为'),
            'replace': translate('Replace', '替换'),
            'replaceAll': translate('Replace all', '全部替换'),
            'prevTitle': translate('Previous (Shift+Cmd+G)', '上一个 (Shift+Cmd+G)'),
            'nextTitle': translate('Next (Cmd+G)', '下一个 (Cmd+G)'),
            'closeTitle': translate('Close (Esc)', '关闭 (Esc)'),
        }
        self.host_view = None
        self._docked_outline = None
        self._owned_wrapper = False
        self._wrapped_outline = None
        self._wrapped_split = None
        self._wrapped_old_frame = None
        self._wrapped_old_mask = None
        self.overlay = None
        self._search_pill = None
        self._replace_pill = None
        self.search_field = None
        self.count_label = None
        self.prev_button = None
        self.next_button = None
        self.close_button = None
        self.section_label = None
        self.replace_field = None
        self.replace_button = None
        self.replace_all_button = None
        self._observed_views = []
        return self

    @objc.python_method
    def _find_outline(self):
        for owner in (self.pywebview_window, self.browser):
            outline = getattr(owner, '_native_outline', None) if owner is not None else None
            if outline is not None and getattr(outline, 'installed', False):
                return outline
        return None

    @objc.python_method
    def _is_split_view(self, view):
        if view is None:
            return False
        split_cls = getattr(AK, 'NSSplitView', None)
        if split_cls is not None and isinstance(view, split_cls):
            return True
        outline = self._find_outline()
        if outline is not None and getattr(outline, 'split_view', None) is view:
            return True
        return False

    @objc.python_method
    def _clear_refs(self):
        if self.pywebview_window is not None and getattr(self.pywebview_window, '_native_find', None) is self:
            self.pywebview_window._native_find = None
        if self.browser is not None and getattr(self.browser, '_native_find', None) is self:
            self.browser._native_find = None

    @objc.python_method
    def _resolve_host(self):
        if self.parent_host is not None:
            return self.parent_host
        webview = getattr(self.browser, 'webview', None)
        if webview is not None:
            sup = webview.superview()
            if sup is not None:
                return sup
        ns_window = getattr(self.browser, 'window', None)
        return ns_window.contentView() if ns_window is not None else None

    @objc.python_method
    def _wrap_split_pane(self, split_view, webview):
        old_frame = webview.frame()
        old_mask = webview.autoresizingMask() if hasattr(webview, 'autoresizingMask') else None
        w = max(0.0, float(old_frame.size.width))
        h = max(0.0, float(old_frame.size.height))
        full = getattr(AK, 'NSViewWidthSizable', 2) | getattr(AK, 'NSViewHeightSizable', 16)
        wrapper = _set(
            AK.NSView.alloc().initWithFrame_(old_frame),
            setAutoresizingMask_=full,
        )
        if hasattr(wrapper, 'setClipsToBounds_'):
            wrapper.setClipsToBounds_(True)
        outline = self._find_outline()
        if outline is not None and getattr(outline, 'split_view', None) is split_view:
            if webview.superview() is not None:
                webview.removeFromSuperview()
            _set(webview, setFrame_=NSMakeRect(0.0, 0.0, w, h), setAutoresizingMask_=full)
            wrapper.addSubview_(webview)
            try:
                ok = bool(outline.set_right_pane_host(wrapper))
            except Exception:
                ok = False
            if not ok:
                self._restore_wrapped_pane(
                    wrapper, webview, outline=outline, split_view=split_view,
                    old_frame=old_frame, old_mask=old_mask,
                )
                raise RuntimeError('outline refused find overlay wrapper host')
            return wrapper, True, outline, split_view, old_frame, old_mask
        if hasattr(split_view, 'replaceSubview_with_') and webview.superview() is split_view:
            split_view.replaceSubview_with_(webview, wrapper)
            _set(webview, setFrame_=NSMakeRect(0.0, 0.0, w, h), setAutoresizingMask_=full)
            wrapper.addSubview_(webview)
            return wrapper, True, None, split_view, old_frame, old_mask
        return webview, False, None, None, None, None

    @objc.python_method
    def _restore_wrapped_pane(self, wrapper, webview, *, outline=None, split_view=None,
                              old_frame=None, old_mask=None):
        if wrapper is None or webview is None:
            return
        ns_window = getattr(self.browser, 'window', None)
        cur_frame = wrapper.frame() if hasattr(wrapper, 'frame') else old_frame
        if webview.superview() is wrapper:
            webview.removeFromSuperview()
        if outline is not None and getattr(outline, 'installed', False):
            if wrapper.superview() is not None:
                wrapper.removeFromSuperview()
            if cur_frame is not None:
                webview.setFrame_(cur_frame)
            if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                webview.setAutoresizingMask_(old_mask)
            restored = False
            try:
                restored = bool(outline.set_right_pane_host(webview))
            except Exception:
                restored = False
            target_split = getattr(outline, 'split_view', None) or split_view
            if not restored or (target_split is not None and webview.superview() is not target_split):
                if wrapper.superview() is not None:
                    wrapper.removeFromSuperview()
                if webview.superview() is not None and webview.superview() is not target_split:
                    webview.removeFromSuperview()
                if cur_frame is not None:
                    webview.setFrame_(cur_frame)
                if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                    webview.setAutoresizingMask_(old_mask)
                if target_split is not None and webview.superview() is not target_split:
                    target_split.addSubview_(webview)
                if hasattr(outline, 'content_host'):
                    outline.content_host = webview
                if target_split is not None and hasattr(target_split, 'adjustSubviews'):
                    try:
                        target_split.adjustSubviews()
                    except Exception:
                        pass
            return
        if split_view is not None and wrapper.superview() is split_view and hasattr(split_view, 'replaceSubview_with_'):
            if cur_frame is not None:
                webview.setFrame_(cur_frame)
            if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                webview.setAutoresizingMask_(old_mask)
            split_view.replaceSubview_with_(wrapper, webview)
            return
        if ns_window is not None and ns_window.contentView() is wrapper:
            bounds = wrapper.bounds() if hasattr(wrapper, 'bounds') else old_frame
            if bounds is not None:
                webview.setFrame_(bounds)
            if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                webview.setAutoresizingMask_(old_mask)
            ns_window.setContentView_(webview)
            return
        if wrapper.superview() is not None:
            wrapper.removeFromSuperview()

    @objc.python_method
    def _make_icon_button(self, symbol, fallback_title, tooltip, action):
        btn = _set(
            AK.NSButton.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, 24.0, 24.0)),
            setBordered_=False,
            setTitle_='',
            setToolTip_=tooltip,
            setAccessibilityLabel_=tooltip,
            setTarget_=self,
            setAction_=action,
        )
        img = None
        if hasattr(AK.NSImage, 'imageWithSystemSymbolName_accessibilityDescription_'):
            img = AK.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, tooltip)
        if img is not None:
            btn.setImage_(img)
        else:
            btn.setTitle_(fallback_title)
        if hasattr(btn, 'setContentTintColor_') and self._palette:
            btn.setContentTintColor_(self._palette['ink_primary'])
        return btn

    @objc.python_method
    def _make_text_button(self, title, action):
        btn = _set(
            AK.NSButton.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, 64.0, 24.0)),
            setTitle_=title,
            setFont_=AK.NSFont.systemFontOfSize_weight_(12.0, AK.NSFontWeightMedium),
            setTarget_=self,
            setAction_=action,
            setAccessibilityLabel_=title,
        )
        if hasattr(AK, 'NSBezelStyleRounded') and hasattr(btn, 'setBezelStyle_'):
            btn.setBezelStyle_(AK.NSBezelStyleRounded)
        return btn

    @objc.python_method
    def install_into_window(self):
        if self.installed:
            if self._notify_web:
                self.notify_web_ready()
            return True
        ns_window = getattr(self.browser, 'window', None)
        webview = getattr(self.browser, 'webview', None)
        if ns_window is None or webview is None:
            return False
        docked_outline = None
        if self.parent_host is None and getattr(self.browser, '_native_format', None) is not None:
            cand_outline = self._find_outline()
            if cand_outline is not None and getattr(cand_outline, 'sidebar', None) is not None:
                docked_outline = cand_outline
                host = cand_outline.sidebar
            else:
                host = self._resolve_host()
        else:
            host = self._resolve_host()
        if host is None:
            self._clear_refs()
            return False
        owned_wrapper = False
        wrapped_outline = wrapped_split = wrapped_old_frame = wrapped_old_mask = None
        overlay = None
        try:
            if docked_outline is None and self._is_split_view(host):
                host, owned_wrapper, wrapped_outline, wrapped_split, wrapped_old_frame, wrapped_old_mask = (
                    self._wrap_split_pane(host, webview)
                )
            self._palette = _make_palette()
            overlay = _set(
                _FindOverlayView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, DEFAULT_WIDTH, ROW1_HEIGHT)),
                setHidden_=True,
                setAutoresizingMask_=(AK.NSViewWidthSizable | AK.NSViewMinYMargin)
                if docked_outline is not None else (AK.NSViewMinXMargin | AK.NSViewMinYMargin),
                setAccessibilityLabel_=self.translate('Find in document', '文档内查找'),
            )
            overlay._palette = self._palette
            overlay._controller = self
            overlay._docked = bool(docked_outline is not None)
            if docked_outline is not None:
                if hasattr(overlay, 'setClipsToBounds_'):
                    overlay.setClipsToBounds_(True)
                if hasattr(overlay, 'setWantsLayer_'):
                    overlay.setWantsLayer_(True)
                search_pill = _FieldPillView.alloc().initWithFrame_(NSMakeRect(12.0, 84.0, 216.0, 30.0))
                search_pill._palette = self._palette
                search_pill._controller = self
                search_pill._field_kind = 'find'
                search_pill._icon = _symbol(('magnifyingglass',), size=12.0, weight=0.0)
                search_pill._focused = False
                search_pill._hovered = False
                search_pill._count_rect = None
                search_pill._count_zero = False

                replace_pill = _FieldPillView.alloc().initWithFrame_(NSMakeRect(12.0, 48.0, 216.0, 30.0))
                replace_pill._palette = self._palette
                replace_pill._controller = self
                replace_pill._field_kind = 'replace'
                replace_pill._icon = _symbol(('arrow.2.squarepath', 'arrow.triangle.2.circlepath'), size=11.5, weight=0.0)
                replace_pill._focused = False
                replace_pill._hovered = False

                search = _set(
                    AK.NSTextField.alloc().initWithFrame_(NSMakeRect(27.0, 4.5, 150.0, 18.0)),
                    setBordered_=False,
                    setBezeled_=False,
                    setDrawsBackground_=False,
                    setBackgroundColor_=AK.NSColor.clearColor(),
                    setFont_=AK.NSFont.systemFontOfSize_weight_(12.5, AK.NSFontWeightRegular),
                    setTextColor_=self._palette['ink_primary'],
                    setDelegate_=self,
                    setTarget_=self,
                    setAction_='performSearchFieldAction:',
                    setAccessibilityLabel_=self._labels['findPlaceholder'],
                )
                if hasattr(AK, 'NSFocusRingTypeNone') and hasattr(search, 'setFocusRingType_'):
                    search.setFocusRingType_(AK.NSFocusRingTypeNone)
                if hasattr(search, 'setUsesSingleLineMode_'):
                    search.setUsesSingleLineMode_(True)
                if hasattr(search, 'cell') and search.cell() is not None:
                    if hasattr(search.cell(), 'setScrollable_'):
                        search.cell().setScrollable_(True)
                    if hasattr(search.cell(), 'setWraps_'):
                        search.cell().setWraps_(False)
                _set_placeholder(search, self._labels['findPlaceholder'], self._palette['ink_placeholder'], 12.5)

                count = _set(
                    AK.NSTextField.labelWithString_(''),
                    setFrame_=NSMakeRect(140.0, 7.0, 40.0, 16.0),
                    setFont_=AK.NSFont.monospacedDigitSystemFontOfSize_weight_(10.5, getattr(AK, 'NSFontWeightMedium', 0.23))
                    if hasattr(AK.NSFont, 'monospacedDigitSystemFontOfSize_weight_')
                    else AK.NSFont.systemFontOfSize_weight_(10.5, getattr(AK, 'NSFontWeightMedium', 0.23)),
                    setTextColor_=self._palette['ink_secondary'],
                    setSelectable_=False,
                    setHidden_=True,
                )
                if hasattr(AK, 'NSTextAlignmentCenter') and hasattr(count, 'setAlignment_'):
                    count.setAlignment_(AK.NSTextAlignmentCenter)

                def _make_flat(frame, symbol_names, tooltip, action, *, variant='pill', radius=7.0, title='', sym_size=10.5, sym_weight=0.23):
                    btn = _FlatPillButton.alloc().initWithFrame_(frame)
                    _set(
                        btn,
                        setBordered_=False,
                        setTitle_=title,
                        setToolTip_=tooltip,
                        setAccessibilityLabel_=tooltip,
                        setTarget_=self,
                        setAction_=action,
                    )
                    btn._palette = self._palette
                    btn._variant = variant
                    btn._radius = radius
                    btn._symbol = _symbol(symbol_names, size=sym_size, weight=sym_weight) if symbol_names else None
                    btn._hovered = False
                    btn._pressed = False
                    btn._label_size = 11.5
                    return btn

                section_label = _make_section_label(
                    self.translate('FIND & REPLACE', '查找与替换'), self._palette['section_title'])
                section_label.setFrame_(NSMakeRect(14.0, 144.0, 180.0, 15.0))
                close_btn = _make_flat(NSMakeRect(208.0, 142.0, 20.0, 20.0), ('xmark',), self._labels['closeTitle'],
                                       'performFindClose:', variant='ghost', radius=6.0, sym_size=9.5)
                prev_btn = _make_flat(NSMakeRect(12.0, 16.0, 24.0, 24.0), ('chevron.up',), self._labels['prevTitle'],
                                      'performFindPrev:', variant='pill', radius=7.0)
                next_btn = _make_flat(NSMakeRect(40.0, 16.0, 24.0, 24.0), ('chevron.down',), self._labels['nextTitle'],
                                      'performFindNext:', variant='pill', radius=7.0)
                prev_btn.setEnabled_(False)
                next_btn.setEnabled_(False)

                replace_field = _set(
                    AK.NSTextField.alloc().initWithFrame_(NSMakeRect(27.0, 6.0, 180.0, 18.0)),
                    setBordered_=False,
                    setBezeled_=False,
                    setDrawsBackground_=False,
                    setBackgroundColor_=AK.NSColor.clearColor(),
                    setFont_=AK.NSFont.systemFontOfSize_weight_(12.5, AK.NSFontWeightRegular),
                    setTextColor_=self._palette['ink_primary'],
                    setDelegate_=self,
                    setAccessibilityLabel_=self._labels['replacePlaceholder'],
                )
                if hasattr(AK, 'NSFocusRingTypeNone') and hasattr(replace_field, 'setFocusRingType_'):
                    replace_field.setFocusRingType_(AK.NSFocusRingTypeNone)
                if hasattr(replace_field, 'setUsesSingleLineMode_'):
                    replace_field.setUsesSingleLineMode_(True)
                if hasattr(replace_field, 'cell') and replace_field.cell() is not None:
                    if hasattr(replace_field.cell(), 'setScrollable_'):
                        replace_field.cell().setScrollable_(True)
                    if hasattr(replace_field.cell(), 'setWraps_'):
                        replace_field.cell().setWraps_(False)
                _set_placeholder(replace_field, self._labels['replacePlaceholder'], self._palette['ink_placeholder'], 12.5)

                if hasattr(search, 'setNextKeyView_'):
                    search.setNextKeyView_(replace_field)
                if hasattr(replace_field, 'setNextKeyView_'):
                    replace_field.setNextKeyView_(search)

                replace_btn = _make_flat(NSMakeRect(92.0, 16.0, 56.0, 24.0), None, self._labels['replace'],
                                         'performReplaceOne:', variant='pill', radius=7.0, title=self._labels['replace'])
                replace_all_btn = _make_flat(NSMakeRect(152.0, 16.0, 76.0, 24.0), None, self._labels['replaceAll'],
                                             'performReplaceAll:', variant='accent', radius=7.0, title=self._labels['replaceAll'])
                self._full_replace_all_title = self._labels['replaceAll']
                replace_btn.setEnabled_(False)
                replace_all_btn.setEnabled_(False)

                search_pill.addSubview_(search)
                search_pill.addSubview_(count)
                replace_pill.addSubview_(replace_field)
                for view in (section_label, close_btn, search_pill, replace_pill,
                             prev_btn, next_btn, replace_btn, replace_all_btn):
                    if hasattr(view, 'setAutoresizingMask_'):
                        view.setAutoresizingMask_(getattr(AK, 'NSViewMinYMargin', 8))
                    overlay.addSubview_(view)
            else:
                section_label = None
                search_pill = replace_pill = None
                if hasattr(overlay, 'setWantsLayer_'):
                    overlay.setWantsLayer_(True)
                if hasattr(overlay, 'layer'):
                    layer = overlay.layer()
                    if layer is not None:
                        if hasattr(layer, 'setShadowOpacity_'):
                            layer.setShadowOpacity_(0.16)
                        if hasattr(layer, 'setShadowRadius_'):
                            layer.setShadowRadius_(10.0)
                        if hasattr(layer, 'setShadowOffset_'):
                            layer.setShadowOffset_(Foundation.NSMakeSize(0.0, -2.0))

                search = _set(
                    AK.NSSearchField.alloc().initWithFrame_(NSMakeRect(8.0, 7.0, 176.0, 24.0)),
                    setPlaceholderString_=self._labels['findPlaceholder'],
                    setFont_=AK.NSFont.systemFontOfSize_weight_(13.0, AK.NSFontWeightRegular),
                    setDelegate_=self,
                    setTarget_=self,
                    setAction_='performSearchFieldAction:',
                    setAccessibilityLabel_=self._labels['findPlaceholder'],
                )
                if hasattr(search, 'setSendsSearchStringImmediately_'):
                    search.setSendsSearchStringImmediately_(False)
                if hasattr(search, 'setSendsWholeSearchString_'):
                    search.setSendsWholeSearchString_(True)

                count = _set(
                    AK.NSTextField.labelWithString_(''),
                    setFrame_=NSMakeRect(190.0, 11.0, 44.0, 16.0),
                    setFont_=AK.NSFont.monospacedDigitSystemFontOfSize_weight_(11.5, AK.NSFontWeightRegular)
                    if hasattr(AK.NSFont, 'monospacedDigitSystemFontOfSize_weight_')
                    else AK.NSFont.systemFontOfSize_weight_(11.5, AK.NSFontWeightRegular),
                    setTextColor_=self._palette['ink_muted'],
                    setSelectable_=False,
                )
                if hasattr(AK, 'NSTextAlignmentRight') and hasattr(count, 'setAlignment_'):
                    count.setAlignment_(AK.NSTextAlignmentRight)

                prev_btn = self._make_icon_button('chevron.up', '▲', self._labels['prevTitle'], 'performFindPrev:')
                next_btn = self._make_icon_button('chevron.down', '▼', self._labels['nextTitle'], 'performFindNext:')
                close_btn = self._make_icon_button('xmark', '✕', self._labels['closeTitle'], 'performFindClose:')
                prev_btn.setEnabled_(False)
                next_btn.setEnabled_(False)

                replace_field = _set(
                    AK.NSTextField.alloc().initWithFrame_(NSMakeRect(8.0, 7.0, 176.0, 24.0)),
                    setPlaceholderString_=self._labels['replacePlaceholder'],
                    setFont_=AK.NSFont.systemFontOfSize_weight_(13.0, AK.NSFontWeightRegular),
                    setDelegate_=self,
                    setHidden_=True,
                    setAccessibilityLabel_=self._labels['replacePlaceholder'],
                )
                replace_btn = self._make_text_button(self._labels['replace'], 'performReplaceOne:')
                replace_all_btn = self._make_text_button(self._labels['replaceAll'], 'performReplaceAll:')
                replace_btn.setHidden_(True)
                replace_all_btn.setHidden_(True)
                replace_btn.setEnabled_(False)
                replace_all_btn.setEnabled_(False)

                for view in (search, count, prev_btn, next_btn, close_btn,
                             replace_field, replace_btn, replace_all_btn):
                    overlay.addSubview_(view)

            if hasattr(host, 'addSubview_positioned_relativeTo_'):
                host.addSubview_positioned_relativeTo_(overlay, getattr(AK, 'NSWindowAbove', 1), None)
            else:
                host.addSubview_(overlay)

            self.host_view = host
            self._docked_outline = docked_outline
            self._owned_wrapper = owned_wrapper
            self._wrapped_outline = wrapped_outline
            self._wrapped_split = wrapped_split
            self._wrapped_old_frame = wrapped_old_frame
            self._wrapped_old_mask = wrapped_old_mask
            self.overlay = overlay
            self._search_pill = search_pill
            self._replace_pill = replace_pill
            self.search_field = search
            self.count_label = count
            self.prev_button = prev_btn
            self.next_button = next_btn
            self.close_button = close_btn
            self.section_label = section_label
            self.replace_field = replace_field
            self.replace_button = replace_btn
            self.replace_all_button = replace_all_btn
            self.installed = True
            self._start_frame_observers(host, webview)
            self._layout()
            if self._notify_web:
                self.notify_web_ready()
            return True
        except Exception:
            logging.exception('native find overlay installation failed')
            self._stop_frame_observers()
            if overlay is not None:
                overlay._controller = None
                if overlay.superview() is not None:
                    overlay.removeFromSuperview()
            if owned_wrapper:
                self._restore_wrapped_pane(
                    host, webview, outline=wrapped_outline, split_view=wrapped_split,
                    old_frame=wrapped_old_frame, old_mask=wrapped_old_mask,
                )
            self.installed = False
            self._docked_outline = None
            self.host_view = self.overlay = None
            self._owned_wrapper = False
            self._wrapped_outline = self._wrapped_split = None
            self._wrapped_old_frame = self._wrapped_old_mask = None
            self._clear_refs()
            return False

    @objc.python_method
    def _start_frame_observers(self, host, webview):
        notif_name = getattr(AK, 'NSViewFrameDidChangeNotification', None)
        center_cls = getattr(Foundation, 'NSNotificationCenter', None)
        if not notif_name or center_cls is None or not hasattr(center_cls, 'defaultCenter'):
            return
        center = center_cls.defaultCenter()
        seen = []
        for view in (webview, host):
            if view is None or any(v is view for v in seen):
                continue
            seen.append(view)
            if hasattr(view, 'setPostsFrameChangedNotifications_'):
                view.setPostsFrameChangedNotifications_(True)
            center.addObserver_selector_name_object_(
                self, 'handleAnchorFrameDidChange:', notif_name, view
            )
        self._observed_views = seen

    @objc.python_method
    def _stop_frame_observers(self):
        if not self._observed_views:
            return
        center_cls = getattr(Foundation, 'NSNotificationCenter', None)
        if center_cls is not None and hasattr(center_cls, 'defaultCenter'):
            center = center_cls.defaultCenter()
            notif_name = getattr(AK, 'NSViewFrameDidChangeNotification', None)
            for view in self._observed_views:
                if notif_name and hasattr(center, 'removeObserver_name_object_'):
                    center.removeObserver_name_object_(self, notif_name, view)
                elif hasattr(center, 'removeObserver_'):
                    center.removeObserver_(self)
        self._observed_views = []

    def handleAnchorFrameDidChange_(self, notification):
        if self.installed:
            self._layout()

    @objc.python_method
    def uninstall(self):
        self._stop_frame_observers()
        if self.search_field is not None:
            _set(self.search_field, setDelegate_=None, setTarget_=None)
        if self.replace_field is not None:
            self.replace_field.setDelegate_(None)
        for btn in (self.prev_button, self.next_button, self.close_button,
                    self.replace_button, self.replace_all_button):
            if btn is not None:
                btn.setTarget_(None)
        if self.overlay is not None:
            self.overlay._controller = None
            self.overlay.removeFromSuperview()
        if self._owned_wrapper and self.host_view is not None:
            webview = getattr(self.browser, 'webview', None)
            self._restore_wrapped_pane(
                self.host_view, webview,
                outline=self._wrapped_outline, split_view=self._wrapped_split,
                old_frame=self._wrapped_old_frame, old_mask=self._wrapped_old_mask,
            )
        self.installed = False
        self._visible = False
        self._disabled = False
        self._focused_field = None
        self._owned_wrapper = False
        self._wrapped_outline = self._wrapped_split = None
        self._wrapped_old_frame = self._wrapped_old_mask = None
        if self._docked_outline is not None:
            if hasattr(self._docked_outline, 'set_top_panel_height'):
                self._docked_outline.set_top_panel_height(0.0)
            self._docked_outline = None
        self.host_view = self.overlay = None
        self.section_label = None
        self._clear_refs()

    @objc.python_method
    def notify_web_ready(self):
        webview = getattr(self.browser, 'webview', None)
        if webview is not None:
            webview.evaluateJavaScript_completionHandler_(_build_ready_js(), None)

    @objc.python_method
    def _anchor_rect(self):
        bounds = self.host_view.bounds()
        ax = float(bounds.origin.x)
        ay = float(bounds.origin.y)
        aw = max(0.0, float(bounds.size.width))
        ah = max(0.0, float(bounds.size.height))
        webview = getattr(self.browser, 'webview', None)
        if webview is None or not hasattr(self.host_view, 'convertRect_fromView_') or not hasattr(webview, 'bounds'):
            return ax, ay, aw, ah
        try:
            host_win = self.host_view.window() if hasattr(self.host_view, 'window') else None
            web_win = webview.window() if hasattr(webview, 'window') else None
            if host_win is not None and web_win is not None and host_win is not web_win:
                return ax, ay, aw, ah
            rect = self.host_view.convertRect_fromView_(webview.bounds(), webview)
            rx = float(rect.origin.x)
            ry = float(rect.origin.y)
            rw = max(0.0, float(rect.size.width))
            rh = max(0.0, float(rect.size.height))
            if rw > 0.0 and rh > 0.0:
                if aw > 0.0 and ah > 0.0:
                    ix0 = max(ax, rx)
                    iy0 = max(ay, ry)
                    ix1 = min(ax + aw, rx + rw)
                    iy1 = min(ay + ah, ry + rh)
                    if ix1 > ix0 and iy1 > iy0:
                        return ix0, iy0, ix1 - ix0, iy1 - iy0
                    return ax, ay, aw, ah
                return rx, ry, rw, rh
        except Exception:
            pass
        return ax, ay, aw, ah

    @objc.python_method
    def _layout(self):
        if not self.installed or self.overlay is None or self.host_view is None:
            return
        if self._docked_outline is not None:
            hb = self.host_view.bounds()
            width = max(168.0, float(hb.size.width))
            host_h = float(hb.size.height)
            height = SIDEBAR_PANEL_HEIGHT
            top_in = self._docked_outline.top_inset() if hasattr(self._docked_outline, 'top_inset') else 52.0
            y = max(0.0, host_h - top_in - height)
            self.overlay.setFrame_(NSMakeRect(0.0, round(y, 1), round(width, 1), height))

            pad = 12.0
            inner_w = max(144.0, width - 2.0 * pad)
            # Section header row: quiet FIND & REPLACE title + right-aligned close button
            self.close_button.setFrame_(NSMakeRect(width - pad - 20.0, 142.0, 20.0, 20.0))
            if self.section_label is not None:
                self.section_label.setFrame_(NSMakeRect(14.0, 144.0, max(40.0, width - pad - 38.0), 15.0))

            # Row 1: Search pill (30pt, y=108; no close button inside)
            if self._search_pill is not None:
                self._search_pill.setFrame_(NSMakeRect(pad, 108.0, inner_w, 30.0))
                count_txt = str(self.count_label.stringValue() or '').strip()
                if count_txt:
                    cw = max(28.0, min(64.0, _measure_ns_text(count_txt, 10.5, 0.23) + 10.0))
                    cx = inner_w - 8.0 - cw
                    c_rect = NSMakeRect(cx, 7.0, cw, 16.0)
                    self.count_label.setFrame_(c_rect)
                    self.count_label.setHidden_(False)
                    is_zero = count_txt.startswith('0/') or count_txt == '0'
                    self.count_label.setTextColor_(
                        self._palette['count_zero_ink'] if is_zero else self._palette['ink_secondary'])
                    self._search_pill._count_rect = c_rect
                    self._search_pill._count_zero = is_zero
                    text_right = cx - 4.0
                else:
                    self.count_label.setHidden_(True)
                    self._search_pill._count_rect = None
                    self._search_pill._count_zero = False
                    text_right = inner_w - 10.0
                self.search_field.setFrame_(NSMakeRect(27.0, 4.5, max(36.0, text_right - 27.0), 18.0))
                self._search_pill.setNeedsDisplay_(True)

            # Row 2: Replace pill (30pt, y=70 -> 8pt gap)
            if self._replace_pill is not None:
                self._replace_pill.setFrame_(NSMakeRect(pad, 70.0, inner_w, 30.0))
                self.replace_field.setFrame_(NSMakeRect(27.0, 4.5, max(48.0, inner_w - 36.0), 18.0))
                self._replace_pill.setNeedsDisplay_(True)

            # Row 3: Unified action row (24pt, y=36 -> 10pt gap above, 18pt to hairline)
            self.prev_button.setFrame_(NSMakeRect(pad, 36.0, 24.0, 24.0))
            self.next_button.setFrame_(NSMakeRect(pad + 28.0, 36.0, 24.0, 24.0))
            avail = max(48.0, inner_w - 58.0)
            rep_title = self._labels['replace']
            all_title = getattr(self, '_full_replace_all_title', self._labels['replaceAll'])
            fsize = 11.5
            pad_x = 10.0
            rep_w = round(_measure_ns_text(rep_title, fsize, 0.23) + 2.0 * pad_x, 1)
            all_w = round(_measure_ns_text(all_title, fsize, 0.23) + 2.0 * pad_x, 1)
            if rep_w + 4.0 + all_w > avail:
                fsize = 11.0
                pad_x = 6.0
                rep_w = round(_measure_ns_text(rep_title, fsize, 0.23) + 2.0 * pad_x, 1)
                all_w = round(_measure_ns_text(all_title, fsize, 0.23) + 2.0 * pad_x, 1)
            if rep_w + 4.0 + all_w > avail:
                all_title = self.translate('All', '全部')
                all_w = round(_measure_ns_text(all_title, fsize, 0.23) + 2.0 * pad_x, 1)
            if rep_w + 4.0 + all_w > avail:
                ratio = max(0.3, (avail - 4.0) / max(1.0, rep_w + all_w))
                rep_w = max(24.0, round(rep_w * ratio, 1))
                all_w = max(24.0, round((avail - 4.0) - rep_w, 1))
            self.replace_button._label_size = fsize
            self.replace_all_button._label_size = fsize
            self.replace_button.setTitle_(rep_title)
            self.replace_all_button.setTitle_(all_title)
            self.replace_all_button.setToolTip_(self._full_replace_all_title)
            self.replace_all_button.setAccessibilityLabel_(self._full_replace_all_title)
            all_x = width - pad - all_w
            rep_x = all_x - 4.0 - rep_w
            self.replace_button.setHidden_(False)
            self.replace_all_button.setHidden_(False)
            self.replace_button.setFrame_(NSMakeRect(round(rep_x, 1), 36.0, rep_w, 24.0))
            self.replace_all_button.setFrame_(NSMakeRect(round(all_x, 1), 36.0, all_w, 24.0))
            return
        anchor_x, anchor_y, anchor_w, anchor_h = self._anchor_rect()

        rep_w = _measure_button_width(self._labels['replace'], 56.0, 118.0)
        rep_all_w = _measure_button_width(self._labels['replaceAll'], 74.0, 138.0)
        desired_w = DEFAULT_WIDTH
        if self._source:
            # Ensure localized Replace / Replace All labels fit comfortably beside replace field.
            needed_w = 8.0 + 132.0 + 6.0 + rep_w + 6.0 + rep_all_w + 8.0
            desired_w = max(DEFAULT_WIDTH, needed_w)
        max_avail = max(MIN_WIDTH, anchor_w - (RIGHT_MARGIN + EDGE_PADDING)) if anchor_w > 0 else desired_w
        width = min(desired_w, max_avail) if anchor_w > 0 else desired_w
        height = TWO_ROW_HEIGHT if self._source else ROW1_HEIGHT

        x = anchor_x + max(EDGE_PADDING, anchor_w - RIGHT_MARGIN - width)
        # Non-flipped Cocoa coordinates: y=0 is bottom, top edge is anchor_y + anchor_h - TOP_MARGIN - top_offset.
        if hasattr(self.host_view, 'isFlipped') and self.host_view.isFlipped():
            y = anchor_y + TOP_MARGIN + self._top_offset
        else:
            y = max(anchor_y + EDGE_PADDING, anchor_y + anchor_h - TOP_MARGIN - self._top_offset - height)
        self.overlay.setFrame_(NSMakeRect(round(x, 1), round(y, 1), round(width, 1), round(height, 1)))

        row1_y = (height - ROW1_HEIGHT + 7.0) if not (hasattr(self.overlay, 'isFlipped') and self.overlay.isFlipped()) else 7.0
        btn_w, gap, pad = 24.0, 4.0, 8.0
        count_w = 42.0
        right_x = width - pad
        close_x = right_x - btn_w
        next_x = close_x - gap - btn_w
        prev_x = next_x - gap - btn_w
        count_x = prev_x - gap - count_w
        search_w = max(96.0, count_x - gap - pad)

        self.search_field.setFrame_(NSMakeRect(pad, row1_y, search_w, 24.0))
        self.count_label.setFrame_(NSMakeRect(count_x, row1_y + 4.0, count_w, 16.0))
        self.prev_button.setFrame_(NSMakeRect(prev_x, row1_y, btn_w, 24.0))
        self.next_button.setFrame_(NSMakeRect(next_x, row1_y, btn_w, 24.0))
        self.close_button.setFrame_(NSMakeRect(close_x, row1_y, btn_w, 24.0))

        self.replace_field.setHidden_(not self._source)
        self.replace_button.setHidden_(not self._source)
        self.replace_all_button.setHidden_(not self._source)
        if self._source:
            row2_y = 7.0 if not (hasattr(self.overlay, 'isFlipped') and self.overlay.isFlipped()) else (ROW1_HEIGHT + 4.0)
            rep_all_x = width - pad - rep_all_w
            rep_x = rep_all_x - 6.0 - rep_w
            rep_field_w = max(84.0, rep_x - 6.0 - pad)
            self.replace_field.setFrame_(NSMakeRect(pad, row2_y, rep_field_w, 24.0))
            self.replace_button.setFrame_(NSMakeRect(rep_x, row2_y, rep_w, 24.0))
            self.replace_all_button.setFrame_(NSMakeRect(rep_all_x, row2_y, rep_all_w, 24.0))

    @objc.python_method
    def has_native_focus(self):
        if not self.installed or self.overlay is None or self.overlay.isHidden():
            return False
        ns_window = getattr(self.browser, 'window', None)
        if ns_window is None or not hasattr(ns_window, 'firstResponder'):
            return self._focused_field is not None
        resp = ns_window.firstResponder()
        if resp is None:
            return False
        if resp is self.search_field or resp is self.replace_field or resp is self.overlay:
            return True
        if hasattr(resp, 'delegate'):
            deleg = resp.delegate()
            if deleg is self.search_field or deleg is self.replace_field:
                return True
        if hasattr(resp, 'isDescendantOf_'):
            try:
                return bool(resp.isDescendantOf_(self.overlay))
            except Exception:
                return False
        return self._focused_field is not None

    @objc.python_method
    def _sync_pill_focus(self, focused):
        if self._search_pill is not None:
            self._search_pill._focused = (focused == 'find')
            self._search_pill.setNeedsDisplay_(True)
        if self._replace_pill is not None:
            self._replace_pill._focused = (focused == 'replace')
            self._replace_pill.setNeedsDisplay_(True)

    @objc.python_method
    def focus_field(self, which='find', select_all=False):
        if not self.installed or self.overlay is None or self._disabled:
            return False
        target = self.replace_field if (which == 'replace' and (self._source or self._docked_outline is not None)) else self.search_field
        if target is None or target.isHidden():
            return False
        ns_window = getattr(self.browser, 'window', None)
        if ns_window is not None and hasattr(ns_window, 'makeFirstResponder_'):
            ns_window.makeFirstResponder_(target)
        self._focused_field = 'replace' if target is self.replace_field else 'find'
        self._sync_pill_focus(self._focused_field)
        if select_all and hasattr(target, 'currentEditor'):
            editor = target.currentEditor()
            if editor is not None and hasattr(editor, 'selectAll_'):
                editor.selectAll_(None)
        self._dispatch('focus', self._focused_field)
        return True

    @objc.python_method
    def _restore_webview_focus(self):
        self._focused_field = None
        self._sync_pill_focus(None)
        ns_window = getattr(self.browser, 'window', None)
        webview = getattr(self.browser, 'webview', None)
        if ns_window is not None and webview is not None and hasattr(ns_window, 'makeFirstResponder_'):
            ns_window.makeFirstResponder_(webview)

    @objc.python_method
    def _apply_labels(self, labels):
        self._labels.update(labels)
        if not self.installed:
            return
        if self._docked_outline is not None:
            _set_placeholder(self.search_field, self._labels['findPlaceholder'], self._palette['ink_placeholder'], 12.5)
            _set_placeholder(self.replace_field, self._labels['replacePlaceholder'], self._palette['ink_placeholder'], 12.5)
            self._full_replace_all_title = self._labels['replaceAll']
        else:
            self.search_field.setPlaceholderString_(self._labels['findPlaceholder'])
            self.replace_field.setPlaceholderString_(self._labels['replacePlaceholder'])
        self.search_field.setAccessibilityLabel_(self._labels['findPlaceholder'])
        self.replace_field.setAccessibilityLabel_(self._labels['replacePlaceholder'])
        self.replace_button.setTitle_(self._labels['replace'])
        self.replace_button.setAccessibilityLabel_(self._labels['replace'])
        self.replace_all_button.setTitle_(self._labels['replaceAll'])
        self.replace_all_button.setAccessibilityLabel_(self._labels['replaceAll'])
        for btn, key in ((self.prev_button, 'prevTitle'),
                         (self.next_button, 'nextTitle'),
                         (self.close_button, 'closeTitle')):
            btn.setToolTip_(self._labels[key])
            btn.setAccessibilityLabel_(self._labels[key])

    @objc.python_method
    def _apply_enabled_state(self):
        if not self.installed:
            return
        enabled = not self._disabled
        matches_enabled = enabled and self._has_matches
        self.search_field.setEnabled_(enabled)
        self.replace_field.setEnabled_(enabled and self._can_replace)
        self.prev_button.setEnabled_(matches_enabled)
        self.next_button.setEnabled_(matches_enabled)
        self.close_button.setEnabled_(enabled)
        self.replace_button.setEnabled_(matches_enabled and self._can_replace)
        self.replace_all_button.setEnabled_(matches_enabled and self._can_replace)

    @objc.python_method
    def _apply_state(self, state):
        if not self.installed:
            return
        self._syncing = True
        try:
            was_visible = self._visible
            needs_layout = False
            enabled_dirty = False
            if 'labels' in state:
                self._apply_labels(state['labels'])
                needs_layout = True
            if 'source' in state and state['source'] != self._source:
                self._source = state['source']
                needs_layout = True
            if 'topOffset' in state and state['topOffset'] != self._top_offset:
                self._top_offset = state['topOffset']
                needs_layout = True
            if 'query' in state and self.search_field.stringValue() != state['query']:
                self.search_field.setStringValue_(state['query'])
            if 'replace' in state and self.replace_field.stringValue() != state['replace']:
                self.replace_field.setStringValue_(state['replace'])
            if 'countText' in state:
                self.count_label.setStringValue_(state['countText'])
                if self._docked_outline is not None:
                    needs_layout = True
            if 'hasMatches' in state:
                self._has_matches = state['hasMatches']
                enabled_dirty = True
            if 'canReplace' in state:
                self._can_replace = state['canReplace']
                enabled_dirty = True
            if 'disabled' in state:
                was_disabled = self._disabled
                self._disabled = state['disabled']
                enabled_dirty = True
                if self._disabled and not was_disabled and self.has_native_focus():
                    self._restore_webview_focus()
                    self._dispatch('focus', None)
            if enabled_dirty:
                self._apply_enabled_state()
            if 'visible' in state:
                self._visible = state['visible']
                vis_changed = (self._visible != was_visible)
                if vis_changed:
                    self._anim_token += 1
                    token = self._anim_token
                    if self._docked_outline is not None:
                        hb = self.host_view.bounds()
                        width = max(168.0, float(hb.size.width))
                        host_h = float(hb.size.height)
                        top_in = self._docked_outline.top_inset() if hasattr(self._docked_outline, 'top_inset') else 52.0
                        top_y = max(0.0, host_h - top_in)
                        end_frame = NSMakeRect(0.0, round(top_y - SIDEBAR_PANEL_HEIGHT, 1), round(width, 1), SIDEBAR_PANEL_HEIGHT)
                        collapsed_frame = NSMakeRect(0.0, round(top_y, 1), round(width, 1), 0.0)
                        sidebar_hidden = (
                            getattr(self._docked_outline, 'sidebar', None) is not None
                            and self._docked_outline.sidebar.isHidden()
                        )
                        if self._visible:
                            self._layout()
                            needs_layout = False
                            if sidebar_hidden:
                                if hasattr(self._docked_outline, 'set_top_panel_height'):
                                    self._docked_outline.set_top_panel_height(SIDEBAR_PANEL_HEIGHT, animate=False)
                                self.overlay.setFrame_(end_frame)
                                if hasattr(self.overlay, 'setAlphaValue_'):
                                    self.overlay.setAlphaValue_(1.0)
                                self.overlay.setHidden_(False)
                                self._docked_outline.sync({'sidebar': True})
                            else:
                                self.overlay.setFrame_(collapsed_frame)
                                if hasattr(self.overlay, 'setAlphaValue_'):
                                    self.overlay.setAlphaValue_(0.0)
                                self.overlay.setHidden_(False)
                                if hasattr(self._docked_outline, 'set_top_panel_height'):
                                    self._docked_outline.set_top_panel_height(SIDEBAR_PANEL_HEIGHT, animate=True, duration=0.20)

                                def _run_dshow(use_anim):
                                    native_motion.anim(self.overlay, use_anim).setFrame_(end_frame)
                                    if hasattr(self.overlay, 'setAlphaValue_'):
                                        native_motion.anim(self.overlay, use_anim).setAlphaValue_(1.0)

                                def _done_dshow():
                                    if self._anim_token != token or not self.installed:
                                        return
                                    self.overlay.setFrame_(end_frame)
                                    if hasattr(self.overlay, 'setAlphaValue_'):
                                        self.overlay.setAlphaValue_(1.0)

                                native_motion.animate(0.20, _run_dshow, _done_dshow, allow_animate=True)
                        else:
                            if hasattr(self._docked_outline, 'set_top_panel_height'):
                                self._docked_outline.set_top_panel_height(0.0, animate=True, duration=0.16)

                            def _run_dhide(use_anim):
                                native_motion.anim(self.overlay, use_anim).setFrame_(collapsed_frame)
                                if hasattr(self.overlay, 'setAlphaValue_'):
                                    native_motion.anim(self.overlay, use_anim).setAlphaValue_(0.0)

                            def _done_dhide():
                                if self._anim_token != token or not self.installed:
                                    return
                                if not self._visible:
                                    self.overlay.setHidden_(True)
                                    if hasattr(self.overlay, 'setAlphaValue_'):
                                        self.overlay.setAlphaValue_(1.0)
                                    self.overlay.setFrame_(end_frame)

                            native_motion.animate(0.16, _run_dhide, _done_dhide, allow_animate=True)
                    else:
                        if self._visible:
                            self._layout()
                            needs_layout = False
                            ef = self.overlay.frame()
                            sf = NSMakeRect(ef.origin.x, ef.origin.y + 6.0, ef.size.width, ef.size.height)
                            self.overlay.setFrame_(sf)
                            if hasattr(self.overlay, 'setAlphaValue_'):
                                self.overlay.setAlphaValue_(0.0)
                            self.overlay.setHidden_(False)

                            def _run_fshow(use_anim):
                                native_motion.anim(self.overlay, use_anim).setFrame_(ef)
                                if hasattr(self.overlay, 'setAlphaValue_'):
                                    native_motion.anim(self.overlay, use_anim).setAlphaValue_(1.0)

                            def _done_fshow():
                                if self._anim_token != token or not self.installed:
                                    return
                                self.overlay.setFrame_(ef)
                                if hasattr(self.overlay, 'setAlphaValue_'):
                                    self.overlay.setAlphaValue_(1.0)

                            native_motion.animate(0.20, _run_fshow, _done_fshow, allow_animate=True)
                        else:
                            ef = self.overlay.frame()
                            sf = NSMakeRect(ef.origin.x, ef.origin.y + 6.0, ef.size.width, ef.size.height)

                            def _run_fhide(use_anim):
                                native_motion.anim(self.overlay, use_anim).setFrame_(sf)
                                if hasattr(self.overlay, 'setAlphaValue_'):
                                    native_motion.anim(self.overlay, use_anim).setAlphaValue_(0.0)

                            def _done_fhide():
                                if self._anim_token != token or not self.installed:
                                    return
                                if not self._visible:
                                    self.overlay.setHidden_(True)
                                    if hasattr(self.overlay, 'setAlphaValue_'):
                                        self.overlay.setAlphaValue_(1.0)
                                    self.overlay.setFrame_(ef)

                            native_motion.animate(0.16, _run_fhide, _done_fhide, allow_animate=True)
                elif self._visible:
                    needs_layout = True
                if not self._visible and was_visible:
                    self._restore_webview_focus()
                    self._dispatch('focus', None)
            if needs_layout:
                self._layout()
            if self._visible and not self._disabled and state.get('focus') in ('find', 'replace'):
                self.focus_field(state['focus'], select_all=bool(state.get('selectAll')))
        finally:
            self._syncing = False

    @objc.python_method
    def sync(self, state):
        safe = _sanitize_state(state)
        if safe is None:
            return False
        if NSThread.isMainThread():
            self._apply_state(safe)
        else:
            AppHelper.callAfter(self._apply_state, safe)
        return True

    @objc.python_method
    def _dispatch(self, action, value=None):
        if callable(self._on_action):
            self._on_action(action, value)
            return
        js = _build_action_js(action, value)
        webview = getattr(self.browser, 'webview', None)
        if js and webview is not None:
            webview.evaluateJavaScript_completionHandler_(js, None)

    def controlTextDidBeginEditing_(self, notification):
        if self._syncing or self._disabled or notification is None:
            return
        sender = notification.object()
        if sender is self.search_field:
            self._focused_field = 'find'
            self._sync_pill_focus('find')
            self._dispatch('focus', 'find')
        elif sender is self.replace_field:
            self._focused_field = 'replace'
            self._sync_pill_focus('replace')
            self._dispatch('focus', 'replace')

    def controlTextDidEndEditing_(self, notification):
        if self._syncing:
            return
        if not self.has_native_focus():
            self._focused_field = None
            self._sync_pill_focus(None)
            self._dispatch('focus', None)

    def controlTextDidChange_(self, notification):
        if self._syncing or self._disabled or notification is None:
            return
        sender = notification.object()
        if sender is self.search_field:
            self._dispatch('query', str(self.search_field.stringValue() or ''))
        elif sender is self.replace_field:
            self._dispatch('replace_text', str(self.replace_field.stringValue() or ''))

    def control_textView_doCommandBySelector_(self, control, text_view, selector):
        if self._disabled:
            return False
        sel_name = selector.decode('utf-8') if isinstance(selector, bytes) else str(selector or '')
        if sel_name == 'cancelOperation:':
            self._dispatch('close')
            return True
        if sel_name == 'insertNewline:':
            if control is self.search_field:
                app = getattr(AK, 'NSApp', None)
                event = app.currentEvent() if app is not None and hasattr(app, 'currentEvent') else None
                shift = bool(event is not None and (int(event.modifierFlags()) & _SHIFT_MASK))
                self._dispatch('prev' if shift else 'next')
                return True
            if control is self.replace_field:
                self._dispatch('replace', str(self.replace_field.stringValue() or ''))
                return True
        return False

    def performSearchFieldAction_(self, sender):
        if self._syncing or self._disabled:
            return
        # Clear button on NSSearchField fires action with empty string; typing already
        # dispatched via controlTextDidChange_.
        if self.search_field is not None and str(self.search_field.stringValue() or '') == '':
            self._dispatch('query', '')

    def performFindNext_(self, sender):
        if self._disabled:
            return
        self._dispatch('next')

    def performFindPrev_(self, sender):
        if self._disabled:
            return
        self._dispatch('prev')

    def performFindClose_(self, sender):
        if self._disabled:
            return
        self._dispatch('close')

    def performReplaceOne_(self, sender):
        if self._disabled:
            return
        val = str(self.replace_field.stringValue() or '') if self.replace_field is not None else ''
        self._dispatch('replace', val)

    def performReplaceAll_(self, sender):
        if self._disabled:
            return
        val = str(self.replace_field.stringValue() or '') if self.replace_field is not None else ''
        self._dispatch('replace_all', val)


def install(browser, parent=None, *, window=None, translate=lambda en, zh: en,
            notify_web=False, on_action=None):
    """Install a per-window floating AppKit Find/Replace overlay on the document pane."""
    if browser is None or getattr(browser, 'window', None) is None or getattr(browser, 'webview', None) is None:
        return None
    existing = getattr(window, '_native_find', None) if window is not None else getattr(browser, '_native_find', None)
    if existing is not None:
        if notify_web:
            existing._notify_web = True
            if existing.installed:
                existing.notify_web_ready()
        return existing
    ctrl = MDPreviewFindController.alloc().init().configure(
        browser, parent=parent, window=window, translate=translate,
        notify_web=notify_web, on_action=on_action,
    )
    if window is not None:
        window._native_find = ctrl
    browser._native_find = ctrl
    if NSThread.isMainThread():
        return ctrl if ctrl.install_into_window() else None
    AppHelper.callAfter(ctrl.install_into_window)
    return ctrl


def sync(target, state):
    """Synchronize Find/Replace overlay state onto a window's native find controller."""
    ctrl = target if isinstance(target, MDPreviewFindController) else getattr(target, '_native_find', None)
    return False if ctrl is None else ctrl.sync(state)
