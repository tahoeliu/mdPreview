"""High-craft native macOS Preferences window for mdPreview.

Pure PyObjC AppKit implementation modeled after the user's reference design:
- Left sidebar with uppercase group label, monochrome SF Symbol icons, soft pill selection
- Right pure-white/charcoal detail pane with large title + description subtitle
- Bordered rounded cards with inset hairline separators
- Custom pill segmented controls, pill dropdown popups, pill switches, and option cards
All colors resolve dynamically for Light and Dark mode with zero baked CGColors.
"""
import logging

import AppKit as AK
from Foundation import NSMakePoint, NSMakeRect, NSObject
from PyObjCTools import AppHelper
import objc

from mdpreview_core import native_motion

WINDOW_WIDTH = 740.0
WINDOW_HEIGHT = 588.0
SIDEBAR_WIDTH = 210.0
DETAIL_WIDTH = WINDOW_WIDTH - SIDEBAR_WIDTH  # 530.0
CARD_X = 28.0
CARD_WIDTH = DETAIL_WIDTH - 2.0 * CARD_X  # 474.0
CARD_PAD = 16.0

_TAB_SPECS = (
    ('general', 'gearshape', 'General', '通用',
     'Configure appearance, language, and startup defaults.',
     '配置外观、界面语言与启动默认项。'),
    ('reading', 'book', 'Reading', '阅读',
     'Tune typography, reading width, and content syncing.',
     '调整字体排版、阅读宽度与内容同步。'),
    ('export', 'square.and.arrow.up', 'Export', '导出',
     'Choose layout and formatting options for PDF and PNG exports.',
     '设置 PDF 与 PNG 导出的页面布局和选项。'),
    ('about', 'info.circle', 'About', '关于',
     'Version details, updates, and project links.',
     '查看版本信息、检查更新与项目链接。'),
)
_TAB_IDS = [t[0] for t in _TAB_SPECS]

_controller = None


def _rgb(hx, alpha=1.0):
    return AK.NSColor.colorWithSRGBRed_green_blue_alpha_(
        ((hx >> 16) & 255) / 255.0, ((hx >> 8) & 255) / 255.0, (hx & 255) / 255.0, alpha)


def _dyn(lh, dh, la=1.0, da=1.0):
    factory = getattr(AK.NSColor, 'colorWithName_dynamicProvider_', None)
    if callable(factory):
        return factory(None, lambda ap: _rgb(dh, da) if ap.bestMatchFromAppearancesWithNames_(
            ['NSAppearanceNameDarkAqua', 'NSAppearanceNameAqua']) == 'NSAppearanceNameDarkAqua' else _rgb(lh, la))
    return _rgb(lh, la)


def _make_palette():
    return {
        'sidebar_bg': _dyn(0xF7F7F8, 0x18181A),
        'detail_bg': _dyn(0xFFFFFF, 0x1E1E1F),
        'card_bg': _dyn(0xFFFFFF, 0x252528),
        'card_border': _dyn(0x000000, 0xFFFFFF, 0.065, 0.10),
        'divider': _dyn(0x000000, 0xFFFFFF, 0.07, 0.09),
        'row_sep': _dyn(0x000000, 0xFFFFFF, 0.06, 0.08),
        'nav_selected': _dyn(0x000000, 0xFFFFFF, 0.07, 0.10),
        'nav_hover': _dyn(0x000000, 0xFFFFFF, 0.04, 0.05),
        'pill_bg': _dyn(0xF0F0F2, 0x2E2E32),
        'pill_hover': _dyn(0xE6E6EA, 0x38383D),
        'pill_thumb': _dyn(0xFFFFFF, 0x44444A),
        'pill_thumb_border': _dyn(0x000000, 0xFFFFFF, 0.07, 0.10),
        'switch_off': _dyn(0xD8D8DC, 0x48484D),
        'switch_on': _dyn(0x0066D6, 0x4DA2FF),
        'option_sel_bg': _dyn(0x0066D6, 0x4DA2FF, 0.08, 0.16),
        'option_sel_border': _dyn(0x0066D6, 0x4DA2FF, 0.55, 0.65),
        'ink_primary': _dyn(0x1D1D1F, 0xF0F0F2),
        'ink_secondary': _dyn(0x48484D, 0xC4C4CC),
        'ink_muted': _dyn(0x6E6E73, 0x9A9AA4),
    }


def _symbol(name, size=14.0, weight=0.0):
    if not hasattr(AK.NSImage, 'imageWithSystemSymbolName_accessibilityDescription_'):
        return None
    img = AK.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, name)
    if img is None:
        return None
    cfg_cls = getattr(AK, 'NSImageSymbolConfiguration', None)
    if cfg_cls is not None and hasattr(cfg_cls, 'configurationWithPointSize_weight_scale_'):
        try:
            styled = img.imageWithSymbolConfiguration_(
                cfg_cls.configurationWithPointSize_weight_scale_(size, weight, 2))
            if styled is not None:
                img = styled
        except Exception:
            pass
    if hasattr(img, 'setTemplate_'):
        img.setTemplate_(True)
    return img


def _draw_tinted_symbol(img, rect, color):
    if img is None:
        return
    copy = img.copy()
    copy.setTemplate_(False)
    copy.lockFocus()
    color.set()
    AK.NSRectFillUsingOperation(NSMakeRect(0, 0, copy.size().width, copy.size().height),
                                getattr(AK, 'NSCompositingOperationSourceAtop', 5))
    copy.unlockFocus()
    isz = copy.size()
    copy.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        NSMakeRect(rect.origin.x + (rect.size.width - isz.width) / 2.0,
                   rect.origin.y + (rect.size.height - isz.height) / 2.0,
                   isz.width, isz.height),
        NSMakeRect(0.0, 0.0, isz.width, isz.height),
        getattr(AK, 'NSCompositingOperationSourceOver', 2), 1.0, True, None)


def _label(text, frame, size=13.0, weight=0.0, color=None, align=0):
    tf = AK.NSTextField.labelWithString_(str(text))
    tf.setFrame_(frame)
    tf.setFont_(AK.NSFont.systemFontOfSize_weight_(size, weight))
    if color is not None:
        tf.setTextColor_(color)
    tf.setAlignment_(align)
    tf.setLineBreakMode_(getattr(AK, 'NSLineBreakByTruncatingTail', 4))
    tf.setSelectable_(False)
    return tf


def _measure_text(text, size=13.0, weight=0.0):
    attrs = {AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(size, weight)}
    return float(AK.NSString.stringWithString_(str(text)).sizeWithAttributes_(attrs).width)


def _attach_hover(view):
    old = getattr(view, '_tracking_area', None)
    if old is not None:
        view.removeTrackingArea_(old)
    opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
            | getattr(AK, 'NSTrackingActiveInKeyWindow', 0x20)
            | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
    ta = AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(view.bounds(), opts, view, None)
    view.addTrackingArea_(ta)
    view._tracking_area = ta


class _FlippedView(AK.NSView):
    def isFlipped(self):
        return True


