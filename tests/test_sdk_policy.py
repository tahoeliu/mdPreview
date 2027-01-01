"""Tests for scripts/sdk_policy.py and check_release SDK gate."""
from __future__ import annotations

import contextlib
import io
import plistlib
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts import check_release
from scripts import sdk_policy


def _pack_version(major: int, minor: int, patch: int = 0) -> int:
    return (major << 16) | (minor << 8) | patch


def _build_thin_macho(
    cputype: int,
    *,
    minos: tuple[int, int, int] = (11, 0, 0),
    sdk: tuple[int, int, int] = (15, 5, 0),
    platform: int = 1,
    use_version_min: bool = False,
    trailing: bytes = b'',
) -> bytes:
    if use_version_min:
        load_cmd = struct.pack('<IIII', 0x24, 16, _pack_version(*minos), _pack_version(*sdk))
    else:
        load_cmd = struct.pack(
            '<IIIIII',
            0x32,  # LC_BUILD_VERSION
            24,
            platform,
            _pack_version(*minos),
            _pack_version(*sdk),
            0,  # ntools
        )
    header = struct.pack(
        '<IIIIIIII',
        0xFEEDFACF,  # MH_MAGIC_64 (little-endian on disk: CF FA ED FE)
        cputype,
        0,  # cpusubtype
        2,  # MH_EXECUTE
        1,  # ncmds
        len(load_cmd),
        0,  # flags
        0,  # reserved
    )
    return header + load_cmd + trailing


def _build_fat_macho(slices: list[tuple[int, bytes]]) -> bytes:
    header_size = 8 + len(slices) * 20
    entries = []
    body = bytearray()
    offset = header_size
    for cputype, data in slices:
        entries.append(struct.pack('>IIIII', cputype, 0, offset, len(data), 0))
        body.extend(data)
        offset += len(data)
    return struct.pack('>II', 0xCAFEBABE, len(slices)) + b''.join(entries) + bytes(body)


def _create_fake_bundle(
    root: Path,
    macho_bytes: bytes,
    *,
    ls_minimum: str = '13.0',
    executable_name: str = 'mdPreview',
) -> Path:
    app = root / 'mdCanvas.app'
    macos_dir = app / 'Contents/MacOS'
    macos_dir.mkdir(parents=True)
    exe = macos_dir / executable_name
    exe.write_bytes(macho_bytes)
    exe.chmod(0o755)
    info = {
        'CFBundleIdentifier': 'tahoeliu.mdpreview',
        'CFBundleExecutable': executable_name,
        'LSMinimumSystemVersion': ls_minimum,
    }
    with (app / 'Contents/Info.plist').open('wb') as stream:
        plistlib.dump(info, stream)
    return app


