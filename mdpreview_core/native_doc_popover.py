"""macOS 26 Liquid Glass Titlebar Document Popover for mdPreview.

Transparent NSPopover root view lets macOS 26's native frosted Liquid Glass
material and arrow flow seamlessly edge-to-edge (zero opaque box inside).
Includes:
- Editable filename capsule with UTF-16 stem pre-selection and inline Apply
- 2-line folder hierarchy with soft squircle icon and quiet ghost Move… ›
- Smart move checks (same folder, conflict, dirty notice, amber relative refs)
- Full-width native menu-style Copy Path (1.5s green Copied badge) & Show in Finder
"""
import os
import re

import AppKit as AK
import Foundation
from Foundation import NSMakePoint, NSMakeRange, NSMakeRect, NSMakeSize, NSObject, NSTimer
import objc

from mdpreview_core import native_motion

POPOVER_WIDTH = 316.0
PAD_X = 16.0
INNER_W = POPOVER_WIDTH - 2.0 * PAD_X  # 284.0
ROW_INSET_X = 8.0
ROW_W = POPOVER_WIDTH - 2.0 * ROW_INSET_X  # 300.0
PAD_TOP = 14.0
PAD_BOTTOM = 8.0

_SOURCE_OVER = getattr(AK, 'NSCompositingOperationSourceOver', 2)
_SOURCE_ATOP = getattr(AK, 'NSCompositingOperationSourceAtop', 5)
_FENCED_RE = re.compile(r'(^|\n)[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?\n[ \t]*\2[ \t]*(?=\n|$)')
_INLINE_CODE_RE = re.compile(r'`[^`\n]*`')
_MD_IMAGE_RE = re.compile(r'!\[[^\]]*\]\(\s*<?([^)>\s]+)>?(?:\s+["\'][^"\']*["\'])?\s*\)')
_MD_LINK_RE = re.compile(r'(?<!!)\[[^\]]*\]\(\s*<?([^)>\s]+)>?(?:\s+["\'][^"\']*["\'])?\s*\)')
_HTML_IMG_RE = re.compile(r'<img\b[^>]*\bsrc\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_EXTERNAL_PREFIXES = ('http://', 'https://', 'mailto:', 'tel:', 'data:', 'file://', '//')


def _is_relative_target(raw):
    target = (raw or '').strip()
    if not target or target.startswith('#') or target.startswith('/'):
        return False
    low = target.lower()
    if any(low.startswith(p) for p in _EXTERNAL_PREFIXES):
        return False
    if re.match(r'^[a-z][a-z0-9+.-]*:', low):
        return False
    return True


def scan_relative_refs(markdown_text):
    """Count relative image and link references in Markdown (excluding code blocks/spans)."""
    if not isinstance(markdown_text, str) or not markdown_text:
        return {'images': 0, 'links': 0, 'total': 0}
    cleaned = _FENCED_RE.sub(r'\1', markdown_text)
    cleaned = _INLINE_CODE_RE.sub('', cleaned)
    images = 0
    for m in _MD_IMAGE_RE.finditer(cleaned):
        if _is_relative_target(m.group(1)):
            images += 1
    for m in _HTML_IMG_RE.finditer(cleaned):
        if _is_relative_target(m.group(1)):
            images += 1
    links = 0
    for m in _MD_LINK_RE.finditer(cleaned):
        if _is_relative_target(m.group(1)):
            links += 1
    return {'images': images, 'links': links, 'total': images + links}


def split_filename_stem(filename):
    """Split filename into (stem, ext) keeping dotfiles intact."""
    name = os.path.basename(filename or '')
    if not name or (name.startswith('.') and name.count('.') == 1):
        return name, ''
    return os.path.splitext(name)


def validate_new_filename(raw_name, current_path=None, translate=lambda en, zh: en):
    """Validate a rename input. Returns (ok, final_name_or_error_msg, is_noop)."""
    candidate = (raw_name or '').strip()
    if not candidate:
        return False, translate('Enter a file name.', '请输入文件名。'), False
    if candidate in ('.', '..') or '/' in candidate or ':' in candidate or '\x00' in candidate:
        return False, translate('Names can’t contain “/” or “:”.', '文件名不能包含 “/” 或 “:”。'), False

    cur_name = os.path.basename(current_path) if current_path else ''
    _cur_stem, cur_ext = split_filename_stem(cur_name)
    cand_stem, cand_ext = split_filename_stem(candidate)
    if not cand_stem:
        return False, translate('Enter a file name.', '请输入文件名。'), False

    final_name = candidate if cand_ext else (candidate + (cur_ext or '.md'))
    if not current_path:
        return True, final_name, False
    if final_name == cur_name:
        return True, final_name, True

    cur_dir = os.path.dirname(os.path.abspath(current_path))
    dest = os.path.join(cur_dir, final_name)
    if os.path.exists(dest):
        try:
            if not os.path.samefile(current_path, dest):
                return False, translate(
                    f'A file named “{final_name}” already exists here.',
                    f'当前位置已存在名为 “{final_name}” 的文件。',
                ), False
        except OSError:
            return False, translate(
                f'A file named “{final_name}” already exists here.',
                f'当前位置已存在名为 “{final_name}” 的文件。',
            ), False
    return True, final_name, False


def _split_folder_hierarchy(path):
    """Split file path into (folder_name, abbreviated_parent_path)."""
    if not path:
        return '', ''
    folder = os.path.dirname(os.path.abspath(path))
    if folder == os.sep:
        return os.sep, ''
    folder_name = os.path.basename(folder) or os.sep
    parent = os.path.dirname(folder)
    home = os.path.expanduser('~')
    if home and (parent == home or parent.startswith(home + os.sep)):
        parent = '~' + parent[len(home):]
    return folder_name, parent


def _rgb(hx, alpha=1.0):
    return AK.NSColor.colorWithSRGBRed_green_blue_alpha_(
        ((hx >> 16) & 255) / 255.0,
        ((hx >> 8) & 255) / 255.0,
        (hx & 255) / 255.0,
        alpha,
    )


def _dyn(lh, dh, la=1.0, da=1.0):
    factory = getattr(AK.NSColor, 'colorWithName_dynamicProvider_', None)
    if callable(factory):
        dark = 'NSAppearanceNameDarkAqua'
        return factory(
            None,
            lambda ap: _rgb(dh, da)
            if ap.bestMatchFromAppearancesWithNames_([dark, 'NSAppearanceNameAqua']) == dark
            else _rgb(lh, la),
        )
    return _rgb(lh, la)


def _make_palette():
    return {
        'glass_wash': _dyn(0xFFFFFF, 0x1E1E20, 0.72, 0.52),
        'divider': _dyn(0x000000, 0xFFFFFF, 0.08, 0.10),
        'input_bg': _dyn(0x000000, 0xFFFFFF, 0.038, 0.065),
        'input_hover_bg': _dyn(0x000000, 0xFFFFFF, 0.055, 0.085),
        'input_focus_bg': _dyn(0xFFFFFF, 0xFFFFFF, 0.88, 0.09),
        'input_border': _dyn(0x000000, 0xFFFFFF, 0.08, 0.10),
        'input_border_hover': _dyn(0x000000, 0xFFFFFF, 0.12, 0.14),
        'focus_border': _dyn(0x0066D6, 0x4DA2FF, 0.65, 0.72),
        'ink_primary': _dyn(0x000000, 0xFFFFFF, 0.85, 0.92),
        'ink_secondary': _dyn(0x000000, 0xFFFFFF, 0.66, 0.72),
        'ink_muted': _dyn(0x000000, 0xFFFFFF, 0.48, 0.52),
        'ink_chevron': _dyn(0x000000, 0xFFFFFF, 0.35, 0.38),
        'accent': _dyn(0x0066D6, 0x5AB0FF),
        'accent_bg': _dyn(0x0066D6, 0x4DA2FF, 0.12, 0.18),
        'accent_hover': _dyn(0x0066D6, 0x4DA2FF, 0.20, 0.28),
        'accent_press': _dyn(0x0066D6, 0x4DA2FF, 0.26, 0.34),
        'folder_badge_bg': _dyn(0x0A84FF, 0x4DA2FF, 0.10, 0.15),
        'folder_badge_ink': _dyn(0x0071E3, 0x58A8FF),
        'muted_badge_bg': _dyn(0x000000, 0xFFFFFF, 0.045, 0.06),
        'row_hover': _dyn(0x000000, 0xFFFFFF, 0.06, 0.09),
        'row_press': _dyn(0x000000, 0xFFFFFF, 0.10, 0.14),
        'warn_bg': _dyn(0xF59E0B, 0xF59E0B, 0.10, 0.15),
        'warn_border': _dyn(0xF59E0B, 0xF59E0B, 0.28, 0.32),
        'warn_icon': _dyn(0xB45309, 0xFBBF24),
        'warn_title': _dyn(0x78350F, 0xFDE68A),
        'warn_body': _dyn(0x92400E, 0xFCD34D, 0.92, 0.90),
        'warn_btn_bg': _dyn(0xF59E0B, 0xF59E0B, 0.18, 0.24),
        'warn_btn_hover': _dyn(0xF59E0B, 0xF59E0B, 0.26, 0.32),
        'warn_btn_press': _dyn(0xF59E0B, 0xF59E0B, 0.32, 0.38),
        'warn_btn_border': _dyn(0xF59E0B, 0xF59E0B, 0.30, 0.36),
        'warn_btn_ink': _dyn(0x92400E, 0xFDE68A),
        'notice_bg': _dyn(0x0066D6, 0x4DA2FF, 0.08, 0.13),
        'notice_border': _dyn(0x0066D6, 0x4DA2FF, 0.22, 0.28),
        'error_bg': _dyn(0xDC2626, 0xF87171, 0.07, 0.12),
        'error_border': _dyn(0xDC2626, 0xF87171, 0.24, 0.30),
        'error_ink': _dyn(0xB91C1C, 0xF87171),
        'success_bg': _dyn(0x16A34A, 0x4ADE80, 0.12, 0.16),
        'success_ink': _dyn(0x15803D, 0x4ADE80),
    }


def _symbol(names, size=13.0, weight=0.0):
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


def _draw_tinted_symbol(img, rect, color, *, alpha_mult=1.0, respect_flipped=True):
    """Draw an SF Symbol with exact dynamic color and true translucency over glass."""
    if img is None or color is None:
        return
    try:
        sz = img.size()
        tw, th = float(sz.width), float(sz.height)
        rx, ry, rw, rh = (float(rect.origin.x), float(rect.origin.y),
                          float(rect.size.width), float(rect.size.height))
        if tw <= 0.0 or th <= 0.0:
            return
        resolved = color.colorUsingColorSpace_(AK.NSColorSpace.sRGBColorSpace()) if hasattr(AK, 'NSColorSpace') else color
        if resolved is None:
            resolved = color
        frac = max(0.0, min(1.0, float(resolved.alphaComponent()) * float(alpha_mult)))
        opaque = resolved.colorWithAlphaComponent_(1.0)
        scale = min(rw / tw, rh / th, 1.0)
        dw, dh = tw * scale, th * scale
        dst = NSMakeRect(rx + (rw - dw) / 2.0, ry + (rh - dh) / 2.0, dw, dh)
        tinted = AK.NSImage.alloc().initWithSize_(sz)
        tinted.lockFocus()
        img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            NSMakeRect(0.0, 0.0, tw, th), NSMakeRect(0.0, 0.0, tw, th),
            _SOURCE_OVER, 1.0, True, None)
        opaque.set()
        AK.NSRectFillUsingOperation(NSMakeRect(0.0, 0.0, tw, th), _SOURCE_ATOP)
        tinted.unlockFocus()
        tinted.setTemplate_(False)
        tinted.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            dst, NSMakeRect(0.0, 0.0, tw, th), _SOURCE_OVER, frac, respect_flipped, None)
    except Exception:
        pass


