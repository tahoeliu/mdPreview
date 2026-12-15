"""A native window is presented only for the document which finished loading."""
import sys
import types
import unittest
from unittest.mock import Mock, patch
import mdPreview as app


class DocumentPresentationTests(unittest.TestCase):
    def test_show_and_layout_are_dispatched_to_main_thread(self):
        api=app.MarkdownAPI();api.window=Mock(uid='opening');api.presentation_pending=True
        browser=Mock();browser.window.isVisible.return_value=True
        scheduled=[]
        helper=types.SimpleNamespace(callAfter=scheduled.append)
        cocoa=types.SimpleNamespace(BrowserView=types.SimpleNamespace(instances={'opening':browser}))
        with patch.object(app,'HAS_COCOA',True), patch.dict(sys.modules,{'PyObjCTools':types.SimpleNamespace(AppHelper=helper),'webview.platforms.cocoa':cocoa}):
            self.assertFalse(api.document_presented('stale'))
            self.assertTrue(api.document_presented(api.document_id))
            api.window.show.assert_not_called()
            scheduled.pop()()
            api.window.show.assert_called_once()
            browser.webview.layoutSubtreeIfNeeded.assert_called_once()
            self.assertFalse(api.presentation_pending)
            api.document_presented(api.document_id)
            api.document_id='replaced'
            scheduled.pop()()
            api.window.show.assert_called_once()

if __name__=='__main__':unittest.main()
