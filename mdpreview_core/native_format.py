"""Native AppKit floating pill formatting bar positioned above the window content.

Keeps all document editing, undo/redo, menus, table picker, and Markdown
serialization inside the existing WebKit editor pipeline while rendering a
centered floating rounded-pill formatting bar + icon-only Edit/Source toggle
across the full window width, with the TOC sidebar and document seated below it.
"""
import json
import logging
import time

import AppKit as AK
import Foundation
from Foundation import NSMakePoint, NSMakeRect, NSObject, NSThread
from PyObjCTools import AppHelper
import objc

from mdpreview_core import native_glass, native_motion

BAR_HEIGHT = 40.0
BAR_TOP_MARGIN = 8.0
BAR_BOTTOM_MARGIN = 8.0
BAR_BAND_HEIGHT = BAR_HEIGHT + BAR_TOP_MARGIN + BAR_BOTTOM_MARGIN
BAR_SIDE_MARGIN = 16.0
BAR_CORNER_RADIUS = 14.0
BUTTON_HEIGHT = 28.0
ICON_BUTTON_WIDTH = 28.0
OVERFLOW_BUTTON_WIDTH = 28.0
MODE_SEGMENT_WIDTH = 36.0
INSERT_FULL_WIDTH = 78.0
STYLE_BUTTON_WIDTH = 96.0
SEP_WIDTH = 1.0
MAX_TEXT_LEN = 128

# Folding priority from least important (folded first) to most important (kept longest).
FOLD_PRIORITY = (
    'clear', 'outdent', 'indent', 'task', 'strike', 'code', 'quote', 'link',
    'deltable', 'delcol', 'addcol', 'delrow', 'addrow',
    'ol', 'ul', 'redo', 'undo', 'italic', 'bold', 'insert', 'style',
)

_MODE_SYMBOLS = {
    'edit': ('textformat', 'pencil'),
    'source': ('chevron.left.forwardslash.chevron.right', 'number'),
}

_INSERT_MENU_ITEMS = (
    ('table', ('tablecells',), 'Table', '表格'),
    ('codeblock', ('chevron.left.forwardslash.chevron.right',), 'Code block', '代码块'),
    ('image', ('photo',), 'Image…', '图片…'),
    ('diagram', ('point.3.connected.trianglepath.dotted', 'flowchart'), 'Diagram', '流程图'),
    ('formula', ('function',), 'Formula', '公式'),
    ('note', ('info.circle',), 'Note', '提示块'),
    ('rule', ('minus',), 'Divider', '分隔线'),
)
_STYLE_MENU_ITEMS = (
    ('p', 'Body', '正文'),
    ('h1', 'Heading 1', '一级标题'),
    ('h2', 'Heading 2', '二级标题'),
    ('h3', 'Heading 3', '三级标题'),
    ('h4', 'Heading 4', '四级标题'),
    ('h5', 'Heading 5', '五级标题'),
    ('h6', 'Heading 6', '六级标题'),
)

# Exact tool order matching format-toolbar.js (edit) and source-toolbar.js (source).
# Each tuple: (kind, sf_symbols, is_menu, modes, en_title, zh_title)
TOOL_SPECS = (
    ('insert', ('plus',), True, ('edit', 'source'), 'Insert', '插入'),
    '|',
    ('undo', ('arrow.uturn.backward',), False, ('edit', 'source'), 'Undo (⌘Z)', '撤销 (⌘Z)'),
    ('redo', ('arrow.uturn.forward',), False, ('edit', 'source'), 'Redo (⇧⌘Z)', '重做 (⇧⌘Z)'),
    ('clear', ('eraser', 'textformat.abc'), False, ('edit', 'source'), 'Clear formatting', '清除格式'),
    '|',
    ('style', (), True, ('edit', 'source'), 'Text style', '文字样式'),
    '|',
    ('bold', ('bold',), False, ('edit', 'source'), 'Bold (⌘B)', '加粗 (⌘B)'),
    ('italic', ('italic',), False, ('edit', 'source'), 'Italic (⌘I)', '斜体 (⌘I)'),
    ('strike', ('strikethrough',), False, ('edit', 'source'), 'Strikethrough', '删除线'),
    ('code', ('chevron.left.forwardslash.chevron.right',), False, ('edit', 'source'), 'Code', '代码'),
    '|',
    ('ul', ('list.bullet',), False, ('edit', 'source'), 'Bulleted list', '无序列表'),
    ('ol', ('list.number',), False, ('edit', 'source'), 'Numbered list', '有序列表'),
    ('task', ('checklist',), False, ('edit', 'source'), 'Task list', '任务列表'),
    ('outdent', ('decrease.indent',), False, ('edit', 'source'), 'Decrease indent', '减少缩进'),
    ('indent', ('increase.indent',), False, ('edit', 'source'), 'Increase indent', '增加缩进'),
    '|',
    ('link', ('link',), False, ('edit', 'source'), 'Link', '链接'),
    ('quote', ('text.quote', 'quote.opening'), False, ('edit', 'source'), 'Quote', '引用'),
    '|table',
    ('addrow', ('plus.rectangle', 'rectangle.badge.plus'), False, ('table',), 'Add row below', '在下方加一行'),
    ('delrow', ('minus.rectangle', 'rectangle.badge.minus'), False, ('table',), 'Delete row', '删除此行'),
    ('addcol', ('plus.rectangle.portrait', 'rectangle.split.2x1'), False, ('table',), 'Add column right', '在右侧加一列'),
    ('delcol', ('minus.rectangle.portrait', 'rectangle.split.2x1'), False, ('table',), 'Delete column', '删除此列'),
    ('deltable', ('trash',), False, ('table',), 'Delete table', '删除表格'),
)

VALID_KINDS = frozenset(spec[0] for spec in TOOL_SPECS if isinstance(spec, tuple))
KIND_LIST = tuple(spec[0] for spec in TOOL_SPECS if isinstance(spec, tuple))
_SPEC_BY_KIND = {spec[0]: spec for spec in TOOL_SPECS if isinstance(spec, tuple)}


def _set(obj, **kw):
    for method, value in kw.items():
        if hasattr(obj, method):
            getattr(obj, method)(value)
    return obj


def _rgb(hx, alpha=1.0):
    return AK.NSColor.colorWithSRGBRed_green_blue_alpha_(
        ((hx >> 16) & 255) / 255.0, ((hx >> 8) & 255) / 255.0, (hx & 255) / 255.0, alpha)


def _make_palette():
    factory = getattr(AK.NSColor, 'colorWithName_dynamicProvider_', None)
    dark = 'NSAppearanceNameDarkAqua'

    def dyn(lh, dh, la=1.0, da=1.0):
        return (factory(None, lambda ap: _rgb(dh, da) if ap.bestMatchFromAppearancesWithNames_(
            [dark, 'NSAppearanceNameAqua']) == dark else _rgb(lh, la)) if callable(factory) else _rgb(lh, la))

    return {
        'backdrop': dyn(0xFFFFFF, 0x1E1E1F),
        'surface': dyn(0xFFFFFF, 0x28282B, 0.92, 0.92),
        'border': dyn(0x000000, 0xFFFFFF, 0.09, 0.13),
        'line': dyn(0x000000, 0xFFFFFF, 0.16, 0.18),
        'ink': dyn(0x353538, 0xDEDEE2),
        'muted': dyn(0x6E6E73, 0xA0A0A6),
        'accent': dyn(0x245FC5, 0x6B9DFF),
        'active_bg': dyn(0x245FC5, 0x6B9DFF, 0.11, 0.18),
        'hover_bg': dyn(0x000000, 0xFFFFFF, 0.055, 0.08),
        'mode_track': dyn(0x000000, 0xFFFFFF, 0.05, 0.09),
        'mode_thumb': dyn(0xFFFFFF, 0x44444A, 0.96, 1.0),
        'mode_thumb_border': dyn(0x000000, 0xFFFFFF, 0.08, 0.12),
        'input_bg': dyn(0x000000, 0xFFFFFF, 0.045, 0.08),
        'input_focus_bg': dyn(0xFFFFFF, 0x252528, 0.92, 0.92),
        'input_border': dyn(0x000000, 0xFFFFFF, 0.08, 0.12),
        'focus_border': dyn(0x0066D6, 0x4DA2FF, 0.55, 0.65),
        'focus_ring': dyn(0x0066D6, 0x4DA2FF, 0.16, 0.22),
        'apply_bg': dyn(0x0066D6, 0x4DA2FF, 0.12, 0.18),
        'apply_bg_disabled': dyn(0x0066D6, 0x4DA2FF, 0.058, 0.086),
        'apply_hover': dyn(0x0066D6, 0x4DA2FF, 0.18, 0.26),
        'apply_ink': dyn(0x0066D6, 0x4DA2FF),
        'apply_ink_disabled': dyn(0x0066D6, 0x4DA2FF, 0.42, 0.42),
        'danger_ink': dyn(0xC43E3E, 0xFF8A80),
        'danger_ink_disabled': dyn(0xC43E3E, 0xFF8A80, 0.42, 0.42),
        'danger_hover': dyn(0xC43E3E, 0xFF8A80, 0.10, 0.16),
    }


def _clean_text(value):
    if not isinstance(value, str):
        return None
    return ' '.join(value.split())[:MAX_TEXT_LEN]


def _sanitize_state(state):
    if not isinstance(state, dict):
        return None
    safe = {}
    for key in ('visible', 'frozen', 'readOnly', 'inTable'):
        if type(state.get(key)) is bool:
            safe[key] = state[key]
    if state.get('mode') in ('edit', 'source'):
        safe['mode'] = state['mode']
    for key in ('styleLabel', 'insertLabel', 'editLabel', 'sourceLabel', 'doneLabel'):
        text = _clean_text(state.get(key))
        if text is not None:
            safe[key] = text
    for key in ('active', 'disabled'):
        val = state.get(key)
        if isinstance(val, (list, tuple)):
            safe[key] = frozenset(k for k in val if isinstance(k, str) and k in VALID_KINDS)
    if isinstance(state.get('titles'), dict):
        titles = {}
        for kind, raw in state['titles'].items():
            if kind in VALID_KINDS and (cleaned := _clean_text(raw)):
                titles[kind] = cleaned
        safe['titles'] = titles
    lp = state.get('linkPopover')
    if isinstance(lp, dict) and type(lp.get('open')) is bool:
        clean_lp = {'open': lp['open']}
        if lp['open']:
            raw_href = lp.get('href')
            clean_lp['href'] = raw_href[:2048] if isinstance(raw_href, str) else ''
            clean_lp['existing'] = bool(lp.get('existing'))
            tok = lp.get('token')
            clean_lp['token'] = int(tok) if isinstance(tok, (int, float)) and not isinstance(tok, bool) else 0
        safe['linkPopover'] = clean_lp
    return safe


def _estimate_text_width(text, point_size=12.0):
    if not text:
        return 0.0
    total = 0.0
    for ch in text:
        total += point_size * (0.98 if ord(ch) > 0x2E80 else 0.58)
    return total


def _make_symbol_image(names, description, point_size=13.0):
    if not names:
        return None
    cfg_cls = getattr(AK, 'NSImageSymbolConfiguration', None)
    cfg = None
    if cfg_cls is not None and hasattr(cfg_cls, 'configurationWithPointSize_weight_scale_'):
        weight = getattr(AK, 'NSFontWeightRegular', 0.0)
        scale = getattr(AK, 'NSImageSymbolScaleMedium', 2)
        try:
            cfg = cfg_cls.configurationWithPointSize_weight_scale_(point_size, weight, scale)
        except Exception:
            cfg = None
    for name in names:
        img = AK.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, description)
        if img is not None:
            if cfg is not None and hasattr(img, 'imageWithSymbolConfiguration_'):
                styled = img.imageWithSymbolConfiguration_(cfg)
                if styled is not None:
                    img = styled
            if hasattr(img, 'setTemplate_'):
                img.setTemplate_(True)
            return img
    return None


def _build_ready_js():
    return ("(()=>{window.__nativeFormatAvailable=true;"
            "if(typeof window.__nativeFormatActivate==='function')window.__nativeFormatActivate();"
            "else window.dispatchEvent(new CustomEvent('native-format-ready'));})()")


def _build_deactivate_js():
    return ("(()=>{window.__nativeFormatAvailable=false;"
            "if(typeof window.__nativeFormatDeactivate==='function')window.__nativeFormatDeactivate();})()")


def _build_action_js(kind, anchor_x):
    return (f"(()=>{{if(typeof window.__nativeFormatAction==='function')"
            f"window.__nativeFormatAction({json.dumps(kind)},{round(float(anchor_x), 2)});}})()")


def _build_mode_js(mode):
    return (f"(()=>{{if(typeof window.__nativeFormatSetMode==='function')"
            f"window.__nativeFormatSetMode({json.dumps(mode)});}})()")


def _build_done_js():
    return "(()=>{if(typeof window.__nativeFormatDone==='function')window.__nativeFormatDone();})()"


def _build_menu_pick_js(menu_kind, item_key):
    return (f"(()=>{{if(typeof window.__nativeFormatMenuPick==='function')"
            f"window.__nativeFormatMenuPick({json.dumps(menu_kind)},{json.dumps(item_key)});}})()")


def _build_link_apply_js(href):
    return (f"(()=>{{if(typeof window.__nativeFormatLinkApply==='function')"
            f"window.__nativeFormatLinkApply({json.dumps(href)});}})()")


def _build_link_remove_js():
    return "(()=>{if(typeof window.__nativeFormatLinkRemove==='function')window.__nativeFormatLinkRemove();})()"


def _build_link_cancel_js(restore_focus=True):
    flag = 'true' if restore_focus else 'false'
    return (f"(()=>{{if(typeof window.__nativeFormatLinkCancel==='function')"
            f"window.__nativeFormatLinkCancel({flag});}})()")


