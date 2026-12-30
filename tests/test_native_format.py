"""Unit tests (mocked AppKit) and silent real-AppKit smoke tests for native_format."""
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


class _Point:
    def __init__(self, x=0.0, y=0.0):
        self.x = float(x)
        self.y = float(y)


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
        self._clips_to_bounds = False
        self._autoresizing = 0
        self._a11y = None
        self._window = None
        self.needs_display = False

    def initWithFrame_(self, rect):
        self._frame = rect
        return self

    def frame(self):
        return self._frame

    def setFrame_(self, rect):
        old = (self._frame.size.width, self._frame.size.height)
        self._frame = rect
        if hasattr(self, 'resizeSubviewsWithOldSize_'):
            self.resizeSubviewsWithOldSize_(old)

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
        return self._clips_to_bounds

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

    def convertPoint_fromView_(self, pt, other):
        x = pt.x + other.frame().origin.x
        cur = other.superview()
        while cur is not None and cur is not self:
            x += cur.frame().origin.x
            cur = cur.superview()
        return _Point(x, pt.y)


class _FakeScrollView(_FakeView):
    def __init__(self):
        super().__init__()
        self._doc = None
        self._scroller_style = None

    def setDrawsBackground_(self, v):
        self._draws_bg = v

    def setHasHorizontalScroller_(self, v):
        self._hscroll = v

    def setHasVerticalScroller_(self, v):
        self._vscroll = v

    def setAutohidesScrollers_(self, v):
        self._autohide = v

    def setBorderType_(self, v):
        self._border = v

    def setScrollerStyle_(self, v):
        self._scroller_style = v

    def setDocumentView_(self, v):
        self._doc = v
        if v is not None:
            v._superview = self


class _FakeButton(_FakeView):
    def __init__(self):
        super().__init__()
        self._title = ''
        self._bordered = True
        self._font = None
        self._tint = None
        self._target = None
        self._action = None
        self._tag = -1
        self._tooltip = None
        self._image = None
        self._image_pos = None
        self._enabled = True
        self._refuses_first = False
        self.super_draw_calls = 0

    def setBordered_(self, v):
        self._bordered = bool(v)

    def setTitle_(self, t):
        self._title = t

    def title(self):
        return self._title

    def setFont_(self, f):
        self._font = f

    def setContentTintColor_(self, c):
        self._tint = c

    def setTarget_(self, t):
        self._target = t

    def setAction_(self, a):
        self._action = a

    def setTag_(self, tag):
        self._tag = int(tag)

    def tag(self):
        return self._tag

    def setToolTip_(self, t):
        self._tooltip = t

    def setImage_(self, img):
        self._image = img

    def setImagePosition_(self, pos):
        self._image_pos = pos

    def setEnabled_(self, v):
        self._enabled = bool(v)

    def isEnabled(self):
        return self._enabled

    def setRefusesFirstResponder_(self, v):
        self._refuses_first = bool(v)

    def drawRect_(self, rect):
        self.super_draw_calls += 1


class _FakeSegmentedControl(_FakeView):
    def __init__(self):
        super().__init__()
        self._count = 0
        self._labels = {}
        self._images = {}
        self._tooltips = {}
        self._widths = {}
        self._selected = -1
        self._target = None
        self._action = None
        self._enabled = True
        self._font = None
        self._tracking = None
        self._control_size = None
        self._refuses_first = False

    def setSegmentCount_(self, n):
        self._count = int(n)

    def setLabel_forSegment_(self, label, idx):
        self._labels[idx] = label

    def setImage_forSegment_(self, image, idx):
        self._images[idx] = image

    def setToolTip_forSegment_(self, tip, idx):
        self._tooltips[idx] = tip

    def setWidth_forSegment_(self, w, idx):
        self._widths[idx] = float(w)

    def setSelectedSegment_(self, idx):
        self._selected = int(idx)

    def selectedSegment(self):
        return self._selected

    def setTarget_(self, t):
        self._target = t

    def setAction_(self, a):
        self._action = a

    def setEnabled_(self, v):
        self._enabled = bool(v)

    def isEnabled(self):
        return self._enabled

    def setFont_(self, f):
        self._font = f

    def setTrackingMode_(self, m):
        self._tracking = m

    def setControlSize_(self, s):
        self._control_size = s

    def setRefusesFirstResponder_(self, v):
        self._refuses_first = bool(v)


class _FakeNSColor:
    def __init__(self, rgba=None, provider=None):
        self.rgba = rgba
        self.provider = provider
        self.filled = 0

    def setFill(self):
        self.filled += 1

    def setStroke(self):
        self.filled += 1

    @classmethod
    def colorWithSRGBRed_green_blue_alpha_(cls, r, g, b, a):
        return cls((round(r * 255), round(g * 255), round(b * 255), a))

    @classmethod
    def colorWithName_dynamicProvider_(cls, name, provider):
        return cls(provider=provider)


class _FakeImage:
    def __init__(self, name, desc):
        self.name = name
        self.desc = desc
        self.cfg = None
        self.template = False

    def imageWithSymbolConfiguration_(self, cfg):
        copy = _FakeImage(self.name, self.desc)
        copy.cfg = cfg
        return copy

    def setTemplate_(self, flag):
        self.template = bool(flag)


class _FakeWindow:
    def __init__(self, content_view=None, layout_rect=None):
        self._content = content_view
        self._layout_rect = layout_rect or _Rect(0, 0, 960, 640)

    def contentView(self):
        return self._content

    def setContentView_(self, view):
        self._content = view

    def contentLayoutRect(self):
        return self._layout_rect


class _FakeWebView(_FakeView):
    def __init__(self, rect=None, win=None):
        super().__init__()
        self._frame = rect or _Rect(0, 0, 960, 640)
        self._window = win
        self.evals = []

    def evaluateJavaScript_completionHandler_(self, js, handler):
        self.evals.append((js, handler))


class _FakeOutline:
    def __init__(self, webview, installed=True, accept_host=True):
        self.installed = installed
        self._accept_host = accept_host
        self._pane = webview
        self.hosts_set = []
        self.split = _FakeView()
        self.split.setFrame_(_Rect(0, 0, 960, 640))
        self.split.addSubview_(webview)
        self.split_view = self.split

    def right_pane_view(self):
        return self._pane

    def set_right_pane_host(self, host):
        self.hosts_set.append(host)
        if not self._accept_host:
            return False
        if self._pane is not None and self._pane.superview() is self.split:
            self._pane.removeFromSuperview()
        self._pane = host
        self.split.addSubview_(host)
        return True


