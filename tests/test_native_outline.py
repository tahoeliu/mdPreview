"""Unit tests (mocked AppKit) and silent real-AppKit smoke tests for native_outline."""
import importlib
import json
import sys
import unittest
from types import SimpleNamespace
from unittest import mock


class _Rect:
    def __init__(self, x=0.0, y=0.0, w=0.0, h=0.0):
        self.origin = SimpleNamespace(x=float(x), y=float(y))
        self.size = SimpleNamespace(width=float(w), height=float(h))

    def __eq__(self, other):
        return (
            isinstance(other, _Rect)
            and self.origin.x == other.origin.x
            and self.origin.y == other.origin.y
            and self.size.width == other.size.width
            and self.size.height == other.size.height
        )


class _FakeNSObject:
    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self


class _FakeView(_FakeNSObject):
    def __init__(self):
        self._frame = _Rect(0, 0, 0, 0)
        self._subviews = []
        self._superview = None
        self._hidden = False
        self._autoresizing = 0
        self._a11y = None
        self._window = None
        self._enabled = True
        self.needs_display = False

    def initWithFrame_(self, rect):
        self._frame = rect
        return self

    def frame(self):
        return self._frame

    def setFrame_(self, rect):
        self._frame = rect

    def bounds(self):
        return _Rect(0, 0, self._frame.size.width, self._frame.size.height)

    def addSubview_(self, view):
        if view not in self._subviews:
            self._subviews.append(view)
        view._superview = self

    def removeFromSuperview(self):
        if self._superview is not None and self in self._superview._subviews:
            self._superview._subviews.remove(self)
        self._superview = None

    def superview(self):
        return self._superview

    def subviews(self):
        return list(self._subviews)

    def setHidden_(self, flag):
        self._hidden = bool(flag)

    def isHidden(self):
        return self._hidden

    def setClipsToBounds_(self, flag):
        self._clips_to_bounds = bool(flag)

    def clipsToBounds(self):
        return getattr(self, '_clips_to_bounds', False)

    def setAutoresizingMask_(self, mask):
        self._autoresizing = mask

    def autoresizingMask(self):
        return self._autoresizing

    def setAccessibilityLabel_(self, label):
        self._a11y = label

    def setNeedsDisplay_(self, flag):
        self.needs_display = bool(flag)

    def window(self):
        return self._window

    def setEnabled_(self, flag):
        self._enabled = bool(flag)

    def isEnabled(self):
        return self._enabled

    def acceptsFirstResponder(self):
        return True

    def becomeFirstResponder(self):
        return True


class _FakeSplitView(_FakeView):
    def __init__(self):
        super().__init__()
        self._delegate = None
        self._vertical = False
        self._divider_style = 0
        self._divider_pos = 0.0
        self._collapsed = set()
        self.adjusted = 0

    def setVertical_(self, v):
        self._vertical = bool(v)

    def setDividerStyle_(self, s):
        self._divider_style = s

    def setDelegate_(self, d):
        self._delegate = d

    def dividerThickness(self):
        return 1.0

    def adjustSubviews(self):
        self.adjusted += 1

    def setPosition_ofDividerAtIndex_(self, pos, idx):
        self._divider_pos = float(pos)
        if self._subviews:
            sb = self._subviews[0]
            sb.setFrame_(_Rect(0, 0, pos, self._frame.size.height))

    def isSubviewCollapsed_(self, view):
        return view in self._collapsed


class _FakeScrollView(_FakeView):
    def __init__(self):
        super().__init__()
        self._doc = None

    def setDrawsBackground_(self, v):
        self._draws_bg = v

    def setHasVerticalScroller_(self, v):
        self._vscroll = v

    def setAutohidesScrollers_(self, v):
        self._autohide = v

    def setBorderType_(self, v):
        self._border = v

    def setDocumentView_(self, v):
        self._doc = v


class _FakeTableColumn(_FakeNSObject):
    def initWithIdentifier_(self, ident):
        self.identifier = ident
        self._width = 100.0
        return self

    def setEditable_(self, v):
        self._editable = v

    def setResizingMask_(self, v):
        self._resizing = v

    def setWidth_(self, width):
        self._width = float(width)

    def width(self):
        return self._width


class _FakeButton(_FakeView):
    def __init__(self):
        super().__init__()
        self._title = ''
        self._bordered = True
        self._font = None
        self._alignment = 0
        self._tint = None
        self._target = None
        self._action = None
        self._tooltip = None

    def setBordered_(self, v):
        self._bordered = bool(v)

    def setTitle_(self, t):
        self._title = t

    def title(self):
        return self._title

    def setFont_(self, f):
        self._font = f

    def setAlignment_(self, a):
        self._alignment = a

    def setContentTintColor_(self, c):
        self._tint = c

    def setTarget_(self, t):
        self._target = t

    def setAction_(self, a):
        self._action = a

    def setToolTip_(self, t):
        self._tooltip = t


class _FakeTextField(_FakeView):
    @classmethod
    def labelWithString_(cls, text):
        inst = cls()
        inst._string = text
        return inst

    def setFont_(self, f):
        self._font = f

    def setTextColor_(self, c):
        self._color = c

    def setSelectable_(self, v):
        self._selectable = v

    def setLineBreakMode_(self, m):
        self._break_mode = m

    def setToolTip_(self, t):
        self._tooltip = t


class _FakeCellView(_FakeView):
    def __init__(self):
        super().__init__()
        self._text_field = None

    def setTextField_(self, tf):
        self._text_field = tf

    def textField(self):
        return self._text_field


class _FakeRowView(_FakeView):
    def __init__(self):
        super().__init__()
        self._selected = False

    def setSelected_(self, flag):
        self._selected = bool(flag)


class _FakeOutlineView(_FakeView):
    def __init__(self):
        super().__init__()
        self._columns = []
        self._data_source = None
        self._delegate = None
        self._selected_row = -1
        self._clicked_row = -1
        self.reloaded = 0
        self.scrolled_rows = []
        self.deselected = 0
        self.super_mouse_down = 0
        self.super_key_down = []

    def addTableColumn_(self, c):
        self._columns.append(c)

    def setColumnAutoresizingStyle_(self, style):
        self._column_autoresizing = style

    def sizeLastColumnToFit(self):
        self._columns[-1].setWidth_(self.frame().size.width)

    def setOutlineTableColumn_(self, c):
        self._outline_col = c

    def setHeaderView_(self, v):
        self._header = v

    def setRowHeight_(self, h):
        self._row_height = h

    def setBackgroundColor_(self, c):
        self._bg = c

    def setAllowsEmptySelection_(self, v):
        self._allow_empty = v

    def setAllowsMultipleSelection_(self, v):
        self._allow_multi = v

    def setIntercellSpacing_(self, s):
        self._spacing = s

    def setIndentationPerLevel_(self, v):
        self._indent = v

    def setStyle_(self, s):
        self._style = s

    def setDataSource_(self, ds):
        self._data_source = ds

    def setDelegate_(self, d):
        self._delegate = d

    def setTarget_(self, t):
        self._target = t

    def setAction_(self, a):
        self._action = a

    def reloadData(self):
        self.reloaded += 1

    def selectedRow(self):
        return self._selected_row

    def clickedRow(self):
        return self._clicked_row

    def rowForItem_(self, item):
        if self._data_source is None:
            return -1
        n = self._data_source.outlineView_numberOfChildrenOfItem_(self, None)
        for i in range(n):
            if self._data_source.outlineView_child_ofItem_(self, i, None) is item:
                return i
        return -1

    def selectRowIndexes_byExtendingSelection_(self, index_set, extend):
        self._selected_row = index_set.index

    def scrollRowToVisible_(self, row):
        self.scrolled_rows.append(row)

    def deselectAll_(self, sender):
        self._selected_row = -1
        self.deselected += 1

    def mouseDown_(self, event):
        self.super_mouse_down += 1

    def keyDown_(self, event):
        self.super_key_down.append(event)


