"""Move a verified legacy installation before opening its windows."""
import fcntl
import os
import re
import stat
import subprocess
import uuid
from pathlib import Path

from .release import bundle_snapshot, check_startup_snapshot, verify_bundle, version_tuple
from .update_runtime import BUNDLE_NAME, LEGACY_BUNDLE_NAME, RuntimeLease, transaction_root
from .update_storage import private_directory, private_read, private_write


def _check_journal_entries(root, entries):
    try:
        journal = private_read(root / 'journal.json')
    except FileNotFoundError:
        return
    if (not isinstance(journal, dict) or type(journal.get('schema')) is not int
            or journal['schema'] != 1
            or journal.get('state') not in ('ready', 'rolled-back', 'cancelled')):
        raise ValueError('bundle-migration-transaction-unsettled')
    identity_key = 'newIdentity' if journal['state'] == 'ready' else 'oldIdentity'
    for snapshot, version in entries:
        if journal.get('destination') != snapshot['path']:
            continue
        identity = journal.get(identity_key)
        if (not isinstance(identity, dict) or identity.get('version') != version
                or any(identity.get(key) != snapshot[key]
                       for key in ('device', 'inode', 'executableDevice', 'executableInode'))):
            raise ValueError('bundle-migration-transaction-mismatch')
        return
    raise ValueError('bundle-migration-transaction-mismatch')


def _check_journal(root, snapshot, version):
    _check_journal_entries(root, ((snapshot, version),))


