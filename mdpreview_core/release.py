"""Fail-closed release identity and transactional local installation."""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d+\.\d+\.\d+(?:\.\d+)?', value):
        raise ValueError('Invalid release version')
    parts = tuple(map(int, value.split('.')))
    return parts + (0,) * (4 - len(parts))


def verify_bundle(app, team_id=None, expected_version=None):
    if team_id and not re.fullmatch(r'[A-Z0-9]{10}', team_id):
        raise ValueError('Invalid publisher Team ID')
    app = Path(app)
    with (app / 'Contents/Info.plist').open('rb') as stream:
        info = plistlib.load(stream)
    if info.get('CFBundleIdentifier') != 'tahoeliu.mdpreview':
        raise ValueError('Unexpected application identity')
    version = info.get('CFBundleShortVersionString')
    version_tuple(version)
    if expected_version and version_tuple(version) != version_tuple(expected_version):
        raise ValueError('Release and application versions differ')
    executable = info.get('CFBundleExecutable')
    if executable != 'mdPreview' or not (app / 'Contents/MacOS/mdPreview').is_file():
        raise ValueError('Missing application executable')
    subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)],
                   check=True, capture_output=True, timeout=30)
    if team_id:
        signature = subprocess.run(['/usr/bin/codesign', '-dv', '--verbose=4', str(app)],
                                   check=True, capture_output=True, text=True, timeout=10)
        if f'TeamIdentifier={team_id}' not in signature.stderr.splitlines():
            raise ValueError('Unexpected update publisher')
        subprocess.run(['/usr/sbin/spctl', '--assess', '--type', 'execute', str(app)],
                       check=True, capture_output=True, timeout=30)
    return version


def verify_asset(payload_digest, size, asset):
    import hmac
    digest = asset.get('digest', '')
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', digest or ''):
        raise ValueError('GitHub release does not provide a SHA-256 digest')
    if size != asset.get('size') or not hmac.compare_digest(payload_digest, digest[7:]):
        raise ValueError('Update asset differs from the published GitHub release')


def bundle_snapshot(app):
    app = Path(app).absolute()
    if app.is_symlink() or app.resolve() != app or not app.is_dir() or app.suffix != '.app':
        raise ValueError('unsafe-install-destination')
    executable = app / 'Contents/MacOS/mdPreview'
    if executable.is_symlink() or not executable.is_file():
        raise ValueError('unsafe-main-executable')
    current, parent, binary = app.stat(), app.parent.stat(), executable.stat()
    return {'path': str(app), 'device': current.st_dev, 'inode': current.st_ino,
            'parentDevice': parent.st_dev, 'parentInode': parent.st_ino,
            'executableDevice': binary.st_dev, 'executableInode': binary.st_ino}


def check_startup_snapshot(app, snapshot):
    if not snapshot or bundle_snapshot(app) != snapshot:
        raise ValueError('running-copy-changed-restart-required')


def installation_identity(app):
    app = Path(app).absolute()
    if app.is_symlink() or app.resolve() != app or not app.is_dir() or app.suffix != '.app':
        raise ValueError('unsafe-install-destination')
    version = verify_bundle(app)
    if not os.access(app.parent, os.W_OK):
        raise PermissionError('application-parent-not-writable')
    return dict(bundle_snapshot(app), version=version)


def check_installation_identity(app, expected):
    if installation_identity(app) != expected:
        raise ValueError('installed-copy-changed')
    return Path(app)