class _SolidView(_FlippedView):
    def drawRect_(self, dirty_rect):
        color = getattr(self, '_bg_color', None)
        if color is not None:
            color.setFill()
            AK.NSRectFillUsingOperation(self.bounds(), getattr(AK, 'NSCompositingOperationSourceOver', 2))

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _GroupCardView(_FlippedView):
    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        inset = NSMakeRect(0.5, 0.5, max(0.0, float(b.size.width) - 1.0),
                           max(0.0, float(b.size.height) - 1.0))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(inset, 14.0, 14.0)
        p['card_bg'].setFill()
        path.fill()
        p['card_border'].setStroke()
        path.setLineWidth_(0.5)
        path.stroke()

        seps = getattr(self, '_row_seps', ())
        p['row_sep'].setFill()
        op = getattr(AK, 'NSCompositingOperationSourceOver', 2)
        for sy in seps:
            AK.NSRectFillUsingOperation(
                NSMakeRect(CARD_PAD, sy, max(0.0, float(b.size.width) - 2.0 * CARD_PAD), 0.5), op)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _SidebarRowView(_FlippedView):
    def acceptsFirstResponder(self):
        return True

    def canBecomeKeyView(self):
        return True

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return getattr(AK, 'NSAccessibilityRadioButtonRole', 'AXRadioButton')

    def accessibilityLabel(self):
        return str(getattr(self, '_label_text', '') or '')

    def accessibilityValue(self):
        return 1 if getattr(self, '_selected', False) else 0

    def accessibilityPerformPress(self):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl.select_tab(self._tab_id)
            return True
        return False

    def keyDown_(self, event):
        code = int(event.keyCode()) if hasattr(event, 'keyCode') else -1
        ctrl = getattr(self, '_controller', None)
        if code in (36, 49, 76) and ctrl is not None:
            ctrl.select_tab(self._tab_id)
            return
        if code in (125, 126) and ctrl is not None and getattr(ctrl, '_nav_rows', None):
            rows = list(ctrl._nav_rows)
            try:
                idx = rows.index(self)
            except ValueError:
                idx = 0
            nxt = rows[(idx + (1 if code == 125 else -1)) % len(rows)]
            ctrl.select_tab(nxt._tab_id)
            win = self.window()
            if win is not None and hasattr(win, 'makeFirstResponder_'):
                win.makeFirstResponder_(nxt)
            return
        objc.super(_SidebarRowView, self).keyDown_(event)

    def updateTrackingAreas(self):
        objc.super(_SidebarRowView, self).updateTrackingAreas()
        _attach_hover(self)

    def mouseEntered_(self, event):
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl.select_tab(self._tab_id)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        selected = getattr(self, '_selected', False)
        if selected:
            p['nav_selected'].setFill()
            AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 8.0, 8.0).fill()
        elif getattr(self, '_hovered', False):
            p['nav_hover'].setFill()
            AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 8.0, 8.0).fill()
        win = self.window() if hasattr(self, 'window') else None
        if win is not None and hasattr(win, 'firstResponder') and win.firstResponder() is self:
            ring = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(1.0, 1.0, max(0.0, float(b.size.width) - 2.0), max(0.0, float(b.size.height) - 2.0)), 8.0, 8.0)
            p['switch_on'].setStroke()
            ring.setLineWidth_(2.0)
            ring.stroke()

        icon_color = p['ink_primary'] if selected else p['ink_secondary']
        _draw_tinted_symbol(getattr(self, '_icon', None), NSMakeRect(10.0, 8.0, 18.0, 18.0), icon_color)

        weight = getattr(AK, 'NSFontWeightMedium', 0.23) if selected else 0.0
        attrs = {
            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(13.5, weight),
            AK.NSForegroundColorAttributeName: p['ink_primary'] if selected else p['ink_secondary'],
        }
        AK.NSString.stringWithString_(str(self._label_text)).drawAtPoint_withAttributes_(
            NSMakePoint(36.0, 8.5), attrs)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _OptionCardView(_FlippedView):
    """Reference-matched selectable card with monochrome SF Symbol, title, and subtitle."""
    def acceptsFirstResponder(self):
        return True

    def canBecomeKeyView(self):
        return True

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return getattr(AK, 'NSAccessibilityRadioButtonRole', 'AXRadioButton')

    def accessibilityLabel(self):
        title = str(getattr(self, '_title_text', '') or '')
        sub = str(getattr(self, '_subtitle_text', '') or '')
        return f'{title} {sub}'.strip()

    def accessibilityValue(self):
        return 1 if getattr(self, '_selected', False) else 0

    def accessibilityPerformPress(self):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._select_appearance(self._value)
            return True
        return False

    def keyDown_(self, event):
        code = int(event.keyCode()) if hasattr(event, 'keyCode') else -1
        ctrl = getattr(self, '_controller', None)
        if code in (36, 49, 76) and ctrl is not None:
            ctrl._select_appearance(self._value)
            return
        if code in (123, 124) and ctrl is not None and getattr(ctrl, '_appearance_cards', None):
            cards = list(ctrl._appearance_cards)
            try:
                idx = cards.index(self)
            except ValueError:
                idx = 0
            nxt = cards[(idx + (1 if code == 124 else -1)) % len(cards)]
            ctrl._select_appearance(nxt._value)
            win = self.window()
            if win is not None and hasattr(win, 'makeFirstResponder_'):
                win.makeFirstResponder_(nxt)
            return
        objc.super(_OptionCardView, self).keyDown_(event)

    def updateTrackingAreas(self):
        objc.super(_OptionCardView, self).updateTrackingAreas()
        _attach_hover(self)

    def mouseEntered_(self, event):
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._select_appearance(self._value)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        selected = getattr(self, '_selected', False)
        win = self.window() if hasattr(self, 'window') else None
        focused = bool(win is not None and hasattr(win, 'firstResponder') and win.firstResponder() is self)
        lw = 2.0 if focused else (1.5 if selected else 1.0)
        rect = NSMakeRect(lw / 2.0, lw / 2.0, max(0.0, float(b.size.width) - lw),
                          max(0.0, float(b.size.height) - lw))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 12.0, 12.0)
        (p['option_sel_bg'] if selected else p['card_bg']).setFill()
        path.fill()
        if focused:
            p['switch_on'].setStroke()
        elif selected:
            p['option_sel_border'].setStroke()
        else:
            (p['ink_muted'] if getattr(self, '_hovered', False) else p['card_border']).setStroke()
        path.setLineWidth_(lw)
        path.stroke()

        _draw_tinted_symbol(
            getattr(self, '_icon', None),
            NSMakeRect(16.0, 16.0, 18.0, 18.0),
            p['ink_primary'] if selected else p['ink_secondary'],
        )
        title_attrs = {
            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(13.5, getattr(AK, 'NSFontWeightMedium', 0.23)),
            AK.NSForegroundColorAttributeName: p['ink_primary'],
        }
        AK.NSString.stringWithString_(str(self._title_text)).drawAtPoint_withAttributes_(
            NSMakePoint(16.0, 44.0), title_attrs)

        sub_attrs = {
            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(11.5, 0.0),
            AK.NSForegroundColorAttributeName: p['ink_muted'],
        }
        AK.NSString.stringWithString_(str(self._subtitle_text)).drawAtPoint_withAttributes_(
            NSMakePoint(16.0, 66.0), sub_attrs)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _SegThumbView(_FlippedView):
    """Animated pill thumb rendered behind segmented control labels."""
    def hitTest_(self, point):
        return None

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        r = float(b.size.height) / 2.0
        thumb = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, r, r)
        p['pill_thumb'].setFill()
        thumb.fill()
        p['pill_thumb_border'].setStroke()
        thumb.setLineWidth_(0.5)
        thumb.stroke()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _SegLabelsView(_FlippedView):
    """Draws segmented labels on top of the sliding _SegThumbView."""
    def hitTest_(self, point):
        return None

    def drawRect_(self, dirty_rect):
        owner = getattr(self, '_owner', None)
        p = getattr(owner, '_palette', None) if owner is not None else None
        if owner is None or p is None:
            return
        track_h = float(self.bounds().size.height)
        cur_x = 3.0
        for idx, (label_txt, seg_w) in enumerate(zip(owner._labels, owner._seg_widths)):
            selected = (idx == owner._selected_index)
            weight = getattr(AK, 'NSFontWeightMedium', 0.23) if selected else 0.0
            color = p['ink_primary'] if selected else p['ink_secondary']
            attrs = {
                AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(12.5, weight),
                AK.NSForegroundColorAttributeName: color,
            }
            ns_s = AK.NSString.stringWithString_(str(label_txt))
            sz = ns_s.sizeWithAttributes_(attrs)
            ns_s.drawAtPoint_withAttributes_(
                NSMakePoint(cur_x + (seg_w - float(sz.width)) / 2.0,
                            (track_h - float(sz.height)) / 2.0),
                attrs)
            cur_x += seg_w

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _PillSegmentedControl(_FlippedView):
    """Full-pill segmented control with smoothly sliding pill thumb."""
    def acceptsFirstResponder(self):
        return True

    def canBecomeKeyView(self):
        return True

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return getattr(AK, 'NSAccessibilityRadioGroupRole', 'AXRadioGroup')

    def accessibilityLabel(self):
        return str(getattr(self, '_a11y_label', '') or '')

    def accessibilityValue(self):
        labels = getattr(self, '_labels', ())
        idx = int(getattr(self, '_selected_index', 0))
        return str(labels[idx]) if 0 <= idx < len(labels) else ''

    @objc.python_method
    def _select_index(self, idx):
        labels = getattr(self, '_labels', ())
        if not (0 <= idx < len(labels)) or idx == self._selected_index:
            return
        self._selected_index = idx
        target = self._thumb_frame(idx)
        thumb = getattr(self, '_thumb_view', None)
        labels_v = getattr(self, '_labels_view', None)
        if labels_v is not None:
            labels_v.setNeedsDisplay_(True)
        if thumb is not None:
            native_motion.animate(
                0.18,
                lambda use_anim: native_motion.anim(thumb, use_anim).setFrame_(target),
                lambda: thumb.setFrame_(target),
                allow_animate=True,
            )
        else:
            self.setNeedsDisplay_(True)
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._on_custom_change(self._binding_tag, idx)

    def keyDown_(self, event):
        code = int(event.keyCode()) if hasattr(event, 'keyCode') else -1
        labels = getattr(self, '_labels', ())
        if labels and code in (123, 124, 49):
            step = -1 if code == 123 else 1
            self._select_index((int(self._selected_index) + step) % len(labels))
            return
        objc.super(_PillSegmentedControl, self).keyDown_(event)

    @objc.python_method
    def _thumb_frame(self, idx):
        widths = getattr(self, '_seg_widths', ())
        cur_x = 3.0 + sum(widths[:max(0, int(idx))])
        seg_w = widths[idx] if 0 <= idx < len(widths) else 0.0
        track_h = float(self.bounds().size.height)
        return NSMakeRect(cur_x, 3.0, seg_w, max(0.0, track_h - 6.0))

    @objc.python_method
    def _ensure_parts(self):
        if getattr(self, '_thumb_view', None) is not None:
            return
        thumb = _SegThumbView.alloc().initWithFrame_(self._thumb_frame(self._selected_index))
        thumb._palette = self._palette
        self.addSubview_(thumb)
        labels = _SegLabelsView.alloc().initWithFrame_(self.bounds())
        labels._owner = self
        self.addSubview_(labels)
        self._thumb_view = thumb
        self._labels_view = labels

    def mouseDown_(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        x = float(pt.x)
        widths = getattr(self, '_seg_widths', ())
        cur_x = 3.0
        for idx, w in enumerate(widths):
            if cur_x <= x <= cur_x + w:
                self._select_index(idx)
                return
            cur_x += w

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        track_h = float(b.size.height)
        track = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, track_h / 2.0, track_h / 2.0)
        p['pill_bg'].setFill()
        track.fill()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        if getattr(self, '_thumb_view', None) is not None:
            self._thumb_view.setNeedsDisplay_(True)
        if getattr(self, '_labels_view', None) is not None:
            self._labels_view.setNeedsDisplay_(True)