class SdkPolicyTests(unittest.TestCase):
    def test_inspect_thin_arm64_and_x86_64_and_fat(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            arm_bin = base / 'arm64_bin'
            arm_bin.write_bytes(_build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(15, 5, 0)))
            arm_slices = sdk_policy.inspect_macho_executable(arm_bin)
            self.assertEqual(len(arm_slices), 1)
            self.assertEqual(arm_slices[0].arch, 'arm64')
            self.assertEqual(arm_slices[0].minos, (11, 0, 0))
            self.assertEqual(arm_slices[0].sdk, (15, 5, 0))

            x64_bin = base / 'x86_64_bin'
            x64_bin.write_bytes(
                _build_thin_macho(
                    sdk_policy._CPU_TYPE_X86_64,
                    minos=(10, 13, 0),
                    sdk=(26, 2, 0),
                    use_version_min=True,
                )
            )
            x64_slices = sdk_policy.inspect_macho_executable(x64_bin)
            self.assertEqual(x64_slices[0].arch, 'x86_64')
            self.assertEqual(x64_slices[0].command, 'LC_VERSION_MIN_MACOSX')
            self.assertEqual(x64_slices[0].minos, (10, 13, 0))
            self.assertEqual(x64_slices[0].sdk, (26, 2, 0))

            fat_bin = base / 'fat_bin'
            fat_bin.write_bytes(
                _build_fat_macho([
                    (sdk_policy._CPU_TYPE_ARM64, arm_bin.read_bytes()),
                    (sdk_policy._CPU_TYPE_X86_64, x64_bin.read_bytes()),
                ])
            )
            fat_slices = sdk_policy.inspect_macho_executable(fat_bin)
            self.assertEqual([s.arch for s in fat_slices], ['arm64', 'x86_64'])
            self.assertEqual([s.minos for s in fat_slices], [(11, 0, 0), (10, 13, 0)])
            self.assertEqual([s.sdk for s in fat_slices], [(15, 5, 0), (26, 2, 0)])

    def test_inspect_rejects_invalid_binary_and_non_macos_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bad = base / 'not_macho'
            bad.write_bytes(b'#!/bin/sh\necho hello\n' + b'0' * 32)
            with self.assertRaisesRegex(ValueError, 'Not a Mach-O'):
                sdk_policy.inspect_macho_executable(bad)

            ios_bin = base / 'ios_bin'
            ios_bin.write_bytes(_build_thin_macho(sdk_policy._CPU_TYPE_ARM64, platform=2))
            with self.assertRaisesRegex(ValueError, 'Unexpected Mach-O platform'):
                sdk_policy.inspect_macho_executable(ios_bin)

    def test_verify_app_sdk_policy_accepts_pinned_baseline_for_arm64_and_x86_64(self):
        for cputype, expected_arch, expected_minos, use_version_min in (
            (sdk_policy._CPU_TYPE_ARM64, 'arm64', (11, 0, 0), False),
            (sdk_policy._CPU_TYPE_X86_64, 'x86_64', (10, 13, 0), True),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                app = _create_fake_bundle(
                    Path(tmp),
                    _build_thin_macho(
                        cputype,
                        minos=expected_minos,
                        sdk=(26, 2, 0),
                        use_version_min=use_version_min,
                    ),
                )
                slices = sdk_policy.verify_app_sdk_policy(app)
                self.assertEqual(len(slices), 1)
                self.assertEqual(slices[0].arch, expected_arch)
                self.assertEqual(slices[0].sdk, (26, 2, 0))
                self.assertEqual(slices[0].minos, expected_minos)

        with tempfile.TemporaryDirectory() as tmp:
            fat_app = _create_fake_bundle(
                Path(tmp),
                _build_fat_macho([
                    (
                        sdk_policy._CPU_TYPE_ARM64,
                        _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(26, 2, 0)),
                    ),
                    (
                        sdk_policy._CPU_TYPE_X86_64,
                        _build_thin_macho(
                            sdk_policy._CPU_TYPE_X86_64,
                            minos=(10, 13, 0),
                            sdk=(26, 2, 0),
                            use_version_min=True,
                        ),
                    ),
                ]),
            )
            slices = sdk_policy.verify_app_sdk_policy(fat_app)
            self.assertEqual([s.arch for s in slices], ['arm64', 'x86_64'])
            self.assertEqual([s.minos for s in slices], [(11, 0, 0), (10, 13, 0)])
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = sdk_policy.main(['verify', '--app', str(fat_app)])
            self.assertEqual(rc, 0)
            self.assertIn('arch=arm64,x86_64 sdk=26.2 minos=11.0,10.13', stdout.getvalue())

    def test_verify_app_sdk_policy_rejects_mismatched_sdk_minos_or_ls_minimum(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wrong_sdk = _create_fake_bundle(
                base / 'wrong_sdk',
                _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(15, 5, 0)),
            )
            with self.assertRaisesRegex(ValueError, 'macOS SDK mismatch'):
                sdk_policy.verify_app_sdk_policy(wrong_sdk)

            host_drift = _create_fake_bundle(
                base / 'host_drift',
                _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(26, 5, 0)),
            )
            with self.assertRaisesRegex(ValueError, 'macOS SDK mismatch'):
                sdk_policy.verify_app_sdk_policy(host_drift)

            wrong_minos = _create_fake_bundle(
                base / 'wrong_minos',
                _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(13, 0, 0), sdk=(26, 2, 0)),
            )
            with self.assertRaisesRegex(ValueError, 'minos mismatch'):
                sdk_policy.verify_app_sdk_policy(wrong_minos)

            wrong_intel_minos = _create_fake_bundle(
                base / 'wrong_intel_minos',
                _build_thin_macho(
                    sdk_policy._CPU_TYPE_X86_64,
                    minos=(11, 0, 0),
                    sdk=(26, 2, 0),
                    use_version_min=True,
                ),
            )
            with self.assertRaisesRegex(ValueError, r'minos mismatch \(x86_64\): got 11\.0, expected 10\.13'):
                sdk_policy.verify_app_sdk_policy(wrong_intel_minos)

            # Explicit --minos override remains supported when explicitly requested.
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                rc = sdk_policy.main(['verify', '--app', str(wrong_intel_minos), '--minos', '11.0'])
            self.assertEqual(rc, 0)
            self.assertIn('arch=x86_64 sdk=26.2 minos=11.0', stdout.getvalue())

            wrong_ls = _create_fake_bundle(
                base / 'wrong_ls',
                _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(26, 2, 0)),
                ls_minimum='11.0',
            )
            with self.assertRaisesRegex(ValueError, 'LSMinimumSystemVersion mismatch'):
                sdk_policy.verify_app_sdk_policy(wrong_ls)

    def test_set_executable_sdk_prefers_pyinstaller_api_and_preserves_payload(self):
        trailing = b'MEI\x0c\x0b\x0a\x0b\x0e' + b'fake-pkg-payload'
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'mdPreview'
            exe.write_bytes(
                _build_thin_macho(
                    sdk_policy._CPU_TYPE_ARM64,
                    minos=(11, 0, 0),
                    sdk=(15, 5, 0),
                    trailing=trailing,
                )
            )

            calls = []

            def fake_setter(filename, major, minor, patch):
                calls.append((filename, major, minor, patch))
                data = bytearray(Path(filename).read_bytes())
                # LC_BUILD_VERSION starts at offset 32; sdk field is at offset 32 + 16 = 48.
                struct.pack_into('<I', data, 48, _pack_version(major, minor, patch))
                Path(filename).write_bytes(bytes(data))

            with mock.patch.object(sdk_policy, '_load_pyinstaller_sdk_setter', return_value=fake_setter):
                backend = sdk_policy.set_executable_sdk(exe, (26, 2, 0))

            self.assertEqual(backend, 'pyinstaller')
            self.assertEqual(calls, [(str(exe), 26, 2, 0)])
            slices = sdk_policy.inspect_macho_executable(exe)
            self.assertEqual(slices[0].sdk, (26, 2, 0))
            self.assertEqual(slices[0].minos, (11, 0, 0))
            self.assertTrue(exe.read_bytes().endswith(trailing))

    def test_set_executable_sdk_falls_back_to_vtool_and_cleans_temp_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            exe = base / 'mdPreview'
            exe.write_bytes(
                _build_thin_macho(
                    sdk_policy._CPU_TYPE_X86_64,
                    minos=(10, 13, 0),
                    sdk=(15, 5, 0),
                    use_version_min=True,
                )
            )
            exe.chmod(0o755)

            seen_cmds = []

            def fake_run(cmd, **kwargs):
                seen_cmds.append(cmd)
                out_index = cmd.index('-output') + 1
                Path(cmd[out_index]).write_bytes(
                    _build_thin_macho(sdk_policy._CPU_TYPE_X86_64, minos=(10, 13, 0), sdk=(26, 2, 0))
                )
                return subprocess.CompletedProcess(cmd, 0, '', '')

            with (
                mock.patch.object(sdk_policy, '_load_pyinstaller_sdk_setter', return_value=None),
                mock.patch.object(sdk_policy, '_find_vtool', return_value='/usr/bin/vtool'),
                mock.patch.object(sdk_policy.subprocess, 'run', side_effect=fake_run),
            ):
                backend = sdk_policy.set_executable_sdk(exe, (26, 2, 0))

            self.assertEqual(backend, 'vtool')
            self.assertEqual(
                seen_cmds[0][:6],
                ['/usr/bin/vtool', '-set-build-version', 'macos', '10.13', '26.2', '-replace'],
            )
            self.assertEqual(sdk_policy.inspect_macho_executable(exe)[0].sdk, (26, 2, 0))
            self.assertEqual(sdk_policy.inspect_macho_executable(exe)[0].minos, (10, 13, 0))
            self.assertEqual(list(base.iterdir()), [exe])

            with (
                mock.patch.object(sdk_policy, '_load_pyinstaller_sdk_setter', return_value=None),
                mock.patch.object(sdk_policy, '_find_vtool', return_value='/usr/bin/vtool'),
                mock.patch.object(
                    sdk_policy.subprocess,
                    'run',
                    side_effect=subprocess.CalledProcessError(1, ['vtool']),
                ),
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    sdk_policy.set_executable_sdk(exe, (26, 2, 0))
            self.assertEqual(list(base.iterdir()), [exe])

            fat_mixed = base / 'fat_mixed'
            fat_mixed.write_bytes(
                _build_fat_macho([
                    (
                        sdk_policy._CPU_TYPE_ARM64,
                        _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(15, 5, 0)),
                    ),
                    (
                        sdk_policy._CPU_TYPE_X86_64,
                        _build_thin_macho(
                            sdk_policy._CPU_TYPE_X86_64,
                            minos=(10, 13, 0),
                            sdk=(15, 5, 0),
                            use_version_min=True,
                        ),
                    ),
                ])
            )
            with self.assertRaisesRegex(ValueError, 'Inconsistent minos across Mach-O slices'):
                sdk_policy.set_executable_sdk(fat_mixed, (26, 2, 0))

    def test_resign_executable_fail_closed_and_identity_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'mdPreview'
            exe.write_bytes(_build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(26, 2, 0)))

            with mock.patch.object(sdk_policy.subprocess, 'run') as run_mock:
                sdk_policy.resign_executable(exe, identity='-')
                self.assertEqual(
                    run_mock.call_args_list[0].args[0],
                    ['/usr/bin/codesign', '--force', '--sign', '-', str(exe)],
                )
                self.assertEqual(
                    run_mock.call_args_list[1].args[0],
                    ['/usr/bin/codesign', '--verify', '--strict', str(exe)],
                )

            with mock.patch.object(sdk_policy.subprocess, 'run') as run_mock:
                sdk_policy.resign_executable(exe, identity='Developer ID', entitlements_file='/tmp/ent.plist')
                self.assertEqual(
                    run_mock.call_args_list[0].args[0],
                    [
                        '/usr/bin/codesign',
                        '--force',
                        '--sign',
                        'Developer ID',
                        '--options=runtime',
                        '--timestamp',
                        '--entitlements',
                        '/tmp/ent.plist',
                        str(exe),
                    ],
                )

            with mock.patch.object(
                sdk_policy.subprocess,
                'run',
                side_effect=[
                    subprocess.CompletedProcess(['codesign'], 0, '', ''),
                    subprocess.CalledProcessError(1, ['codesign', '--verify']),
                ],
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    sdk_policy.resign_executable(exe, identity='-')

    def test_apply_app_sdk_policy_end_to_end_and_rejects_wrong_minos(self):
        trailing = b'MEI\x0c\x0b\x0a\x0b\x0e' + b'fake-pkg-payload'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            arm_app = _create_fake_bundle(
                base / 'ok_arm64',
                _build_thin_macho(
                    sdk_policy._CPU_TYPE_ARM64,
                    minos=(11, 0, 0),
                    sdk=(15, 5, 0),
                    trailing=trailing,
                ),
            )

            def fake_arm_setter(filename, major, minor, patch):
                data = bytearray(Path(filename).read_bytes())
                struct.pack_into('<I', data, 48, _pack_version(major, minor, patch))
                Path(filename).write_bytes(bytes(data))

            with (
                mock.patch.object(sdk_policy, '_load_pyinstaller_sdk_setter', return_value=fake_arm_setter),
                mock.patch.object(sdk_policy.subprocess, 'run') as run_mock,
            ):
                result = sdk_policy.apply_app_sdk_policy(arm_app)

            self.assertEqual(result['backend'], 'pyinstaller')
            self.assertEqual(result['archs'], ['arm64'])
            self.assertEqual(result['sdk'], '26.2')
            self.assertEqual(result['minos'], '11.0')
            self.assertEqual(run_mock.call_count, 2)
            self.assertTrue((arm_app / 'Contents/MacOS/mdPreview').read_bytes().endswith(trailing))

            intel_app = _create_fake_bundle(
                base / 'ok_x86_64',
                _build_thin_macho(
                    sdk_policy._CPU_TYPE_X86_64,
                    minos=(10, 13, 0),
                    sdk=(15, 5, 0),
                    use_version_min=True,
                    trailing=trailing,
                ),
            )

            def fake_intel_setter(filename, major, minor, patch):
                data = bytearray(Path(filename).read_bytes())
                # LC_VERSION_MIN_MACOSX starts at offset 32; sdk field is at offset 32 + 12 = 44.
                struct.pack_into('<I', data, 44, _pack_version(major, minor, patch))
                Path(filename).write_bytes(bytes(data))

            with (
                mock.patch.object(sdk_policy, '_load_pyinstaller_sdk_setter', return_value=fake_intel_setter),
                mock.patch.object(sdk_policy.subprocess, 'run') as run_mock,
            ):
                intel_result = sdk_policy.apply_app_sdk_policy(intel_app)

            self.assertEqual(intel_result['backend'], 'pyinstaller')
            self.assertEqual(intel_result['archs'], ['x86_64'])
            self.assertEqual(intel_result['sdk'], '26.2')
            self.assertEqual(intel_result['minos'], '10.13')
            self.assertEqual(run_mock.call_count, 2)
            self.assertTrue((intel_app / 'Contents/MacOS/mdPreview').read_bytes().endswith(trailing))

            bad_minos_app = _create_fake_bundle(
                base / 'bad_minos',
                _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(13, 0, 0), sdk=(15, 5, 0)),
            )
            with self.assertRaisesRegex(ValueError, 'Unexpected main executable minos'):
                sdk_policy.apply_app_sdk_policy(bad_minos_app)

            bad_intel_minos_app = _create_fake_bundle(
                base / 'bad_intel_minos',
                _build_thin_macho(
                    sdk_policy._CPU_TYPE_X86_64,
                    minos=(11, 0, 0),
                    sdk=(15, 5, 0),
                    use_version_min=True,
                ),
            )
            with self.assertRaisesRegex(
                ValueError,
                r'Unexpected main executable minos before SDK policy \(x86_64\): got 11\.0, expected 10\.13',
            ):
                sdk_policy.apply_app_sdk_policy(bad_intel_minos_app)

    def test_check_release_gate_rejects_mismatched_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = _create_fake_bundle(
                Path(tmp),
                _build_thin_macho(sdk_policy._CPU_TYPE_ARM64, minos=(11, 0, 0), sdk=(15, 5, 0)),
            )
            with mock.patch.object(check_release, 'verify_bundle', return_value='3.1.1'):
                with self.assertRaisesRegex(ValueError, 'macOS SDK mismatch'):
                    check_release.check_app(app)


if __name__ == '__main__':
    unittest.main(verbosity=2)
