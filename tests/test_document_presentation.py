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

if __name__=='__main__':unittest.main()