class _PillPopupControl(_FlippedView):
    """Full-pill dropdown button matching Google Sans v / 14px v."""
    def acceptsFirstResponder(self):
        return True

    def canBecomeKeyView(self):
        return True

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return getattr(AK, 'NSAccessibilityPopUpButtonRole', 'AXPopUpButton')

    def accessibilityLabel(self):
        return str(getattr(self, '_a11y_label', '') or '')

    def accessibilityValue(self):
        labels = getattr(self, '_labels', ())
        idx = int(getattr(self, '_selected_index', 0))
        return str(labels[idx]) if 0 <= idx < len(labels) else ''

    def accessibilityPerformPress(self):
        self._open_menu()
        return True

    def keyDown_(self, event):
        code = int(event.keyCode()) if hasattr(event, 'keyCode') else -1
        if code in (36, 49, 76, 125, 126):
            self._open_menu()
            return
        objc.super(_PillPopupControl, self).keyDown_(event)

    def updateTrackingAreas(self):
        objc.super(_PillPopupControl, self).updateTrackingAreas()
        _attach_hover(self)

    def mouseEntered_(self, event):
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)

    @objc.python_method
    def _open_menu(self):
        menu = AK.NSMenu.alloc().initWithTitle_('')
        if hasattr(menu, 'setAutoenablesItems_'):
            menu.setAutoenablesItems_(False)
        on_val = getattr(AK, 'NSControlStateValueOn', 1)
        off_val = getattr(AK, 'NSControlStateValueOff', 0)
        for idx, title in enumerate(self._labels):
            item = AK.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                str(title), 'pickItem:', '')
            item.setTarget_(self)
            item.setTag_(idx)
            item.setEnabled_(True)
            if hasattr(item, 'setState_'):
                item.setState_(on_val if idx == self._selected_index else off_val)
            menu.addItem_(item)
        menu.popUpMenuPositioningItem_atLocation_inView_(
            None, NSMakePoint(0.0, float(self.bounds().size.height) + 4.0), self)

    def mouseDown_(self, event):
        self._open_menu()

    def pickItem_(self, sender):
        idx = int(sender.tag())
        if 0 <= idx < len(self._labels):
            self._selected_index = idx
            self.setNeedsDisplay_(True)
            ctrl = getattr(self, '_controller', None)
            if ctrl is not None:
                ctrl._on_custom_change(self._binding_tag, idx)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        h = float(b.size.height)
        pill = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, h / 2.0, h / 2.0)
        (p['pill_hover'] if getattr(self, '_hovered', False) else p['pill_bg']).setFill()
        pill.fill()

        title = str(self._labels[self._selected_index]) if 0 <= self._selected_index < len(self._labels) else ''
        attrs = {
            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(12.5, 0.0),
            AK.NSForegroundColorAttributeName: p['ink_primary'],
        }
        ns_s = AK.NSString.stringWithString_(title)
        sz = ns_s.sizeWithAttributes_(attrs)
        ns_s.drawAtPoint_withAttributes_(NSMakePoint(14.0, (h - float(sz.height)) / 2.0), attrs)
        _draw_tinted_symbol(getattr(self, '_chevron', None),
                            NSMakeRect(float(b.size.width) - 24.0, (h - 12.0) / 2.0, 12.0, 12.0),
                            p['ink_muted'])

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _SwitchKnobView(_FlippedView):
    """Circular white toggle knob animated smoothly inside _PillSwitchControl."""
    def hitTest_(self, point):
        return None

    def drawRect_(self, dirty_rect):
        knob = AK.NSBezierPath.bezierPathWithOvalInRect_(self.bounds())
        AK.NSColor.whiteColor().setFill()
        knob.fill()
        _rgb(0x000000, 0.08).setStroke()
        knob.setLineWidth_(0.5)
        knob.stroke()


