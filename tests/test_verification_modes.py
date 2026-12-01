"""Foreground verification must not launch an app without explicit opt-in."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class VerificationModesTests(unittest.TestCase):
    def test_native_acceptance_refuses_before_creating_a_session(self):
        sessions = ROOT / 'WorkSpace/native-verification'
        before = set(sessions.iterdir()) if sessions.exists() else set()
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/verify-native.py'), '--app', '/nonexistent/mdPreview.app'],
            capture_output=True, text=True, timeout=10, env={**os.environ, 'CI': '1'})
        self.assertEqual(result.returncode, 2)
        self.assertIn('--allow-visible-windows', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(set(sessions.iterdir()) if sessions.exists() else set(), before)

    def test_cold_start_refuses_before_reading_or_launching_the_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'cold.json'
            result = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/measure-cold-start.py'),
                 '--app', '/nonexistent/mdPreview.app', '--out', str(target)],
                capture_output=True, text=True, timeout=10, env={**os.environ, 'CI': '1'})
            self.assertEqual(result.returncode, 2)
            self.assertIn('--allow-visible-windows', result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            self.assertFalse(target.exists())

    def test_local_runner_explains_quiet_and_deferred_checks_without_app_configuration(self):
        env = {key: value for key, value in os.environ.items()
               if key not in ('MDPREVIEW_VERIFY_APP', 'MDPREVIEW_VERIFY_ARCH')}
        result = subprocess.run(['bash', str(ROOT / 'scripts/verify-all.sh'), '--help'],
                                env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('headless browser tests', result.stdout)
        self.assertIn('Deferred to CI', result.stdout)
        self.assertIn('Explicit desktop session only', result.stdout)

    def test_unknown_flags_fail_before_running_checks(self):
        result = subprocess.run(['bash', str(ROOT / 'scripts/verify-all.sh'), '--all'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn('Unknown option', result.stderr)
        self.assertNotIn('静态与供应链检查', result.stdout)


if __name__ == '__main__':
    unittest.main()
