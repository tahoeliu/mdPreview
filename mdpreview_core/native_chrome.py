"""AppKit titlebar controls for the production WKWebView document window.

The web surface retains its Markdown/editor pipeline; only window chrome lives
here. All entry points run on AppKit's main thread, never blocking evaluate_js.
"""
import logging

from AppKit import (NSBezierPath, NSButton, NSButtonTypeToggle, NSColor,
                    NSControlStateValueOff, NSControlStateValueOn, NSFont,
                    NSImage, NSLineBreakByTruncatingMiddle, NSMenu,
                    NSMenuItem, NSTextField, NSToolbar, NSToolbarItem,
                    NSToolbarFlexibleSpaceItemIdentifier, NSView,
                    NSWindowTitleHidden)
import AppKit as _AK
from Foundation import NSObject, NSMakePoint, NSMakeRect, NSMakeSize
from PyObjCTools import AppHelper
import objc

# Kept on the pywebview window, rather than globally: each native control targets
# its own document, including when several windows have identical filenames.
_ACTIONS = {
    'sidebar': (None, 'Show or hide outline', '显示或隐藏大纲',
                "if(window.NativeChrome&&typeof NativeChrome.performAction==='function')NativeChrome.performAction('sidebar')"),
    'edit': (None, 'Edit document', '编辑文档',
             "if(window.NativeChrome&&typeof NativeChrome.performAction==='function')NativeChrome.performAction('edit')"),
    'more': ('ellipsis', 'More', '更多', None),
}
_MORE_MENU_ITEMS = (
    ('find', 'magnifyingglass', 'Find…', '查找…', 'f',
     "if(window.NativeChrome&&typeof NativeChrome.performAction==='function')NativeChrome.performAction('find')"),
    None,
    ('copy', 'square.on.square', 'Copy', '复制', '',
     "if(window.NativeChrome&&typeof NativeChrome.performAction==='function')NativeChrome.performAction('copy')"),
    ('export', 'arrow.down.doc', 'Export…', '导出…', '',
     "if(window.NativeChrome&&typeof NativeChrome.performAction==='function')NativeChrome.performAction('export')"),
    ('share', 'square.and.arrow.up', 'Share…', '共享…', '',
     "if(window.NativeChrome&&typeof NativeChrome.performAction==='function')NativeChrome.performAction('share')"),
    None,
    ('settings', 'gearshape', 'Settings…', '设置…', ',',
     "if(window.NativeChrome&&typeof NativeChrome.performAction==='function')NativeChrome.performAction('settings')"),
)
_TOGGLE_ACTIONS = frozenset(('sidebar', 'edit'))
_NEUTRAL_ONLY_TOGGLES = frozenset(('sidebar', 'edit'))
_ITEMS = ['sidebar', 'document', NSToolbarFlexibleSpaceItemIdentifier, 'edit', 'more']

# Match SF toolbar symbol metrics (18x14pt canvas, 1pt stroke, pixel-aligned @2x divider).
_SIDEBAR_ICON_SIZE = (18.0, 14.0)
_SIDEBAR_FRAME_RECT = (2.5, 1.5, 13.0, 11.0)
_SIDEBAR_CORNER_RADIUS = 2.2
_SIDEBAR_DIVIDER_X = 7.0
_SIDEBAR_STROKE_WIDTH = 1.0
_DOC_TITLE_MIN_WIDTH = 100.0
_DOC_TITLE_MAX_WIDTH = 440.0
_DOC_TITLE_HEIGHT = 28.0
_DOC_TITLE_PAD_LEFT = 8.0
_DOC_TITLE_CHEVRON_GAP = 0.0
_DOC_TITLE_CHEVRON_SLOT = 0.0
_DOC_TITLE_PAD_RIGHT = 8.0
_TITLE_FONT_WEIGHT = getattr(_AK, 'NSFontWeightMedium', 0.23)


def _arrow_cursor():
    cls = getattr(_AK, 'NSCursor', None)
    if cls is None or not hasattr(cls, 'arrowCursor'):
        return None
    return cls.arrowCursor()


def _set_arrow_cursor():
    cursor = _arrow_cursor()
    if cursor is not None and hasattr(cursor, 'set'):
        cursor.set()


def _make_title_chevron():
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_('chevron.down', None)
    if img is None:
        return None
    cfg_cls = getattr(_AK, 'NSImageSymbolConfiguration', None)
    if cfg_cls is not None and hasattr(cfg_cls, 'configurationWithPointSize_weight_'):
        try:
            styled = img.imageWithSymbolConfiguration_(
                cfg_cls.configurationWithPointSize_weight_(8.5, _TITLE_FONT_WEIGHT))
            if styled is not None:
                img = styled
        except Exception:
            pass
    if hasattr(img, 'setTemplate_'):
        img.setTemplate_(True)
    return img


