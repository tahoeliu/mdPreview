"""Unit tests (mocked AppKit) and silent real-AppKit smoke tests for native_find."""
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
        self._wants_layer = False
        self._flipped = False
        self.needs_display = False
        self._posts_frame_changed = False

    def initWithFrame_(self, rect):
        self._frame = rect
        return self

    def frame(self):
        return self._frame

    def setFrame_(self, rect):
        self._frame = rect
        if self._posts_frame_changed and _ACTIVE_NC[0] is not None:
            _ACTIVE_NC[0].post('NSViewFrameDidChangeNotification', self)

    def bounds(self):
        return _Rect(0, 0, self._frame.size.width, self._frame.size.height)

    def setPostsFrameChangedNotifications_(self, flag):
        self._posts_frame_changed = bool(flag)

    def convertRect_fromView_(self, rect, from_view):
        if from_view is None or from_view is self:
            return _Rect(rect.origin.x, rect.origin.y, rect.size.width, rect.size.height)
        x, y = float(rect.origin.x), float(rect.origin.y)
        cur = from_view
        while cur is not None and cur is not self:
            x += float(cur._frame.origin.x)
            y += float(cur._frame.origin.y)
            cur = cur._superview
        if cur is not self:
            raise ValueError('from_view is not a descendant of host')
        return _Rect(x, y, rect.size.width, rect.size.height)

    def isFlipped(self):
        return self._flipped

    def addSubview_(self, view):
        if view not in self._subviews:
            self._subviews.append(view)
        view._superview = self

    def addSubview_positioned_relativeTo_(self, view, _pos, _rel):
        self.addSubview_(view)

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

    def setAutoresizingMask_(self, mask):
        self._autoresizing = mask

    def setAccessibilityLabel_(self, label):
        self._a11y = label

    def setWantsLayer_(self, flag):
        self._wants_layer = bool(flag)

    def setNeedsDisplay_(self, flag):
        self.needs_display = bool(flag)

    def isDescendantOf_(self, other):
        cur = self
        while cur is not None:
            if cur is other:
                return True
            cur = cur._superview
        return False

    def performKeyEquivalent_(self, event):
        return False


class _FakeControl(_FakeView):
    def __init__(self):
        super().__init__()
        self._string = ''
        self._placeholder = ''
        self._title = ''
        self._tooltip = ''
        self._enabled = True
        self._font = None
        self._color = None
        self._delegate = None
        self._target = None
        self._action = None
        self._image = None
        self._bordered = True
        self._bezel = None
        self._tint = None
        self._alignment = None
        self._selectable = True
        self._editor = SimpleNamespace(selected_all=0, selectAll_=None)
        self._editor.selectAll_ = lambda _s: setattr(self._editor, 'selected_all', self._editor.selected_all + 1)

    @classmethod
    def labelWithString_(cls, text):
        inst = cls()
        inst._string = str(text)
        return inst

    def stringValue(self):
        return self._string

    def setStringValue_(self, value):
        self._string = str(value)

    def setPlaceholderString_(self, text):
        self._placeholder = str(text)

    def setTitle_(self, text):
        self._title = str(text)

    def setToolTip_(self, text):
        self._tooltip = str(text)

    def setEnabled_(self, flag):
        self._enabled = bool(flag)

    def isEnabled(self):
        return self._enabled

    def setFont_(self, font):
        self._font = font

    def setTextColor_(self, color):
        self._color = color

    def setDelegate_(self, delegate):
        self._delegate = delegate

    def setTarget_(self, target):
        self._target = target

    def setAction_(self, action):
        self._action = action

    def setImage_(self, img):
        self._image = img

    def setBordered_(self, flag):
        self._bordered = bool(flag)

    def setBezelStyle_(self, style):
        self._bezel = style

    def setContentTintColor_(self, color):
        self._tint = color

    def setAlignment_(self, alignment):
        self._alignment = alignment

    def setSelectable_(self, flag):
        self._selectable = bool(flag)

    def currentEditor(self):
        return self._editor


class _FakeSearchField(_FakeControl):
    def __init__(self):
        super().__init__()
        self.sends_immediately = None
        self.sends_whole = None

    def setSendsSearchStringImmediately_(self, flag):
        self.sends_immediately = bool(flag)

    def setSendsWholeSearchString_(self, flag):
        self.sends_whole = bool(flag)


class _FakePath:
    def __init__(self, rect, rx, ry):
        self.rect, self.rx, self.ry = rect, rx, ry
        self.filled = 0
        self.stroked = 0
        self.line_width = 0.0

    def fill(self):
        self.filled += 1

    def setLineWidth_(self, w):
        self.line_width = float(w)

    def stroke(self):
        self.stroked += 1


class _FakeColor:
    def __init__(self, rgba=None, provider=None):
        self.rgba = rgba
        self.provider = provider
        self.fills = 0
        self.strokes = 0

    def setFill(self):
        self.fills += 1

    def setStroke(self):
        self.strokes += 1


class _FakeWindow:
    def __init__(self, width=900.0, height=700.0):
        self._content = _FakeView().initWithFrame_(_Rect(0, 0, width, height))
        self._first_responder = None

    def contentView(self):
        return self._content

    def firstResponder(self):
        return self._first_responder

    def makeFirstResponder_(self, responder):
        self._first_responder = responder
        return True


class _FakeWebView(_FakeView):
    def __init__(self, width=900.0, height=700.0):
        super().__init__()
        self._frame = _Rect(0, 0, width, height)
        self.scripts = []

    def evaluateJavaScript_completionHandler_(self, script, handler):
        self.scripts.append(script)
        if callable(handler):
            handler(None, None)


_ACTIVE_NC = [None]


