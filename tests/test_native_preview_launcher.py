"""Unit tests for native-prototype/run-production.command with mocked subprocesses."""
import contextlib
import io
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / 'native-prototype' / 'run-production.command'
LSREGISTER = (
    '/System/Library/Frameworks/CoreServices.framework/Frameworks/'
    'LaunchServices.framework/Support/lsregister'
)


class _FakeChild:
    def __init__(self, *, wait_results, poll_result=None):
        self._wait_results = list(wait_results)
        self._poll_result = poll_result
        self.terminated = False
        self.killed = False
        self.wait_calls = []

    def poll(self):
        return self._poll_result

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        result = self._wait_results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


class NativePreviewLauncherTests(unittest.TestCase):
    def _run_launcher(self, argv, env_patch, mock_run, mock_popen):
        with (
            mock.patch.dict(os.environ, env_patch, clear=False),
            mock.patch.object(sys, 'argv', argv),
            mock.patch.object(subprocess, 'run', mock_run),
            mock.patch.object(subprocess, 'Popen', mock_popen),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            runpy.run_path(str(LAUNCHER), run_name='__main__')

    def test_build_failure_cleans_temp_session_and_preserves_profile(self):
        with tempfile.TemporaryDirectory() as profile_tmp:
            profile = Path(profile_tmp)
            sentinel = profile / 'sentinel.txt'
            sentinel.write_text('keep-me', encoding='utf-8')
            run_calls = []

            def fake_run(cmd, **kwargs):
                run_calls.append((cmd, kwargs))
                if cmd == ['bash', 'scripts/build.sh']:
                    raise subprocess.CalledProcessError(1, cmd)
                return subprocess.CompletedProcess(cmd, 0)

            mock_popen = mock.MagicMock()

            with self.assertRaises(subprocess.CalledProcessError):
                self._run_launcher(
                    [str(LAUNCHER)],
                    {'MDPREVIEW_PREVIEW_DATA_DIR': str(profile)},
                    fake_run,
                    mock_popen,
                )

            mock_popen.assert_not_called()
            self.assertEqual(len(run_calls), 2)
            build_cmd, build_kwargs = run_calls[0]
            self.assertEqual(build_cmd, ['bash', 'scripts/build.sh'])
            self.assertTrue(build_kwargs['check'])
            build_dir = Path(build_kwargs['env']['MDPREVIEW_BUILD_DIR'])
            dist_dir = Path(build_kwargs['env']['MDPREVIEW_DIST_DIR'])
            session = dist_dir.parent
            temp_app = dist_dir / 'mdPreview.app'

            ls_cmd, _ = run_calls[1]
            self.assertEqual(ls_cmd, [LSREGISTER, '-u', str(temp_app)])
            self.assertFalse(str(temp_app).startswith('/Applications'))
            self.assertFalse(build_dir.exists())
            self.assertFalse(session.exists())
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep-me')

    def test_interrupted_process_terminates_child_and_cleans_temp_session(self):
        with tempfile.TemporaryDirectory() as profile_tmp:
            profile = Path(profile_tmp)
            sentinel = profile / 'sentinel.txt'
            sentinel.write_text('keep-me', encoding='utf-8')
            run_calls = []
            popen_calls = []
            child = _FakeChild(wait_results=[KeyboardInterrupt(), -15], poll_result=None)

            def fake_run(cmd, **kwargs):
                run_calls.append((cmd, kwargs))
                return subprocess.CompletedProcess(cmd, 0)

            def fake_popen(cmd, **kwargs):
                popen_calls.append((cmd, kwargs))
                return child

            with self.assertRaises(KeyboardInterrupt):
                self._run_launcher(
                    [str(LAUNCHER), 'sample.md'],
                    {'MDPREVIEW_PREVIEW_DATA_DIR': str(profile)},
                    fake_run,
                    fake_popen,
                )

            self.assertEqual(len(popen_calls), 1)
            launch_cmd, launch_kwargs = popen_calls[0]
            temp_app = Path(launch_kwargs['env']['MDPREVIEW_DIST_DIR']) / 'mdPreview.app'
            session = temp_app.parent.parent
            self.assertEqual(launch_cmd, [str(temp_app / 'Contents/MacOS/mdPreview'), 'sample.md'])
            self.assertEqual(launch_kwargs['env']['MDPREVIEW_DATA_DIR'], str(profile))
            self.assertEqual(launch_kwargs['env']['MDPREVIEW_DISABLE_UPDATES'], '1')
            self.assertFalse(str(temp_app).startswith('/Applications'))

            self.assertTrue(child.terminated)
            self.assertFalse(child.killed)
            self.assertEqual(child.wait_calls, [None, 10])

            ls_cmd, _ = run_calls[-1]
            self.assertEqual(ls_cmd, [LSREGISTER, '-u', str(temp_app)])
            self.assertFalse(str(ls_cmd[2]).startswith('/Applications'))
            self.assertFalse(session.exists())
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep-me')

    def test_interrupted_process_kills_child_on_terminate_timeout(self):
        with tempfile.TemporaryDirectory() as profile_tmp:
            profile = Path(profile_tmp)
            sentinel = profile / 'sentinel.txt'
            sentinel.write_text('keep-me', encoding='utf-8')
            run_calls = []
            child = _FakeChild(
                wait_results=[
                    KeyboardInterrupt(),
                    subprocess.TimeoutExpired(cmd='mdPreview', timeout=10),
                    -9,
                ],
                poll_result=None,
            )

            def fake_run(cmd, **kwargs):
                run_calls.append((cmd, kwargs))
                return subprocess.CompletedProcess(cmd, 0)

            with self.assertRaises(KeyboardInterrupt):
                self._run_launcher(
                    [str(LAUNCHER)],
                    {'MDPREVIEW_PREVIEW_DATA_DIR': str(profile)},
                    fake_run,
                    mock.MagicMock(return_value=child),
                )

            self.assertTrue(child.terminated)
            self.assertTrue(child.killed)
            self.assertEqual(child.wait_calls, [None, 10, None])

            build_env = run_calls[0][1]['env']
            temp_app = Path(build_env['MDPREVIEW_DIST_DIR']) / 'mdPreview.app'
            session = temp_app.parent.parent
            self.assertEqual(run_calls[-1][0], [LSREGISTER, '-u', str(temp_app)])
            self.assertFalse(str(temp_app).startswith('/Applications'))
            self.assertFalse(session.exists())
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep-me')


if __name__ == '__main__':
    unittest.main()
