import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mdpreview_core.release import install_named_bundle
from mdpreview_core.update_runtime import RuntimeLease, transaction_root
from mdpreview_core.update_storage import private_write


class NamedInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.old = self.root / 'mdPreview.app'
        self.new = self.root / 'mdCanvas.app'
        self.stage = self.root / 'staged.app'
        self.make(self.stage, 'new')
        self.verifier = patch('mdpreview_core.release.verify_bundle', return_value='3.1.1')
        self.verifier.start()
        self.addCleanup(self.verifier.stop)

    def make(self, app, value):
        binary = app / 'Contents/MacOS/mdPreview'
        binary.parent.mkdir(parents=True)
        binary.write_text(value)

    def install(self, ready=lambda app: True):
        install_named_bundle(self.stage, self.new, lambda app: None, lambda app: None, ready)

    def test_legacy_migration_and_subsequent_upgrade(self):
        self.make(self.old, 'old')
        self.install()
        self.assertFalse(self.old.exists())
        self.assertEqual((self.new / 'Contents/MacOS/mdPreview').read_text(), 'new')
        self.install()
        self.assertTrue(self.new.exists())

    def test_failure_restores_legacy(self):
        self.make(self.old, 'old')
        with self.assertRaises(RuntimeError):
            self.install(lambda app: False)
        self.assertEqual((self.old / 'Contents/MacOS/mdPreview').read_text(), 'old')
        self.assertFalse(self.new.exists())

    def test_collision_preserves_both(self):
        self.make(self.old, 'old')
        self.make(self.new, 'other')
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual((self.old / 'Contents/MacOS/mdPreview').read_text(), 'old')
        self.assertEqual((self.new / 'Contents/MacOS/mdPreview').read_text(), 'other')

    def test_runtime_lock_blocks_install(self):
        self.make(self.old, 'old')
        with RuntimeLease(self.old):
            with self.assertRaises(BlockingIOError):
                self.install()
        self.assertTrue(self.old.exists())

    def journal(self, state):
        root = transaction_root(self.new)
        nonce = 'a' * 32
        identity = {'version': '1.0.0'}
        value = {'schema': 1, 'nonce': nonce, 'state': state, 'destination': str(self.old),
                 'previous': str(root / nonce / 'previous.app'),
                 'prepared': str(root / nonce / 'prepared.app'),
                 'rejected': str(root / nonce / 'rejected.app'),
                 'oldIdentity': identity, 'newIdentity': identity}
        private_write(root / 'journal.json', value)
        return root / 'journal.json', value

    def test_terminal_journal_is_preserved_across_repeated_installs(self):
        self.make(self.old, 'old')
        journal, _ = self.journal('ready')
        before = journal.read_bytes()
        self.install()
        self.install()
        self.assertEqual(journal.read_bytes(), before)

    def test_unfinished_journal_blocks_install(self):
        self.make(self.old, 'old')
        journal, _ = self.journal('launching')
        before = journal.read_bytes()
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(journal.read_bytes(), before)
        self.assertTrue(self.old.exists())
        self.assertFalse(self.new.exists())


if __name__ == '__main__':
    unittest.main()