class _FakeNSColor:
    dynamic_enabled = True

    def __init__(self, rgba=None, provider=None):
        self.rgba = rgba
        self.provider = provider
        self.filled = 0

    def setFill(self):
        self.filled += 1

    @classmethod
    def clearColor(cls):
        return cls((0, 0, 0, 0))

    @classmethod
    def colorWithSRGBRed_green_blue_alpha_(cls, r, g, b, a):
        return cls((round(r * 255), round(g * 255), round(b * 255), a))

    @classmethod
    def colorWithName_dynamicProvider_(cls, name, provider):
        return cls(provider=provider)


class _FakeWindow:
    def __init__(self, content_view=None, layout_rect=None):
        self._content = content_view
        self._layout_rect = layout_rect or _Rect(0, 0, 960, 640)
        self.first_responder = None

    def contentView(self):
        return self._content

    def setContentView_(self, view):
        self._content = view

    def contentLayoutRect(self):
        return self._layout_rect

    def makeFirstResponder_(self, view):
        if view is not None and hasattr(view, 'acceptsFirstResponder') and not view.acceptsFirstResponder():
            return False
        if view is not None and hasattr(view, 'becomeFirstResponder') and not view.becomeFirstResponder():
            return False
        self.first_responder = view
        return True

    def firstResponder(self):
        return self.first_responder


class _FakeWebView(_FakeView):
    def __init__(self, rect=None):
        super().__init__()
        self._frame = rect or _Rect(0, 0, 960, 640)
        self.evals = []

    def evaluateJavaScript_completionHandler_(self, js, handler):
        self.evals.append((js, handler))


def _load_mocked_module(dynamic_colors=True):
    color_cls = _FakeNSColor if dynamic_colors else type(
        '_StaticColor', (), {
            'clearColor': _FakeNSColor.clearColor,
            'colorWithSRGBRed_green_blue_alpha_': _FakeNSColor.colorWithSRGBRed_green_blue_alpha_,
        }
    )
    rect_fills = []
    bezier_fills = []

    class _FakeBezier:
        @classmethod
        def bezierPathWithRoundedRect_xRadius_yRadius_(cls, rect, rx, ry):
            obj = SimpleNamespace(rect=rect, rx=rx, ry=ry)
            obj.fill = lambda: bezier_fills.append((rect, rx, ry))
            return obj

    thread_state = SimpleNamespace(main=True)
    queued = []

    appkit = SimpleNamespace(
        NSBackgroundStyleNormal=0,
        NSBezierPath=_FakeBezier,
        NSButton=_FakeButton,
        NSColor=color_cls,
        NSFont=SimpleNamespace(systemFontOfSize_weight_=lambda size, weight: (size, weight)),
        NSFontWeightMedium=0.23,
        NSFontWeightSemibold=0.3,
        NSFontWeightRegular=0.0,
        NSLineBreakByTruncatingTail=4,
        NSNoBorder=0,
        NSOutlineView=_FakeOutlineView,
        NSRectFill=lambda rect: rect_fills.append(rect),
        NSScrollView=_FakeScrollView,
        NSSplitView=_FakeSplitView,
        NSSplitViewDividerStyleThin=2,
        NSTableCellView=_FakeCellView,
        NSTableColumn=_FakeTableColumn,
        NSTableColumnAutoresizingMask=1,
        NSTableViewLastColumnOnlyAutoresizingStyle=4,
        NSTableRowView=_FakeRowView,
        NSTextAlignmentLeft=0,
        NSTextField=_FakeTextField,
        NSView=_FakeView,
        NSViewHeightSizable=16,
        NSViewMaxYMargin=32,
        NSViewMinYMargin=8,
        NSViewWidthSizable=2,
    )
    foundation = SimpleNamespace(
        NSIndexSet=SimpleNamespace(indexSetWithIndex_=lambda idx: SimpleNamespace(index=idx)),
        NSInsetRect=lambda r, dx, dy: _Rect(r.origin.x + dx, r.origin.y + dy, r.size.width - 2 * dx, r.size.height - 2 * dy),
        NSMakePoint=lambda x, y: (x, y),
        NSMakeRect=lambda x, y, w, h: _Rect(x, y, w, h),
        NSMakeSize=lambda w, h: (w, h),
        NSObject=_FakeNSObject,
        NSThread=SimpleNamespace(isMainThread=lambda: thread_state.main),
    )
    helper = SimpleNamespace(callAfter=lambda fn, *args: queued.append((fn, args)))
    modules = {
        'AppKit': appkit,
        'Foundation': foundation,
        'PyObjCTools': SimpleNamespace(AppHelper=helper),
        'objc': SimpleNamespace(python_method=lambda fn: fn, super=super),
    }
    pkg = sys.modules.get('mdpreview_core')
    saved_attr = getattr(pkg, 'native_outline', None) if pkg is not None else None
    saved = sys.modules.pop('mdpreview_core.native_outline', None)
    try:
        with mock.patch.dict(sys.modules, modules):
            mod = importlib.import_module('mdpreview_core.native_outline')
    finally:
        sys.modules.pop('mdpreview_core.native_outline', None)
        if saved is not None:
            sys.modules['mdpreview_core.native_outline'] = saved
        pkg_after = sys.modules.get('mdpreview_core')
        if pkg_after is not None:
            if saved_attr is not None:
                pkg_after.native_outline = saved_attr
            elif hasattr(pkg_after, 'native_outline'):
                delattr(pkg_after, 'native_outline')
    return mod, SimpleNamespace(
        thread_state=thread_state, queued=queued, rect_fills=rect_fills, bezier_fills=bezier_fills
    )