class _FakeNotificationCenter:
    def __init__(self):
        self.observers = []

    def addObserver_selector_name_object_(self, observer, selector, name, obj):
        self.observers.append((observer, selector, name, obj))

    def removeObserver_name_object_(self, observer, name, obj):
        self.observers = [
            entry for entry in self.observers
            if not (entry[0] is observer and entry[2] == name and entry[3] is obj)
        ]

    def removeObserver_(self, observer):
        self.observers = [entry for entry in self.observers if entry[0] is not observer]

    def post(self, name, obj):
        for observer, selector, obs_name, obs_obj in list(self.observers):
            if obs_name == name and (obs_obj is None or obs_obj is obj):
                getattr(observer, selector.replace(':', '_'))(SimpleNamespace(name=name, object=lambda o=obj: o))


def _load_mocked_module(with_notifications=False):
    paths_created = []
    app_event = [None]
    scheduled = []
    is_main = [True]
    nc = _FakeNotificationCenter() if with_notifications else None
    _ACTIVE_NC[0] = nc

    fake_ak = SimpleNamespace(
        NSView=_FakeView,
        NSButton=_FakeControl,
        NSTextField=_FakeControl,
        NSSearchField=_FakeSearchField,
        NSImage=SimpleNamespace(
            imageWithSystemSymbolName_accessibilityDescription_=lambda sym, desc: f'sym:{sym}:{desc}',
        ),
        NSFont=SimpleNamespace(
            systemFontOfSize_weight_=lambda sz, wt: ('sys', sz, wt),
            monospacedDigitSystemFontOfSize_weight_=lambda sz, wt: ('mono', sz, wt),
        ),
        NSFontWeightRegular=0.0,
        NSFontWeightMedium=0.23,
        NSViewMinXMargin=1,
        NSViewMinYMargin=8,
        NSWindowAbove=1,
        NSBezelStyleRounded=1,
        NSTextAlignmentRight=2,
        NSEventModifierFlagShift=1 << 17,
        NSEventModifierFlagControl=1 << 18,
        NSEventModifierFlagOption=1 << 19,
        NSEventModifierFlagCommand=1 << 20,
        NSColor=SimpleNamespace(
            colorWithSRGBRed_green_blue_alpha_=lambda r, g, b, a: _FakeColor((r, g, b, a)),
            colorWithName_dynamicProvider_=lambda _n, fn: _FakeColor(provider=fn),
        ),
        NSBezierPath=SimpleNamespace(
            bezierPathWithRoundedRect_xRadius_yRadius_=lambda r, rx, ry: (
                paths_created.append(_FakePath(r, rx, ry)) or paths_created[-1]
            ),
        ),
        NSApp=SimpleNamespace(currentEvent=lambda: app_event[0]),
    )
    if with_notifications:
        fake_ak.NSViewFrameDidChangeNotification = 'NSViewFrameDidChangeNotification'
    fake_foundation = SimpleNamespace(
        NSMakeRect=lambda x, y, w, h: _Rect(x, y, w, h),
        NSObject=_FakeNSObject,
        NSThread=SimpleNamespace(isMainThread=lambda: is_main[0]),
    )
    if with_notifications:
        fake_foundation.NSNotificationCenter = SimpleNamespace(defaultCenter=lambda: nc)
    fake_apphelper = SimpleNamespace(
        callAfter=lambda fn, *args: scheduled.append((fn, args)),
    )
    fake_objc = SimpleNamespace(
        python_method=lambda fn: fn,
        super=lambda cls, inst: super(cls, inst),
    )

    saved = {k: sys.modules.get(k) for k in ('AppKit', 'Foundation', 'PyObjCTools', 'PyObjCTools.AppHelper', 'objc', 'mdpreview_core.native_find')}
    pkg = sys.modules.get('mdpreview_core')
    saved_attr = getattr(pkg, 'native_find', None) if pkg is not None else None
    sys.modules['AppKit'] = fake_ak
    sys.modules['Foundation'] = fake_foundation
    sys.modules['PyObjCTools'] = SimpleNamespace(AppHelper=fake_apphelper)
    sys.modules['PyObjCTools.AppHelper'] = fake_apphelper
    sys.modules['objc'] = fake_objc
    sys.modules.pop('mdpreview_core.native_find', None)
    mod = importlib.import_module('mdpreview_core.native_find')

    def restore():
        _ACTIVE_NC[0] = None
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
        pkg_after = sys.modules.get('mdpreview_core')
        if pkg_after is not None:
            if saved_attr is not None:
                pkg_after.native_find = saved_attr
            elif hasattr(pkg_after, 'native_find'):
                delattr(pkg_after, 'native_find')

    return mod, paths_created, app_event, scheduled, is_main, restore


