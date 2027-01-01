import copy
import os
import stat
import tempfile
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from mdpreview_core.bundle_migration import (
    migrate_before_startup, migrate_dock_tiles, refresh_dock, refresh_registered_bundle)
from mdpreview_core.release import bundle_snapshot
from mdpreview_core.update_runtime import RuntimeLease, transaction_root
from mdpreview_core.update_storage import private_read, private_write


class BundleMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        parent = Path(self.tmp.name).resolve() / 'Applications'
        parent.mkdir()
        self.parent = parent
        self.old = parent / 'mdPreview.app'
        binary = self.old / 'Contents/MacOS/mdPreview'
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b'test')
        self.new = parent / 'mdCanvas.app'
        self.snapshot = bundle_snapshot(self.old)

    def migrate(self):
        with patch('mdpreview_core.bundle_migration.verify_bundle', return_value='3.1.1'), \
             patch('mdpreview_core.bundle_migration.os.execve', side_effect=OSError('test')):
            migrate_before_startup(self.snapshot, ['mdPreview'], {})

    def test_dock_only_exact_old_url_is_changed_in_place(self):
        def tile(path, label):
            return {'tile-type': 'file-tile', 'tile-data': {'file-data': {
                '_CFURLString': path.as_uri() + '/', '_CFURLStringType': 15},
                'book': b'old', 'file-label': label}, 'GUID': 42}
        tiles = [tile(self.old, 'mdPreview'), tile(self.old.parent / 'other.app', 'other'),
                 tile(self.old.parent.parent / 'elsewhere/mdPreview.app', 'mdPreview')]
        result, changed = migrate_dock_tiles(tiles, self.old, self.new, b'new')
        self.assertTrue(changed)
        self.assertEqual(result[0]['GUID'], 42)
        self.assertEqual(result[0]['tile-data']['book'], b'new')
        self.assertEqual(result[0]['tile-data']['file-label'], 'mdCanvas')
        self.assertEqual(result[0]['tile-data']['file-data']['_CFURLString'], self.new.as_uri() + '/')
        self.assertEqual(result[1:], tiles[1:])
        self.assertEqual(tiles[0]['tile-data']['book'], b'old')

    def test_malformed_dock_entries_are_preserved(self):
        tiles = [None, {'tile-data': None}, {'tile-data': {'file-data': None}},
                 {'tile-type': 'file-tile', 'tile-data': {'file-data': {'_CFURLString': 7}}}]
        result, changed = migrate_dock_tiles(tiles, self.old, self.new, b'bookmark')
        self.assertFalse(changed)
        self.assertEqual(result, tiles)

    def test_dock_concurrent_reorder_is_not_overwritten(self):
        self.old.rename(self.new)
        tile = {'tile-type': 'file-tile', 'tile-data': {'file-data': {
            '_CFURLString': self.old.as_uri() + '/'}, 'file-label': 'mdPreview'}}
        defaults = Mock()
        defaults.persistentDomainForName_.return_value = {'persistent-apps': [tile]}
        foundation = types.SimpleNamespace(NSUserDefaults=types.SimpleNamespace(
            standardUserDefaults=lambda: defaults), NSURL=types.SimpleNamespace(
            fileURLWithPath_=lambda path: types.SimpleNamespace(
                bookmarkDataWithOptions_includingResourceValuesForKeys_relativeToURL_error_=
                lambda *args: (b'bookmark', None))))
        setter = Mock()
        core = types.SimpleNamespace(CFPreferencesCopyAppValue=lambda *args: [tile, {'other': 1}],
                                     CFPreferencesSetAppValue=setter, CFPreferencesAppSynchronize=Mock())
        with patch.dict(sys.modules, Foundation=foundation, CoreFoundation=core):
            refresh_dock({'path': str(self.new)})
        setter.assert_not_called()

    def test_special_startup_modes_do_not_migrate(self):
        cases = [(['mdPreview', '--update-ready', '/tmp/ready'], {}),
                 (['mdPreview', '--headless-export', 'in.md', 'out.html', 'html'], {}),
                 (['mdPreview'], {'MDPREVIEW_DATA_DIR': '/tmp/isolated'}),
                 (['mdPreview'], {'MDPREVIEW_DISABLE_UPDATES': '1'})]
        with patch('mdpreview_core.bundle_migration.verify_bundle') as verify, \
             patch('mdpreview_core.bundle_migration.os.execve') as execute:
            for argv, environment in cases:
                with self.subTest(argv=argv, environment=environment):
                    migrate_before_startup(self.snapshot, argv, environment)
                    self.assertEqual(bundle_snapshot(self.old), self.snapshot)
                    self.assertFalse(self.new.exists())
            verify.assert_not_called()
            execute.assert_not_called()

    def test_migration_exec_receives_new_path_and_environment(self):
        # A real exec never returns; returning from this mock allows inspection of
        # the state immediately before process replacement without triggering rollback.
        argv = ['mdPreview', '/tmp/example.md']
        environment = {'EXAMPLE': 'preserved'}
        with patch('mdpreview_core.bundle_migration.verify_bundle', return_value='3.1.1'), \
             patch('mdpreview_core.bundle_migration.os.execve') as execute:
            migrate_before_startup(self.snapshot, argv, environment)
        self.assertFalse(self.old.exists())
        self.assertEqual(bundle_snapshot(self.new), dict(self.snapshot, path=str(self.new)))
        executable = self.new / 'Contents/MacOS/mdPreview'
        execute.assert_called_once_with(executable, [str(executable), '/tmp/example.md'],
                                        {'EXAMPLE': 'preserved', 'PYINSTALLER_RESET_ENVIRONMENT': '1',
                                         'MDCANVAS_RENAMED_BUNDLE': str(self.old)})

    def test_failed_exec_restores_legacy(self):
        self.migrate()
        self.assertTrue(self.old.is_dir())
        self.assertFalse(self.new.exists())
        self.assertEqual(bundle_snapshot(self.old), self.snapshot)

    def test_collision_preserves_both(self):
        self.new.mkdir()
        self.migrate()
        self.assertTrue(self.old.is_dir())
        self.assertTrue(self.new.is_dir())

    def test_runtime_lease_prevents_move(self):
        with RuntimeLease(self.old):
            self.migrate()
            self.assertTrue(self.old.is_dir())
            self.assertFalse(self.new.exists())

    def test_unfinished_journal_prevents_move(self):
        with RuntimeLease(self.old) as lease:
            private_write(lease.root / 'journal.json', {'schema': 1, 'state': 'launching',
                                                       'destination': str(self.old)})
        self.migrate()
        self.assertTrue(self.old.is_dir())
        self.assertFalse(self.new.exists())

    def make_new(self):
        binary = self.new / 'Contents/MacOS/mdPreview'
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b'new')
        return bundle_snapshot(self.new)

    def sibling_verify(self, old_version='3.1.1', new_version='3.1.2'):
        def verify(app, team_id=None, expected_version=None):
            return new_version if Path(app).name == 'mdCanvas.app' else old_version
        return verify

    def migrate_new(self, snapshot, environment=None, verify=None):
        if environment is None:
            environment = {}
        with patch('mdpreview_core.bundle_migration.verify_bundle',
                   side_effect=verify or self.sibling_verify()), \
             patch('mdpreview_core.bundle_migration.os.execve') as execute:
            migrate_before_startup(snapshot, ['mdCanvas'], environment)
        execute.assert_not_called()
        return environment

    def recovery_dirs(self):
        root = transaction_root(self.new)
        return sorted(path for path in root.iterdir() if path.is_dir()) if root.exists() else []

    def test_new_launch_in_downloads_preserves_both_apps(self):
        self.make_new()
        parent = self.old.parent.with_name('Downloads')
        self.old.parent.rename(parent)
        self.old = parent / 'mdPreview.app'
        self.new = parent / 'mdCanvas.app'
        snapshot = bundle_snapshot(self.new)
        environment = self.migrate_new(snapshot)
        self.assertTrue(self.old.is_dir())
        self.assertTrue(self.new.is_dir())
        self.assertEqual(bundle_snapshot(self.new), snapshot)
        self.assertEqual(environment, {})

    def test_new_launch_backs_up_verified_old_sibling(self):
        new_snapshot = self.make_new()
        environment = {}
        with patch('mdpreview_core.bundle_migration.verify_bundle',
                   side_effect=self.sibling_verify()) as verify, \
             patch('mdpreview_core.bundle_migration.os.execve') as execute:
            migrate_before_startup(new_snapshot, ['mdCanvas'], environment)
        execute.assert_not_called()
        self.assertEqual({Path(call.args[0]) for call in verify.call_args_list},
                         {self.new, self.old})
        self.assertFalse(os.path.lexists(self.old))
        self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        self.assertEqual(environment, {'MDCANVAS_RENAMED_BUNDLE': str(self.old)})
        dirs = self.recovery_dirs()
        self.assertEqual(len(dirs), 1)
        recovery = dirs[0]
        self.assertEqual(len(recovery.name), 32)
        self.assertEqual(stat.S_IMODE(recovery.stat().st_mode), 0o700)
        backup = recovery / 'mdPreview.app'
        moved = bundle_snapshot(backup)
        for key in ('device', 'inode', 'executableDevice', 'executableInode'):
            self.assertEqual(moved[key], self.snapshot[key])
        root = transaction_root(self.new)
        self.assertFalse((root / 'journal.json').exists())
        record = private_read(recovery / 'recovery.json')
        self.assertEqual(record['state'], 'moved')
        self.assertEqual(record['originalPath'], str(self.old))
        self.assertEqual(record['backupPath'], str(backup))

    def test_new_launch_preserves_old_while_old_runtime_lease_is_busy(self):
        new_snapshot = self.make_new()
        with RuntimeLease(self.old):
            environment = self.migrate_new(new_snapshot)
        self.assertTrue(self.old.is_dir())
        self.assertEqual(bundle_snapshot(self.old), self.snapshot)
        self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        self.assertNotIn('MDCANVAS_RENAMED_BUNDLE', environment)
        self.assertEqual(self.recovery_dirs(), [])

    def test_new_launch_refuses_wrong_identity_or_newer_old_app(self):
        new_snapshot = self.make_new()
        def wrong_new(app, *args, **kwargs):
            if Path(app) == self.new:
                raise ValueError('Unexpected application identity')
            return '3.1.1'

        def wrong_old(app, *args, **kwargs):
            if Path(app) == self.old:
                raise ValueError('Unexpected application identity')
            return '3.1.2'

        def newer_old(app, *args, **kwargs):
            return '3.2.0' if Path(app) == self.old else '3.1.1'

        for verify in (wrong_new, wrong_old, newer_old):
            with self.subTest(case=verify.__name__):
                environment = self.migrate_new(new_snapshot, verify=verify)
                self.assertEqual(bundle_snapshot(self.old), self.snapshot)
                self.assertEqual(bundle_snapshot(self.new), new_snapshot)
                self.assertNotIn('MDCANVAS_RENAMED_BUNDLE', environment)
                self.assertEqual(self.recovery_dirs(), [])

    def test_new_launch_refuses_unfinished_or_unknown_journal(self):
        new_snapshot = self.make_new()
        root = transaction_root(self.new)
        journals = (
            {'schema': 1, 'state': 'launching', 'destination': str(self.new)},
            {'schema': 1, 'state': 'unknown', 'destination': str(self.old)},
            {'schema': 1, 'state': 'ready', 'destination': str(self.new)},
        )
        for journal in journals:
            with self.subTest(journal=journal):
                private_write(root / 'journal.json', journal)
                environment = self.migrate_new(new_snapshot)
                self.assertEqual(bundle_snapshot(self.old), self.snapshot)
                self.assertEqual(bundle_snapshot(self.new), new_snapshot)
                self.assertEqual(private_read(root / 'journal.json'), journal)
                self.assertNotIn('MDCANVAS_RENAMED_BUNDLE', environment)
                self.assertEqual(self.recovery_dirs(), [])

    def test_new_launch_preserves_settled_update_journal(self):
        new_snapshot = self.make_new()
        root = transaction_root(self.new)
        journal = {'schema': 1, 'nonce': '0' * 32, 'state': 'ready',
                   'destination': str(self.new), 'previous': str(root / ('0' * 32) / 'previous.app'),
                   'prepared': str(root / ('0' * 32) / 'prepared.app'),
                   'rejected': str(root / ('0' * 32) / 'rejected.app'),
                   'oldIdentity': None,
                   'newIdentity': dict(new_snapshot, version='3.1.2')}
        private_write(root / 'journal.json', journal)
        environment = self.migrate_new(new_snapshot)
        self.assertFalse(os.path.lexists(self.old))
        self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        self.assertEqual(environment, {'MDCANVAS_RENAMED_BUNDLE': str(self.old)})
        self.assertEqual(private_read(root / 'journal.json'), journal)
        self.assertEqual(len(self.recovery_dirs()), 1)

    def test_new_launch_rolls_back_old_sibling_when_record_fails(self):
        new_snapshot = self.make_new()
        from mdpreview_core import bundle_migration
        real_write = bundle_migration.private_write
        states = []

        def failing_write(path, value):
            states.append(value.get('state'))
            if value.get('state') == 'moved':
                raise OSError('injected-recovery-record-failure')
            return real_write(path, value)

        with patch('mdpreview_core.bundle_migration.verify_bundle',
                   side_effect=self.sibling_verify()), \
             patch('mdpreview_core.bundle_migration.private_write', side_effect=failing_write), \
             patch('mdpreview_core.bundle_migration.os.execve') as execute:
            environment = {}
            migrate_before_startup(new_snapshot, ['mdCanvas'], environment)
        execute.assert_not_called()
        self.assertEqual(states, ['moving', 'moved'])
        self.assertEqual(bundle_snapshot(self.old), self.snapshot)
        self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        self.assertEqual(environment, {})
        self.assertEqual(self.recovery_dirs(), [])

    def test_new_launch_special_modes_do_not_move_old_sibling(self):
        new_snapshot = self.make_new()
        cases = [(['mdCanvas', '--update-ready', '/tmp/ready'], {}),
                 (['mdCanvas', '--headless-export', 'in.md', 'out.html', 'html'], {}),
                 (['mdCanvas', '--install-update-helper'], {}),
                 (['mdCanvas'], {'MDPREVIEW_DATA_DIR': '/tmp/isolated'}),
                 (['mdCanvas'], {'MDPREVIEW_DISABLE_UPDATES': '1'})]
        with patch('mdpreview_core.bundle_migration.verify_bundle') as verify, \
             patch('mdpreview_core.bundle_migration.os.execve') as execute:
            for argv, environment in cases:
                with self.subTest(argv=argv, environment=environment):
                    migrate_before_startup(new_snapshot, argv, environment)
                    self.assertEqual(bundle_snapshot(self.old), self.snapshot)
                    self.assertEqual(bundle_snapshot(self.new), new_snapshot)
                    self.assertNotIn('MDCANVAS_RENAMED_BUNDLE', environment)
                    self.assertEqual(self.recovery_dirs(), [])
            verify.assert_not_called()
            execute.assert_not_called()

    def test_new_launch_preserves_symlinked_old_sibling(self):
        target = self.parent / 'target.app'
        self.old.rename(target)
        os.symlink(target, self.old)
        target_snapshot = bundle_snapshot(target)
        new_snapshot = self.make_new()
        with patch('mdpreview_core.bundle_migration.verify_bundle') as verify, \
             patch('mdpreview_core.bundle_migration.os.execve') as execute:
            environment = {}
            migrate_before_startup(new_snapshot, ['mdCanvas'], environment)
        verify.assert_not_called()
        execute.assert_not_called()
        self.assertTrue(self.old.is_symlink())
        self.assertEqual(bundle_snapshot(target), target_snapshot)
        self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        self.assertEqual(environment, {})
        self.assertEqual(self.recovery_dirs(), [])

    def test_new_launch_preserves_old_when_transaction_lock_is_unsafe(self):
        new_snapshot = self.make_new()
        with RuntimeLease(self.old) as lease:
            lock = lease.root / 'lock'
            lock.write_bytes(b'')
        lock.chmod(0o644)
        environment = self.migrate_new(new_snapshot)
        self.assertEqual(bundle_snapshot(self.old), self.snapshot)
        self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        self.assertEqual(environment, {})
        self.assertEqual(self.recovery_dirs(), [])

    def register(self, snapshot, old_path):
        with patch('mdpreview_core.bundle_migration.subprocess.run') as run:
            refresh_registered_bundle(snapshot, old_path)
        lsregister = ('/System/Library/Frameworks/CoreServices.framework/Frameworks/'
                      'LaunchServices.framework/Support/lsregister')
        return [call.args[0] for call in run.call_args_list], lsregister, run

    def test_refresh_unregisters_proven_backup_and_old_then_registers_new(self):
        new_snapshot = self.make_new()
        environment = self.migrate_new(new_snapshot)
        self.assertEqual(environment, {'MDCANVAS_RENAMED_BUNDLE': str(self.old)})
        recovery = self.recovery_dirs()[0]
        backup = recovery / 'mdPreview.app'
        record = private_read(recovery / 'recovery.json')
        expected_backup = {
            'path': str(backup), 'device': record['oldIdentity']['device'],
            'inode': record['oldIdentity']['inode'],
            'parentDevice': recovery.stat().st_dev, 'parentInode': recovery.stat().st_ino,
            'executableDevice': record['oldIdentity']['executableDevice'],
            'executableInode': record['oldIdentity']['executableInode']}
        self.assertEqual(bundle_snapshot(backup), expected_backup)
        self.assertEqual((backup / 'Contents/MacOS/mdPreview').read_bytes(), b'test')

        calls, lsregister, run = self.register(new_snapshot, environment['MDCANVAS_RENAMED_BUNDLE'])
        self.assertEqual(calls, [
            [lsregister, '-u', str(self.old)],
            [lsregister, '-u', str(backup)],
            [lsregister, '-f', str(self.new)]])
        for call in run.call_args_list:
            self.assertEqual(call.kwargs, {'check': False, 'capture_output': True, 'timeout': 10})
        self.assertFalse(os.path.lexists(self.old))
        self.assertEqual(bundle_snapshot(backup), expected_backup)
        self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        self.assertEqual(private_read(recovery / 'recovery.json'), record)

    def test_refresh_skips_unknown_records_and_unrelated_apps(self):
        new_snapshot = self.make_new()
        environment = self.migrate_new(new_snapshot)
        recovery = self.recovery_dirs()[0]
        backup = recovery / 'mdPreview.app'
        record = private_read(recovery / 'recovery.json')
        root = transaction_root(self.new)

        # A well-formed record for another original path with its own real backup.
        other_recovery = root / ('d' * 32)
        other_backup = other_recovery / 'mdPreview.app'
        other_binary = other_backup / 'Contents/MacOS/mdPreview'
        other_binary.parent.mkdir(parents=True)
        other_binary.write_bytes(b'other')
        other_recovery.chmod(0o700)
        other_snapshot = bundle_snapshot(other_backup)
        other_old = self.parent / 'other.app'
        private_write(other_recovery / 'recovery.json', {
            'schema': 1, 'nonce': 'd' * 32, 'state': 'moved',
            'originalPath': str(other_old), 'backupPath': str(other_backup),
            'oldIdentity': dict(other_snapshot, path=str(other_old)),
            'newIdentity': dict(new_snapshot, version='3.1.2')})

        # Empty, malformed, and non-recovery app entries must be skipped safely.
        (root / ('e' * 32)).mkdir(mode=0o700)
        bad = root / ('c' * 32)
        private_write(bad / 'recovery.json', ['not', 'a', 'dict'])
        unrelated = root / 'unrelated.app'
        unrelated.mkdir()

        calls, lsregister, _ = self.register(new_snapshot, environment['MDCANVAS_RENAMED_BUNDLE'])
        self.assertEqual(calls, [
            [lsregister, '-u', str(self.old)],
            [lsregister, '-u', str(backup)],
            [lsregister, '-f', str(self.new)]])
        self.assertEqual(bundle_snapshot(other_backup), other_snapshot)
        self.assertTrue(unrelated.is_dir())
        self.assertEqual(private_read(recovery / 'recovery.json'), record)

    def test_refresh_skips_record_that_fails_identity_or_path_proof(self):
        new_snapshot = self.make_new()
        environment = self.migrate_new(new_snapshot)
        recovery = self.recovery_dirs()[0]
        backup = recovery / 'mdPreview.app'
        record = private_read(recovery / 'recovery.json')
        backup_snapshot = bundle_snapshot(backup)
        cases = [
            lambda value: value.update(schema=2),
            lambda value: value.update(state='moving'),
            lambda value: value.update(nonce='0' * 32),
            lambda value: value.update(originalPath=str(self.parent / 'elsewhere.app')),
            lambda value: value.update(backupPath=str(self.parent / 'elsewhere.app')),
            lambda value: value['newIdentity'].update(inode=value['newIdentity']['inode'] + 1),
            lambda value: value['newIdentity'].update(device=value['newIdentity']['device'] + 1),
            lambda value: value['newIdentity'].update(path=str(self.parent / 'other.app')),
            lambda value: value['oldIdentity'].update(inode=value['oldIdentity']['inode'] + 1),
            lambda value: value['oldIdentity'].update(
                executableInode=value['oldIdentity']['executableInode'] + 1),
            lambda value: value.update(oldIdentity=None),
            lambda value: value.pop('newIdentity'),
        ]
        lsregister = ('/System/Library/Frameworks/CoreServices.framework/Frameworks/'
                      'LaunchServices.framework/Support/lsregister')
        for index, case in enumerate(cases):
            with self.subTest(case=index):
                changed = copy.deepcopy(record)
                case(changed)
                private_write(recovery / 'recovery.json', changed)
                calls, _, _ = self.register(new_snapshot, environment['MDCANVAS_RENAMED_BUNDLE'])
                self.assertEqual(calls, [
                    [lsregister, '-u', str(self.old)],
                    [lsregister, '-f', str(self.new)]])
                self.assertEqual(bundle_snapshot(backup), backup_snapshot)
                self.assertEqual((backup / 'Contents/MacOS/mdPreview').read_bytes(), b'test')
                self.assertEqual(bundle_snapshot(self.new), new_snapshot)
        private_write(recovery / 'recovery.json', record)

    def test_refresh_does_not_trust_unbound_or_arbitrary_old_paths(self):
        new_snapshot = self.make_new()
        environment = self.migrate_new(new_snapshot)
        recovery = self.recovery_dirs()[0]
        backup = recovery / 'mdPreview.app'
        record = private_read(recovery / 'recovery.json')
        paths = [str(backup), str(self.parent / 'other.app'), '', None]
        with patch('mdpreview_core.bundle_migration.subprocess.run') as run:
            for old_path in paths:
                with self.subTest(old_path=old_path):
                    refresh_registered_bundle(new_snapshot, old_path)
        run.assert_not_called()
        self.assertEqual(private_read(recovery / 'recovery.json'), record)
        self.assertTrue((backup / 'Contents/MacOS/mdPreview').is_file())

        private_write(recovery / 'recovery.json', dict(record, originalPath=str(self.old)))
        self.old.mkdir()
        with patch('mdpreview_core.bundle_migration.subprocess.run') as run:
            refresh_registered_bundle(new_snapshot, environment['MDCANVAS_RENAMED_BUNDLE'])
        run.assert_not_called()
        self.assertTrue(self.old.is_dir())
        self.assertTrue((backup / 'Contents/MacOS/mdPreview').is_file())


if __name__ == '__main__':
    unittest.main()