def transactional_install(staged, destination, verify, launch, wait_ready, destination_identity=None,
                          previous_path=None):
    """Pre-copy on the target volume; restore the exact old path on failure."""
    staged, destination = Path(staged), Path(destination)
    original = Path(previous_path) if previous_path is not None else destination
    from scripts.install_update import _rename_exclusive
    token = uuid.uuid4().hex
    prepared = destination.parent / f'.mdPreview-prepared-{token}.app'
    previous = destination.parent / f'.mdPreview-previous-{token}.app'
    old_moved = False
    new_installed = False
    lease = None
    from .update_runtime import RuntimeLease
    try:
        shutil.copytree(staged, prepared, symlinks=True)
        verify(prepared)
        lease = RuntimeLease(destination, exclusive=True)
        lease.check()
        if destination_identity is not None:
            check_installation_identity(original, destination_identity)
        elif os.path.lexists(original):
            raise ValueError('installation-destination-appeared')
        if os.path.lexists(original):
            _rename_exclusive(original, previous)
            old_moved = True
        _rename_exclusive(prepared, destination)
        new_installed = True
        installed = bundle_snapshot(destination)
        lease.close()
        lease = None
        launch(destination)
        if not wait_ready(destination):
            raise RuntimeError('Updated application did not become ready')
    except Exception:
        if new_installed:
            if lease is None:
                lease = RuntimeLease(destination, exclusive=True)
            lease.check()
            check_startup_snapshot(destination, installed)
            _rename_exclusive(destination, prepared)
        if old_moved:
            _rename_exclusive(previous, original)
        raise
    else:
        shutil.rmtree(previous, ignore_errors=True)
    finally:
        if lease is not None:
            lease.close()
        # Preserve a bundle whose recovery failed; never erase the only new copy.
        if not new_installed or os.path.lexists(original):
            shutil.rmtree(prepared, ignore_errors=True)


def install_named_bundle(staged, destination, verify, launch, wait_ready):
    """Install mdCanvas.app, taking over only a verified sibling legacy bundle."""
    from .update_runtime import BUNDLE_NAME, LEGACY_BUNDLE_NAME
    destination = Path(destination)
    destination = destination.parent.resolve() / destination.name
    if destination.name != BUNDLE_NAME:
        raise ValueError('destination must be named mdCanvas.app')
    if destination.is_symlink():
        raise ValueError('unsafe-install-destination')
    legacy = destination.with_name(LEGACY_BUNDLE_NAME)
    if os.path.lexists(legacy) and os.path.lexists(destination):
        raise ValueError('both application names are occupied')
    original = legacy if os.path.lexists(legacy) else destination
    import fcntl
    import stat
    from .update_runtime import transaction_root
    from .update_storage import private_directory, private_read
    root = transaction_root(destination)
    with private_directory(root, create=True) as directory:
        lock = os.open('lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            info = os.fstat(lock)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
                raise ValueError('installation-lock-invalid')
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            named = os.stat('lock', dir_fd=directory, follow_symlinks=False)
            if (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino):
                raise ValueError('installation-lock-changed')
            if os.path.lexists(legacy) and os.path.lexists(destination):
                raise ValueError('both application names are occupied')
            original = legacy if os.path.lexists(legacy) else destination
            identity = installation_identity(original) if os.path.lexists(original) else None
            if os.path.lexists(root / 'journal.json'):
                journal = private_read(root / 'journal.json')
                fields = {'schema', 'nonce', 'state', 'destination', 'previous', 'prepared',
                          'rejected', 'oldIdentity', 'newIdentity'}
                if (identity is None or not isinstance(journal, dict) or set(journal) != fields
                        or type(journal['schema']) is not int or journal['schema'] != 1
                        or journal['destination'] not in (str(legacy), str(destination))
                        or journal['state'] not in ('ready', 'rolled-back', 'cancelled')
                        or not isinstance(journal['nonce'], str)
                        or not re.fullmatch(r'[a-f0-9]{32}', journal['nonce'])):
                    raise ValueError('installation-transaction-invalid')
                for key, name in (('previous', 'previous.app'), ('prepared', 'prepared.app'),
                                  ('rejected', 'rejected.app')):
                    if journal[key] != str(root / journal['nonce'] / name):
                        raise ValueError('installation-transaction-invalid')
                saved = journal['newIdentity' if journal['state'] == 'ready' else 'oldIdentity']
                if not isinstance(saved, dict):
                    raise ValueError('installation-transaction-invalid')
                version_tuple(saved.get('version'))
                # Terminal evidence can describe an earlier manual installation. The
                # current destination was independently verified above; preserve the journal.
            transactional_install(staged, destination, verify, launch, wait_ready, identity, original)
        finally:
            os.close(lock)


def wait_for_exit(pid, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise TimeoutError('Previous application is still running; installation cancelled')
