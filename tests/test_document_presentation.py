"""A native window is presented only for the document which finished loading."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import mdPreview as app
from mdpreview_core.watcher import Watcher


class DocumentPresentationTests(unittest.TestCase):
    def test_render_ready_presents_each_window_without_waiting_for_js_timers(self):
        api = app.MarkdownAPI()
        api.presentation_pending = True
        ready = Mock()
        ready.is_set.return_value = True  # Another document already opened.
        with patch.object(app, '_UI_READY', ready), patch.object(api, 'document_presented') as present:
            api.startup_ready(200)
            present.assert_called_once_with(api.document_id)
        api.presentation_pending = False
        with patch.object(app, '_UI_READY', ready), patch.object(api, 'document_presented') as present:
            api.startup_ready(200)
            present.assert_not_called()

    def test_watcher_dispatches_on_main_thread_for_current_document_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'document.md')
            Path(path).write_text('before')
            api = app.MarkdownAPI(path)
            api.baseline_stamp = Watcher.stamp(path)
            api.window = Mock()
            Path(path).write_text('after')
            helper = Mock()
            with (
                patch.object(app, 'HAS_COCOA', True),
                patch.object(app, 'AppHelper', helper, create=True),
                patch.object(app, '_dispatch_js_to', create=True) as dispatch,
            ):
                api._external_change(path, Watcher.stamp(path))
                dispatch.assert_not_called()
                helper.callAfter.call_args.args[0]()
                dispatch.assert_called_once()
                self.assertIs(dispatch.call_args.args[0], api.window)

                api._external_change(path, Watcher.stamp(path))
                notify = helper.callAfter.call_args.args[0]
                api.file_path = str(Path(folder)/'save-as.md')
                notify()
                dispatch.assert_called_once()

                api.file_path = path
                api.document_id = 'replaced'
                notify()
                dispatch.assert_called_once()

    def test_failed_native_window_creation_can_be_retried(self):
        window = Mock()
        path = '/example/retry.md'
        with (
            patch.object(app, 'HAS_COCOA', False),
            patch.object(app, '_opened_files', set()),
            patch.object(app, '_window_apis', {}),
            patch.object(app, '_window_count', [0]),
            patch.object(app, '_set_active_window'),
            patch.object(app, '_saved_window_geometry', return_value={}),
            patch.object(app.webview, 'create_window', side_effect=[RuntimeError('failed'), window]) as create,
        ):
            self.assertIsNone(app.create_window(path, x=0, y=0))
            self.assertNotIn(path, app._opened_files)
            self.assertIs(app.create_window(path, x=0, y=0), window)
            self.assertEqual(create.call_count, 2)

    def test_apple_event_does_not_open_directory_named_like_document(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)/'notes.md'
            directory.mkdir()
            with patch.object(app, '_create_window_safely') as create:
                app.handle_opened_file(str(directory))
            create.assert_not_called()

    def test_show_and_layout_are_dispatched_to_main_thread(self):
        api=app.MarkdownAPI();api.window=Mock(uid='opening');api.presentation_pending=True
        browser=Mock();browser.window.isVisible.return_value=False
        scheduled=[]
        def show():
            scheduled.append(lambda: setattr(browser.window.isVisible, 'return_value', True))
        api.window.show.side_effect=show
        helper=types.SimpleNamespace(callAfter=scheduled.append)
        cocoa=types.SimpleNamespace(BrowserView=types.SimpleNamespace(instances={'opening':browser}))
        with patch.object(app,'HAS_COCOA',True), patch.dict(sys.modules,{'PyObjCTools':types.SimpleNamespace(AppHelper=helper),'webview.platforms.cocoa':cocoa}):
            self.assertFalse(api.document_presented('stale'))
            self.assertTrue(api.document_presented(api.document_id))
            api.window.show.assert_not_called()
            scheduled.pop()()
            api.window.show.assert_called_once()
            browser.webview.layoutSubtreeIfNeeded.assert_not_called()
            scheduled.pop(0)()  # Cocoa makes the window visible.
            scheduled.pop(0)()  # Only then invalidate the view.
            browser.webview.layoutSubtreeIfNeeded.assert_called_once()
            self.assertFalse(api.presentation_pending)
            api.document_presented(api.document_id)
            api.document_id='replaced'
            scheduled.pop()()
            api.window.show.assert_called_once()

    def test_replaced_document_is_not_invalidated_after_show(self):
        api=app.MarkdownAPI();api.window=Mock(uid='opening');api.presentation_pending=True
        browser=Mock();browser.window.isVisible.return_value=True
        scheduled=[]
        helper=types.SimpleNamespace(callAfter=scheduled.append)
        cocoa=types.SimpleNamespace(BrowserView=types.SimpleNamespace(instances={'opening':browser}))
        with patch.object(app,'HAS_COCOA',True), patch.dict(sys.modules,{'PyObjCTools':types.SimpleNamespace(AppHelper=helper),'webview.platforms.cocoa':cocoa}):
            api.document_presented(api.document_id)
            scheduled.pop(0)()
            api.document_id='replaced'
            scheduled.pop(0)()
            browser.webview.setNeedsDisplay_.assert_not_called()

class NativeSelftestDispatchTests(unittest.TestCase):
    def test_integrity_script_is_scheduled_on_the_appkit_thread(self):
        window = Mock()
        helper = Mock()
        ready = Mock()
        ready.wait.return_value = True
        def immediate_thread(*, target, **kwargs):
            return types.SimpleNamespace(start=target)
        with (patch.object(app, 'HAS_COCOA', True),
              patch.object(app, 'AppHelper', helper, create=True),
              patch.object(app, '_UI_READY', ready),
              patch.object(app, '_dispatch_js_to', create=True) as dispatch,
              patch.object(app.threading, 'Thread', side_effect=immediate_thread),
              patch.object(sys, 'argv', ['mdPreview', '--selftest-integrity'])):
            app._maybe_run_selftest(window)
            dispatch.assert_not_called()
            callback, target, script = helper.callAfter.call_args.args
            self.assertIs(callback, dispatch)
            self.assertIs(target, window)
            self.assertIn('native_integrity_completed', script)

    def test_post_ready_window_report_waits_for_two_hop_cocoa_show(self):
        api = app.MarkdownAPI()
        api.window = Mock(uid='opening')
        api.presentation_pending = True
        native_window = Mock()
        native_window.title.return_value = 'native.md'
        native_window.isVisible.return_value = False
        native_window.isKeyWindow.return_value = False
        native_window.occlusionState.return_value = 8192
        webview = Mock()
        webview.URL.return_value = 'http://127.0.0.1/index.html'
        webview.isLoading.return_value = False
        webview.estimatedProgress.return_value = 1.0
        webview.evaluateJavaScript_completionHandler_.side_effect = (
            lambda _probe, cb: cb('{"readyState":"complete","visibilityState":"visible","hidden":false}', None)
        )
        browser = Mock(window=native_window, webview=webview)
        queue = []

        def call_after(fn, *args):
            queue.append(lambda: fn(*args))

        api.window.show.side_effect = lambda: call_after(
            lambda: setattr(native_window.isVisible, 'return_value', True)
        )
        ns_app = Mock()
        ns_app.isActive.return_value = True
        ns_app.windows.return_value = [native_window]
        front = Mock()
        front.localizedName.return_value = 'mdPreview'
        workspace = Mock()
        workspace.frontmostApplication.return_value = front
        written = {}

        def fake_write(path, content):
            written[path] = content

        helper = types.SimpleNamespace(callAfter=call_after)
        cocoa = types.SimpleNamespace(BrowserView=types.SimpleNamespace(instances={'opening': browser}))
        appkit = types.SimpleNamespace(
            NSApplication=types.SimpleNamespace(sharedApplication=lambda: ns_app),
            NSWorkspace=types.SimpleNamespace(sharedWorkspace=lambda: workspace),
        )
        quartz = types.SimpleNamespace(
            CGSessionCopyCurrentDictionary=lambda: {'CGSSessionScreenIsLocked': False}
        )
        with (
            patch.object(app, 'HAS_COCOA', True),
            patch.object(app, '_window_apis', {id(api.window): api}),
            patch.object(app, '_safe_write_text', side_effect=fake_write),
            patch.dict(sys.modules, {
                'PyObjCTools': types.SimpleNamespace(AppHelper=helper),
                'webview.platforms.cocoa': cocoa,
                'AppKit': appkit,
                'Quartz': quartz,
            }),
        ):
            # Queue document_presented (hop 1: repaint -> window.show() -> hop 2: _show),
            # then immediately start the post-ready report from another thread.
            api.document_presented(api.document_id)
            worker = app.threading.Thread(target=app._write_ui_timeout_report, args=(api.window, 0))
            worker.start()
            while len(queue) < 2:
                app.time.sleep(0.001)
            while queue:
                queue.pop(0)()
            worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(written), 1)
            report = app.json.loads(next(iter(written.values())))
            self.assertTrue(report['windows'][0]['visible'])
            self.assertFalse(report['screenLocked'])
            self.assertEqual(report['frontmostApp'], 'mdPreview')
            self.assertFalse(report['presentationPending'])

    def test_post_ready_window_report_includes_native_format_and_find_geometry(self):
        def rect(x, y, w, h):
            return types.SimpleNamespace(
                origin=types.SimpleNamespace(x=x, y=y),
                size=types.SimpleNamespace(width=w, height=h),
            )

        host_view = Mock()
        host_view.frame.return_value = rect(0.0, 0.0, 900.0, 700.0)
        bar_view = Mock()
        bar_view.frame.return_value = rect(0.0, 658.0, 900.0, 42.0)
        bar_view.isHidden.return_value = True
        overlay = Mock()
        overlay.frame.return_value = rect(540.0, 650.0, 344.0, 38.0)
        overlay.isHidden.return_value = True
        overlay.superview.return_value = host_view

        outline_widget = Mock()
        outline_widget.numberOfRows.return_value = 3
        outline = types.SimpleNamespace(
            installed=True,
            outline=outline_widget,
            sidebar_width=lambda: 220.0,
        )
        fmt = types.SimpleNamespace(
            installed=True,
            _visible=False,
            host_view=host_view,
            bar_view=bar_view,
            buttons={'bold': Mock(), 'italic': Mock()},
        )
        find = types.SimpleNamespace(
            installed=True,
            _visible=False,
            _source=False,
            host_view=host_view,
            overlay=overlay,
        )

        api = app.MarkdownAPI()
        api.window = Mock(uid='native-controllers')
        api.window._native_outline = outline
        api.window._native_format = fmt
        api.window._native_find = find
        api.presentation_pending = False

        content_view = Mock()
        content_view.bounds.return_value = rect(0.0, 0.0, 1120.0, 700.0)
        native_window = Mock()
        native_window.title.return_value = 'native.md'
        native_window.isVisible.return_value = True
        native_window.isKeyWindow.return_value = False
        native_window.occlusionState.return_value = 0
        native_window.contentView.return_value = content_view

        webview = Mock()
        webview.URL.return_value = 'http://127.0.0.1/index.html'
        webview.isLoading.return_value = False
        webview.estimatedProgress.return_value = 1.0
        webview.frame.return_value = rect(0.0, 0.0, 900.0, 700.0)
        webview.superview.return_value = host_view
        captured_probe = {}

        def eval_js(script, cb):
            captured_probe['script'] = script
            cb('{"readyState":"complete","nativeChrome":true,"nativeOutline":true,"nativeFormat":true,"nativeFind":true}', None)

        webview.evaluateJavaScript_completionHandler_.side_effect = eval_js
        browser = Mock(window=native_window, webview=webview)
        ns_app = Mock()
        ns_app.isActive.return_value = True
        ns_app.windows.return_value = [native_window]
        workspace = Mock()
        workspace.frontmostApplication.return_value = Mock(localizedName=lambda: 'mdPreview')
        written = {}
        helper = types.SimpleNamespace(callAfter=lambda fn, *args: fn(*args))
        cocoa = types.SimpleNamespace(BrowserView=types.SimpleNamespace(instances={'native-controllers': browser}))
        appkit = types.SimpleNamespace(
            NSApplication=types.SimpleNamespace(sharedApplication=lambda: ns_app),
            NSWorkspace=types.SimpleNamespace(sharedWorkspace=lambda: workspace),
        )
        quartz = types.SimpleNamespace(
            CGSessionCopyCurrentDictionary=lambda: {'CGSSessionScreenIsLocked': True}
        )
        with (
            patch.object(app, 'HAS_COCOA', True),
            patch.object(app, '_window_apis', {id(api.window): api}),
            patch.object(app, '_safe_write_text', side_effect=lambda p, c: written.__setitem__(p, c)),
            patch.dict(sys.modules, {
                'PyObjCTools': types.SimpleNamespace(AppHelper=helper),
                'webview.platforms.cocoa': cocoa,
                'AppKit': appkit,
                'Quartz': quartz,
            }),
        ):
            app._write_ui_timeout_report(api.window, 0)

        self.assertEqual(len(written), 1)
        report = app.json.loads(next(iter(written.values())))
        self.assertIn('nativeChrome', captured_probe['script'])
        self.assertIn('nativeFormat', captured_probe['script'])
        self.assertIn('nativeFind', captured_probe['script'])
        self.assertEqual(report['nativeOutline'], {
            'installed': True,
            'rows': 3,
            'sidebarWidth': 220.0,
            'webWidth': 900.0,
            'containerWidth': 1120.0,
        })
        self.assertEqual(report['nativeFormat'], {
            'installed': True,
            'visible': False,
            'barHidden': True,
            'barWidth': 900.0,
            'barHeight': 42.0,
            'hostWidth': 900.0,
            'hostHeight': 700.0,
            'webWidth': 900.0,
            'webHeight': 700.0,
            'webviewInHost': True,
            'buttonCount': 2,
        })
        self.assertEqual(report['nativeFind'], {
            'installed': True,
            'visible': False,
            'source': False,
            'overlayHidden': True,
            'overlayX': 540.0,
            'overlayY': 650.0,
            'overlayWidth': 344.0,
            'overlayHeight': 38.0,
            'hostWidth': 900.0,
            'hostHeight': 700.0,
            'overlayInHost': True,
        })
        probe = app.json.loads(report['probe'])
        self.assertTrue(probe['nativeChrome'])
        self.assertTrue(probe['nativeOutline'])
        self.assertTrue(probe['nativeFormat'])
        self.assertTrue(probe['nativeFind'])

if __name__=='__main__':unittest.main()