class _PillSwitchControl(_FlippedView):
    """Smooth pill toggle switch matching Prevent sleep / Seasonal touches."""
    def acceptsFirstResponder(self):
        return True

    def canBecomeKeyView(self):
        return True

    def isAccessibilityElement(self):
        return True

    def accessibilityRole(self):
        return getattr(AK, 'NSAccessibilityCheckBoxRole', 'AXCheckBox')

    def accessibilitySubrole(self):
        return getattr(AK, 'NSAccessibilitySwitchSubrole', 'AXSwitch')

    def accessibilityLabel(self):
        return str(getattr(self, '_a11y_label', '') or '')

    def accessibilityValue(self):
        return 1 if bool(getattr(self, '_on', False)) else 0

    def accessibilityPerformPress(self):
        self._toggle()
        return True

    def keyDown_(self, event):
        code = int(event.keyCode()) if hasattr(event, 'keyCode') else -1
        if code in (36, 49, 76):
            self._toggle()
            return
        objc.super(_PillSwitchControl, self).keyDown_(event)

    @objc.python_method
    def _knob_frame(self, on):
        h = float(self.bounds().size.height)
        w = float(self.bounds().size.width)
        knob_d = max(4.0, h - 4.0)
        knob_x = (w - knob_d - 2.0) if on else 2.0
        return NSMakeRect(knob_x, 2.0, knob_d, knob_d)

    @objc.python_method
    def _ensure_knob(self):
        if getattr(self, '_knob_view', None) is not None:
            return
        knob = _SwitchKnobView.alloc().initWithFrame_(self._knob_frame(self._on))
        self.addSubview_(knob)
        self._knob_view = knob

    @objc.python_method
    def _toggle(self):
        self._on = not bool(self._on)
        self.setNeedsDisplay_(True)
        knob = getattr(self, '_knob_view', None)
        target = self._knob_frame(self._on)
        if knob is not None:
            native_motion.animate(
                0.16,
                lambda use_anim: native_motion.anim(knob, use_anim).setFrame_(target),
                lambda: knob.setFrame_(target),
                allow_animate=True,
            )
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._on_custom_change(self._binding_tag, bool(self._on))

    def mouseDown_(self, event):
        self._toggle()

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        h = float(b.size.height)
        track = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, h / 2.0, h / 2.0)
        (p['switch_on'] if self._on else p['switch_off']).setFill()
        track.fill()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _SettingsActionButton(AK.NSButton):
    def isFlipped(self):
        return True

    def acceptsFirstResponder(self):
        return True

    def canBecomeKeyView(self):
        return True

    def keyDown_(self, event):
        code = int(event.keyCode()) if hasattr(event, 'keyCode') else -1
        if code in (36, 49, 76) and self.isEnabled():
            self.performClick_(None)
            return
        objc.super(_SettingsActionButton, self).keyDown_(event)

    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.arrowCursor())

    def updateTrackingAreas(self):
        objc.super(_SettingsActionButton, self).updateTrackingAreas()
        _attach_hover(self)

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
        objc.super(_SettingsActionButton, self).mouseDown_(event)
        self._pressed = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        variant = getattr(self, '_variant', 'accent')
        enabled = bool(self.isEnabled())
        hovered = enabled and bool(getattr(self, '_hovered', False))
        pressed = enabled and bool(getattr(self, '_pressed', False))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 7.5, 7.5)
        op = getattr(AK, 'NSCompositingOperationSourceOver', 2)
        ctx = AK.NSGraphicsContext.currentContext() if hasattr(AK, 'NSGraphicsContext') else None
        if ctx is not None:
            AK.NSGraphicsContext.saveGraphicsState()
            ctx.setCompositingOperation_(op)
        if variant == 'accent':
            alpha = 0.22 if pressed else (0.16 if hovered else 0.11)
            if not enabled:
                alpha *= 0.5
            p['switch_on'].colorWithAlphaComponent_(alpha).setFill()
            path.fill()
            ink = p['switch_on'].colorWithAlphaComponent_(0.5) if not enabled else p['switch_on']
        else:
            alpha = 0.10 if pressed else (0.06 if hovered else 0.0)
            if alpha > 0.0:
                p['ink_primary'].colorWithAlphaComponent_(alpha).setFill()
                path.fill()
            ink = p['ink_secondary'].colorWithAlphaComponent_(0.5) if not enabled else p['ink_secondary']
        if ctx is not None:
            AK.NSGraphicsContext.restoreGraphicsState()
        title = str(self.title() or '')
        if title:
            attrs = {
                AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(12.5, getattr(AK, 'NSFontWeightMedium', 0.23)),
                AK.NSForegroundColorAttributeName: ink,
            }
            ns_t = AK.NSString.stringWithString_(title)
            sz = ns_t.sizeWithAttributes_(attrs)
            ns_t.drawAtPoint_withAttributes_(NSMakePoint((w - float(sz.width)) / 2.0, (h - float(sz.height)) / 2.0), attrs)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _SettingsWindow(AK.NSWindow):
    def cancelOperation_(self, sender):
        ctrl = getattr(self, '_settings_ctrl', None)
        if ctrl is not None and hasattr(ctrl, 'close_animated'):
            ctrl.close_animated()
        else:
            self.orderOut_(None)

    def performKeyEquivalent_(self, event):
        if event is not None and hasattr(event, 'modifierFlags') and hasattr(event, 'charactersIgnoringModifiers'):
            flags = int(event.modifierFlags())
            cmd = getattr(AK, 'NSEventModifierFlagCommand', 1 << 20)
            other = (getattr(AK, 'NSEventModifierFlagShift', 1 << 17)
                     | getattr(AK, 'NSEventModifierFlagOption', 1 << 19)
                     | getattr(AK, 'NSEventModifierFlagControl', 1 << 18))
            chars = str(event.charactersIgnoringModifiers() or '').lower()
            if (flags & cmd) and not (flags & other) and chars == 'w':
                ctrl = getattr(self, '_settings_ctrl', None)
                if ctrl is not None and hasattr(ctrl, 'close_animated'):
                    ctrl.close_animated()
                else:
                    self.orderOut_(None)
                return True
        return objc.super(_SettingsWindow, self).performKeyEquivalent_(event)


