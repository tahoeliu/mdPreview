import hashlib
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

import mdPreview as app
from mdpreview_core.storage import DraftStore


class DocumentDraftMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name, value in [('DRAFT_DIR', str(self.root / 'drafts')),
                            ('CONFIG_FILE', str(self.root / 'config.json')),
                            ('LEGACY_CONFIG_FILE', str(self.root / 'legacy.json')),
                            ('APP_SUPPORT_DIR', str(self.root))]:
            patch = mock.patch.object(app, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.old = self.root / 'old.md'
        self.old.write_text('baseline')
        self.dest = self.root / 'destination'
        self.dest.mkdir()
        self.api = app.MarkdownAPI(str(self.old))
        self.api.get_initial_content()
        self.assertTrue(self.api.store_content('unsaved', 3, self.api.document_id)['success'])
        self.store = DraftStore(app.DRAFT_DIR)

    def perform(self, method):
        return (self.api.rename_document('new.md') if method == 'rename'
                else self.api.move_document(str(self.dest), save_first=False))

    def target(self, method):
        return self.root / 'new.md' if method == 'rename' else self.dest / 'old.md'

    def test_dirty_draft_moves_with_document(self):
        for method in ('rename', 'move'):
            with self.subTest(method=method):
                if method == 'move':
                    self.setUp()
                self.assertTrue(self.perform(method)['success'])
                record = self.store.read(str(self.target(method)), self.api.document_id)
                self.assertIsNotNone(record)
                self.assertEqual((record['content'], record['revision'], record['baselineHash']),
                                 ('unsaved', 3, hashlib.sha256(b'baseline').hexdigest()))
                self.assertIsNone(self.store.read(str(self.old), self.api.document_id))
                self.assertEqual(self.target(method).read_text(), 'baseline')

    def test_failed_new_draft_preserves_old_and_aborts(self):
        for method in ('rename', 'move'):
            with self.subTest(method=method):
                with mock.patch.object(app, '_write_draft', return_value=None):
                    result = self.perform(method)
                self.assertFalse(result['success'])
                self.assertTrue(self.old.exists())
                self.assertFalse(self.target(method).exists())
                self.assertEqual(self.store.read(str(self.old), self.api.document_id)['content'], 'unsaved')
                self.assertEqual(self.api.file_path, str(self.old))

    def test_failed_file_move_keeps_original_draft(self):
        for method in ('rename', 'move'):
            with self.subTest(method=method):
                with mock.patch('shutil.move', side_effect=OSError('move failed')):
                    self.assertFalse(self.perform(method)['success'])
                self.assertTrue(self.old.exists())
                self.assertEqual(self.store.read(str(self.old), self.api.document_id)['content'], 'unsaved')

    def test_foreign_destination_draft_blocks_move_and_rename(self):
        for method in ('rename', 'move'):
            with self.subTest(method=method):
                target = str(self.target(method))
                foreign = str(uuid.uuid4())
                self.store.write(target, foreign, 7, 'another recovery', 'original hash')
                with mock.patch('shutil.move', side_effect=OSError('move failed')) as move:
                    result = self.perform(method)
                self.assertFalse(result['success'])
                self.assertTrue(self.old.exists())
                self.assertFalse(self.target(method).exists())
                self.assertEqual(self.api.file_path, str(self.old))
                self.assertEqual(self.store.read(str(self.old), self.api.document_id)['content'], 'unsaved')
                record = self.store.read(target, foreign)
                self.assertEqual((record['documentId'], record['revision'], record['content']),
                                 (foreign, 7, 'another recovery'))
                move.assert_not_called()

    def test_move_with_save_first_commits_dirty_content(self):
        result = self.api.move_document(str(self.dest), save_first=True)
        self.assertTrue(result['success'])
        self.assertFalse(result['dirty'])
        self.assertEqual(self.target('move').read_text(), 'unsaved')
        self.assertEqual(self.api.saved_revision, 3)
        self.assertIsNone(self.store.read(str(self.old), self.api.document_id))

    def test_save_first_does_not_overwrite_foreign_recovery(self):
        target = str(self.target('move'))
        foreign = str(uuid.uuid4())
        self.store.write(target, foreign, 1, 'other draft')
        self.assertFalse(self.api.move_document(str(self.dest), save_first=True)['success'])
        self.assertEqual(self.old.read_text(), 'baseline')
        self.assertEqual(self.store.read(target, foreign)['content'], 'other draft')

    def test_unreadable_destination_draft_is_not_overwritten(self):
        target = str(self.target('rename'))
        record_path = Path(app.DRAFT_DIR) / (self.store.key(target, self.api.document_id) + '.json')
        record_path.write_text('unreadable recovery')
        self.assertFalse(self.perform('rename')['success'])
        self.assertEqual(record_path.read_text(), 'unreadable recovery')
        self.assertTrue(self.old.exists())

    def test_move_serializes_edits_during_file_move(self):
        import shutil
        entered, release, edited = threading.Event(), threading.Event(), threading.Event()
        original = shutil.move
        def delayed(source, target):
            entered.set()
            self.assertTrue(release.wait(3))
            return original(source, target)
        def edit():
            self.api.store_content('later', 4, self.api.document_id)
            edited.set()
        with mock.patch('shutil.move', side_effect=delayed):
            mover = threading.Thread(target=self.perform, args=('move',))
            mover.start()
            try:
                self.assertTrue(entered.wait(3))
                editor = threading.Thread(target=edit)
                editor.start()
                self.assertFalse(edited.wait(0.1))
            finally:
                release.set()
                mover.join(3)
                if 'editor' in locals():
                    editor.join(3)
        self.assertTrue(edited.is_set())
        record = self.store.read(str(self.target('move')), self.api.document_id)
        self.assertEqual((record['content'], record['revision']), ('later', 4))


if __name__ == '__main__':
    unittest.main()
