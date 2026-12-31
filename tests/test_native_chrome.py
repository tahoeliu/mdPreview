"""Per-window titlebar routing; no AppKit windows or application bundles."""
import importlib
import importlib.util
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest import mock


class NSObject:
    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self


class NativeChromeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.controls = {name: mock.Mock() for name in (
            'NSBezierPath', 'NSButton', 'NSColor', 'NSFont', 'NSImage',
            'NSMenu', 'NSMenuItem', 'NSTextField', 'NSToolbar', 'NSToolbarItem', 'NSView')}
        appkit = SimpleNamespace(
            **cls.controls,
            NSButtonTypeToggle=2,
            NSControlStateValueOff=0,
            NSControlStateValueOn=1,
            NSFontWeightMedium=0.23,
            NSLineBreakByTruncatingMiddle=5,
            NSToolbarFlexibleSpaceItemIdentifier='flexible',
            NSWindowTitleHidden=1)
        cls.helper = SimpleNamespace(callAfter=lambda fn: fn())
        cls.cocoa = SimpleNamespace(BrowserView=SimpleNamespace(instances={}))
        modules = {'AppKit': appkit,
                   'Foundation': SimpleNamespace(
                       NSObject=NSObject,
                       NSMakePoint=lambda *v:v, NSMakeRect=lambda *v:v, NSMakeSize=lambda *v:v),
                   'PyObjCTools': SimpleNamespace(AppHelper=cls.helper),
                   'objc': SimpleNamespace(python_method=lambda fn:fn),
                   'webview.platforms.cocoa': cls.cocoa}
        with mock.patch.dict(sys.modules, modules):
            cls.chrome = importlib.import_module('mdpreview_core.native_chrome')
        cls.cocoa_patch = mock.patch.dict(sys.modules, {'webview.platforms.cocoa': cls.cocoa})
        cls.cocoa_patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.cocoa_patch.stop()

    def setUp(self):
        for control in self.controls.values():
            control.reset_mock()
        self.cocoa.BrowserView.instances.clear()
        self.browser = SimpleNamespace(window=mock.Mock(), webview=mock.Mock())
        self.browser.window.title.return_value = 'current.md'
        self.browser.window.representedFilename.return_value = ''
        self.browser.window.styleMask.return_value = 15 | (1 << 15)
        self.delegate = self.chrome.MDPreviewChromeDelegate.alloc().init()
        self.delegate.configure(self.browser, lambda en,zh:zh)

    def test_controls_dispatch_to_own_document_and_sync(self):
        self.assertEqual(self.delegate.toolbarDefaultItemIdentifiers_(None), self.chrome._ITEMS)
        self.assertEqual(self.delegate.toolbarAllowedItemIdentifiers_(None), self.chrome._ITEMS)
        self.assertIsNone(self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None,'flexible',True))
        for name in ['document', *self.chrome._ACTIONS]:
            self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None,name,True)
        self.assertEqual(set(self.delegate.controls), set(self.chrome._ACTIONS))
        for idx, (name, action) in enumerate(self.chrome._ACTIONS.items()):
            if name == 'more':
                sender = mock.Mock()
                sender.tag.return_value = idx
                self.delegate.performChromeAction_(sender)
                self.controls['NSMenu'].alloc().initWithTitle_.assert_called_with('')
                menu = self.controls['NSMenu'].alloc().initWithTitle_.return_value
                menu.popUpMenuPositioningItem_atLocation_inView_.assert_called_once()
                self.assertEqual(menu.addItem_.call_count, len(self.chrome._MORE_MENU_ITEMS))
                continue
            self.delegate.performChromeAction_(SimpleNamespace(tag=lambda idx=idx:idx))
            self.browser.webview.evaluateJavaScript_completionHandler_.assert_called_with(action[3],None)
            self.assertIn("NativeChrome.performAction(", action[3])
        for idx, entry in enumerate(self.chrome._MORE_MENU_ITEMS):
            if entry is None:
                continue
            self.delegate.performMoreMenuAction_(SimpleNamespace(tag=lambda idx=idx: idx))
            self.browser.webview.evaluateJavaScript_completionHandler_.assert_called_with(entry[5], None)
            self.assertIn("NativeChrome.performAction(", entry[5])
        self.assertNotIn('toggleView', self.chrome._ACTIONS['edit'][3])
        self.browser.window.title.return_value = '文档.md'
        self.delegate.sync({'title':'mdCanvas', 'editing':True, 'sidebar':False})
        self.delegate.title_field.setStringValue_.assert_called_with('文档.md')
        self.delegate.sync({'title':42,'editing':1,'sidebar':None})
        self.delegate.title_field = None
        self.delegate.document_item = None
        self.delegate.controls = {}
        self.delegate.sync({'title':'not installed'})

    def test_document_title_uses_plain_label_with_full_path_tooltip_and_untitled_fallback(self):
        self.controls['NSTextField'].labelWithString_.side_effect = lambda *_: mock.Mock()
        try:
            path = '/tmp/folder/long-document-name.md'
            self.browser.window.representedFilename.return_value = path
            self.browser.window.title.return_value = 'long-document-name.md'
            item = self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None, 'document', True)
            label = self.delegate.title_field
            container = self.delegate.title_container
            self.assertFalse(hasattr(self.delegate, 'path_control'))
            self.assertFalse(hasattr(self.delegate, 'performPathAction_'))
            label.setLineBreakMode_.assert_called_once_with(5)
            label.setMaximumNumberOfLines_.assert_called_once_with(1)
            label.setSelectable_.assert_called_once_with(False)
            label.setUsesSingleLineMode_.assert_called_once_with(True)
            label.setStringValue_.assert_called_with('long-document-name.md')
            label.setToolTip_.assert_called_with(path)
            label.setHidden_.assert_called_with(False)
            container.addSubview_.assert_called_once_with(label)
            item.setView_.assert_called_once_with(container)
            item.setBordered_.assert_called_once_with(False)

            # Verify vertical centering inside the 28pt toolbar container.
            label.fittingSize.return_value = SimpleNamespace(width=120.0, height=17.0)
            self.delegate._fit_document_item(label)
            label.setFrame_.assert_called_with((8.0, 5.5, 124.0, 17.0))
            container.setFrame_.assert_called_with((0.0, 0.0, 140.0, 28.0))

            # Untitled window drops the file path tooltip and shows title fallback label.
            self.browser.window.representedFilename.return_value = ''
            self.browser.window.title.return_value = 'Untitled'
            self.delegate.sync({'title': 'fallback'})
            label.setStringValue_.assert_called_with('Untitled')
            label.setToolTip_.assert_called_with('Untitled')
            label.setHidden_.assert_called_with(False)

            # Window-specific targeting: another window's title/path never leaks across delegates.
            other_browser = SimpleNamespace(window=mock.Mock(), webview=mock.Mock())
            other_browser.window.title.return_value = 'other.md'
            other_browser.window.representedFilename.return_value = '/tmp/other.md'
            other_delegate = self.chrome.MDPreviewChromeDelegate.alloc().init()
            other_delegate.configure(other_browser, lambda en, zh: zh)
            other_delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None, 'document', True)
            self.assertIsNot(other_delegate.title_field, label)
            other_delegate.title_field.setStringValue_.assert_called_with('other.md')
            other_delegate.title_field.setToolTip_.assert_called_with('/tmp/other.md')
            label.setStringValue_.assert_called_with('Untitled')
            label.setToolTip_.assert_called_with('Untitled')
        finally:
            self.controls['NSTextField'].labelWithString_.side_effect = None

    def test_install_is_idempotent_but_reinjects_after_page_reload(self):
        window=SimpleNamespace(uid='one')
        self.cocoa.BrowserView.instances['one']=self.browser
        import mdpreview_core
        find = SimpleNamespace(install=mock.Mock())
        with mock.patch.object(mdpreview_core, 'native_find', find, create=True):
            self.chrome.install(window)
            installed=window._native_chrome_delegate
            self.assertIs(installed.browser,self.browser)
            self.browser.window.setToolbar_.assert_called_once()
            self.browser.window.setTitlebarAppearsTransparent_.assert_called_once_with(True)
            self.browser.window.setBackgroundColor_.assert_called_once_with(
                self.controls['NSColor'].colorWithName_dynamicProvider_.return_value)
            self.chrome.install(window)
        self.browser.window.setToolbar_.assert_called_once()
        self.assertEqual(find.install.call_count, 2)
        find.install.assert_called_with(self.browser, window=window, translate=mock.ANY, notify_web=True)
        self.assertEqual(self.browser.webview.evaluateJavaScript_completionHandler_.call_count,2)
        self.assertIn("dataset.nativeChrome = 'true'",self.chrome._BOOTSTRAP)
        self.assertIn("classList.add('native-chrome')",self.chrome._BOOTSTRAP)
        self.assertIn('NativeChrome.snapshot().editing',self.chrome._BOOTSTRAP)
        self.assertIn('signature !== previous',self.chrome._BOOTSTRAP)

    def test_find_install_failure_keeps_native_header_and_dom_find_fallback(self):
        import mdpreview_core
        window = SimpleNamespace(uid='one')
        self.cocoa.BrowserView.instances['one'] = self.browser
        find = SimpleNamespace(install=mock.Mock(side_effect=RuntimeError('find fault')))
        with mock.patch.object(mdpreview_core, 'native_find', find, create=True), mock.patch.object(self.chrome.logging, 'exception') as error:
            self.chrome.install(window)
            error.assert_called_once_with('native find installation failed')
        self.assertIsNotNone(window._native_chrome_delegate)
        self.browser.webview.evaluateJavaScript_completionHandler_.assert_called_once_with(
            self.chrome._BOOTSTRAP + ";window.__nativeTitlebarH=40;document.documentElement.style.setProperty('--titlebar-h','40px');", None)

    def test_unavailable_window_and_install_failure_do_not_enable_web_chrome(self):
        self.chrome.install(SimpleNamespace(uid='missing'))
        self.cocoa.BrowserView.instances['broken']=self.browser
        self.browser.window.setToolbar_.side_effect=RuntimeError('fault')
        with mock.patch.object(self.chrome.logging,'exception') as error:
            self.chrome.install(SimpleNamespace(uid='broken'))
            error.assert_called_once()
        self.browser.webview.evaluateJavaScript_completionHandler_.assert_not_called()
        self.browser.window.setToolbar_.side_effect=None

    def test_share_api_uses_originating_window_not_frontmost(self):
        import mdPreview as app
        own_window = object()
        api = SimpleNamespace(window=own_window)
        with mock.patch.object(app, 'HAS_COCOA', True), mock.patch.dict(sys.modules, {
                'PyObjCTools': SimpleNamespace(AppHelper=SimpleNamespace(callAfter=mock.Mock()))}):
            from PyObjCTools import AppHelper
            self.assertEqual(app.MarkdownAPI.share_document(api, 12, 20), {'success':True})
            AppHelper.callAfter.assert_called_once_with(app._share_active_document, 12, 20, own_window)
        with mock.patch.object(app, 'HAS_COCOA', False):
            self.assertEqual(app.MarkdownAPI.share_document(api), {'success':False})

    def test_sync_is_queued_filters_fields_and_targets_own_window(self):
        window=SimpleNamespace(_native_chrome_delegate=self.delegate)
        with mock.patch.object(self.chrome.AppHelper,'callAfter') as queue, mock.patch.object(self.delegate,'sync') as sync:
            self.assertFalse(self.chrome.sync(window,None))
            self.assertTrue(self.chrome.sync(window,{'title':'A.md','editing':True,'unknown':'discard'}))
            sync.assert_not_called()
            queue.call_args[0][0]()
            sync.assert_called_once_with({'title':'A.md','editing':True})
        self.assertTrue(self.chrome.sync(SimpleNamespace(),{}))

    def test_document_edited_sync_and_bool_whitelist(self):
        self.delegate.sync({'dirty': True})
        self.browser.window.setDocumentEdited_.assert_called_once_with(True)
        self.delegate.sync({'dirty': False})
        self.browser.window.setDocumentEdited_.assert_called_with(False)
        self.browser.window.setDocumentEdited_.reset_mock()

        # Non-bool dirty and title suffix alone never mutate setDocumentEdited_.
        self.delegate.sync({'dirty': 1, 'title': 'doc.md — Edited'})
        self.browser.window.setDocumentEdited_.assert_not_called()

        # Top-level sync strips non-bool dirty and targets only its own window.
        other_browser = SimpleNamespace(window=mock.Mock(), webview=mock.Mock())
        other_delegate = self.chrome.MDPreviewChromeDelegate.alloc().init()
        other_delegate.configure(other_browser, lambda en, zh: zh)
        win_a = SimpleNamespace(_native_chrome_delegate=self.delegate)
        win_b = SimpleNamespace(_native_chrome_delegate=other_delegate)
        with mock.patch.object(self.chrome.AppHelper, 'callAfter') as queue:
            self.assertTrue(self.chrome.sync(win_a, {'dirty': True}))
            queue.call_args[0][0]()
            self.browser.window.setDocumentEdited_.assert_called_once_with(True)
            other_browser.window.setDocumentEdited_.assert_not_called()
            self.browser.window.setDocumentEdited_.reset_mock()
            self.assertTrue(self.chrome.sync(win_b, {'dirty': 'yes'}))
            queue.call_args[0][0]()
            self.browser.window.setDocumentEdited_.assert_not_called()
            other_browser.window.setDocumentEdited_.assert_not_called()

    def test_set_dirty_rejects_stale_updates_before_title_observer(self):
        import threading
        import mdPreview as app
        api = SimpleNamespace(_session_lock=threading.Lock(), document_id='doc-1',
            revision=2, saved_revision=2, is_dirty=False,
            file_path='/tmp/note.md', window=mock.Mock())
        with mock.patch.object(app, '_set_represented_file') as represented:
            self.assertFalse(app.MarkdownAPI.set_dirty(api, True, revision=3, document_id='doc-2'))
            self.assertFalse(app.MarkdownAPI.set_dirty(api, True, revision=1, document_id='doc-1'))
            self.assertFalse(app.MarkdownAPI.set_dirty(api, False, revision=3, document_id='doc-1'))
            represented.assert_not_called()
            api.window.set_title.assert_not_called()
            self.assertTrue(app.MarkdownAPI.set_dirty(api, True, revision=3, document_id='doc-1'))
            represented.assert_called_once_with(api.window, api.file_path)
            api.saved_revision = 3
            self.assertTrue(app.MarkdownAPI.set_dirty(api, False, revision=3, document_id='doc-1'))
            self.assertEqual(represented.call_count, 2)

    def test_title_observer_sets_native_edited_state_for_its_document(self):
        import mdPreview as app
        owner = SimpleNamespace(uid='owned')
        api = SimpleNamespace(is_dirty=True)
        other = mock.Mock()
        helper = SimpleNamespace(callAfter=mock.Mock())
        cocoa = SimpleNamespace(BrowserView=SimpleNamespace(instances={'owned': self.browser, 'other': other}))
        with (mock.patch.object(app, 'HAS_COCOA', True),
              mock.patch.object(app, '_window_apis', {id(owner): api}),
              mock.patch.object(app, '_blend_titlebar'),
              mock.patch.dict(sys.modules, {'PyObjCTools': SimpleNamespace(AppHelper=helper), 'webview.platforms.cocoa': cocoa})):
            app._set_represented_file(owner, '/tmp/owned.md')
            self.browser.window.setDocumentEdited_.assert_not_called()
            helper.callAfter.call_args.args[0]()
            self.browser.window.setDocumentEdited_.assert_called_once_with(True)
            api.is_dirty = False
            app._set_represented_file(owner, '/tmp/owned.md')
            helper.callAfter.call_args.args[0]()
            self.browser.window.setDocumentEdited_.assert_called_with(False)
            other.window.setDocumentEdited_.assert_not_called()

    def test_modal_open_disables_controls_guards_actions_and_filters_bool(self):
        self.controls['NSButton'].alloc.return_value.initWithFrame_.side_effect = lambda *_: mock.Mock()
        try:
            for name in self.chrome._ACTIONS:
                self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None, name, True)
            for btn in self.delegate.controls.values():
                btn.setEnabled_.assert_called_with(True)

            # Non-bool modalOpen is ignored by both sync() and delegate.sync()
            win = SimpleNamespace(_native_chrome_delegate=self.delegate)
            with mock.patch.object(self.chrome.AppHelper, 'callAfter') as queue:
                self.assertTrue(self.chrome.sync(win, {'modalOpen': 'yes'}))
                queue.call_args[0][0]()
            self.assertFalse(self.delegate.modal_open)

            # modalOpen=True disables every titlebar button and blocks dispatch
            self.browser.webview.evaluateJavaScript_completionHandler_.reset_mock()
            with mock.patch.object(self.chrome.AppHelper, 'callAfter') as queue:
                self.assertTrue(self.chrome.sync(win, {'modalOpen': True}))
                queue.call_args[0][0]()
            self.assertTrue(self.delegate.modal_open)
            for idx, btn in enumerate(self.delegate.controls.values()):
                btn.setEnabled_.assert_called_with(False)
                self.delegate.performChromeAction_(SimpleNamespace(tag=lambda idx=idx: idx))
            self.browser.webview.evaluateJavaScript_completionHandler_.assert_not_called()

            # modalOpen=False re-enables every titlebar button and restores dispatch
            self.delegate.sync({'modalOpen': False})
            self.assertFalse(self.delegate.modal_open)
            for btn in self.delegate.controls.values():
                btn.setEnabled_.assert_called_with(True)
            self.delegate.performChromeAction_(SimpleNamespace(tag=lambda: 0))
            self.browser.webview.evaluateJavaScript_completionHandler_.assert_called_once()
        finally:
            self.controls['NSButton'].alloc.return_value.initWithFrame_.side_effect = None