class NativeFindMockedTests(unittest.TestCase):
    def setUp(self):
        self.mod, self.paths, self.app_event, self.scheduled, self.is_main, self._restore = _load_mocked_module()

    def tearDown(self):
        self._restore()

    def _make_browser(self, width=900.0, height=700.0, attach=True):
        win = _FakeWindow(width, height)
        wv = _FakeWebView(width, height)
        if attach:
            win.contentView().addSubview_(wv)
        return SimpleNamespace(window=win, webview=wv)

    def test_sanitize_state_and_helpers(self):
        self.assertIsNone(self.mod._sanitize_state('bad'))
        safe = self.mod._sanitize_state({
            'visible': True,
            'source': False,
            'hasMatches': 1,  # non-bool ignored
            'selectAll': True,
            'query': 'a' * 3000,
            'replace': 'rep',
            'countText': '1/5',
            'focus': 'find',
            'topOffset': 999,
            'labels': {'replace': '  Ersetzen  ', 'replaceAll': '', 'bad': 'x'},
        })
        self.assertEqual(safe['visible'], True)
        self.assertEqual(safe['source'], False)
        self.assertNotIn('hasMatches', safe)
        self.assertEqual(safe['query'], 'a' * 3000)
        self.assertEqual(safe['topOffset'], self.mod.MAX_TOP_OFFSET)
        self.assertEqual(safe['labels'], {'replace': 'Ersetzen'})
        # Count and label limits remain enforced
        long_meta = self.mod._sanitize_state({
            'countText': '1' * 200,
            'labels': {'replace': 'R' * 200},
        })
        self.assertEqual(len(long_meta['countText']), self.mod.MAX_COUNT_LEN)
        self.assertEqual(len(long_meta['labels']['replace']), self.mod.MAX_LABEL_LEN)
        self.assertNotIn('focus', self.mod._sanitize_state({'focus': 'invalid'}))
        self.assertIsNone(self.mod._sanitize_state({'focus': None})['focus'])

        self.assertIn('NativeFind.setQuery', self.mod._build_action_js('query', 'a"b'))
        self.assertIn('NativeFind.setReplace', self.mod._build_action_js('replace_text', '$&'))
        self.assertIn('NativeFind.next', self.mod._build_action_js('next'))
        self.assertIn('NativeFind.prev', self.mod._build_action_js('prev'))
        self.assertIn('NativeFind.replaceOne', self.mod._build_action_js('replace', 'x'))
        self.assertIn('NativeFind.replaceAll', self.mod._build_action_js('replace_all', 'y'))
        self.assertIn('NativeFind.close', self.mod._build_action_js('close'))
        self.assertIn('NativeFind.setNativeFocus(true,"find")', self.mod._build_action_js('focus', 'find'))
        self.assertIn('NativeFind.setNativeFocus(false,null)', self.mod._build_action_js('focus', None))
        self.assertEqual(self.mod._build_action_js('unknown'), '')
        self.assertIn('__nativeFindAvailable=true', self.mod._build_ready_js())

        self.assertGreater(self.mod._measure_button_width('Alle ersetzen'), self.mod._measure_button_width('Replace'))

    def test_install_per_window_isolation_parent_host_and_no_auto_notify(self):
        self.assertIsNone(self.mod.install(None))
        self.assertIsNone(self.mod.install(SimpleNamespace(window=None, webview=None)))

        b1 = self._make_browser(900, 700)
        b2 = self._make_browser(800, 600)
        right_host = _FakeView().initWithFrame_(_Rect(220, 0, 680, 700))
        w1 = SimpleNamespace(uid='w1')
        w2 = SimpleNamespace(uid='w2')

        c1 = self.mod.install(b1, right_host, window=w1)
        c2 = self.mod.install(b2, window=w2)
        self.assertIsNotNone(c1)
        self.assertIsNotNone(c2)
        self.assertIsNot(c1, c2)
        self.assertIs(c1.host_view, right_host)
        self.assertIs(c2.host_view, b2.window.contentView())
        # Default notify_web=False -> no auto-activation script evaluated
        self.assertEqual(b1.webview.scripts, [])
        self.assertEqual(b2.webview.scripts, [])

        # Idempotent re-install with notify_web=True notifies web once
        self.assertIs(self.mod.install(b1, window=w1, notify_web=True), c1)
        self.assertEqual(len(b1.webview.scripts), 1)
        self.assertIn('__nativeFindAvailable=true', b1.webview.scripts[0])

        # Off-main-thread install queues via AppHelper.callAfter
        self.is_main[0] = False
        b3 = self._make_browser(700, 500)
        c3 = self.mod.install(b3)
        self.assertFalse(c3.installed)
        self.assertEqual(len(self.scheduled), 1)
        fn, args = self.scheduled.pop()
        fn(*args)
        self.assertTrue(c3.installed)

        c1.uninstall()
        self.assertFalse(c1.installed)
        self.assertIsNone(w1._native_find)

    def test_layout_reading_source_localized_narrow_and_top_offset(self):
        b = self._make_browser(900, 700)
        ctrl = self.mod.install(b)
        self.assertTrue(ctrl.overlay.isHidden())

        # Reading mode: ~344x38, right=16, top=12
        self.assertTrue(self.mod.sync(ctrl, {'visible': True, 'source': False, 'query': 'abc', 'countText': '1/3', 'hasMatches': True}))
        self.assertFalse(ctrl.overlay.isHidden())
        f = ctrl.overlay.frame()
        self.assertEqual(f.size.width, 344.0)
        self.assertEqual(f.size.height, 38.0)
        self.assertEqual(f.origin.x, 900.0 - 16.0 - 344.0)
        self.assertEqual(f.origin.y, 700.0 - 12.0 - 38.0)
        self.assertTrue(ctrl.replace_field.isHidden())
        self.assertTrue(ctrl.prev_button.isEnabled())

        # Source mode with long German labels + topOffset=36
        self.assertTrue(self.mod.sync(ctrl, {
            'source': True,
            'topOffset': 36,
            'labels': {'replace': 'Ersetzen', 'replaceAll': 'Alle ersetzen', 'replacePlaceholder': 'Ersetzen durch'},
        }))
        f2 = ctrl.overlay.frame()
        self.assertEqual(f2.size.height, 74.0)
        self.assertEqual(f2.origin.y, 700.0 - 12.0 - 36.0 - 74.0)
        self.assertFalse(ctrl.replace_field.isHidden())
        self.assertFalse(ctrl.replace_button.isHidden())
        self.assertFalse(ctrl.replace_all_button.isHidden())
        # No horizontal overlap between replace field and buttons
        rf = ctrl.replace_field.frame()
        rb = ctrl.replace_button.frame()
        rab = ctrl.replace_all_button.frame()
        self.assertLess(rf.origin.x + rf.size.width, rb.origin.x)
        self.assertLess(rb.origin.x + rb.size.width, rab.origin.x)
        self.assertLessEqual(rab.origin.x + rab.size.width, f2.size.width)

        # Narrow host clamps width cleanly
        b.window.contentView().setFrame_(_Rect(0, 0, 320, 600))
        ctrl._layout()
        self.assertLessEqual(ctrl.overlay.frame().size.width, 320.0 - 28.0)

        # Flipped host coordinates
        b.window.contentView()._flipped = True
        ctrl._layout()
        self.assertEqual(ctrl.overlay.frame().origin.y, 12.0 + 36.0)

    def test_sync_focus_echo_guard_and_restore_webview_focus(self):
        b = self._make_browser(900, 700)
        w = SimpleNamespace()
        ctrl = self.mod.install(b, window=w)
        actions = []
        ctrl._on_action = lambda act, val=None: actions.append((act, val))

        self.assertFalse(self.mod.sync(SimpleNamespace(), {'visible': True}))
        self.assertFalse(self.mod.sync(w, 'not-a-dict'))

        # Show + focus find + selectAll
        self.assertTrue(self.mod.sync(w, {'visible': True, 'query': 'needle', 'focus': 'find', 'selectAll': True}))
        self.assertIs(b.window.firstResponder(), ctrl.search_field)
        self.assertEqual(ctrl.search_field._editor.selected_all, 1)
        self.assertIn(('focus', 'find'), actions)
        self.assertTrue(ctrl.has_native_focus())

        # Echo guard: controlTextDidChange_ during _syncing does not dispatch
        ctrl._syncing = True
        ctrl.controlTextDidChange_(SimpleNamespace(object=lambda: ctrl.search_field))
        ctrl._syncing = False
        self.assertNotIn(('query', 'needle'), actions)

        # Live user typing dispatches query & replace_text
        ctrl.search_field.setStringValue_('hello')
        ctrl.controlTextDidChange_(SimpleNamespace(object=lambda: ctrl.search_field))
        ctrl.replace_field.setStringValue_('world')
        ctrl.controlTextDidChange_(SimpleNamespace(object=lambda: ctrl.replace_field))
        self.assertIn(('query', 'hello'), actions)
        self.assertIn(('replace_text', 'world'), actions)

        # Hide restores webview firstResponder and clears native focus
        actions.clear()
        self.assertTrue(self.mod.sync(b, {'visible': False}))
        self.assertIs(b.window.firstResponder(), b.webview)
        self.assertIn(('focus', None), actions)
        self.assertFalse(ctrl.has_native_focus())

    def test_keyboard_shortcuts_delegate_commands_and_buttons(self):
        b = self._make_browser(900, 700)
        ctrl = self.mod.install(b)
        actions = []
        ctrl._on_action = lambda act, val=None: actions.append((act, val))
        self.mod.sync(ctrl, {'visible': True, 'source': True, 'hasMatches': True, 'focus': 'find'})
        actions.clear()

        # Return / Shift+Return / Esc in search field
        self.app_event[0] = SimpleNamespace(modifierFlags=lambda: 0)
        self.assertTrue(ctrl.control_textView_doCommandBySelector_(ctrl.search_field, None, 'insertNewline:'))
        self.app_event[0] = SimpleNamespace(modifierFlags=lambda: self.mod._SHIFT_MASK)
        self.assertTrue(ctrl.control_textView_doCommandBySelector_(ctrl.search_field, None, 'insertNewline:'))
        self.assertTrue(ctrl.control_textView_doCommandBySelector_(ctrl.search_field, None, 'cancelOperation:'))
        self.assertFalse(ctrl.control_textView_doCommandBySelector_(ctrl.search_field, None, 'noop:'))

        # Return in replace field triggers replace
        ctrl.replace_field.setStringValue_('NEW')
        self.assertTrue(ctrl.control_textView_doCommandBySelector_(ctrl.replace_field, None, 'insertNewline:'))
        self.assertEqual(actions, [('next', None), ('prev', None), ('close', None), ('replace', 'NEW')])

        # performKeyEquivalent_: Cmd+G, Shift+Cmd+G, Cmd+F, Esc
        actions.clear()
        ev = lambda flags, key_code, chars: SimpleNamespace(
            modifierFlags=lambda: flags, keyCode=lambda: key_code, charactersIgnoringModifiers=lambda: chars
        )
        self.assertTrue(ctrl.overlay.performKeyEquivalent_(ev(self.mod._CMD_MASK, 5, 'g')))
        self.assertTrue(ctrl.overlay.performKeyEquivalent_(ev(self.mod._CMD_MASK | self.mod._SHIFT_MASK, 5, 'G')))
        self.assertTrue(ctrl.overlay.performKeyEquivalent_(ev(self.mod._CMD_MASK, 3, 'f')))
        self.assertTrue(ctrl.overlay.performKeyEquivalent_(ev(0, 53, '\x1b')))
        self.assertFalse(ctrl.overlay.performKeyEquivalent_(ev(self.mod._CMD_MASK, 0, 'a')))
        self.assertEqual(actions, [('next', None), ('prev', None), ('close', None), ('close', None)])

        # Button actions & clear search action
        actions.clear()
        ctrl.performFindPrev_(None)
        ctrl.performFindNext_(None)
        ctrl.performReplaceOne_(None)
        ctrl.performReplaceAll_(None)
        ctrl.performFindClose_(None)
        ctrl.search_field.setStringValue_('')
        ctrl.performSearchFieldAction_(ctrl.search_field)
        self.assertEqual(actions, [
            ('prev', None), ('next', None), ('replace', 'NEW'), ('replace_all', 'NEW'), ('close', None), ('query', '')
        ])

        # Drawing + appearance change + dynamic palette light/dark
        ctrl.overlay.drawRect_(ctrl.overlay.bounds())
        self.assertEqual(len(self.paths), 1)
        self.assertEqual(self.paths[0].filled, 1)
        self.assertEqual(self.paths[0].stroked, 1)
        ctrl.overlay.viewDidChangeEffectiveAppearance()
        self.assertTrue(ctrl.overlay.needs_display)
        dark_ap = SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda names: 'NSAppearanceNameDarkAqua')
        light_ap = SimpleNamespace(bestMatchFromAppearancesWithNames_=lambda names: 'NSAppearanceNameAqua')
        self.assertNotEqual(ctrl._palette['surface'].provider(dark_ap).rgba, ctrl._palette['surface'].provider(light_ap).rgba)

        # Default JS dispatch path (when on_action is None)
        ctrl._on_action = None
        ctrl.performFindNext_(None)
        self.assertTrue(any('NativeFind.next' in s for s in b.webview.scripts))

    def test_unicode_long_query_and_replace_roundtrip(self):
        long_query = ('查找éλ🔍' * 1250) + 'TAIL-Q'
        long_replace = ('替换Ωß🚀' * 1250) + 'TAIL-R'
        self.assertGreater(len(long_query), 6000)
        self.assertGreater(len(long_replace), 6000)

        # _sanitize_state preserves full strings without truncation
        safe = self.mod._sanitize_state({'query': long_query, 'replace': long_replace})
        self.assertEqual(safe['query'], long_query)
        self.assertEqual(safe['replace'], long_replace)

        # _build_action_js encodes exact full strings
        q_js = self.mod._build_action_js('query', long_query)
        r_js = self.mod._build_action_js('replace_text', long_replace)
        self.assertIn(json.dumps(long_query), q_js)
        self.assertIn(json.dumps(long_replace), r_js)

        # Full roundtrip through native fields -> echo sync back -> next edit preserves exact text
        b = self._make_browser(900, 700)
        ctrl = self.mod.install(b)
        actions = []
        ctrl._on_action = lambda act, val=None: actions.append((act, val))

        ctrl.search_field.setStringValue_(long_query)
        ctrl.controlTextDidChange_(SimpleNamespace(object=lambda: ctrl.search_field))
        ctrl.replace_field.setStringValue_(long_replace)
        ctrl.controlTextDidChange_(SimpleNamespace(object=lambda: ctrl.replace_field))
        self.assertEqual(actions, [('query', long_query), ('replace_text', long_replace)])

        # Simulated DOM echo back must NOT clip fields
        self.assertTrue(self.mod.sync(ctrl, {'visible': True, 'source': True, 'query': long_query, 'replace': long_replace}))
        self.assertEqual(ctrl.search_field.stringValue(), long_query)
        self.assertEqual(ctrl.replace_field.stringValue(), long_replace)

    def test_layout_anchors_to_webview_bounds_and_observes_frame_changes(self):
        self._restore()
        self.mod, self.paths, self.app_event, self.scheduled, self.is_main, self._restore = _load_mocked_module(
            with_notifications=True
        )
        nc = _ACTIVE_NC[0]
        b = self._make_browser(900, 700)
        ctrl = self.mod.install(b)
        self.assertTrue(self.mod.sync(ctrl, {'visible': True, 'source': False, 'topOffset': 0}))
        self.assertEqual(len(nc.observers), 2)

        # nativeFormat 42pt bar appears: WKWebView shrinks to h-42 (658) in non-flipped root host (0,0,900,700)
        b.webview.setFrame_(_Rect(0, 0, 900, 700 - 42))
        f = ctrl.overlay.frame()
        # Top edge must be 12pt below the 42pt bar (658 - 12 = 646), NOT at window top (700 - 12 = 688)
        self.assertEqual(f.origin.y + f.size.height, 658.0 - 12.0)
        self.assertEqual(f.origin.y, 658.0 - 12.0 - 38.0)

        # nativeOutline left pane offset 221pt + narrow WKWebView width 399pt
        b.window.contentView().setFrame_(_Rect(0, 0, 221 + 399, 700))
        b.webview.setFrame_(_Rect(221, 0, 399, 700 - 42))
        f2 = ctrl.overlay.frame()
        self.assertGreaterEqual(f2.origin.x, 221.0 + 12.0)
        self.assertLessEqual(f2.origin.x + f2.size.width, 221.0 + 399.0 - 16.0)
        self.assertEqual(f2.origin.y + f2.size.height, 658.0 - 12.0)

        # Source mode with German labels inside narrow 399pt WKWebView still stays inside [221+12, 620-16]
        self.assertTrue(self.mod.sync(ctrl, {
            'source': True,
            'topOffset': 0,
            'labels': {'replace': 'Ersetzen', 'replaceAll': 'Alle ersetzen'},
        }))
        f3 = ctrl.overlay.frame()
        self.assertGreaterEqual(f3.origin.x, 221.0 + 12.0)
        self.assertLessEqual(f3.origin.x + f3.size.width, 221.0 + 399.0 - 16.0)
        self.assertEqual(f3.origin.y + f3.size.height, 658.0 - 12.0)

        # Flipped host with 42pt bar at y=0..42 and outline pane at x=0..221 -> webview at (221, 42, 399, 658)
        b.window.contentView()._flipped = True
        b.webview.setFrame_(_Rect(221, 42, 399, 658))
        f4 = ctrl.overlay.frame()
        self.assertEqual(f4.origin.y, 42.0 + 12.0)
        self.assertGreaterEqual(f4.origin.x, 221.0 + 12.0)
        self.assertLessEqual(f4.origin.x + f4.size.width, 221.0 + 399.0 - 16.0)

        # Fallback when convertRect_fromView_ is missing on host (legacy mock compatibility)
        class _LegacyHost(_FakeView):
            convertRect_fromView_ = None

        legacy_host = _LegacyHost().initWithFrame_(_Rect(0, 0, 800, 600))
        b_legacy = SimpleNamespace(window=_FakeWindow(800, 600), webview=_FakeWebView(800, 400))
        legacy_host.addSubview_(b_legacy.webview)
        # Ensure hasattr returns False for convertRect_fromView_ via a clean wrapper without that method
        class _NoConvertHost:
            def __init__(self, inner):
                self._inner = inner
            def bounds(self):
                return self._inner.bounds()
            def isFlipped(self):
                return self._inner.isFlipped()
            def addSubview_(self, v):
                return self._inner.addSubview_(v)

        no_conv_host = _NoConvertHost(legacy_host)
        ctrl_legacy = self.mod.install(b_legacy, parent=no_conv_host)
        self.assertIs(ctrl_legacy.host_view, no_conv_host)
        self.assertEqual(ctrl_legacy.overlay.frame().origin.y, 600.0 - 12.0 - 38.0)

        # Uninstall cleans up notification observers
        ctrl.uninstall()
        self.assertEqual(len(nc.observers), 2)
        ctrl_legacy.uninstall()
        self.assertEqual(len(nc.observers), 0)

    def test_split_view_fallback_never_becomes_third_pane_and_cleans_up(self):
        # Simulate nativeOutline succeeded & nativeFormat failed: webview.superview() is split_view
        split_view = _FakeView().initWithFrame_(_Rect(0, 0, 960, 640))
        sidebar = _FakeView().initWithFrame_(_Rect(0, 0, 220, 640))
        wv = _FakeWebView(739, 640)
        wv.setFrame_(_Rect(221, 0, 739, 640))
        wv.setAutoresizingMask_(18)
        split_view.addSubview_(sidebar)
        split_view.addSubview_(wv)

        win = _FakeWindow(960, 640)
        win._content = split_view
        browser = SimpleNamespace(window=win, webview=wv)
        pywin = SimpleNamespace(uid='find-split-fallback')

        class _StubOutline:
            def __init__(self, sv, pane):
                self.installed = True
                self.split_view = sv
                self.content_host = pane
                self.refuse = False

            def right_pane_view(self):
                return self.content_host

            def set_right_pane_host(self, host):
                if self.refuse:
                    return False
                old = self.content_host
                if old is not None and old is not host and old.superview() is self.split_view:
                    old.removeFromSuperview()
                if host.superview() is not self.split_view:
                    self.split_view.addSubview_(host)
                self.content_host = host
                return True

        outline = _StubOutline(split_view, wv)
        pywin._native_outline = browser._native_outline = outline

        ctrl = self.mod.install(browser, window=pywin, notify_web=False)
        self.assertIsNotNone(ctrl)
        self.assertTrue(ctrl.installed)
        # NSSplitView MUST still have strictly 2 panes (never a 3rd pane!)
        self.assertEqual(len(split_view.subviews()), 2)
        self.assertIs(split_view.subviews()[0], sidebar)
        wrapper = split_view.subviews()[1]
        self.assertIs(wrapper, ctrl.host_view)
        self.assertIsNot(wrapper, split_view)
        self.assertIs(outline.content_host, wrapper)
        self.assertIs(wv.superview(), wrapper)
        self.assertIs(ctrl.overlay.superview(), wrapper)

        # Overlay anchors to actual webview rect inside wrapper
        self.assertTrue(self.mod.sync(ctrl, {'visible': True, 'source': False}))
        f = ctrl.overlay.frame()
        self.assertEqual(f.origin.x + f.size.width, 739.0 - 16.0)
        self.assertEqual(f.origin.y + f.size.height, 640.0 - 12.0)

        # Uninstall removes overlay and wrapper cleanly, restoring webview directly to split_view
        ctrl.uninstall()
        self.assertEqual(split_view.subviews(), [sidebar, wv])
        self.assertIs(wv.superview(), split_view)
        self.assertIs(outline.content_host, wv)
        self.assertIsNone(wrapper.superview())
        self.assertIsNone(getattr(pywin, '_native_find', None))

        # Fault injection: outline refuses wrapper host -> install fails and rolls back webview cleanly
        outline.refuse = True
        with mock.patch.object(self.mod.logging, 'exception'):
            failed = self.mod.install(browser, window=pywin, notify_web=False)
        self.assertIsNone(failed)
        self.assertEqual(split_view.subviews(), [sidebar, wv])
        self.assertIs(wv.superview(), split_view)
        self.assertIs(outline.content_host, wv)
        self.assertIsNone(getattr(pywin, '_native_find', None))

    def test_disabled_modal_contract_disables_controls_and_blocks_actions(self):
        self.assertEqual(self.mod._sanitize_state({'disabled': True}), {'disabled': True})
        self.assertEqual(self.mod._sanitize_state({'disabled': False}), {'disabled': False})
        self.assertEqual(self.mod._sanitize_state({'disabled': 'true'}), {})
        self.assertEqual(self.mod._sanitize_state({'disabled': 1}), {})

        events = []
        b = self._make_browser()
        ctrl = self.mod.install(b, on_action=lambda a, v: events.append((a, v)))
        self.assertTrue(self.mod.sync(ctrl, {
            'visible': True,
            'source': True,
            'hasMatches': True,
            'focus': 'find',
        }))
        self.assertTrue(ctrl.search_field.isEnabled())
        self.assertTrue(ctrl.replace_field.isEnabled())
        self.assertTrue(ctrl.prev_button.isEnabled())
        self.assertTrue(ctrl.next_button.isEnabled())
        self.assertTrue(ctrl.close_button.isEnabled())
        self.assertTrue(ctrl.replace_button.isEnabled())
        self.assertTrue(ctrl.replace_all_button.isEnabled())
        self.assertTrue(ctrl.has_native_focus())

        # Web modal opens -> disabled: True disables all controls, returns focus to webview, blocks actions
        events.clear()
        self.assertTrue(self.mod.sync(ctrl, {'disabled': True, 'focus': 'find'}))
        self.assertFalse(ctrl.search_field.isEnabled())
        self.assertFalse(ctrl.replace_field.isEnabled())
        self.assertFalse(ctrl.prev_button.isEnabled())
        self.assertFalse(ctrl.next_button.isEnabled())
        self.assertFalse(ctrl.close_button.isEnabled())
        self.assertFalse(ctrl.replace_button.isEnabled())
        self.assertFalse(ctrl.replace_all_button.isEnabled())
        self.assertIs(b.window.firstResponder(), b.webview)
        self.assertIn(('focus', None), events)
        self.assertFalse(ctrl.focus_field('find'))

        events.clear()
        ctrl.performFindNext_(None)
        ctrl.performFindPrev_(None)
        ctrl.performFindClose_(None)
        ctrl.performReplaceOne_(None)
        ctrl.performReplaceAll_(None)
        ctrl.performSearchFieldAction_(ctrl.search_field)
        ctrl.controlTextDidChange_(SimpleNamespace(object=lambda: ctrl.search_field))
        self.assertFalse(ctrl.control_textView_doCommandBySelector_(ctrl.search_field, None, 'cancelOperation:'))
        esc_ev = SimpleNamespace(modifierFlags=lambda: 0, keyCode=lambda: 53, charactersIgnoringModifiers=lambda: '\x1b')
        self.assertFalse(ctrl.overlay.performKeyEquivalent_(esc_ev))
        self.assertEqual(events, [])

        # Web modal closes -> disabled: False restores enabled state matching hasMatches
        self.assertTrue(self.mod.sync(ctrl, {'disabled': False}))
        self.assertTrue(ctrl.search_field.isEnabled())
        self.assertTrue(ctrl.replace_field.isEnabled())
        self.assertTrue(ctrl.close_button.isEnabled())
        self.assertTrue(ctrl.prev_button.isEnabled())
        self.assertTrue(ctrl.next_button.isEnabled())
        self.assertTrue(ctrl.replace_button.isEnabled())
        self.assertTrue(ctrl.replace_all_button.isEnabled())

        # If hasMatches becomes False while disabled, re-enabling keeps match-dependent buttons disabled
        self.assertTrue(self.mod.sync(ctrl, {'disabled': True, 'hasMatches': False}))
        self.assertTrue(self.mod.sync(ctrl, {'disabled': False}))
        self.assertTrue(ctrl.search_field.isEnabled())
        self.assertTrue(ctrl.close_button.isEnabled())
        self.assertFalse(ctrl.prev_button.isEnabled())
        self.assertFalse(ctrl.next_button.isEnabled())
        self.assertFalse(ctrl.replace_button.isEnabled())
        self.assertFalse(ctrl.replace_all_button.isEnabled())