def _load_mocked_module(*, dynamic_colors=True, missing_symbols=(), cfg_error=False):
    color_cls = _FakeNSColor if dynamic_colors else type(
        '_StaticColor', (), {'colorWithSRGBRed_green_blue_alpha_': _FakeNSColor.colorWithSRGBRed_green_blue_alpha_}
    )
    rect_fills = []
    bezier_fills = []

    class _FakeBezier:
        @classmethod
        def bezierPathWithRoundedRect_xRadius_yRadius_(cls, rect, rx, ry):
            obj = SimpleNamespace(rect=rect, rx=rx, ry=ry)
            obj.fill = lambda: bezier_fills.append((rect, rx, ry))
            obj.setLineWidth_ = lambda w: None
            obj.stroke = lambda: None
            return obj

    def make_cfg(size, weight, scale):
        if cfg_error:
            raise RuntimeError('cfg unsupported')
        return (size, weight, scale)

    def make_sym(name, desc):
        if name in missing_symbols:
            return None
        return _FakeImage(name, desc)

    thread_state = SimpleNamespace(main=True)
    queued = []

    class _FakeMenuItem(_FakeNSObject):
        def initWithTitle_action_keyEquivalent_(self, title, action, key):
            self.title = title
            self.action = action
            self.key = key
            self._target = None
            self._tag = -1
            self._enabled = True
            self._state = 0
            self._image = None
            return self

        def setTarget_(self, t):
            self._target = t

        def setTag_(self, tag):
            self._tag = int(tag)

        def tag(self):
            return self._tag

        def setEnabled_(self, flag):
            self._enabled = bool(flag)

        def setState_(self, state):
            self._state = state

        def setImage_(self, img):
            self._image = img

    menus_opened = []

    class _FakeMenu(_FakeNSObject):
        def initWithTitle_(self, title):
            self.title = title
            self.items = []
            self.auto_enables = True
            return self

        def setAutoenablesItems_(self, flag):
            self.auto_enables = bool(flag)

        def addItem_(self, item):
            self.items.append(item)

        def popUpMenuPositioningItem_atLocation_inView_(self, item, loc, view):
            menus_opened.append((self, item, loc, view))

    appkit = SimpleNamespace(
        NSBezierPath=_FakeBezier,
        NSButton=_FakeButton,
        NSColor=color_cls,
        NSControlSizeSmall=1,
        NSControlStateValueOff=0,
        NSControlStateValueOn=1,
        NSFont=SimpleNamespace(systemFontOfSize_weight_=lambda size, weight: (size, weight)),
        NSFontWeightMedium=0.23,
        NSFontWeightRegular=0.0,
        NSImage=SimpleNamespace(imageWithSystemSymbolName_accessibilityDescription_=make_sym),
        NSImageLeft=2,
        NSImageSymbolConfiguration=SimpleNamespace(configurationWithPointSize_weight_scale_=make_cfg),
        NSImageSymbolScaleMedium=2,
        NSMenu=_FakeMenu,
        NSMenuItem=_FakeMenuItem,
        NSNoBorder=0,
        NSRectFill=lambda rect: rect_fills.append(rect),
        NSScrollView=_FakeScrollView,
        NSScrollerStyleOverlay=1,
        NSSegmentSwitchTrackingSelectOne=0,
        NSSegmentedControl=_FakeSegmentedControl,
        NSView=_FakeView,
        NSViewHeightSizable=16,
        NSViewMinYMargin=8,
        NSViewWidthSizable=2,
    )
    foundation = SimpleNamespace(
        NSMakePoint=lambda x, y: _Point(x, y),
        NSMakeRect=lambda x, y, w, h: _Rect(x, y, w, h),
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
    saved_attr = getattr(pkg, 'native_format', None) if pkg is not None else None
    saved = sys.modules.pop('mdpreview_core.native_format', None)
    saved_glass_attr = getattr(pkg, 'native_glass', None) if pkg is not None else None
    saved_glass = sys.modules.pop('mdpreview_core.native_glass', None)
    try:
        with mock.patch.dict(sys.modules, modules):
            mod = importlib.import_module('mdpreview_core.native_format')
    finally:
        sys.modules.pop('mdpreview_core.native_format', None)
        if saved is not None:
            sys.modules['mdpreview_core.native_format'] = saved
        sys.modules.pop('mdpreview_core.native_glass', None)
        if saved_glass is not None:
            sys.modules['mdpreview_core.native_glass'] = saved_glass
        pkg_after = sys.modules.get('mdpreview_core')
        if pkg_after is not None:
            if saved_attr is not None:
                pkg_after.native_format = saved_attr
            elif hasattr(pkg_after, 'native_format'):
                delattr(pkg_after, 'native_format')
            if saved_glass_attr is not None:
                pkg_after.native_glass = saved_glass_attr
            elif hasattr(pkg_after, 'native_glass'):
                delattr(pkg_after, 'native_glass')
    return mod, SimpleNamespace(
        thread_state=thread_state, queued=queued, rect_fills=rect_fills, bezier_fills=bezier_fills
    )


class NativeFormatMockTests(unittest.TestCase):
    def setUp(self):
        self.mod, self.env = _load_mocked_module()
        self.ns_window = _FakeWindow()
        self.webview = _FakeWebView(_Rect(0, 0, 960, 640), win=self.ns_window)
        self.ns_window.setContentView_(self.webview)
        self.browser = SimpleNamespace(window=self.ns_window, webview=self.webview)
        self.window = SimpleNamespace(uid='win-1')

    def test_sanitize_state_whitelists_fields_and_kinds(self):
        self.assertIsNone(self.mod._sanitize_state(None))
        self.assertIsNone(self.mod._sanitize_state(['bad']))
        safe = self.mod._sanitize_state({
            'visible': True,
            'frozen': False,
            'readOnly': 1,  # non-bool rejected
            'inTable': True,
            'mode': 'source',
            'styleLabel': '  Heading\n  2  ',
            'insertLabel': 'Insert',
            'editLabel': 'Edit',
            'sourceLabel': 'Source',
            'doneLabel': 'Done',
            'active': ['bold', 'unknown', 42, 'link'],
            'disabled': ('undo', 'bogus'),
            'titles': {'bold': ' 加粗  (⌘B) ', 'nope': 'ignored', 'italic': ''},
            'extra': 'drop',
        })
        self.assertIs(safe['visible'], True)
        self.assertIs(safe['frozen'], False)
        self.assertNotIn('readOnly', safe)
        self.assertIs(safe['inTable'], True)
        self.assertEqual(safe['mode'], 'source')
        self.assertEqual(safe['styleLabel'], 'Heading 2')
        self.assertEqual(safe['active'], frozenset({'bold', 'link'}))
        self.assertEqual(safe['disabled'], frozenset({'undo'}))
        self.assertEqual(safe['titles'], {'bold': '加粗 (⌘B)'})
        self.assertNotIn('extra', safe)

        bad_mode = self.mod._sanitize_state({'mode': 'preview', 'styleLabel': 99})
        self.assertEqual(bad_mode, {})

    def test_palette_and_symbol_fallbacks(self):
        palette = self.mod._make_palette()
        light_ap = SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda names: 'NSAppearanceNameAqua')
        dark_ap = SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda names: 'NSAppearanceNameDarkAqua')
        self.assertEqual(palette['backdrop'].provider(light_ap).rgba, (0xFF, 0xFF, 0xFF, 1.0))
        self.assertEqual(palette['backdrop'].provider(dark_ap).rgba, (0x1E, 0x1E, 0x1F, 1.0))
        self.assertEqual(palette['surface'].provider(light_ap).rgba, (0xFF, 0xFF, 0xFF, 0.92))
        self.assertEqual(palette['surface'].provider(dark_ap).rgba, (0x28, 0x28, 0x2B, 0.92))
        self.assertEqual(palette['accent'].provider(dark_ap).rgba, (0x6B, 0x9D, 0xFF, 1.0))

        mod2, _ = _load_mocked_module(dynamic_colors=False, missing_symbols=('eraser', 'plus.rectangle'), cfg_error=True)
        self.assertEqual(mod2._make_palette()['surface'].rgba, (0xFF, 0xFF, 0xFF, 0.92))
        self.assertEqual(mod2._make_palette()['backdrop'].rgba, (0xFF, 0xFF, 0xFF, 1.0))
        img = mod2._make_symbol_image(('eraser', 'textformat.abc'), 'Clear')
        self.assertEqual(img.name, 'textformat.abc')
        self.assertTrue(img.template)
        self.assertIsNone(mod2._make_symbol_image((), 'Style'))
        self.assertIsNone(mod2._make_symbol_image(('eraser',), 'Missing'))
        self.assertEqual(mod2._estimate_text_width(''), 0.0)
        self.assertGreater(mod2._estimate_text_width('正文'), mod2._estimate_text_width('ab'))

    def test_hover_menu_intent_cancel_and_cooldown(self):
        opened = []
        ctrl = self.mod.install(self.browser, self.window, on_action=lambda k, x: opened.append(k))
        ctrl.sync({'visible': True, 'mode': 'edit'})
        insert_btn = ctrl.buttons['insert']
        style_btn = ctrl.buttons['style']

        # Matching token + hovered opens dropdown action
        insert_btn._hovered = True
        tok = ctrl._hover_menu_token
        ctrl._open_hover_menu(insert_btn, tok)
        self.assertEqual(opened, ['insert'])

        # Stale token after cancel does NOT open
        style_btn._hovered = True
        stale_tok = ctrl._hover_menu_token
        ctrl._cancel_hover_menu()
        ctrl._open_hover_menu(style_btn, stale_tok)
        self.assertEqual(opened, ['insert'])

        # Post-close cooldown blocks immediate re-schedule
        import time as _time
        ctrl._menu_closed_at = _time.monotonic()
        before = ctrl._hover_menu_token
        ctrl._schedule_hover_menu(style_btn)
        self.assertEqual(ctrl._hover_menu_token, before)

    def test_install_standalone_and_with_outline_host_and_idempotency(self):
        self.assertIsNone(self.mod.install(None))
        self.assertIsNone(self.mod.install(SimpleNamespace(window=None, webview=self.webview)))

        # Standalone install directly on ns_window
        ctrl = self.mod.install(self.browser, self.window, translate=lambda en, zh: zh, notify_web=True)
        self.assertIsNotNone(ctrl)
        self.assertTrue(ctrl.installed)
        self.assertIs(self.ns_window.contentView(), ctrl.host_view)
        self.assertTrue(ctrl.bar_view.isHidden())
        self.assertEqual(self.webview.frame(), _Rect(0, 0, 960, 640))
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('__nativeFormatAvailable=true', self.webview.evals[0][0])
        self.assertEqual(len(ctrl.buttons), len(self.mod.VALID_KINDS))
        self.assertFalse(ctrl.buttons['bold'].acceptsFirstResponder())

        # Re-install with notify_web=True (page reload) re-emits ready signal without re-wrapping
        self.assertIs(self.mod.install(self.browser, self.window, notify_web=True), ctrl)
        self.assertEqual(len(self.webview.evals), 2)
        self.assertTrue(ctrl.install_into_window())
        self.assertEqual(len(self.webview.evals), 3)

        # Uninstall restores webview and notifies web deactivation
        ctrl.uninstall()
        self.assertFalse(ctrl.installed)
        self.assertIs(self.ns_window.contentView(), self.webview)
        self.assertFalse(hasattr(self.window, '_native_format'))
        self.assertIn('__nativeFormatDeactivate', self.webview.evals[-1][0])
        ctrl.uninstall()  # idempotent

        # Install with active native_outline wraps split_view so the floating bar sits above both TOC & WKWebView
        outline = _FakeOutline(self.webview, installed=True)
        self.window._native_outline = outline
        ctrl2 = self.mod.install(self.browser, self.window, notify_web=True)
        self.assertIsNotNone(ctrl2)
        self.assertIs(self.ns_window.contentView(), ctrl2.host_view)
        self.assertIs(ctrl2.content_child, outline.split)
        ctrl2.uninstall()
        self.assertIs(self.ns_window.contentView(), outline.split)

    def test_install_rollback_on_failure_restores_all_views(self):
        # Case 1: setContentView_ raises while wrapping outline split_view -> restores split_view cleanly
        outline = _FakeOutline(self.webview, installed=True, accept_host=True)
        self.window._native_outline = outline
        orig_set_cv = self.ns_window.setContentView_
        calls = {'n': 0}

        def fail_first_cv(view):
            calls['n'] += 1
            if calls['n'] == 1:
                raise RuntimeError('setContentView fault')
            orig_set_cv(view)

        self.ns_window.setContentView_ = fail_first_cv
        with mock.patch.object(self.mod.logging, 'exception') as log_err:
            self.assertIsNone(self.mod.install(self.browser, self.window, notify_web=True))
            log_err.assert_called_once()
        self.assertFalse(hasattr(self.window, '_native_format'))
        self.assertIs(self.ns_window.contentView(), outline.split)
        self.assertEqual(self.webview.evals, [])

        # Case 2: standalone failure after setContentView_ (container old_content)
        delattr(self.window, '_native_outline')
        container = _FakeView()
        container.setFrame_(_Rect(0, 0, 800, 500))
        wv_rect = _Rect(4, 4, 792, 492)
        wv = _FakeWebView(wv_rect)
        wv.setAutoresizingMask_(18)
        container.addSubview_(wv)
        win = _FakeWindow(content_view=container)
        wv._window = win
        browser = SimpleNamespace(window=win, webview=wv)
        pywin = SimpleNamespace(uid='rb')
        ctrl = self.mod.MDPreviewFormatController.alloc().init().configure(browser, window=pywin, notify_web=True)
        pywin._native_format = browser._native_format = ctrl
        with mock.patch.object(ctrl, 'notify_web_ready', side_effect=RuntimeError('notify fail')), \
             mock.patch.object(self.mod.logging, 'exception'):
            self.assertFalse(ctrl.install_into_window())
        self.assertFalse(ctrl.installed)
        self.assertIs(win.contentView(), container)
        self.assertIs(wv.superview(), container)
        self.assertEqual(wv.frame(), wv_rect)
        self.assertEqual(wv.autoresizingMask(), 18)
        self.assertFalse(hasattr(pywin, '_native_format'))

        # Case 3: original contentView was None
        wv2 = _FakeWebView(_Rect(0, 0, 700, 480))
        win2 = _FakeWindow(content_view=None, layout_rect=_Rect(0, 0, 700, 480))
        browser2 = SimpleNamespace(window=win2, webview=wv2)
        pywin2 = SimpleNamespace(uid='rb-none')
        ctrl2 = self.mod.MDPreviewFormatController.alloc().init().configure(browser2, window=pywin2)
        pywin2._native_format = browser2._native_format = ctrl2
        with mock.patch.object(ctrl2, '_layout_host', side_effect=RuntimeError('layout fail')), \
             mock.patch.object(self.mod.logging, 'exception'):
            self.assertFalse(ctrl2.install_into_window())
        self.assertIsNone(win2.contentView())

        # Case 4: original contentView was webview directly
        wv3 = _FakeWebView(_Rect(0, 0, 700, 480))
        win3 = _FakeWindow(content_view=wv3)
        browser3 = SimpleNamespace(window=win3, webview=wv3)
        pywin3 = SimpleNamespace(uid='rb-wv')
        ctrl3 = self.mod.MDPreviewFormatController.alloc().init().configure(browser3, window=pywin3)
        pywin3._native_format = browser3._native_format = ctrl3
        with mock.patch.object(ctrl3, '_layout_host', side_effect=RuntimeError('layout fail')), \
             mock.patch.object(self.mod.logging, 'exception'):
            self.assertFalse(ctrl3.install_into_window())
        self.assertIs(win3.contentView(), wv3)

    def test_off_main_thread_install_buffers_sync_and_renders_states(self):
        self.env.thread_state.main = False
        ctrl = self.mod.install(self.browser, self.window)
        self.assertFalse(ctrl.installed)
        self.assertTrue(self.mod.sync(self.window, {
            'visible': True,
            'mode': 'edit',
            'inTable': True,
            'active': ['bold', 'ul'],
            'disabled': ['undo', 'outdent'],
            'styleLabel': 'Heading 2',
            'insertLabel': '插入',
            'editLabel': '编辑',
            'sourceLabel': '源码',
            'doneLabel': '完成',
            'titles': {'bold': '加粗 (⌘B)'},
        }))
        self.assertEqual(len(self.env.queued), 2)
        self.env.thread_state.main = True
        for fn, args in list(self.env.queued):
            fn(*args)

        self.assertTrue(ctrl.installed)
        self.assertFalse(ctrl.bar_view.isHidden())
        self.assertEqual(ctrl.bar_view.frame().size.height, 40.0)
        self.assertEqual(ctrl.bar_view.frame().origin.y, 554.0)
        self.assertAlmostEqual(
            ctrl.bar_view.frame().origin.x + ctrl.bar_view.frame().size.width / 2.0,
            480.0, delta=1.0,
        )
        self.assertEqual(self.webview.frame(), _Rect(0, 0, 960, 640))
        self.assertTrue(ctrl.buttons['bold']._is_on)
        self.assertFalse(ctrl.buttons['italic']._is_on)
        self.assertFalse(ctrl.buttons['undo'].isEnabled())
        self.assertTrue(ctrl.buttons['redo'].isEnabled())
        self.assertFalse(ctrl.buttons['addrow'].isHidden())
        self.assertFalse(ctrl._table_sep.isHidden())
        self.assertEqual(ctrl.buttons['style'].title(), 'Heading 2')
        self.assertEqual(ctrl.buttons['bold']._tooltip, '加粗 (⌘B)')
        self.assertEqual(ctrl.mode_control._labels, {0: '', 1: ''})
        self.assertEqual(ctrl.mode_control._images[0].name, 'textformat')
        self.assertEqual(ctrl.mode_control._images[1].name, 'chevron.left.forwardslash.chevron.right')
        self.assertEqual(ctrl.mode_control._tooltips, {0: '编辑', 1: '源码'})
        self.assertIsNone(ctrl.tools_scroll)
        self.assertIsNone(ctrl.done_button)
        self.assertEqual(len(ctrl.right_group.subviews()), 2)
        self.assertAlmostEqual(ctrl.right_group.frame().size.width,
                               ctrl.mode_control.frame().size.width + 19.0)

        # Narrow width compacts insert and folds lower-priority tools into overflow menu (no horizontal scroll)
        ctrl.host_view.setFrame_(_Rect(0, 0, 420, 640))
        self.assertTrue(ctrl._compact_insert)
        self.assertEqual(ctrl.buttons['insert'].title(), '')
        self.assertTrue(ctrl._overflow_kinds)
        self.assertFalse(ctrl.overflow_button.isHidden())
        self.assertIn('clear', ctrl._overflow_kinds)
        for kind in ctrl._overflow_kinds:
            self.assertTrue(ctrl.buttons[kind].isHidden())
        for kind, btn in ctrl.buttons.items():
            if not btn.isHidden():
                self.assertLessEqual(
                    btn.frame().origin.x + btn.frame().size.width,
                    ctrl.overflow_button.frame().origin.x + 1.0,
                )
        self.assertLessEqual(
            ctrl.tools_container.frame().origin.x + ctrl.tools_container.frame().size.width,
            ctrl.right_group.frame().origin.x + 0.5,
        )
        # Overflow menu builds native items and dispatches an enabled folded action
        ctrl.performOverflowMenu_(ctrl.overflow_button)
        folded_kind = next(k for k in ctrl._overflow_kinds if k not in ctrl._disabled)
        ctrl.performOverflowItem_(SimpleNamespace(tag=lambda: self.mod.KIND_LIST.index(folded_kind)))
        self.assertIn(f'__nativeFormatAction("{folded_kind}",', self.webview.evals[-1][0])

        # Source mode keeps the identical standard toolset (including clear) and hides only table buttons
        self.assertTrue(self.mod.sync(ctrl, {'mode': 'source', 'inTable': True, 'active': []}))
        self.assertTrue(ctrl.buttons['addrow'].isHidden())
        self.assertTrue(ctrl._table_sep.isHidden())
        self.assertEqual(ctrl.mode_control.selectedSegment(), 1)
        source_w = ctrl.bar_view.frame().size.width
        self.assertTrue(self.mod.sync(ctrl, {'mode': 'edit', 'inTable': False}))
        self.assertEqual(ctrl.bar_view.frame().size.width, source_w)
        # Restore narrow width check state for subsequent assertions
        self.assertTrue(self.mod.sync(ctrl, {'mode': 'source', 'inTable': True}))

        # Drawing hooks cover floating rounded pill, active pill, separator, appearance change.
        self.assertTrue(ctrl.host_view.clipsToBounds())
        self.assertTrue(ctrl.tools_container.clipsToBounds())
        self.env.rect_fills.clear()
        self.env.bezier_fills.clear()
        ctrl.bar_view.drawRect_(_Rect(0, -598, 420, 640))
        self.assertEqual(len(self.env.bezier_fills), 1)
        ctrl.bar_view.viewDidChangeEffectiveAppearance()
        self.assertTrue(ctrl.bar_view.needs_display)
        ctrl.separators[0][1].drawRect_(_Rect(0, 0, 1, 18))
        ctrl.buttons['bold']._is_on = True
        ctrl.buttons['bold'].drawRect_(_Rect(0, 0, 28, 28))
        self.assertEqual(len(self.env.bezier_fills), 2)
        self.assertGreaterEqual(len(self.env.rect_fills), 1)

        # Leaving editing hides bar and gives 100% height back to WKWebView
        self.assertTrue(self.mod.sync(self.window, {'visible': False}))
        self.assertTrue(ctrl.bar_view.isHidden())
        self.assertEqual(self.webview.frame(), _Rect(0, 0, 420, 640))

    def test_actions_guards_callbacks_and_stale_window_rejection(self):
        self.assertFalse(self.mod.sync(SimpleNamespace(), {'visible': True}))
        self.assertFalse(self.mod.sync(self.window, 'bad'))

        ctrl = self.mod.install(self.browser, self.window)
        self.mod.sync(self.window, {'visible': True, 'mode': 'edit', 'disabled': ['undo']})

        # Normal JS dispatch includes anchorX
        ctrl.performFormatAction_(ctrl.buttons['bold'])
        self.assertEqual(len(self.webview.evals), 1)
        self.assertIn('__nativeFormatAction("bold",', self.webview.evals[0][0])

        # Disabled or hidden button does not dispatch
        ctrl.performFormatAction_(ctrl.buttons['undo'])
        ctrl.performFormatAction_(ctrl.buttons['addrow'])
        ctrl.performFormatAction_(SimpleNamespace(tag=lambda: 999))
        self.assertEqual(len(self.webview.evals), 1)

        # Mode switch and Done dispatch JS
        ctrl.mode_control.setSelectedSegment_(1)
        ctrl.performModeChange_(ctrl.mode_control)
        self.assertIn('__nativeFormatSetMode("source")', self.webview.evals[-1][0])
        ctrl.mode_control.setSelectedSegment_(9)
        ctrl.performModeChange_(ctrl.mode_control)  # invalid segment ignored
        ctrl.performDone_(ctrl.done_button)
        self.assertIn('__nativeFormatDone()', self.webview.evals[-1][0])

        # Frozen blocks EVERYTHING including Done; readOnly blocks actions/mode but allows Done
        before = len(self.webview.evals)
        self.mod.sync(self.window, {'frozen': True})
        ctrl.performFormatAction_(ctrl.buttons['bold'])
        ctrl.performModeChange_(SimpleNamespace(selectedSegment=lambda: 0))
        ctrl.performDone_(ctrl.done_button)
        self.assertEqual(len(self.webview.evals), before)

        self.mod.sync(self.window, {'frozen': False, 'readOnly': True})
        ctrl.performFormatAction_(ctrl.buttons['bold'])
        ctrl.performModeChange_(SimpleNamespace(selectedSegment=lambda: 0))
        self.assertEqual(len(self.webview.evals), before)
        ctrl.performDone_(ctrl.done_button)
        self.assertEqual(len(self.webview.evals), before + 1)

        # Stale window guard rejects dispatch when webview belongs to a different window
        self.mod.sync(self.window, {'readOnly': False})
        self.webview._window = _FakeWindow()
        ctrl.performFormatAction_(ctrl.buttons['bold'])
        self.assertEqual(len(self.webview.evals), before + 1)
        self.webview._window = self.ns_window

        # Custom callbacks override JS evaluation
        events = []
        ctrl._on_action = lambda k, x: events.append(('action', k, x))
        ctrl._on_mode = lambda m: events.append(('mode', m))
        ctrl._on_done = lambda: events.append(('done',))
        ctrl.performFormatAction_(ctrl.buttons['bold'])
        ctrl.mode_control.setSelectedSegment_(0)
        ctrl.performModeChange_(ctrl.mode_control)
        ctrl.performDone_(ctrl.done_button)
        self.assertEqual([e[0] for e in events], ['action', 'mode', 'done'])
        self.assertEqual(events[0][1], 'bold')
        self.assertEqual(events[1][1], 'edit')

    def test_chrome_sync_forwards_format_payload_and_install_activates_after_outline(self):
        saved_chrome = sys.modules.pop('mdpreview_core.native_chrome', None)
        pkg = sys.modules.get('mdpreview_core')
        saved_chrome_attr = getattr(pkg, 'native_chrome', None) if pkg is not None else None
        try:
            fake_browser = SimpleNamespace(window=mock.Mock(), webview=mock.Mock())
            fake_browser.window.styleMask.return_value = 0
            fake_browser.window.title.return_value = 'doc.md'
            fake_browser.window.representedFilename.return_value = ''
            fake_cocoa = SimpleNamespace(BrowserView=SimpleNamespace(instances={'w1': fake_browser}))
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
            fake_fmt = SimpleNamespace(install=mock.Mock())
            fake_find = SimpleNamespace(install=mock.Mock())
            fake_modules = {
                'AppKit': fake_appkit,
                'Foundation': SimpleNamespace(
                    NSObject=_FakeNSObject, NSURL=mock.Mock(),
                    NSMakePoint=lambda *v: v, NSMakeRect=lambda *v: v, NSMakeSize=lambda *v: v,
                ),
                'PyObjCTools': SimpleNamespace(AppHelper=SimpleNamespace(callAfter=lambda fn: fn())),
                'objc': SimpleNamespace(python_method=lambda fn: fn),
                'webview.platforms.cocoa': fake_cocoa,
                'mdpreview_core.native_format': fake_fmt,
                'mdpreview_core.native_find': fake_find,
            }
            with mock.patch.dict(sys.modules, fake_modules):
                native_chrome = importlib.import_module('mdpreview_core.native_chrome')
                win = SimpleNamespace(uid='w1')

                def install_outline(b, w):
                    w._native_outline = SimpleNamespace(installed=True)

                native_chrome.install(win, on_installed=install_outline)
                fake_fmt.install.assert_called_once()
                fake_find.install.assert_called_once()

                # native_chrome.sync forwards {'format': ...} without mutating delegate titlebar
                delegate = mock.Mock()
                fmt_ctrl = mock.Mock()
                win._native_chrome_delegate = delegate
                win._native_format = fmt_ctrl
                self.assertTrue(native_chrome.sync(win, {'format': {'visible': True, 'mode': 'edit'}}))
                fmt_ctrl.sync.assert_called_once_with({'visible': True, 'mode': 'edit'})
                delegate.sync.assert_not_called()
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

    def test_rollback_when_set_right_pane_host_fails_before_content_host_assignment(self):
        # Case A: outline refuses set_right_pane_host(host) AND short-circuits old is host on rollback
        orig_frame = _Rect(221, 0, 739, 640)
        wv = _FakeWebView(orig_frame)
        wv.setAutoresizingMask_(18)
        win = _FakeWindow(content_view=None)
        browser = SimpleNamespace(window=win, webview=wv)
        pywin = SimpleNamespace(uid='fmt-rollback-shortcircuit')

        class _ShortCircuitOutline:
            def __init__(self, webview):
                self.installed = True
                self.content_host = webview
                self.sidebar = _FakeView().initWithFrame_(_Rect(0, 0, 220, 640))
                self.split_view = _FakeView().initWithFrame_(_Rect(0, 0, 960, 640))
                self.split_view.addSubview_(self.sidebar)
                self.split_view.addSubview_(webview)
                self.adjusted = 0
                self.split_view.adjustSubviews = lambda: setattr(self, 'adjusted', self.adjusted + 1)

            def right_pane_view(self):
                return self.content_host

            def set_right_pane_host(self, host):
                if host is self.content_host:
                    return True  # Buggy short-circuit without checking superview!
                return False  # Refuse format host

        outline = _ShortCircuitOutline(wv)
        pywin._native_outline = browser._native_outline = outline
        orig_set_cv = win.setContentView_
        calls = {'n': 0}

        def fail_first_cv(view):
            calls['n'] += 1
            if calls['n'] == 1:
                raise RuntimeError('setContentView fault')
            orig_set_cv(view)

        win.setContentView_ = fail_first_cv
        with mock.patch.object(self.mod.logging, 'exception'):
            self.assertIsNone(self.mod.install(browser, pywin))

        self.assertIs(wv.superview(), outline.split_view)
        self.assertEqual(outline.split_view.subviews(), [outline.sidebar, wv])
        self.assertEqual(wv.frame(), orig_frame)
        self.assertEqual(wv.autoresizingMask(), 18)
        self.assertIs(outline.content_host, wv)
        self.assertFalse(hasattr(pywin, '_native_format'))
        self.assertFalse(hasattr(browser, '_native_format'))

        # Case B: set_right_pane_host adds host to split_view then raises BEFORE assigning content_host
        wv2 = _FakeWebView(orig_frame)
        wv2.setAutoresizingMask_(18)
        browser2 = SimpleNamespace(window=_FakeWindow(), webview=wv2)
        pywin2 = SimpleNamespace(uid='fmt-rollback-partial-add')
        captured_host = []

        class _PartialAddOutline(_ShortCircuitOutline):
            def set_right_pane_host(self, host):
                if host is not wv2:
                    captured_host.append(host)
                    self.split_view.addSubview_(host)
                    raise RuntimeError('boom before content_host assignment')
                raise RuntimeError('rollback set_right_pane_host also failed')

        outline2 = _PartialAddOutline(wv2)
        pywin2._native_outline = browser2._native_outline = outline2
        browser2.window.setContentView_(outline2.split_view)
        orig_layout = self.mod.MDPreviewFormatController._layout_host

        def boom_layout(self_ctrl):
            captured_host.append(self_ctrl.host_view)
            raise RuntimeError('boom after attaching host')

        with mock.patch.object(self.mod.MDPreviewFormatController, '_layout_host', boom_layout), \
             mock.patch.object(self.mod.logging, 'exception'):
            self.assertIsNone(self.mod.install(browser2, pywin2))

        self.assertEqual(len(captured_host), 1)
        self.assertIsNone(captured_host[0].superview())
        self.assertIs(wv2.superview(), outline2.split_view)
        self.assertEqual(outline2.split_view.subviews(), [outline2.sidebar, wv2])
        self.assertEqual(wv2.frame(), orig_frame)
        self.assertEqual(wv2.autoresizingMask(), 18)
        self.assertIs(outline2.content_host, wv2)
        self.assertFalse(hasattr(pywin2, '_native_format'))
        self.assertFalse(hasattr(browser2, '_native_format'))

    def test_link_popover_sanitize_placement_toggle_and_callbacks(self):
        nf, _env = _load_mocked_module()
        safe = nf._sanitize_state({
            'visible': True,
            'mode': 'edit',
            'linkPopover': {'open': True, 'href': 'https://example.com', 'existing': True, 'token': 7},
        })
        self.assertEqual(safe['linkPopover'], {
            'open': True, 'href': 'https://example.com', 'existing': True, 'token': 7,
        })
        wv = _FakeWebView(_Rect(0, 0, 960, 640))
        win = _FakeWindow(content_view=wv, layout_rect=_Rect(0, 0, 960, 640))
        wv._window = win
        browser = SimpleNamespace(window=win, webview=wv)
        ctrl = nf.install(browser, translate=lambda en, zh: en)
        self.assertIsNotNone(ctrl)
        try:
            ctrl.sync({
                'visible': True,
                'mode': 'edit',
                'linkPopover': {'open': True, 'href': 'https://example.com', 'existing': True, 'token': 1},
            })
            panel = ctrl._link_popover_panel
            self.assertIsNotNone(panel)
            self.assertIs(panel.superview(), ctrl.host_view)
            # Popover must sit strictly below the floating toolbar pill (8pt gap)
            bar_y = ctrl.bar_view.frame().origin.y
            pop_top = panel.frame().origin.y + panel.frame().size.height
            self.assertLessEqual(pop_top, bar_y - 7.5)
            # Clicking Link button while popover is open toggles it closed and notifies web
            wv.evals.clear()
            ctrl.performFormatAction_(ctrl.buttons['link'])
            self.assertIsNone(ctrl._link_popover_panel)
            self.assertTrue(any('__nativeFormatLinkCancel' in js for js, _ in wv.evals))
            # Re-open and remove
            ctrl.sync({
                'visible': True,
                'mode': 'edit',
                'linkPopover': {'open': True, 'href': 'https://example.com', 'existing': True, 'token': 2},
            })
            wv.evals.clear()
            ctrl.performLinkRemove_(None)
            self.assertIsNone(ctrl._link_popover_panel)
            self.assertTrue(any('__nativeFormatLinkRemove' in js for js, _ in wv.evals))
        finally:
            ctrl.uninstall()

    def test_exit_animation_ordering_freezes_visuals_and_preserves_width(self):
        nf, _env = _load_mocked_module()
        wv = _FakeWebView(_Rect(0, 0, 1280, 640))
        win = _FakeWindow(content_view=wv, layout_rect=_Rect(0, 0, 1280, 640))
        win.isVisible = lambda: True
        wv._window = win
        browser = SimpleNamespace(window=win, webview=wv)
        ctrl = nf.install(browser, translate=lambda en, zh: en)
        self.assertIsNotNone(ctrl)

        events = []
        pending_completions = []

        class _AnimProxy:
            def __init__(self, target):
                self._target = target

            def setFrame_(self, rect):
                events.append(('anim_frame', rect))
                self._target.setFrame_(rect)

            def setAlphaValue_(self, alpha):
                events.append(('anim_alpha', float(alpha)))
                self._target.setAlphaValue_(alpha)

        def _fake_alpha(alpha):
            ctrl.bar_view._alpha = float(alpha)
            events.append(('setAlphaValue', float(alpha)))

        orig_set_hidden = ctrl.bar_view.setHidden_
        orig_set_frame = ctrl.bar_view.setFrame_

        def _tracked_set_hidden(flag):
            events.append(('setHidden', bool(flag)))
            orig_set_hidden(flag)

        def _tracked_set_frame(rect):
            events.append(('setFrame', rect))
            orig_set_frame(rect)

        ctrl.bar_view._alpha = 1.0
        ctrl.bar_view.setAlphaValue_ = _fake_alpha
        ctrl.bar_view.alphaValue = lambda: ctrl.bar_view._alpha
        ctrl.bar_view.setHidden_ = _tracked_set_hidden
        ctrl.bar_view.setFrame_ = _tracked_set_frame
        ctrl.bar_view.animator = lambda: _AnimProxy(ctrl.bar_view)

        def _fake_animate(duration, run, completion=None, *, allow_animate=True, curve=None):
            events.append(('animate_start', float(duration)))
            run(True)
            if callable(completion):
                pending_completions.append(completion)
            return True

        try:
            with mock.patch.object(nf.native_motion, 'animate', side_effect=_fake_animate), \
                 mock.patch.object(nf.native_motion, 'reset_layer_slide',
                                   side_effect=lambda _v: events.append(('reset_layer_slide', True))):
                # 1. Enter edit mode inside a table with bold active.
                ctrl.sync({
                    'visible': True,
                    'mode': 'edit',
                    'readOnly': False,
                    'inTable': True,
                    'active': ['bold'],
                    'styleLabel': 'Heading 2',
                })
                while pending_completions:
                    pending_completions.pop(0)()
                shown_width = float(ctrl.bar_view.frame().size.width)
                shown_y = float(ctrl.bar_view.frame().origin.y)
                self.assertFalse(ctrl.bar_view.isHidden())
                self.assertTrue(ctrl.buttons['bold'].isEnabled())
                self.assertTrue(ctrl.buttons['bold']._is_on)
                self.assertFalse(ctrl.buttons['addrow'].isHidden())

                events.clear()
                # 2. Exit edit mode with cleared/disabled payload.
                ctrl.sync({
                    'visible': False,
                    'mode': 'edit',
                    'readOnly': True,
                    'inTable': False,
                    'active': [],
                    'styleLabel': 'Body',
                })
                # Outgoing toolbar keeps its frozen visual state until fade completes.
                self.assertTrue(ctrl._bar_animating)
                self.assertFalse(ctrl.bar_view.isHidden())
                self.assertTrue(ctrl.buttons['bold'].isEnabled())
                self.assertTrue(ctrl.buttons['bold']._is_on)
                self.assertFalse(ctrl.buttons['addrow'].isHidden())
                self.assertEqual(ctrl.buttons['style'].title(), 'Heading 2')

                # 4. Hide frame preserves current pill width (including table tools) + dy=+8.0.
                anim_frames = [rect for kind, rect in events if kind == 'anim_frame']
                self.assertTrue(anim_frames)
                self.assertAlmostEqual(float(anim_frames[-1].size.width), shown_width, places=1)
                self.assertAlmostEqual(float(anim_frames[-1].origin.y), shown_y + 8.0, places=1)

                # 3. Follow-up sync mid-hide must not mutate button visuals.
                ctrl.sync({
                    'visible': False,
                    'readOnly': True,
                    'disabled': ['bold'],
                    'inTable': False,
                    'active': [],
                })
                self.assertTrue(ctrl.buttons['bold'].isEnabled())
                self.assertTrue(ctrl.buttons['bold']._is_on)
                self.assertFalse(ctrl.buttons['addrow'].isHidden())

                # Complete hide animation -> setHidden(True) strictly precedes reset/alpha(1.0)/frame.
                events.clear()
                self.assertEqual(len(pending_completions), 1)
                pending_completions.pop(0)()
                hide_idx = events.index(('setHidden', True))
                reset_idx = events.index(('reset_layer_slide', True))
                alpha_idx = events.index(('setAlphaValue', 1.0))
                self.assertLess(hide_idx, reset_idx)
                self.assertLess(hide_idx, alpha_idx)
                frame_after_hide = [i for i, (k, _v) in enumerate(events) if k == 'setFrame']
                self.assertTrue(frame_after_hide)
                self.assertGreater(frame_after_hide[0], hide_idx)

                # After completion, deferred visual state is applied while hidden.
                self.assertFalse(ctrl._bar_animating)
                self.assertTrue(ctrl.bar_view.isHidden())
                self.assertFalse(ctrl.buttons['bold'].isEnabled())
                self.assertFalse(ctrl.buttons['bold']._is_on)
                self.assertTrue(ctrl.buttons['addrow'].isHidden())
                self.assertEqual(ctrl.buttons['style'].title(), 'Body')

                # 5. Non-animated hide also hides strictly before resetting layer/alpha.
                win.isVisible = lambda: False
                ctrl.sync({'visible': True, 'mode': 'edit', 'readOnly': False})
                events.clear()
                ctrl.sync({'visible': False, 'readOnly': True})
                hide_idx = events.index(('setHidden', True))
                reset_idx = events.index(('reset_layer_slide', True))
                alpha_idx = events.index(('setAlphaValue', 1.0))
                self.assertLess(hide_idx, reset_idx)
                self.assertLess(hide_idx, alpha_idx)
        finally:
            ctrl.uninstall()