try:
    import AppKit as _REAL_APPKIT
    _HAS_REAL_APPKIT = True
except Exception:
    _REAL_APPKIT = None
    _HAS_REAL_APPKIT = False


@unittest.skipUnless(_HAS_REAL_APPKIT, 'Real AppKit/PyObjC required')
class RealAppKitNativeChromeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mod_path = pathlib.Path(__file__).resolve().parents[1] / 'mdpreview_core' / 'native_chrome.py'
        spec = importlib.util.spec_from_file_location('_real_native_chrome_test', mod_path)
        cls.real_chrome = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.real_chrome)

    def setUp(self):
        self.browser = SimpleNamespace(window=mock.Mock(), webview=mock.Mock())
        self.browser.window.title.return_value = 'real.md'
        self.browser.window.representedFilename.return_value = ''
        self.delegate = self.real_chrome.MDPreviewChromeDelegate.alloc().init()
        self.delegate.configure(self.browser, lambda en, zh: en)
        for name in self.real_chrome._ACTIONS:
            self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None, name, True)

    def test_installed_titlebar_renders_light_dark_and_system_appearance_offscreen(self):
        # A real, never-shown NSWindow exercises AppKit's titlebar renderer, not
        # just mocked setter calls. Keep app appearance local to this process.
        import mdpreview_core
        app = _REAL_APPKIT.NSApplication.sharedApplication()
        previous = app.appearance()
        native = _REAL_APPKIT.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            _REAL_APPKIT.NSMakeRect(0, 0, 600, 300), 15, 2, False)
        native.setReleasedWhenClosed_(False)
        native.setTitle_('appearance.md')
        # Reproduce pywebview's static white initial page/window background.
        native.setBackgroundColor_(_REAL_APPKIT.NSColor.whiteColor())
        browser = SimpleNamespace(window=native, webview=mock.Mock())
        owner = SimpleNamespace(uid='appearance-test')
        cocoa = SimpleNamespace(BrowserView=SimpleNamespace(instances={owner.uid: browser}))
        try:
            app.setAppearance_(_REAL_APPKIT.NSAppearance.appearanceNamed_(
                _REAL_APPKIT.NSAppearanceNameAqua))
            with (mock.patch.dict(sys.modules, {'webview.platforms.cocoa': cocoa}),
                  mock.patch.object(self.real_chrome.AppHelper, 'callAfter', side_effect=lambda fn: fn()),
                  mock.patch.object(mdpreview_core, 'native_find', SimpleNamespace(install=mock.Mock()), create=True)):
                self.real_chrome.install(owner)
            self.assertTrue(native.titlebarAppearsTransparent())
            if hasattr(native, 'titlebarSeparatorStyle'):
                self.assertEqual(native.titlebarSeparatorStyle(), 1)
            self.assertIsNone(native.appearance())  # inherits app/system changes
            for mode in (_REAL_APPKIT.NSAppearanceNameAqua,
                         _REAL_APPKIT.NSAppearanceNameDarkAqua, None):
                with self.subTest(appearance=mode or 'system'):
                    app.setAppearance_(_REAL_APPKIT.NSAppearance.appearanceNamed_(mode) if mode else None)
                    appearance = native.effectiveAppearance()
                    dark = appearance.bestMatchFromAppearancesWithNames_([
                        _REAL_APPKIT.NSAppearanceNameAqua,
                        _REAL_APPKIT.NSAppearanceNameDarkAqua]) == _REAL_APPKIT.NSAppearanceNameDarkAqua
                    frame = native.contentView().superview()
                    frame.layoutSubtreeIfNeeded()
                    bounds = frame.bounds()
                    rep = frame.bitmapImageRepForCachingDisplayInRect_(bounds)
                    frame.cacheDisplayInRect_toBitmapImageRep_(bounds, rep)
                    # Sample blank titlebar material between filename and actions.
                    x = int(rep.pixelsWide() / 2)
                    y = int(10 * rep.pixelsHigh() / bounds.size.height)
                    color = rep.colorAtX_y_(x, y).colorUsingColorSpace_(
                        _REAL_APPKIT.NSColorSpace.sRGBColorSpace())
                    brightness = sum((color.redComponent(), color.greenComponent(), color.blueComponent())) / 3
                    if dark:
                        self.assertLess(brightness, 0.4, 'Dark titlebar must not expose the white HTML background')
                    else:
                        self.assertGreater(brightness, 0.65)
                    delegate = owner._native_chrome_delegate
                    for control in [delegate.title_field, *delegate.controls.values()]:
                        self.assertEqual(
                            control.effectiveAppearance().bestMatchFromAppearancesWithNames_([
                                _REAL_APPKIT.NSAppearanceNameAqua,
                                _REAL_APPKIT.NSAppearanceNameDarkAqua]),
                            _REAL_APPKIT.NSAppearanceNameDarkAqua if dark else _REAL_APPKIT.NSAppearanceNameAqua)
            self.assertFalse(native.isVisible())
        finally:
            app.setAppearance_(previous)
            native.close()

    def test_toggle_buttons_expose_semantic_state_tint_and_accessibility_value(self):
        accent = _REAL_APPKIT.NSColor.controlAccentColor()
        neutral = _REAL_APPKIT.NSColor.secondaryLabelColor()
        self.assertEqual(accent.catalogNameComponent(), 'System')
        self.assertEqual(neutral.catalogNameComponent(), 'System')

        sidebar = self.delegate.controls['sidebar']
        edit = self.delegate.controls['edit']
        more = self.delegate.controls['more']

        for btn in (sidebar, edit, more):
            self.assertFalse(btn.isBordered())
            self.assertTrue(btn.isEnabled())

        # Initial unselected state
        for btn in (sidebar, edit):
            self.assertEqual(btn.state(), _REAL_APPKIT.NSControlStateValueOff)
            self.assertEqual(btn.contentTintColor(), neutral)
            self.assertEqual(btn.accessibilityValue(), 0)
        self.assertEqual(more.contentTintColor(), neutral)

        # Select sidebar only: semantic state updates, visual tint remains neutral gray
        self.delegate.sync({'sidebar': True, 'editing': False})
        self.assertEqual(sidebar.state(), _REAL_APPKIT.NSControlStateValueOn)
        self.assertEqual(sidebar.contentTintColor(), neutral)
        self.assertNotEqual(sidebar.contentTintColor(), accent)
        self.assertEqual(sidebar.accessibilityValue(), 1)
        self.assertEqual(edit.state(), _REAL_APPKIT.NSControlStateValueOff)
        self.assertEqual(edit.contentTintColor(), neutral)
        self.assertEqual(edit.accessibilityValue(), 0)

        # Swap to edit selected only: both sidebar and edit stay neutral gray, edit switches to active glyph
        self.delegate.sync({'sidebar': False, 'editing': True})
        self.assertEqual(sidebar.state(), _REAL_APPKIT.NSControlStateValueOff)
        self.assertEqual(sidebar.contentTintColor(), neutral)
        self.assertEqual(sidebar.accessibilityValue(), 0)
        self.assertEqual(edit.state(), _REAL_APPKIT.NSControlStateValueOn)
        self.assertEqual(edit.contentTintColor(), neutral)
        self.assertNotEqual(edit.contentTintColor(), accent)
        self.assertIs(edit.image(), self.delegate._edit_icon_on)
        self.assertTrue(edit.image().isTemplate())
        self.assertEqual(edit.accessibilityValue(), 1)

        # Blocking modal disables all real AppKit controls and blocks dispatch
        self.delegate.sync({'modalOpen': True})
        for idx, btn in enumerate(self.delegate.controls.values()):
            self.assertFalse(btn.isEnabled())
            self.delegate.performChromeAction_(SimpleNamespace(tag=lambda idx=idx: idx))
        self.browser.webview.evaluateJavaScript_completionHandler_.assert_not_called()

        # Closing modal re-enables all controls and preserves semantic state & neutral gray tint
        self.delegate.sync({'modalOpen': False})
        for btn in self.delegate.controls.values():
            self.assertTrue(btn.isEnabled())
        self.assertEqual(sidebar.contentTintColor(), neutral)
        self.assertEqual(edit.state(), _REAL_APPKIT.NSControlStateValueOn)
        self.assertEqual(edit.contentTintColor(), neutral)
        self.assertIs(edit.image(), self.delegate._edit_icon_on)
        self.assertEqual(edit.accessibilityValue(), 1)

        # Turning edit back off restores the outline edit icon
        self.delegate.sync({'editing': False})
        self.assertEqual(edit.state(), _REAL_APPKIT.NSControlStateValueOff)
        self.assertIs(edit.image(), self.delegate._edit_icon_off)
        self.assertEqual(edit.contentTintColor(), neutral)
        self.assertEqual(edit.accessibilityValue(), 0)

    def test_sidebar_icon_is_minimal_outline_with_single_divider_and_matches_toolbar_metrics(self):
        sidebar = self.delegate.controls['sidebar']
        img = sidebar.image()
        self.assertIsNotNone(img)
        self.assertTrue(img.isTemplate())
        self.assertEqual(img.accessibilityDescription(), 'Show or hide outline')
        sz = img.size()
        self.assertEqual((sz.width, sz.height), (18.0, 14.0))
        ar = img.alignmentRect()
        self.assertEqual((ar.origin.x, ar.origin.y, ar.size.width, ar.size.height), (0.0, 2.5, 18.0, 9.0))
        self.assertFalse(sidebar.isBordered())

        scale = 2
        w, h = int(round(sz.width * scale)), int(round(sz.height * scale))
        rep = _REAL_APPKIT.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, w, h, 8, 4, True, False, 'NSCalibratedRGBColorSpace', 0, 0)
        _REAL_APPKIT.NSGraphicsContext.saveGraphicsState()
        try:
            ctx = _REAL_APPKIT.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
            _REAL_APPKIT.NSGraphicsContext.setCurrentContext_(ctx)
            img.drawInRect_fromRect_operation_fraction_(
                _REAL_APPKIT.NSMakeRect(0, 0, w, h),
                _REAL_APPKIT.NSMakeRect(0, 0, sz.width, sz.height),
                2, 1.0)
        finally:
            _REAL_APPKIT.NSGraphicsContext.restoreGraphicsState()

        minx, miny, maxx, maxy = w, h, -1, -1
        for y in range(h):
            for x in range(w):
                if rep.colorAtX_y_(x, y).alphaComponent() > 0.1:
                    minx, maxx = min(minx, x), max(maxx, x)
                    miny, maxy = min(miny, y), max(maxy, y)
        self.assertAlmostEqual((maxx - minx + 1) / scale, 14.0, delta=0.5)
        self.assertAlmostEqual((maxy - miny + 1) / scale, 12.0, delta=0.5)

        # Every interior row must contain exactly 3 vertical strokes: left edge, one divider near left, right edge.
        for y_pt in (3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5, 10.0):
            y = int(round(y_pt * scale))
            runs = []
            in_run = False
            start = 0
            for x in range(w):
                inked = rep.colorAtX_y_(x, y).alphaComponent() > 0.5
                if inked and not in_run:
                    in_run, start = True, x
                elif not inked and in_run:
                    in_run = False
                    runs.append((start / scale, (x - start) / scale))
            self.assertEqual(len(runs), 3, f'Unexpected stroke runs at y={y_pt}: {runs}')
            left_edge, divider, right_edge = runs
            self.assertAlmostEqual(left_edge[1], 1.0, delta=0.25)
            self.assertAlmostEqual(divider[1], 1.0, delta=0.25)
            self.assertAlmostEqual(right_edge[1], 1.0, delta=0.25)
            self.assertLess(divider[0], sz.width / 2.0)
            self.assertGreater(divider[0], left_edge[0] + 2.5)
            self.assertGreater(right_edge[0] - divider[0], 5.0)

    def test_document_title_view_has_no_popup_path_control_and_updates_compactly(self):
        def collect_views(view):
            result = [view]
            for sub in view.subviews():
                result.extend(collect_views(sub))
            return result

        self.browser.window.title.return_value = 'a.md'
        self.browser.window.representedFilename.return_value = '/tmp/docs/a.md'
        item = self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None, 'document', True)
        root = item.view()
        self.assertIsNotNone(root)
        self.assertIsInstance(root, _REAL_APPKIT.NSView)
        label = self.delegate.title_field
        self.assertIsInstance(label, _REAL_APPKIT.NSTextField)
        self.assertIs(label.superview(), root)
        for view in collect_views(root):
            self.assertNotIsInstance(view, _REAL_APPKIT.NSPathControl)
            self.assertNotIsInstance(view, _REAL_APPKIT.NSPopUpButton)
        self.assertEqual(label.stringValue(), 'a.md')
        self.assertEqual(label.toolTip(), '/tmp/docs/a.md')
        self.assertFalse(label.isSelectable())
        self.assertEqual(label.lineBreakMode(), _REAL_APPKIT.NSLineBreakByTruncatingMiddle)
        short_max = item.maxSize().width
        self.assertLess(short_max, 120.0)
        # Verify vertical centering inside the 28pt container
        expected_y = round((28.0 - label.frame().size.height) / 2.0, 1)
        self.assertAlmostEqual(float(label.frame().origin.y), expected_y, delta=0.5)

        # Updating filename updates text, full-path tooltip, and width without reserving 260pt.
        new_name = 'longer-project-notes.md'
        new_path = f'/tmp/docs/{new_name}'
        self.browser.window.title.return_value = new_name
        self.browser.window.representedFilename.return_value = new_path
        self.delegate.sync({'title': new_name})
        self.assertEqual(label.stringValue(), new_name)
        self.assertEqual(label.toolTip(), new_path)
        self.assertGreater(item.maxSize().width, short_max)

        # Untitled fallback clears file path tooltip and updates displayed title.
        self.browser.window.title.return_value = 'Untitled'
        self.browser.window.representedFilename.return_value = ''
        self.delegate.sync({'title': 'fallback'})
        self.assertEqual(label.stringValue(), 'Untitled')
        self.assertEqual(label.toolTip(), 'Untitled')

    def test_chrome_icon_button_hover_pressed_and_disabled_states(self):
        item = self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None, 'more', True)
        button = item.view()
        self.assertIsInstance(button, _REAL_APPKIT.NSButton)
        self.assertIn('_ChromeIconButton', button.__class__.__name__)
        self.assertTrue(button.acceptsFirstMouse_(None))

        # Hover brightens tint to labelColor and sets _hovered
        button.mouseEntered_(None)
        self.assertTrue(bool(getattr(button, '_hovered', False)))
        self.assertEqual(button.contentTintColor(), _REAL_APPKIT.NSColor.labelColor())

        # Drawing hovered and pressed states succeeds in light and dark appearances
        for app_name in ('NSAppearanceNameAqua', 'NSAppearanceNameDarkAqua'):
            appearance = _REAL_APPKIT.NSAppearance.appearanceNamed_(app_name)
            if appearance is not None:
                button.setAppearance_(appearance)
            for pressed in (False, True):
                button.highlight_(pressed)
                button.drawRect_(button.bounds())
        button.highlight_(False)

        # Mouse exit clears _hovered and restores secondaryLabelColor
        button.mouseExited_(None)
        self.assertFalse(bool(getattr(button, '_hovered', False)))
        self.assertEqual(button.contentTintColor(), _REAL_APPKIT.NSColor.secondaryLabelColor())

        # Disabling clears hover and ignores subsequent mouseEntered_
        button.mouseEntered_(None)
        self.assertTrue(bool(getattr(button, '_hovered', False)))
        button.setEnabled_(False)
        self.assertFalse(bool(getattr(button, '_hovered', False)))
        button.mouseEntered_(None)
        self.assertFalse(bool(getattr(button, '_hovered', False)))
        button.setEnabled_(True)
        button.updateTrackingAreas()
        button.viewDidChangeEffectiveAppearance()

    def test_chrome_icon_button_cursor_lock(self):
        item = self.delegate.toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(None, 'edit', True)
        button = item.view()
        self.assertIs(button._delegate, self.delegate)
        button.updateTrackingAreas()
        areas = list(button.trackingAreas() or ())
        self.assertTrue(areas)
        opts = int(areas[0].options())
        self.assertTrue(opts & int(getattr(_REAL_APPKIT, 'NSTrackingMouseMoved', 0x02)))
        self.assertTrue(opts & int(getattr(_REAL_APPKIT, 'NSTrackingCursorUpdate', 0x04)))

        fake_cursor = mock.MagicMock()
        self.browser.webview.evaluateJavaScript_completionHandler_.reset_mock()
        with mock.patch.object(self.real_chrome, '_arrow_cursor', return_value=fake_cursor):
            button.mouseEntered_(None)
            button.mouseMoved_(None)
            button.cursorUpdate_(None)
            self.assertEqual(fake_cursor.set.call_count, 3)
            with mock.patch.object(button, 'addCursorRect_cursor_') as add_rect:
                button.resetCursorRects()
                add_rect.assert_called_once()
        calls = [c.args[0] for c in self.browser.webview.evaluateJavaScript_completionHandler_.call_args_list]
        self.assertEqual(calls, ["document.documentElement.classList.toggle('native-ui-cursor-arrow',true);"])

        # Disabled buttons still lock arrow cursor without showing hover highlight.
        button.mouseExited_(None)
        self.assertFalse(self.delegate._web_arrow_cursor)
        self.browser.webview.evaluateJavaScript_completionHandler_.reset_mock()
        button.setEnabled_(False)
        with mock.patch.object(self.real_chrome, '_arrow_cursor', return_value=fake_cursor):
            fake_cursor.set.reset_mock()
            button.mouseEntered_(None)
            fake_cursor.set.assert_called_once()
        self.assertFalse(bool(getattr(button, '_hovered', False)))
        self.assertTrue(self.delegate._web_arrow_cursor)
        button.mouseExited_(None)
        self.assertFalse(self.delegate._web_arrow_cursor)

    def test_titlebar_cursor_guard_and_web_bootstrap(self):
        fake_titlebar = mock.MagicMock()
        fake_titlebar.bounds.return_value = _REAL_APPKIT.NSMakeRect(0, 0, 800, 52)
        fake_close = mock.MagicMock()
        fake_close.superview.return_value = fake_titlebar
        self.browser.window.standardWindowButton_.return_value = fake_close
        self.browser.window.frame.return_value = _REAL_APPKIT.NSMakeRect(0, 0, 800, 600)

        self.delegate.install_titlebar_cursor_guard(self.browser.window)
        fake_titlebar.addTrackingArea_.assert_called_once()

        interior = mock.MagicMock()
        interior.locationInWindow.return_value = _REAL_APPKIT.NSMakePoint(400, 575)
        edge = mock.MagicMock()
        edge.locationInWindow.return_value = _REAL_APPKIT.NSMakePoint(400, 598)

        fake_cursor = mock.MagicMock()
        self.browser.webview.evaluateJavaScript_completionHandler_.reset_mock()
        with mock.patch.object(self.real_chrome, '_arrow_cursor', return_value=fake_cursor):
            self.delegate.mouseEntered_(interior)
            self.delegate.mouseMoved_(interior)
            self.delegate.cursorUpdate_(interior)
            self.assertEqual(fake_cursor.set.call_count, 3)
            # Outer resize edge preserves system resize cursor.
            self.delegate.mouseMoved_(edge)
            self.delegate.cursorUpdate_(edge)
            self.assertEqual(fake_cursor.set.call_count, 3)

        # Deduplicates overlapping sources ('titlebar' + button).
        sentinel = object()
        self.delegate.set_web_arrow_cursor(sentinel, True)
        self.delegate.mouseExited_(interior)
        self.assertTrue(self.delegate._web_arrow_cursor)
        self.delegate.set_web_arrow_cursor(sentinel, False)
        self.assertFalse(self.delegate._web_arrow_cursor)

        calls = [c.args[0] for c in self.browser.webview.evaluateJavaScript_completionHandler_.call_args_list]
        self.assertEqual(calls, [
            "document.documentElement.classList.toggle('native-ui-cursor-arrow',true);",
            "document.documentElement.classList.toggle('native-ui-cursor-arrow',false);",
        ])
        self.assertIn('native-titlebar-hover', self.real_chrome._BOOTSTRAP)
        css_text = (pathlib.Path(__file__).resolve().parents[1] / 'css' / 'app.css').read_text(encoding='utf-8')
        self.assertIn('html.native-titlebar-hover', css_text)


if __name__=='__main__':
    unittest.main()