class _DocTitleButton(NSView):
    """Non-flipped clickable titlebar filename trigger with subtle hover pill and chevron."""
    def acceptsFirstMouse_(self, event):
        return True

    def resetCursorRects(self):
        cursor = _arrow_cursor()
        if cursor is not None:
            self.addCursorRect_cursor_(self.bounds(), cursor)

    def cursorUpdate_(self, event):
        _set_arrow_cursor()

    def updateTrackingAreas(self):
        objc.super(_DocTitleButton, self).updateTrackingAreas()
        if not hasattr(_AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(_AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(_AK, 'NSTrackingMouseMoved', 0x02)
                | getattr(_AK, 'NSTrackingCursorUpdate', 0x04)
                | getattr(_AK, 'NSTrackingActiveAlways', 0x80)
                | getattr(_AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(_AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def _set_web_arrow(self, active):
        del_obj = getattr(self, '_delegate', None)
        if del_obj is not None and hasattr(del_obj, 'set_web_arrow_cursor'):
            del_obj.set_web_arrow_cursor(self, active)
            return
        browser = getattr(del_obj, 'browser', None) if del_obj is not None else None
        wv = getattr(browser, 'webview', None) if browser is not None else None
        if wv is not None and hasattr(wv, 'evaluateJavaScript_completionHandler_'):
            js = f"document.documentElement.classList.toggle('native-ui-cursor-arrow',{'true' if active else 'false'});"
            try:
                wv.evaluateJavaScript_completionHandler_(js, None)
            except Exception:
                pass

    def mouseEntered_(self, event):
        _set_arrow_cursor()
        self._set_web_arrow(True)
        del_obj = getattr(self, '_delegate', None)
        if del_obj is not None and getattr(del_obj, 'modal_open', False):
            return
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseMoved_(self, event):
        _set_arrow_cursor()

    def mouseExited_(self, event):
        self._set_web_arrow(False)
        self._hovered = False
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        del_obj = getattr(self, '_delegate', None)
        if del_obj is None or getattr(del_obj, 'modal_open', False):
            return
        del_obj.performTitleClick_(self)

    def drawRect_(self, dirty_rect):
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        is_open = bool(getattr(self, '_popover_open', False))
        hovered = bool(getattr(self, '_hovered', False))
        if is_open or hovered:
            dark = False
            try:
                ap = self.effectiveAppearance()
                dark = ap.bestMatchFromAppearancesWithNames_(
                    ['NSAppearanceNameDarkAqua', 'NSAppearanceNameAqua']) == 'NSAppearanceNameDarkAqua'
            except Exception:
                pass
            if dark:
                bg = NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.12 if is_open else 0.08)
                chev_c = NSColor.colorWithSRGBRed_green_blue_alpha_(0.77, 0.77, 0.80, 1.0) if is_open else NSColor.colorWithSRGBRed_green_blue_alpha_(0.60, 0.60, 0.64, 1.0)
            else:
                bg = NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.085 if is_open else 0.055)
                chev_c = NSColor.colorWithSRGBRed_green_blue_alpha_(0.28, 0.28, 0.30, 1.0) if is_open else NSColor.colorWithSRGBRed_green_blue_alpha_(0.43, 0.43, 0.45, 1.0)
            ctx = _AK.NSGraphicsContext.currentContext() if hasattr(_AK, 'NSGraphicsContext') else None
            if ctx is not None:
                _AK.NSGraphicsContext.saveGraphicsState()
                ctx.setCompositingOperation_(getattr(_AK, 'NSCompositingOperationSourceOver', 2))
            bg.setFill()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(0.0, 2.0, w, max(0.0, h - 4.0)), 6.0, 6.0).fill()
            if ctx is not None:
                _AK.NSGraphicsContext.restoreGraphicsState()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _ChromeIconButton(NSButton):
    """Borderless titlebar icon button with restrained hover/pressed pill matching _DocTitleButton."""
    def acceptsFirstMouse_(self, event):
        return True

    def resetCursorRects(self):
        cursor = _arrow_cursor()
        if cursor is not None:
            self.addCursorRect_cursor_(self.bounds(), cursor)

    def cursorUpdate_(self, event):
        _set_arrow_cursor()

    def updateTrackingAreas(self):
        objc.super(_ChromeIconButton, self).updateTrackingAreas()
        if not hasattr(_AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(_AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(_AK, 'NSTrackingMouseMoved', 0x02)
                | getattr(_AK, 'NSTrackingCursorUpdate', 0x04)
                | getattr(_AK, 'NSTrackingActiveAlways', 0x80)
                | getattr(_AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(_AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def _set_web_arrow(self, active):
        del_obj = getattr(self, '_delegate', None)
        if del_obj is not None and hasattr(del_obj, 'set_web_arrow_cursor'):
            del_obj.set_web_arrow_cursor(self, active)

    @objc.python_method
    def _set_base_tint(self, color, accent_active=False):
        self._base_tint = color
        self._accent_active = bool(accent_active)
        self._apply_effective_tint()

    @objc.python_method
    def _apply_effective_tint(self):
        enabled = bool(self.isEnabled())
        hovered = enabled and bool(getattr(self, '_hovered', False))
        accent_active = bool(getattr(self, '_accent_active', False))
        if hovered and not accent_active:
            tint = NSColor.labelColor()
        else:
            tint = getattr(self, '_base_tint', None) or NSColor.secondaryLabelColor()
        self.setContentTintColor_(tint)

    def mouseEntered_(self, event):
        _set_arrow_cursor()
        self._set_web_arrow(True)
        if not self.isEnabled():
            return
        self._hovered = True
        self._apply_effective_tint()
        self.setNeedsDisplay_(True)

    def mouseMoved_(self, event):
        _set_arrow_cursor()

    def mouseExited_(self, event):
        self._set_web_arrow(False)
        self._hovered = False
        self._apply_effective_tint()
        self.setNeedsDisplay_(True)

    def setEnabled_(self, flag):
        objc.super(_ChromeIconButton, self).setEnabled_(flag)
        if not flag:
            self._hovered = False
            self._apply_effective_tint()
            self.setNeedsDisplay_(True)

    def drawRect_(self, dirty_rect):
        enabled = bool(self.isEnabled())
        hovered = enabled and bool(getattr(self, '_hovered', False))
        pressed = enabled and bool(self.isHighlighted())
        if pressed or hovered:
            dark = False
            try:
                ap = self.effectiveAppearance()
                dark = ap.bestMatchFromAppearancesWithNames_(
                    ['NSAppearanceNameDarkAqua', 'NSAppearanceNameAqua']) == 'NSAppearanceNameDarkAqua'
            except Exception:
                pass
            if dark:
                bg = NSColor.colorWithSRGBRed_green_blue_alpha_(1.0, 1.0, 1.0, 0.16 if pressed else 0.10)
            else:
                bg = NSColor.colorWithSRGBRed_green_blue_alpha_(0.0, 0.0, 0.0, 0.11 if pressed else 0.06)
            ctx = _AK.NSGraphicsContext.currentContext() if hasattr(_AK, 'NSGraphicsContext') else None
            if ctx is not None:
                _AK.NSGraphicsContext.saveGraphicsState()
                ctx.setCompositingOperation_(getattr(_AK, 'NSCompositingOperationSourceOver', 2))
            bg.setFill()
            b = self.bounds()
            w, h = float(b.size.width), float(b.size.height)
            side = min(w, h)
            sq = NSMakeRect((w - side) / 2.0, (h - side) / 2.0, side, side)
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(sq, 6.5, 6.5).fill()
            if ctx is not None:
                _AK.NSGraphicsContext.restoreGraphicsState()
        objc.super(_ChromeIconButton, self).drawRect_(dirty_rect)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


def _titlebar_height(ns_window):
    try:
        h = float(ns_window.frame().size.height) - float(ns_window.contentLayoutRect().size.height)
        if 24.0 <= h <= 80.0:
            return round(h, 1)
    except Exception:
        pass
    return 40.0


def _make_surface_color(source=False):
    """Return a dynamic color matching reading (#FFFFFF/#1E1E1F) or source (#F7F8FA/#191A1D)."""
    def rgb(hx):
        return NSColor.colorWithSRGBRed_green_blue_alpha_(
            ((hx >> 16) & 255) / 255.0, ((hx >> 8) & 255) / 255.0, (hx & 255) / 255.0, 1.0)

    light_hex, dark_hex = (0xF7F8FA, 0x191A1D) if source else (0xFFFFFF, 0x1E1E1F)
    factory = getattr(NSColor, 'colorWithName_dynamicProvider_', None)
    if callable(factory):
        return factory(None, lambda ap: rgb(dark_hex) if ap.bestMatchFromAppearancesWithNames_(
            ['NSAppearanceNameDarkAqua', 'NSAppearanceNameAqua']) == 'NSAppearanceNameDarkAqua' else rgb(light_hex))
    return rgb(light_hex)


def _make_sidebar_icon(title, filled=False):
    """Build a minimal sidebar toggle icon: outline when collapsed, filled left panel when expanded."""
    def draw(_rect):
        NSColor.blackColor().setStroke()
        NSColor.blackColor().setFill()
        x, y, w, h = _SIDEBAR_FRAME_RECT
        frame = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x, y, w, h), _SIDEBAR_CORNER_RADIUS, _SIDEBAR_CORNER_RADIUS)
        if filled:
            ctx = getattr(_AK, 'NSGraphicsContext', None)
            if ctx is not None and hasattr(ctx, 'saveGraphicsState'):
                ctx.saveGraphicsState()
            frame.addClip()
            _AK.NSRectFill(NSMakeRect(x, y, _SIDEBAR_DIVIDER_X - x, h))
            if ctx is not None and hasattr(ctx, 'restoreGraphicsState'):
                ctx.restoreGraphicsState()
        frame.setLineWidth_(_SIDEBAR_STROKE_WIDTH)
        frame.stroke()
        divider = NSBezierPath.bezierPath()
        divider.setLineWidth_(_SIDEBAR_STROKE_WIDTH)
        divider.moveToPoint_(NSMakePoint(_SIDEBAR_DIVIDER_X, y))
        divider.lineToPoint_(NSMakePoint(_SIDEBAR_DIVIDER_X, y + h))
        divider.stroke()
        return True

    image = NSImage.imageWithSize_flipped_drawingHandler_(
        NSMakeSize(*_SIDEBAR_ICON_SIZE), False, draw)
    image.setTemplate_(True)
    image.setAccessibilityDescription_(title)
    image.setAlignmentRect_(NSMakeRect(0.0, 2.5, 18.0, 9.0))
    return image


_EDIT_ICON_SIZE = (18.0, 16.0)


def _make_edit_icon(title, active=False):
    """Build a two-state monochrome edit toggle icon (hollow outline when off, solid inverted knockout when on)."""
    def draw(_rect):
        NSColor.blackColor().setStroke()
        NSColor.blackColor().setFill()
        round_cap = getattr(_AK, 'NSLineCapStyleRound', 1)
        round_join = getattr(_AK, 'NSLineJoinStyleRound', 1)
        dx, dy = 0.70710678, 0.70710678
        nx, ny = -dy, dx

        if active:
            # 1. Draw the protruding rear pencil outline first (stays visible outside the solid box)
            tail_tip_x, tail_tip_y = 6.2, 5.9
            tail_hw, tail_nib, tail_len = 1.15, 2.2, 11.8
            tail = NSBezierPath.bezierPath()
            tail.setLineWidth_(1.0)
            if hasattr(tail, 'setLineJoinStyle_'):
                tail.setLineJoinStyle_(round_join)
            tail.moveToPoint_(NSMakePoint(tail_tip_x, tail_tip_y))
            tail.lineToPoint_(NSMakePoint(tail_tip_x + dx * tail_nib + nx * tail_hw, tail_tip_y + dy * tail_nib + ny * tail_hw))
            tail.lineToPoint_(NSMakePoint(tail_tip_x + dx * tail_len + nx * tail_hw, tail_tip_y + dy * tail_len + ny * tail_hw))
            tail.lineToPoint_(NSMakePoint(tail_tip_x + dx * tail_len - nx * tail_hw, tail_tip_y + dy * tail_len - ny * tail_hw))
            tail.lineToPoint_(NSMakePoint(tail_tip_x + dx * tail_nib - nx * tail_hw, tail_tip_y + dy * tail_nib - ny * tail_hw))
            tail.closePath()
            tail.stroke()

            # 2. Solid rounded square matching the OFF state's outer ink bounds (2.0..14.0, 1.5..13.5)
            solid_box = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(2.0, 1.5, 12.0, 12.0), 2.6, 2.6)
            solid_box.fill()

            # 3. Clip to the solid square and knock out a crisp transparent diagonal pencil inside it
            tip_x, tip_y = 5.7, 5.4
            half_w, nib_len, shaft_len = 1.15, 2.3, 13.0
            cutout = NSBezierPath.bezierPath()
            cutout.moveToPoint_(NSMakePoint(tip_x, tip_y))
            cutout.lineToPoint_(NSMakePoint(tip_x + dx * nib_len + nx * half_w, tip_y + dy * nib_len + ny * half_w))
            cutout.lineToPoint_(NSMakePoint(tip_x + dx * shaft_len + nx * half_w, tip_y + dy * shaft_len + ny * half_w))
            cutout.lineToPoint_(NSMakePoint(tip_x + dx * shaft_len - nx * half_w, tip_y + dy * shaft_len - ny * half_w))
            cutout.lineToPoint_(NSMakePoint(tip_x + dx * nib_len - nx * half_w, tip_y + dy * nib_len - ny * half_w))
            cutout.closePath()

            ctx_cls = getattr(_AK, 'NSGraphicsContext', None)
            ctx = ctx_cls.currentContext() if (ctx_cls is not None and hasattr(ctx_cls, 'currentContext')) else None
            if ctx is not None:
                ctx_cls.saveGraphicsState()
                solid_box.addClip()
                ctx.setCompositingOperation_(getattr(_AK, 'NSCompositingOperationClear', 0))
            cutout.fill()
            if ctx is not None:
                ctx_cls.restoreGraphicsState()
            return True

        # OFF state: open rounded square (x: 2.5..13.5, y: 2.0..13.0, gap at top-right for the pencil)
        box = NSBezierPath.bezierPath()
        box.setLineWidth_(1.05)
        if hasattr(box, 'setLineCapStyle_'):
            box.setLineCapStyle_(round_cap)
        if hasattr(box, 'setLineJoinStyle_'):
            box.setLineJoinStyle_(round_join)
        r = 2.2
        box.moveToPoint_(NSMakePoint(9.2, 13.0))
        box.lineToPoint_(NSMakePoint(2.5 + r, 13.0))
        box.curveToPoint_controlPoint1_controlPoint2_(
            NSMakePoint(2.5, 13.0 - r), NSMakePoint(2.5, 13.0), NSMakePoint(2.5, 13.0))
        box.lineToPoint_(NSMakePoint(2.5, 2.0 + r))
        box.curveToPoint_controlPoint1_controlPoint2_(
            NSMakePoint(2.5 + r, 2.0), NSMakePoint(2.5, 2.0), NSMakePoint(2.5, 2.0))
        box.lineToPoint_(NSMakePoint(13.5 - r, 2.0))
        box.curveToPoint_controlPoint1_controlPoint2_(
            NSMakePoint(13.5, 2.0 + r), NSMakePoint(13.5, 2.0), NSMakePoint(13.5, 2.0))
        box.lineToPoint_(NSMakePoint(13.5, 7.2))
        box.stroke()

        # Hollow outline diagonal pencil entering from top-right toward bottom-left
        tip_x, tip_y = 6.9, 6.7
        half_w, nib_len, shaft_len = 0.95, 2.0, 11.0
        pencil = NSBezierPath.bezierPath()
        pencil.setLineWidth_(1.05)
        if hasattr(pencil, 'setLineJoinStyle_'):
            pencil.setLineJoinStyle_(round_join)
        pencil.moveToPoint_(NSMakePoint(tip_x, tip_y))
        pencil.lineToPoint_(NSMakePoint(tip_x + dx * nib_len + nx * half_w, tip_y + dy * nib_len + ny * half_w))
        pencil.lineToPoint_(NSMakePoint(tip_x + dx * shaft_len + nx * half_w, tip_y + dy * shaft_len + ny * half_w))
        pencil.lineToPoint_(NSMakePoint(tip_x + dx * shaft_len - nx * half_w, tip_y + dy * shaft_len - ny * half_w))
        pencil.lineToPoint_(NSMakePoint(tip_x + dx * nib_len - nx * half_w, tip_y + dy * nib_len - ny * half_w))
        pencil.closePath()
        pencil.stroke()
        return True

    image = NSImage.imageWithSize_flipped_drawingHandler_(
        NSMakeSize(*_EDIT_ICON_SIZE), False, draw)
    image.setTemplate_(True)
    image.setAccessibilityDescription_(title)
    image.setAlignmentRect_(NSMakeRect(0.0, 2.5, 18.0, 11.0))
    return image

_BOOTSTRAP = """(() => {
 document.documentElement.dataset.nativeChrome = 'true';
 document.documentElement.style.setProperty('--titlebar-h', '0px');
 document.body.classList.add('native-chrome');
 if (!window.__nativeChromeObserver) {
   let pending = false, previous = null;
   const observed = new WeakSet();
   const modalOpen = () => window.NativeChrome && typeof NativeChrome.snapshot === 'function'
     ? !!NativeChrome.snapshot().modalOpen
     : !!document.querySelector('.modal-overlay.visible, .image-lightbox.visible, .goto-overlay:not([hidden])');
   const sync = () => {
     if (pending) return; pending = true;
     queueMicrotask(() => {
       pending = false;
       const content = document.getElementById('content');
       const toc = document.getElementById('tocSidebar');
       const api = window.pywebview && pywebview.api;
       const state = {
         title: document.title,
         editing: window.NativeChrome && typeof NativeChrome.snapshot === 'function'
           ? !!NativeChrome.snapshot().editing : !!(content && content.isContentEditable),
         sidebar: !!(toc && !toc.classList.contains('hidden')),
         dirty: typeof isDirty !== 'undefined' && !!isDirty,
         modalOpen: modalOpen()
       };
       const signature = JSON.stringify(state);
       if (signature !== previous && api && api.sync_native_chrome) {
         previous = signature; api.sync_native_chrome(state).catch(() => {});
       }
     });
   };
   const observeOverlay = (node) => {
     if (!node || observed.has(node)) return;
     observed.add(node);
     window.__nativeChromeObserver.observe(node,
       {attributes:true, attributeFilter:['class','aria-hidden','hidden']});
   };
   window.__nativeChromeObserver = new MutationObserver((records) => {
     for (const rec of records) {
       if (rec.type === 'childList') {
         for (const node of rec.addedNodes) {
           if (node && node.nodeType === 1 && node.matches &&
               node.matches('.modal-overlay, .image-lightbox, .goto-overlay')) {
             observeOverlay(node);
           }
         }
       }
     }
     sync();
   });
   for (const node of [document.documentElement,
       document.getElementById('content'), document.getElementById('tocSidebar')]) {
     if (node) window.__nativeChromeObserver.observe(node,
       {attributes:true, attributeFilter:['class','contenteditable']});
   }
   window.__nativeChromeObserver.observe(document.body,
     {childList:true, attributes:true, attributeFilter:['class']});
   for (const node of [document.getElementById('modalOverlay'),
       document.getElementById('imageLightbox'), document.getElementById('gotoOverlay')]) {
     observeOverlay(node);
   }
   const title = document.querySelector('title');
   if (title) window.__nativeChromeObserver.observe(title,
     {subtree:true, childList:true, characterData:true});
   sync();
 }
 if (!window.__nativeTitlebarCursorGuard) {
   let inTitlebar = false;
   const update = (e) => {
     const h = window.__nativeTitlebarH || 0;
     const inside = e.clientY >= 0 && e.clientY <= h;
     if (inside !== inTitlebar) {
       inTitlebar = inside;
       document.documentElement.classList.toggle('native-titlebar-hover', inside);
     }
   };
   window.addEventListener('pointermove', update, { passive: true, capture: true });
   window.addEventListener('mousemove', update, { passive: true, capture: true });
   document.addEventListener('mouseleave', () => {
     if (inTitlebar) {
       inTitlebar = false;
       document.documentElement.classList.remove('native-titlebar-hover');
     }
   }, { passive: true });
   window.__nativeTitlebarCursorGuard = true;
 }
 window.dispatchEvent(new CustomEvent('native-chrome-ready'));
})()"""


class MDPreviewChromeDelegate(NSObject):
    @objc.python_method
    def configure(self, browser, translate):
        self.browser = browser
        self.translate = translate
        self.controls = {}
        self._sidebar_icon_off = None
        self._sidebar_icon_on = None
        self._edit_icon_off = None
        self._edit_icon_on = None
        self.title_container = None
        self.title_field = None
        self.document_item = None
        self.modal_open = False
        self._on_title_click = None
        self._arrow_cursor_sources = set()
        self._web_arrow_cursor = False
        self._titlebar_tracking_area = None
        self._titlebar_tracking_view = None

    @objc.python_method
    def set_web_arrow_cursor(self, source, active):
        if active:
            self._arrow_cursor_sources.add(source)
        else:
            self._arrow_cursor_sources.discard(source)
        flag = bool(self._arrow_cursor_sources)
        if flag == self._web_arrow_cursor:
            return
        self._web_arrow_cursor = flag
        browser = getattr(self, 'browser', None)
        wv = getattr(browser, 'webview', None) if browser is not None else None
        if wv is not None and hasattr(wv, 'evaluateJavaScript_completionHandler_'):
            js = f"document.documentElement.classList.toggle('native-ui-cursor-arrow',{'true' if flag else 'false'});"
            try:
                wv.evaluateJavaScript_completionHandler_(js, None)
            except Exception:
                pass

    @objc.python_method
    def _is_window_resize_edge(self, event):
        if event is None or not hasattr(event, 'locationInWindow'):
            return False
        win = getattr(self.browser, 'window', None)
        if win is None or not hasattr(win, 'frame'):
            return False
        try:
            loc = event.locationInWindow()
            frame = win.frame()
            x, y = float(loc.x), float(loc.y)
            w, h = float(frame.size.width), float(frame.size.height)
            return y >= h - 4.0 or x <= 4.0 or x >= w - 4.0
        except Exception:
            return False

    @objc.python_method
    def install_titlebar_cursor_guard(self, ns_window):
        if not hasattr(_AK, 'NSTrackingArea') or ns_window is None:
            return
        prev_view = getattr(self, '_titlebar_tracking_view', None)
        prev_area = getattr(self, '_titlebar_tracking_area', None)
        if prev_view is not None and prev_area is not None and hasattr(prev_view, 'removeTrackingArea_'):
            try:
                prev_view.removeTrackingArea_(prev_area)
            except Exception:
                pass
        self._titlebar_tracking_view = None
        self._titlebar_tracking_area = None
        if not hasattr(ns_window, 'standardWindowButton_'):
            return
        try:
            close_btn = ns_window.standardWindowButton_(0)
            titlebar_view = close_btn.superview() if close_btn is not None else None
        except Exception:
            return
        if titlebar_view is None or not hasattr(titlebar_view, 'addTrackingArea_'):
            return
        opts = (getattr(_AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(_AK, 'NSTrackingMouseMoved', 0x02)
                | getattr(_AK, 'NSTrackingCursorUpdate', 0x04)
                | getattr(_AK, 'NSTrackingActiveAlways', 0x80)
                | getattr(_AK, 'NSTrackingInVisibleRect', 0x200))
        area = _AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            titlebar_view.bounds(), opts, self, None)
        titlebar_view.addTrackingArea_(area)
        self._titlebar_tracking_view = titlebar_view
        self._titlebar_tracking_area = area

    def mouseEntered_(self, event):
        self.set_web_arrow_cursor('titlebar', True)
        if not self._is_window_resize_edge(event):
            _set_arrow_cursor()

    def mouseMoved_(self, event):
        self.set_web_arrow_cursor('titlebar', True)
        if not self._is_window_resize_edge(event):
            _set_arrow_cursor()

    def cursorUpdate_(self, event):
        if not self._is_window_resize_edge(event):
            _set_arrow_cursor()

    def mouseExited_(self, event):
        self.set_web_arrow_cursor('titlebar', False)

    def performTitleClick_(self, sender):
        if self.modal_open:
            return
        if callable(self._on_title_click):
            self._on_title_click(sender)
            return
        win = getattr(self.browser, 'window', None)
        pop = getattr(win, '_native_doc_popover', None) if win is not None else None
        if pop is not None and hasattr(pop, 'toggle'):
            def _on_state(opened):
                if self.title_container is not None:
                    self.title_container._popover_open = bool(opened)
                    if hasattr(self.title_container, 'setNeedsDisplay_'):
                        self.title_container.setNeedsDisplay_(True)
            pop.toggle(sender, on_open_change=_on_state)

    @objc.python_method
    def _apply_toggle_state(self, button, selected, accent=True):
        is_on = bool(selected)
        button.setState_(NSControlStateValueOn if is_on else NSControlStateValueOff)
        accent_active = bool(is_on and accent)
        tint = NSColor.controlAccentColor() if accent_active else NSColor.secondaryLabelColor()
        if hasattr(button, '_set_base_tint'):
            button._set_base_tint(tint, accent_active=accent_active)
        else:
            button.setContentTintColor_(tint)
        button.setAccessibilityValue_(1 if is_on else 0)
        if (button is self.controls.get('sidebar')
                and self._sidebar_icon_off is not None and self._sidebar_icon_on is not None):
            button.setImage_(self._sidebar_icon_on if is_on else self._sidebar_icon_off)
        elif (button is self.controls.get('edit')
                and self._edit_icon_off is not None and self._edit_icon_on is not None):
            button.setImage_(self._edit_icon_on if is_on else self._edit_icon_off)

    @objc.python_method
    def _represented_filename(self):
        getter = getattr(self.browser.window, 'representedFilename', None)
        path = getter() if callable(getter) else ''
        return str(path) if isinstance(path, str) and path else ''

    @objc.python_method
    def _fit_document_item(self, label):
        fitting = label.fittingSize()
        raw_width = getattr(fitting, 'width', None)
        if not isinstance(raw_width, (int, float)):
            return
        extra = _DOC_TITLE_PAD_LEFT + _DOC_TITLE_CHEVRON_GAP + _DOC_TITLE_CHEVRON_SLOT + _DOC_TITLE_PAD_RIGHT
        width = min(max(float(raw_width) + 4.0 + extra, 1.0), _DOC_TITLE_MAX_WIDTH)
        label_w = max(1.0, width - extra)
        height = max(float(getattr(fitting, 'height', 0.0) or 0.0), 17.0)
        y = round((_DOC_TITLE_HEIGHT - height) / 2.0, 1)
        label.setFrame_(NSMakeRect(_DOC_TITLE_PAD_LEFT, y, label_w, height))
        if self.title_container is not None:
            self.title_container.setFrame_(NSMakeRect(0.0, 0.0, width, _DOC_TITLE_HEIGHT))
        if self.document_item is not None:
            min_w = min(width, _DOC_TITLE_MIN_WIDTH)
            self.document_item.setMinSize_(NSMakeSize(min_w, _DOC_TITLE_HEIGHT))
            self.document_item.setMaxSize_(NSMakeSize(width, _DOC_TITLE_HEIGHT))

    @objc.python_method
    def _update_document_control(self, fallback_title=None):
        title = str(self.browser.window.title() or fallback_title or 'mdCanvas')[:512]
        path = self._represented_filename()
        if self.title_field is not None:
            self.title_field.setStringValue_(title)
            self.title_field.setToolTip_(path or title)
            self.title_field.setHidden_(False)
            self._fit_document_item(self.title_field)

    def toolbarDefaultItemIdentifiers_(self, toolbar):
        return _ITEMS

    def toolbarAllowedItemIdentifiers_(self, toolbar):
        return _ITEMS

    def toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(self, toolbar, identifier, inserted):
        if identifier == NSToolbarFlexibleSpaceItemIdentifier:
            return None
        item = NSToolbarItem.alloc().initWithItemIdentifier_(identifier)
        if identifier == 'document':
            if hasattr(_DocTitleButton, 'alloc'):
                container = _DocTitleButton.alloc().initWithFrame_(
                    NSMakeRect(0.0, 0.0, _DOC_TITLE_MIN_WIDTH, _DOC_TITLE_HEIGHT))
            else:
                container = NSView.alloc().initWithFrame_(
                    NSMakeRect(0.0, 0.0, _DOC_TITLE_MIN_WIDTH, _DOC_TITLE_HEIGHT))
            container._delegate = self
            container._chevron = _make_title_chevron() if hasattr(NSImage, 'imageWithSystemSymbolName_accessibilityDescription_') else None
            container._hovered = False
            container._popover_open = False
            label = NSTextField.labelWithString_(str(self.browser.window.title() or 'mdCanvas'))
            label.setLineBreakMode_(NSLineBreakByTruncatingMiddle)  # truncate middle, preserving extension
            label.setMaximumNumberOfLines_(1)
            label.setSelectable_(False)
            if hasattr(label, 'setUsesSingleLineMode_'):
                label.setUsesSingleLineMode_(True)
            if hasattr(NSFont, 'systemFontOfSize_weight_'):
                label.setFont_(NSFont.systemFontOfSize_weight_(13.0, _TITLE_FONT_WEIGHT))
            container.addSubview_(label)
            self.title_container = container
            self.title_field = label
            self.document_item = item
            item.setView_(container)
            if hasattr(item, 'setBordered_'):
                item.setBordered_(False)
            self._update_document_control()
        else:
            symbol, en, zh, _ = _ACTIONS[identifier]
            title = self.translate(en, zh)
            button = (_ChromeIconButton.alloc().initWithFrame_(NSMakeRect(0, 0, 30, 28))
                      if hasattr(_ChromeIconButton, 'alloc')
                      else NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, 30, 28)))
            button._delegate = self
            button.setBordered_(False)
            button.setTitle_('')
            if identifier == 'sidebar':
                self._sidebar_icon_off = _make_sidebar_icon(title, filled=False)
                self._sidebar_icon_on = _make_sidebar_icon(title, filled=True)
                image = self._sidebar_icon_off
            elif identifier == 'edit':
                self._edit_icon_off = _make_edit_icon(title, active=False)
                self._edit_icon_on = _make_edit_icon(title, active=True)
                image = self._edit_icon_off
            else:
                image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, title)
            button.setImage_(image)
            if identifier in _TOGGLE_ACTIONS:
                button.setButtonType_(NSButtonTypeToggle)
                self._apply_toggle_state(
                    button, False, accent=identifier not in _NEUTRAL_ONLY_TOGGLES)
            else:
                if hasattr(button, '_set_base_tint'):
                    button._set_base_tint(NSColor.secondaryLabelColor(), accent_active=False)
                else:
                    button.setContentTintColor_(NSColor.secondaryLabelColor())
            button.setEnabled_(not self.modal_open)
            button.setToolTip_(title)
            button.setAccessibilityLabel_(title)
            button.setTarget_(self)
            button.setAction_('performChromeAction:')
            button.setTag_(list(_ACTIONS).index(identifier))
            self.controls[identifier] = button
            item.setLabel_(title)
            item.setView_(button)
            item.setMinSize_(NSMakeSize(30, 28))
            item.setMaxSize_(NSMakeSize(30, 28))
        return item

    def performChromeAction_(self, sender):
        if self.modal_open:
            return
        identifier = list(_ACTIONS)[sender.tag()]
        if identifier == 'more':
            menu = NSMenu.alloc().initWithTitle_('')
            if hasattr(menu, 'setAutoenablesItems_'):
                menu.setAutoenablesItems_(False)
            for idx, entry in enumerate(_MORE_MENU_ITEMS):
                if entry is None:
                    menu.addItem_(NSMenuItem.separatorItem())
                    continue
                _key, symbol, en, zh, key_equiv, _js = entry
                title = self.translate(en, zh)
                item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    title, 'performMoreMenuAction:', key_equiv)
                item.setTarget_(self)
                item.setTag_(idx)
                item.setEnabled_(True)
                img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, title)
                if img is not None:
                    if hasattr(img, 'setTemplate_'):
                        img.setTemplate_(True)
                    item.setImage_(img)
                menu.addItem_(item)
            menu.popUpMenuPositioningItem_atLocation_inView_(None, NSMakePoint(0.0, -4.0), sender)
            return
        self.browser.webview.evaluateJavaScript_completionHandler_(_ACTIONS[identifier][3], None)

    def performMoreMenuAction_(self, sender):
        if self.modal_open:
            return
        idx = int(sender.tag())
        if not (0 <= idx < len(_MORE_MENU_ITEMS)):
            return
        entry = _MORE_MENU_ITEMS[idx]
        if entry is None:
            return
        self.browser.webview.evaluateJavaScript_completionHandler_(entry[5], None)

    @objc.python_method
    def sync(self, state):
        if isinstance(state.get('title'), str):
            self._update_document_control(state['title'])
        if type(state.get('dirty')) is bool and hasattr(self.browser.window, 'setDocumentEdited_'):
            self.browser.window.setDocumentEdited_(state['dirty'])
        if type(state.get('modalOpen')) is bool:
            self.modal_open = state['modalOpen']
            for button in self.controls.values():
                button.setEnabled_(not self.modal_open)
        for name, key in [('edit', 'editing'), ('sidebar', 'sidebar')]:
            if name in self.controls and type(state.get(key)) is bool:
                self._apply_toggle_state(
                    self.controls[name], state[key], accent=name not in _NEUTRAL_ONLY_TOGGLES)
        is_src = None
        if isinstance(state.get('format'), dict) and isinstance(state['format'].get('mode'), str):
            is_src = (state['format']['mode'] == 'source')
        elif type(state.get('source')) is bool:
            is_src = state['source']
        if is_src is not None and is_src != getattr(self, '_source_mode', False):
            self._source_mode = is_src
            if hasattr(self.browser.window, 'setBackgroundColor_'):
                self.browser.window.setBackgroundColor_(_make_surface_color(source=is_src))