class _ModeThumbView(AK.NSView):
    def hitTest_(self, point):
        return None

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        inset = NSMakeRect(0.5, 0.5, max(0.0, float(b.size.width) - 1.0),
                           max(0.0, float(b.size.height) - 1.0))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(inset, 6.0, 6.0)
        p['mode_thumb'].setFill()
        path.fill()
        p['mode_thumb_border'].setStroke()
        path.setLineWidth_(0.5)
        path.stroke()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _ModeIconsView(AK.NSView):
    def hitTest_(self, point):
        return None

    def drawRect_(self, dirty_rect):
        owner = getattr(self, '_owner', None)
        p = getattr(owner, '_palette', None) if owner is not None else None
        if owner is None or p is None:
            return
        h = float(self.bounds().size.height)
        seg_w = float(owner._seg_w)
        sel = int(owner._selected)
        hov = owner._hover_seg
        for idx in (0, 1):
            img = owner._images[idx]
            if img is None:
                continue
            sx = 2.0 + idx * seg_w
            sz = img.size()
            tw, th = float(sz.width), float(sz.height)
            if tw <= 0.0 or th <= 0.0:
                continue
            if idx == sel:
                color = p['ink']
            elif idx == hov and owner._enabled:
                color = p['ink']
            else:
                color = p['muted']
            if not owner._enabled:
                color = color.colorWithAlphaComponent_(0.40)
            resolved = color.colorUsingColorSpace_(AK.NSColorSpace.sRGBColorSpace()) if hasattr(AK, 'NSColorSpace') else color
            if resolved is None:
                resolved = color
            frac = float(resolved.alphaComponent())
            opaque = resolved.colorWithAlphaComponent_(1.0)
            tinted = AK.NSImage.alloc().initWithSize_(sz)
            tinted.lockFocus()
            img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                NSMakeRect(0.0, 0.0, tw, th), NSMakeRect(0.0, 0.0, tw, th),
                getattr(AK, 'NSCompositingOperationSourceOver', 2), 1.0, False, None)
            opaque.set()
            AK.NSRectFillUsingOperation(
                NSMakeRect(0.0, 0.0, tw, th), getattr(AK, 'NSCompositingOperationSourceAtop', 5))
            tinted.unlockFocus()
            tinted.setTemplate_(False)
            tinted.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                NSMakeRect(sx + (seg_w - tw) / 2.0, (h - th) / 2.0, tw, th),
                NSMakeRect(0.0, 0.0, tw, th),
                getattr(AK, 'NSCompositingOperationSourceOver', 2), frac, False, None)

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _ModePillControl(AK.NSView):
    """Generous 76x28pt sliding pill toggle for Edit (Aa) | Source (</>)."""
    @objc.python_method
    def init_pill(self, frame, palette, seg_w=MODE_SEGMENT_WIDTH):
        self.initWithFrame_(frame)
        self._palette = palette
        self._seg_w = float(seg_w)
        self._selected = 0
        self._enabled = True
        self._hover_seg = None
        self._target = None
        self._action = None
        self._images = {0: None, 1: None}
        self._labels = {0: '', 1: ''}
        self._tooltips = {0: '', 1: ''}
        thumb = _ModeThumbView.alloc().initWithFrame_(NSMakeRect(2.0, 2.0, self._seg_w, 24.0))
        thumb._palette = palette
        self.addSubview_(thumb)
        icons = _ModeIconsView.alloc().initWithFrame_(self.bounds())
        icons._owner = self
        icons.setAutoresizingMask_(AK.NSViewWidthSizable | AK.NSViewHeightSizable)
        self.addSubview_(icons)
        self._thumb = thumb
        self._icons = icons
        return self

    def acceptsFirstResponder(self):
        return False

    def setSegmentCount_(self, count):
        pass

    def setFont_(self, font):
        pass

    def setTarget_(self, target):
        self._target = target

    def setAction_(self, action):
        self._action = action

    def setRefusesFirstResponder_(self, flag):
        pass

    def setTrackingMode_(self, mode):
        pass

    def setControlSize_(self, size):
        pass

    def setLabel_forSegment_(self, label, idx):
        if idx in (0, 1):
            self._labels[idx] = str(label or '')

    def setWidth_forSegment_(self, w, idx):
        self._seg_w = float(w)

    def setImage_forSegment_(self, img, idx):
        if idx in (0, 1):
            self._images[idx] = img
            if getattr(self, '_icons', None) is not None:
                self._icons.setNeedsDisplay_(True)

    def setToolTip_forSegment_(self, tip, idx):
        if idx in (0, 1):
            self._tooltips[idx] = str(tip or '')

    def isEnabled(self):
        return bool(getattr(self, '_enabled', True))

    def setEnabled_(self, flag):
        self._enabled = bool(flag)
        if getattr(self, '_icons', None) is not None:
            self._icons.setNeedsDisplay_(True)

    def selectedSegment(self):
        return int(getattr(self, '_selected', 0))

    def setSelectedSegment_(self, idx):
        idx = 1 if int(idx) == 1 else 0
        changed = (idx != self._selected)
        self._selected = idx
        target_frame = NSMakeRect(2.0 + idx * self._seg_w, 2.0, self._seg_w, max(0.0, float(self.bounds().size.height) - 4.0))
        thumb = getattr(self, '_thumb', None)
        if thumb is not None:
            if changed:
                native_motion.animate(
                    0.20,
                    lambda use_anim: native_motion.anim(thumb, use_anim).setFrame_(target_frame),
                    lambda: thumb.setFrame_(target_frame),
                    allow_animate=True,
                )
            else:
                thumb.setFrame_(target_frame)
        if getattr(self, '_icons', None) is not None:
            self._icons.setNeedsDisplay_(True)

    def updateTrackingAreas(self):
        objc.super(_ModePillControl, self).updateTrackingAreas()
        if not hasattr(AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(AK, 'NSTrackingMouseMoved', 0x02)
                | getattr(AK, 'NSTrackingActiveInKeyWindow', 0x20)
                | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def _seg_at_event(self, event):
        pt = self.convertPoint_fromView_(event.locationInWindow(), None)
        return 0 if float(pt.x) < (2.0 + self._seg_w) else 1

    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.arrowCursor())

    def cursorUpdate_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()

    def mouseMoved_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()
        seg = self._seg_at_event(event)
        if seg != self._hover_seg:
            self._hover_seg = seg
            if self._tooltips[seg]:
                self.setToolTip_(self._tooltips[seg])
            if getattr(self, '_icons', None) is not None:
                self._icons.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hover_seg = None
        if getattr(self, '_icons', None) is not None:
            self._icons.setNeedsDisplay_(True)

    def mouseDown_(self, event):
        if not self._enabled:
            return
        seg = self._seg_at_event(event)
        if seg == self._selected:
            return
        self.setSelectedSegment_(seg)
        tgt = getattr(self, '_target', None)
        act = getattr(self, '_action', None)
        if tgt is not None and act:
            fn = getattr(tgt, act.rstrip(':').replace(':', '_') + ('_' if ':' in act else ''), None)
            if callable(fn):
                fn(self)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        ctx = AK.NSGraphicsContext.currentContext() if hasattr(AK, 'NSGraphicsContext') else None
        if ctx is not None:
            AK.NSGraphicsContext.saveGraphicsState()
            ctx.setCompositingOperation_(getattr(AK, 'NSCompositingOperationSourceOver', 2))
        p['mode_track'].setFill()
        AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 8.0, 8.0).fill()
        if ctx is not None:
            AK.NSGraphicsContext.restoreGraphicsState()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        if getattr(self, '_thumb', None) is not None:
            self._thumb.setNeedsDisplay_(True)
        if getattr(self, '_icons', None) is not None:
            self._icons.setNeedsDisplay_(True)


def _popup_anchor_point(view):
    """Return anchor point cleanly below `view`, accounting for flipped NSButton coordinates."""
    try:
        if hasattr(view, 'isFlipped') and view.isFlipped():
            return NSMakePoint(0.0, float(view.bounds().size.height) + 10.0)
    except Exception:
        pass
    return NSMakePoint(0.0, -10.0)


def _draw_tinted_sym_in_rect(img, rect, color, respect_flipped=True):
    if img is None or color is None:
        return
    try:
        sz = img.size()
        tw, th = float(sz.width), float(sz.height)
        if tw <= 0.0 or th <= 0.0:
            return
        resolved = color.colorUsingColorSpace_(AK.NSColorSpace.sRGBColorSpace()) if hasattr(AK, 'NSColorSpace') else color
        if resolved is None:
            resolved = color
        frac = float(resolved.alphaComponent())
        tinted = AK.NSImage.alloc().initWithSize_(sz)
        tinted.lockFocus()
        img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            NSMakeRect(0.0, 0.0, tw, th), NSMakeRect(0.0, 0.0, tw, th),
            getattr(AK, 'NSCompositingOperationSourceOver', 2), 1.0, False, None)
        resolved.colorWithAlphaComponent_(1.0).set()
        AK.NSRectFillUsingOperation(
            NSMakeRect(0.0, 0.0, tw, th), getattr(AK, 'NSCompositingOperationSourceAtop', 5))
        tinted.unlockFocus()
        tinted.setTemplate_(False)
        tinted.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            rect, NSMakeRect(0.0, 0.0, tw, th),
            getattr(AK, 'NSCompositingOperationSourceOver', 2), frac, respect_flipped, None)
    except Exception:
        pass


class _GlassMenuSeparator(AK.NSView):
    def drawRect_(self, dirty_rect):
        if getattr(self, '_fill', None) is not None:
            self._fill.setFill()
            op = getattr(AK, 'NSCompositingOperationSourceOver', 2)
            if hasattr(AK, 'NSRectFillUsingOperation'):
                AK.NSRectFillUsingOperation(self.bounds(), op)
            else:
                AK.NSRectFill(self.bounds())


def _glass_menu_width(entries, minimum, text_x, host_width):
    """Fit localized labels using the same fonts as the menu rows, within the host."""
    widths = []
    for entry in entries:
        if entry is None:
            continue
        title, font_size, font_weight = entry[2], entry[6], entry[7]
        font = AK.NSFont.systemFontOfSize_weight_(font_size, font_weight)
        attrs = {AK.NSFontAttributeName: font}
        widths.append(float(AK.NSString.stringWithString_(str(title)).sizeWithAttributes_(attrs).width))
    wanted = max(minimum, max(widths, default=0.0) + text_x + 20.0)
    return min(wanted, max(1.0, host_width - 16.0))


class _GlassMenuRow(AK.NSButton):
    def isFlipped(self):
        return True

    def acceptsFirstResponder(self):
        return False

    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.arrowCursor())

    def updateTrackingAreas(self):
        objc.super(_GlassMenuRow, self).updateTrackingAreas()
        if not hasattr(AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(AK, 'NSTrackingActiveAlways', 0x80)
                | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def mouseEntered_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        enabled = bool(self.isEnabled())
        ctx = AK.NSGraphicsContext.currentContext() if hasattr(AK, 'NSGraphicsContext') else None
        if ctx is not None:
            AK.NSGraphicsContext.saveGraphicsState()
            ctx.setCompositingOperation_(getattr(AK, 'NSCompositingOperationSourceOver', 2))
        if getattr(self, '_hovered', False) and enabled:
            p['hover_bg'].setFill()
            AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 7.0, 7.0).fill()
        if ctx is not None:
            AK.NSGraphicsContext.restoreGraphicsState()

        sym = getattr(self, '_symbol', None)
        is_checked = bool(getattr(self, '_checked', False))
        icon_x = 10.0
        if sym is not None:
            tint = p['accent'] if is_checked else p['muted']
            if not enabled:
                tint = tint.colorWithAlphaComponent_(0.38)
            _draw_tinted_sym_in_rect(sym, NSMakeRect(icon_x, (h - 13.0) / 2.0, 13.0, 13.0), tint, respect_flipped=True)
        text_x = float(getattr(self, '_text_x', 30.0))
        title = str(self.title() or '')
        fsize = float(getattr(self, '_font_size', 12.5))
        fweight = float(getattr(self, '_font_weight', 0.0))
        ink = p['accent'] if is_checked else p['ink']
        if not enabled:
            ink = ink.colorWithAlphaComponent_(0.38)
        attrs = {
            AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(fsize, fweight),
            AK.NSForegroundColorAttributeName: ink,
        }
        ns_t = AK.NSString.stringWithString_(title)
        t_sz = ns_t.sizeWithAttributes_(attrs)
        if float(t_sz.width) <= max(0.0, w - text_x - 8.0):
            ns_t.drawAtPoint_withAttributes_(NSMakePoint(text_x, (h - float(t_sz.height)) / 2.0), attrs)
        else:
            paragraph = AK.NSMutableParagraphStyle.alloc().init()
            paragraph.setLineBreakMode_(AK.NSLineBreakByTruncatingTail)
            attrs[AK.NSParagraphStyleAttributeName] = paragraph
            ns_t.drawInRect_withAttributes_(
                NSMakeRect(text_x, (h - float(t_sz.height)) / 2.0,
                           max(0.0, w - text_x - 8.0), float(t_sz.height)), attrs)


class _GlassMenuContentView(AK.NSView):
    def isFlipped(self):
        return True


class _GlassMenuContainerView(AK.NSView):
    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.arrowCursor())

    def mouseDown_(self, event):
        # Swallow clicks on menu padding/separators so they do not propagate beneath.
        pass

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        glass = getattr(self, '_glass_view', None)
        if glass is not None:
            glass.setNeedsDisplay_(True)


def _format_button_placeholder():
    pass


class _FormatButton(AK.NSButton):
    def acceptsFirstResponder(self):
        return False

    def updateTrackingAreas(self):
        objc.super(_FormatButton, self).updateTrackingAreas()
        if not hasattr(AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(AK, 'NSTrackingActiveInKeyWindow', 0x20)
                | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.arrowCursor())

    def cursorUpdate_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()

    def mouseEntered_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()
        self._hovered = True
        self.setNeedsDisplay_(True)
        if getattr(self, '_kind', None) in ('insert', 'style', 'overflow') and self.isEnabled():
            ctrl = getattr(self, '_controller', None)
            if ctrl is not None and hasattr(ctrl, '_schedule_hover_menu'):
                ctrl._schedule_hover_menu(self)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)
        if getattr(self, '_kind', None) in ('insert', 'style', 'overflow'):
            ctrl = getattr(self, '_controller', None)
            if ctrl is not None and hasattr(ctrl, '_cancel_hover_menu'):
                ctrl._cancel_hover_menu()

    def drawRect_(self, dirty_rect):
        palette = getattr(self, '_palette', None)
        if palette is not None:
            ctx = AK.NSGraphicsContext.currentContext() if hasattr(AK, 'NSGraphicsContext') else None
            if ctx is not None:
                AK.NSGraphicsContext.saveGraphicsState()
                ctx.setCompositingOperation_(getattr(AK, 'NSCompositingOperationSourceOver', 2))
            if getattr(self, '_is_on', False):
                palette['active_bg'].setFill()
                AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 6.5, 6.5).fill()
            elif getattr(self, '_hovered', False) and self.isEnabled():
                palette['hover_bg'].setFill()
                AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 6.5, 6.5).fill()
            if ctx is not None:
                AK.NSGraphicsContext.restoreGraphicsState()
        title_str = str(self.title() or '').strip()
        if getattr(self, '_kind', None) == 'insert' and not title_str:
            plus_img = self.image()
            if plus_img is not None:
                b = self.bounds()
                w, h = float(b.size.width), float(b.size.height)
                enabled = bool(self.isEnabled())
                muted = palette['muted'] if (palette is not None and enabled) else AK.NSColor.tertiaryLabelColor()
                psz = plus_img.size()
                pw, ph = (12.0, 12.0)
                if float(psz.width) > 0.0 and float(psz.height) > 0.0:
                    s = min(13.0 / float(psz.width), 13.0 / float(psz.height), 1.0)
                    pw, ph = float(psz.width) * s, float(psz.height) * s
                _draw_tinted_sym_in_rect(plus_img, NSMakeRect((w - pw) / 2.0, (h - ph) / 2.0, pw, ph), muted, respect_flipped=True)
            return
        if getattr(self, '_kind', None) == 'insert' and title_str:
            b = self.bounds()
            w, h = float(b.size.width), float(b.size.height)
            enabled = bool(self.isEnabled())
            ink = palette['ink'] if (palette is not None and enabled) else AK.NSColor.tertiaryLabelColor()
            muted = palette['muted'] if (palette is not None and enabled) else AK.NSColor.tertiaryLabelColor()
            font = AK.NSFont.systemFontOfSize_weight_(12.0, getattr(AK, 'NSFontWeightRegular', 0.0))
            attrs = {AK.NSFontAttributeName: font, AK.NSForegroundColorAttributeName: ink}
            ns_title = AK.NSString.stringWithString_(title_str)
            t_sz = ns_title.sizeWithAttributes_(attrs)
            plus_img = self.image()
            chev = getattr(self, '_chevron_img', None)
            pw, ph = (11.0, 11.0)
            if plus_img is not None:
                psz = plus_img.size()
                if float(psz.width) > 0.0 and float(psz.height) > 0.0:
                    s = min(11.5 / float(psz.width), 11.5 / float(psz.height), 1.0)
                    pw, ph = float(psz.width) * s, float(psz.height) * s
            cw, ch = (8.5, 8.5)
            if chev is not None:
                csz = chev.size()
                if float(csz.width) > 0.0 and float(csz.height) > 0.0:
                    s = min(8.5 / float(csz.width), 8.5 / float(csz.height), 1.0)
                    cw, ch = float(csz.width) * s, float(csz.height) * s
            gap = 4.0
            total_w = (pw + gap if plus_img is not None else 0.0) + float(t_sz.width) + (gap + cw if chev is not None else 0.0)
            cx = (w - total_w) / 2.0
            if plus_img is not None:
                _draw_tinted_sym_in_rect(plus_img, NSMakeRect(cx, (h - ph) / 2.0, pw, ph), muted, respect_flipped=True)
                cx += pw + gap
            ns_title.drawAtPoint_withAttributes_(NSMakePoint(cx, (h - float(t_sz.height)) / 2.0), attrs)
            cx += float(t_sz.width) + gap
            if chev is not None:
                _draw_tinted_sym_in_rect(chev, NSMakeRect(cx, (h - ch) / 2.0, cw, ch), muted, respect_flipped=True)
            return
        objc.super(_FormatButton, self).drawRect_(dirty_rect)
        chev = getattr(self, '_chevron_img', None)
        if getattr(self, '_has_chevron', False) and chev is not None and str(self.title() or '').strip():
            b = self.bounds()
            w, h = float(b.size.width), float(b.size.height)
            sz = chev.size()
            tw, th = float(sz.width), float(sz.height)
            if tw > 0.0 and th > 0.0:
                scale = min(8.5 / tw, 8.5 / th, 1.0)
                dw, dh = tw * scale, th * scale
                tint = palette['muted'] if (palette is not None and self.isEnabled()) else AK.NSColor.tertiaryLabelColor()
                resolved = tint.colorUsingColorSpace_(AK.NSColorSpace.sRGBColorSpace()) if hasattr(AK, 'NSColorSpace') else tint
                if resolved is None:
                    resolved = tint
                frac = float(resolved.alphaComponent())
                tinted = AK.NSImage.alloc().initWithSize_(sz)
                tinted.lockFocus()
                chev.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                    NSMakeRect(0.0, 0.0, tw, th), NSMakeRect(0.0, 0.0, tw, th),
                    getattr(AK, 'NSCompositingOperationSourceOver', 2), 1.0, False, None)
                resolved.colorWithAlphaComponent_(1.0).set()
                AK.NSRectFillUsingOperation(
                    NSMakeRect(0.0, 0.0, tw, th), getattr(AK, 'NSCompositingOperationSourceAtop', 5))
                tinted.unlockFocus()
                tinted.setTemplate_(False)
                tinted.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                    NSMakeRect(w - dw - 6.0, (h - dh) / 2.0, dw, dh),
                    NSMakeRect(0.0, 0.0, tw, th),
                    getattr(AK, 'NSCompositingOperationSourceOver', 2), frac, True, None)