def _attach_tracking(view):
    if not hasattr(AK, 'NSTrackingArea'):
        return
    for area in list(view.trackingAreas() or ()):
        view.removeTrackingArea_(area)
    opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
            | getattr(AK, 'NSTrackingActiveInKeyWindow', 0x20)
            | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
    view.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
        view.bounds(), opts, view, None))


def _measure_text(text, size=12.0, weight=0.23):
    try:
        attrs = {AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(size, weight)}
        return float(AK.NSString.stringWithString_(str(text or '')).sizeWithAttributes_(attrs).width)
    except Exception:
        return sum(size * (0.98 if ord(ch) > 0x2E80 else 0.58) for ch in (text or ''))


def _measure_wrapped_height(text, width, size=11.5, weight=0.0):
    try:
        attrs = {AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(size, weight)}
        opts = getattr(AK, 'NSStringDrawingUsesLineFragmentOrigin', 1)
        rect = AK.NSString.stringWithString_(str(text or '')).boundingRectWithSize_options_attributes_(
            NSMakeSize(max(40.0, width), 200.0), opts, attrs)
        return max(15.0, float(rect.size.height) + 2.0)
    except Exception:
        return 30.0


def _source_over_path(path, fill=None, stroke=None, line_width=1.0):
    ctx = AK.NSGraphicsContext.currentContext() if hasattr(AK, 'NSGraphicsContext') else None
    if ctx is not None and hasattr(AK.NSGraphicsContext, 'saveGraphicsState'):
        AK.NSGraphicsContext.saveGraphicsState()
        ctx.setCompositingOperation_(_SOURCE_OVER)
    if fill is not None:
        fill.setFill()
        path.fill()
    if stroke is not None:
        stroke.setStroke()
        path.setLineWidth_(line_width)
        path.stroke()
    if ctx is not None and hasattr(AK.NSGraphicsContext, 'restoreGraphicsState'):
        AK.NSGraphicsContext.restoreGraphicsState()