def install(window, translate=lambda en, zh: en, on_installed=None):
    """Schedule installation after pywebview has created its WKWebView."""
    def apply():
        try:
            from webview.platforms.cocoa import BrowserView
            browser = BrowserView.instances.get(window.uid)
            if browser is None:
                return
            if not getattr(window, '_native_chrome_delegate', None):
                delegate = MDPreviewChromeDelegate.alloc().init()
                delegate.configure(browser, translate)
                toolbar = NSToolbar.alloc().initWithIdentifier_('mdPreview.production.titlebar')
                toolbar.setDelegate_(delegate)
                toolbar.setAllowsUserCustomization_(False)
                toolbar.setAutosavesConfiguration_(False)
                toolbar.setDisplayMode_(2)  # icons only, custom document label
                # Enable full-size content view so document text scrolls underneath the
                # transparent titlebar with frosted blur.
                browser.window.setStyleMask_(browser.window.styleMask() | (1 << 15))
                strip = getattr(browser.window, '_mdp_drag_strip', None)
                if strip is not None:
                    strip.removeFromSuperview()
                browser.window.setToolbar_(toolbar)
                browser.window.setTitleVisibility_(NSWindowTitleHidden)
                # Seamless unified canvas: match window/titlebar background to document --bg
                # (#FFFFFF light / #1E1E1F dark) and remove the titlebar separator hairline.
                browser.window.setBackgroundColor_(_make_surface_color())
                browser.window.setTitlebarAppearsTransparent_(True)
                if hasattr(browser.window, 'setToolbarStyle_'):
                    browser.window.setToolbarStyle_(3)  # unified compact
                if hasattr(browser.window, 'setTitlebarSeparatorStyle_'):
                    browser.window.setTitlebarSeparatorStyle_(1)  # NSTitlebarSeparatorStyleNone
                if hasattr(toolbar, 'setShowsBaselineSeparator_'):
                    toolbar.setShowsBaselineSeparator_(False)
                if hasattr(browser.window, 'setTitlebarDrawsBottomDividerWhenTransparent_'):
                    browser.window.setTitlebarDrawsBottomDividerWhenTransparent_(False)
                if hasattr(browser.window, 'setTitlebarBlurFiltersDisabled_'):
                    browser.window.setTitlebarBlurFiltersDisabled_(True)
                if hasattr(browser.window, 'setTitlebarHandlesDoubleClickWhenTransparent_'):
                    browser.window.setTitlebarHandlesDoubleClickWhenTransparent_(True)
                window._native_chrome_delegate = delegate
            window._native_chrome_delegate.install_titlebar_cursor_guard(browser.window)
            tb_h = int(round(_titlebar_height(browser.window)))
            browser.webview.evaluateJavaScript_completionHandler_(
                _BOOTSTRAP + f";window.__nativeTitlebarH={tb_h};document.documentElement.style.setProperty('--titlebar-h','{tb_h}px');", None)
        except Exception:
            logging.exception('native titlebar installation failed')
            return
        if callable(on_installed):
            try:
                on_installed(browser, window)
            except Exception:
                logging.exception('native chrome post-install hook failed')
            if getattr(window, '_native_outline', None) is not None or getattr(browser, '_native_outline', None) is not None:
                try:
                    from mdpreview_core import native_format
                    native_format.install(browser, window, translate=translate, notify_web=True)
                except Exception:
                    logging.exception('native format installation failed')
        try:
            from mdpreview_core import native_find
            native_find.install(browser, window=window, translate=translate, notify_web=True)
        except Exception:
            logging.exception('native find installation failed')
    AppHelper.callAfter(apply)


def sync(window, state):
    if not isinstance(state, dict):
        return False
    # Copy only the documented primitive fields across the bridge thread.
    safe = {key: state[key] for key in ('title', 'editing', 'sidebar', 'dirty', 'modalOpen') if key in state}
    for bool_key in ('dirty', 'modalOpen'):
        if bool_key in safe and type(safe[bool_key]) is not bool:
            safe.pop(bool_key)
    fmt = state.get('format') if isinstance(state.get('format'), dict) else None
    def apply():
        delegate = getattr(window, '_native_chrome_delegate', None)
        if delegate is not None and (safe or fmt is None):
            delegate.sync(safe)
        if fmt is not None:
            ctrl = getattr(window, '_native_format', None)
            if ctrl is not None:
                ctrl.sync(fmt)
    AppHelper.callAfter(apply)
    return True