class _FormatSeparator(AK.NSView):
    def drawRect_(self, dirty_rect):
        if getattr(self, '_fill', None) is not None:
            self._fill.setFill()
            op = getattr(AK, 'NSCompositingOperationSourceOver', 2)
            if hasattr(AK, 'NSRectFillUsingOperation'):
                AK.NSRectFillUsingOperation(self.bounds(), op)
            else:
                AK.NSRectFill(self.bounds())


def _set_web_arrow_cursor(ctrl, active):
    """Deduplicated double-lock toggling html.native-ui-cursor-arrow on WKWebView."""
    if ctrl is None:
        return
    flag = bool(active)
    if getattr(ctrl, '_web_arrow_cursor', False) == flag:
        return
    ctrl._web_arrow_cursor = flag
    browser = getattr(ctrl, 'browser', None)
    wv = getattr(browser, 'webview', None) if browser is not None else None
    if wv is not None and hasattr(wv, 'evaluateJavaScript_completionHandler_'):
        js = f"document.documentElement.classList.toggle('native-ui-cursor-arrow',{'true' if flag else 'false'});"
        try:
            wv.evaluateJavaScript_completionHandler_(js, None)
        except Exception:
            pass


class _FormatBarView(AK.NSView):
    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.arrowCursor())

    def updateTrackingAreas(self):
        objc.super(_FormatBarView, self).updateTrackingAreas()
        if not hasattr(AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(AK, 'NSTrackingMouseMoved', 0x02)
                | getattr(AK, 'NSTrackingCursorUpdate', 0x04)
                | getattr(AK, 'NSTrackingActiveAlways', 0x80)
                | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def mouseEntered_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()
        _set_web_arrow_cursor(getattr(self, '_controller', None), True)

    def mouseMoved_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()

    def mouseExited_(self, event):
        _set_web_arrow_cursor(getattr(self, '_controller', None), False)

    def cursorUpdate_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()

    def drawRect_(self, dirty_rect):
        if getattr(self, '_uses_glass', False):
            return
        palette = getattr(self, '_palette', None)
        if palette is not None:
            b = self.bounds()
            pill_rect = NSMakeRect(0.5, 0.5, max(0.0, float(b.size.width) - 1.0),
                                   max(0.0, float(b.size.height) - 1.0))
            path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                pill_rect, BAR_CORNER_RADIUS, BAR_CORNER_RADIUS)
            palette['surface'].setFill()
            path.fill()
            palette['border'].setStroke()
            path.setLineWidth_(1.0)
            path.stroke()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)
        glass = getattr(self, '_glass_view', None)
        if glass is not None:
            glass.setNeedsDisplay_(True)

    def resizeSubviewsWithOldSize_(self, old_size):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._layout_bar()


class _PillBorderView(AK.NSView):
    def hitTest_(self, point):
        return None

    def drawRect_(self, dirty_rect):
        palette = getattr(self, '_palette', None)
        if palette is None:
            return
        b = self.bounds()
        pill_rect = NSMakeRect(0.5, 0.5, max(0.0, float(b.size.width) - 1.0),
                               max(0.0, float(b.size.height) - 1.0))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            pill_rect, 12.0, 12.0)
        palette['border'].setStroke()
        path.setLineWidth_(0.75)
        path.stroke()

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _FormatHostView(AK.NSView):
    def resizeSubviewsWithOldSize_(self, old_size):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._layout_host()


class _TitlebarFadeView(AK.NSView):
    def hitTest_(self, point):
        return None

    def drawRect_(self, dirty_rect):
        grad_cls = getattr(AK, 'NSGradient', None)
        cs_cls = getattr(AK, 'NSColorSpace', None)
        if grad_cls is None or cs_cls is None:
            return
        is_dark = False
        try:
            ap = self.effectiveAppearance()
            if ap is not None:
                is_dark = ap.bestMatchFromAppearancesWithNames_(
                    ['NSAppearanceNameDarkAqua', 'NSAppearanceNameAqua']) == 'NSAppearanceNameDarkAqua'
        except Exception:
            pass
        if getattr(self, '_source_mode', False):
            if is_dark:
                r, g, b = 0x19 / 255.0, 0x1A / 255.0, 0x1D / 255.0
            else:
                r, g, b = 0xF7 / 255.0, 0xF8 / 255.0, 0xFA / 255.0
        elif is_dark:
            r, g, b = 0x1E / 255.0, 0x1E / 255.0, 0x1F / 255.0
        else:
            r, g, b = 1.0, 1.0, 1.0
        colors = [
            AK.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)
            for alpha in (1.0, 0.84, 0.28, 0.0)
        ]
        grad = grad_cls.alloc().initWithColors_atLocations_colorSpace_(
            colors, [0.0, 0.50, 0.80, 1.0], cs_cls.sRGBColorSpace())
        if grad is not None:
            grad.drawInRect_angle_(self.bounds(), 270.0)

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


class _TitlebarBlurContainerView(AK.NSView):
    def hitTest_(self, point):
        return None

    @objc.python_method
    def _sync_layers(self):
        b = self.bounds()
        for attr in ('_vev_view', '_fade_view'):
            sub = getattr(self, attr, None)
            if sub is not None and hasattr(sub, 'setFrame_'):
                sub.setFrame_(b)
        mask = getattr(self, '_mask_layer', None)
        if mask is not None and hasattr(mask, 'setFrame_'):
            try:
                import Quartz
                Quartz.CATransaction.begin()
                Quartz.CATransaction.setDisableActions_(True)
                mask.setFrame_(b)
                Quartz.CATransaction.commit()
            except Exception:
                mask.setFrame_(b)

    def setFrameSize_(self, new_size):
        objc.super(_TitlebarBlurContainerView, self).setFrameSize_(new_size)
        self._sync_layers()

    def resizeSubviewsWithOldSize_(self, old_size):
        objc.super(_TitlebarBlurContainerView, self).resizeSubviewsWithOldSize_(old_size)
        self._sync_layers()


def _make_titlebar_blur(width, height):
    fade = _TitlebarFadeView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, height))
    if not hasattr(AK, 'NSVisualEffectView'):
        return fade
    try:
        import Quartz
        full = AK.NSViewWidthSizable | AK.NSViewHeightSizable
        container = _TitlebarBlurContainerView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, height))
        vev = AK.NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, height))
        if hasattr(AK, 'NSVisualEffectBlendingModeWithinWindow') and hasattr(vev, 'setBlendingMode_'):
            vev.setBlendingMode_(AK.NSVisualEffectBlendingModeWithinWindow)
        mat = getattr(AK, 'NSVisualEffectMaterialContentBackground',
                      getattr(AK, 'NSVisualEffectMaterialUnderPageBackground', 18))
        if hasattr(vev, 'setMaterial_'):
            vev.setMaterial_(mat)
        if hasattr(AK, 'NSVisualEffectStateActive') and hasattr(vev, 'setState_'):
            vev.setState_(AK.NSVisualEffectStateActive)
        vev.setAutoresizingMask_(full)
        vev.setWantsLayer_(True)
        mask = Quartz.CAGradientLayer.layer()
        mask.setFrame_(NSMakeRect(0.0, 0.0, width, height))
        mask.setColors_([
            Quartz.CGColorCreateGenericRGB(0.0, 0.0, 0.0, 1.0),
            Quartz.CGColorCreateGenericRGB(0.0, 0.0, 0.0, 0.80),
            Quartz.CGColorCreateGenericRGB(0.0, 0.0, 0.0, 0.0),
        ])
        mask.setLocations_([0.0, 0.58, 1.0])
        # AppKit layer coordinates: y=1.0 is top edge (opaque blur), y=0.0 is bottom edge (clear).
        mask.setStartPoint_(Quartz.CGPointMake(0.5, 1.0))
        mask.setEndPoint_(Quartz.CGPointMake(0.5, 0.0))
        if vev.layer() is not None:
            vev.layer().setMask_(mask)
        container._mask_layer = mask
        container._fade_view = fade
        container._vev_view = vev
        fade.setAutoresizingMask_(full)
        container.addSubview_(vev)
        container.addSubview_(fade)
        return container
    except Exception:
        return fade


class _TitlebarDragView(AK.NSView):
    def resetCursorRects(self):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            self.addCursorRect_cursor_(self.bounds(), AK.NSCursor.arrowCursor())

    def updateTrackingAreas(self):
        objc.super(_TitlebarDragView, self).updateTrackingAreas()
        if not hasattr(AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(AK, 'NSTrackingMouseMoved', 0x02)
                | getattr(AK, 'NSTrackingCursorUpdate', 0x04)
                | getattr(AK, 'NSTrackingActiveAlways', 0x80)
                | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def mouseEntered_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()
        _set_web_arrow_cursor(getattr(self, '_controller', None), True)

    def mouseMoved_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()

    def mouseExited_(self, event):
        _set_web_arrow_cursor(getattr(self, '_controller', None), False)

    def cursorUpdate_(self, event):
        if hasattr(AK, 'NSCursor') and hasattr(AK.NSCursor, 'arrowCursor'):
            AK.NSCursor.arrowCursor().set()

    def mouseDownCanMoveWindow(self):
        return True

    def mouseDown_(self, event):
        win = self.window()
        if win is None:
            return
        if event is not None and hasattr(event, 'clickCount') and int(event.clickCount()) == 2:
            if hasattr(win, 'performZoom_'):
                win.performZoom_(None)
                return
        if hasattr(win, 'performWindowDragWithEvent_'):
            win.performWindowDragWithEvent_(event)


class _LinkPopoverContainerView(AK.NSView):
    def isOpaque(self):
        return False

    def viewDidChangeEffectiveAppearance(self):
        if hasattr(self, 'setNeedsDisplay_'):
            self.setNeedsDisplay_(True)
        for sub in list(self.subviews() or ()):
            if hasattr(sub, 'setNeedsDisplay_'):
                sub.setNeedsDisplay_(True)


class _LinkInputWellView(AK.NSView):
    def isOpaque(self):
        return False

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            return
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        focused = bool(getattr(self, '_focused', False))
        rect = NSMakeRect(0.5, 0.5, max(0.0, w - 1.0), max(0.0, h - 1.0))
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 9.0, 9.0)
        (p['input_focus_bg'] if focused else p['input_bg']).setFill()
        path.fill()
        if focused:
            ring_rect = NSMakeRect(0.0, 0.0, max(0.0, w), max(0.0, h))
            ring_path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(ring_rect, 9.5, 9.5)
            p['focus_ring'].setStroke()
            ring_path.setLineWidth_(2.5)
            ring_path.stroke()
        (p['focus_border'] if focused else p['input_border']).setStroke()
        path.setLineWidth_(1.0)
        path.stroke()
        img = getattr(self, '_symbol', None)
        if img is not None:
            try:
                sz = img.size()
                iw, ih = float(sz.width), float(sz.height)
                if iw > 0.0 and ih > 0.0:
                    tinted = AK.NSImage.alloc().initWithSize_(sz)
                    tinted.lockFocus()
                    img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                        NSMakeRect(0.0, 0.0, iw, ih),
                        NSMakeRect(0.0, 0.0, iw, ih),
                        getattr(AK, 'NSCompositingOperationSourceOver', 2),
                        1.0, True, None,
                    )
                    p['muted'].setFill()
                    AK.NSRectFillUsingOperation(
                        NSMakeRect(0.0, 0.0, iw, ih),
                        getattr(AK, 'NSCompositingOperationSourceAtop', 5),
                    )
                    tinted.unlockFocus()
                    dst = NSMakeRect(9.0, (h - ih) / 2.0, iw, ih)
                    tinted.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                        dst, NSMakeRect(0.0, 0.0, iw, ih),
                        getattr(AK, 'NSCompositingOperationSourceOver', 2),
                        1.0, True, None,
                    )
            except Exception:
                pass

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _LinkPillButton(AK.NSButton):
    def acceptsFirstMouse_(self, event):
        return True

    def isOpaque(self):
        return False

    def updateTrackingAreas(self):
        objc.super(_LinkPillButton, self).updateTrackingAreas()
        if not hasattr(AK, 'NSTrackingArea'):
            return
        for area in list(self.trackingAreas() or ()):
            self.removeTrackingArea_(area)
        opts = (getattr(AK, 'NSTrackingMouseEnteredAndExited', 0x01)
                | getattr(AK, 'NSTrackingActiveAlways', 0x80)
                | getattr(AK, 'NSTrackingInVisibleRect', 0x200))
        self.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), opts, self, None))

    def mouseEntered_(self, event):
        self._hovered = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, event):
        self._hovered = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty_rect):
        p = getattr(self, '_palette', None)
        if p is None:
            objc.super(_LinkPillButton, self).drawRect_(dirty_rect)
            return
        b = self.bounds()
        w, h = float(b.size.width), float(b.size.height)
        role = getattr(self, '_role', 'apply')
        enabled = bool(self.isEnabled()) if hasattr(self, 'isEnabled') else True
        hovered = bool(getattr(self, '_hovered', False)) and enabled
        radius = h / 2.0
        path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0.0, 0.0, w, h), radius, radius)
        if role == 'apply':
            if not enabled:
                bg = p['apply_bg_disabled']
                ink = p['apply_ink_disabled']
            else:
                bg = p['apply_hover'] if hovered else p['apply_bg']
                ink = p['apply_ink']
            bg.setFill()
            path.fill()
        else:
            if hovered:
                p['danger_hover'].setFill()
                path.fill()
            ink = p['danger_ink'] if enabled else p['danger_ink_disabled']
        title = self.title() if hasattr(self, 'title') else ''
        if title and hasattr(AK, 'NSAttributedString'):
            font = AK.NSFont.systemFontOfSize_weight_(12.0, getattr(AK, 'NSFontWeightMedium', 0.23))
            attrs = {AK.NSFontAttributeName: font, AK.NSForegroundColorAttributeName: ink}
            astr = AK.NSAttributedString.alloc().initWithString_attributes_(str(title), attrs)
            sz = astr.size()
            tx = max(0.0, (w - float(sz.width)) / 2.0)
            ty = max(0.0, (h - float(sz.height)) / 2.0)
            astr.drawAtPoint_(NSMakePoint(tx, ty))

    def viewDidChangeEffectiveAppearance(self):
        self.setNeedsDisplay_(True)


