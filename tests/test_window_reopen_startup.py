"""Regression tests for startup presentation fallback, JS timeout, and Dock reopen."""
import sys
import threading
import types
import unittest
from unittest import mock

import mdPreview


class _FakeWindow:
    def __init__(self):
        self.show_calls = 0

    def show(self):
        self.show_calls += 1


class _FakeApi:
    def __init__(self, window, presentation_pending=True):
        self.window = window
        self.presentation_pending = presentation_pending


class StartupReopenTests(unittest.TestCase):
    def setUp(self):
        self._orig_apis = dict(mdPreview._window_apis)
        self._orig_hidden = dict(mdPreview._hidden_windows)
        self._orig_has_cocoa = mdPreview.HAS_COCOA
        self._orig_ui_ready = mdPreview._UI_READY.is_set()
        self._orig_quit_req = mdPreview._QUIT_REQUESTED.is_set()
        mdPreview._window_apis.clear()
        mdPreview._hidden_windows.clear()
        mdPreview.HAS_COCOA = True
        mdPreview._UI_READY.clear()
        mdPreview._QUIT_REQUESTED.clear()

    def tearDown(self):
        mdPreview._window_apis.clear()
        mdPreview._window_apis.update(self._orig_apis)
        mdPreview._hidden_windows.clear()
        mdPreview._hidden_windows.update(self._orig_hidden)
        mdPreview.HAS_COCOA = self._orig_has_cocoa
        if self._orig_ui_ready:
            mdPreview._UI_READY.set()
        else:
            mdPreview._UI_READY.clear()
        if self._orig_quit_req:
            mdPreview._QUIT_REQUESTED.set()
        else:
            mdPreview._QUIT_REQUESTED.clear()

    def test_focus_window_force_show_clears_pending(self):
        win = _FakeWindow()
        api = _FakeApi(win, presentation_pending=True)
        mdPreview._window_apis[id(win)] = api

        self.assertTrue(mdPreview._focus_window(win, force_show=False))
        self.assertEqual(win.show_calls, 0)
        self.assertTrue(api.presentation_pending)

        self.assertTrue(mdPreview._focus_window(win, force_show=True))
        self.assertEqual(win.show_calls, 1)
        self.assertFalse(api.presentation_pending)

    def test_show_pending_or_unseen_windows_ignores_intentionally_hidden(self):
        stuck = _FakeWindow()
        stuck_api = _FakeApi(stuck, presentation_pending=True)
        closed = _FakeWindow()
        closed_api = _FakeApi(closed, presentation_pending=True)
        mdPreview._window_apis[id(stuck)] = stuck_api
        mdPreview._window_apis[id(closed)] = closed_api
        mdPreview._hidden_windows[id(closed)] = closed

        self.assertTrue(mdPreview._show_pending_or_unseen_windows())
        self.assertEqual(stuck.show_calls, 1)
        self.assertFalse(stuck_api.presentation_pending)
        self.assertEqual(closed.show_calls, 0)
        self.assertTrue(closed_api.presentation_pending)

    def test_presentation_fallback_reveals_stuck_window(self):
        win = _FakeWindow()
        api = _FakeApi(win, presentation_pending=True)
        mdPreview._window_apis[id(win)] = api
        revealed = threading.Event()
        orig_show = win.show

        def tracked_show():
            orig_show()
            revealed.set()

        win.show = tracked_show
        fake_app_helper = types.SimpleNamespace(callAfter=lambda fn: fn())
        fake_pyobjctools = types.SimpleNamespace(AppHelper=fake_app_helper)
        with mock.patch.dict(sys.modules, {'PyObjCTools': fake_pyobjctools, 'PyObjCTools.AppHelper': fake_app_helper}):
            timer = mdPreview._schedule_presentation_fallback(win, api, delay=0.05)
            self.assertIsNotNone(timer)
            self.assertTrue(revealed.wait(timeout=1.5))
        self.assertFalse(api.presentation_pending)
        self.assertEqual(win.show_calls, 1)

    def test_presentation_fallback_skips_ready_or_hidden_window(self):
        ready_win = _FakeWindow()
        ready_api = _FakeApi(ready_win, presentation_pending=False)
        hidden_win = _FakeWindow()
        hidden_api = _FakeApi(hidden_win, presentation_pending=True)
        mdPreview._window_apis[id(ready_win)] = ready_api
        mdPreview._window_apis[id(hidden_win)] = hidden_api
        mdPreview._hidden_windows[id(hidden_win)] = hidden_win

        t1 = mdPreview._schedule_presentation_fallback(ready_win, ready_api, delay=0.02)
        t2 = mdPreview._schedule_presentation_fallback(hidden_win, hidden_api, delay=0.02)
        t1.join(timeout=1.0)
        t2.join(timeout=1.0)
        self.assertEqual(ready_win.show_calls, 0)
        self.assertEqual(hidden_win.show_calls, 0)

    def test_safe_evaluate_js_adaptive_timeouts(self):
        captured = []

        class _FakeBrowserView:
            app = types.SimpleNamespace(isRunning=lambda: True)
            evaluate_js = None

        class _FakeCocoa:
            BrowserView = _FakeBrowserView
            AppHelper = types.SimpleNamespace(callAfter=lambda fn: None)

        fake_sem_cls = mock.MagicMock()

        def make_sem(_):
            sem = mock.MagicMock()

            def acquire(timeout=None):
                captured.append(timeout)
                return False

            sem.acquire.side_effect = acquire
            return sem

        fake_sem_cls.side_effect = make_sem
        fake_webview_mod = types.ModuleType('webview')
        fake_platforms = types.ModuleType('webview.platforms')
        with (
            mock.patch.dict(sys.modules, {
                'webview': fake_webview_mod,
                'webview.platforms': fake_platforms,
                'webview.platforms.cocoa': _FakeCocoa,
            }),
            mock.patch.object(mdPreview.threading, 'Semaphore', fake_sem_cls),
        ):
            mdPreview.patch_evaluate_js()
            view = types.SimpleNamespace(webview=object())

            mdPreview._UI_READY.clear()
            mdPreview._QUIT_REQUESTED.clear()
            with self.assertRaises(TimeoutError):
                _FakeBrowserView.evaluate_js(view, '1+1')

            mdPreview._UI_READY.set()
            with self.assertRaises(TimeoutError):
                _FakeBrowserView.evaluate_js(view, '1+1')

            mdPreview._QUIT_REQUESTED.set()
            with self.assertRaises(TimeoutError):
                _FakeBrowserView.evaluate_js(view, '1+1')

        self.assertEqual(captured, [
            mdPreview.EVALUATE_JS_STARTUP_TIMEOUT,
            mdPreview.EVALUATE_JS_RUNTIME_TIMEOUT,
            mdPreview.EVALUATE_JS_TIMEOUT,
        ])


if __name__ == '__main__':
    unittest.main()