class NativeOutlineMockTests(unittest.TestCase):
    def setUp(self):
        self.mod, self.env = _load_mocked_module(dynamic_colors=True)
        self.webview = _FakeWebView(_Rect(0, 0, 960, 640))
        self.ns_window = _FakeWindow(content_view=self.webview)
        self.webview._superview = _FakeView()
        self.webview._superview._subviews.append(self.webview)
        self.browser = SimpleNamespace(window=self.ns_window, webview=self.webview)
        self.window = SimpleNamespace(uid='win-1')

    def test_sanitize_state_and_relative_hierarchy(self):
        self.assertIsNone(self.mod._sanitize_state(None))
        self.assertIsNone(self.mod._sanitize_state(['bad']))
        safe = self.mod._sanitize_state({
            'headings': [
                'invalid',
                {'id': '', 'text': 'empty id', 'level': 1},
                {'id': 'sec-a', 'text': '  Alpha\n  Section  ', 'level': 2},
                {'id': 'sec-b', 'text': 'Beta', 'level': 4},
                {'id': 'sec-c', 'text': None, 'level': 99},
                {'id': 'sec-d', 'text': 'BoolLevel', 'level': True},
            ],
            'activeId': 'sec-b',
            'sidebar': True,
            'unknown': 'discard',
        })
        self.assertEqual(safe['headings'], [
            ('sec-a', 'Alpha Section', 2, 1),
            ('sec-b', 'Beta', 4, 2),
            ('sec-c', '', 6, 3),
            ('sec-d', 'BoolLevel', 1, 0),
        ])
        self.assertEqual(safe['activeId'], 'sec-b')
        self.assertIs(safe['sidebar'], True)
        self.assertNotIn('unknown', safe)

        # Strict bool for sidebar; None clears activeId; H2/H4 alone map to depth 0/1
        safe2 = self.mod._sanitize_state({
            'headings': [{'id': 'h2', 'text': 'Two', 'level': 2}, {'id': 'h4', 'text': 'Four', 'level': 4}],
            'activeId': None,
            'sidebar': 1,
        })
        self.assertEqual(safe2['headings'], [('h2', 'Two', 2, 0), ('h4', 'Four', 4, 1)])
        self.assertIsNone(safe2['activeId'])
        self.assertNotIn('sidebar', safe2)

    def test_palette_dynamic_light_dark_and_static_fallback(self):
        palette = self.mod._make_palette()
        light_ap = SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda names: 'NSAppearanceNameAqua')
        dark_ap = SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda names: 'NSAppearanceNameDarkAqua')
        self.assertEqual(palette['sidebar'].provider(light_ap).rgba, (0xFF, 0xFF, 0xFF, 1.0))
        self.assertEqual(palette['sidebar'].provider(dark_ap).rgba, (0x1E, 0x1E, 0x1F, 1.0))
        self.assertEqual(palette['selection'].provider(light_ap).rgba, (0x19, 0x19, 0x19, 0.045))
        self.assertEqual(palette['selection'].provider(dark_ap).rgba, (0xFF, 0xFF, 0xFF, 0.075))

        static_mod, _ = _load_mocked_module(dynamic_colors=False)
        static_palette = static_mod._make_palette()
        self.assertEqual(static_palette['sidebar'].rgba, (0xFF, 0xFF, 0xFF, 1.0))

    def test_install_wraps_existing_webview_and_is_idempotent(self):
        self.assertIsNone(self.mod.install(None))
        self.assertIsNone(self.mod.install(SimpleNamespace(window=None, webview=self.webview)))

        ctrl = self.mod.install(self.browser, self.window, translate=lambda en, zh: zh)
        self.assertIsNotNone(ctrl)
        self.assertTrue(ctrl.installed)
        self.assertIs(self.window._native_outline, ctrl)
        self.assertIs(self.browser._native_outline, ctrl)
        self.assertIs(self.ns_window.contentView(), ctrl.split_view)
        self.assertEqual(ctrl.split_view.subviews(), [self.webview, ctrl.sidebar])
        self.assertEqual(self.webview.autoresizingMask(), 2 | 16)
        self.assertIsNone(ctrl.header_label)
        if ctrl.section_label is not None:
            self.assertTrue(ctrl.section_label.isHidden())
            ctrl.set_top_panel_height(176.0, animate=False)
            self.assertFalse(ctrl.section_label.isHidden())
            ctrl.set_top_panel_height(0.0, animate=False)
            self.assertTrue(ctrl.section_label.isHidden())
        self.assertEqual(ctrl.outline._a11y, '文档目录')
        self.assertEqual(ctrl.sidebar._a11y, '大纲侧栏')
        self.assertTrue(ctrl.sidebar.isHidden())
        self.assertEqual(ctrl.sidebar_width(), 0.0)

        # Idempotent re-install returns same controller without re-wrapping
        self.assertIs(self.mod.install(self.browser, self.window), ctrl)
        self.assertTrue(ctrl.install_into_window())

    def test_install_fallback_layout_rect_and_failure_restores_webview(self):
        wv = _FakeWebView(_Rect(0, 0, 800, 500))
        win = _FakeWindow(content_view=None, layout_rect=_Rect(0, 0, 800, 500))
        ctrl = self.mod.install(SimpleNamespace(window=win, webview=wv))
        self.assertTrue(ctrl.installed)
        self.assertEqual(ctrl.split_view.frame().size.width, 800.0)

        # Fault during setContentView_ restores original webview and logs no content
        bad_wv = _FakeWebView(_Rect(0, 0, 800, 500))
        bad_win = _FakeWindow(content_view=bad_wv)
        bad_wv._superview = _FakeView()
        bad_wv._superview._subviews.append(bad_wv)
        calls = []

        def flaky_set_content(v):
            calls.append(v)
            if len(calls) == 1:
                raise RuntimeError('appkit fault')
            bad_win._content = v

        bad_win.setContentView_ = flaky_set_content
        bad_browser = SimpleNamespace(window=bad_win, webview=bad_wv)
        bad_pywin = SimpleNamespace(uid='bad')
        with mock.patch.object(self.mod.logging, 'exception') as log_err:
            self.assertIsNone(self.mod.install(bad_browser, bad_pywin))
            log_err.assert_called_once_with('native outline installation failed')
        self.assertIs(bad_win.contentView(), bad_wv)
        self.assertFalse(hasattr(bad_pywin, '_native_outline'))
        self.assertFalse(hasattr(bad_browser, '_native_outline'))

    def test_install_rollback_after_set_content_view_restores_all_state(self):
        # Case A: failure in _apply_sanitized after split view is attached (old_content is webview)
        orig_rect = _Rect(10, 20, 800, 500)
        wv = _FakeWebView(orig_rect)
        wv.setAutoresizingMask_(18)
        win = _FakeWindow(content_view=wv)
        browser = SimpleNamespace(window=win, webview=wv)
        pywin = SimpleNamespace(uid='rollback-a')
        ctrl = self.mod.MDPreviewOutlineController.alloc().init().configure(browser, window=pywin)
        pywin._native_outline = browser._native_outline = ctrl
        captured = {}

        def boom_apply(safe, animate=True):
            captured['split'] = ctrl.split_view
            captured['outline'] = ctrl.outline
            captured['footer'] = ctrl.footer_button
            raise RuntimeError('apply fault')

        with mock.patch.object(ctrl, '_apply_sanitized', side_effect=boom_apply), \
             mock.patch.object(self.mod.logging, 'exception'):
            self.assertFalse(ctrl.install_into_window())
        self.assertFalse(ctrl.installed)
        self.assertIs(win.contentView(), wv)
        self.assertEqual(wv.frame(), orig_rect)
        self.assertEqual(wv.autoresizingMask(), 18)
        self.assertIsNone(captured['split']._controller)
        self.assertIsNone(captured['outline']._data_source)
        self.assertIsNone(captured['outline']._delegate)
        self.assertIsNone(captured['outline']._target)
        self.assertIsNone(captured['outline']._controller)
        self.assertIsNone(captured['outline']._webview)
        self.assertIsNone(captured['footer']._target)
        self.assertIsNone(ctrl.split_view)
        self.assertFalse(hasattr(pywin, '_native_outline'))
        self.assertFalse(hasattr(browser, '_native_outline'))

        # Case B: failure in notify_web_ready with a container old_content wrapping webview
        container = _FakeView()
        container.setFrame_(_Rect(0, 0, 900, 600))
        wv_rect = _Rect(12, 16, 860, 560)
        wv2 = _FakeWebView(wv_rect)
        wv2.setAutoresizingMask_(34)
        container.addSubview_(wv2)
        win2 = _FakeWindow(content_view=container)
        browser2 = SimpleNamespace(window=win2, webview=wv2)
        pywin2 = SimpleNamespace(uid='rollback-b')
        ctrl2 = self.mod.MDPreviewOutlineController.alloc().init().configure(browser2, window=pywin2, notify_web=True)
        pywin2._native_outline = browser2._native_outline = ctrl2

        with mock.patch.object(ctrl2, 'notify_web_ready', side_effect=RuntimeError('notify fault')), \
             mock.patch.object(self.mod.logging, 'exception'):
            self.assertFalse(ctrl2.install_into_window())
        self.assertFalse(ctrl2.installed)
        self.assertIsNone(ctrl2._last_reported_width)
        self.assertIs(win2.contentView(), container)
        self.assertIs(wv2.superview(), container)
        self.assertEqual(wv2.frame(), wv_rect)
        self.assertEqual(wv2.autoresizingMask(), 34)
        self.assertFalse(hasattr(pywin2, '_native_outline'))
        self.assertFalse(hasattr(browser2, '_native_outline'))

        # Case C: failure when original contentView was None
        wv3_rect = _Rect(0, 0, 700, 480)
        wv3 = _FakeWebView(wv3_rect)
        wv3.setAutoresizingMask_(7)
        win3 = _FakeWindow(content_view=None, layout_rect=wv3_rect)
        browser3 = SimpleNamespace(window=win3, webview=wv3)
        pywin3 = SimpleNamespace(uid='rollback-c')
        ctrl3 = self.mod.MDPreviewOutlineController.alloc().init().configure(browser3, window=pywin3)
        pywin3._native_outline = browser3._native_outline = ctrl3
        with mock.patch.object(ctrl3, '_apply_sanitized', side_effect=RuntimeError('apply none fault')), \
             mock.patch.object(self.mod.logging, 'exception'):
            self.assertFalse(ctrl3.install_into_window())
        self.assertFalse(ctrl3.installed)
        self.assertIsNone(win3.contentView())
        self.assertIsNone(wv3.superview())
        self.assertEqual(wv3.frame(), wv3_rect)
        self.assertEqual(wv3.autoresizingMask(), 7)
        self.assertFalse(hasattr(pywin3, '_native_outline'))
        self.assertFalse(hasattr(browser3, '_native_outline'))

    def test_long_heading_slug_preserved_for_jump_and_overlimit_rejected(self):
        long_id = 'section-' + ('a' * 620) + '-end'
        too_long_id = 'x' * (self.mod.MAX_ID_LEN + 1)
        long_text = 'T' * (self.mod.MAX_TEXT_LEN + 50)
        safe = self.mod._sanitize_state({
            'headings': [
                {'id': long_id, 'text': long_text, 'level': 2},
                {'id': too_long_id, 'text': 'Dropped', 'level': 2},
            ],
            'activeId': long_id,
        })
        self.assertEqual(len(safe['headings']), 1)
        self.assertEqual(safe['headings'][0][0], long_id)
        self.assertEqual(len(safe['headings'][0][1]), self.mod.MAX_TEXT_LEN)
        self.assertEqual(safe['activeId'], long_id)

        safe_over = self.mod._sanitize_state({'activeId': too_long_id})
        self.assertIsNone(safe_over['activeId'])

        ctrl = self.mod.install(self.browser, self.window)
        self.assertTrue(self.mod.sync(self.window, {
            'headings': [{'id': long_id, 'text': 'Long heading', 'level': 2}],
            'activeId': long_id,
            'sidebar': True,
        }))
        self.assertEqual(ctrl.outline.selectedRow(), 0)
        ctrl.outline.mouseDown_(None)
        ctrl.outline._clicked_row = 0
        ctrl.performOutlineClick_(ctrl.outline)
        self.assertEqual(len(self.webview.evals), 1)
        js, _ = self.webview.evals[0]
        self.assertIn(json.dumps(long_id), js)

    def test_off_main_thread_install_buffers_pending_sync(self):
        self.env.thread_state.main = False
        ctrl = self.mod.install(self.browser, self.window)
        self.assertFalse(ctrl.installed)
        self.assertEqual(len(self.env.queued), 1)

        # sync before main-thread install completes buffers pending state
        self.assertTrue(self.mod.sync(self.window, {
            'headings': [{'id': 'intro', 'text': 'Intro', 'level': 1}, {'id': 'deep', 'text': 'Deep', 'level': 3}],
            'activeId': 'deep',
            'sidebar': True,
        }))
        self.assertEqual(len(self.env.queued), 2)

        # Drain queued main-thread callbacks in order
        self.env.thread_state.main = True
        for fn, args in list(self.env.queued):
            fn(*args)
        self.assertTrue(ctrl.installed)
        self.assertEqual(ctrl.outline.selectedRow(), 1)
        self.assertFalse(ctrl.sidebar.isHidden())
        self.assertEqual(ctrl.sidebar_width(), 204.0)

    def test_sync_headings_active_selection_dedup_and_no_feedback_loop(self):
        ctrl = self.mod.install(self.browser, self.window)
        self.assertFalse(self.mod.sync(SimpleNamespace(), {'sidebar': True}))
        self.assertFalse(self.mod.sync(self.window, 'not-a-dict'))

        headings = [
            {'id': 'h1', 'text': 'Title', 'level': 1},
            {'id': 'h2', 'text': 'Section', 'level': 2},
            {'id': 'h3', 'text': "Quote's \"Deep\"", 'level': 3},
        ]
        self.assertTrue(self.mod.sync(self.window, {'headings': headings, 'activeId': 'h2', 'sidebar': True}))
        self.assertEqual(ctrl.outline.reloaded, 1)
        self.assertEqual(ctrl.outline.selectedRow(), 1)
        self.assertEqual(ctrl.outline.scrolled_rows, [1])
        self.assertEqual(self.webview.evals, [])  # programmatic sync never fires jump

        # Identical headings do not reload outline
        self.assertTrue(self.mod.sync(ctrl, {'headings': headings, 'activeId': 'h3'}))
        self.assertEqual(ctrl.outline.reloaded, 1)
        self.assertEqual(ctrl.outline.selectedRow(), 2)

        # Unknown or None activeId clears selection
        self.assertTrue(self.mod.sync(self.browser, {'activeId': None}))
        self.assertEqual(ctrl.outline.selectedRow(), -1)
        self.assertEqual(ctrl.outline.deselected, 1)

        # Collapse remembers dragged width; re-open restores it
        ctrl.sidebar.setFrame_(_Rect(0, 0, 250.0, 640.0))
        self.assertTrue(self.mod.sync(self.window, {'sidebar': False}))
        self.assertTrue(ctrl.sidebar.isHidden())
        self.assertEqual(ctrl.sidebar_width(), 0.0)
        self.assertTrue(self.mod.sync(self.window, {'sidebar': True}))
        self.assertFalse(ctrl.sidebar.isHidden())
        self.assertEqual(ctrl.sidebar.frame().size.width, 250.0)

    def test_sidebar_visibility_transition_invalidates_old_divider_without_sync_repaints(self):
        ctrl = self.mod.install(self.browser, self.window, initially_visible=True)
        host = _FakeView().initWithFrame_(_Rect(241, 0, 719, 640))
        self.assertTrue(ctrl.set_right_pane_host(host))

        def reset():
            ctrl.split_view.setNeedsDisplay_(False)
            host.setNeedsDisplay_(False)

        reset()
        ctrl.sync({'sidebar': False})
        self.assertTrue(ctrl.split_view.needs_display)
        self.assertTrue(host.needs_display)
        reset()
        ctrl.sync({'sidebar': False, 'activeId': 'same', 'footerText': '42 words'})
        self.assertFalse(ctrl.split_view.needs_display)
        self.assertFalse(host.needs_display)
        ctrl.sync({'sidebar': True})
        self.assertTrue(ctrl.split_view.needs_display)
        self.assertTrue(host.needs_display)

        # Overlay hide/show via native callback uses the same invalidation path.
        reset()
        ctrl.sidebar.setHidden_(True)
        ctrl.splitViewDidResizeSubviews_(None)
        self.assertTrue(ctrl.split_view.needs_display)
        self.assertTrue(host.needs_display)
        reset()
        ctrl.splitViewDidResizeSubviews_(None)
        self.assertFalse(ctrl.split_view.needs_display)
        self.assertFalse(host.needs_display)

    def test_datasource_cells_row_selection_and_surface_drawing(self):
        ctrl = self.mod.install(self.browser, self.window)
        self.mod.sync(self.window, {
            'headings': [
                {'id': 'a', 'text': 'Top', 'level': 1},
                {'id': 'b', 'text': 'Mid', 'level': 2},
                {'id': 'c', 'text': 'Leaf', 'level': 3},
            ],
            'activeId': 'b',
            'sidebar': True,
        })
        self.assertEqual(ctrl.outlineView_numberOfChildrenOfItem_(ctrl.outline, None), 3)
        self.assertEqual(ctrl.outlineView_numberOfChildrenOfItem_(ctrl.outline, object()), 0)
        items = [ctrl.outlineView_child_ofItem_(ctrl.outline, i, None) for i in range(3)]
        self.assertFalse(ctrl.outlineView_isItemExpandable_(ctrl.outline, items[0]))

        col = _FakeTableColumn.alloc().initWithIdentifier_('heading')
        cells = [ctrl.outlineView_viewForTableColumn_item_(ctrl.outline, col, it) for it in items]
        self.assertEqual(cells[0].textField().frame().origin.x, 16.0)
        self.assertEqual(cells[1].textField().frame().origin.x, 30.0)
        self.assertEqual(cells[2].textField().frame().origin.x, 44.0)
        self.assertEqual(cells[1].textField()._font, (13.0, 0.23))  # selected H2 medium
        self.assertEqual(cells[2].textField()._font, (12.5, 0.0))   # deep regular
        self.assertEqual(cells[0]._a11y, 'Top')
        self.assertEqual(cells[0].textField()._tooltip, 'Top')

        row_view = ctrl.outlineView_rowViewForItem_(ctrl.outline, items[0])
        self.assertEqual(row_view.interiorBackgroundStyle(), 0)
        self.assertIsNone(row_view.drawBackgroundInRect_(_Rect(0, 0, 200, 28)))
        row_view.drawSelectionInRect_(_Rect(0, 0, 200, 28))
        self.assertEqual(len(self.env.bezier_fills), 0)  # color-only selection, no pill box
        row_view.addSubview_(cells[0])
        row_view.setSelected_(True)
        self.assertEqual(cells[0].textField()._color, ctrl._palette['accent'])

        # Oversized dirty_rect (macOS 14+/26 clipsToBounds=False) must fill sidebar.bounds() only
        self.assertTrue(ctrl.sidebar.clipsToBounds())
        self.env.rect_fills.clear()
        ctrl.sidebar.drawRect_(_Rect(0, 0, 960, 640))
        self.assertEqual(self.env.rect_fills, [_Rect(0, 0, 204, 640)])
        ctrl.sidebar.viewDidChangeEffectiveAppearance()
        self.assertTrue(ctrl.sidebar.needs_display)

    def test_click_selection_keyboard_and_multiwindow_isolation(self):
        ctrl = self.mod.install(self.browser, self.window)
        ctrl.outline._window = self.ns_window
        self.mod.sync(self.window, {
            'headings': [{'id': 'intro', 'text': 'Intro', 'level': 1}, {'id': '中文', 'text': '中文标题', 'level': 2}],
            'activeId': 'intro',
            'sidebar': True,
        })

        # Clicking a new row fires selectionDidChange once; follow-up action does NOT double-jump
        ctrl.outline.mouseDown_(None)
        ctrl.outline._selected_row = 1
        ctrl.outline._clicked_row = 1
        ctrl.outlineViewSelectionDidChange_(None)
        ctrl.performOutlineClick_(ctrl.outline)
        self.assertEqual(len(self.webview.evals), 1)
        js, handler = self.webview.evals[0]
        self.assertIsNone(handler)
        self.assertIn('scrollToHash', js)
        self.assertIn('scrollToTocTarget', js)
        self.assertIn(json.dumps('中文'), js)

        # Clicking an already-selected row still dispatches jump
        ctrl.outline.mouseDown_(None)
        ctrl.performOutlineClick_(ctrl.outline)
        self.assertEqual(len(self.webview.evals), 2)

        # Keyboard Return / Space activates selected row; Escape returns focus to webview; arrows pass to super
        ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda: 36))
        ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda: 49))
        self.assertEqual(len(self.webview.evals), 4)
        ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda: 53))
        self.assertIs(self.ns_window.first_responder, self.webview)
        arrow = SimpleNamespace(keyCode=lambda: 125)
        ctrl.outline.keyDown_(arrow)
        self.assertEqual(ctrl.outline.super_key_down, [arrow])

        # Second window is completely isolated and supports custom on_jump callback
        wv2 = _FakeWebView(_Rect(0, 0, 900, 600))
        browser2 = SimpleNamespace(window=_FakeWindow(wv2), webview=wv2)
        win2 = SimpleNamespace(uid='win-2')
        jumps2 = []
        ctrl2 = self.mod.install(browser2, win2, on_jump=jumps2.append)
        self.mod.sync(win2, {'headings': [{'id': 'other', 'text': 'Other', 'level': 1}], 'sidebar': True})
        ctrl2.outline._selected_row = 0
        ctrl2.outlineViewSelectionDidChange_(None)
        self.assertEqual(jumps2, ['other'])
        self.assertEqual(len(self.webview.evals), 4)

    def test_splitview_delegate_resize_drag_collapse_and_uninstall(self):
        toggles = []
        ctrl = self.mod.install(self.browser, self.window, initially_visible=True, on_sidebar_change=toggles.append)
        sv = ctrl.split_view
        self.assertTrue(ctrl.splitView_canCollapseSubview_(sv, ctrl.sidebar))
        self.assertFalse(ctrl.splitView_canCollapseSubview_(sv, self.webview))
        self.assertFalse(ctrl.splitView_shouldHideDividerAtIndex_(sv, 0))
        self.assertEqual(ctrl.splitView_constrainMinCoordinate_ofSubviewAt_(sv, 0, 0), 168.0)
        self.assertEqual(ctrl.splitView_constrainMaxCoordinate_ofSubviewAt_(sv, 999, 0), 280.0)

        # Resize window wider -> sidebar stays at 240, stationary webview fills full 1200pt width
        sv.setFrame_(_Rect(0, 0, 1200, 700))
        ctrl.splitView_resizeSubviewsWithOldSize_(sv, (960, 640))
        self.assertEqual(ctrl.sidebar.frame().size.width, 204.0)
        self.assertEqual(self.webview.frame().size.width, 1200.0)

        # User drags sidebar to 245pt
        ctrl.sidebar.setFrame_(_Rect(0, 0, 245, 700))
        ctrl.splitViewDidResizeSubviews_(None)
        self.assertEqual(ctrl._sidebar_width, 245.0)
        self.assertEqual(toggles, [])

        # Hide sidebar -> notifies callback (and default JS fallback when no callback)
        ctrl.sidebar.setHidden_(True)
        self.assertTrue(ctrl.splitView_shouldHideDividerAtIndex_(sv, 0))
        ctrl.splitViewDidResizeSubviews_(None)
        self.assertEqual(self.webview.frame().size.width, 1200.0)
        self.assertEqual(toggles, [False])

        # Default JS fallback on user uncollapse
        ctrl._on_sidebar_change = None
        ctrl.sidebar.setHidden_(False)
        ctrl.splitViewDidResizeSubviews_(None)
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('toggleToc()', self.webview.evals[0][0])

        # Uninstall restores webview as contentView cleanly and is idempotent
        ctrl.uninstall()
        self.assertFalse(ctrl.installed)
        self.assertIs(self.ns_window.contentView(), self.webview)
        self.assertFalse(hasattr(self.window, '_native_outline'))
        ctrl.uninstall()

    def test_footer_button_sync_click_and_notify_web_ready_and_width(self):
        ctrl = self.mod.install(self.browser, self.window, notify_web=True)
        self.assertTrue(ctrl.installed)
        self.assertTrue(ctrl.footer_button.isHidden())
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('__nativeOutlineAvailable=true', self.webview.evals[0][0])

        # Re-install with notify_web=True (page reload) re-emits ready signal without re-wrapping
        self.assertIs(self.mod.install(self.browser, self.window, notify_web=True), ctrl)
        self.assertEqual(len(self.webview.evals), 2)
        self.assertIn('__nativeOutlineActivate', self.webview.evals[1][0])

        # Sync footerText shows button; empty string hides it
        self.assertTrue(self.mod.sync(self.window, {'footerText': '  128\n words  ', 'sidebar': True}))
        self.assertFalse(ctrl.footer_button.isHidden())
        self.assertEqual(ctrl.footer_button.title(), '128 words')
        self.assertEqual(ctrl.footer_button._tooltip, '128 words')
        self.assertEqual(ctrl.footer_button._a11y, '128 words')
        self.assertTrue(any('__nativeOutlineSetWidth' in js for js, _ in self.webview.evals))

        # Clicking footer button focuses webview and invokes count menu toggle
        self.webview.evals.clear()
        ctrl.performFooterClick_(ctrl.footer_button)
        self.assertIs(self.ns_window.first_responder, self.webview)
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('__nativeOutlineToggleCountMenu', self.webview.evals[0][0])

        # Custom on_footer_click callback overrides JS dispatch
        clicks = []
        ctrl._on_footer_click = lambda: clicks.append(True)
        ctrl.performFooterClick_(ctrl.footer_button)
        self.assertEqual(clicks, [True])
        self.assertEqual(len(self.webview.evals), 1)

        # Clearing footerText hides button
        self.assertTrue(self.mod.sync(self.window, {'footerText': ''}))
        self.assertTrue(ctrl.footer_button.isHidden())

    def test_ready_js_emits_expanded_width_and_close_hides_before_reset(self):
        ctrl = self.mod.install(self.browser, self.window, initially_visible=False, notify_web=True)
        self.assertTrue(ctrl.installed)
        ready_js = self.webview.evals[0][0]
        self.assertIn('__nativeOutlineWidth=0.0', ready_js)
        self.assertIn('__nativeOutlineExpandedWidth=204.0', ready_js)

        ctrl._set_sidebar_visible(True, animate=False)
        ctrl.sidebar.animator = lambda: ctrl.sidebar
        events = []
        orig_set_hidden = ctrl.sidebar.setHidden_

        def track_hidden(flag):
            events.append(('hidden', bool(flag)))
            orig_set_hidden(flag)

        ctrl.sidebar.setHidden_ = track_hidden
        fake_ctx = SimpleNamespace(runAnimationGroup_completionHandler_=lambda run, done: (run(None), done() if done else None))

        def fake_slide(*args, **kwargs):
            self.assertEqual(kwargs.get('duration'), 0.28)
            self.assertEqual(kwargs.get('curve'), self.mod.native_motion.EASE_OUT)
            kwargs['completion']()
            return True

        def fake_reset(_view):
            events.append(('reset', None))

        with mock.patch.object(self.mod.AK, 'NSAnimationContext', fake_ctx, create=True), \
             mock.patch.object(self.mod.native_motion, 'animate_layer_slide', side_effect=fake_slide), \
             mock.patch.object(self.mod.native_motion, 'reset_layer_slide', side_effect=fake_reset):
            ctrl._set_sidebar_visible(False, animate=True)

        self.assertEqual(events[:2], [('hidden', True), ('reset', None)])

    def test_chrome_install_hook_ordering_and_mdpreview_bridge(self):
        import mdPreview as app

        # mdPreview.MarkdownAPI.sync_native_outline forwards to native_outline.sync
        win = SimpleNamespace(uid='bridge-win')
        api = SimpleNamespace(window=win)
        fake_outline = SimpleNamespace(sync=mock.Mock(return_value=True))
        with mock.patch.object(app, 'HAS_COCOA', True), mock.patch.dict(sys.modules, {'mdpreview_core.native_outline': fake_outline}):
            self.assertTrue(app.MarkdownAPI.sync_native_outline(api, {'activeId': 'sec-1'}))
            fake_outline.sync.assert_called_once_with(win, {'activeId': 'sec-1'})
        with mock.patch.object(app, 'HAS_COCOA', False):
            self.assertFalse(app.MarkdownAPI.sync_native_outline(api, {'activeId': 'sec-1'}))

        # native_chrome.install invokes on_installed ONLY when chrome install succeeds
        saved_chrome = sys.modules.pop('mdpreview_core.native_chrome', None)
        pkg = sys.modules.get('mdpreview_core')
        saved_chrome_attr = getattr(pkg, 'native_chrome', None) if pkg is not None else None
        try:
            fake_browser = SimpleNamespace(window=mock.Mock(), webview=mock.Mock())
            fake_browser.window.styleMask.return_value = 0
            fake_browser.window.title.return_value = 'doc.md'
            fake_browser.window.representedFilename.return_value = ''
            fake_cocoa = SimpleNamespace(BrowserView=SimpleNamespace(instances={'ok': fake_browser, 'fail': fake_browser}))
            fake_appkit = SimpleNamespace(
                NSBezierPath=mock.Mock(), NSButton=mock.Mock(), NSButtonTypeToggle=2, NSColor=mock.Mock(),
                NSControlStateValueOff=0, NSControlStateValueOn=1,
                NSDragOperationCopy=1, NSDragOperationLink=2,
                NSFont=mock.Mock(), NSFontWeightMedium=0.23,
                NSImage=mock.Mock(), NSLineBreakByTruncatingMiddle=5,
                NSMenu=mock.Mock(), NSMenuItem=mock.Mock(), NSPathControl=mock.Mock(),
                NSPathStylePopUp=2, NSTextField=mock.Mock(), NSToolbar=mock.Mock(),
                NSToolbarItem=mock.Mock(), NSToolbarFlexibleSpaceItemIdentifier='flexible',
                NSView=mock.Mock(), NSViewHeightSizable=16, NSViewWidthSizable=2,
                NSWindowTitleHidden=1, NSWorkspace=mock.Mock(),
            )
            fake_modules = {
                'AppKit': fake_appkit,
                'Foundation': SimpleNamespace(
                    NSObject=_FakeNSObject, NSURL=mock.Mock(),
                    NSMakePoint=lambda *v: v, NSMakeRect=lambda *v: v, NSMakeSize=lambda *v: v,
                ),
                'PyObjCTools': SimpleNamespace(AppHelper=SimpleNamespace(callAfter=lambda fn: fn())),
                'objc': SimpleNamespace(python_method=lambda fn: fn),
                'webview.platforms.cocoa': fake_cocoa,
            }
            with mock.patch.dict(sys.modules, fake_modules):
                native_chrome = importlib.import_module('mdpreview_core.native_chrome')
                called = []
                ok_win = SimpleNamespace(uid='ok')
                native_chrome.install(ok_win, on_installed=lambda b, w: called.append((b, w)))
                self.assertEqual(called, [(fake_browser, ok_win)])

                # Failure in chrome install skips on_installed (fallback to HTML outline)
                called.clear()
                fake_browser.window.setToolbar_.side_effect = RuntimeError('chrome fail')
                with mock.patch.object(native_chrome.logging, 'exception'):
                    native_chrome.install(SimpleNamespace(uid='fail'), on_installed=lambda b, w: called.append((b, w)))
                self.assertEqual(called, [])
                fake_browser.window.setToolbar_.side_effect = None
        finally:
            sys.modules.pop('mdpreview_core.native_chrome', None)
            if saved_chrome is not None:
                sys.modules['mdpreview_core.native_chrome'] = saved_chrome
            pkg_after = sys.modules.get('mdpreview_core')
            if pkg_after is not None:
                if saved_chrome_attr is not None:
                    pkg_after.native_chrome = saved_chrome_attr
                elif hasattr(pkg_after, 'native_chrome'):
                    delattr(pkg_after, 'native_chrome')

    def test_mouse_jump_restores_webview_focus_while_keyboard_retains_sidebar_focus(self):
        ctrl = self.mod.install(self.browser, self.window)
        self.assertTrue(self.mod.sync(self.window, {
            'headings': [
                {'id': 'h1', 'text': 'Intro', 'level': 1},
                {'id': 'h2', 'text': 'Body', 'level': 2},
                {'id': 'h3', 'text': 'End', 'level': 2},
            ],
            'activeId': 'h1',
            'sidebar': True,
        }))

        # Case A: Mouse click on unselected row -> selection changes inside mouseDown_, focus returns to webview
        self.ns_window.makeFirstResponder_(ctrl.outline)
        orig_super_mouse = _FakeOutlineView.mouseDown_

        def mouse_changes_selection(inst, event):
            orig_super_mouse(inst, event)
            inst._selected_row = 1
            inst._clicked_row = 1
            ctrl.outlineViewSelectionDidChange_(None)
            ctrl.performOutlineClick_(inst)

        with mock.patch.object(_FakeOutlineView, 'mouseDown_', mouse_changes_selection):
            ctrl.outline.mouseDown_(SimpleNamespace())
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('"h2"', self.webview.evals[0][0])
        self.assertIs(self.ns_window.first_responder, self.webview)

        # Case B: Mouse click on already-selected row -> performOutlineClick_ jumps and returns focus to webview
        self.webview.evals.clear()
        self.ns_window.makeFirstResponder_(ctrl.outline)
        ctrl.outline._clicked_row = 1
        ctrl.outline.mouseDown_(SimpleNamespace())
        ctrl.performOutlineClick_(ctrl.outline)
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('"h2"', self.webview.evals[0][0])
        self.assertIs(self.ns_window.first_responder, self.webview)

        # Case C: Mouse click in empty area below rows -> no jump, focus stays untouched
        self.webview.evals.clear()
        self.ns_window.makeFirstResponder_(ctrl.outline)
        ctrl.outline._clicked_row = -1
        ctrl.outline.mouseDown_(SimpleNamespace())
        ctrl.performOutlineClick_(ctrl.outline)
        self.assertEqual(self.webview.evals, [])
        self.assertIs(self.ns_window.first_responder, ctrl.outline)

        # Case D: Keyboard Down/Up navigation -> jumps, MUST retain sidebar focus
        self.webview.evals.clear()
        self.ns_window.makeFirstResponder_(ctrl.outline)
        orig_super_key = _FakeOutlineView.keyDown_

        def key_down_moves_selection(inst, event):
            orig_super_key(inst, event)
            inst._selected_row = 2
            ctrl.outlineViewSelectionDidChange_(None)

        with mock.patch.object(_FakeOutlineView, 'keyDown_', key_down_moves_selection):
            ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda: 125))  # Down arrow
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('"h3"', self.webview.evals[0][0])
        self.assertIs(self.ns_window.first_responder, ctrl.outline)

        # Case E: Enter activates jump while keeping sidebar focus; Esc returns focus to webview
        self.webview.evals.clear()
        ctrl.outline._window = self.ns_window
        ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda: 36))
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIs(self.ns_window.first_responder, ctrl.outline)
        ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda: 53))
        self.assertIs(self.ns_window.first_responder, self.webview)

    def test_set_right_pane_host_reattaches_detached_same_host(self):
        ctrl = self.mod.install(self.browser, self.window)
        self.assertTrue(self.mod.sync(self.window, {'sidebar': True}))
        self.assertIs(ctrl.content_host, self.webview)
        self.assertIs(self.webview.superview(), ctrl.split_view)

        # Simulate failed format install detaching webview while content_host is still webview
        self.webview.removeFromSuperview()
        self.assertIsNone(self.webview.superview())
        self.assertIs(ctrl.right_pane_view(), self.webview)

        # set_right_pane_host(webview) must NOT short-circuit when superview != split_view
        self.assertTrue(ctrl.set_right_pane_host(self.webview))
        self.assertIs(self.webview.superview(), ctrl.split_view)
        self.assertEqual(ctrl.split_view.subviews(), [self.webview, ctrl.sidebar])
        self.assertIs(ctrl.content_host, self.webview)

    def test_modal_open_blocks_mouse_keyboard_focus_jump_footer_and_reenables(self):
        # Strict bool sanitization
        self.assertIs(self.mod._sanitize_state({'modalOpen': True})['modalOpen'], True)
        self.assertIs(self.mod._sanitize_state({'modalOpen': False})['modalOpen'], False)
        self.assertNotIn('modalOpen', self.mod._sanitize_state({'modalOpen': 1}))
        self.assertNotIn('modalOpen', self.mod._sanitize_state({'modalOpen': 'true'}))

        jumps = []
        footer_clicks = []
        ctrl = self.mod.install(
            self.browser, self.window,
            on_jump=jumps.append, on_footer_click=lambda: footer_clicks.append(True),
        )
        ctrl.outline._window = self.ns_window
        self.assertTrue(self.mod.sync(self.window, {
            'headings': [
                {'id': 'h1', 'text': 'One', 'level': 1},
                {'id': 'h2', 'text': 'Two', 'level': 2},
            ],
            'activeId': 'h1',
            'sidebar': True,
            'footerText': '20 words',
        }))
        self.assertTrue(ctrl.outline.isEnabled())
        self.assertTrue(ctrl.footer_button.isEnabled())
        self.assertTrue(self.ns_window.makeFirstResponder_(ctrl.outline))
        self.assertIs(self.ns_window.firstResponder(), ctrl.outline)

        # Open blocking Web modal -> disables controls, yields focus to webview
        self.assertTrue(self.mod.sync(self.window, {'modalOpen': True}))
        self.assertFalse(ctrl.outline.isEnabled())
        self.assertFalse(ctrl.footer_button.isEnabled())
        self.assertIs(self.ns_window.firstResponder(), self.webview)
        self.assertFalse(ctrl.outline.acceptsFirstResponder())
        self.assertFalse(ctrl.outline.becomeFirstResponder())
        self.assertFalse(self.ns_window.makeFirstResponder_(ctrl.outline))
        self.assertIs(self.ns_window.firstResponder(), self.webview)

        # Rejects mouse, keyboard, selection, click, direct jump, and footer click while blocked
        ctrl.outline._clicked_row = 1
        ctrl.outline._selected_row = 1
        ctrl.outline.mouseDown_(SimpleNamespace())
        self.assertEqual(ctrl.outline.super_mouse_down, 0)
        for code in (36, 49, 125, 53):
            ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda c=code: c))
        self.assertEqual(ctrl.outline.super_key_down, [])
        self.assertFalse(ctrl.outlineView_shouldSelectRow_(ctrl.outline, 1))
        ctrl.outlineViewSelectionDidChange_(None)
        ctrl.performOutlineClick_(ctrl.outline)
        ctrl.performFooterClick_(ctrl.footer_button)
        ctrl._dispatch_jump('h2')
        self.assertEqual(jumps, [])
        self.assertEqual(footer_clicks, [])

        # JS builders include blocking modal race guard
        jump_js = self.mod._build_jump_js('h2')
        footer_js = self.mod._build_footer_click_js()
        self.assertIn(self.mod._BLOCKING_MODAL_SELECTOR, jump_js)
        self.assertIn(self.mod._BLOCKING_MODAL_SELECTOR, footer_js)

        # Programmatic sync while blocked still works without enabling controls
        self.assertTrue(self.mod.sync(self.window, {'activeId': 'h2', 'footerText': '25 words'}))
        self.assertFalse(ctrl.outline.isEnabled())
        self.assertFalse(ctrl.footer_button.isEnabled())
        self.assertEqual(ctrl.footer_button.title(), '25 words')

        # Close modal -> re-enables controls and restores normal navigation/focus
        self.assertTrue(self.mod.sync(self.window, {'modalOpen': False}))
        self.assertTrue(ctrl.outline.isEnabled())
        self.assertTrue(ctrl.footer_button.isEnabled())
        self.assertTrue(ctrl.outline.acceptsFirstResponder())
        self.assertTrue(ctrl.outline.becomeFirstResponder())
        self.assertTrue(ctrl.outlineView_shouldSelectRow_(ctrl.outline, 1))
        self.assertTrue(self.ns_window.makeFirstResponder_(ctrl.outline))
        ctrl.outline._selected_row = 1
        ctrl.outline._clicked_row = 1
        ctrl.outline.keyDown_(SimpleNamespace(keyCode=lambda: 36))
        ctrl.performFooterClick_(ctrl.footer_button)
        self.assertEqual(jumps, ['h2'])
        self.assertEqual(footer_clicks, [True])