class _LinkFieldDelegate(NSObject):
    @objc.python_method
    def configure(self, controller):
        self._controller = controller
        return self

    def controlTextDidBeginEditing_(self, notification):
        ctrl = getattr(self, '_controller', None)
        well = getattr(ctrl, '_link_popover_well', None) if ctrl is not None else None
        if well is not None:
            well._focused = True
            well.setNeedsDisplay_(True)

    def controlTextDidEndEditing_(self, notification):
        ctrl = getattr(self, '_controller', None)
        well = getattr(ctrl, '_link_popover_well', None) if ctrl is not None else None
        if well is not None:
            well._focused = False
            well.setNeedsDisplay_(True)

    def controlTextDidChange_(self, notification):
        ctrl = getattr(self, '_controller', None)
        if ctrl is not None:
            ctrl._sync_link_apply_enabled()

    def control_textView_doCommandBySelector_(self, control, text_view, selector):
        ctrl = getattr(self, '_controller', None)
        if ctrl is None:
            return False
        sel = str(selector or '')
        if sel == 'insertNewline:':
            ctrl.performLinkApply_(None)
            return True
        if sel == 'cancelOperation:':
            ctrl._close_link_popover(animate=True, notify_web=True, restore_focus=True)
            return True
        return False


class MDPreviewFormatController(NSObject):
    @objc.python_method
    def configure(self, browser, window=None, translate=lambda en, zh: en,
                  on_action=None, on_mode=None, on_done=None, notify_web=False):
        self.browser = browser
        self.pywebview_window = window
        self.translate = translate
        self._on_action = on_action
        self._on_mode = on_mode
        self._on_done = on_done
        self._notify_web = bool(notify_web)
        self._palette = None
        self._pending_state = {}
        self._visible = False
        self._mode = 'edit'
        self._frozen = False
        self._read_only = False
        self._in_table = False
        self._active = frozenset()
        self._disabled = frozenset()
        self._titles = {}
        self._style_label = translate('Body', '正文')
        self._insert_label = translate('Insert', '插入')
        self._edit_label = translate('Edit', '编辑')
        self._source_label = translate('Source', '源码')
        self._done_label = translate('Done', '完成')
        self._compact_insert = False
        self._overflow_kinds = []
        self._syncing = False
        self._anim_token = 0
        self._bar_animating = False
        self._web_arrow_cursor = False
        self._hover_menu_token = 0
        self._menu_open = False
        self._menu_closed_at = 0.0
        self._opening_from_hover = False
        self._glass_menu_panel = None
        self._glass_menu_kind = None
        self._glass_menu_anchor = None
        self._glass_menu_timer = None
        self._glass_menu_monitor = None
        self._glass_menu_from_hover = False
        self._glass_menu_token = 0
        self._link_popover_panel = None
        self._link_popover_field = None
        self._link_popover_well = None
        self._link_popover_apply = None
        self._link_popover_remove = None
        self._link_popover_delegate = None
        self._link_popover_monitor = None
        self._link_popover_token = 0
        self._link_popover_existing = False
        self._link_popover_open_token = None
        self.installed = False
        self._used_outline = None
        self.content_child = None
        self.titlebar_blur = None
        self.titlebar_drag = None
        self.glass_view = None
        self._titlebar_h = 40.0
        self.host_view = self.bar_view = self.tools_container = None
        self.tools_scroll = self.tools_doc = self.overflow_button = None
        self.right_group = self.right_sep = self.mode_control = self.done_button = None
        self.buttons = {}
        self.separators = []
        self._table_sep = None
        return self

    @objc.python_method
    def _find_outline(self):
        for owner in (self.pywebview_window, self.browser):
            outline = getattr(owner, '_native_outline', None) if owner is not None else None
            if outline is not None and getattr(outline, 'installed', False):
                return outline
        return None

    @objc.python_method
    def _clear_refs(self):
        for owner in (self.pywebview_window, self.browser):
            if owner is not None and getattr(owner, '_native_format', None) is self:
                delattr(owner, '_native_format')

    @objc.python_method
    def _style_button_visual(self, kind, btn):
        on = kind in self._active
        btn._is_on = on
        btn._palette = self._palette
        if self._palette is not None and hasattr(btn, 'setContentTintColor_'):
            if on:
                btn.setContentTintColor_(self._palette['accent'])
            elif kind == 'insert':
                btn.setContentTintColor_(self._palette['muted'])
            else:
                btn.setContentTintColor_(self._palette['ink'])
        if hasattr(btn, 'setNeedsDisplay_'):
            btn.setNeedsDisplay_(True)

    @objc.python_method
    def _make_tool_button(self, kind, symbols, is_menu, en, zh):
        title = self.translate(en, zh)
        btn = _FormatButton.alloc().initWithFrame_(NSMakeRect(0.0, 7.0, ICON_BUTTON_WIDTH, BUTTON_HEIGHT))
        _set(
            btn,
            setBordered_=False,
            setTitle_='',
            setFont_=AK.NSFont.systemFontOfSize_weight_(12.0, getattr(AK, 'NSFontWeightRegular', 0.0)),
            setTarget_=self,
            setAction_='performFormatAction:',
            setTag_=KIND_LIST.index(kind),
            setToolTip_=title,
            setAccessibilityLabel_=title,
            setRefusesFirstResponder_=True,
        )
        img = _make_symbol_image(symbols, title)
        if img is not None:
            btn.setImage_(img)
            if is_menu and hasattr(AK, 'NSImageLeft') and hasattr(btn, 'setImagePosition_'):
                btn.setImagePosition_(AK.NSImageLeft)
        btn._kind = kind
        btn._is_on = False
        btn._hovered = False
        btn._has_chevron = bool(is_menu)
        btn._chevron_img = _make_symbol_image(('chevron.down',), '', point_size=8.5) if is_menu else None
        btn._palette = self._palette
        btn._controller = self
        self._style_button_visual(kind, btn)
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
        outline = self._find_outline()
        old_content = ns_window.contentView()
        old_superview = webview.superview()
        old_frame = webview.frame()
        old_mask = webview.autoresizingMask() if hasattr(webview, 'autoresizingMask') else None
        host = bar = tools_container = overflow_btn = right_group = right_sep = mode_ctrl = done_btn = None
        buttons = {}
        separators = []
        table_sep = None
        try:
            self._palette = _make_palette()
            content_child = (
                outline.split_view
                if (outline is not None and getattr(outline, 'split_view', None) is not None)
                else webview
            )
            rect = old_content.bounds() if old_content is not None else ns_window.contentLayoutRect()
            total_w = max(0.0, float(rect.size.width))
            total_h = max(0.0, float(rect.size.height))
            full = AK.NSViewWidthSizable | AK.NSViewHeightSizable

            host = _set(_FormatHostView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, total_w, total_h)),
                        setAutoresizingMask_=full,
                        setClipsToBounds_=True)
            host._controller = self
            host._palette = self._palette

            bar = _set(_FormatBarView.alloc().initWithFrame_(NSMakeRect(BAR_SIDE_MARGIN, max(0.0, total_h - BAR_TOP_MARGIN - BAR_HEIGHT), max(0.0, total_w - 2.0 * BAR_SIDE_MARGIN), BAR_HEIGHT)),
                       setHidden_=True,
                       setAccessibilityLabel_=self.translate('Formatting toolbar', '格式工具栏'))
            bar._palette = self._palette
            bar._controller = self
            bar._uses_glass = False
            bar._glass_view = None
            if hasattr(bar, 'setWantsLayer_'):
                bar.setWantsLayer_(True)
            if hasattr(bar, 'layer'):
                layer = bar.layer()
                if layer is not None:
                    if hasattr(layer, 'setShadowOpacity_'):
                        layer.setShadowOpacity_(0.10)
                    if hasattr(layer, 'setShadowRadius_'):
                        layer.setShadowRadius_(16.0)
                    make_size = getattr(Foundation, 'NSMakeSize', None)
                    if callable(make_size) and hasattr(layer, 'setShadowOffset_'):
                        layer.setShadowOffset_(make_size(0.0, -4.0))

            glass_frame = NSMakeRect(0.0, 0.0, max(0.0, total_w - 2.0 * BAR_SIDE_MARGIN), BAR_HEIGHT)
            glass_view, glass_content, is_native_glass = native_glass.make_liquid_glass_view(
                glass_frame,
                corner_radius=BAR_CORNER_RADIUS,
                light_tint_alpha=0.72,
                dark_tint_alpha=0.64,
            )
            if glass_view is not None:
                if not is_native_glass:
                    pill_border = _set(_PillBorderView.alloc().initWithFrame_(glass_view.bounds()),
                                       setAutoresizingMask_=full)
                    pill_border._palette = self._palette
                    glass_content.addSubview_(pill_border)
                bar.addSubview_(glass_view)
                bar._uses_glass = True
                bar._glass_view = glass_view
            bar_content = glass_content if glass_content is not None else bar

            tb_h = _titlebar_height(ns_window)
            self._titlebar_h = tb_h
            titlebar_blur = _make_titlebar_blur(total_w, tb_h + 6.0)
            titlebar_drag = _TitlebarDragView.alloc().initWithFrame_(
                NSMakeRect(0.0, max(0.0, total_h - tb_h), total_w, tb_h))
            titlebar_drag._controller = self

            tools_container = _set(
                AK.NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, total_w, BAR_HEIGHT)),
                setClipsToBounds_=True,
            )

            for entry in TOOL_SPECS:
                if entry == '|' or entry == '|table':
                    sep = _FormatSeparator.alloc().initWithFrame_(NSMakeRect(0.0, 11.0, SEP_WIDTH, 18.0))
                    sep._fill = self._palette['line']
                    tools_container.addSubview_(sep)
                    separators.append((entry, sep))
                    if entry == '|table':
                        table_sep = sep
                    continue
                kind, symbols, is_menu, _modes, en, zh = entry
                btn = self._make_tool_button(kind, symbols, is_menu, en, zh)
                tools_container.addSubview_(btn)
                buttons[kind] = btn

            more_title = self.translate('More formatting tools', '更多格式工具')
            overflow_btn = _FormatButton.alloc().initWithFrame_(NSMakeRect(0.0, 7.0, OVERFLOW_BUTTON_WIDTH, BUTTON_HEIGHT))
            _set(
                overflow_btn,
                setBordered_=False,
                setTitle_='',
                setTarget_=self,
                setAction_='performOverflowMenu:',
                setToolTip_=more_title,
                setAccessibilityLabel_=more_title,
                setRefusesFirstResponder_=True,
                setHidden_=True,
            )
            more_img = _make_symbol_image(('ellipsis',), more_title, point_size=13.5)
            if more_img is not None:
                overflow_btn.setImage_(more_img)
            overflow_btn._kind = 'overflow'
            overflow_btn._is_on = False
            overflow_btn._palette = self._palette
            overflow_btn._controller = self
            if hasattr(overflow_btn, 'setContentTintColor_'):
                overflow_btn.setContentTintColor_(self._palette['ink'])
            tools_container.addSubview_(overflow_btn)
            bar_content.addSubview_(tools_container)

            right_group = AK.NSView.alloc().initWithFrame_(NSMakeRect(0.0, 1.0, 95.0, BAR_HEIGHT - 1.0))
            right_sep = _FormatSeparator.alloc().initWithFrame_(NSMakeRect(0.0, 12.0, SEP_WIDTH, 16.0))
            right_sep._fill = self._palette['line']
            right_group.addSubview_(right_sep)

            seg_w = MODE_SEGMENT_WIDTH * 2 + 4.0
            if hasattr(_ModePillControl, 'alloc'):
                mode_ctrl = _ModePillControl.alloc().init_pill(
                    NSMakeRect(9.0, 6.0, seg_w, 28.0), self._palette, MODE_SEGMENT_WIDTH)
                mode_ctrl.setTarget_(self)
                mode_ctrl.setAction_('performModeChange:')
                mode_ctrl.setAccessibilityLabel_(self.translate('Editing mode', '编辑模式'))
            else:
                mode_ctrl = _set(
                    AK.NSSegmentedControl.alloc().initWithFrame_(NSMakeRect(9.0, 6.0, seg_w, 28.0)),
                    setSegmentCount_=2,
                    setFont_=AK.NSFont.systemFontOfSize_weight_(12.0, getattr(AK, 'NSFontWeightMedium', 0.23)),
                    setTarget_=self,
                    setAction_='performModeChange:',
                    setRefusesFirstResponder_=True,
                    setAccessibilityLabel_=self.translate('Editing mode', '编辑模式'),
                )
            self._configure_mode_segments(mode_ctrl)
            mode_ctrl.setSelectedSegment_(0)
            right_group.addSubview_(mode_ctrl)

            bar_content.addSubview_(right_group)

            if content_child.superview() is not None:
                content_child.removeFromSuperview()
            _set(content_child, setFrame_=NSMakeRect(0.0, 0.0, total_w, total_h), setAutoresizingMask_=full)
            host.addSubview_(content_child)
            if titlebar_blur is not None:
                host.addSubview_(titlebar_blur)
            host.addSubview_(titlebar_drag)
            host.addSubview_(bar)
            ns_window.setContentView_(host)

            self.host_view, self.bar_view = host, bar
            self.glass_view = glass_view
            self.titlebar_blur = titlebar_blur
            self.titlebar_drag = titlebar_drag
            self.content_child = content_child
            self.tools_container = tools_container
            self.tools_scroll = self.tools_doc = None
            self.overflow_button = overflow_btn
            self.right_group, self.right_sep = right_group, right_sep
            self.mode_control, self.done_button = mode_ctrl, done_btn
            self.buttons, self.separators, self._table_sep = buttons, separators, table_sep
            self._used_outline = outline
            self.installed = True

            self._apply_visual_state()
            self._layout_host()
            if self._pending_state:
                pending, self._pending_state = self._pending_state, {}
                self._apply_sanitized(pending)
            if self._notify_web:
                self.notify_web_ready()
            return True
        except Exception:
            logging.exception('native format installation failed')
            self._teardown(
                ns_window, webview,
                host=host or self.host_view, bar=bar or self.bar_view,
                buttons=buttons or self.buttons, mode_ctrl=mode_ctrl or self.mode_control,
                done_btn=done_btn or self.done_button, outline=outline or self._used_outline,
                old_content=old_content, old_superview=old_superview,
                old_frame=old_frame, old_mask=old_mask,
            )
            return False

    @objc.python_method
    def notify_web_ready(self):
        if not self.installed or getattr(self.browser, 'webview', None) is None:
            return False
        self.browser.webview.evaluateJavaScript_completionHandler_(_build_ready_js(), None)
        return True

    @objc.python_method
    def _visible_in_current_mode(self, kind):
        modes = _SPEC_BY_KIND[kind][3]
        if 'table' in modes:
            return self._mode == 'edit' and self._in_table
        return self._mode in modes

    @objc.python_method
    def _configure_mode_segments(self, mode_ctrl):
        for idx, (key, label) in enumerate((('edit', self._edit_label), ('source', self._source_label))):
            mode_ctrl.setLabel_forSegment_('', idx)
            if hasattr(mode_ctrl, 'setWidth_forSegment_'):
                mode_ctrl.setWidth_forSegment_(MODE_SEGMENT_WIDTH, idx)
            img = _make_symbol_image(_MODE_SYMBOLS[key], label, point_size=12.5)
            if img is not None and hasattr(mode_ctrl, 'setImage_forSegment_'):
                mode_ctrl.setImage_forSegment_(img, idx)
            else:
                mode_ctrl.setLabel_forSegment_(label, idx)
            if hasattr(mode_ctrl, 'setToolTip_forSegment_'):
                mode_ctrl.setToolTip_forSegment_(label, idx)

    @objc.python_method
    def _apply_visual_state(self):
        if not self.installed:
            return
        self._syncing = True
        try:
            self._configure_mode_segments(self.mode_control)
            self.mode_control.setSelectedSegment_(1 if self._mode == 'source' else 0)
            controls_locked = self._frozen or self._read_only
            self.mode_control.setEnabled_(not controls_locked)
            if self.overflow_button is not None:
                self.overflow_button.setEnabled_(not controls_locked)

            for kind, btn in self.buttons.items():
                shown = self._visible_in_current_mode(kind)
                btn.setHidden_(not shown)
                tip = self._titles.get(kind) or self.translate(_SPEC_BY_KIND[kind][4], _SPEC_BY_KIND[kind][5])
                if kind == 'style':
                    label_text = self._style_label if self._mode == 'edit' else self.translate('Text style', '文字样式')
                    btn.setTitle_(label_text)
                    btn.setToolTip_(tip)
                    btn.setAccessibilityLabel_(f'{label_text}, {tip}' if label_text != tip else tip)
                elif kind == 'insert':
                    btn.setToolTip_(tip)
                    btn.setAccessibilityLabel_(self._insert_label or tip)
                else:
                    btn.setToolTip_(tip)
                    btn.setAccessibilityLabel_(tip)
                btn.setEnabled_(not controls_locked and (kind not in self._disabled))
                self._style_button_visual(kind, btn)

            if self._table_sep is not None:
                self._table_sep.setHidden_(not (self._mode == 'edit' and self._in_table))
            self._layout_bar()
        finally:
            self._syncing = False

    @objc.python_method
    def _layout_host(self, animate_visibility=False, prev_visible=None):
        if not self.installed or self.host_view is None or self.bar_view is None:
            return
        child = self.content_child if self.content_child is not None else getattr(self.browser, 'webview', None)
        if child is None:
            return
        b = self.host_view.bounds()
        w, h = max(0.0, float(b.size.width)), max(0.0, float(b.size.height))
        # Content ALWAYS fills 100% of host_view so scrolled text glides underneath
        # the frosted titlebar blur and translucent floating toolbar pill.
        child.setFrame_(NSMakeRect(0.0, 0.0, w, h))

        tb_h = float(getattr(self, '_titlebar_h', 40.0) or 40.0)
        is_src = (self._mode == 'source')
        if self.titlebar_blur is not None:
            fade_h = min(tb_h + 6.0, h)
            self.titlebar_blur.setFrame_(NSMakeRect(0.0, max(0.0, h - fade_h), w, fade_h))
            if hasattr(self.titlebar_blur, '_sync_layers'):
                self.titlebar_blur._sync_layers()
            fade_view = getattr(self.titlebar_blur, '_fade_view', self.titlebar_blur)
            if fade_view is not None:
                fade_view._source_mode = is_src
                if hasattr(fade_view, 'setNeedsDisplay_'):
                    fade_view.setNeedsDisplay_(True)
            vev_view = getattr(self.titlebar_blur, '_vev_view', None)
            if vev_view is not None and hasattr(vev_view, 'setHidden_'):
                vev_view.setHidden_(is_src)
            self.titlebar_blur.setNeedsDisplay_(True)
        if self.titlebar_drag is not None:
            drag_h = min(tb_h, h)
            self.titlebar_drag.setFrame_(NSMakeRect(0.0, max(0.0, h - drag_h), w, drag_h))

        win = getattr(self.browser, 'window', None)
        win_visible = bool(win.isVisible()) if (win is not None and hasattr(win, 'isVisible')) else True
        should_animate = (
            animate_visibility
            and prev_visible is not None
            and self._visible != prev_visible
            and win_visible
        )
        outline = self._used_outline
        if outline is not None and hasattr(outline, 'set_source_mode'):
            outline.set_source_mode(is_src)
        # Reading mode aligns Search/TOC cleanly with H1 (tb_h + 12pt); editing mode clears the toolbar pill (tb_h + 52pt).
        target_inset = (tb_h + 52.0) if self._visible else (tb_h + 12.0)
        if outline is not None and hasattr(outline, 'set_top_inset'):
            try:
                outline.set_top_inset(
                    target_inset,
                    animate=should_animate,
                    duration=0.34 if self._visible else 0.26,
                )
            except TypeError:
                outline.set_top_inset(target_inset)

        max_pill_w = max(0.0, w - 2.0 * BAR_SIDE_MARGIN)
        right_w = 1.0 + 8.0 + (MODE_SEGMENT_WIDTH * 2 + 4.0) + 10.0
        ideal_w = self._measure_layout(set(), compact_insert=False) + right_w
        compact_w = self._measure_layout(set(), compact_insert=True) + right_w
        if ideal_w <= max_pill_w + 0.5:
            pill_w = ideal_w
        elif compact_w <= max_pill_w + 0.5:
            pill_w = compact_w
        else:
            pill_w = max_pill_w
        pill_h = min(BAR_HEIGHT, h)
        pill_x = round(max(0.0, (w - pill_w) / 2.0), 1)
        pill_y = round(max(0.0, h - tb_h - 6.0 - pill_h), 1)
        end_frame = NSMakeRect(pill_x, pill_y, pill_w, pill_h)
        off_frame = NSMakeRect(pill_x, pill_y + 10.0, pill_w, pill_h)

        self._anim_token += 1
        token = self._anim_token

        if not should_animate:
            self._bar_animating = False
            if not self._visible:
                self._cancel_hover_menu()
                if self._glass_menu_panel is not None:
                    self._close_glass_menu(animate=False)
                if self._link_popover_panel is not None:
                    self._close_link_popover(animate=False, notify_web=False)
                _set_web_arrow_cursor(self, False)
                self.bar_view.setHidden_(True)
                native_motion.reset_layer_slide(self.bar_view)
                if hasattr(self.bar_view, 'setAlphaValue_'):
                    self.bar_view.setAlphaValue_(1.0)
                self._apply_visual_state()
                return
            native_motion.reset_layer_slide(self.bar_view)
            self.bar_view.setHidden_(False)
            if hasattr(self.bar_view, 'setAlphaValue_'):
                self.bar_view.setAlphaValue_(1.0)
            self.bar_view.setFrame_(end_frame)
            if self.glass_view is not None:
                gf = NSMakeRect(0.0, 0.0, pill_w, pill_h)
                self.glass_view.setFrame_(gf)
                cv = self.glass_view.contentView() if hasattr(self.glass_view, 'contentView') else None
                if cv is not None:
                    cv.setFrame_(gf)
            self._layout_bar()
            if self._link_popover_panel is not None:
                pb = self._link_popover_panel.bounds()
                self._link_popover_panel.setFrame_(self._link_popover_frame(float(pb.size.width), float(pb.size.height)))
            return

        was_animating = self._bar_animating
        self._bar_animating = True
        if self._visible:
            if not was_animating:
                native_motion.reset_layer_slide(self.bar_view)
                self.bar_view.setFrame_(off_frame)
                if self.glass_view is not None:
                    gf = NSMakeRect(0.0, 0.0, pill_w, pill_h)
                    self.glass_view.setFrame_(gf)
                    cv = self.glass_view.contentView() if hasattr(self.glass_view, 'contentView') else None
                    if cv is not None:
                        cv.setFrame_(gf)
                self._layout_bar()
                if hasattr(self.bar_view, 'setAlphaValue_'):
                    self.bar_view.setAlphaValue_(0.0)
                self.bar_view.setHidden_(False)
            else:
                self.bar_view.setHidden_(False)
                if self.glass_view is not None:
                    cur_gf = self.glass_view.frame()
                    if (abs(float(cur_gf.size.width) - pill_w) > 0.5
                            or abs(float(cur_gf.size.height) - pill_h) > 0.5):
                        gf = NSMakeRect(0.0, 0.0, pill_w, pill_h)
                        self.glass_view.setFrame_(gf)
                        cv = self.glass_view.contentView() if hasattr(self.glass_view, 'contentView') else None
                        if cv is not None:
                            cv.setFrame_(gf)
                self._layout_bar()

            def _done_show():
                if self._anim_token != token or not self.installed:
                    return
                self._bar_animating = False
                self.bar_view.setFrame_(end_frame)
                if hasattr(self.bar_view, 'setAlphaValue_'):
                    self.bar_view.setAlphaValue_(1.0)

            def _run_show(use_anim):
                native_motion.anim(self.bar_view, use_anim).setFrame_(end_frame)
                if hasattr(self.bar_view, 'setAlphaValue_'):
                    native_motion.anim(self.bar_view, use_anim).setAlphaValue_(1.0)

            native_motion.animate(0.24, _run_show, _done_show, allow_animate=True, curve=(0.22, 1.0, 0.36, 1.0))
        else:
            self._cancel_hover_menu()
            _set_web_arrow_cursor(self, False)
            if self._glass_menu_panel is not None:
                self._close_glass_menu(animate=False)
            if self._link_popover_panel is not None:
                self._close_link_popover(animate=False, notify_web=False)
            cur = self.bar_view.frame()
            if float(cur.size.width) > 0.0 and float(cur.size.height) > 0.0:
                hide_frame = NSMakeRect(
                    float(cur.origin.x),
                    float(cur.origin.y) + 8.0,
                    float(cur.size.width),
                    float(cur.size.height),
                )
            else:
                hide_frame = off_frame

            def _done_hide():
                if self._anim_token != token or not self.installed:
                    return
                self._bar_animating = False
                if not self._visible:
                    self._cancel_hover_menu()
                    _set_web_arrow_cursor(self, False)
                    self.bar_view.setHidden_(True)
                    native_motion.reset_layer_slide(self.bar_view)
                    if hasattr(self.bar_view, 'setAlphaValue_'):
                        self.bar_view.setAlphaValue_(1.0)
                    self.bar_view.setFrame_(end_frame)
                    self._apply_visual_state()

            def _run_hide(use_anim):
                native_motion.anim(self.bar_view, use_anim).setFrame_(hide_frame)
                if hasattr(self.bar_view, 'setAlphaValue_'):
                    native_motion.anim(self.bar_view, use_anim).setAlphaValue_(0.0)

            native_motion.animate(0.18, _run_hide, _done_hide, allow_animate=True, curve=(0.22, 1.0, 0.36, 1.0))

    @objc.python_method
    def _item_width(self, kind, compact_insert):
        if kind == 'insert':
            return ICON_BUTTON_WIDTH if compact_insert else INSERT_FULL_WIDTH
        if kind == 'style':
            return STYLE_BUTTON_WIDTH
        return ICON_BUTTON_WIDTH

    @objc.python_method
    def _visible_entries_for(self, hidden_kinds):
        """Return ordered TOOL_SPECS entries with folded tools and redundant separators removed."""
        raw = []
        for entry in TOOL_SPECS:
            if entry == '|' or entry == '|table':
                if entry == '|table' and not (self._mode == 'edit' and self._in_table):
                    continue
                raw.append(entry)
            else:
                kind = entry[0]
                if self._visible_in_current_mode(kind) and kind not in hidden_kinds:
                    raw.append(entry)
        cleaned = []
        for entry in raw:
            is_sep = entry == '|' or entry == '|table'
            if is_sep and (not cleaned or cleaned[-1] == '|' or cleaned[-1] == '|table'):
                continue
            cleaned.append(entry)
        while cleaned and (cleaned[-1] == '|' or cleaned[-1] == '|table'):
            cleaned.pop()
        return cleaned

    @objc.python_method
    def _measure_layout(self, hidden_kinds, compact_insert):
        x = 12.0
        for entry in self._visible_entries_for(hidden_kinds):
            if entry == '|' or entry == '|table':
                x += 6.0 + SEP_WIDTH + 6.0
            else:
                x += self._item_width(entry[0], compact_insert) + 2.0
        return x + 8.0

    @objc.python_method
    def _layout_bar(self):
        if not self.installed or self.bar_view is None:
            return
        if self._bar_animating and not self._visible:
            return
        b = self.bar_view.bounds()
        bar_w = max(0.0, float(b.size.width))
        inner_h = max(0.0, float(b.size.height))

        seg_w = MODE_SEGMENT_WIDTH * 2 + 4.0
        right_w = 1.0 + 8.0 + seg_w + 10.0

        tools_w = max(0.0, bar_w - right_w)
        self.tools_container.setFrame_(NSMakeRect(0.0, 0.0, tools_w, inner_h))
        self.right_group.setFrame_(NSMakeRect(tools_w, 0.0, min(right_w, bar_w), inner_h))
        self.right_sep.setFrame_(NSMakeRect(0.0, max(0.0, (inner_h - 16.0) / 2.0), SEP_WIDTH, 16.0))
        self.mode_control.setFrame_(NSMakeRect(9.0, max(0.0, (inner_h - 28.0) / 2.0), seg_w, 28.0))

        eligible = {k for k in KIND_LIST if self._visible_in_current_mode(k)}
        hidden = set()
        if self._measure_layout(hidden, compact_insert=False) <= tools_w + 0.5:
            compact_insert = False
        elif self._measure_layout(hidden, compact_insert=True) <= tools_w + 0.5:
            compact_insert = True
        else:
            compact_insert = True
            budget = max(0.0, tools_w - OVERFLOW_BUTTON_WIDTH - 6.0)
            for kind in FOLD_PRIORITY:
                if self._measure_layout(hidden, compact_insert=True) <= budget + 0.5:
                    break
                if kind in eligible:
                    hidden.add(kind)

        self._compact_insert = compact_insert
        self._overflow_kinds = [k for k in KIND_LIST if k in hidden]
        insert_btn = self.buttons.get('insert')
        if insert_btn is not None:
            insert_btn.setTitle_('' if self._compact_insert else self._insert_label)
            if hasattr(insert_btn, 'setImagePosition_'):
                insert_btn.setImagePosition_(
                    getattr(AK, 'NSImageOnly', 1) if self._compact_insert else getattr(AK, 'NSImageLeft', 2)
                )

        active_entries = self._visible_entries_for(hidden)
        active_seps = set()
        sep_idx = 0
        for entry in TOOL_SPECS:
            if entry == '|' or entry == '|table':
                _, sep = self.separators[sep_idx]
                sep_idx += 1
                sep.setHidden_(True)
            else:
                btn = self.buttons[entry[0]]
                btn.setHidden_(True)

        x = 12.0
        btn_y = max(0.0, (inner_h - BUTTON_HEIGHT) / 2.0)
        sep_y = max(0.0, (inner_h - 18.0) / 2.0)
        rendered_sep_cursor = 0
        for entry in active_entries:
            if entry == '|' or entry == '|table':
                if entry == '|table' and self._table_sep is not None:
                    sep = self._table_sep
                else:
                    sep = self.separators[rendered_sep_cursor][1]
                    rendered_sep_cursor += 1
                    if sep is self._table_sep and rendered_sep_cursor < len(self.separators):
                        sep = self.separators[rendered_sep_cursor][1]
                        rendered_sep_cursor += 1
                if sep in active_seps:
                    continue
                active_seps.add(sep)
                sep.setHidden_(False)
                x += 6.0
                sep.setFrame_(NSMakeRect(x, sep_y, SEP_WIDTH, 18.0))
                x += SEP_WIDTH + 6.0
                continue
            kind = entry[0]
            btn = self.buttons[kind]
            w = self._item_width(kind, compact_insert)
            btn.setHidden_(False)
            btn.setFrame_(NSMakeRect(x, btn_y, w, BUTTON_HEIGHT))
            x += w + 2.0

        if self.overflow_button is not None:
            if self._overflow_kinds:
                ox = max(8.0, tools_w - OVERFLOW_BUTTON_WIDTH - 4.0)
                self.overflow_button.setHidden_(False)
                self.overflow_button.setFrame_(NSMakeRect(ox, btn_y, OVERFLOW_BUTTON_WIDTH, BUTTON_HEIGHT))
                self.overflow_button.setEnabled_(not (self._frozen or self._read_only))
            else:
                self.overflow_button.setHidden_(True)

    @objc.python_method
    def _apply_sanitized(self, safe):
        if not self.installed:
            self._pending_state.update(safe)
            return True
        prev_visible = self._visible
        if 'visible' in safe:
            self._visible = safe['visible']
        if 'mode' in safe:
            self._mode = safe['mode']
        if 'frozen' in safe:
            self._frozen = safe['frozen']
        if 'readOnly' in safe:
            self._read_only = safe['readOnly']
        if 'inTable' in safe:
            self._in_table = safe['inTable']
        if 'active' in safe:
            self._active = safe['active']
        if 'disabled' in safe:
            self._disabled = safe['disabled']
        if 'styleLabel' in safe:
            self._style_label = safe['styleLabel'] or self.translate('Body', '正文')
        if 'insertLabel' in safe:
            self._insert_label = safe['insertLabel'] or self.translate('Insert', '插入')
        if 'editLabel' in safe:
            self._edit_label = safe['editLabel'] or self.translate('Edit', '编辑')
        if 'sourceLabel' in safe:
            self._source_label = safe['sourceLabel'] or self.translate('Source', '源码')
        if 'doneLabel' in safe:
            self._done_label = safe['doneLabel'] or self.translate('Done', '完成')
        if 'titles' in safe:
            self._titles = safe['titles']
        if self._visible or (not prev_visible and not self._bar_animating):
            self._apply_visual_state()
        if self._visible != prev_visible or self._visible:
            self._layout_host(animate_visibility=(self._visible != prev_visible), prev_visible=prev_visible)
        if not self._visible or self._mode != 'edit' or self._frozen or self._read_only:
            if self._link_popover_panel is not None:
                self._close_link_popover(animate=False, notify_web=False)
        elif 'linkPopover' in safe:
            lp = safe['linkPopover']
            if lp.get('open'):
                tok = lp.get('token', 0)
                if self._link_popover_panel is None or tok != self._link_popover_open_token:
                    self._show_link_popover(
                        href=lp.get('href', ''),
                        existing=lp.get('existing', False),
                        open_token=tok,
                    )
            elif self._link_popover_panel is not None:
                self._close_link_popover(animate=True, notify_web=False)
        return True

    @objc.python_method
    def sync(self, state):
        if (safe := _sanitize_state(state)) is None:
            return False
        if NSThread.isMainThread():
            return self._apply_sanitized(safe)
        AppHelper.callAfter(self._apply_sanitized, safe)
        return True

    @objc.python_method
    def _can_dispatch(self, *, allow_readonly=False):
        if not self.installed or not self._visible or self._frozen:
            return False
        if not allow_readonly and self._read_only:
            return False
        webview = getattr(self.browser, 'webview', None)
        if webview is None:
            return False
        ns_window = getattr(self.browser, 'window', None)
        if ns_window is not None and hasattr(webview, 'window'):
            wv_win = webview.window()
            if wv_win is not None and wv_win is not ns_window:
                return False
        return True

    @objc.python_method
    def _anchor_x_for_button(self, btn):
        webview = getattr(self.browser, 'webview', None)
        if webview is not None and hasattr(webview, 'convertPoint_fromView_'):
            try:
                pt = webview.convertPoint_fromView_(NSMakePoint(0.0, 0.0), btn)
                x = float(pt.x)
                wv_w = float(webview.bounds().size.width)
                if wv_w > 16.0:
                    return max(8.0, min(x, wv_w - 8.0))
                return max(8.0, x)
            except Exception:
                pass
        if self.host_view is not None and hasattr(self.host_view, 'convertPoint_fromView_'):
            pt = self.host_view.convertPoint_fromView_(NSMakePoint(0.0, 0.0), btn)
            x = float(pt.x)
        elif self.bar_view is not None and hasattr(self.bar_view, 'convertPoint_fromView_'):
            pt = self.bar_view.convertPoint_fromView_(NSMakePoint(0.0, 0.0), btn)
            x = float(pt.x)
        else:
            x = float(btn.frame().origin.x)
        ref_view = self.host_view if self.host_view is not None else self.bar_view
        ref_w = float(ref_view.bounds().size.width) if ref_view is not None else 0.0
        if ref_w > 16.0:
            return max(8.0, min(x, ref_w - 8.0))
        return max(8.0, x)

    @objc.python_method
    def _build_native_submenu(self, menu_kind):
        menu = AK.NSMenu.alloc().initWithTitle_('')
        if hasattr(menu, 'setAutoenablesItems_'):
            menu.setAutoenablesItems_(False)
        on_val = getattr(AK, 'NSControlStateValueOn', 1)
        off_val = getattr(AK, 'NSControlStateValueOff', 0)
        if menu_kind == 'insert':
            order = ('table', 'image', 'rule', '|', 'codeblock', 'diagram', 'formula', '|', 'note')
            by_key = {entry[0]: (idx, entry) for idx, entry in enumerate(_INSERT_MENU_ITEMS)}
            for token in order:
                if token == '|':
                    menu.addItem_(AK.NSMenuItem.separatorItem())
                    continue
                idx, (_key, symbols, en, zh) = by_key[token]
                title = self.translate(en, zh)
                item = AK.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    title, 'performInsertMenuItem:', '')
                item.setTarget_(self)
                item.setTag_(idx)
                item.setEnabled_(True)
                img = _make_symbol_image(symbols, title, point_size=13.0)
                if img is not None and hasattr(item, 'setImage_'):
                    item.setImage_(img)
                menu.addItem_(item)
        elif menu_kind == 'style':
            cur_label = (self._style_label or '').strip()
            sizes = {'p': (13.0, 0.0), 'h1': (16.0, 0.23), 'h2': (14.5, 0.23), 'h3': (13.5, 0.23),
                     'h4': (13.0, 0.23), 'h5': (12.5, 0.23), 'h6': (12.0, 0.23)}
            for idx, (key, en, zh) in enumerate(_STYLE_MENU_ITEMS):
                title = self.translate(en, zh)
                item = AK.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    title, 'performStyleMenuItem:', '')
                item.setTarget_(self)
                item.setTag_(idx)
                item.setEnabled_(True)
                if hasattr(item, 'setAttributedTitle_') and hasattr(AK, 'NSAttributedString'):
                    fsize, fw = sizes.get(key, (13.0, 0.0))
                    try:
                        astr = AK.NSAttributedString.alloc().initWithString_attributes_(
                            title, {AK.NSFontAttributeName: AK.NSFont.systemFontOfSize_weight_(fsize, fw)})
                        item.setAttributedTitle_(astr)
                    except Exception:
                        pass
                if hasattr(item, 'setState_'):
                    matched = cur_label in (title, en, zh)
                    item.setState_(on_val if matched else off_val)
                menu.addItem_(item)
        return menu

    @objc.python_method
    def _cancel_hover_menu(self):
        self._hover_menu_token += 1

    @objc.python_method
    def _close_glass_menu(self, animate=True):
        self._glass_menu_token += 1
        token = self._glass_menu_token
        if self._glass_menu_timer is not None:
            try:
                self._glass_menu_timer.invalidate()
            except Exception:
                pass
            self._glass_menu_timer = None
        if self._glass_menu_monitor is not None:
            try:
                AK.NSEvent.removeMonitor_(self._glass_menu_monitor)
            except Exception:
                pass
            self._glass_menu_monitor = None
        menu_view = self._glass_menu_panel
        anchor = self._glass_menu_anchor
        self._glass_menu_panel = None
        self._glass_menu_kind = None
        self._glass_menu_anchor = None
        self._menu_open = False
        self._menu_closed_at = time.monotonic()
        if anchor is not None:
            anchor._hovered = False
            if hasattr(anchor, 'setNeedsDisplay_'):
                anchor.setNeedsDisplay_(True)
        if menu_view is None:
            return
        if not animate or not hasattr(menu_view, 'setAlphaValue_'):
            if hasattr(menu_view, 'removeFromSuperview'):
                menu_view.removeFromSuperview()
            return
        def _run(use_anim):
            native_motion.anim(menu_view, use_anim).setAlphaValue_(0.0)
        def _done():
            if hasattr(menu_view, 'removeFromSuperview'):
                menu_view.removeFromSuperview()
        native_motion.animate(0.12, _run, _done, allow_animate=True)

    @objc.python_method
    def _show_glass_menu(self, menu_kind, anchor, from_hover=False):
        host = self.host_view
        parent_win = anchor.window() if (anchor is not None and hasattr(anchor, 'window')) else None
        if (host is None or parent_win is None
                or not hasattr(host, 'addSubview_')
                or not hasattr(anchor, 'convertRect_toView_')):
            return False
        if self._glass_menu_panel is not None:
            self._close_glass_menu(animate=False)

        palette = self._palette or _make_palette()
        entries = []
        if menu_kind == 'insert':
            order = ('table', 'image', 'rule', '|', 'codeblock', 'diagram', 'formula', '|', 'note')
            by_key = {e[0]: (idx, e) for idx, e in enumerate(_INSERT_MENU_ITEMS)}
            for tok in order:
                if tok == '|':
                    entries.append(None)
                else:
                    idx, (key, syms, en, zh) = by_key[tok]
                    entries.append(('insert', idx, self.translate(en, zh), _make_symbol_image(syms, '', point_size=12.5), False, True, 12.5, 0.0))
            panel_w = 166.0
            text_x = 30.0
        elif menu_kind == 'style':
            cur_label = (self._style_label or '').strip()
            sizes = {'p': (12.5, 0.0), 'h1': (15.5, 0.23), 'h2': (14.0, 0.23), 'h3': (13.0, 0.23),
                     'h4': (12.5, 0.23), 'h5': (12.0, 0.23), 'h6': (11.5, 0.23)}
            check_img = _make_symbol_image(('checkmark',), '', point_size=11.0)
            for idx, (key, en, zh) in enumerate(_STYLE_MENU_ITEMS):
                title = self.translate(en, zh)
                checked = cur_label in (title, en, zh)
                fs, fw = sizes.get(key, (12.5, 0.0))
                entries.append(('style', idx, title, check_img if checked else None, checked, True, fs, fw))
            panel_w = 148.0
            text_x = 28.0
        elif menu_kind == 'overflow':
            if not self._overflow_kinds:
                return False
            for kind in self._overflow_kinds:
                _k, syms, _is_m, _modes, en, zh = _SPEC_BY_KIND[kind]
                title = self._titles.get(kind) or self.translate(en, zh)
                entries.append(('overflow', KIND_LIST.index(kind), title,
                                _make_symbol_image(syms, '', point_size=12.5), kind in self._active,
                                kind not in self._disabled, 12.5, 0.0))
            panel_w = 188.0
            text_x = 30.0
        else:
            return False

        row_h, sep_h, pad_y, pad_x = 28.0, 9.0, 6.0, 6.0
        panel_h = pad_y * 2.0 + sum(sep_h if e is None else row_h for e in entries)

        btn_in_host = anchor.convertRect_toView_(anchor.bounds(), host)
        bar_ref = self.bar_view if self.bar_view is not None else anchor
        bar_in_host = bar_ref.convertRect_toView_(bar_ref.bounds(), host)
        host_b = host.bounds()
        host_w = max(0.0, float(host_b.size.width))
        panel_w = _glass_menu_width(entries, panel_w, text_x, host_w)
        px = max(8.0, min(float(btn_in_host.origin.x), host_w - panel_w - 8.0))
        end_py = max(8.0, float(bar_in_host.origin.y) - 6.0 - panel_h)
        start_py = end_py + 4.0

        menu_view = _GlassMenuContainerView.alloc().initWithFrame_(NSMakeRect(px, start_py, panel_w, panel_h))
        menu_view._glass_view = None
        if hasattr(menu_view, 'setWantsLayer_'):
            menu_view.setWantsLayer_(True)
        if hasattr(menu_view, 'layer'):
            layer = menu_view.layer()
            if layer is not None:
                if hasattr(layer, 'setShadowOpacity_'):
                    layer.setShadowOpacity_(0.10)
                if hasattr(layer, 'setShadowRadius_'):
                    layer.setShadowRadius_(16.0)
                make_size = getattr(Foundation, 'NSMakeSize', None)
                if callable(make_size) and hasattr(layer, 'setShadowOffset_'):
                    layer.setShadowOffset_(make_size(0.0, -4.0))
        if hasattr(menu_view, 'setAlphaValue_'):
            menu_view.setAlphaValue_(0.0)

        glass, g_content, is_nat = native_glass.make_liquid_glass_view(
            NSMakeRect(0.0, 0.0, panel_w, panel_h),
            corner_radius=14.0,
            light_tint_alpha=0.72,
            dark_tint_alpha=0.64,
        )
        holder = _GlassMenuContentView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, panel_w, panel_h))
        y = pad_y
        for entry in entries:
            if entry is None:
                sep = _GlassMenuSeparator.alloc().initWithFrame_(NSMakeRect(12.0, y + 4.0, panel_w - 24.0, 0.5))
                sep._fill = palette['line']
                holder.addSubview_(sep)
                y += sep_h
                continue
            ekind, tag, title, sym, checked, enabled, fs, fw = entry
            row = _GlassMenuRow.alloc().initWithFrame_(NSMakeRect(pad_x, y, panel_w - 2.0 * pad_x, row_h))
            row.setBordered_(False)
            row.setTitle_(title)
            row.setEnabled_(enabled)
            row.setTarget_(self)
            row.setTag_(tag)
            if ekind == 'insert':
                row.setAction_('performGlassInsertRow:')
            elif ekind == 'style':
                row.setAction_('performGlassStyleRow:')
            else:
                row.setAction_('performGlassOverflowRow:')
            row._palette = palette
            row._symbol = sym
            row._checked = checked
            row._text_x = text_x
            row._font_size = fs
            row._font_weight = fw
            row._hovered = False
            holder.addSubview_(row)
            y += row_h

        if glass is not None and g_content is not None:
            if not is_nat:
                full = AK.NSViewWidthSizable | AK.NSViewHeightSizable
                pill_border = _set(_PillBorderView.alloc().initWithFrame_(glass.bounds()),
                                   setAutoresizingMask_=full)
                pill_border._palette = palette
                g_content.addSubview_(pill_border)
            g_content.addSubview_(holder)
            menu_view.addSubview_(glass)
            menu_view._glass_view = glass
        else:
            menu_view.addSubview_(holder)

        host.addSubview_(menu_view)
        self._glass_menu_panel = menu_view
        self._glass_menu_kind = menu_kind
        self._glass_menu_anchor = anchor
        self._glass_menu_from_hover = bool(from_hover)
        self._menu_open = True
        self._glass_menu_token += 1
        token = self._glass_menu_token

        end_frame = NSMakeRect(px, end_py, panel_w, panel_h)
        def _run_in(use_anim):
            if hasattr(menu_view, 'setAlphaValue_'):
                native_motion.anim(menu_view, use_anim).setAlphaValue_(1.0)
            native_motion.anim(menu_view, use_anim).setFrame_(end_frame)
        def _done_in():
            if hasattr(menu_view, 'setAlphaValue_'):
                menu_view.setAlphaValue_(1.0)
            menu_view.setFrame_(end_frame)
        native_motion.animate(0.15, _run_in, _done_in, allow_animate=True)

        # Monitor clicks outside & Escape key
        if hasattr(AK, 'NSEvent') and hasattr(AK.NSEvent, 'addLocalMonitorForEventsMatchingMask_handler_'):
            mask = (getattr(AK, 'NSEventMaskLeftMouseDown', 1 << 1)
                    | getattr(AK, 'NSEventMaskRightMouseDown', 1 << 3)
                    | getattr(AK, 'NSEventMaskKeyDown', 1 << 10))
            def _on_ev(ev):
                if self._glass_menu_token != token or self._glass_menu_panel is None:
                    return ev
                try:
                    etype = int(ev.type())
                    if etype == getattr(AK, 'NSEventTypeKeyDown', 10):
                        if int(ev.keyCode()) == 53:  # Escape
                            self._close_glass_menu(animate=True)
                            return None
                        return ev
                    if ev.window() is parent_win and hasattr(menu_view, 'convertPoint_fromView_'):
                        pt = menu_view.convertPoint_fromView_(ev.locationInWindow(), None)
                        if 0.0 <= float(pt.x) <= panel_w and 0.0 <= float(pt.y) <= panel_h:
                            return ev
                    self._close_glass_menu(animate=True)
                except Exception:
                    pass
                return ev
            self._glass_menu_monitor = AK.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, _on_ev)

        # Hover auto-close when mouse leaves trigger button + corridor + menu panel
        if (from_hover and hasattr(Foundation, 'NSTimer') and hasattr(AK, 'NSEvent')
                and hasattr(parent_win, 'convertRectToScreen_')):
            btn_scr = parent_win.convertRectToScreen_(anchor.convertRect_toView_(anchor.bounds(), None))
            menu_scr = parent_win.convertRectToScreen_(host.convertRect_toView_(end_frame, None))
            bx, by = float(btn_scr.origin.x), float(btn_scr.origin.y)
            bw, bh = float(btn_scr.size.width), float(btn_scr.size.height)
            mx0, my0 = float(menu_scr.origin.x), float(menu_scr.origin.y)
            mw, mh = float(menu_scr.size.width), float(menu_scr.size.height)
            outside_ticks = [0]
            def _check(_t):
                if self._glass_menu_token != token or self._glass_menu_panel is None:
                    _t.invalidate()
                    return
                try:
                    pt = AK.NSEvent.mouseLocation()
                    mx, my = float(pt.x), float(pt.y)
                    in_btn = (bx - 12.0 <= mx <= bx + bw + 12.0 and by - 14.0 <= my <= by + bh + 8.0)
                    in_menu = (mx0 - 10.0 <= mx <= mx0 + mw + 10.0 and my0 - 10.0 <= my <= my0 + mh + 14.0)
                    if in_btn or in_menu:
                        outside_ticks[0] = 0
                    else:
                        outside_ticks[0] += 1
                        if outside_ticks[0] >= 2:
                            _t.invalidate()
                            self._close_glass_menu(animate=True)
                except Exception:
                    _t.invalidate()
            self._glass_menu_timer = Foundation.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.08, True, _check)
        return True

    def performGlassInsertRow_(self, sender):
        self._close_glass_menu(animate=False)
        self.performInsertMenuItem_(sender)

    def performGlassStyleRow_(self, sender):
        self._close_glass_menu(animate=False)
        self.performStyleMenuItem_(sender)

    def performGlassOverflowRow_(self, sender):
        self._close_glass_menu(animate=False)
        self.performOverflowItem_(sender)

    @objc.python_method
    def _schedule_hover_menu(self, btn):
        if not self._can_dispatch() or btn is None or not btn.isEnabled():
            return
        if self._glass_menu_panel is not None:
            if getattr(btn, '_kind', None) == self._glass_menu_kind:
                return
            self._close_glass_menu(animate=False)
            self._menu_closed_at = 0.0
        elif self._menu_open:
            return
        if (time.monotonic() - self._menu_closed_at) < 0.25:
            return
        win = btn.window() if hasattr(btn, 'window') else None
        if win is not None and hasattr(win, 'isKeyWindow') and not win.isKeyWindow():
            return
        self._hover_menu_token += 1
        token = self._hover_menu_token
        timer_cls = getattr(Foundation, 'NSTimer', None)
        if timer_cls is not None and hasattr(timer_cls, 'scheduledTimerWithTimeInterval_repeats_block_'):
            def _fire(_timer):
                self._open_hover_menu(btn, token)
            timer_cls.scheduledTimerWithTimeInterval_repeats_block_(0.16, False, _fire)

    @objc.python_method
    def _open_hover_menu(self, btn, token):
        if (self._hover_menu_token != token or self._menu_open
                or not self._can_dispatch() or not getattr(btn, '_hovered', False)
                or not btn.isEnabled()):
            return
        self._opening_from_hover = True
        try:
            if getattr(btn, '_kind', None) == 'overflow':
                self.performOverflowMenu_(btn)
            else:
                self.performFormatAction_(btn)
        finally:
            self._opening_from_hover = False

    @objc.python_method
    def _popup_menu(self, menu, location, anchor):
        from_hover = bool(getattr(self, '_opening_from_hover', False))
        timer = None
        if from_hover and anchor is not None and hasattr(AK, 'NSEvent'):
            win = anchor.window() if hasattr(anchor, 'window') else None
            timer_cls = getattr(Foundation, 'NSTimer', None)
            rl_cls = getattr(Foundation, 'NSRunLoop', None)
            if (win is not None and hasattr(win, 'convertRectToScreen_')
                    and hasattr(anchor, 'convertRect_toView_')
                    and timer_cls is not None and hasattr(timer_cls, 'timerWithTimeInterval_repeats_block_')
                    and rl_cls is not None and hasattr(rl_cls, 'currentRunLoop')):
                try:
                    btn_screen = win.convertRectToScreen_(anchor.convertRect_toView_(anchor.bounds(), None))
                    bx, by = float(btn_screen.origin.x), float(btn_screen.origin.y)
                    bw, bh = float(btn_screen.size.width), float(btn_screen.size.height)
                    msz = menu.size() if hasattr(menu, 'size') else None
                    mw = max(float(msz.width), 150.0) if msz is not None else 180.0
                    mh = max(float(msz.height), 120.0) if msz is not None else 220.0
                    # Predicted menu box sits below button in screen coordinates (y increases upward).
                    pred_x0, pred_x1 = bx - 20.0, bx + mw + 20.0
                    pred_y0, pred_y1 = by - 10.0 - mh - 20.0, by + 10.0
                    outside_ticks = [0]

                    def _check_leave(_t):
                        try:
                            pt = AK.NSEvent.mouseLocation()
                            px, py = float(pt.x), float(pt.y)
                            inside = (bx - 14.0 <= px <= bx + bw + 14.0 and by - 16.0 <= py <= by + bh + 10.0)
                            if not inside:
                                app_inst = getattr(AK, 'NSApp', None)
                                wins = app_inst.windows() if (app_inst is not None and hasattr(app_inst, 'windows')) else ()
                                for w in wins or ():
                                    try:
                                        if w.isVisible() and int(w.level()) >= 100:
                                            wf = w.frame()
                                            wx, wy = float(wf.origin.x), float(wf.origin.y)
                                            ww, wh = float(wf.size.width), float(wf.size.height)
                                            if wx - 20.0 <= px <= wx + ww + 20.0 and wy - 20.0 <= py <= wy + wh + 20.0:
                                                inside = True
                                                break
                                    except Exception:
                                        continue
                            if not inside and (pred_x0 <= px <= pred_x1 and pred_y0 <= py <= pred_y1):
                                inside = True
                            if inside:
                                outside_ticks[0] = 0
                            else:
                                outside_ticks[0] += 1
                                if outside_ticks[0] >= 2:
                                    _t.invalidate()
                                    if hasattr(menu, 'cancelTracking'):
                                        menu.cancelTracking()
                        except Exception:
                            _t.invalidate()

                    timer = timer_cls.timerWithTimeInterval_repeats_block_(0.08, True, _check_leave)
                    rl_cls.currentRunLoop().addTimer_forMode_(
                        timer, getattr(AK, 'NSRunLoopCommonModes', 'kCFRunLoopCommonModes'))
                except Exception:
                    timer = None

        self._menu_open = True
        try:
            menu.popUpMenuPositioningItem_atLocation_inView_(None, location, anchor)
        finally:
            if timer is not None:
                try:
                    timer.invalidate()
                except Exception:
                    pass
            self._menu_open = False
            self._menu_closed_at = time.monotonic()
            if anchor is not None:
                anchor._hovered = False
                if hasattr(anchor, 'setNeedsDisplay_'):
                    anchor.setNeedsDisplay_(True)

    @objc.python_method
    def _sync_link_apply_enabled(self):
        btn = self._link_popover_apply
        field = self._link_popover_field
        if btn is None:
            return
        text = str(field.stringValue() or '') if (field is not None and hasattr(field, 'stringValue')) else ''
        enabled = bool(text.strip()) or bool(self._link_popover_existing)
        if hasattr(btn, 'setEnabled_'):
            btn.setEnabled_(enabled)
        if hasattr(btn, 'setNeedsDisplay_'):
            btn.setNeedsDisplay_(True)

    @objc.python_method
    def _link_popover_frame(self, panel_w, panel_h):
        host = self.host_view
        bar_ref = self.bar_view
        host_b = host.bounds() if host is not None else NSMakeRect(0.0, 0.0, 800.0, 600.0)
        host_w = max(0.0, float(host_b.size.width))
        if bar_ref is not None and host is not None and hasattr(bar_ref, 'convertRect_toView_'):
            bar_in_host = bar_ref.convertRect_toView_(bar_ref.bounds(), host)
        else:
            bar_in_host = NSMakeRect(0.0, 500.0, host_w, BAR_HEIGHT)
        center_x = float(bar_in_host.origin.x) + float(bar_in_host.size.width) / 2.0
        link_btn = self.buttons.get('link')
        if (link_btn is not None and host is not None
                and not (hasattr(link_btn, 'isHidden') and link_btn.isHidden())
                and 'link' not in self._overflow_kinds
                and hasattr(link_btn, 'convertRect_toView_')):
            btn_in_host = link_btn.convertRect_toView_(link_btn.bounds(), host)
            center_x = float(btn_in_host.origin.x) + float(btn_in_host.size.width) / 2.0
        px = round(max(8.0, min(center_x - panel_w / 2.0, host_w - panel_w - 8.0)), 1)
        py = round(max(8.0, float(bar_in_host.origin.y) - 8.0 - panel_h), 1)
        return NSMakeRect(px, py, panel_w, panel_h)

    @objc.python_method
    def _close_link_popover(self, animate=True, notify_web=False, restore_focus=True):
        self._link_popover_token += 1
        if self._link_popover_monitor is not None:
            try:
                AK.NSEvent.removeMonitor_(self._link_popover_monitor)
            except Exception:
                pass
            self._link_popover_monitor = None
        panel = self._link_popover_panel
        field = self._link_popover_field
        delegate = self._link_popover_delegate
        apply_btn = self._link_popover_apply
        remove_btn = self._link_popover_remove
        self._link_popover_panel = None
        self._link_popover_field = None
        self._link_popover_well = None
        self._link_popover_apply = None
        self._link_popover_remove = None
        self._link_popover_delegate = None
        self._link_popover_existing = False
        self._link_popover_open_token = None
        if field is not None and hasattr(field, 'setDelegate_'):
            field.setDelegate_(None)
        if delegate is not None:
            delegate._controller = None
        if apply_btn is not None and hasattr(apply_btn, 'setTarget_'):
            apply_btn.setTarget_(None)
        if remove_btn is not None and hasattr(remove_btn, 'setTarget_'):
            remove_btn.setTarget_(None)
        if notify_web and getattr(self.browser, 'webview', None) is not None:
            self.browser.webview.evaluateJavaScript_completionHandler_(
                _build_link_cancel_js(restore_focus=restore_focus), None)
        if panel is None:
            return
        if not animate or not hasattr(panel, 'setAlphaValue_'):
            if hasattr(panel, 'removeFromSuperview'):
                panel.removeFromSuperview()
            return
        def _run(use_anim):
            native_motion.anim(panel, use_anim).setAlphaValue_(0.0)
        def _done():
            if hasattr(panel, 'removeFromSuperview'):
                panel.removeFromSuperview()
        native_motion.animate(0.12, _run, _done, allow_animate=True)

    @objc.python_method
    def _show_link_popover(self, href='', existing=False, open_token=None):
        host = self.host_view
        if host is None or not hasattr(host, 'addSubview_'):
            return False
        if self._glass_menu_panel is not None:
            self._close_glass_menu(animate=False)
        if self._link_popover_panel is not None:
            self._close_link_popover(animate=False, notify_web=False)
        palette = self._palette or _make_palette()
        host_b = host.bounds()
        host_w = max(0.0, float(host_b.size.width))
        panel_h = 40.0
        base_w = 396.0 if existing else 340.0
        panel_w = min(base_w, max(220.0, host_w - 16.0))
        end_frame = self._link_popover_frame(panel_w, panel_h)
        start_frame = NSMakeRect(end_frame.origin.x, end_frame.origin.y + 4.0, panel_w, panel_h)

        panel = _LinkPopoverContainerView.alloc().initWithFrame_(start_frame)
        if hasattr(panel, 'setWantsLayer_'):
            panel.setWantsLayer_(True)
        if hasattr(panel, 'layer'):
            layer = panel.layer()
            if layer is not None:
                if hasattr(layer, 'setShadowOpacity_'):
                    layer.setShadowOpacity_(0.10)
                if hasattr(layer, 'setShadowRadius_'):
                    layer.setShadowRadius_(16.0)
                make_size = getattr(Foundation, 'NSMakeSize', None)
                if callable(make_size) and hasattr(layer, 'setShadowOffset_'):
                    layer.setShadowOffset_(make_size(0.0, -4.0))
        if hasattr(panel, 'setAlphaValue_'):
            panel.setAlphaValue_(0.0)

        glass, g_content, is_nat = native_glass.make_liquid_glass_view(
            NSMakeRect(0.0, 0.0, panel_w, panel_h),
            corner_radius=14.0,
            light_tint_alpha=0.72,
            dark_tint_alpha=0.64,
        )
        holder = AK.NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, panel_w, panel_h))

        pad_x, btn_y, btn_h, gap = 6.0, 6.0, 28.0, 6.0
        apply_title = self.translate('Apply', '应用')
        apply_w = max(58.0, round(_estimate_text_width(apply_title, 12.0) + 24.0, 1))
        right_edge = panel_w - pad_x
        remove_btn = None
        if existing:
            remove_title = self.translate('Remove', '移除')
            remove_w = max(64.0, round(_estimate_text_width(remove_title, 12.0) + 20.0, 1))
            rx = right_edge - remove_w
            remove_btn = _LinkPillButton.alloc().initWithFrame_(NSMakeRect(rx, btn_y, remove_w, btn_h))
            _set(remove_btn, setBordered_=False, setTitle_=remove_title,
                 setTarget_=self, setAction_='performLinkRemove_',
                 setAccessibilityLabel_=remove_title)
            remove_btn._role = 'remove'
            remove_btn._palette = palette
            remove_btn._hovered = False
            holder.addSubview_(remove_btn)
            right_edge = rx - gap

        ax = right_edge - apply_w
        apply_btn = _LinkPillButton.alloc().initWithFrame_(NSMakeRect(ax, btn_y, apply_w, btn_h))
        _set(apply_btn, setBordered_=False, setTitle_=apply_title,
             setTarget_=self, setAction_='performLinkApply_',
             setAccessibilityLabel_=apply_title)
        apply_btn._role = 'apply'
        apply_btn._palette = palette
        apply_btn._hovered = False
        holder.addSubview_(apply_btn)

        well_w = max(80.0, ax - gap - pad_x)
        well = _LinkInputWellView.alloc().initWithFrame_(NSMakeRect(pad_x, btn_y, well_w, btn_h))
        well._palette = palette
        well._focused = True
        well._symbol = _make_symbol_image(('link',), '', point_size=12.0)

        field = None
        delegate = None
        if hasattr(AK, 'NSTextField'):
            placeholder = self.translate('Paste or enter a link', '粘贴或输入链接')
            field = AK.NSTextField.alloc().initWithFrame_(NSMakeRect(26.0, 5.0, max(20.0, well_w - 34.0), 18.0))
            _set(
                field,
                setBordered_=False,
                setBezeled_=False,
                setDrawsBackground_=False,
                setPlaceholderString_=placeholder,
                setStringValue_=str(href or ''),
                setFont_=AK.NSFont.systemFontOfSize_weight_(12.5, getattr(AK, 'NSFontWeightRegular', 0.0)),
                setTextColor_=palette['ink'],
                setUsesSingleLineMode_=True,
                setFocusRingType_=getattr(AK, 'NSFocusRingTypeNone', 1),
                setAccessibilityLabel_=placeholder,
            )
            delegate = _LinkFieldDelegate.alloc().init().configure(self)
            if hasattr(field, 'setDelegate_'):
                field.setDelegate_(delegate)
            well.addSubview_(field)
        holder.addSubview_(well)

        if glass is not None and g_content is not None:
            if not is_nat:
                full = AK.NSViewWidthSizable | AK.NSViewHeightSizable
                pill_border = _set(_PillBorderView.alloc().initWithFrame_(glass.bounds()),
                                   setAutoresizingMask_=full)
                pill_border._palette = palette
                g_content.addSubview_(pill_border)
            g_content.addSubview_(holder)
            panel.addSubview_(glass)
        else:
            panel.addSubview_(holder)

        host.addSubview_(panel)
        self._link_popover_panel = panel
        self._link_popover_field = field
        self._link_popover_well = well
        self._link_popover_apply = apply_btn
        self._link_popover_remove = remove_btn
        self._link_popover_delegate = delegate
        self._link_popover_existing = bool(existing)
        self._link_popover_open_token = open_token
        self._link_popover_token += 1
        token = self._link_popover_token
        self._sync_link_apply_enabled()

        def _run_in(use_anim):
            if hasattr(panel, 'setAlphaValue_'):
                native_motion.anim(panel, use_anim).setAlphaValue_(1.0)
            native_motion.anim(panel, use_anim).setFrame_(end_frame)
        def _done_in():
            if hasattr(panel, 'setAlphaValue_'):
                panel.setAlphaValue_(1.0)
            panel.setFrame_(end_frame)
        native_motion.animate(0.16, _run_in, _done_in, allow_animate=True)

        parent_win = host.window() if hasattr(host, 'window') else None
        if field is not None and parent_win is not None and hasattr(parent_win, 'makeFirstResponder_'):
            parent_win.makeFirstResponder_(field)
            if href and hasattr(field, 'selectText_'):
                field.selectText_(None)

        if hasattr(AK, 'NSEvent') and hasattr(AK.NSEvent, 'addLocalMonitorForEventsMatchingMask_handler_'):
            mask = (getattr(AK, 'NSEventMaskLeftMouseDown', 1 << 1)
                    | getattr(AK, 'NSEventMaskRightMouseDown', 1 << 3)
                    | getattr(AK, 'NSEventMaskKeyDown', 1 << 10))
            def _on_ev(ev):
                if self._link_popover_token != token or self._link_popover_panel is None:
                    return ev
                try:
                    etype = int(ev.type())
                    if etype == getattr(AK, 'NSEventTypeKeyDown', 10):
                        if int(ev.keyCode()) == 53:
                            self._close_link_popover(animate=True, notify_web=True, restore_focus=True)
                            return None
                        return ev
                    if ev.window() is parent_win and hasattr(panel, 'convertPoint_fromView_'):
                        pt = panel.convertPoint_fromView_(ev.locationInWindow(), None)
                        if 0.0 <= float(pt.x) <= panel_w and 0.0 <= float(pt.y) <= panel_h:
                            return ev
                        link_btn = self.buttons.get('link')
                        if link_btn is not None and hasattr(link_btn, 'convertPoint_fromView_'):
                            lb = link_btn.bounds()
                            lpt = link_btn.convertPoint_fromView_(ev.locationInWindow(), None)
                            if 0.0 <= float(lpt.x) <= float(lb.size.width) and 0.0 <= float(lpt.y) <= float(lb.size.height):
                                return ev
                    self._close_link_popover(animate=True, notify_web=True, restore_focus=False)
                except Exception:
                    pass
                return ev
            self._link_popover_monitor = AK.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, _on_ev)
        return True

    def performLinkApply_(self, sender):
        if not self._can_dispatch():
            return
        field = self._link_popover_field
        href = str(field.stringValue() or '') if (field is not None and hasattr(field, 'stringValue')) else ''
        if not href.strip() and not self._link_popover_existing:
            return
        self._close_link_popover(animate=True, notify_web=False)
        self.browser.webview.evaluateJavaScript_completionHandler_(_build_link_apply_js(href), None)

    def performLinkRemove_(self, sender):
        if not self._can_dispatch():
            return
        self._close_link_popover(animate=True, notify_web=False)
        self.browser.webview.evaluateJavaScript_completionHandler_(_build_link_remove_js(), None)

    def performFormatAction_(self, sender):
        self._cancel_hover_menu()
        if self._syncing or not self._can_dispatch():
            return
        tag = int(sender.tag()) if hasattr(sender, 'tag') else -1
        if not (0 <= tag < len(KIND_LIST)):
            return
        kind = KIND_LIST[tag]
        if not self._visible_in_current_mode(kind) or kind in self._disabled:
            return
        if kind == 'link' and self._link_popover_panel is not None:
            self._close_link_popover(animate=True, notify_web=True, restore_focus=True)
            return
        if self._link_popover_panel is not None:
            self._close_link_popover(animate=False, notify_web=True, restore_focus=False)
        anchor_x = self._anchor_x_for_button(sender)
        if callable(self._on_action):
            self._on_action(kind, anchor_x)
        elif kind in ('insert', 'style') and hasattr(AK, 'NSMenu') and hasattr(AK, 'NSMenuItem'):
            if self._show_glass_menu(kind, sender, from_hover=bool(self._opening_from_hover)):
                return
            menu = self._build_native_submenu(kind)
            self._popup_menu(menu, _popup_anchor_point(sender), sender)
        else:
            self.browser.webview.evaluateJavaScript_completionHandler_(_build_action_js(kind, anchor_x), None)

    def performInsertMenuItem_(self, sender):
        if self._syncing or not self._can_dispatch():
            return
        idx = int(sender.tag()) if hasattr(sender, 'tag') else -1
        if not (0 <= idx < len(_INSERT_MENU_ITEMS)):
            return
        key = _INSERT_MENU_ITEMS[idx][0]
        self.browser.webview.evaluateJavaScript_completionHandler_(_build_menu_pick_js('insert', key), None)

    def performStyleMenuItem_(self, sender):
        if self._syncing or not self._can_dispatch():
            return
        idx = int(sender.tag()) if hasattr(sender, 'tag') else -1
        if not (0 <= idx < len(_STYLE_MENU_ITEMS)):
            return
        key = _STYLE_MENU_ITEMS[idx][0]
        self.browser.webview.evaluateJavaScript_completionHandler_(_build_menu_pick_js('style', key), None)

    def performOverflowMenu_(self, sender):
        self._cancel_hover_menu()
        if self._syncing or not self._can_dispatch() or not self._overflow_kinds:
            return
        anchor = self.overflow_button if self.overflow_button is not None else sender
        if self._show_glass_menu('overflow', anchor, from_hover=bool(self._opening_from_hover)):
            return
        menu = AK.NSMenu.alloc().initWithTitle_('')
        if hasattr(menu, 'setAutoenablesItems_'):
            menu.setAutoenablesItems_(False)
        on_val = getattr(AK, 'NSControlStateValueOn', 1)
        off_val = getattr(AK, 'NSControlStateValueOff', 0)
        for kind in self._overflow_kinds:
            _k, symbols, _is_menu, _modes, en, zh = _SPEC_BY_KIND[kind]
            title = self._titles.get(kind) or self.translate(en, zh)
            item = AK.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                title, 'performOverflowItem:', '')
            item.setTarget_(self)
            item.setTag_(KIND_LIST.index(kind))
            item.setEnabled_(kind not in self._disabled)
            if hasattr(item, 'setState_'):
                item.setState_(on_val if kind in self._active else off_val)
            img = _make_symbol_image(symbols, title, point_size=13.0)
            if img is not None and hasattr(item, 'setImage_'):
                item.setImage_(img)
            if kind in ('insert', 'style') and not callable(self._on_action) and hasattr(item, 'setSubmenu_'):
                item.setSubmenu_(self._build_native_submenu(kind))
            menu.addItem_(item)
        anchor = self.overflow_button if self.overflow_button is not None else sender
        self._popup_menu(menu, _popup_anchor_point(anchor), anchor)

    def performOverflowItem_(self, sender):
        if self._syncing or not self._can_dispatch():
            return
        tag = int(sender.tag()) if hasattr(sender, 'tag') else -1
        if not (0 <= tag < len(KIND_LIST)):
            return
        kind = KIND_LIST[tag]
        if not self._visible_in_current_mode(kind) or kind in self._disabled:
            return
        anchor = self.overflow_button if self.overflow_button is not None else self.bar_view
        anchor_x = self._anchor_x_for_button(anchor) if anchor is not None else 12.0
        if callable(self._on_action):
            self._on_action(kind, anchor_x)
        else:
            self.browser.webview.evaluateJavaScript_completionHandler_(_build_action_js(kind, anchor_x), None)

    def performModeChange_(self, sender):
        if self._syncing or not self._can_dispatch():
            return
        idx = int(sender.selectedSegment()) if hasattr(sender, 'selectedSegment') else -1
        if idx not in (0, 1):
            return
        mode = 'source' if idx == 1 else 'edit'
        if callable(self._on_mode):
            self._on_mode(mode)
        else:
            self.browser.webview.evaluateJavaScript_completionHandler_(_build_mode_js(mode), None)

    def performDone_(self, sender):
        if self._syncing or not self._can_dispatch(allow_readonly=True):
            return
        if callable(self._on_done):
            self._on_done()
        else:
            self.browser.webview.evaluateJavaScript_completionHandler_(_build_done_js(), None)

    @objc.python_method
    def _teardown(self, ns_window, webview, *, host=None, bar=None, buttons=None,
                  mode_ctrl=None, done_btn=None, outline=None, old_content=None,
                  old_superview=None, old_frame=None, old_mask=None):
        self._cancel_hover_menu()
        self._close_glass_menu(animate=False)
        self._close_link_popover(animate=False, notify_web=False)
        self.installed = False
        self._visible = False
        for btn in (buttons or {}).values():
            _set(btn, setTarget_=None)
        if mode_ctrl is not None:
            _set(mode_ctrl, setTarget_=None)
        if done_btn is not None:
            _set(done_btn, setTarget_=None)
        if getattr(self, 'overflow_button', None) is not None:
            _set(self.overflow_button, setTarget_=None)
        if bar is not None:
            bar._controller = None
            if bar.superview() is not None:
                bar.removeFromSuperview()
        if host is not None:
            host._controller = None
        child = getattr(self, 'content_child', None)
        if child is None and outline is not None and getattr(outline, 'split_view', None) is not None:
            child = outline.split_view
        if child is not None and child is not webview and ns_window is not None:
            if child.superview() is host:
                child.removeFromSuperview()
            if host is not None and host.superview() is not None:
                host.removeFromSuperview()
            if old_frame is not None:
                child.setFrame_(old_frame)
            if old_mask is not None and hasattr(child, 'setAutoresizingMask_'):
                child.setAutoresizingMask_(old_mask)
            ns_window.setContentView_(child)
            if hasattr(child, 'adjustSubviews'):
                try:
                    child.adjustSubviews()
                except Exception:
                    pass
        elif webview is not None:
            if outline is not None and getattr(outline, 'installed', False):
                if webview.superview() is host:
                    webview.removeFromSuperview()
                if host is not None and host.superview() is not None:
                    host.removeFromSuperview()
                if old_frame is not None:
                    webview.setFrame_(old_frame)
                if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                    webview.setAutoresizingMask_(old_mask)
                restored = False
                try:
                    restored = bool(outline.set_right_pane_host(webview))
                except Exception:
                    logging.exception('outline right pane host rollback failed; restoring directly')
                    restored = False
                split_view = getattr(outline, 'split_view', None)
                target_superview = split_view if split_view is not None else (
                    old_superview if old_superview is not host else None
                )
                if not restored or (target_superview is not None and webview.superview() is not target_superview):
                    if host is not None and host.superview() is not None:
                        host.removeFromSuperview()
                    if webview.superview() is not None and webview.superview() is not target_superview:
                        webview.removeFromSuperview()
                    if old_frame is not None:
                        webview.setFrame_(old_frame)
                    if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                        webview.setAutoresizingMask_(old_mask)
                    if target_superview is not None and webview.superview() is not target_superview:
                        target_superview.addSubview_(webview)
                    if hasattr(outline, 'content_host'):
                        outline.content_host = webview
                    if split_view is not None and hasattr(split_view, 'adjustSubviews'):
                        try:
                            split_view.adjustSubviews()
                        except Exception:
                            pass
            elif ns_window is not None:
                target = webview if old_content is webview else old_content
                if target is webview:
                    if webview.superview() is not None:
                        webview.removeFromSuperview()
                    if host is not None and host.superview() is not None:
                        host.removeFromSuperview()
                    if old_frame is not None:
                        webview.setFrame_(old_frame)
                    if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                        webview.setAutoresizingMask_(old_mask)
                    ns_window.setContentView_(webview)
                else:
                    if host is not None and webview.superview() is host:
                        webview.removeFromSuperview()
                    if host is not None and host.superview() is not None:
                        host.removeFromSuperview()
                    if old_frame is not None:
                        webview.setFrame_(old_frame)
                    if old_mask is not None and hasattr(webview, 'setAutoresizingMask_'):
                        webview.setAutoresizingMask_(old_mask)
                    if old_superview is not None and old_superview is not host and webview.superview() is not old_superview:
                        old_superview.addSubview_(webview)
                    if old_content is not None:
                        ns_window.setContentView_(old_content)
                    elif host is not None and ns_window.contentView() is host:
                        ns_window.setContentView_(None)
        elif host is not None and host.superview() is not None:
            host.removeFromSuperview()
        self.content_child = None
        self.titlebar_blur = None
        self.titlebar_drag = None
        self.glass_view = None
        self.host_view = self.bar_view = self.tools_container = None
        self.tools_scroll = self.tools_doc = self.overflow_button = None
        self.right_group = self.right_sep = self.mode_control = self.done_button = None
        self.buttons = {}
        self.separators = []
        self._table_sep = None
        self._used_outline = None
        self._clear_refs()

    @objc.python_method
    def uninstall(self):
        if not self.installed:
            return
        ns_window = getattr(self.browser, 'window', None)
        webview = getattr(self.browser, 'webview', None)
        outline = self._used_outline
        old_frame = None
        if self.host_view is not None:
            old_frame = self.host_view.bounds()
        notify = self._notify_web and webview is not None
        target = self.content_child if self.content_child is not None else webview
        self._teardown(
            ns_window, webview,
            host=self.host_view, bar=self.bar_view, buttons=self.buttons,
            mode_ctrl=self.mode_control, done_btn=self.done_button, outline=outline,
            old_content=target, old_frame=old_frame,
        )
        if notify:
            webview.evaluateJavaScript_completionHandler_(_build_deactivate_js(), None)