def _label(text, frame, size=12.0, weight=0.0, color=None, line_break=None, wraps=False):
    tf = AK.NSTextField.labelWithString_(str(text or ''))
    tf.setFrame_(frame)
    tf.setFont_(AK.NSFont.systemFontOfSize_weight_(size, weight))
    if color is not None:
        tf.setTextColor_(color)
    tf.setSelectable_(False)
    tf.setDrawsBackground_(False)
    tf.setBordered_(False)
    if line_break is not None:
        tf.setLineBreakMode_(line_break)
    if hasattr(tf, 'cell') and tf.cell() is not None and hasattr(tf.cell(), 'setWraps_'):
        tf.cell().setWraps_(bool(wraps))
    return tf


class _DocPopFlippedView(AK.NSView):
    def isFlipped(self):
        return True


class _DocPopRootView(_DocPopFlippedView):
    """Transparent root view tinted with luminous white frosted glass wash."""
    def isOpaque(self):
        return False

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is not None and 'glass_wash' in p:
            p['glass_wash'].setFill()
            AK.NSRectFillUsingOperation(self.bounds(), _SOURCE_OVER)
        div_y = getattr(self, '_divider_y', None)
        if p is not None and div_y is not None:
            p['divider'].setFill()
            AK.NSRectFillUsingOperation(NSMakeRect(PAD_X, float(div_y), INNER_W, 0.5), _SOURCE_OVER)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _DocPopFolderBadgeView(_DocPopFlippedView):
    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        untitled = bool(getattr(self, '_untitled', False))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 7.5, 7.5)
        _source_over_path(path, fill=p['muted_badge_bg'] if untitled else p['folder_badge_bg'])
        icon = getattr(self, '_icon', None)
        tint = p['ink_muted'] if untitled else p['folder_badge_ink']
        _draw_tinted_symbol(icon, NSMakeRect(7.0, 7.5, 16.0, 15.0), tint, alpha_mult=0.65 if untitled else 1.0)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _DocPopFieldPillView(_DocPopFlippedView):
    def updateTrackingAreas(self):
        objc.super(_DocPopFieldPillView, self).updateTrackingAreas()
        _attach_tracking(self)

    def mouseEntered_(self, event):
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None and ctrl.name_field is not None:
            win = self.window()
            if win is not None:
                win.makeFirstResponder_(ctrl.name_field)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        focused = bool(getattr(self, '_focused', False))
        hovered = bool(getattr(self, '_hovered', False))
        has_error = bool(getattr(self, '_has_error', False))
        inset = NSMakeRect(0.5, 0.5, max(0.0, float(b.size.width) - 1.0),
                           max(0.0, float(b.size.height) - 1.0))
        pill = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(inset, 8.5, 8.5)
        if has_error:
            fill, stroke, lw = p['error_bg'], p['error_ink'].colorWithAlphaComponent_(0.55), 1.0
        elif focused:
            fill, stroke, lw = p['input_focus_bg'], p['focus_border'], 1.0
        elif hovered:
            fill, stroke, lw = p['input_hover_bg'], p['input_border_hover'], 0.75
        else:
            fill, stroke, lw = p['input_bg'], p['input_border'], 0.75
        _source_over_path(pill, fill=fill, stroke=stroke, line_width=lw)
        icon = getattr(self, '_icon', None)
        if icon is not None:
            _draw_tinted_symbol(icon, NSMakeRect(10.0, 9.5, 15.0, 15.0),
                                p['ink_primary'] if focused else p['ink_secondary'],
                                alpha_mult=0.85 if focused else 0.75)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _DocPopFlatPillButton(AK.NSButton):
    def acceptsFirstResponder(self):
        return False

    def isFlipped(self):
        return True

    def updateTrackingAreas(self):
        objc.super(_DocPopFlatPillButton, self).updateTrackingAreas()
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
        objc.super(_DocPopFlatPillButton, self).mouseDown_(event)
        self._pressed = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            objc.super(_DocPopFlatPillButton, self).drawRect_(dirty_rect)
            return
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        enabled = bool(self.isEnabled())
        hovered = bool(getattr(self, '_hovered', False)) and enabled
        pressed = bool(getattr(self, '_pressed', False)) and enabled
        variant = getattr(self, '_variant', 'pill')
        radius = float(getattr(self, '_radius', 6.5))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, radius, radius)

        fill = stroke = None
        if variant == 'ghost':
            if pressed:
                fill = p['row_press']
            elif hovered:
                fill = p['row_hover']
            ink = p['accent'] if getattr(self, '_accent_ink', False) else p['ink_primary']
        elif variant == 'accent':
            fill = p['accent_press'] if pressed else (p['accent_hover'] if hovered else p['accent_bg'])
            ink = p['accent']
        elif variant == 'warn':
            fill = p['warn_btn_press'] if pressed else (p['warn_btn_hover'] if hovered else p['warn_btn_bg'])
            stroke = p['warn_btn_border']
            ink = p['warn_btn_ink']
        else:
            fill = p['row_press'] if pressed else (p['row_hover'] if hovered else p['input_bg'])
            ink = p['ink_primary']
        if not enabled:
            ink = p['ink_muted'].colorWithAlphaComponent_(0.42)

        if fill is not None or stroke is not None:
            _source_over_path(path, fill=fill, stroke=stroke, line_width=0.75)

        title = str(self.title() or '')
        fsize = float(getattr(self, '_label_size', 12.0))
        weight = getattr(AK, 'NSFontWeightMedium', 0.23)
        attrs = {AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(fsize, weight),
                 AK.NSForegroundColorAttributeName: ink}
        ns_s = AK.NSString.stringWithString_(title)
        sz = ns_s.sizeWithAttributes_(attrs)
        chev = getattr(self, '_trailing_chevron', None)
        if chev is not None:
            cw, gap = 9.0, 4.0
            total_w = float(sz.width) + gap + cw
            tx = (w - total_w) / 2.0
            ns_s.drawAtPoint_withAttributes_(NSMakePoint(tx, (h - float(sz.height)) / 2.0), attrs)
            _draw_tinted_symbol(chev, NSMakeRect(tx + float(sz.width) + gap, (h - 9.0) / 2.0, cw, 9.0),
                                ink, alpha_mult=0.75)
        elif title:
            ns_s.drawAtPoint_withAttributes_(
                NSMakePoint((w - float(sz.width)) / 2.0, (h - float(sz.height)) / 2.0), attrs)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _DocPopMenuRowButton(AK.NSButton):
    """Full-width native macOS menu-style hover row (transparent at rest, zero clunky grey block)."""
    def acceptsFirstResponder(self):
        return False

    def isFlipped(self):
        return True

    def updateTrackingAreas(self):
        objc.super(_DocPopMenuRowButton, self).updateTrackingAreas()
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
        objc.super(_DocPopMenuRowButton, self).mouseDown_(event)
        self._pressed = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        enabled = bool(self.isEnabled())
        hovered = bool(getattr(self, '_hovered', False)) and enabled
        pressed = bool(getattr(self, '_pressed', False)) and enabled
        if pressed or hovered:
            bg = p['row_press'] if pressed else p['row_hover']
            _source_over_path(AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 7.0, 7.0), fill=bg)

        alpha_m = 1.0 if enabled else 0.38
        badge = str(getattr(self, '_badge_text', '') or '')
        sym = getattr(self, '_active_symbol', None) if badge else getattr(self, '_symbol', None)
        icon_tint = p['success_ink'] if badge else p['ink_secondary']
        _draw_tinted_symbol(sym, NSMakeRect(10.0, (h - 15.0) / 2.0, 15.0, 15.0), icon_tint, alpha_mult=alpha_m)

        title = str(self.title() or '')
        label_c = p['ink_primary'].colorWithAlphaComponent_(alpha_m) if not enabled else p['ink_primary']
        attrs = {
            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(13.0, 0.0),
            AK.NSForegroundColorAttributeName: label_c,
        }
        ns_s = AK.NSString.stringWithString_(title)
        sz = ns_s.sizeWithAttributes_(attrs)
        ns_s.drawAtPoint_withAttributes_(NSMakePoint(33.0, (h - float(sz.height)) / 2.0), attrs)

        if badge:
            b_attrs = {
                AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(10.5, getattr(AK, 'NSFontWeightMedium', 0.23)),
                AK.NSForegroundColorAttributeName: p['success_ink'],
            }
            b_ns = AK.NSString.stringWithString_(badge)
            b_sz = b_ns.sizeWithAttributes_(b_attrs)
            bw = float(b_sz.width) + 14.0
            bx = w - 10.0 - bw
            by = (h - 18.0) / 2.0
            _source_over_path(AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(bx, by, bw, 18.0), 5.0, 5.0), fill=p['success_bg'])
            b_ns.drawAtPoint_withAttributes_(NSMakePoint(bx + 7.0, by + (18.0 - float(b_sz.height)) / 2.0), b_attrs)
        elif hovered and getattr(self, '_hover_chevron', None) is not None:
            _draw_tinted_symbol(self._hover_chevron, NSMakeRect(w - 19.0, (h - 10.0) / 2.0, 9.0, 10.0),
                                p['ink_chevron'])

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _DocPopCalloutCardView(_DocPopFlippedView):
    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        inset = NSMakeRect(0.5, 0.5, max(0.0, float(b.size.width) - 1.0),
                           max(0.0, float(b.size.height) - 1.0))
        radius = float(getattr(self, '_radius', 10.0))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(inset, radius, radius)
        variant = getattr(self, '_variant', 'warn')
        if variant == 'error':
            fill, border, icon_c = p['error_bg'], p['error_border'], p['error_ink']
        elif variant == 'notice':
            fill, border, icon_c = p['notice_bg'], p['notice_border'], p['accent']
        else:
            fill, border, icon_c = p['warn_bg'], p['warn_border'], p['warn_icon']
        _source_over_path(path, fill=fill, stroke=border, line_width=1.0)
        icon = getattr(self, '_icon', None)
        if icon is not None:
            iy = 9.5 if variant == 'error' else 11.0
            _draw_tinted_symbol(icon, NSMakeRect(11.0, iy, 14.0, 14.0), icon_c)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class MDPreviewDocPopoverController(NSObject):
    @objc.python_method
    def configure(self, get_state, on_rename, on_move, on_save=None, on_save_as=None,
                  on_reveal=None, translate=lambda en, zh: en):
        self._get_state = get_state
        self._on_rename = on_rename
        self._on_move = on_move
        self._on_save = on_save
        self._on_save_as = on_save_as
        self._on_reveal = on_reveal
        self._translate = translate
        self._palette = _make_palette()
        self._anchor_view = None
        self._on_open_change = None
        self._rename_error = ''
        self._same_folder_notice = False
        self._conflict_msg = ''
        self._pending_dest = None
        self._pending_refs = None
        self._pending_dirty = False
        self._copied_token = 0
        self._notice_token = 0
        self._anim_token = 0
        self._is_copied = False
        self._state = {}
        self.popover = None
        self.root_view = None
        self.name_pill = None
        self.name_field = None
        self.apply_btn = None
        self.path_label = None
        self.move_btn = None
        self.copy_btn = None
        self.finder_btn = None
        self.card_view = None
        return self

    @objc.python_method
    def _ensure_popover(self):
        if self.popover is not None:
            return
        pop = AK.NSPopover.alloc().init()
        pop.setBehavior_(getattr(AK, 'NSPopoverBehaviorTransient', 1))
        if hasattr(pop, 'setAnimates_'):
            pop.setAnimates_(True)
        pop.setDelegate_(self)
        vc = AK.NSViewController.alloc().init()
        root = _DocPopRootView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, POPOVER_WIDTH, 186.0))
        root._palette = self._palette
        root.setAutoresizingMask_(
            getattr(AK, 'NSViewWidthSizable', 2) | getattr(AK, 'NSViewHeightSizable', 16))
        if hasattr(root, 'setWantsLayer_'):
            root.setWantsLayer_(False)
        vc.setView_(root)
        pop.setContentViewController_(vc)
        pop.setContentSize_(NSMakeSize(POPOVER_WIDTH, 186.0))
        self.popover = pop
        self.root_view = root

    @objc.python_method
    def is_shown(self):
        return bool(self.popover is not None and self.popover.isShown())

    @objc.python_method
    def toggle(self, anchor_view, on_open_change=None):
        self._anchor_view = anchor_view
        self._on_open_change = on_open_change
        if self.is_shown():
            self.popover.performClose_(None)
            return
        self._reset_transient()
        self._show_anchored(animate=False)

    @objc.python_method
    def _reset_transient(self):
        self._rename_error = ''
        self._same_folder_notice = False
        self._conflict_msg = ''
        self._pending_dest = None
        self._pending_refs = None
        self._pending_dirty = False
        self._is_copied = False

    @objc.python_method
    def _show_anchored(self, animate=False):
        self._ensure_popover()
        self._state = dict(self._get_state() or {}) if callable(self._get_state) else {}
        win = self._anchor_view.window() if self._anchor_view is not None else None
        if win is not None and hasattr(win, 'effectiveAppearance') and hasattr(self.popover, 'setAppearance_'):
            self.popover.setAppearance_(win.effectiveAppearance())
        self._rebuild_ui(animate=animate)
        if self._anchor_view is not None:
            edge = getattr(AK, 'NSMinYEdge', 1)
            self.popover.showRelativeToRect_ofView_preferredEdge_(
                self._anchor_view.bounds(), self._anchor_view, edge)
        if callable(self._on_open_change):
            self._on_open_change(True)
        if self.name_field is not None and not self._pending_dest and not self._conflict_msg:
            self._focus_and_select_stem()

    @objc.python_method
    def _focus_and_select_stem(self):
        win = self.root_view.window() if self.root_view is not None else None
        if win is None or self.name_field is None:
            return
        win.makeFirstResponder_(self.name_field)
        editor = self.name_field.currentEditor() if hasattr(self.name_field, 'currentEditor') else None
        if editor is not None:
            full = str(self.name_field.stringValue() or '')
            stem, _ext = split_filename_stem(full)
            utf16_len = len(stem.encode('utf-16-le')) // 2
            editor.setSelectedRange_(NSMakeRange(0, utf16_len))

    def popoverDidClose_(self, notification):
        self._copied_token += 1
        self._notice_token += 1
        self._anim_token += 1
        self._is_copied = False
        if callable(self._on_open_change):
            self._on_open_change(False)

    @objc.python_method
    def _make_pill_button(self, title, frame, action, *, variant='pill', radius=6.5,
                          label_size=11.5, accent_ink=False, trailing_chevron=None):
        btn = _DocPopFlatPillButton.alloc().initWithFrame_(frame)
        btn.setBordered_(False)
        btn.setTitle_(title)
        btn.setTarget_(self)
        btn.setAction_(action)
        btn._palette = self._palette
        btn._variant = variant
        btn._radius = radius
        btn._label_size = label_size
        btn._accent_ink = accent_ink
        btn._trailing_chevron = trailing_chevron
        btn._hovered = False
        btn._pressed = False
        return btn

    @objc.python_method
    def _rebuild_ui(self, animate=False):
        if self.root_view is None:
            return
        t = self._translate
        st = self._state or {}
        path = st.get('path') or ''
        title = st.get('title') or (os.path.basename(path) if path else 'Untitled.md')
        is_untitled = bool(st.get('is_untitled') or not path)
        prev_name = str(self.name_field.stringValue()) if self.name_field is not None else title
        current_input = prev_name if self._rename_error else title

        for sub in list(self.root_view.subviews()):
            sub.removeFromSuperview()

        med = getattr(AK, 'NSFontWeightMedium', 0.23)
        y = PAD_TOP

        # Top: clean editable filename capsule (no redundant "Name" label)
        pill = _DocPopFieldPillView.alloc().initWithFrame_(NSMakeRect(PAD_X, y, INNER_W, 34.0))
        pill._palette = self._palette
        pill._controller = self
        pill._icon = _symbol('doc.text', size=13.5, weight=0.0)
        pill._focused = False
        pill._hovered = False
        pill._has_error = bool(self._rename_error)

        apply_title = t('Apply', '应用')
        apply_w = max(46.0, min(62.0, _measure_text(apply_title, 11.5, med) + 16.0))
        apply_btn = self._make_pill_button(
            apply_title, NSMakeRect(INNER_W - apply_w - 5.0, 6.0, apply_w, 22.0),
            'performApplyRename:', variant='accent', radius=6.0, label_size=11.5)
        show_apply = (current_input.strip() != title.strip()) or bool(self._rename_error)
        apply_btn.setHidden_(not show_apply)

        nf_w = (INNER_W - apply_w - 42.0) if show_apply else (INNER_W - 41.0)
        nf = AK.NSTextField.alloc().initWithFrame_(NSMakeRect(31.0, 8.0, max(60.0, nf_w), 18.0))
        nf.setStringValue_(current_input)
        nf.setBordered_(False)
        nf.setBezeled_(False)
        nf.setDrawsBackground_(False)
        nf.setBackgroundColor_(AK.NSColor.clearColor())
        nf.setFont_(AK.NSFont.systemFontOfSize_weight_(13.5, 0.0))
        nf.setTextColor_(self._palette['ink_primary'])
        nf.setDelegate_(self)
        nf.setTarget_(self)
        nf.setAction_('performApplyRename:')
        if hasattr(AK, 'NSFocusRingTypeNone') and hasattr(nf, 'setFocusRingType_'):
            nf.setFocusRingType_(AK.NSFocusRingTypeNone)
        if hasattr(nf, 'setUsesSingleLineMode_'):
            nf.setUsesSingleLineMode_(True)
        if hasattr(nf, 'cell') and nf.cell() is not None:
            if hasattr(nf.cell(), 'setScrollable_'):
                nf.cell().setScrollable_(True)
            if hasattr(nf.cell(), 'setWraps_'):
                nf.cell().setWraps_(False)

        pill.addSubview_(nf)
        pill.addSubview_(apply_btn)
        self.root_view.addSubview_(pill)
        self.name_pill = pill
        self.name_field = nf
        self.apply_btn = apply_btn
        y += 34.0

        if self._rename_error:
            err_h = _measure_wrapped_height(self._rename_error, INNER_W - 6.0, 11.5)
            self.root_view.addSubview_(_label(
                self._rename_error, NSMakeRect(PAD_X + 2.0, y + 6.0, INNER_W - 4.0, err_h),
                size=11.5, weight=0.0, color=self._palette['error_ink'], wraps=True))
            y += err_h + 7.0

        # Middle: airy 2-line folder hierarchy + quiet ghost Move… ›
        y += 14.0
        badge = _DocPopFolderBadgeView.alloc().initWithFrame_(NSMakeRect(PAD_X, y + 2.0, 30.0, 30.0))
        badge._palette = self._palette
        badge._untitled = is_untitled
        badge._icon = _symbol('folder' if is_untitled else ('folder.fill', 'folder'), size=14.0, weight=0.0)
        self.root_view.addSubview_(badge)

        move_title = t('Save…', '存储…') if is_untitled else t('Move…', '移动…')
        move_w = max(58.0, min(92.0, _measure_text(move_title, 12.0, med) + 28.0))
        move_x = POPOVER_WIDTH - ROW_INSET_X - move_w
        move_btn = self._make_pill_button(
            move_title, NSMakeRect(move_x, y + 4.0, move_w, 26.0),
            'performMoveClick:', variant='ghost', radius=6.5, label_size=12.0,
            accent_ink=True, trailing_chevron=_symbol('chevron.right', size=9.0, weight=med))
        self.root_view.addSubview_(move_btn)
        self.move_btn = move_btn

        hw = max(60.0, move_x - (PAD_X + 40.0) - 6.0)
        if is_untitled:
            pl = _label(t('Not saved yet', '尚未保存'),
                        NSMakeRect(PAD_X + 40.0, y + 9.0, hw, 16.0),
                        size=13.0, weight=0.0, color=self._palette['ink_muted'])
            self.root_view.addSubview_(pl)
            self.path_label = pl
        else:
            folder_name, parent_path = _split_folder_hierarchy(path)
            full_dir = os.path.dirname(os.path.abspath(path))
            if parent_path:
                l1 = _label(folder_name, NSMakeRect(PAD_X + 40.0, y + 1.0, hw, 17.0),
                            size=13.0, weight=med, color=self._palette['ink_primary'],
                            line_break=getattr(AK, 'NSLineBreakByTruncatingTail', 4))
                l2 = _label(parent_path, NSMakeRect(PAD_X + 40.0, y + 18.0, hw, 15.0),
                            size=11.0, weight=0.0, color=self._palette['ink_muted'],
                            line_break=getattr(AK, 'NSLineBreakByTruncatingMiddle', 5))
                l1.setToolTip_(full_dir)
                l2.setToolTip_(full_dir)
                self.root_view.addSubview_(l1)
                self.root_view.addSubview_(l2)
                self.path_label = l1
            else:
                l1 = _label(folder_name, NSMakeRect(PAD_X + 40.0, y + 9.0, hw, 17.0),
                            size=13.0, weight=med, color=self._palette['ink_primary'])
                l1.setToolTip_(full_dir)
                self.root_view.addSubview_(l1)
                self.path_label = l1
        y += 34.0

        # Mutually exclusive inline callout slot
        self.card_view = None
        if self._pending_dest and (self._pending_refs or self._pending_dirty):
            refs = self._pending_refs or {'images': 0, 'links': 0, 'total': 0}
            has_refs = refs.get('total', 0) > 0
            dest_name = os.path.basename(self._pending_dest) or self._pending_dest
            if has_refs:
                card_variant = 'warn'
                card_icon = _symbol('exclamationmark.triangle.fill', size=13.0, weight=0.0)
                c_title = t('Relative links may break', '相对链接可能会失效')
                parts = []
                if refs.get('images', 0) > 0:
                    n = refs['images']
                    parts.append(t(f'{n} relative image' + ('s' if n != 1 else ''), f'{n} 张相对路径图片'))
                if refs.get('links', 0) > 0:
                    n = refs['links']
                    parts.append(t(f'{n} relative link' + ('s' if n != 1 else ''), f'{n} 个相对路径链接'))
                ref_summary = t(' and ', ' 和 ').join(parts)
                c_body = t(
                    f'Found {ref_summary}. Moving to “{dest_name}” may break them.',
                    f'文档包含 {ref_summary}，移动到 “{dest_name}” 后可能会失效。',
                )
                if self._pending_dirty:
                    c_body += ' ' + t('Unsaved changes will be saved first.', '未保存的修改会先保存。')
                ok_label = t('Save & Move Anyway', '保存并仍要移动') if self._pending_dirty else t('Move Anyway', '仍要移动')
                title_c, body_c, ok_variant = self._palette['warn_title'], self._palette['warn_body'], 'warn'
            else:
                card_variant = 'notice'
                card_icon = _symbol('square.and.pencil', size=12.5, weight=0.0)
                c_title = t('Save changes before moving?', '移动前先保存修改？')
                c_body = t(
                    f'Your latest edits will be saved before moving to “{dest_name}”.',
                    f'移动到 “{dest_name}” 前会先保存当前修改。',
                )
                ok_label = t('Save & Move', '保存并移动')
                title_c, body_c, ok_variant = self._palette['ink_primary'], self._palette['ink_secondary'], 'accent'

            body_h = _measure_wrapped_height(c_body, INNER_W - 44.0, 11.5)
            card_h = 28.0 + body_h + 12.0 + 26.0 + 10.0
            y += 10.0
            card = _DocPopCalloutCardView.alloc().initWithFrame_(NSMakeRect(PAD_X, y, INNER_W, card_h))
            card._palette = self._palette
            card._variant = card_variant
            card._icon = card_icon
            card.addSubview_(_label(c_title, NSMakeRect(32.0, 10.0, INNER_W - 44.0, 16.0),
                                    size=12.0, weight=med, color=title_c))
            card.addSubview_(_label(c_body, NSMakeRect(32.0, 28.0, INNER_W - 44.0, body_h),
                                    size=11.5, weight=0.0, color=body_c, wraps=True))
            ok_w = max(84.0, min(156.0, _measure_text(ok_label, 11.5, med) + 22.0))
            ok_x = INNER_W - 10.0 - ok_w
            ok_btn = self._make_pill_button(
                ok_label, NSMakeRect(ok_x, card_h - 36.0, ok_w, 26.0),
                'performConfirmMove:', variant=ok_variant, radius=6.5, label_size=11.5)
            cancel_btn = self._make_pill_button(
                t('Cancel', '取消'), NSMakeRect(ok_x - 8.0 - 54.0, card_h - 36.0, 54.0, 26.0),
                'performCancelMove:', variant='ghost', radius=6.5, label_size=11.5)
            card.addSubview_(cancel_btn)
            card.addSubview_(ok_btn)
            self.root_view.addSubview_(card)
            self.card_view = card
            y += card_h
        elif self._conflict_msg:
            msg_h = _measure_wrapped_height(self._conflict_msg, INNER_W - 40.0, 11.5)
            card_h = max(32.0, msg_h + 16.0)
            y += 10.0
            card = _DocPopCalloutCardView.alloc().initWithFrame_(NSMakeRect(PAD_X, y, INNER_W, card_h))
            card._palette = self._palette
            card._variant = 'error'
            card._radius = 8.0
            card._icon = _symbol('exclamationmark.circle.fill', size=12.5, weight=0.0)
            card.addSubview_(_label(self._conflict_msg, NSMakeRect(30.0, 8.0, INNER_W - 40.0, msg_h),
                                    size=11.5, weight=0.0, color=self._palette['error_ink'], wraps=True))
            self.root_view.addSubview_(card)
            self.card_view = card
            y += card_h
        elif self._same_folder_notice:
            y += 8.0
            self.root_view.addSubview_(_label(
                t('Already in this folder.', '文件已在当前文件夹中。'),
                NSMakeRect(PAD_X, y, INNER_W, 15.0),
                size=11.5, weight=0.0, color=self._palette['ink_muted']))
            y += 15.0

        # Translucent divider + native menu-style action rows
        y += 12.0
        self.root_view._divider_y = y
        y += 7.0

        copy_btn = _DocPopMenuRowButton.alloc().initWithFrame_(NSMakeRect(ROW_INSET_X, y, ROW_W, 30.0))
        copy_btn.setBordered_(False)
        copy_btn.setTitle_(t('Copy Path', '复制路径'))
        copy_btn.setTarget_(self)
        copy_btn.setAction_('performCopyPath:')
        copy_btn._palette = self._palette
        copy_btn._symbol = _symbol('doc.on.doc', size=13.0, weight=0.0)
        copy_btn._active_symbol = _symbol('checkmark', size=12.5, weight=med)
        copy_btn._badge_text = t('Copied', '已复制') if self._is_copied else ''
        copy_btn._hover_chevron = None
        copy_btn._hovered = False
        copy_btn._pressed = False
        copy_btn.setEnabled_(not is_untitled)
        self.root_view.addSubview_(copy_btn)
        self.copy_btn = copy_btn
        y += 32.0

        finder_btn = _DocPopMenuRowButton.alloc().initWithFrame_(NSMakeRect(ROW_INSET_X, y, ROW_W, 30.0))
        finder_btn.setBordered_(False)
        finder_btn.setTitle_(t('Show in Finder', '在访达中显示'))
        finder_btn.setTarget_(self)
        finder_btn.setAction_('performShowInFinder:')
        finder_btn._palette = self._palette
        finder_btn._symbol = _symbol(('arrow.up.forward.square', 'folder'), size=13.0, weight=0.0)
        finder_btn._active_symbol = None
        finder_btn._badge_text = ''
        finder_btn._hover_chevron = _symbol('chevron.right', size=9.5, weight=med)
        finder_btn._hovered = False
        finder_btn._pressed = False
        finder_btn.setEnabled_(not is_untitled)
        self.root_view.addSubview_(finder_btn)
        self.finder_btn = finder_btn
        y += 30.0

        bottom_pad = PAD_BOTTOM
        if is_untitled:
            y += 6.0
            self.root_view.addSubview_(_label(
                t('Save document to copy path or reveal in Finder.', '保存文档后可复制路径或在访达中显示。'),
                NSMakeRect(PAD_X, y, INNER_W, 14.0),
                size=11.0, weight=0.0, color=self._palette['ink_muted']))
            y += 14.0
            bottom_pad = 12.0

        target_h = round(y + bottom_pad, 1)
        target_size = NSMakeSize(POPOVER_WIDTH, target_h)
        self.root_view.setNeedsDisplay_(True)

        self._anim_token += 1
        token = self._anim_token
        if animate and self.is_shown():
            def _run(use_anim):
                native_motion.anim(self.popover, use_anim).setContentSize_(target_size)

            def _done():
                if self._anim_token == token and self.popover is not None:
                    self.popover.setContentSize_(target_size)

            native_motion.animate(0.18, _run, _done, allow_animate=True)
        else:
            self.popover.setContentSize_(target_size)
            if self.root_view.superview() is None:
                self.root_view.setFrame_(NSMakeRect(0.0, 0.0, POPOVER_WIDTH, target_h))

    def controlTextDidBeginEditing_(self, notification):
        if self.name_pill is not None:
            self.name_pill._focused = True
            self.name_pill.setNeedsDisplay_(True)

    def controlTextDidEndEditing_(self, notification):
        if self.name_pill is not None:
            self.name_pill._focused = False
            self.name_pill.setNeedsDisplay_(True)

    def controlTextDidChange_(self, notification):
        if self.name_field is None or self.apply_btn is None:
            return
        cur = str(self.name_field.stringValue() or '').strip()
        orig = str((self._state or {}).get('title') or '').strip()
        show = (cur != orig)
        if self._rename_error:
            self._rename_error = ''
            if self.name_pill is not None:
                self.name_pill._has_error = False
                self.name_pill.setNeedsDisplay_(True)
            self._rebuild_ui(animate=True)
            return
        self.apply_btn.setHidden_(not show)
        apply_w = float(self.apply_btn.frame().size.width)
        nf_w = (INNER_W - apply_w - 42.0) if show else (INNER_W - 41.0)
        self.name_field.setFrame_(NSMakeRect(31.0, 8.0, max(60.0, nf_w), 18.0))

    def control_textView_doCommandBySelector_(self, control, text_view, selector):
        sel_name = selector.decode('utf-8') if isinstance(selector, bytes) else str(selector or '')
        if sel_name == 'cancelOperation:':
            if self._pending_dest or self._conflict_msg or self._same_folder_notice:
                self._reset_transient()
                self._rebuild_ui(animate=True)
                return True
            if self.popover is not None:
                self.popover.performClose_(None)
            return True
        if sel_name == 'insertNewline:':
            self.performApplyRename_(control)
            return True
        return False

    def performApplyRename_(self, sender):
        if self.name_field is None:
            return
        st = self._state or {}
        path = st.get('path') or ''
        is_untitled = bool(st.get('is_untitled') or not path)
        raw = str(self.name_field.stringValue() or '')
        ok, result, is_noop = validate_new_filename(raw, None if is_untitled else path, self._translate)
        if not ok:
            self._rename_error = result
            self._rebuild_ui(animate=True)
            return
        if is_noop:
            self._rename_error = ''
            if self.popover is not None:
                self.popover.performClose_(None)
            return
        if is_untitled:
            if self.popover is not None:
                self.popover.performClose_(None)
            if callable(self._on_save_as):
                self._on_save_as(result)
            return
        if callable(self._on_rename):
            res = self._on_rename(result) or {}
            if not res.get('success'):
                self._rename_error = res.get('error') or self._translate('Rename failed.', '重命名失败。')
                self._rebuild_ui(animate=True)
                return
        self._rename_error = ''
        if self.popover is not None:
            self.popover.performClose_(None)

    def performMoveClick_(self, sender):
        st = self._state or {}
        path = st.get('path') or ''
        is_untitled = bool(st.get('is_untitled') or not path)
        if self.popover is not None:
            self.popover.performClose_(None)
        if is_untitled:
            if callable(self._on_save_as):
                raw = str(self.name_field.stringValue() or '') if self.name_field is not None else ''
                self._on_save_as(raw.strip() or 'Untitled.md')
            return
        win = self._anchor_view.window() if self._anchor_view is not None else None
        if win is None or not hasattr(AK, 'NSOpenPanel'):
            return
        panel = AK.NSOpenPanel.openPanel()
        panel.setCanChooseDirectories_(True)
        panel.setCanChooseFiles_(False)
        panel.setAllowsMultipleSelection_(False)
        panel.setCanCreateDirectories_(True)
        panel.setPrompt_(self._translate('Move Here', '移到这里'))
        cur_dir = os.path.dirname(os.path.abspath(path))
        panel.setDirectoryURL_(Foundation.NSURL.fileURLWithPath_(cur_dir))

        def _done(code):
            if int(code) != 1:
                return
            url = panel.URL()
            dest_dir = str(url.path()) if url is not None else ''
            if dest_dir:
                self._evaluate_move(dest_dir)

        panel.beginSheetModalForWindow_completionHandler_(win, _done)

    @objc.python_method
    def _evaluate_move(self, dest_dir):
        st = dict(self._get_state() or {}) if callable(self._get_state) else {}
        path = st.get('path') or ''
        if not path:
            return
        cur_dir = os.path.realpath(os.path.dirname(os.path.abspath(path)))
        target_dir = os.path.realpath(dest_dir)
        self._reset_transient()
        if cur_dir == target_dir:
            self._same_folder_notice = True
            self._show_anchored(animate=False)
            self._notice_token += 1
            tok = self._notice_token

            def _clear(_timer):
                if self._notice_token == tok and self.is_shown():
                    self._same_folder_notice = False
                    self._rebuild_ui(animate=True)

            NSTimer.scheduledTimerWithTimeInterval_repeats_block_(2.0, False, _clear)
            return

        filename = os.path.basename(path)
        dest_file = os.path.join(dest_dir, filename)
        if os.path.exists(dest_file):
            self._conflict_msg = self._translate(
                f'A file named “{filename}” already exists here.',
                f'目标文件夹已存在名为 “{filename}” 的文件。',
            )
            self._show_anchored(animate=False)
            return

        dirty = bool(st.get('dirty'))
        refs = scan_relative_refs(st.get('content') or '')
        if refs.get('total', 0) > 0 or dirty:
            self._pending_dest = dest_dir
            self._pending_refs = refs
            self._pending_dirty = dirty
            self._show_anchored(animate=False)
            return

        if callable(self._on_move):
            res = self._on_move(dest_dir, save_first=False) or {}
            if not res.get('success'):
                self._conflict_msg = res.get('error') or self._translate('Move failed.', '移动失败。')
                self._show_anchored(animate=False)

    def performConfirmMove_(self, sender):
        dest_dir = self._pending_dest
        save_first = bool(self._pending_dirty)
        if not dest_dir:
            return
        if callable(self._on_move):
            res = self._on_move(dest_dir, save_first=save_first) or {}
            if not res.get('success'):
                self._pending_dest = None
                self._pending_refs = None
                self._pending_dirty = False
                self._conflict_msg = res.get('error') or self._translate('Move failed.', '移动失败。')
                self._rebuild_ui(animate=True)
                return
        self._reset_transient()
        if self.popover is not None:
            self.popover.performClose_(None)

    def performCancelMove_(self, sender):
        self._reset_transient()
        self._rebuild_ui(animate=True)

    def performCopyPath_(self, sender):
        path = (self._state or {}).get('path') or ''
        if not path:
            return
        pb = AK.NSPasteboard.generalPasteboard()
        if pb is not None:
            pb.clearContents()
            pb.setString_forType_(path, getattr(AK, 'NSPasteboardTypeString', 'public.utf8-plain-text'))
        self._is_copied = True
        if self.copy_btn is not None:
            self.copy_btn._badge_text = self._translate('Copied', '已复制')
            self.copy_btn.setNeedsDisplay_(True)
        self._copied_token += 1
        tok = self._copied_token

        def _revert(_timer):
            if self._copied_token == tok and self.is_shown():
                self._is_copied = False
                if self.copy_btn is not None:
                    self.copy_btn._badge_text = ''
                    self.copy_btn.setNeedsDisplay_(True)

        NSTimer.scheduledTimerWithTimeInterval_repeats_block_(1.5, False, _revert)

    def performShowInFinder_(self, sender):
        path = (self._state or {}).get('path') or ''
        if not path:
            return
        if callable(self._on_reveal):
            self._on_reveal(path)
        elif hasattr(AK, 'NSWorkspace'):
            ws = AK.NSWorkspace.sharedWorkspace()
            url = Foundation.NSURL.fileURLWithPath_(path)
            if hasattr(ws, 'activateFileViewerSelectingURLs_'):
                ws.activateFileViewerSelectingURLs_([url])
        if self.popover is not None:
            self.popover.performClose_(None)


def install(window, *, get_state, on_rename, on_move, on_save=None, on_save_as=None,
            on_reveal=None, translate=lambda en, zh: en):
    """Attach a per-window titlebar document popover controller."""
    if window is None:
        return None
    ctrl = MDPreviewDocPopoverController.alloc().init().configure(
        get_state=get_state,
        on_rename=on_rename,
        on_move=on_move,
        on_save=on_save,
        on_save_as=on_save_as,
        on_reveal=on_reveal,
        translate=translate,
    )
    window._native_doc_popover = ctrl
    return ctrl