def _migrate_legacy_sibling(snapshot, environment):
    source = Path(snapshot['path'])
    old = source.with_name(LEGACY_BUNDLE_NAME)
    parent = source.parent
    try:
        if (source.is_symlink() or source.resolve() != source
                or not os.path.lexists(old) or old.is_symlink()
                or parent.resolve() != parent or not parent.is_dir()
                or not os.access(parent, os.W_OK)):
            return
    except OSError:
        return
    from scripts.install_update import _rename_exclusive, _sync_directory

    try:
        with RuntimeLease(old, exclusive=True) as lease, private_directory(lease.root) as directory:
            lock = os.open('lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            try:
                info = os.fstat(lock)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
                    raise ValueError('bundle-migration-lock-invalid')
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                named = os.stat('lock', dir_fd=directory, follow_symlinks=False)
                if (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino):
                    raise ValueError('bundle-migration-lock-changed')
                if parent.name != 'Applications' and not (lease.root / 'journal.json').is_file():
                    return
                check_startup_snapshot(source, snapshot)
                old_snapshot = bundle_snapshot(old)
                if (old_snapshot['parentDevice'], old_snapshot['parentInode']) != (
                        snapshot['parentDevice'], snapshot['parentInode']):
                    raise ValueError('unsafe-install-destination')
                new_version = verify_bundle(source)
                old_version = verify_bundle(old)
                if version_tuple(old_version) > version_tuple(new_version):
                    return
                _check_journal_entries(lease.root, ((snapshot, new_version), (old_snapshot, old_version)))
                check_startup_snapshot(source, snapshot)
                check_startup_snapshot(old, old_snapshot)
                lease.check()
                token = uuid.uuid4().hex
                recovery = lease.root / token
                backup = recovery / LEGACY_BUNDLE_NAME
                record_path = recovery / 'recovery.json'
                created = moved = False
                expected_backup = None
                try:
                    os.mkdir(token, 0o700, dir_fd=directory)
                    created = True
                    os.fsync(directory)
                    with private_directory(recovery) as recovery_fd:
                        recovery_info = os.fstat(recovery_fd)
                    expected_backup = dict(
                        old_snapshot, path=str(backup),
                        parentDevice=recovery_info.st_dev, parentInode=recovery_info.st_ino)
                    record = {
                        'schema': 1, 'nonce': token, 'state': 'moving',
                        'originalPath': str(old), 'backupPath': str(backup),
                        'oldIdentity': dict(old_snapshot, version=old_version),
                        'newIdentity': dict(snapshot, version=new_version),
                    }
                    private_write(record_path, record)
                    _rename_exclusive(old, backup)
                    moved = True
                    check_startup_snapshot(backup, expected_backup)
                    check_startup_snapshot(source, snapshot)
                    _sync_directory(parent)
                    _sync_directory(recovery)
                    private_write(record_path, dict(record, state='moved'))
                    environment['MDCANVAS_RENAMED_BUNDLE'] = str(old)
                except BaseException:
                    if moved and expected_backup is not None:
                        restored = False
                        try:
                            check_startup_snapshot(backup, expected_backup)
                            _rename_exclusive(backup, old)
                            restored = True
                        except (OSError, ValueError):
                            pass
                        if restored:
                            try:
                                _sync_directory(parent)
                            except OSError:
                                pass
                    if created and not os.path.lexists(backup):
                        try:
                            with private_directory(recovery) as recovery_fd:
                                try:
                                    os.unlink('recovery.json', dir_fd=recovery_fd)
                                except FileNotFoundError:
                                    pass
                            os.rmdir(token, dir_fd=directory)
                        except (OSError, ValueError):
                            pass
                    raise
            finally:
                os.close(lock)
    except Exception:
        return


def migrate_before_startup(snapshot, argv, environment):
    """Run before taking the shared runtime lease. Keep the old path if re-exec fails."""
    source = Path(snapshot['path'])
    if (environment.get('MDPREVIEW_DATA_DIR') or environment.get('MDPREVIEW_DISABLE_UPDATES')
            or any(argument.startswith('--') for argument in argv[1:])):
        # A legacy helper still needs the old path throughout its --update-ready handshake.
        return
    if source.name == BUNDLE_NAME:
        _migrate_legacy_sibling(snapshot, environment)
        return
    if source.name != LEGACY_BUNDLE_NAME:
        return
    destination = source.with_name(BUNDLE_NAME)
    if os.path.lexists(destination) or not os.access(source.parent, os.W_OK):
        return
    from scripts.install_update import _rename_exclusive, _sync_directory

    try:
        with RuntimeLease(source, exclusive=True) as lease, private_directory(lease.root) as directory:
            # Keep a private transaction lock while checking the journal and moving the bundle.
            # An old helper may have released the runtime lease while awaiting app readiness.
            lock = os.open('lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            try:
                info = os.fstat(lock)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
                    raise ValueError('bundle-migration-lock-invalid')
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                named = os.stat('lock', dir_fd=directory, follow_symlinks=False)
                if (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino):
                    raise ValueError('bundle-migration-lock-changed')
                if source.parent.name != 'Applications' and not (lease.root / 'journal.json').is_file():
                    return
                version = verify_bundle(source)
                _check_journal(lease.root, snapshot, version)
                check_startup_snapshot(source, snapshot)
                lease.check()
                executable = destination / 'Contents/MacOS/mdPreview'
                _rename_exclusive(source, destination)
                try:
                    check_startup_snapshot(destination, dict(snapshot, path=str(destination)))
                    _sync_directory(destination.parent)
                    os.execve(executable, [str(executable), *argv[1:]],
                              dict(environment, PYINSTALLER_RESET_ENVIRONMENT='1',
                                   MDCANVAS_RENAMED_BUNDLE=str(source)))
                except BaseException:
                    check_startup_snapshot(destination, dict(snapshot, path=str(destination)))
                    _rename_exclusive(destination, source)
                    _sync_directory(source.parent)
                    raise
            finally:
                os.close(lock)
    except (OSError, ValueError, subprocess.SubprocessError):
        return


def _proven_recovery_backups(snapshot, destination, source):
    root = transaction_root(destination)
    try:
        with private_directory(root) as directory:
            names = sorted(os.listdir(directory))
    except (OSError, ValueError):
        return []
    backups = []
    identity_keys = ('path', 'device', 'inode', 'parentDevice', 'parentInode',
                     'executableDevice', 'executableInode')
    try:
        current_identity = {key: snapshot[key] for key in identity_keys}
    except (KeyError, TypeError):
        return backups
    for nonce in names:
        if not re.fullmatch(r'[0-9a-f]{32}', nonce):
            continue
        recovery = root / nonce
        backup = recovery / LEGACY_BUNDLE_NAME
        try:
            record = private_read(recovery / 'recovery.json')
        except (OSError, ValueError):
            continue
        if (not isinstance(record, dict) or type(record.get('schema')) is not int
                or record['schema'] != 1 or record.get('state') != 'moved'
                or record.get('nonce') != nonce
                or record.get('originalPath') != str(source)
                or record.get('backupPath') != str(backup)):
            continue
        new_identity = record.get('newIdentity')
        old_identity = record.get('oldIdentity')
        if not isinstance(new_identity, dict) or not isinstance(old_identity, dict):
            continue
        if any(new_identity.get(key) != current_identity[key] for key in identity_keys):
            continue
        try:
            with private_directory(recovery) as recovery_fd:
                recovery_info = os.fstat(recovery_fd)
            expected = {
                'path': str(backup),
                'device': old_identity.get('device'),
                'inode': old_identity.get('inode'),
                'parentDevice': recovery_info.st_dev,
                'parentInode': recovery_info.st_ino,
                'executableDevice': old_identity.get('executableDevice'),
                'executableInode': old_identity.get('executableInode'),
            }
            if bundle_snapshot(backup) != expected:
                continue
        except (OSError, ValueError):
            continue
        backups.append(backup)
    return backups


def refresh_registered_bundle(snapshot, old_path):
    """Refresh only the renamed bundle's Launch Services record and its proven backup."""
    destination = Path(snapshot['path'])
    source = destination.with_name(LEGACY_BUNDLE_NAME)
    if destination.name != BUNDLE_NAME or old_path != str(source) or os.path.lexists(source):
        return
    entries = [('-u', source)]
    entries.extend(('-u', backup) for backup in _proven_recovery_backups(
        snapshot, destination, source))
    entries.append(('-f', destination))
    lsregister = '/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister'
    for option, app in entries:
        try:
            subprocess.run([lsregister, option, str(app)], check=False, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass


def migrate_dock_tiles(tiles, source, destination, bookmark):
    """Replace only file tiles that explicitly point at the old sibling path."""
    from urllib.parse import unquote, urlsplit
    result = list(tiles)
    changed = False
    for index, tile in enumerate(result):
        if not hasattr(tile, 'get'):
            continue
        data = tile.get('tile-data', {})
        if not hasattr(data, 'get'):
            continue
        file_data = data.get('file-data', {})
        if not hasattr(file_data, 'get'):
            continue
        value = file_data.get('_CFURLString', '')
        if not isinstance(value, str):
            continue
        try:
            parsed = urlsplit(value)
            match = (parsed.scheme == 'file' and parsed.netloc in ('', 'localhost')
                     and unquote(parsed.path).rstrip('/') == str(source))
        except (TypeError, ValueError):
            match = False
        if not match or tile.get('tile-type') != 'file-tile':
            continue
        new_tile, new_data, new_file = dict(tile), dict(data), dict(file_data)
        new_file['_CFURLString'] = destination.as_uri() + '/'
        new_data['file-data'] = new_file
        new_data['book'] = bookmark
        if new_data.get('file-label') == 'mdPreview':
            new_data['file-label'] = 'mdCanvas'
        new_tile['tile-data'] = new_data
        result[index] = new_tile
        changed = True
    return result, changed


def refresh_dock(snapshot):
    """Refresh an exact old-path Dock pin, preserving its position and other tiles."""
    destination = Path(snapshot['path'])
    source = destination.with_name(LEGACY_BUNDLE_NAME)
    if destination.name != BUNDLE_NAME or os.path.lexists(source):
        return
    try:
        from Foundation import NSURL, NSUserDefaults
        defaults = NSUserDefaults.standardUserDefaults()
        domain = defaults.persistentDomainForName_('com.apple.dock')
        if not domain or 'persistent-apps' not in domain:
            return
        bookmark, error = NSURL.fileURLWithPath_(str(destination)).bookmarkDataWithOptions_includingResourceValuesForKeys_relativeToURL_error_(0, None, None, None)
        if bookmark is None or error is not None:
            return
        tiles, changed = migrate_dock_tiles(domain['persistent-apps'], source, destination, bookmark)
        if not changed:
            return
        from CoreFoundation import CFPreferencesCopyAppValue, CFPreferencesSetAppValue, CFPreferencesAppSynchronize
        # Re-read before writing so an intervening Dock rearrangement is not overwritten.
        fresh = CFPreferencesCopyAppValue('persistent-apps', 'com.apple.dock')
        if fresh is None or list(fresh) != list(domain['persistent-apps']):
            return
        CFPreferencesSetAppValue('persistent-apps', tiles, 'com.apple.dock')
        if CFPreferencesAppSynchronize('com.apple.dock'):
            subprocess.run(['/usr/bin/killall', 'Dock'], check=False, capture_output=True, timeout=10)
    except Exception:
        # Dock preferences are optional and must never prevent app startup.
        return
