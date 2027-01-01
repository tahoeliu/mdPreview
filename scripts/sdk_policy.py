"""Reproducible macOS Mach-O SDK policy for the packaged mdCanvas main executable.

Pins the main executable's declared macOS SDK version to the baseline 26.2 while
preserving its per-architecture deployment target (arm64 minos 11.0, x86_64 minos 10.13),
Info.plist LSMinimumSystemVersion (13.0), and single-architecture arm64/x86_64 support.

All updates are applied to newly built artifacts before final bundle signing and
re-signed/verified fail-closed.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

TARGET_SDK_VERSION = (26, 2, 0)
EXPECTED_MINOS_BY_ARCH: dict[str, tuple[int, int, int]] = {
    'arm64': (11, 0, 0),
    'x86_64': (10, 13, 0),
}
EXPECTED_LS_MINIMUM_SYSTEM_VERSION = '13.0'
EXPECTED_EXECUTABLE_NAME = 'mdPreview'
SUPPORTED_ARCHS = frozenset(EXPECTED_MINOS_BY_ARCH)

_FAT_MAGIC = 0xCAFEBABE
_FAT_MAGIC_64 = 0xCAFEBABF
_MH_MAGIC = 0xFEEDFACE
_MH_CIGAM = 0xCEFAEDFE
_MH_MAGIC_64 = 0xFEEDFACF
_MH_CIGAM_64 = 0xCFFAEDFE

_LC_VERSION_MIN_MACOSX = 0x24
_LC_BUILD_VERSION = 0x32
_PLATFORM_MACOS = 1

_CPU_TYPE_X86_64 = 0x01000007
_CPU_TYPE_ARM64 = 0x0100000C


@dataclass(frozen=True)
class SliceVersionInfo:
    arch: str
    command: str
    platform: int
    minos: tuple[int, int, int]
    sdk: tuple[int, int, int]


def parse_version_triplet(value: str | tuple[int, ...]) -> tuple[int, int, int]:
    """Parse '26.2', '26.2.0', or a 2/3-int tuple into (major, minor, patch)."""
    if isinstance(value, str):
        parts = value.strip().split('.')
        if len(parts) not in (2, 3) or not all(part.isdigit() for part in parts):
            raise ValueError(f'Invalid macOS version string: {value!r}')
        nums = tuple(int(part) for part in parts)
    elif isinstance(value, tuple) and len(value) in (2, 3) and all(type(n) is int for n in value):
        nums = value
    else:
        raise ValueError(f'Invalid macOS version value: {value!r}')

    if len(nums) == 2:
        nums = (nums[0], nums[1], 0)
    major, minor, patch = nums
    if not (0 <= major <= 255 and 0 <= minor <= 255 and 0 <= patch <= 255):
        raise ValueError(f'macOS version component out of range: {nums!r}')
    return (major, minor, patch)


def format_version_triplet(version: tuple[int, int, int]) -> str:
    major, minor, patch = parse_version_triplet(version)
    return f'{major}.{minor}.{patch}' if patch else f'{major}.{minor}'


def expected_minos_for_arch(
    arch: str,
    override: tuple[int, int, int] | None = None,
) -> tuple[int, int, int]:
    if arch not in SUPPORTED_ARCHS:
        raise ValueError(
            f'Unsupported main executable architecture: {arch!r} '
            f'(expected one of {sorted(SUPPORTED_ARCHS)})'
        )
    if override is not None:
        return parse_version_triplet(override)
    return EXPECTED_MINOS_BY_ARCH[arch]


def _format_slice_minos(slices: list[SliceVersionInfo]) -> str:
    return ','.join(format_version_triplet(item.minos) for item in slices)


def _decode_packed_version(packed: int) -> tuple[int, int, int]:
    return ((packed >> 16) & 0xFFFF, (packed >> 8) & 0xFF, packed & 0xFF)


def _arch_name(cputype: int, cpusubtype: int) -> str:
    subtype = cpusubtype & 0x0FFFFFFF
    if cputype == _CPU_TYPE_ARM64:
        return 'arm64e' if subtype == 2 else 'arm64'
    if cputype == _CPU_TYPE_X86_64:
        return 'x86_64h' if subtype == 8 else 'x86_64'
    return f'unknown-0x{cputype:x}'


def _parse_macho_slice(data: memoryview, offset: int, size: int, path: Path) -> SliceVersionInfo:
    if offset < 0 or size < 28 or offset + size > len(data):
        raise ValueError(f'Truncated Mach-O slice in {path}')
    magic_be = struct.unpack_from('>I', data, offset)[0]
    if magic_be == _MH_MAGIC_64:
        endian, header_size = '>', 32
    elif magic_be == _MH_CIGAM_64:
        endian, header_size = '<', 32
    elif magic_be == _MH_MAGIC:
        endian, header_size = '>', 28
    elif magic_be == _MH_CIGAM:
        endian, header_size = '<', 28
    else:
        raise ValueError(f'Not a Mach-O binary ({path}): magic=0x{magic_be:08x}')

    if size < header_size:
        raise ValueError(f'Truncated Mach-O header in {path}')
    _magic, cputype, cpusubtype, _filetype, ncmds, sizeofcmds, _flags = struct.unpack_from(
        endian + 'IIIIIII', data, offset
    )
    arch = _arch_name(cputype, cpusubtype)
    cmds_start = offset + header_size
    cmds_end = cmds_start + sizeofcmds
    if cmds_end > offset + size:
        raise ValueError(f'Mach-O load commands exceed slice bounds in {path}')

    cursor = cmds_start
    found: list[SliceVersionInfo] = []
    for _ in range(ncmds):
        if cursor + 8 > cmds_end:
            raise ValueError(f'Truncated Mach-O load command in {path}')
        cmd, cmdsize = struct.unpack_from(endian + 'II', data, cursor)
        if cmdsize < 8 or cursor + cmdsize > cmds_end:
            raise ValueError(f'Invalid Mach-O load command size ({cmdsize}) in {path}')
        if cmd == _LC_BUILD_VERSION:
            if cmdsize < 24:
                raise ValueError(f'Truncated LC_BUILD_VERSION in {path}')
            platform, minos, sdk, _ntools = struct.unpack_from(endian + 'IIII', data, cursor + 8)
            if platform != _PLATFORM_MACOS:
                raise ValueError(f'Unexpected Mach-O platform ({platform}) in {path}')
            found.append(SliceVersionInfo(
                arch=arch,
                command='LC_BUILD_VERSION',
                platform=platform,
                minos=_decode_packed_version(minos),
                sdk=_decode_packed_version(sdk),
            ))
        elif cmd == _LC_VERSION_MIN_MACOSX:
            if cmdsize < 16:
                raise ValueError(f'Truncated LC_VERSION_MIN_MACOSX in {path}')
            minos, sdk = struct.unpack_from(endian + 'II', data, cursor + 8)
            found.append(SliceVersionInfo(
                arch=arch,
                command='LC_VERSION_MIN_MACOSX',
                platform=_PLATFORM_MACOS,
                minos=_decode_packed_version(minos),
                sdk=_decode_packed_version(sdk),
            ))
        cursor += cmdsize

    if len(found) != 1:
        raise ValueError(
            f'Expected exactly one macOS version load command in {path} ({arch}), found {len(found)}'
        )
    return found[0]


def inspect_macho_executable(executable: Path) -> list[SliceVersionInfo]:
    """Read architecture, minos, and SDK version from every Mach-O slice."""
    path = Path(executable)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Mach-O executable must be a regular file: {path}')
    raw = path.read_bytes()
    if len(raw) < 28:
        raise ValueError(f'File too small to be a Mach-O binary: {path}')
    view = memoryview(raw)
    magic_be = struct.unpack_from('>I', view, 0)[0]

    if magic_be in (_FAT_MAGIC, _FAT_MAGIC_64):
        nfat_arch = struct.unpack_from('>I', view, 4)[0]
        if nfat_arch == 0:
            raise ValueError(f'Fat Mach-O has no slices: {path}')
        slices: list[SliceVersionInfo] = []
        entry_fmt = '>IIIII' if magic_be == _FAT_MAGIC else '>IIQQII'
        entry_size = struct.calcsize(entry_fmt)
        if 8 + nfat_arch * entry_size > len(view):
            raise ValueError(f'Truncated fat Mach-O header: {path}')
        for index in range(nfat_arch):
            fields = struct.unpack_from(entry_fmt, view, 8 + index * entry_size)
            slice_offset, slice_size = fields[2], fields[3]
            slices.append(_parse_macho_slice(view, slice_offset, slice_size, path))
        return slices

    return [_parse_macho_slice(view, 0, len(view), path)]


def resolve_main_executable(app: Path) -> tuple[Path, dict]:
    """Validate bundle Info.plist and return (main_executable_path, info_plist)."""
    bundle = Path(app)
    if bundle.is_symlink() or not bundle.is_dir():
        raise ValueError(f'Application bundle is not a directory: {bundle}')
    plist_path = bundle / 'Contents/Info.plist'
    if not plist_path.is_file():
        raise ValueError(f'Missing Info.plist: {plist_path}')
    with plist_path.open('rb') as stream:
        info = plistlib.load(stream)
    executable_name = info.get('CFBundleExecutable')
    if executable_name != EXPECTED_EXECUTABLE_NAME:
        raise ValueError(
            f'Unexpected CFBundleExecutable: {executable_name!r} (expected {EXPECTED_EXECUTABLE_NAME!r})'
        )
    executable = bundle / 'Contents/MacOS' / executable_name
    if executable.is_symlink() or not executable.is_file():
        raise ValueError(f'Missing main executable: {executable}')
    return executable, info


def _load_pyinstaller_sdk_setter():
    try:
        from PyInstaller.utils import osx as pyinstaller_osx
    except Exception:
        return None
    setter = getattr(pyinstaller_osx, 'set_macos_sdk_version', None)
    return setter if callable(setter) else None


def _find_vtool() -> str | None:
    if os.path.isfile('/usr/bin/vtool') and os.access('/usr/bin/vtool', os.X_OK):
        return '/usr/bin/vtool'
    return shutil.which('vtool')


def _apply_sdk_with_vtool(executable: Path, minos: tuple[int, int, int], target_sdk: tuple[int, int, int]) -> None:
    vtool = _find_vtool()
    if not vtool:
        raise RuntimeError('Neither PyInstaller.utils.osx.set_macos_sdk_version nor vtool is available')
    mode = stat.S_IMODE(executable.stat().st_mode)
    fd, tmp_name = tempfile.mkstemp(prefix=f'.{executable.name}-sdk-', dir=executable.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        subprocess.run(
            [
                vtool,
                '-set-build-version',
                'macos',
                format_version_triplet(minos),
                format_version_triplet(target_sdk),
                '-replace',
                '-output',
                str(tmp_path),
                str(executable),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, executable)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def set_executable_sdk(
    executable: Path,
    target_sdk: tuple[int, int, int] = TARGET_SDK_VERSION,
    *,
    prefer_pyinstaller: bool = True,
) -> str:
    """Set the Mach-O SDK version on a newly built executable while preserving minos and arch."""
    target = parse_version_triplet(target_sdk)
    path = Path(executable)
    before = inspect_macho_executable(path)
    for info in before:
        if info.arch not in SUPPORTED_ARCHS:
            raise ValueError(f'Unsupported executable architecture {info.arch!r} in {path}')

    setter = _load_pyinstaller_sdk_setter() if (prefer_pyinstaller and len(before) == 1) else None
    if setter is not None:
        setter(str(path), *target)
        backend = 'pyinstaller'
    else:
        minos_values = {info.minos for info in before}
        if len(minos_values) != 1:
            raise ValueError(f'Inconsistent minos across Mach-O slices in {path}: {sorted(minos_values)}')
        _apply_sdk_with_vtool(path, before[0].minos, target)
        backend = 'vtool'

    after = inspect_macho_executable(path)
    if len(after) != len(before) or [s.arch for s in after] != [s.arch for s in before]:
        raise ValueError(f'Mach-O architectures changed after SDK update on {path}')
    if [s.minos for s in after] != [s.minos for s in before]:
        raise ValueError(
            f'Mach-O deployment target (minos) changed after SDK update on {path}: '
            f'{[format_version_triplet(s.minos) for s in before]} -> '
            f'{[format_version_triplet(s.minos) for s in after]}'
        )
    if any(s.sdk != target for s in after):
        raise ValueError(
            f'Mach-O SDK version mismatch after update on {path}: '
            f'{[format_version_triplet(s.sdk) for s in after]} != {format_version_triplet(target)}'
        )
    return backend


def resign_executable(
    executable: Path,
    *,
    identity: str | None = None,
    entitlements_file: str | None = None,
) -> None:
    """Re-sign the main executable and verify its signature fail-closed."""
    path = Path(executable)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Cannot sign missing executable: {path}')
    signing_identity = (
        identity if identity is not None else (os.environ.get('MDPREVIEW_CODESIGN_IDENTITY') or '-')
    )
    entitlements = (
        entitlements_file
        if entitlements_file is not None
        else (os.environ.get('MDPREVIEW_ENTITLEMENTS_FILE') or None)
    )

    cmd = ['/usr/bin/codesign', '--force', '--sign', signing_identity]
    if signing_identity != '-':
        cmd.extend(['--options=runtime', '--timestamp'])
    if entitlements:
        cmd.extend(['--entitlements', entitlements])
    cmd.append(str(path))
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
    subprocess.run(
        ['/usr/bin/codesign', '--verify', '--strict', str(path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


def verify_app_sdk_policy(
    app: Path,
    *,
    expected_sdk: tuple[int, int, int] = TARGET_SDK_VERSION,
    expected_minos: tuple[int, int, int] | None = None,
    expected_ls_minimum: str = EXPECTED_LS_MINIMUM_SYSTEM_VERSION,
) -> list[SliceVersionInfo]:
    """Fail-closed release gate for main executable SDK, minos, arch, and LSMinimumSystemVersion."""
    target_sdk = parse_version_triplet(expected_sdk)
    override_minos = parse_version_triplet(expected_minos) if expected_minos is not None else None
    executable, info = resolve_main_executable(app)

    ls_min = info.get('LSMinimumSystemVersion')
    if ls_min != expected_ls_minimum:
        raise ValueError(
            f'LSMinimumSystemVersion mismatch: got {ls_min!r}, expected {expected_ls_minimum!r}'
        )

    slices = inspect_macho_executable(executable)
    for item in slices:
        target_minos = expected_minos_for_arch(item.arch, override_minos)
        if item.minos != target_minos:
            raise ValueError(
                f'Main executable minos mismatch ({item.arch}): '
                f'got {format_version_triplet(item.minos)}, '
                f'expected {format_version_triplet(target_minos)}'
            )
        if item.sdk != target_sdk:
            raise ValueError(
                f'Main executable macOS SDK mismatch ({item.arch}): '
                f'got {format_version_triplet(item.sdk)}, '
                f'expected {format_version_triplet(target_sdk)}'
            )
    return slices


def apply_app_sdk_policy(
    app: Path,
    *,
    target_sdk: tuple[int, int, int] = TARGET_SDK_VERSION,
    expected_minos: tuple[int, int, int] | None = None,
    expected_ls_minimum: str = EXPECTED_LS_MINIMUM_SYSTEM_VERSION,
    identity: str | None = None,
    entitlements_file: str | None = None,
    prefer_pyinstaller: bool = True,
) -> dict[str, object]:
    """Pin main executable SDK on a newly built bundle, re-sign it, and verify fail-closed."""
    sdk = parse_version_triplet(target_sdk)
    override_minos = parse_version_triplet(expected_minos) if expected_minos is not None else None
    executable, info = resolve_main_executable(app)

    ls_min = info.get('LSMinimumSystemVersion')
    if ls_min != expected_ls_minimum:
        raise ValueError(
            f'LSMinimumSystemVersion mismatch before SDK policy: '
            f'got {ls_min!r}, expected {expected_ls_minimum!r}'
        )

    before = inspect_macho_executable(executable)
    for item in before:
        target_minos = expected_minos_for_arch(item.arch, override_minos)
        if item.minos != target_minos:
            raise ValueError(
                f'Unexpected main executable minos before SDK policy ({item.arch}): '
                f'got {format_version_triplet(item.minos)}, '
                f'expected {format_version_triplet(target_minos)}'
            )

    backend = set_executable_sdk(executable, sdk, prefer_pyinstaller=prefer_pyinstaller)
    resign_executable(executable, identity=identity, entitlements_file=entitlements_file)
    verified = verify_app_sdk_policy(
        app,
        expected_sdk=sdk,
        expected_minos=override_minos,
        expected_ls_minimum=expected_ls_minimum,
    )
    return {
        'executable': str(executable),
        'backend': backend,
        'archs': [item.arch for item in verified],
        'minos': _format_slice_minos(verified),
        'sdk': format_version_triplet(sdk),
        'lsMinimumSystemVersion': expected_ls_minimum,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest='command', required=True)
    for name in ('apply', 'verify'):
        sub = subparsers.add_parser(name)
        sub.add_argument('--app', required=True, help='Path to built mdCanvas.app bundle')
        sub.add_argument('--sdk', default=format_version_triplet(TARGET_SDK_VERSION))
        sub.add_argument(
            '--minos',
            default=None,
            help='Override expected minos (default: per-arch policy, arm64=11.0, x86_64=10.13)',
        )
        sub.add_argument('--ls-minimum', default=EXPECTED_LS_MINIMUM_SYSTEM_VERSION)

    args = parser.parse_args(argv)
    target_sdk = parse_version_triplet(args.sdk)
    target_minos = parse_version_triplet(args.minos) if args.minos is not None else None

    if args.command == 'apply':
        result = apply_app_sdk_policy(
            Path(args.app),
            target_sdk=target_sdk,
            expected_minos=target_minos,
            expected_ls_minimum=args.ls_minimum,
        )
        print(
            f"SDK policy applied ({result['backend']}): arch={','.join(result['archs'])} "
            f"sdk={result['sdk']} minos={result['minos']} "
            f"LSMinimumSystemVersion={result['lsMinimumSystemVersion']}"
        )
        return 0

    slices = verify_app_sdk_policy(
        Path(args.app),
        expected_sdk=target_sdk,
        expected_minos=target_minos,
        expected_ls_minimum=args.ls_minimum,
    )
    archs = ','.join(item.arch for item in slices)
    print(
        f'SDK policy PASS: arch={archs} sdk={format_version_triplet(target_sdk)} '
        f'minos={_format_slice_minos(slices)} '
        f'LSMinimumSystemVersion={args.ls_minimum}'
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