@unittest.skipUnless(sys.platform == 'darwin', 'macOS AppKit required')
class NativeFormatRealAppKitSmokeTests(unittest.TestCase):
    """Silent offscreen AppKit + WKWebView smoke test with native_outline right-pane host."""

    def test_glass_menu_measures_long_localized_titles_and_respects_host(self):
        import AppKit
        from mdpreview_core import native_format

        title = 'Decrease indent (lists and quotes)'
        entry = ('overflow', 0, title, None, False, True, 12.5, 0.0)
        font = AppKit.NSFont.systemFontOfSize_weight_(12.5, 0.0)
        text_width = AppKit.NSString.stringWithString_(title).sizeWithAttributes_(
            {AppKit.NSFontAttributeName: font}).width
        width = native_format._glass_menu_width([entry], 188.0, 30.0, 680.0)
        self.assertGreaterEqual(width, text_width + 50.0)
        self.assertLessEqual(width, 664.0)
        self.assertEqual(native_format._glass_menu_width([entry], 188.0, 30.0, 120.0), 104.0)

    def test_real_appkit_outline_plus_format_right_pane_lifecycle(self):
        try:
            import AppKit
            import Foundation
            import WebKit
            from mdpreview_core import native_format, native_outline
        except Exception as exc:
            self.skipTest(f'AppKit/WebKit unavailable: {exc}')

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)

        rect = Foundation.NSMakeRect(0.0, 0.0, 1000.0, 640.0)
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
        pywin = SimpleNamespace(uid='smoke-fmt')
        outline_ctrl = None
        fmt_ctrl = None
        try:
            outline_ctrl = native_outline.install(browser, pywin)
            self.assertIsNotNone(outline_ctrl)
            self.assertTrue(outline_ctrl.installed)

            fmt_ctrl = native_format.install(browser, pywin, notify_web=False)
            self.assertIsNotNone(fmt_ctrl)
            self.assertTrue(fmt_ctrl.installed)
            self.assertIs(ns_win.contentView(), fmt_ctrl.host_view)
            self.assertIs(fmt_ctrl.content_child, outline_ctrl.split_view)
            self.assertTrue(fmt_ctrl.bar_view.isHidden())
            self.assertAlmostEqual(outline_ctrl.split_view.frame().size.height, 640.0, delta=1.0)

            # Open outline sidebar AND enter editing mode -> floating pill spans window above BOTH TOC & WKWebView
            self.assertTrue(native_outline.sync(pywin, {
                'headings': [{'id': 'h1', 'text': 'Intro', 'level': 1}],
                'sidebar': True,
            }))
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.30))
            self.assertTrue(native_format.sync(pywin, {
                'visible': True,
                'mode': 'edit',
                'inTable': True,
                'active': ['bold'],
                'styleLabel': 'Heading 1',
            }))
            self.assertFalse(fmt_ctrl.bar_view.isHidden())
            host_w = float(fmt_ctrl.host_view.frame().size.width)
            self.assertAlmostEqual(outline_ctrl.sidebar.frame().size.width,
                                   native_outline.DEFAULT_SIDEBAR_WIDTH, delta=1.0)
            self.assertAlmostEqual(float(outline_ctrl.split_view.frame().size.height), 640.0, delta=1.0)
            self.assertAlmostEqual(float(outline_ctrl.sidebar.frame().size.height), 640.0, delta=1.0)
            self.assertAlmostEqual(float(webview.frame().size.height), 640.0, delta=1.0)
            self.assertAlmostEqual(float(fmt_ctrl.bar_view.frame().size.height), native_format.BAR_HEIGHT, delta=0.5)
            self.assertAlmostEqual(
                float(fmt_ctrl.bar_view.frame().origin.x + fmt_ctrl.bar_view.frame().size.width / 2.0),
                host_w / 2.0, delta=1.0,
            )
            self.assertFalse(fmt_ctrl.buttons['addrow'].isHidden())

            # Resize window narrower -> split view stays full height, pill folds tools cleanly
            ns_win.setFrame_display_(Foundation.NSMakeRect(0.0, 0.0, 520.0, 540.0), False)
            narrow_host_w = float(fmt_ctrl.host_view.frame().size.width)
            narrow_host_h = float(fmt_ctrl.host_view.frame().size.height)
            self.assertAlmostEqual(float(outline_ctrl.split_view.frame().size.height),
                                   narrow_host_h, delta=1.0)
            self.assertAlmostEqual(float(fmt_ctrl.bar_view.frame().size.height), native_format.BAR_HEIGHT, delta=0.5)
            self.assertAlmostEqual(
                float(fmt_ctrl.bar_view.frame().origin.x + fmt_ctrl.bar_view.frame().size.width / 2.0),
                narrow_host_w / 2.0, delta=1.0,
            )
            self.assertIsNone(fmt_ctrl.tools_scroll)
            self.assertTrue(fmt_ctrl._overflow_kinds)
            self.assertFalse(fmt_ctrl.overflow_button.isHidden())

            # Switch to source mode -> keeps identical standard toolset (clear visible) and hides table controls
            self.assertTrue(native_format.sync(pywin, {'mode': 'edit', 'inTable': False}))
            edit_pill_w = float(fmt_ctrl.bar_view.frame().size.width)
            self.assertTrue(native_format.sync(pywin, {'mode': 'source'}))
            self.assertEqual(float(fmt_ctrl.bar_view.frame().size.width), edit_pill_w)
            self.assertTrue(fmt_ctrl.buttons['addrow'].isHidden())
            self.assertEqual(fmt_ctrl.mode_control.selectedSegment(), 1)

            # Exit editing -> bar fades out smoothly and split view / TOC / WKWebView reclaim full height
            self.assertTrue(native_format.sync(pywin, {'visible': False}))
            for _ in range(20):
                Foundation.NSRunLoop.currentRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.05))
                if fmt_ctrl.bar_view.isHidden():
                    break
            self.assertTrue(fmt_ctrl.bar_view.isHidden())
            self.assertAlmostEqual(float(outline_ctrl.split_view.frame().size.height),
                                   float(fmt_ctrl.host_view.frame().size.height), delta=1.0)

            # Uninstall format restores split_view to ns_win; uninstall outline restores webview
            fmt_ctrl.uninstall()
            self.assertIs(ns_win.contentView(), outline_ctrl.split_view)
            outline_ctrl.uninstall()
            self.assertIs(ns_win.contentView(), webview)
        finally:
            if fmt_ctrl is not None and fmt_ctrl.installed:
                fmt_ctrl.uninstall()
            if outline_ctrl is not None and outline_ctrl.installed:
                outline_ctrl.uninstall()
            ns_win.close()

    def test_real_appkit_failed_set_right_pane_host_rollback_no_blank_view_no_orphans(self):
        try:
            import AppKit
            import Foundation
            import WebKit
            from mdpreview_core import native_format, native_outline
        except Exception as exc:
            self.skipTest(f'AppKit/WebKit unavailable: {exc}')

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)

        rect = Foundation.NSMakeRect(0.0, 0.0, 1000.0, 640.0)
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
        pywin = SimpleNamespace(uid='smoke-fmt-rollback')
        outline_ctrl = None
        try:
            outline_ctrl = native_outline.install(browser, pywin)
            self.assertIsNotNone(outline_ctrl)
            self.assertTrue(native_outline.sync(pywin, {'sidebar': True}))
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.30))
            orig_frame = webview.frame()
            orig_mask = int(webview.autoresizingMask())

            # Inject fault after attaching floating host to verify full real-AppKit rollback
            with mock.patch.object(native_format.MDPreviewFormatController, '_layout_host',
                                   side_effect=RuntimeError('injected layout failure')), \
                 mock.patch.object(native_format.logging, 'exception'):
                res = native_format.install(browser, pywin, notify_web=False)
            self.assertIsNone(res)

            # Verify no blank view, no orphan host in NSSplitView, original frame/mask/owner restored
            self.assertIs(webview.superview(), outline_ctrl.split_view)
            self.assertEqual(list(outline_ctrl.split_view.subviews()), [webview, outline_ctrl.sidebar])
            self.assertIs(outline_ctrl.right_pane_view(), webview)
            self.assertIs(webview.window(), ns_win)
            self.assertAlmostEqual(float(webview.frame().origin.x), float(orig_frame.origin.x), delta=1.0)
            self.assertAlmostEqual(float(webview.frame().size.width), float(orig_frame.size.width), delta=1.0)
            self.assertAlmostEqual(float(webview.frame().size.height), float(orig_frame.size.height), delta=1.0)
            self.assertIs(ns_win.contentView(), outline_ctrl.split_view)
            self.assertFalse(hasattr(pywin, '_native_format'))
            self.assertFalse(hasattr(browser, '_native_format'))
        finally:
            if outline_ctrl is not None and outline_ctrl.installed:
                outline_ctrl.uninstall()
            ns_win.close()

    def test_real_appkit_format_bar_clips_to_bounds_and_does_not_occlude_webview_or_find(self):
        """Regression for macOS 14+/26 clipsToBounds=False blank body/find compositor occlusion."""
        try:
            import time
            import AppKit
            import Foundation
            import Quartz
            import WebKit
            from mdpreview_core import native_find, native_format, native_outline
        except Exception as exc:
            self.skipTest(f'AppKit/WebKit/Quartz unavailable: {exc}')

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)

        rect = Foundation.NSMakeRect(0.0, 0.0, 900.0, 680.0)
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
        webview.loadHTMLString_baseURL_(
            '<!doctype html><html><body style="margin:0;background:#ffe0e0;color:#111;font:36px sans-serif;padding:40px">'
            '<h1>Visible Document Body</h1></body></html>',
            None,
        )
        ns_win.orderBack_(None)

        def pump(sec=0.12):
            end = time.time() + sec
            rl = Foundation.NSRunLoop.currentRunLoop()
            while time.time() < end:
                rl.runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.01))

        def assert_bar_backing_bounded(bar_view):
            layer = bar_view.layer() if hasattr(bar_view, 'layer') else None
            if layer is None:
                return
            for sub in (layer.sublayers() or ()):
                if 'ContentLayer' in str(sub.className()):
                    lf = sub.frame()
                    # Allow small halo for the floating pill's drop shadow (well inside the 8pt margin)
                    self.assertGreaterEqual(float(lf.origin.y), -8.0)
                    self.assertLessEqual(float(lf.size.height), native_format.BAR_BAND_HEIGHT)

        def sample_window_rgb():
            cgimg = Quartz.CGWindowListCreateImage(
                Quartz.CGRectNull,
                Quartz.kCGWindowListOptionIncludingWindow,
                ns_win.windowNumber(),
                Quartz.kCGWindowImageBoundsIgnoreFraming,
            )
            if cgimg is None:
                return None
            rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(cgimg)
            w, h = rep.pixelsWide(), rep.pixelsHigh()
            if w <= 0 or h <= 0:
                return None
            body = rep.colorAtX_y_(int(w * 0.6), int(h * 0.5))
            find_px = rep.colorAtX_y_(int(w * 0.85), int(h * 0.19))
            return (
                (body.redComponent(), body.greenComponent(), body.blueComponent()),
                (find_px.redComponent(), find_px.greenComponent(), find_px.blueComponent()),
            )

        browser = SimpleNamespace(window=ns_win, webview=webview)
        pywin = SimpleNamespace(uid='smoke-fmt-compositor')
        outline_ctrl = fmt_ctrl = find_ctrl = None
        try:
            pump(0.6)
            outline_ctrl = native_outline.install(browser, pywin, notify_web=False)
            fmt_ctrl = native_format.install(browser, pywin, notify_web=False)
            find_ctrl = native_find.install(browser, window=pywin, notify_web=False)
            self.assertTrue(outline_ctrl.installed and fmt_ctrl.installed and find_ctrl.installed)
            if hasattr(fmt_ctrl.host_view, 'clipsToBounds'):
                self.assertTrue(fmt_ctrl.host_view.clipsToBounds())
            if hasattr(outline_ctrl.sidebar, 'clipsToBounds'):
                self.assertTrue(outline_ctrl.sidebar.clipsToBounds())
            # Format bar sits above split_view in host_view; Find & Replace docks in the upper sidebar above TOC
            subs = list(fmt_ctrl.host_view.subviews())
            self.assertIs(subs[0], outline_ctrl.split_view)
            self.assertIs(subs[-1], fmt_ctrl.bar_view)
            self.assertIs(find_ctrl.overlay.superview(), outline_ctrl.sidebar)

            self.assertTrue(native_outline.sync(pywin, {'sidebar': True, 'headings': [{'id': 'h1', 'text': 'Doc', 'level': 1}]}))
            pump(0.15)
            reading_rgb = sample_window_rgb()

            # Enter editing: bar appears and WKWebView resizes; bar backing layer MUST NOT bleed over WKWebView
            self.assertTrue(native_format.sync(pywin, {'visible': True, 'mode': 'edit', 'styleLabel': 'Heading 1'}))
            pump(0.15)
            assert_bar_backing_bounded(fmt_ctrl.bar_view)
            editing_rgb = sample_window_rgb()

            # Open Find while editing (below the titlebar + floating glass toolbar)
            self.assertTrue(native_find.sync(pywin, {'visible': True, 'query': 'Visible', 'countText': '1/1', 'hasMatches': True, 'topOffset': 92, 'focus': 'find'}))
            pump(0.15)
            assert_bar_backing_bounded(fmt_ctrl.bar_view)
            find_rgb = sample_window_rgb()

            # Close Find while still editing -> body remains visible
            self.assertTrue(native_find.sync(pywin, {'visible': False}))
            pump(0.15)
            assert_bar_backing_bounded(fmt_ctrl.bar_view)
            find_closed_rgb = sample_window_rgb()

            # Exit editing -> body remains visible
            self.assertTrue(native_format.sync(pywin, {'visible': False}))
            pump(0.15)
            exit_rgb = sample_window_rgb()

            # When WindowServer screen capture is permitted, assert real compositor pixels stay non-white (pink #ffe0e0)
            if reading_rgb is not None and reading_rgb[0][1] < 0.94:
                for label, sample in (
                    ('editing', editing_rgb),
                    ('find', find_rgb),
                    ('find_closed', find_closed_rgb),
                    ('exit_edit', exit_rgb),
                ):
                    self.assertIsNotNone(sample, label)
                    body_rgb = sample[0]
                    self.assertLess(body_rgb[1], 0.94, f'WKWebView body occluded/blank in {label}: {body_rgb}')
                self.assertEqual(outline_ctrl._top_panel_height, 0.0)
        finally:
            if find_ctrl is not None and find_ctrl.installed:
                find_ctrl.uninstall()
            if fmt_ctrl is not None and fmt_ctrl.installed:
                fmt_ctrl.uninstall()
            if outline_ctrl is not None and outline_ctrl.installed:
                outline_ctrl.uninstall()
            ns_win.close()

    def test_native_motion_wraps_non_void_completion_handler(self):
        """Regression for P0 glass-menu crash: completion returning a tuple must not propagate to AppKit."""
        from mdpreview_core import native_motion

        captured = {}

        class _FakeCtx:
            @classmethod
            def runAnimationGroup_completionHandler_(cls, group, completion):
                captured['completion'] = completion
                if callable(completion):
                    captured['ret'] = completion()

        orig_ak = native_motion.AK
        try:
            class _FakeAK:
                NSAnimationContext = _FakeCtx
            native_motion.AK = _FakeAK
            called = []
            native_motion.animate(
                0.15,
                lambda _use_anim: None,
                lambda: (called.append(True), 'non-none-tuple'),
                allow_animate=True,
            )
            self.assertEqual(called, [True])
            self.assertIsNone(captured.get('ret'))
        finally:
            native_motion.AK = orig_ak

    def test_native_motion_swallows_callback_exceptions_for_objc_boundary(self):
        """Exceptions inside NSAnimationContext group/completion must not escape into ObjC runloop."""
        from unittest.mock import patch
        from mdpreview_core import native_motion

        class _FakeGroupCtx:
            def setDuration_(self, _d):
                pass

        class _FakeCtx:
            @classmethod
            def runAnimationGroup_completionHandler_(cls, group, completion):
                cls.group_ret = group(_FakeGroupCtx())
                cls.comp_ret = completion()

        orig_ak = native_motion.AK
        try:
            class _FakeAK:
                NSAnimationContext = _FakeCtx
            native_motion.AK = _FakeAK

            def _boom_run(_use_anim):
                raise RuntimeError('view destroyed during animation')

            def _boom_done():
                raise RuntimeError('view destroyed at completion')

            with patch.object(native_motion.logger, 'exception') as log_exc:
                native_motion.animate(0.15, _boom_run, _boom_done, allow_animate=True)
                self.assertEqual(log_exc.call_count, 2)
            self.assertIsNone(_FakeCtx.group_ret)
            self.assertIsNone(_FakeCtx.comp_ret)
        finally:
            native_motion.AK = orig_ak


if __name__ == '__main__':
    unittest.main()