class MDPreviewSettingsController(NSObject):
    @objc.python_method
    def configure(self, get_settings, set_settings, get_output, set_output, on_applied, translate,
                  get_word_count_visible=None, version='', icon_path=None, on_check_updates=None):
        self._get_settings = get_settings
        self._set_settings = set_settings
        self._get_output = get_output
        self._set_output = set_output
        self._on_applied = on_applied
        self._translate = translate
        self._get_word_count_visible = get_word_count_visible or (lambda: True)
        self._version = str(version or '')
        self._icon_path = icon_path
        self._on_check_updates = on_check_updates
        self._active_tab = getattr(self, '_active_tab', 'general') or 'general'
        self._bindings = []
        self._nav_rows = []
        self._appearance_cards = []
        self._palette = _make_palette()
        self._win_anim_token = 0
        self._tab_anim_token = 0
        self._update_btn = None
        self._update_sub_label = None
        self._update_state = getattr(self, '_update_state', None)
        self.window = None
        self.root_view = None
        self.sidebar = None
        self.detail_container = None
        return self

    def windowShouldClose_(self, sender):
        self.close_animated()
        return False

    @objc.python_method
    def close_animated(self):
        if self.window is None or not self.window.isVisible():
            return
        self._win_anim_token += 1
        token = self._win_anim_token
        win = self.window

        def _run(use_anim):
            if hasattr(win, 'setAlphaValue_'):
                native_motion.anim(win, use_anim).setAlphaValue_(0.0)

        def _done():
            if self._win_anim_token != token:
                return
            win.orderOut_(None)
            if hasattr(win, 'setAlphaValue_'):
                win.setAlphaValue_(1.0)

        native_motion.animate(0.14, _run, _done, allow_animate=True)

    @objc.python_method
    def _apply_window_appearance(self, value):
        if self.window is None:
            return
        name = {'light': 'NSAppearanceNameAqua', 'dark': 'NSAppearanceNameDarkAqua'}.get(value)
        if hasattr(AK, 'NSAppearance'):
            self.window.setAppearance_(AK.NSAppearance.appearanceNamed_(name) if name else None)

    @objc.python_method
    def _ensure_window(self):
        if self.window is not None:
            return
        style = (AK.NSWindowStyleMaskTitled
                 | AK.NSWindowStyleMaskClosable
                 | getattr(AK, 'NSWindowStyleMaskFullSizeContentView', 1 << 15))
        win = _SettingsWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0.0, 0.0, WINDOW_WIDTH, WINDOW_HEIGHT), style, AK.NSBackingStoreBuffered, False)
        win.setReleasedWhenClosed_(False)
        win.setTitle_(self._translate('Settings', '设置'))
        win.setTitlebarAppearsTransparent_(True)
        win.setTitleVisibility_(getattr(AK, 'NSWindowTitleHidden', 1))
        if hasattr(win, 'setTitlebarSeparatorStyle_'):
            win.setTitlebarSeparatorStyle_(0)
        if hasattr(win, 'setMovableByWindowBackground_'):
            win.setMovableByWindowBackground_(True)

        root = _FlippedView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, WINDOW_WIDTH, WINDOW_HEIGHT))
        win.setContentView_(root)

        if hasattr(AK, 'NSVisualEffectView'):
            vev = AK.NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, SIDEBAR_WIDTH, WINDOW_HEIGHT))
            if hasattr(AK, 'NSVisualEffectBlendingModeBehindWindow') and hasattr(vev, 'setBlendingMode_'):
                vev.setBlendingMode_(AK.NSVisualEffectBlendingModeBehindWindow)
            mat = getattr(AK, 'NSVisualEffectMaterialSidebar', getattr(AK, 'NSVisualEffectMaterialHeaderView', 7))
            if hasattr(vev, 'setMaterial_'):
                vev.setMaterial_(mat)
            if hasattr(AK, 'NSVisualEffectStateActive') and hasattr(vev, 'setState_'):
                vev.setState_(AK.NSVisualEffectStateActive)
            root.addSubview_(vev)
            sidebar = _FlippedView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, SIDEBAR_WIDTH, WINDOW_HEIGHT))
            root.addSubview_(sidebar)
        else:
            sidebar = _SolidView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, SIDEBAR_WIDTH, WINDOW_HEIGHT))
            sidebar._bg_color = self._palette['sidebar_bg']
            root.addSubview_(sidebar)

        divider = _SolidView.alloc().initWithFrame_(NSMakeRect(SIDEBAR_WIDTH, 0.0, 0.5, WINDOW_HEIGHT))
        divider._bg_color = self._palette['divider']
        root.addSubview_(divider)

        detail = _SolidView.alloc().initWithFrame_(
            NSMakeRect(SIDEBAR_WIDTH + 0.5, 0.0, DETAIL_WIDTH - 0.5, WINDOW_HEIGHT))
        detail._bg_color = self._palette['detail_bg']
        root.addSubview_(detail)

        self.window = win
        win._settings_ctrl = self
        win.setDelegate_(self)
        self.root_view = root
        self.sidebar = sidebar
        self.detail_container = detail
        win.center()
        self._build_sidebar()
        cur = self._get_settings() if callable(self._get_settings) else {}
        self._apply_window_appearance(cur.get('appearance', 'system'))
        self._render_tab(self._active_tab)

    @objc.python_method
    def _build_sidebar(self):
        if self.sidebar is None:
            return
        for sub in list(self.sidebar.subviews()):
            sub.removeFromSuperview()
        self._nav_rows = []
        self.sidebar.addSubview_(_label(
            self._translate('PREFERENCES', '偏好设置'),
            NSMakeRect(20.0, 56.0, SIDEBAR_WIDTH - 32.0, 16.0),
            size=10.5, weight=getattr(AK, 'NSFontWeightMedium', 0.23),
            color=self._palette['ink_muted']))
        for i, (tid, sym, en, zh, _d_en, _d_zh) in enumerate(_TAB_SPECS):
            row = _SidebarRowView.alloc().initWithFrame_(
                NSMakeRect(10.0, 80.0 + i * 37.0, SIDEBAR_WIDTH - 20.0, 34.0))
            row._controller = self
            row._tab_id = tid
            row._label_text = self._translate(en, zh)
            row._icon = _symbol(sym, size=14.0, weight=0.0)
            row._palette = self._palette
            row._selected = (tid == self._active_tab)
            row._hovered = False
            self.sidebar.addSubview_(row)
            self._nav_rows.append(row)

    @objc.python_method
    def select_tab(self, tab_id):
        if tab_id not in _TAB_IDS or tab_id == self._active_tab:
            return
        self._active_tab = tab_id
        for row in self._nav_rows:
            row._selected = (row._tab_id == tab_id)
            row.setNeedsDisplay_(True)
        root = getattr(self, 'root_view', None)
        old_detail = self.detail_container
        if root is None or old_detail is None:
            self._render_tab(tab_id)
            return
        self._tab_anim_token += 1
        token = self._tab_anim_token
        base_frame = NSMakeRect(SIDEBAR_WIDTH + 0.5, 0.0, DETAIL_WIDTH - 0.5, WINDOW_HEIGHT)
        start_frame = NSMakeRect(SIDEBAR_WIDTH + 0.5, 4.0, DETAIL_WIDTH - 0.5, WINDOW_HEIGHT)
        new_detail = _SolidView.alloc().initWithFrame_(start_frame)
        new_detail._bg_color = self._palette['detail_bg']
        if hasattr(new_detail, 'setAlphaValue_'):
            new_detail.setAlphaValue_(0.0)
        root.addSubview_(new_detail)
        self.detail_container = new_detail
        self._render_tab(tab_id)

        def _run(use_anim):
            if hasattr(old_detail, 'setAlphaValue_'):
                native_motion.anim(old_detail, use_anim).setAlphaValue_(0.0)
            if hasattr(new_detail, 'setAlphaValue_'):
                native_motion.anim(new_detail, use_anim).setAlphaValue_(1.0)
            native_motion.anim(new_detail, use_anim).setFrame_(base_frame)

        def _done():
            old_detail.removeFromSuperview()
            if self._tab_anim_token != token:
                return
            new_detail.setFrame_(base_frame)
            if hasattr(new_detail, 'setAlphaValue_'):
                new_detail.setAlphaValue_(1.0)

        native_motion.animate(0.15, _run, _done, allow_animate=True)

    @objc.python_method
    def _select_appearance(self, value):
        for card in self._appearance_cards:
            card._selected = (card._value == value)
            card.setNeedsDisplay_(True)
        self._apply_window_appearance(value)
        self._persist('settings', 'appearance', value)

    @objc.python_method
    def _on_custom_change(self, tag, raw_value):
        if not (0 <= tag < len(self._bindings)):
            return
        kind, section, key, vals, _ctrl = self._bindings[tag]
        if kind in ('segmented', 'popup'):
            if not (0 <= int(raw_value) < len(vals)):
                return
            value = vals[int(raw_value)]
        elif kind == 'switch':
            value = bool(raw_value)
        else:
            return
        self._persist(section, key, value)

    @objc.python_method
    def _persist(self, section, key, value):
        patch = {key: value}
        try:
            if section == 'settings' and callable(self._set_settings):
                self._set_settings(patch)
            elif section == 'output' and callable(self._set_output):
                self._set_output(patch)
            if callable(self._on_applied):
                self._on_applied(section, patch)
            if key == 'language':
                self._build_sidebar()
                self._render_tab(self._active_tab)
        except Exception:
            logging.exception('native settings apply failed for %s.%s', section, key)

    @objc.python_method
    def _add_section(self, parent, title, y):
        parent.addSubview_(_label(
            title, NSMakeRect(CARD_X, y, CARD_WIDTH, 20.0),
            size=13.5, weight=getattr(AK, 'NSFontWeightMedium', 0.23),
            color=self._palette['ink_primary']))
        return y + 28.0

    @objc.python_method
    def _make_card(self, y, h, seps=()):
        card = _GroupCardView.alloc().initWithFrame_(NSMakeRect(CARD_X, y, CARD_WIDTH, h))
        card._palette = self._palette
        card._row_seps = seps
        self.detail_container.addSubview_(card)
        return card

    @objc.python_method
    def _add_row_text(self, card, title, subtitle, row_y, row_h, right_reserve=160.0):
        tw = CARD_WIDTH - 2.0 * CARD_PAD - right_reserve
        if subtitle:
            t_lbl = _label(title, NSMakeRect(CARD_PAD, row_y + 11.0, tw, 18.0),
                           size=13.5, weight=0.0, color=self._palette['ink_primary'])
            s_lbl = _label(subtitle, NSMakeRect(CARD_PAD, row_y + 32.0, tw, 16.0),
                           size=12.0, weight=0.0, color=self._palette['ink_muted'])
            card.addSubview_(t_lbl)
            card.addSubview_(s_lbl)
            return t_lbl, s_lbl
        t_lbl = _label(title, NSMakeRect(CARD_PAD, row_y + (row_h - 18.0) / 2.0, tw, 18.0),
                       size=13.5, weight=0.0, color=self._palette['ink_primary'])
        card.addSubview_(t_lbl)
        return t_lbl, None

    @objc.python_method
    def _add_segmented(self, card, section, key, title, subtitle, choices, current, row_y, row_h):
        labels = [lbl for _, lbl in choices]
        vals = [v for v, _ in choices]
        seg_w = [max(50.0, _measure_text(lbl, 12.5, 0.23) + 22.0) for lbl in labels]
        total_w = sum(seg_w) + 6.0
        tag = len(self._bindings)
        ctrl = _PillSegmentedControl.alloc().initWithFrame_(
            NSMakeRect(CARD_WIDTH - CARD_PAD - total_w, row_y + (row_h - 32.0) / 2.0, total_w, 32.0))
        ctrl._controller = self
        ctrl._palette = self._palette
        ctrl._binding_tag = tag
        ctrl._a11y_label = title
        ctrl._labels = labels
        ctrl._seg_widths = seg_w
        ctrl._selected_index = vals.index(current) if current in vals else 0
        ctrl._ensure_parts()
        card.addSubview_(ctrl)
        self._add_row_text(card, title, subtitle, row_y, row_h, right_reserve=total_w + 16.0)
        self._bindings.append(('segmented', section, key, vals, ctrl))

    @objc.python_method
    def _add_popup(self, card, section, key, title, subtitle, choices, current, row_y, row_h):
        labels = [lbl for _, lbl in choices]
        vals = [v for v, _ in choices]
        w = max(116.0, min(190.0, max(_measure_text(l, 12.5, 0.0) for l in labels) + 42.0))
        tag = len(self._bindings)
        ctrl = _PillPopupControl.alloc().initWithFrame_(
            NSMakeRect(CARD_WIDTH - CARD_PAD - w, row_y + (row_h - 32.0) / 2.0, w, 32.0))
        ctrl._controller = self
        ctrl._palette = self._palette
        ctrl._binding_tag = tag
        ctrl._a11y_label = title
        ctrl._labels = labels
        ctrl._selected_index = vals.index(current) if current in vals else 0
        ctrl._chevron = _symbol('chevron.down', size=10.5, weight=getattr(AK, 'NSFontWeightMedium', 0.23))
        card.addSubview_(ctrl)
        self._add_row_text(card, title, subtitle, row_y, row_h, right_reserve=w + 16.0)
        self._bindings.append(('popup', section, key, vals, ctrl))

    @objc.python_method
    def _add_switch(self, card, section, key, title, subtitle, current, row_y, row_h):
        tag = len(self._bindings)
        ctrl = _PillSwitchControl.alloc().initWithFrame_(
            NSMakeRect(CARD_WIDTH - CARD_PAD - 42.0, row_y + (row_h - 24.0) / 2.0, 42.0, 24.0))
        ctrl._controller = self
        ctrl._palette = self._palette
        ctrl._binding_tag = tag
        ctrl._a11y_label = title
        ctrl._on = bool(current)
        ctrl._ensure_knob()
        card.addSubview_(ctrl)
        self._add_row_text(card, title, subtitle, row_y, row_h, right_reserve=58.0)
        self._bindings.append(('switch', section, key, None, ctrl))

    @objc.python_method
    def _render_tab(self, tab_id):
        if self.detail_container is None:
            return
        for sub in list(self.detail_container.subviews()):
            sub.removeFromSuperview()
        self._bindings = []
        self._appearance_cards = []
        t = self._translate
        spec = next((s for s in _TAB_SPECS if s[0] == tab_id), _TAB_SPECS[0])
        if self.window is not None:
            self.window.setTitle_(t(spec[2], spec[3]))

        cur_s = self._get_settings() if callable(self._get_settings) else {}
        cur_o = self._get_output() if callable(self._get_output) else {}

        self.detail_container.addSubview_(_label(
            t(spec[2], spec[3]), NSMakeRect(CARD_X, 24.0, CARD_WIDTH, 28.0),
            size=22.0, weight=getattr(AK, 'NSFontWeightSemibold', 0.30),
            color=self._palette['ink_primary']))
        self.detail_container.addSubview_(_label(
            t(spec[4], spec[5]), NSMakeRect(CARD_X, 54.0, CARD_WIDTH, 18.0),
            size=13.0, weight=0.0, color=self._palette['ink_muted']))

        y = 92.0
        if tab_id == 'general':
            y = self._add_section(self.detail_container, t('Appearance', '外观'), y)
            cur_ap = cur_s.get('appearance', 'system')
            gap = 12.0
            cw = (CARD_WIDTH - 2.0 * gap) / 3.0
            cards = (
                ('system', 'circle.lefthalf.filled', 'System', '跟随系统', 'Matches macOS.', '随系统自动切换'),
                ('light', 'sun.max', 'Light', '浅色', 'Bright paper view.', '明亮纸张观感'),
                ('dark', 'moon', 'Dark', '深色', 'Easy at night.', '夜间柔和阅读'),
            )
            for idx, (val, sym, en, zh, s_en, s_zh) in enumerate(cards):
                cv = _OptionCardView.alloc().initWithFrame_(
                    NSMakeRect(CARD_X + idx * (cw + gap), y, cw, 96.0))
                cv._controller = self
                cv._value = val
                cv._icon = _symbol(sym, size=15.0, weight=0.0)
                cv._title_text = t(en, zh)
                cv._subtitle_text = t(s_en, s_zh)
                cv._palette = self._palette
                cv._selected = (cur_ap == val)
                cv._hovered = False
                self.detail_container.addSubview_(cv)
                self._appearance_cards.append(cv)
            self._bindings.append(('appearance', 'settings', 'appearance', ['system', 'light', 'dark'], self._appearance_cards[0]))
            y += 96.0 + 24.0

            y = self._add_section(self.detail_container, t('Language', '语言'), y)
            c2 = self._make_card(y, 58.0)
            self._add_popup(c2, 'settings', 'language',
                            t('Interface language', '界面语言'), None,
                            (('system', t('System', '跟随系统')), ('en', 'English'), ('zh-Hans', '简体中文'),
                             ('zh-Hant', '繁體中文'), ('ja', '日本語'), ('ko', '한국어'),
                             ('de', 'Deutsch'), ('fr', 'Français'), ('es', 'Español')),
                            cur_s.get('language', 'system'), 0.0, 58.0)
            y += 58.0 + 24.0

            y = self._add_section(self.detail_container, t('Startup & Updates', '启动与更新'), y)
            c3 = self._make_card(y, 124.0, seps=(62.0,))
            self._add_switch(c3, 'settings', 'restore_session',
                             t('Restore documents at startup', '启动时恢复文档'),
                             t('Reopen your last open files when launching.', '启动时重新打开上次浏览的文件。'),
                             cur_s.get('restore_session', False), 0.0, 62.0)
            self._add_switch(c3, 'settings', 'auto_update',
                             t('Check for updates automatically', '自动检查更新'),
                             t('Notify you when a newer version is available.', '有新版本时提醒你。'),
                             cur_s.get('auto_update', True), 62.0, 62.0)

        elif tab_id == 'reading':
            y = self._add_section(self.detail_container, t('Typography', '排版'), y)
            c1 = self._make_card(y, 168.0, seps=(56.0, 112.0))
            self._add_segmented(c1, 'settings', 'reading_font',
                                t('Reading font', '阅读字体'), None,
                                (('sans', t('Sans-serif', '无衬线')), ('serif', t('Serif', '衬线'))),
                                cur_s.get('reading_font', 'sans'), 0.0, 56.0)
            self._add_segmented(c1, 'settings', 'font_size',
                                t('Text size', '文字大小'), None,
                                ((14, t('Small', '小')), (16, t('Standard', '标准')), (18, t('Large', '大')), (20, t('XL', '特大'))),
                                cur_s.get('font_size', 16), 56.0, 56.0)
            self._add_segmented(c1, 'settings', 'page_width',
                                t('Reading width', '阅读宽度'), None,
                                ((600, t('Narrow', '窄')), (660, t('Standard', '标准')), (860, t('Wide', '宽')), (1000, t('XL', '特宽'))),
                                cur_s.get('page_width', 660), 112.0, 56.0)
            y += 168.0 + 24.0

            y = self._add_section(self.detail_container, t('Content & Sync', '内容与同步'), y)
            c2 = self._make_card(y, 186.0, seps=(62.0, 124.0))
            self._add_popup(c2, 'settings', 'remote_images',
                            t('Remote images', '远程图片'),
                            t('Choose whether to load images from the web.', '决定是否加载网络图片。'),
                            (('ask', t('Ask', '询问')), ('always', t('Always', '总是')), ('never', t('Never', '从不'))),
                            cur_s.get('remote_images', 'ask'), 0.0, 62.0)
            self._add_switch(c2, 'settings', 'auto_reload',
                             t('Reload external changes', '外部修改自动刷新'),
                             t('Refresh when another app edits the file.', '其他应用修改文件时自动刷新。'),
                             cur_s.get('auto_reload', True), 62.0, 62.0)
            wc_on = self._get_word_count_visible() if callable(self._get_word_count_visible) else True
            self._add_switch(c2, 'ui', 'show_word_count',
                             t('Show word count', '显示字数统计'),
                             t('Show count at the bottom of the outline.', '在大纲底部显示字数或字符数。'),
                             wc_on, 124.0, 62.0)

        elif tab_id == 'export':
            y = self._add_section(self.detail_container, t('Page Layout', '页面布局'), y)
            c1 = self._make_card(y, 200.0, seps=(50.0, 100.0, 150.0))
            self._add_segmented(c1, 'output', 'margins',
                                t('Margins', '边距'), None,
                                (('narrow', t('Narrow', '窄')), ('normal', t('Normal', '标准')), ('wide', t('Wide', '宽'))),
                                cur_o.get('margins', 'normal'), 0.0, 50.0)
            self._add_segmented(c1, 'output', 'font',
                                t('Font size', '字号'), None,
                                (('small', t('Small', '小')), ('normal', t('Normal', '标准')), ('large', t('Large', '大'))),
                                cur_o.get('font', 'normal'), 50.0, 50.0)
            self._add_segmented(c1, 'output', 'pdf_layout',
                                t('PDF layout', 'PDF 布局'), None,
                                (('paged', t('Paged', '分页')), ('continuous', t('Continuous', '连续'))),
                                cur_o.get('pdf_layout', 'paged'), 100.0, 50.0)
            self._add_segmented(c1, 'output', 'png_width',
                                t('PNG width', 'PNG 宽度'), None,
                                (('original', t('Current', '当前')), ('mobile', t('Phone', '手机'))),
                                cur_o.get('png_width', 'original'), 150.0, 50.0)
            y += 200.0 + 22.0

            y = self._add_section(self.detail_container, t('Export Options', '导出选项'), y)
            c2 = self._make_card(y, 168.0, seps=(56.0, 112.0))
            self._add_switch(c2, 'output', 'show_urls',
                             t('Show links', '显示链接'),
                             t('Print link addresses beside text in PDF.', '在 PDF 中附带显示链接地址。'),
                             cur_o.get('show_urls', False), 0.0, 56.0)
            self._add_switch(c2, 'output', 'hide_frontmatter',
                             t('Hide metadata', '隐藏元数据'),
                             t('Leave out document header details.', '导出时省略文档顶部的元数据信息。'),
                             cur_o.get('hide_frontmatter', True), 56.0, 56.0)
            self._add_switch(c2, 'output', 'h1_new_page',
                             t('Start heading 1 on new page', '一级标题另页'),
                             t('Insert a page break before main titles.', '每个一级标题前自动分页。'),
                             cur_o.get('h1_new_page', False), 112.0, 56.0)

        elif tab_id == 'about':
            import os as _os
            c_id = self._make_card(y, 84.0)
            icon_view = AK.NSImageView.alloc().initWithFrame_(NSMakeRect(CARD_PAD, 16.0, 52.0, 52.0))
            if self._icon_path and _os.path.exists(self._icon_path):
                img = AK.NSImage.alloc().initWithContentsOfFile_(self._icon_path)
                if img is not None:
                    icon_view.setImage_(img)
            if hasattr(AK, 'NSImageScaleProportionallyUpOrDown') and hasattr(icon_view, 'setImageScaling_'):
                icon_view.setImageScaling_(AK.NSImageScaleProportionallyUpOrDown)
            c_id.addSubview_(icon_view)
            c_id.addSubview_(_label(
                'mdPreview', NSMakeRect(CARD_PAD + 66.0, 17.0, 260.0, 22.0),
                size=17.0, weight=getattr(AK, 'NSFontWeightSemibold', 0.30),
                color=self._palette['ink_primary']))
            ver_text = (t('Version ', '版本 ') + self._version) if self._version else t('Preview Build', '预览版本')
            c_id.addSubview_(_label(
                ver_text, NSMakeRect(CARD_PAD + 66.0, 41.0, 260.0, 16.0),
                size=12.5, weight=0.0, color=self._palette['ink_muted']))
            c_id.addSubview_(_label(
                'Opensourced on GitHub · ©tahoeliu', NSMakeRect(CARD_PAD + 66.0, 58.0, 300.0, 15.0),
                size=11.5, weight=0.0, color=self._palette['ink_muted']))
            y += 84.0 + 24.0

            y = self._add_section(self.detail_container, t('Updates', '软件更新'), y)
            c_up = self._make_card(y, 64.0)
            up_title = t('Check for Updates…', '检查更新…')
            up_w = max(116.0, _measure_text(up_title, 12.5, 0.23) + 28.0)
            up_btn = _SettingsActionButton.alloc().initWithFrame_(
                NSMakeRect(CARD_WIDTH - CARD_PAD - up_w, 17.0, up_w, 30.0))
            up_btn.setBordered_(False)
            up_btn.setTitle_(up_title)
            up_btn.setTarget_(self)
            up_btn.setAction_('performCheckUpdates:')
            up_btn._palette = self._palette
            up_btn._variant = 'accent'
            up_btn._hovered = False
            up_btn._pressed = False
            c_up.addSubview_(up_btn)
            _, sub_lbl = self._add_row_text(
                c_up, t('Software Update', '软件更新'),
                t('Check whether a newer version is available.', '检查是否有可用新版本。'),
                0.0, 64.0, right_reserve=up_w + 18.0)
            self._update_btn = up_btn
            self._update_sub_label = sub_lbl
            if isinstance(self._update_state, dict):
                self._apply_update_ui(self._update_state)
            y += 64.0 + 24.0

            y = self._add_section(self.detail_container, t('Resources', '相关链接'), y)
            c_res = self._make_card(y, 112.0, seps=(56.0,))
            for r_idx, (r_en, r_zh, r_sub_en, r_sub_zh, act) in enumerate((
                ('GitHub Repository', 'GitHub 开源仓库', 'github.com/tahoeliu/mdPreview', 'github.com/tahoeliu/mdPreview', 'performOpenGitHub:'),
                ('Author Website', '作者主页', 'tahoeliu.com', 'tahoeliu.com', 'performOpenWebsite:'),
            )):
                ry = r_idx * 56.0
                open_title = t('Open', '打开')
                ow = max(60.0, _measure_text(open_title, 12.5, 0.23) + 24.0)
                obtn = _SettingsActionButton.alloc().initWithFrame_(
                    NSMakeRect(CARD_WIDTH - CARD_PAD - ow, ry + 13.0, ow, 30.0))
                obtn.setBordered_(False)
                obtn.setTitle_(open_title)
                obtn.setTarget_(self)
                obtn.setAction_(act)
                obtn._palette = self._palette
                obtn._variant = 'ghost'
                obtn._hovered = False
                obtn._pressed = False
                c_res.addSubview_(obtn)
                self._add_row_text(c_res, t(r_en, r_zh), t(r_sub_en, r_sub_zh), ry, 56.0, right_reserve=ow + 16.0)
        self._wire_key_view_loop()

    @objc.python_method
    def _wire_key_view_loop(self):
        controls = list(self._nav_rows)
        for card in self._appearance_cards:
            controls.append(card)
        for _kind, _sec, _key, _vals, ctrl in self._bindings:
            controls.append(ctrl)
        if self.detail_container is not None:
            for sub in list(self.detail_container.subviews()):
                for child in list(sub.subviews()) if hasattr(sub, 'subviews') else ():
                    if isinstance(child, _SettingsActionButton) and child not in controls:
                        controls.append(child)
        for i, view in enumerate(controls):
            nxt = controls[(i + 1) % len(controls)] if len(controls) > 1 else None
            if hasattr(view, 'setNextKeyView_'):
                view.setNextKeyView_(nxt)
        if self.window is not None and controls and hasattr(self.window, 'setInitialFirstResponder_'):
            self.window.setInitialFirstResponder_(controls[0])

    @objc.python_method
    def _apply_update_ui(self, state):
        if not isinstance(state, dict):
            return
        t = self._translate
        phase = str(state.get('phase') or 'idle')
        version = str(state.get('version') or '')
        progress = state.get('progress')
        detail = str(state.get('detail') or '').strip()
        error = str(state.get('error') or '').strip()
        if phase == 'checking':
            btn_title = t('Checking…', '检查中…')
            enabled = False
            sub_text = t('Checking for updates…', '正在检查更新…')
            sub_color = self._palette['ink_muted']
        elif phase == 'downloading':
            btn_title = t('Downloading…', '下载中…')
            enabled = False
            if isinstance(progress, (int, float)) and version:
                sub_text = t(f'Downloading {version} ({int(progress)}%)…', f'正在下载 {version}（{int(progress)}%）…')
            elif version:
                sub_text = t(f'Downloading {version}…', f'正在下载 {version}…')
            else:
                sub_text = t('Downloading update…', '正在下载更新…')
            sub_color = self._palette['ink_muted']
        elif phase in ('preparing', 'installing'):
            btn_title = t('Preparing…', '准备中…')
            enabled = False
            sub_text = t('Preparing update…', '正在准备更新…')
            sub_color = self._palette['ink_muted']
        elif phase == 'ready':
            btn_title = t('Check Again', '重新检查')
            enabled = True
            sub_text = (t(f'Version {version} is ready to install.', f'版本 {version} 已就绪，可安装。')
                        if version else t('Update is ready to install.', '更新已就绪，可安装。'))
            sub_color = self._palette['switch_on']
        elif phase == 'failed':
            btn_title = t('Retry', '重试')
            enabled = True
            sub_text = error or t('Update check failed.', '检查更新失败。')
            sub_color = self._palette['ink_primary']
        else:
            btn_title = t('Check for Updates…', '检查更新…')
            enabled = True
            sub_text = detail or t('Check whether a newer version is available.', '检查是否有可用新版本。')
            sub_color = self._palette['ink_primary'] if detail else self._palette['ink_muted']

        btn = getattr(self, '_update_btn', None)
        btn_w = max(96.0, _measure_text(btn_title, 12.5, 0.23) + 28.0)
        if btn is not None:
            btn.setTitle_(btn_title)
            btn.setEnabled_(enabled)
            btn.setFrame_(NSMakeRect(CARD_WIDTH - CARD_PAD - btn_w, 17.0, btn_w, 30.0))
            btn.setNeedsDisplay_(True)
        sub_lbl = getattr(self, '_update_sub_label', None)
        if sub_lbl is not None:
            tw = max(40.0, CARD_WIDTH - 2.0 * CARD_PAD - (btn_w + 18.0))
            sub_lbl.setFrame_(NSMakeRect(CARD_PAD, 32.0, tw, 16.0))
            sub_lbl.setStringValue_(sub_text)
            sub_lbl.setTextColor_(sub_color)

    @objc.python_method
    def sync_update_state(self, state):
        if not isinstance(state, dict):
            return
        self._update_state = dict(state)
        self._apply_update_ui(self._update_state)

    def performCheckUpdates_(self, sender):
        self.sync_update_state({'phase': 'checking'})
        if callable(self._on_check_updates):
            self._on_check_updates()

    def performOpenGitHub_(self, sender):
        self._open_url('https://github.com/tahoeliu/mdPreview')

    def performOpenWebsite_(self, sender):
        self._open_url('https://tahoeliu.com')

    @objc.python_method
    def _open_url(self, url_str):
        try:
            import Foundation
            url = Foundation.NSURL.URLWithString_(url_str)
            if url is not None and hasattr(AK, 'NSWorkspace'):
                AK.NSWorkspace.sharedWorkspace().openURL_(url)
        except Exception:
            pass

    @objc.python_method
    def show_window(self):
        self._ensure_window()
        cur = self._get_settings() if callable(self._get_settings) else {}
        self._apply_window_appearance(cur.get('appearance', 'system'))
        self._build_sidebar()
        self._render_tab(self._active_tab)
        was_visible = bool(self.window.isVisible())
        self._win_anim_token += 1
        token = self._win_anim_token
        if not was_visible and hasattr(self.window, 'setAlphaValue_'):
            self.window.setAlphaValue_(0.0)
        self.window.makeKeyAndOrderFront_(None)
        if hasattr(AK, 'NSApp') and AK.NSApp is not None:
            AK.NSApp.activateIgnoringOtherApps_(True)
        if not was_visible and hasattr(self.window, 'setAlphaValue_'):
            win = self.window

            def _run(use_anim):
                native_motion.anim(win, use_anim).setAlphaValue_(1.0)

            def _done():
                if self._win_anim_token == token:
                    win.setAlphaValue_(1.0)

            native_motion.animate(0.18, _run, _done, allow_animate=True)


def show(get_settings, set_settings, get_output, set_output, on_applied=None,
         translate=lambda en, zh: en, get_word_count_visible=None,
         version='', icon_path=None, on_check_updates=None):
    """Show or focus the singleton native macOS Settings window."""
    def open_now():
        global _controller
        if _controller is None:
            _controller = MDPreviewSettingsController.alloc().init()
        _controller.configure(
            get_settings, set_settings, get_output, set_output, on_applied, translate,
            get_word_count_visible=get_word_count_visible,
            version=version, icon_path=icon_path, on_check_updates=on_check_updates,
        )
        _controller.show_window()
    AppHelper.callAfter(open_now)


def notify_update_state(state):
    """Push live update-check status into the open Settings window, if any."""
    if not isinstance(state, dict) or _controller is None:
        return
    snapshot = dict(state)
    AppHelper.callAfter(lambda: _controller.sync_update_state(snapshot) if _controller is not None else None)