@unittest.skipUnless(sys.platform == 'darwin', 'macOS AppKit required')
class NativeOutlineRealAppKitSmokeTests(unittest.TestCase):
    """Silent offscreen AppKit + WKWebView smoke test; no UI activation, no user data."""

    def test_real_appkit_split_outline_lifecycle(self):
        try:
            import AppKit
            import Foundation
            import WebKit
            from mdpreview_core import native_outline
        except Exception as exc:
            self.skipTest(f'AppKit/WebKit unavailable: {exc}')

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)

        rect = Foundation.NSMakeRect(0.0, 0.0, 960.0, 640.0)
        ns_win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskResizable,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
        webview = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, cfg)
        ns_win.setContentView_(webview)

        browser = SimpleNamespace(window=ns_win, webview=webview)
        pywin = SimpleNamespace(uid='smoke-tmp')
        ctrl = None
        try:
            ctrl = native_outline.install(browser, pywin)
            self.assertIsNotNone(ctrl)
            self.assertTrue(ctrl.installed)
            self.assertIs(ns_win.contentView(), ctrl.split_view)
            self.assertIs(webview.window(), ns_win)
            self.assertEqual(
                int(webview.autoresizingMask()),
                int(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable),
            )

            self.assertTrue(native_outline.sync(pywin, {
                'headings': [
                    {'id': 'sec-1', 'text': 'Overview', 'level': 1},
                    {'id': 'sec-2', 'text': '写在返程途中', 'level': 2},
                    {'id': 'sec-3', 'text': '这是一个很长的章节标题需要合理截断并保留完整提示' * 3, 'level': 3},
                ],
                'activeId': 'sec-2',
                'sidebar': True,
                'footerText': '42 words',
            }))
            # Pump the 0.22s sidebar animation completion for offscreen verification
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.30))
            self.assertEqual(ctrl.outline.numberOfRows(), 3)
            self.assertEqual(ctrl.outline.selectedRow(), 1)
            self.assertAlmostEqual(ctrl.sidebar.frame().size.width, 204.0, delta=1.0)
            self.assertAlmostEqual(float(ctrl.scroll_view.frame().origin.x), 0.0, delta=0.5)
            self.assertAlmostEqual(float(ctrl.footer_button.frame().origin.x), 14.0, delta=0.5)
            self.assertAlmostEqual(ctrl.sidebar_width(), 204.0, delta=0.5)
            self.assertFalse(ctrl.footer_button.isHidden())
            self.assertEqual(ctrl.footer_button.title(), '42 words')

            # Real AppKit used to retain its default 100pt column inside a 220pt sidebar.
            # Inspect actual realized cells, not just our initial requested frames.
            for width in (240.0, 168.0, 280.0, 240.0):
                ctrl.split_view.setPosition_ofDividerAtIndex_(width, 0)
                ctrl.split_view.layoutSubtreeIfNeeded()
                ctrl.outline.layoutSubtreeIfNeeded()
                column = ctrl.outline.tableColumns()[0]
                self.assertAlmostEqual(column.width(), ctrl.scroll_view.contentSize().width, delta=1.0)
                short = ctrl.outline.viewAtColumn_row_makeIfNecessary_(0, 1, True).textField()
                long = ctrl.outline.viewAtColumn_row_makeIfNecessary_(0, 2, True).textField()
                self.assertGreater(short.frame().size.width, short.cell().cellSize().width)
                self.assertLess(long.frame().size.width, long.cell().cellSize().width)
                self.assertEqual(long.lineBreakMode(), AppKit.NSLineBreakByClipping)
                self.assertEqual(long.toolTip(), ctrl._items[2].text)
                self.assertLessEqual(short.frame().origin.x + short.frame().size.width, column.width())

            # Resizing window keeps sidebar width fixed while WKWebView takes the delta
            ns_win.setFrame_display_(Foundation.NSMakeRect(0.0, 0.0, 1200.0, 700.0), False)
            self.assertAlmostEqual(ctrl.sidebar.frame().size.width, 240.0, delta=1.0)
            self.assertAlmostEqual(webview.frame().size.width, 1200.0, delta=1.0)

            # Collapsing hides divider and restores 100% width to WKWebView
            self.assertTrue(native_outline.sync(pywin, {'sidebar': False}))
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.30))
            self.assertEqual(ctrl.sidebar_width(), 0.0)
            self.assertAlmostEqual(webview.frame().size.width, 1200.0, delta=1.0)

            # Uninstall cleanly restores original WKWebView
            ctrl.uninstall()
            self.assertIs(ns_win.contentView(), webview)
            self.assertIs(webview.window(), ns_win)
        finally:
            if ctrl is not None and ctrl.installed:
                ctrl.uninstall()
            ns_win.close()

    def test_real_appkit_mouse_jump_restores_focus_keyboard_retains_focus(self):
        try:
            import AppKit
            import Foundation
            import WebKit
            from mdpreview_core import native_outline
        except Exception as exc:
            self.skipTest(f'AppKit/WebKit unavailable: {exc}')

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)

        rect = Foundation.NSMakeRect(0.0, 0.0, 960.0, 640.0)
        ns_win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskResizable,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
        webview = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, cfg)
        ns_win.setContentView_(webview)

        jumps = []
        browser = SimpleNamespace(window=ns_win, webview=webview)
        pywin = SimpleNamespace(uid='smoke-focus')
        ctrl = None
        try:
            ctrl = native_outline.install(browser, pywin, on_jump=lambda hid: jumps.append(hid))
            self.assertIsNotNone(ctrl)
            self.assertTrue(native_outline.sync(pywin, {
                'headings': [
                    {'id': 'sec-1', 'text': 'One', 'level': 1},
                    {'id': 'sec-2', 'text': 'Two', 'level': 2},
                ],
                'activeId': 'sec-1',
                'sidebar': True,
            }))

            # Keyboard selection change keeps firstResponder on outline sidebar
            self.assertTrue(ns_win.makeFirstResponder_(ctrl.outline))
            self.assertIs(ns_win.firstResponder(), ctrl.outline)
            ctrl.outline.selectRowIndexes_byExtendingSelection_(Foundation.NSIndexSet.indexSetWithIndex_(1), False)
            self.assertEqual(jumps, ['sec-2'])
            self.assertIs(ns_win.firstResponder(), ctrl.outline)

            # Mouse jump (performOutlineClick_ after selection jump) restores firstResponder to WKWebView
            ctrl.performOutlineClick_(ctrl.outline)
            self.assertIs(ns_win.firstResponder(), webview)

            # Detached webview re-attaches via set_right_pane_host even when content_host is webview
            webview.removeFromSuperview()
            self.assertIsNone(webview.superview())
            self.assertTrue(ctrl.set_right_pane_host(webview))
            self.assertIs(webview.superview(), ctrl.split_view)
            self.assertEqual(len(ctrl.split_view.subviews()), 2)
        finally:
            if ctrl is not None and ctrl.installed:
                ctrl.uninstall()
            ns_win.close()

    def test_real_appkit_modal_guard_blocks_focus_and_controls_then_reenables(self):
        try:
            import AppKit
            import Foundation
            import WebKit
            from mdpreview_core import native_outline
        except Exception as exc:
            self.skipTest(f'AppKit/WebKit unavailable: {exc}')

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)

        rect = Foundation.NSMakeRect(0.0, 0.0, 960.0, 640.0)
        ns_win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskResizable,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
        webview = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, cfg)
        ns_win.setContentView_(webview)

        jumps = []
        footer_clicks = []
        browser = SimpleNamespace(window=ns_win, webview=webview)
        pywin = SimpleNamespace(uid='smoke-modal')
        ctrl = None
        try:
            ctrl = native_outline.install(
                browser, pywin,
                on_jump=jumps.append, on_footer_click=lambda: footer_clicks.append(True),
            )
            self.assertIsNotNone(ctrl)
            self.assertTrue(native_outline.sync(pywin, {
                'headings': [{'id': 'a', 'text': 'Alpha', 'level': 1}, {'id': 'b', 'text': 'Beta', 'level': 2}],
                'activeId': 'a',
                'sidebar': True,
                'footerText': '10 words',
            }))
            self.assertTrue(ns_win.makeFirstResponder_(ctrl.outline))
            self.assertIs(ns_win.firstResponder(), ctrl.outline)

            self.assertTrue(native_outline.sync(pywin, {'modalOpen': True}))
            self.assertFalse(ctrl.outline.isEnabled())
            self.assertFalse(ctrl.footer_button.isEnabled())
            self.assertFalse(ctrl.outline.acceptsFirstResponder())
            self.assertFalse(ctrl.outline.becomeFirstResponder())
            self.assertIsNot(ns_win.firstResponder(), ctrl.outline)
            ns_win.makeFirstResponder_(ctrl.outline)
            self.assertIsNot(ns_win.firstResponder(), ctrl.outline)
            self.assertFalse(ctrl.outlineView_shouldSelectRow_(ctrl.outline, 1))
            ctrl.outline.keyDown_(None)
            ctrl.outline.mouseDown_(None)
            ctrl.performOutlineClick_(ctrl.outline)
            ctrl.performFooterClick_(ctrl.footer_button)
            ctrl._dispatch_jump('b')
            self.assertEqual(jumps, [])
            self.assertEqual(footer_clicks, [])

            self.assertTrue(native_outline.sync(pywin, {'modalOpen': False}))
            self.assertTrue(ctrl.outline.isEnabled())
            self.assertTrue(ctrl.footer_button.isEnabled())
            self.assertTrue(ctrl.outline.acceptsFirstResponder())
            self.assertTrue(ctrl.outlineView_shouldSelectRow_(ctrl.outline, 1))
            self.assertTrue(ns_win.makeFirstResponder_(ctrl.outline))
            self.assertIs(ns_win.firstResponder(), ctrl.outline)
            ctrl.performFooterClick_(ctrl.footer_button)
            self.assertEqual(footer_clicks, [True])
        finally:
            if ctrl is not None and ctrl.installed:
                ctrl.uninstall()
            ns_win.close()


if __name__ == '__main__':
    unittest.main()