def install(browser, window=None, *, translate=lambda en, zh: en,
            on_action=None, on_mode=None, on_done=None, notify_web=False):
    """Wrap browser.webview in a right-pane host with the native 42pt formatting row."""
    if browser is None or getattr(browser, 'window', None) is None or getattr(browser, 'webview', None) is None:
        return None
    existing = getattr(window, '_native_format', None) if window is not None else getattr(browser, '_native_format', None)
    if existing is not None:
        if notify_web:
            existing._notify_web = True
            if existing.installed:
                existing.notify_web_ready()
        return existing
    ctrl = MDPreviewFormatController.alloc().init().configure(
        browser, window=window, translate=translate,
        on_action=on_action, on_mode=on_mode, on_done=on_done, notify_web=notify_web)
    if window is not None:
        window._native_format = ctrl
    browser._native_format = ctrl
    if NSThread.isMainThread():
        return ctrl if ctrl.install_into_window() else None
    AppHelper.callAfter(ctrl.install_into_window)
    return ctrl


def sync(target, state):
    """Synchronize formatting visibility, mode, toggle/disabled state, and labels onto a window."""
    ctrl = target if isinstance(target, MDPreviewFormatController) else getattr(target, '_native_format', None)
    return False if ctrl is None else ctrl.sync(state)
