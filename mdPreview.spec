# mdPreview.spec — PyInstaller build configuration for standalone macOS app

import os
from pathlib import Path

VERSION = Path('VERSION').read_text(encoding='utf-8').strip()
CODESIGN_IDENTITY = os.environ.get('MDPREVIEW_CODESIGN_IDENTITY') or None
ENTITLEMENTS_FILE = os.environ.get('MDPREVIEW_ENTITLEMENTS_FILE') or None
# Versioning rule (user): a feature cycle uses a 3-part version (e.g. 1.3.4);
# internal builds append a 4th segment (e.g. 1.3.4.1). The FULL version string
# (incl. the optional 4th segment) is shown as CFBundleShortVersionString, so
# the About panel reads e.g. "Version 1.4.1.1" (CFBundleVersion is omitted to
# avoid the redundant "(build)" suffix next to the version line). The auto-update
# integrity check reads CFBundleShortVersionString from the staged app instead
# (see mdPreview.py _download_and_extract).
SHORT_VERSION = VERSION
block_cipher = None

a = Analysis(
    ['mdPreview.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('index.html', '.'),
        ('css', 'css'),
        ('app.js', '.'),
        # 整目录包含职责工厂和输出模块；加载清单由 index.html 与发布门禁交叉校验。
        ('frontend', 'frontend'),
        ('scripts/mdpreview', 'bin'),
        ('tests/native-check.js', 'tests'),
        ('VERSION', '.'),
        ('CHANGELOG.md', '.'),
        ('THIRD_PARTY_NOTICES.md', '.'),
        ('mdpreview_core/PYWEBVIEW_LICENSE.txt', '.'),
        ('packaging/release-policy.json', '.'),
        ('vendor', 'vendor'),
        ('packaging/icons/app_icon.icns', '.'),
        ('packaging/icons/doc_icon.icns', '.'),
        ('packaging/lproj/Base.lproj', 'Base.lproj'),
        ('packaging/lproj/en.lproj', 'en.lproj'),
        ('packaging/lproj/zh-Hans.lproj', 'zh-Hans.lproj'),
        ('packaging/lproj/zh-Hant.lproj', 'zh-Hant.lproj'),
        ('packaging/lproj/ja.lproj', 'ja.lproj'),
        ('packaging/lproj/ko.lproj', 'ko.lproj'),
        ('packaging/lproj/de.lproj', 'de.lproj'),
        ('packaging/lproj/fr.lproj', 'fr.lproj'),
        ('packaging/lproj/es.lproj', 'es.lproj'),
        # Shown in the standard macOS About panel (bottom "Credits" area).
        # Contains a clickable "GitHub" hyperlink + "©tahoeliu".
        ('vendor/Credits.rtf', '.'),
    ],
    hiddenimports=[
        'webview.platforms.cocoa',
        'webview.js',
        'bottle',
        'proxy_tools',
        'objc',
        'AppKit',
        'Foundation',
        'Quartz',
        'mdpreview_core.export.print_engine',
        'mdpreview_core.export.pdf_post',
        'mdpreview_core.export.settings',
        'mdpreview_core.export.snapshot',
        'mdpreview_core.clipboard',
        'mdpreview_core.settings',
        'mdpreview_core.reading_state',
        'mdpreview_core.watcher',
        'mdpreview_core.diagnostics',
        'mdpreview_core.release_sig',
        'mdpreview_core.release_zip',
        'mdpreview_core.update_download',
        'mdpreview_core.tls',
        'mdpreview_core.headless',
        'mdpreview_core.csp_bridge',
        'Security',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'turtle',
        'turtledemo',
        'idlelib',
        'test',
        'tests',
        'curses',
        'sqlite3',
        'lzma',
        'bz2',
        'tarfile',
        'ftplib',
        'imaplib',
        'nntplib',
        'poplib',
        'smtplib',
        'telnetlib',
        'antigravity',
        'ensurepip',
        'venv',
        'py_compile',
        'symtable',
        'lib2to3',
        'pdb',
        'profile',
        'pstats',
        'timeit',
        'trace',
    ],
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='mdPreview',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon='packaging/icons/app_icon.icns',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=['*.dylib'],
    name='mdPreview',
)

app = BUNDLE(
    coll,
    name='mdPreview.app',
    icon='packaging/icons/app_icon.icns',
    bundle_identifier='tahoeliu.mdpreview',
    codesign_identity=CODESIGN_IDENTITY,
    entitlements_file=ENTITLEMENTS_FILE,
    info_plist={
        # Start as an accessory so headless self-checks never briefly register a Dock icon.
        # The normal Cocoa UI explicitly switches to Regular on initialization.
        'LSUIElement': True,
        'CFBundleName': 'mdCanvas',
        'CFBundleDisplayName': 'mdCanvas',
        'LSHasLocalizedDisplayName': True,
        'CFBundleShortVersionString': SHORT_VERSION,
        'CFBundleVersion': SHORT_VERSION,
        'CFBundleLocalizations': ['en', 'zh-Hans', 'zh-Hant', 'ja', 'ko', 'de', 'fr', 'es'],
        'MDPreviewRuntimeLease': 1,
        'LSMinimumSystemVersion': '13.0',
        'NSHighResolutionCapable': True,
        'NSAppTransportSecurity': {
            # Keep ATS enabled. mdPreview only uses HTTPS endpoints for update checks,
            # so it does not need global arbitrary network loads.
            'NSAllowsArbitraryLoads': False,
        },
        'CFBundleDocumentTypes': [
            {
                'CFBundleTypeName': 'Markdown Document',
                'CFBundleTypeRole': 'Editor',
                'LSHandlerRank': 'Default',
                'CFBundleTypeIconFile': 'doc_icon.icns',
                'LSItemContentTypes': [
                    'net.daringfireball.markdown',
                    'com.apple.traditional-mac-plain-text',
                    'public.plain-text',
                    'public.text',
                ],
                'CFBundleTypeExtensions': [
                    'md', 'markdown', 'mdown', 'mkd', 'mkdown',
                ],
            },
            {
                'CFBundleTypeName': 'Plain Text Document',
                'CFBundleTypeRole': 'Editor',
                'LSHandlerRank': 'Alternate',
                'CFBundleTypeIconFile': 'doc_icon.icns',
                'LSItemContentTypes': [
                    'public.plain-text',
                    'public.text',
                ],
                'CFBundleTypeExtensions': [
                    'txt',
                ],
            }
        ],
        'UTImportedTypeDeclarations': [
            {
                'UTTypeIdentifier': 'net.daringfireball.markdown',
                'UTTypeDescription': 'Markdown Document',
                'UTTypeConformsTo': ['public.plain-text', 'public.text'],
                'UTTypeTagSpecification': {
                    'public.filename-extension': ['md', 'markdown', 'mdown', 'mkd', 'mkdown'],
                    'public.mime-type': ['text/markdown', 'text/x-markdown'],
                },
            },
        ],
    },
)