class NativeFindRealAppKitSmokeTests(unittest.TestCase):
    def test_silent_real_appkit_smoke(self):
        """Exercise real AppKit NSWindow/NSSearchField/NSTextField/NSButton offscreen without GUI automation."""
        import AppKit as AK
        from Foundation import NSMakeRect
        import mdpreview_core.native_find as nf

        AK.NSApplication.sharedApplication()
        ns_win = AK.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 920, 680),
            AK.NSWindowStyleMaskTitled | AK.NSWindowStyleMaskResizable,
            AK.NSBackingStoreBuffered,
            True,
        )
        # Never order front (silent offscreen smoke)
        scripts = []

        class _SmokeWebView(AK.NSView):
            def evaluateJavaScript_completionHandler_(self, js, cb):
                scripts.append(js)

        fake_webview = _SmokeWebView.alloc().initWithFrame_(NSMakeRect(0, 0, 920, 680))
        ns_win.contentView().addSubview_(fake_webview)

        browser = SimpleNamespace(window=ns_win, webview=fake_webview)
        py_win = SimpleNamespace(uid='smoke-1')
        ctrl = nf.install(browser, window=py_win, notify_web=False)
        self.assertIsNotNone(ctrl)
        self.assertTrue(ctrl.installed)
        self.assertIsInstance(ctrl.search_field, AK.NSSearchField)
        self.assertIsInstance(ctrl.replace_field, AK.NSTextField)
        self.assertIsInstance(ctrl.replace_button, AK.NSButton)
        self.assertEqual(scripts, [])

        # Reading mode -> Source mode with German labels -> Hide -> Uninstall
        self.assertTrue(nf.sync(py_win, {'visible': True, 'source': False, 'query': 'alpha', 'countText': '1/4', 'hasMatches': True}))
        self.assertFalse(ctrl.overlay.isHidden())
        self.assertEqual(round(ctrl.overlay.frame().size.height, 1), 38.0)

        self.assertTrue(nf.sync(py_win, {
            'visible': True,
            'source': True,
            'replace': 'beta',
            'labels': {'replace': 'Ersetzen', 'replaceAll': 'Alle ersetzen'},
        }))
        self.assertEqual(round(ctrl.overlay.frame().size.height, 1), 74.0)
        self.assertFalse(ctrl.replace_field.isHidden())
        self.assertEqual(ctrl.replace_button.title(), 'Ersetzen')

        self.assertTrue(nf.sync(py_win, {'visible': False}))
        self.assertTrue(ctrl.overlay.isHidden())
        ctrl.uninstall()
        self.assertFalse(ctrl.installed)
        ns_win.close()

    def test_silent_real_appkit_geometry_smoke(self):
        """Verify real AppKit convertRect_fromView_ and NSViewFrameDidChangeNotification offscreen."""
        import AppKit as AK
        from Foundation import NSMakeRect
        import mdpreview_core.native_find as nf

        AK.NSApplication.sharedApplication()
        ns_win = AK.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 900, 700),
            AK.NSWindowStyleMaskTitled | AK.NSWindowStyleMaskResizable,
            AK.NSBackingStoreBuffered,
            True,
        )

        class _SmokeGeometryWebView(AK.NSView):
            def evaluateJavaScript_completionHandler_(self, js, cb):
                pass

        wv = _SmokeGeometryWebView.alloc().initWithFrame_(NSMakeRect(0, 0, 900, 700))
        ns_win.contentView().addSubview_(wv)
        browser = SimpleNamespace(window=ns_win, webview=wv)
        ctrl = nf.install(browser, notify_web=False)
        self.assertTrue(nf.sync(ctrl, {'visible': True, 'source': False, 'topOffset': 0}))

        # Shrink WKWebView by 42pt (nativeFormat bar appears) -> frame observer must move overlay down
        wv.setFrame_(NSMakeRect(0, 0, 900, 658))
        f = ctrl.overlay.frame()
        self.assertEqual(round(f.origin.y + f.size.height, 1), 646.0)

        # Shift WKWebView by 221pt outline pane and narrow to 399pt
        wv.setFrame_(NSMakeRect(221, 0, 399, 658))
        f2 = ctrl.overlay.frame()
        self.assertGreaterEqual(f2.origin.x, 221.0 + 12.0)
        self.assertLessEqual(f2.origin.x + f2.size.width, 221.0 + 399.0 - 16.0)
        self.assertEqual(round(f2.origin.y + f2.size.height, 1), 646.0)

        ctrl.uninstall()
        ns_win.close()

    def test_real_appkit_outline_without_format_find_not_third_split_pane(self):
        """When nativeOutline succeeds and nativeFormat is absent/failed, nativeFind must not become a 3rd NSSplitView pane."""
        import AppKit as AK
        from Foundation import NSMakeRect
        import WebKit
        import mdpreview_core.native_find as nf
        import mdpreview_core.native_outline as native_outline

        app = AK.NSApplication.sharedApplication()
        app.setActivationPolicy_(AK.NSApplicationActivationPolicyProhibited)

        rect = NSMakeRect(0.0, 0.0, 960.0, 640.0)
        ns_win = AK.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            AK.NSWindowStyleMaskTitled | AK.NSWindowStyleMaskResizable,
            AK.NSBackingStoreBuffered,
            False,
        )
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
        wv = WebKit.WKWebView.alloc().initWithFrame_configuration_(rect, cfg)
        ns_win.setContentView_(wv)

        browser = SimpleNamespace(window=ns_win, webview=wv)
        py_win = SimpleNamespace(uid='smoke-split-find')
        outline_ctrl = None
        find_ctrl = None
        try:
            outline_ctrl = native_outline.install(browser, py_win)
            self.assertIsNotNone(outline_ctrl)
            self.assertTrue(native_outline.sync(py_win, {'sidebar': True}))
            self.assertIs(wv.superview(), outline_ctrl.split_view)
            self.assertEqual(len(outline_ctrl.split_view.subviews()), 2)

            # Install nativeFind without nativeFormat -> must wrap right pane, NOT add 3rd pane to NSSplitView
            find_ctrl = nf.install(browser, window=py_win, notify_web=False)
            self.assertIsNotNone(find_ctrl)
            self.assertTrue(find_ctrl.installed)
            self.assertEqual(len(outline_ctrl.split_view.subviews()), 2)
            self.assertIsNot(find_ctrl.overlay.superview(), outline_ctrl.split_view)
            self.assertIs(find_ctrl.overlay.superview(), find_ctrl.host_view)
            self.assertIs(outline_ctrl.right_pane_view(), find_ctrl.host_view)
            self.assertIs(wv.superview(), find_ctrl.host_view)
            if hasattr(find_ctrl.host_view, 'clipsToBounds'):
                self.assertTrue(find_ctrl.host_view.clipsToBounds())

            # Overlay matches actual WKWebView rect in right pane and tracks resize + sidebar collapse
            self.assertTrue(nf.sync(py_win, {'visible': True, 'source': True, 'hasMatches': True}))
            ov = find_ctrl.overlay.frame()
            wv_b = wv.bounds()
            self.assertAlmostEqual(float(ov.origin.x + ov.size.width), float(wv_b.size.width) - 16.0, delta=1.5)
            self.assertAlmostEqual(float(ov.origin.y + ov.size.height), float(wv_b.size.height) - 12.0, delta=1.5)

            # Disabled modal contract on real AppKit controls
            self.assertTrue(nf.sync(py_win, {'disabled': True}))
            self.assertFalse(find_ctrl.search_field.isEnabled())
            self.assertFalse(find_ctrl.replace_field.isEnabled())
            self.assertFalse(find_ctrl.prev_button.isEnabled())
            self.assertFalse(find_ctrl.next_button.isEnabled())
            self.assertFalse(find_ctrl.close_button.isEnabled())
            self.assertFalse(find_ctrl.replace_button.isEnabled())
            self.assertFalse(find_ctrl.replace_all_button.isEnabled())
            self.assertTrue(nf.sync(py_win, {'disabled': False}))
            self.assertTrue(find_ctrl.search_field.isEnabled())
            self.assertTrue(find_ctrl.replace_field.isEnabled())
            self.assertTrue(find_ctrl.replace_button.isEnabled())

            # Collapse sidebar + resize window -> still 2 split panes, overlay tracks updated WKWebView rect
            self.assertTrue(native_outline.sync(py_win, {'sidebar': False}))
            ns_win.setFrame_display_(NSMakeRect(0.0, 0.0, 800.0, 560.0), False)
            self.assertEqual(len(outline_ctrl.split_view.subviews()), 2)
            ov2 = find_ctrl.overlay.frame()
            wv_b2 = wv.bounds()
            self.assertAlmostEqual(float(ov2.origin.x + ov2.size.width), float(wv_b2.size.width) - 16.0, delta=1.5)
            self.assertAlmostEqual(float(ov2.origin.y + ov2.size.height), float(wv_b2.size.height) - 12.0, delta=1.5)

            # Clean uninstall restores WKWebView directly into NSSplitView with no orphan wrapper
            wrapper = find_ctrl.host_view
            find_ctrl.uninstall()
            self.assertIsNone(wrapper.superview())
            self.assertEqual(list(outline_ctrl.split_view.subviews()), [wv, outline_ctrl.sidebar])
            self.assertIs(outline_ctrl.right_pane_view(), wv)
            self.assertIs(wv.window(), ns_win)

            # Re-install find and test reverse uninstall order (outline first, then find)
            find_ctrl = nf.install(browser, window=py_win, notify_web=False)
            self.assertIsNotNone(find_ctrl)
            outline_ctrl.uninstall()
            self.assertIs(ns_win.contentView(), find_ctrl.host_view)
            find_ctrl.uninstall()
            self.assertIs(ns_win.contentView(), wv)
            self.assertIs(wv.window(), ns_win)
        finally:
            if find_ctrl is not None and find_ctrl.installed:
                find_ctrl.uninstall()
            if outline_ctrl is not None and outline_ctrl.installed:
                outline_ctrl.uninstall()
            ns_win.close()

    def test_mdpreview_api_sync_native_find_bridge_method(self):
        import mdPreview
        api = mdPreview.MarkdownAPI.__new__(mdPreview.MarkdownAPI)
        api.window = None
        self.assertFalse(api.sync_native_find({'visible': True}))
        api.window = SimpleNamespace(_native_find=None)
        self.assertFalse(api.sync_native_find({'visible': True}))


if __name__ == '__main__':
    unittest.main()
