#!/usr/bin/env python3
"""
Minimal Markdown Viewer for macOS
"""

import sys
import os
if getattr(sys, 'frozen', False) and len(sys.argv) == 3 and sys.argv[1] == '--install-bundle':
    from pathlib import Path
    from scripts.install_bundle import install
    install(Path(sys.executable).resolve().parents[2], sys.argv[2])
    raise SystemExit(0)
# 在WebView/窗口/更新逻辑加载前冻结当前启动副本，采样失败永久禁用本进程更新。
_STARTUP_BUNDLE_SNAPSHOT = None
_RUNTIME_LEASE = None
if getattr(sys, 'frozen', False):
    try:
        from pathlib import Path
        from types import MappingProxyType
        from mdpreview_core.release import bundle_snapshot
        _STARTUP_BUNDLE_SNAPSHOT = MappingProxyType(bundle_snapshot(Path(sys.executable).resolve().parents[2]))
        if '--install-update-helper' not in sys.argv:
            from mdpreview_core.bundle_migration import migrate_before_startup, refresh_registered_bundle, refresh_dock
            from mdpreview_core.update_runtime import RuntimeLease
            from mdpreview_core.release import check_startup_snapshot
            migrate_before_startup(_STARTUP_BUNDLE_SNAPSHOT, sys.argv, os.environ)
            _RUNTIME_LEASE = RuntimeLease(_STARTUP_BUNDLE_SNAPSHOT['path'], blocking=True)
            # An installer may have exchanged this path while startup waited for the lease.
            check_startup_snapshot(_STARTUP_BUNDLE_SNAPSHOT['path'], _STARTUP_BUNDLE_SNAPSHOT)
            renamed = os.environ.pop('MDCANVAS_RENAMED_BUNDLE', None)
            if not os.environ.get('MDPREVIEW_DATA_DIR') and not os.environ.get('MDPREVIEW_DISABLE_UPDATES') and not any(arg.startswith('--') for arg in sys.argv[1:]):
                if renamed:
                    refresh_registered_bundle(_STARTUP_BUNDLE_SNAPSHOT, renamed)
                refresh_dock(_STARTUP_BUNDLE_SNAPSHOT)
    except (OSError, ValueError) as startup_error:
        # 未取得租约（只读位置、锁目录或锁文件权限异常等）时照常打开，但本进程禁用自动安装；
        # 安装助手对同一把锁的校验同样会失败，因此不会在无租约实例运行时替换应用。
        # 只有取得租约后发现启动副本已被替换，才拒绝继续启动。
        replaced = _RUNTIME_LEASE is not None
        if replaced:
            _RUNTIME_LEASE.close()
            _RUNTIME_LEASE = None
        if replaced and '--install-update-helper' not in sys.argv:
            raise SystemExit('Cannot safely open this application. Check its location and permissions, then open it again.')
        _STARTUP_BUNDLE_SNAPSHOT = None
import json
import re
import time
_PROCESS_START = time.monotonic()
import threading
import tempfile
import shutil
import hashlib
import logging
import uuid
from logging.handlers import RotatingFileHandler
from contextlib import contextmanager, nullcontext
from urllib.parse import urlsplit
from mdpreview_core.storage import atomic_write, atomic_create, DraftStore
from mdpreview_core.images import export_image
if '--tls-selfcheck' in sys.argv:
    from mdpreview_core.tls import selfcheck
    print(json.dumps(selfcheck()))
    sys.exit(0)
if '--install-update-helper' in sys.argv:
    from scripts.install_update import main as install_helper
    sys.argv.remove('--install-update-helper')
    install_helper()
    sys.exit(0)
import webview


def version_tuple(*args, **kwargs):  # 更新校验模块只在检查更新时才加载，缩短冷启动
    from mdpreview_core.release import version_tuple as impl
    return impl(*args, **kwargs)


def verify_bundle(*args, **kwargs):
    from mdpreview_core.release import verify_bundle as impl
    return impl(*args, **kwargs)


def verify_asset(*args, **kwargs):
    from mdpreview_core.release import verify_asset as impl
    return impl(*args, **kwargs)

_START_T0 = time.time()  # cold-start profiling

# 仅在入口规范化显式配置的可信环境根；私有目录及其内部文件仍逐级拒绝符号链接。
APP_SUPPORT_DIR = (os.path.realpath(os.environ['MDPREVIEW_DATA_DIR']) if os.environ.get('MDPREVIEW_DATA_DIR')
                   else os.path.expanduser('~/Library/Application Support/mdPreview'))
CONFIG_FILE = os.path.join(APP_SUPPORT_DIR, 'config.json')
LEGACY_CONFIG_FILE = os.path.expanduser('~/.mdviewer_config.json')
LOG_FILE = os.path.join(APP_SUPPORT_DIR, 'Logs', 'mdPreview.log') if os.environ.get('MDPREVIEW_DATA_DIR') else os.path.expanduser('~/Library/Logs/mdPreview/mdPreview.log')
DRAFT_DIR = os.path.join(APP_SUPPORT_DIR, 'Drafts')
UPDATE_STAGING_DIR = os.path.join(APP_SUPPORT_DIR, 'UpdateStaging')
UPDATE_PRIVATE_DIR = os.path.join(APP_SUPPORT_DIR, 'UpdateTransactions')
_update_state_store = None
_update_state_init_lock = threading.Lock()
_update_job_lock = threading.Lock()
_update_wakeup = threading.Event()
_update_scheduler_started = False
_update_cancel = threading.Event()
_pending_update_install = None
_update_install_lock = threading.RLock()
_update_relaunch_requested = False
# 更新启动仅等待首屏 ready，不涉及文档恢复；外部禁用保持有效。
_update_scheduler_paused = '--update-paused' in sys.argv
_update_scheduler_resume = threading.Event()
if not _update_scheduler_paused:
    _update_scheduler_resume.set()


def _setup_logging():
    if '--headless-export' in sys.argv:
        return
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        logging.basicConfig(handlers=[RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3)],
                            level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    except OSError:
        pass


def _uncaught_exception(exc_type, exc_value, traceback):
    from mdpreview_core.diagnostics import record
    record('uncaught', error=exc_type.__name__)
    logging.error('uncaught exception; details excluded for privacy')


def _uncaught_thread(args):
    from mdpreview_core.diagnostics import record
    record('thread-uncaught', error=args.exc_type.__name__)
    logging.error('uncaught thread exception; details excluded for privacy')


sys.excepthook = _uncaught_exception
threading.excepthook = _uncaught_thread


def log_exception(context):
    try:
        logging.exception(context)
    except Exception:
        pass


_setup_logging()


def _is_chinese_locale():
    language = os.environ.get('MDPREVIEW_LANGUAGE')
    if not language:
        try:
            from Foundation import NSLocale
            language = str(NSLocale.preferredLanguages()[0])
        except Exception:
            language = os.environ.get('LC_ALL') or os.environ.get('LANG', '')
    return language.lower().startswith('zh')


def _locale_bundle():
    from mdpreview_core.settings import settings
    language = settings(load_config())['language']
    if language == 'system':
        language = os.environ.get('MDPREVIEW_LANGUAGE')
        if not language:
            try:
                from Foundation import NSLocale
                language = str(NSLocale.preferredLanguages()[0])
            except Exception:
                language = os.environ.get('LC_ALL') or os.environ.get('LANG', 'en')
    tag = str(language).replace('_', '-').lower()
    if tag.startswith(('zh-hant', 'zh-tw', 'zh-hk', 'zh-mo')):
        locale = 'zh-Hant'
    elif tag.startswith('zh'):
        locale = 'zh-Hans'
    else:
        locale = next((code for code in ('ja', 'ko', 'de', 'fr', 'es') if tag == code or tag.startswith(code + '-')), 'en')
    try:
        with open(get_resource_path('frontend/' + locale + '.json'), encoding='utf-8') as stream:
            messages = json.load(stream)
    except (OSError, ValueError):
        messages = {}
    return {'locale': locale, 'messages': messages}


def _apply_appearance(value):
    """Force light/dark (or follow the system) for the whole app; the web view's
    prefers-color-scheme follows NSApp's appearance, so no CSS duplication is needed."""
    if not HAS_COCOA:
        return
    def apply():
        try:
            from AppKit import NSApplication, NSAppearance
            name = {'light': 'NSAppearanceNameAqua', 'dark': 'NSAppearanceNameDarkAqua'}.get(value)
            NSApplication.sharedApplication().setAppearance_(NSAppearance.appearanceNamed_(name) if name else None)
        except Exception:
            log_exception('apply appearance failed')
    from PyObjCTools import AppHelper
    AppHelper.callAfter(apply)


def _t(en, zh):
    bundle = _locale_bundle()
    return bundle['messages'].get(en, zh if bundle['locale'] == 'zh-Hans' else en)


def _open_native_settings():
    """Open the independent native macOS Preferences window and live-apply changes."""
    if not HAS_COCOA:
        return
    from mdpreview_core import native_settings
    api = MarkdownAPI()

    def _broadcast_js(js):
        """Fire-and-forget JS dispatch on WKWebView so AppKit never blocks."""
        browser_instances = {}
        try:
            from webview.platforms.cocoa import BrowserView
            browser_instances = getattr(BrowserView, 'instances', {}) or {}
        except Exception:
            browser_instances = {}
        for win in list(getattr(webview, 'windows', []) or []):
            try:
                browser = browser_instances.get(getattr(win, 'uid', None))
                wv = getattr(browser, 'webview', None) if browser is not None else None
                if wv is not None and hasattr(wv, 'evaluateJavaScript_completionHandler_'):
                    wv.evaluateJavaScript_completionHandler_(js, None)
                else:
                    threading.Thread(target=win.evaluate_js, args=(js,), daemon=True).start()
            except Exception:
                pass

    def on_applied(section, patch):
        if section == 'ui' and 'show_word_count' in patch:
            mode = 'show' if patch['show_word_count'] else 'hidden'
            js = f"(()=>{{if(typeof window.__nativeOutlineSetCountMode==='function')window.__nativeOutlineSetCountMode({json.dumps(mode)});}})()"
            _broadcast_js(js)
            return
        if section != 'settings':
            return
        try:
            payload = json.dumps({'settings': api.get_settings(), 'patch': patch})
            js = (
                f"(()=>{{const d={payload};if(typeof appSettings==='object')Object.assign(appSettings,d.settings);"
                "if('font_size' in d.patch&&typeof applyFontSize==='function'){contentFontSize=d.settings.font_size;applyFontSize();}"
                "if('reading_font' in d.patch&&typeof applyReadingFont==='function')applyReadingFont();"
                "if('page_width' in d.patch&&typeof applyPageWidth==='function'){pageWidthPct=normalizePageWidthPct(d.settings.page_width/BASE_WIDTH*100);applyPageWidth();}"
                "if('language' in d.patch&&window.I18n){I18n.load().then(()=>{if(typeof applyStaticUiLanguage==='function')applyStaticUiLanguage();});}"
                "if('appearance' in d.patch&&window.applyChromeColor)setTimeout(applyChromeColor,200);"
                "})()"
            )
            _broadcast_js(js)
        except Exception:
            log_exception('broadcast native settings update failed')

    native_settings.show(
        get_settings=api.get_settings,
        set_settings=api.set_settings,
        get_output=api.get_output_settings,
        set_output=api.set_output_settings,
        on_applied=on_applied,
        translate=_t,
        version=_get_current_version(),
        icon_path=get_resource_path('app_icon.icns'),
        on_check_updates=lambda: _view_menu_handler.checkForUpdates_(None) if _view_menu_handler is not None else None,
    )


_TITLEBAR_STATE = {'overlay': False, 'height': 0}
_DRAG_STRIP_CLASS = []


def _drag_strip_class():
    """A transparent view that lets the window be dragged by the title bar area even though the page extends under it."""
    if _DRAG_STRIP_CLASS:
        return _DRAG_STRIP_CLASS[0]
    from AppKit import NSView

    class MdpTitlebarDragView(NSView):
        def mouseDownCanMoveWindow(self):
            return True

        def acceptsFirstMouse_(self, event):
            return True

        def mouseDown_(self, event):
            try:
                if event.clickCount() == 2:
                    self.window().performZoom_(None)      # double-click the title bar: zoom, as in any Mac app
                else:
                    self.window().performWindowDragWithEvent_(event)
            except Exception:
                pass

    _DRAG_STRIP_CLASS.append(MdpTitlebarDragView)
    return MdpTitlebarDragView


def _ensure_drag_strip(win, height):
    from AppKit import NSMakeRect
    frame = win.contentView().superview()
    strip = getattr(win, '_mdp_drag_strip', None)
    width = frame.frame().size.width
    top = frame.frame().size.height
    left = 76.0                                              # leave the traffic lights alone
    if strip is None or strip.superview() is None:
        strip = _drag_strip_class().alloc().initWithFrame_(NSMakeRect(left, top - height, max(0.0, width - left), height))
        strip.setAutoresizingMask_(2 | 8)                    # width-sizable, pinned to the top
        frame.addSubview_(strip)
        try:
            win._mdp_drag_strip = strip
        except Exception:
            pass
    strip.setFrame_(NSMakeRect(left, top - height, max(0.0, width - left), height))


def _begin_window_drag():
    """Main thread: start dragging the front window (used when the page's own top bar is grabbed)."""
    try:
        from AppKit import NSApplication
        from webview.platforms.cocoa import BrowserView
        ref = _get_target_window()
        browser = BrowserView.instances.get(ref.uid) if ref else None
        event = NSApplication.sharedApplication().currentEvent()
        if browser is not None and event is not None:
            browser.window.performWindowDragWithEvent_(event)
    except Exception:
        log_exception('window drag failed')


def _blend_titlebar(window):
    """Main thread only. Lets the page extend under a transparent title bar: the title bar takes the page's own colour
    (white / dark), with no grey strip and no hairline, in both the active and the inactive state."""
    try:
        from webview.platforms.cocoa import BrowserView
        browser = BrowserView.instances.get(window.uid)
        if browser is None:
            return
        win = browser.window
        win.setTitlebarAppearsTransparent_(True)
        if hasattr(win, 'setTitlebarSeparatorStyle_'):
            win.setTitlebarSeparatorStyle_(1)
        try:
            for view in win.contentView().superview().subviews():
                if view.className() == 'NSTitlebarContainerView':
                    layer = view.layer()
                    if layer is not None:
                        layer.setBackgroundColor_(None)
                    for sub in view.subviews():
                        if sub.className() == '_NSTitlebarDecorationView':
                            sub.setHidden_(True)
        except Exception:
            pass
        native_chrome = getattr(window, '_native_chrome_delegate', None)
        if native_chrome is not None:
            native_chrome.sync({'title': str(win.title() or 'mdCanvas')})
            return
        if not (win.styleMask() & (1 << 15)):
            win.setStyleMask_(win.styleMask() | (1 << 15))
        _TITLEBAR_STATE['overlay'] = True
        _ensure_drag_strip(win, max(1.0, win.frame().size.height - win.contentLayoutRect().size.height))
        _TITLEBAR_STATE['height'] = round(max(0.0, win.frame().size.height - win.contentLayoutRect().size.height))
    except Exception:
        log_exception('title bar blend failed')


def _set_represented_file(window, path):
    """标题栏文件图标（代理图标）：可拖出文件，⌘点击标题显示路径。"""
    if not HAS_COCOA or window is None:
        return
    def apply():
        try:
            from webview.platforms.cocoa import BrowserView
            browser = BrowserView.instances.get(window.uid)
            if browser is not None:
                browser.window.setRepresentedFilename_(path if path and os.path.isfile(path) else '')
                api = _window_apis.get(id(window))
                browser.window.setDocumentEdited_(bool(api and api.is_dirty))
                _blend_titlebar(window)
        except Exception:
            pass
    try:
        from PyObjCTools import AppHelper
        AppHelper.callAfter(apply)
    except Exception:
        pass


def _is_privacy_sensitive_user_path(path):
    """String-only check for macOS privacy-gated user folders; does not touch disk."""
    if not path:
        return False
    try:
        target = os.path.abspath(os.path.expanduser(path))
        protected_roots = [
            os.path.abspath(os.path.expanduser('~/Desktop')),
            os.path.abspath(os.path.expanduser('~/Documents')),
            os.path.abspath(os.path.expanduser('~/Downloads')),
        ]
        return any(target == root or target.startswith(root + os.sep) for root in protected_roots)
    except Exception:
        return False


def _default_save_directory(preferred=None):
    """Choose the save panel folder: last explicit choice, then Desktop, then Home.

    Do not preflight Desktop/Documents/Downloads with os.path.isdir/os.path.exists;
    those checks themselves can trigger macOS TCC prompts before the user acts.
    """
    candidates = []
    if preferred:
        candidates.append(preferred)
    try:
        cfg = load_config()
        if cfg.get('last_save_dir'):
            candidates.append(cfg.get('last_save_dir'))
        for recent_path in cfg.get('recent_files', [])[:10]:
            if recent_path:
                candidates.append(os.path.dirname(os.path.abspath(recent_path)))
    except Exception:
        pass
    candidates.append(os.path.expanduser('~/Desktop'))
    candidates.append(os.path.expanduser('~'))
    seen = set()
    for directory in candidates:
        try:
            directory = os.path.abspath(os.path.expanduser(directory))
            if directory in seen:
                continue
            seen.add(directory)
            if _is_privacy_sensitive_user_path(directory):
                return directory
            if os.path.isdir(directory):
                return directory
        except Exception:
            continue
    return os.path.expanduser('~')


def _remember_save_directory(path):
    if '--headless-export' in sys.argv:
        return
    if path:
        update_config({'last_save_dir': os.path.dirname(os.path.abspath(path))})


def _fsync_directory(directory):
    """Best-effort fsync for a directory after an atomic rename."""
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        pass


def _safe_write_text(path, content, encoding='utf-8'):
    raw = content.encode(encoding)
    if encoding == 'utf-16-le':
        raw = b'\xff\xfe' + raw
    elif encoding == 'utf-16-be':
        raw = b'\xfe\xff' + raw
    atomic_write(path, raw)


def _detect_text_encoding(path):
    """Detect a practical Markdown text encoding while preserving common BOMs."""
    with open(path, 'rb') as f:
        raw = f.read()
    if raw.startswith(b'\xef\xbb\xbf'):
        return raw.decode('utf-8-sig'), 'utf-8-sig'
    if raw.startswith(b'\xff\xfe') or raw.startswith(b'\xfe\xff'):
        # A UTF-16 BOM does not guarantee valid UTF-16 content (truncated or
        # byte-corrupted files). Fall back to the generic detectors rather than
        # crashing the viewer when a file with a UTF-16 BOM is unreadable.
        try:
            return raw.decode('utf-16'), 'utf-16-le' if raw.startswith(b'\xff\xfe') else 'utf-16-be'
        except UnicodeDecodeError:
            pass
    for enc in ('utf-8', 'gb18030', 'latin-1'):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace'), 'utf-8'


def _safe_read_text(path):
    """Read text file with encoding detection."""
    content, _ = _detect_text_encoding(path)
    return content


def _draft_key(path):
    label = os.path.abspath(path) if path else 'Untitled.md'
    return hashlib.sha256(label.encode('utf-8')).hexdigest()[:24]


def _write_draft(path, content, document_id=None, revision=0, baseline_digest=None):
    try:
        if document_id:
            DraftStore(DRAFT_DIR).write(path, document_id, revision, content, baseline_digest)
            return os.path.join(DRAFT_DIR, DraftStore.key(path, document_id) + '.json')
        # Compatibility with named drafts made by releases before 1.5.
        if not path:
            raise ValueError('Untitled drafts require document identity')
        destination = os.path.join(DRAFT_DIR, _draft_key(path) + '.md')
        _safe_write_text(destination, content)
        return destination
    except Exception:
        log_exception('write draft failed')
        return None


def _read_draft(path):
    """Read draft content if it exists. Returns (content, mtime) or (None, None)."""
    try:
        draft_path = os.path.join(DRAFT_DIR, _draft_key(path) + '.md')
        if os.path.exists(draft_path):
            content = _safe_read_text(draft_path)
            mtime = os.path.getmtime(draft_path)
            return content, mtime
    except Exception:
        log_exception('read draft failed')
    return None, None


def _check_draft_for_file(file_path, original, document_id=None):
    if not file_path:
        return None
    record = DraftStore(DRAFT_DIR).read(file_path, document_id)
    if record and record['content'] != original:
        return record['content']
    legacy, modified = _read_draft(file_path)
    if legacy is not None and legacy != original:
        try:
            if modified > os.path.getmtime(file_path):
                return legacy
        except FileNotFoundError:
            return legacy
    return None


def _edited_title(name, dirty):
    # Append the TextEdit-style Edited marker to a window title.
    return (name or 'mdCanvas') + (' - ' + _t('Edited', '已编辑') if dirty else '')


def _remove_draft(path, document_id=None):
    try:
        if document_id:
            DraftStore(DRAFT_DIR).remove(path, document_id)
        legacy = os.path.join(DRAFT_DIR, _draft_key(path) + '.md')
        if path and os.path.exists(legacy):
            os.remove(legacy)
    except Exception:
        log_exception('remove draft failed')


try:
    from AppKit import NSApplication, NSObject, NSAlert, NSColor, NSMutableAttributedString, NSImage
    from PyObjCTools import AppHelper
    import objc
    HAS_COCOA = True
except ImportError:
    HAS_COCOA = False


if HAS_COCOA:

    def _find_button_stack(view, depth=0):
        """Find the NSStackView holding an NSAlert's buttons (macOS 11+).

        NSAlert lays its buttons out vertically by default. macOS 11+ keeps
        them in an NSStackView inside the alert window; flipping that stack to
        horizontal (a public API) yields the TextEdit-style one-row button
        layout. Returns None on older macOS or if not found.
        """
        try:
            from AppKit import NSStackView, NSButton
            if depth > 8:
                return None
            subs = view.subviews()
            for i in range(subs.count()):
                sv = subs.objectAtIndex_(i)
                if isinstance(sv, NSStackView):
                    arr = sv.arrangedSubviews()
                    has_btn = any(isinstance(arr.objectAtIndex_(j), NSButton)
                                  for j in range(arr.count()))
                    if has_btn:
                        return sv
                found = _find_button_stack(sv, depth + 1)
                if found is not None:
                    return found
            return None
        except Exception:
            return None

    def _format_disclaimer(ext):
        # md / txt / html are written as plain text and match the preview
        # exactly, so they never need the experimental warning.
        if ext in ('md', 'txt', 'html'):
            return ''
        return _t('Experimental; output may differ from preview.', '实验性功能，输出效果可能与预览不同。')

    # Measured from a real Save panel on macOS 26 Tahoe at 2x retina:
    # the Where popup's left edge sits at x = 80pt from the accessory view's
    # left edge. Used to right-align the Format label and place the popup.
    _MEASURED_LABEL_WIDTH = 90.0

    def _measure_label_width():
        """Pixel position of the Where popup column in NSSavePanel.

        On macOS 26 Tahoe the system label column ends and the popup column
        begins at ~80pt from the accessory view's left edge (pixel-measured
        from a real Save dialog). This is the only knob we need: the popup
        starts at this x, and the Format label is right-aligned into
        0..label_w.
        """
        try:
            return float(_MEASURED_LABEL_WIDTH)
        except Exception:
            return 80.0

    def _layout_format_acc(acc, label, popup, disclaimer, ext, label_w=None):
        """Position Format row to match the historical v1.4.0/v1.4.2 geometry.

        v1.4.0 (no disclaimer): acc 360x64, label y=22, popup y=18.
        v1.4.2 (with disclaimer): acc 360x82, label y=42, popup y=38, disclaimer y=12.

        Those values produced visually balanced rows on prior macOS versions
        and remain the only known-working geometry. The label is now
        right-aligned into 0..label_w so the popup can start at label_w and
        line up with the Where popup above.
        """
        from AppKit import NSMakeRect, NSRightTextAlignment
        if label_w is None:
            label_w = _measure_label_width()
        has = bool(_format_disclaimer(ext))
        if has:
            acc_h = 82.0
            ly = 42.0
            py = 38.0
            dy = 12.0
        else:
            acc_h = 64.0
            ly = 22.0
            py = 18.0
            dy = None
        acc_w = acc.frame().size.width
        popup_w = max(120.0, acc_w - label_w - 20.0)
        try:
            label.setAlignment_(NSRightTextAlignment)
        except Exception:
            pass
        label.setFrame_(NSMakeRect(0, ly, label_w - 4.0, 20))
        popup.setFrame_(NSMakeRect(label_w, py, popup_w, 25))
        if has:
            disclaimer.setFrame_(NSMakeRect(label_w, dy, popup_w, 18))
            disclaimer.setHidden_(False)
        else:
            disclaimer.setHidden_(True)
        acc.setFrame_(NSMakeRect(0, 0, acc_w, acc_h))

    def _layout_output_controls(holder, ext):
        from AppKit import NSMakeRect
        acc = holder['acc']
        rows = holder.get('output_controls', [])
        visible = [row for row in rows if ext in row[3]]
        if not rows:
            return
        disc = holder['disclaimer']
        has_disc = bool(_format_disclaimer(ext))
        base_h = 82.0 if has_disc else 64.0
        row_step = 28.0
        total_h = base_h + len(visible) * row_step
        label = holder['label']
        popup = holder['popup']
        lf = label.frame()
        pf = popup.frame()
        width = acc.frame().size.width
        ly = total_h - (40.0 if has_disc else 42.0)
        py = total_h - (44.0 if has_disc else 46.0)
        label.setFrame_(NSMakeRect(lf.origin.x, ly, lf.size.width, lf.size.height))
        popup.setFrame_(NSMakeRect(pf.origin.x, py, pf.size.width, pf.size.height))
        base_y = 34.0 if has_disc else 12.0
        for row in rows:
            key, r_label, control, formats, choices = row
            hidden = row not in visible
            r_label.setHidden_(hidden); control.setHidden_(hidden)
            if not hidden:
                y = base_y + (len(visible) - visible.index(row) - 1) * row_step
                r_label.setFrame_(NSMakeRect(0, y + 3, holder['label_w'] - 4, 20))
                control.setFrame_(NSMakeRect(holder['label_w'], y, width - holder['label_w'] - 20, 25))
        if has_disc:
            disc.setFrame_(NSMakeRect(holder['label_w'], 12.0, max(80, width - holder['label_w'] - 16), 18))
            disc.setHidden_(False)
        else:
            disc.setHidden_(True)
        acc.setFrame_(NSMakeRect(0, 0, width, total_h))

    def _make_output_controls(holder):
        from AppKit import NSPopUpButton, NSButton, NSTextField, NSSwitchButton, NSMakeRect, NSRightTextAlignment
        from mdpreview_core.export.settings import CHOICES
        specs = [('paper',_t('Paper','纸张'),('pdf',)), ('margins',_t('Margins','边距'),('pdf',)), ('font',_t('Font size','字号'),('pdf',)),
                 ('pdf_layout',_t('PDF layout','PDF 布局'),('pdf',)), ('page_numbers',_t('Page numbers','页码'),('pdf',)),
                 ('show_urls',_t('Show links','显示链接'),('pdf',)), ('hide_frontmatter',_t('Hide metadata','隐藏元数据'),('pdf','html','png')),
                 ('h1_new_page',_t('Start heading 1 on new page','一级标题另页'),('pdf',)), ('png_width',_t('PNG width','PNG 宽度'),('png',))]
        names = {'auto':_t('Auto','自动'),'a4':'A4','letter':'Letter','narrow':_t('Narrow','窄'),'normal':_t('Normal','标准'),'wide':_t('Wide','宽'),
                 'small':_t('Small','小'),'large':_t('Large','大'),'paged':_t('Paged','分页'),'continuous':_t('Continuous long page','连续长页'),
                 'original':_t('Current width','当前宽度'),'mobile':_t('Phone','手机')}
        values = MarkdownAPI().get_output_settings()
        rows = []
        for key, title, formats in specs:
            label = NSTextField.labelWithString_(title)
            label.setAlignment_(NSRightTextAlignment)
            choices = CHOICES.get(key)
            if choices:
                control = NSPopUpButton.alloc().initWithFrame_(NSMakeRect(0,0,240,25))
                for value in choices: control.addItemWithTitle_(names[value])
                control.selectItemAtIndex_(choices.index(values[key]))
            else:
                control = NSButton.alloc().initWithFrame_(NSMakeRect(0,0,240,25))
                control.setButtonType_(NSSwitchButton); control.setTitle_(title); control.setState_(int(values[key]))
                label.setStringValue_('')   # the label column is narrow; a checkbox carries its own title so it is never cut off
            holder['acc'].addSubview_(label); holder['acc'].addSubview_(control)
            rows.append((key,label,control,formats,choices))
        holder['output_controls'] = rows

    class _FormatPopupActions(NSObject):
        """Action target for the save panel's format popup: switches the panel's
        allowed file type and renames the file field's extension."""

        def initWithHolder_(self, holder):
            self = objc.super(_FormatPopupActions, self).init()
            self._holder = holder
            return self

        def formatChanged_(self, sender):
            try:
                h = self._holder or {}
                idx = sender.indexOfSelectedItem()
                formats = h.get('formats', [])
                if idx < 0 or idx >= len(formats):
                    return
                ext = formats[idx][1]
                acc = h.get('acc')
                label = h.get('label')
                popup = h.get('popup')
                disclaimer = h.get('disclaimer')
                label_w = h.get('label_w')
                if acc is not None and label is not None and popup is not None and disclaimer is not None:
                    try:
                        _layout_format_acc(acc, label, popup, disclaimer, ext, label_w)
                        _layout_output_controls(h, ext)
                        panel = h.get('panel')
                        if panel is not None:
                            try:
                                panel.contentView().layoutSubtreeIfNeeded_()
                            except Exception:
                                pass
                    except Exception:
                        pass
                panel = h.get('panel')
                if panel is not None:
                    try:
                        panel.setAllowedFileTypes_([ext])
                    except Exception:
                        pass
                    try:
                        nf = panel.nameField()
                        name = nf.stringValue() or ''
                        base = name.rsplit('.', 1)[0] if '.' in name else name
                        nf.setStringValue_(base + '.' + ext)
                    except Exception:
                        pass
            except Exception:
                log_exception('format popup changed failed')

    def _run_format_panel(holder, base_name, formats, title, name_label=None, prompt=None):
        """Native save panel with a format popup in its accessory view.

        Layout: the label column width is measured at runtime from a "Where:"
        NSTextField via sizeToFit(), then the popup is placed immediately after
        it. This aligns with the panel's built-in rows without hardcoding
        any per-macOS pixel values.

        Formats: list of (display_label, extension_key). On OK, holder gets
        'path' + 'format' (the extension key); on cancel, 'cancelled'; on
        failure, 'error'. 面板在主线程执行，等待用户完成，不设交互超时。
        """
        try:
            from AppKit import (NSSavePanel, NSPopUpButton, NSView, NSTextField,
                                NSMakeRect, NSColor, NSFont, NSOKButton)
            from PyObjCTools import AppHelper

            completed = threading.Event()

            def _do():
                try:
                    panel = NSSavePanel.savePanel()
                    panel.setTitle_(title)
                    if name_label:
                        try:
                            panel.setNameFieldLabel_(name_label)
                        except Exception:
                            pass
                    try:
                        panel.setPrompt_(prompt or title)
                    except Exception:
                        pass
                    panel.setCanCreateDirectories_(True)
                    try:
                        from Foundation import NSURL
                        panel.setDirectoryURL_(NSURL.fileURLWithPath_(_default_save_directory()))
                    except Exception:
                        pass

                    label_w = _measure_label_width()

                    # --- Format label (right-aligned in 0..label_w) ---
                    label = NSTextField.labelWithString_(_t('Format:', '格式：'))
                    label.setTextColor_(NSColor.secondaryLabelColor())

                    # --- Format popup (starts at label_w) ---
                    popup = NSPopUpButton.alloc().initWithFrame_(NSMakeRect(0, 0, 260, 25))
                    popup.setAutoresizingMask_(2)  # NSViewWidthSizable
                    for f in formats:
                        popup.addItemWithTitle_(f[0])

                    # --- Disclaimer (shown only for docx/png/pdf) ---
                    disclaimer = NSTextField.labelWithString_(_format_disclaimer(formats[0][1]))
                    disclaimer.setTextColor_(NSColor.tertiaryLabelColor())
                    try:
                        disclaimer.setFont_(NSFont.systemFontOfSize_(11))
                    except Exception:
                        pass
                    disclaimer.setAutoresizingMask_(2)

                    # --- Plain NSView as the accessory container ---
                    acc = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 360, 50))
                    _layout_format_acc(acc, label, popup, disclaimer, formats[0][1], label_w)
                    acc.addSubview_(label)
                    acc.addSubview_(popup)
                    acc.addSubview_(disclaimer)

                    holder['formats'] = formats
                    holder['panel'] = panel
                    holder['acc'] = acc
                    holder['label'] = label
                    holder['popup'] = popup
                    holder['disclaimer'] = disclaimer
                    holder['label_w'] = label_w
                    _make_output_controls(holder)
                    _layout_output_controls(holder, formats[0][1])

                    actions = _FormatPopupActions.alloc().initWithHolder_(holder)
                    popup.setTarget_(actions)
                    popup.setAction_('formatChanged:')

                    panel.setAccessoryView_(acc)
                    panel.setAllowedFileTypes_([formats[0][1]])
                    panel.setNameFieldStringValue_(base_name + '.' + formats[0][1])
                    if panel.runModal() == NSOKButton:
                        url = panel.URL()
                        if url:
                            holder['path'] = url.path()
                            idx = popup.indexOfSelectedItem()
                            holder['format'] = formats[idx][1] if 0 <= idx < len(formats) else formats[0][1]
                            options = {}
                            for key, label, control, supported, choices in holder['output_controls']:
                                if holder['format'] in supported:
                                    options[key] = choices[control.indexOfSelectedItem()] if choices else bool(control.state())
                            if not MarkdownAPI().set_output_settings(options)['success']:
                                holder['error'] = 'output-settings-write-failed'
                            return
                    holder['cancelled'] = True
                except Exception as e:
                    holder['error'] = str(e)
                finally:
                    completed.set()

            AppHelper.callAfter(_do)
            completed.wait()
        except Exception as e:
            holder['error'] = str(e)

    class _SavePromptActions(NSObject):
        """Action target for the custom save panel's controls.

        whereChanged_ handles the Where popup (common folders or Browse…),
        delete/cancel/saveClicked_ record the outcome and end the modal.
        """

        def initWithHolder_(self, holder):
            self = objc.super(_SavePromptActions, self).init()
            self._holder = holder
            return self

        def whereChanged_(self, sender):
            try:
                holder = self._holder or {}
                popup = sender
                title = popup.titleOfSelectedItem() or ''
                if title == _t('Browse…', '浏览…'):
                    from AppKit import NSOpenPanel, NSOKButton
                    panel = NSOpenPanel.openPanel()
                    panel.setTitle_(_t('Choose Folder', '选择文件夹'))
                    panel.setCanChooseFiles_(False)
                    panel.setCanChooseDirectories_(True)
                    panel.setAllowsMultipleSelection_(False)
                    panel.setCanCreateDirectories_(True)
                    if panel.runModal() == NSOKButton:
                        url = panel.URL()
                        if url:
                            directory = url.path()
                            holder['base_dir'] = directory
                            popup.addItemWithTitle_(os.path.basename(directory) or directory)
                            popup.selectItemWithTitle_(os.path.basename(directory) or directory)
                    return
                for t, d in holder.get('dirs', []):
                    if t == title:
                        holder['base_dir'] = d
                        return
            except Exception:
                log_exception('save panel where action failed')

        def deleteClicked_(self, sender):
            try:
                holder = self._holder or {}
                holder['action'] = 'delete'
                panel = holder.get('panel')
                if panel is not None:
                    panel.orderOut_(None)
                try:
                    from AppKit import NSApp
                    NSApp.stopModalWithCode_(2)
                except Exception:
                    pass
            except Exception:
                log_exception('save panel delete action failed')

        def cancelClicked_(self, sender):
            try:
                holder = self._holder or {}
                holder['action'] = 'cancel'
                panel = holder.get('panel')
                if panel is not None:
                    panel.orderOut_(None)
                try:
                    from AppKit import NSApp
                    NSApp.stopModalWithCode_(0)
                except Exception:
                    pass
            except Exception:
                log_exception('save panel cancel action failed')

        def saveClicked_(self, sender):
            try:
                holder = self._holder or {}
                name = ''
                directory = holder.get('base_dir') or _default_save_directory()
                field = holder.get('name_field')
                if field is not None:
                    name = (field.stringValue() or '').strip()
                if not name:
                    name = 'untitled'
                if not name.lower().endswith('.md'):
                    name += '.md'
                holder['path'] = os.path.join(directory, name)
                holder['action'] = 'save'
                panel = holder.get('panel')
                if panel is not None:
                    panel.orderOut_(None)
                try:
                    from AppKit import NSApp
                    NSApp.stopModalWithCode_(1)
                except Exception:
                    pass
            except Exception:
                log_exception('save panel save action failed')


def _pdf_to_a4_longpage(src_path, dst_path):
    """连续 PDF 缩至 A4 宽度，超过 14000pt 分段并原子保存。"""
    from Foundation import NSURL
    from Quartz import (CGPDFDocumentCreateWithURL, CGPDFDocumentGetPage,
                        CGPDFPageGetBoxRect, CGPDFContextCreateWithURL,
                        CGContextDrawPDFPage, CGPDFContextBeginPage,
                        CGPDFContextEndPage, CGPDFContextClose,
                        CGContextSaveGState, CGContextRestoreGState,
                        CGContextScaleCTM, CGContextTranslateCTM,
                        CGRectMake, kCGPDFMediaBox)
    A4_W = 595.28  # A4 portrait width in points
    M = 36.0  # side margins
    src = CGPDFDocumentCreateWithURL(NSURL.fileURLWithPath_(src_path))
    if src is None:
        raise ValueError('cannot open source pdf')
    page = CGPDFDocumentGetPage(src, 1)
    r = CGPDFPageGetBoxRect(page, kCGPDFMediaBox)
    src_w, src_h = r.size.width, r.size.height
    if src_w <= 0 or src_h <= 0:
        raise ValueError('bad source page size')
    pw = A4_W - 2 * M
    sx = min(1.0, pw / src_w)
    import math
    import struct
    from Foundation import NSMutableData, NSData
    from Quartz import CGDataConsumerCreateWithCFData, CGPDFContextCreate, kCGPDFContextMediaBox
    content_h = src_h * sx
    segment_h = 14000 - 2 * M
    count = max(1, math.ceil(content_h / segment_h))
    data = NSMutableData.data()
    ctx = CGPDFContextCreate(CGDataConsumerCreateWithCFData(data), None, None)
    if ctx is None:
        raise ValueError('cannot create output pdf context')
    for index in range(count):
        page_h = min(segment_h, content_h-index*segment_h) + 2*M
        box = struct.pack('dddd', 0, 0, A4_W, page_h)
        CGPDFContextBeginPage(ctx, {kCGPDFContextMediaBox: NSData.dataWithBytes_length_(box, len(box))})
        CGContextSaveGState(ctx)
        from Quartz import CGContextClipToRect
        CGContextClipToRect(ctx, CGRectMake(M, M, A4_W-2*M, page_h-2*M))
        CGContextScaleCTM(ctx, sx, sx)
        CGContextTranslateCTM(ctx, M/sx, (page_h-M+index*segment_h)/sx-src_h)
        CGContextDrawPDFPage(ctx, page)
        CGContextRestoreGState(ctx)
        CGPDFContextEndPage(ctx)
    CGPDFContextClose(ctx)
    atomic_write(dst_path, bytes(data))
    return count


_pending_link_hashes = {}


class MarkdownAPI:
    def __init__(self, file_path=None):
        self.document_id = str(uuid.uuid4())
        self.revision = 0
        self.saved_revision = 0
        self._session_lock = threading.RLock()
        self._save_lock = threading.Lock()
        self._output_lock = threading.Lock()
        self._output_completion = None
        self.file_path = file_path
        self.pending_hash = _pending_link_hashes.pop(os.path.realpath(file_path), '') if file_path else ''
        self.cached_content = ''  # JS pushes content here periodically
        self.file_content = ''    # Last known file content
        self.window = None        # Set after window creation
        self.presentation_pending = HAS_COCOA
        self.is_dirty = False     # JS-maintained dirty flag
        self.is_untitled = not file_path  # True for blank "New File" documents
        self.read_error = None
        self.recovery_conflict = False
        self.deleted_on_disk = False
        self.encoding = 'utf-8'    # Preserve the source file encoding on save
        self.baseline_stamp = None
        self.close_confirmed = False  # True after the user explicitly chooses to close

    def _record_baseline_stat(self, path):
        from mdpreview_core.watcher import watcher
        if path and self.window:
            self.baseline_stamp = watcher.watch(id(self), path, self._external_change)
        else:
            self.baseline_stamp = watcher.stamp(path) if path else None

    def quit_prompt_started(self, document_id=None):
        """The window received the quit question; from here on only the person's answer is awaited."""
        if document_id and document_id != self.document_id:
            return False
        if _quit_confirmation_queue and _quit_confirmation_queue[0] is self:
            _cancel_quit_ack()
        return True

    def finish_quit_document(self, approved, document_id=None):
        if document_id and document_id != self.document_id:
            return False
        _finish_quit_confirmation(self, bool(approved))
        return True

    def read_image_for_export(self, src, document_id=None):
        if document_id and document_id != self.document_id:
            return {'success': False, 'error': 'Document changed'}
        try:
            return {'success': True, 'data': export_image(self.file_path, src)}
        except (OSError, ValueError) as exc:
            return {'success': False, 'error': str(exc)}

    def selftest_paths(self):
        if '--selftest-integrity' not in sys.argv or not os.environ.get('MDPREVIEW_DATA_DIR'):
            raise PermissionError('Native test mode is disabled')
        return {'html': os.path.join(APP_SUPPORT_DIR, 'export.html'),
                'pdf': os.path.join(APP_SUPPORT_DIR, 'export.pdf')}

    def native_integrity_completed(self, result):
        self.selftest_paths()
        if '--selftest-window-report' in sys.argv:
            _write_ui_timeout_report(self.window, 0)
        _safe_write_text(os.path.join(APP_SUPPORT_DIR, 'native-result.json'), json.dumps(result))
        if result.get('success'):
            AppHelper.callAfter(lambda: NSApplication.sharedApplication().terminate_(None))
        else:
            os._exit(4)
        return True

    def log_js_error(self, scope, what, stack):
        """仅记录白名单诊断字段；不信任前端传入的文本或原始堆栈。"""
        try:
            safe_scope = scope if isinstance(scope, str) and scope in ('bridge', 'window', 'promise') else 'unknown'
            safe_what = 'unhandled' if safe_scope == 'promise' else 'error'
            if (safe_scope == 'bridge' and isinstance(what, str) and not what.startswith('_')
                    and what in MarkdownAPI.__dict__ and callable(MarkdownAPI.__dict__[what])):
                safe_what = what
            payload = {}
            if isinstance(stack, str) and len(stack) <= 16384:
                try:
                    payload = json.loads(stack)
                except (ValueError, RecursionError):
                    pass
            if not isinstance(payload, dict):
                payload = {}
            types = ('Error', 'TypeError', 'RangeError', 'ReferenceError', 'SyntaxError', 'URIError', 'EvalError', 'AggregateError')
            error_type = payload.get('type') if payload.get('type') in types else 'Error'
            script_pattern = re.compile(r'(?:app\.js|(?:frontend|vendor)/[A-Za-z0-9_./-]+\.js)')
            frames = []
            raw_frames = payload.get('frames', [])
            for frame in raw_frames[:16] if isinstance(raw_frames, list) else []:
                if not isinstance(frame, dict):
                    continue
                file, line, column = frame.get('file'), frame.get('line'), frame.get('column')
                if (isinstance(file, str) and script_pattern.fullmatch(file) is not None and type(line) is int and type(column) is int
                        and 0 <= line <= 9999999 and 0 <= column <= 9999999):
                    frames.append({'file': file, 'line': line, 'column': column})
            message = '[js] ' + json.dumps({'scope': safe_scope, 'what': safe_what,
                                           'type': error_type, 'frames': frames}, separators=(',', ':'))
            logging.error('%s', message.encode('utf-8')[:4096].decode('utf-8', errors='ignore'))
            return True
        except Exception:
            return False

    def document_presented(self, document_id):
        """Invalidate a replaced document, including resident-window opens."""
        if document_id != self.document_id or not HAS_COCOA or self.window is None:
            return False
        def repaint():
            if document_id != self.document_id:
                return
            try:
                from webview.platforms.cocoa import BrowserView
                window = self.window
                if self.presentation_pending:
                    self.presentation_pending = False
                    self.window.show()
                # Cocoa's show() queues makeKeyAndOrderFront_ with callAfter.
                # Queue the invalidation after it, rather than checking
                # visibility while the window is still hidden.
                def invalidate():
                    if document_id != self.document_id or self.window is not window:
                        return
                    try:
                        browser = BrowserView.instances.get(window.uid)
                        if browser is not None and browser.window.isVisible():
                            browser.webview.setNeedsLayout_(True)
                            browser.webview.layoutSubtreeIfNeeded()
                            browser.webview.setNeedsDisplay_(True)
                            browser.window.displayIfNeeded()
                    except Exception:
                        log_exception('document repaint failed')
                AppHelper.callAfter(invalidate)
            except Exception:
                log_exception('document repaint failed')
        from PyObjCTools import AppHelper
        AppHelper.callAfter(repaint)
        return True

    def startup_ready(self, ms):
        """只记录首次首屏；更新启动仅回执版本和 PID。"""
        # A prepared hidden WKWebView may suspend both animation frames and
        # timers. Present natively on the completed-render bridge handshake,
        # without making the first visible window depend on a JS timer.
        if self.presentation_pending:
            self.document_presented(self.document_id)
        if _UI_READY.is_set():
            return
        try:
            from mdpreview_core.diagnostics import record
            elapsed = (time.monotonic() - _PROCESS_START) * 1000
            record('startup', milliseconds=elapsed)
            logging.info('[startup] process to first screen: %dms; JS: %dms', int(elapsed), int(ms))
        except Exception:
            pass
        _UI_READY.set()
        if '--update-ready' in sys.argv:
            try:
                from pathlib import Path
                from mdpreview_core.update_storage import private_write
                marker = Path(sys.argv[sys.argv.index('--update-ready') + 1])
                roots = (Path(os.path.abspath(UPDATE_PRIVATE_DIR)), Path(os.path.abspath(UPDATE_STAGING_DIR)))
                if not marker.is_absolute() or not any(marker.is_relative_to(root) for root in roots):
                    raise ValueError('unsafe-ready-marker')
                private_write(marker, {'pid': os.getpid(), 'version': _get_current_version(), 'success': True})
            except Exception:
                log_exception('ready marker failed')
        _update_scheduler_resume.set()
        return True

    def get_initial_content(self):
        _set_represented_file(self.window, self.file_path)
        cfg = load_config()
        preferences = self.get_settings()
        page_width = preferences['page_width']
        if preferences['appearance'] != 'system':
            _apply_appearance(preferences['appearance'])
        from mdpreview_core.reading_state import position_key
        positions = cfg.get('reading_positions')
        position = positions.get(position_key(self.file_path), {}) if self.file_path and isinstance(positions, dict) else {}
        if not isinstance(position, dict):
            position = {}
        base = {'i18n': _locale_bundle(), 'readingPosition': position, 'pageWidth': page_width, 'settings': preferences, 'fontSize': preferences['font_size'],
                'hash': self.pending_hash, 'isZh': _is_chinese_locale() if preferences['language'] == 'system' else preferences['language'].startswith('zh'),
                'documentId': self.document_id, 'revision': self.revision,
                'recoverableDrafts': [draft for draft in DraftStore(DRAFT_DIR).recoverable()
                                      if draft['documentId'] not in {api.document_id for api in _window_apis.values()}]}
        if self.file_path:
            try:
                self._record_baseline_stat(self.file_path)
                content, encoding = _detect_text_encoding(self.file_path)
                self.read_error = None
                self.recovery_conflict = False
                self.encoding = encoding
                self.file_content = content
                # Check for a newer draft (unsaved changes from a previous session)
                draft_content = _check_draft_for_file(self.file_path, content, self.document_id)
                if draft_content is not None:
                    # Draft is newer and different — load it so the user
                    # doesn't lose unsaved work from a crash/quit.
                    self.cached_content = draft_content
                    self.is_dirty = True
                    self.saved_revision = -1
                    record = DraftStore(DRAFT_DIR).read(self.file_path, self.document_id)
                    if record and record.get('baselineHash'):
                        self.recovery_conflict = record['baselineHash'] != hashlib.sha256(content.encode('utf-8')).hexdigest()
                    add_recent_file(self.file_path)
                    return {**base, 'path': self.file_path, 'content': draft_content,
                            'encoding': encoding, 'draftRecovered': True, 'externalConflict': self.recovery_conflict}
                self.cached_content = content
                self.is_dirty = False
                self.saved_revision = self.revision
                add_recent_file(self.file_path)
                return {**base, 'path': self.file_path, 'content': content, 'encoding': encoding}
            except Exception as e:
                log_exception('read file failed')
                self.read_error = str(e)
                return {**base, 'path': self.file_path, 'content': '', 'readError': str(e), 'encoding': self.encoding}
        else:
            return {**base, 'path': 'Untitled.md', 'content': self.cached_content if self.is_dirty else '', 'encoding': self.encoding,
                    'draftRecovered': self.is_dirty}

    def store_content(self, content, revision=None, document_id=None):
        with self._session_lock:
            if document_id and document_id != self.document_id:
                return {'success': False, 'stale': True}
            revision = self.revision + 1 if revision is None else int(revision)
            if revision < self.revision:
                return {'success': False, 'stale': True, 'revision': self.revision}
            self.revision = revision
            self.cached_content = content
            self.is_dirty = revision > self.saved_revision or content != self.file_content
            if self.is_dirty and not _write_draft(self.file_path, content, self.document_id, revision, hashlib.sha256(self.file_content.encode('utf-8')).hexdigest()):
                return {'success': False, 'error': 'draft-write-failed'}
            return {'success': True, 'revision': revision, 'documentId': self.document_id}

    def discard_draft(self):
        with self._session_lock:
            _remove_draft(self.file_path, self.document_id)
            self.is_dirty = False
        return True

    def recover_untitled(self, document_id):
        with self._session_lock:
            if not self.is_untitled or self.is_dirty:
                return {'success': False, 'error': 'Close or save the current document first'}
            if any(api is not self and api.document_id == document_id for api in _window_apis.values()):
                return {'success': False, 'error': 'This draft is already open'}
            record = DraftStore(DRAFT_DIR).read(None, document_id)
            if not record:
                return {'success': False, 'error': 'Draft not found'}
            self.document_id = document_id
            self.revision = record['revision']
            self.saved_revision = -1
            self.cached_content = record['content']
            self.is_dirty = True
            return {'success': True, 'data': self.get_initial_content()}

    def set_dirty(self, dirty, revision=None, document_id=None):
        with self._session_lock:
            if document_id and document_id != self.document_id:
                return False
            if revision is not None:
                if int(revision) < self.revision:
                    return False
                self.revision = int(revision)
                if not dirty and self.revision > self.saved_revision:
                    # Only save_file is allowed to acknowledge a revision.
                    return False
            self.is_dirty = bool(dirty)
            try:
                if self.window:
                    name = os.path.basename(self.file_path) if self.file_path else 'mdCanvas'
                    self.window.set_title(_edited_title(name, self.is_dirty) if self.file_path else name)
                    _set_represented_file(self.window, self.file_path)
            except Exception:
                log_exception('set dirty title failed')
            return True

    def read_clipboard(self):
        """Read the best available clipboard flavor for 'Paste as Markdown'.

        A copy operation normally puts several flavors of the same content on
        the pasteboard. Priority: text/markdown (zero-loss) > HTML (convert
        via turndown) > plain text (insert as-is). RTF-only content (e.g. some
        native apps) intentionally falls back to plain text in v1.

        Called from JS on paste; the pywebview JS bridge runs on a background
        thread, and reading the general pasteboard there is safe on modern
        macOS. Returns {'format': 'markdown'|'html'|'text'|'none', 'content': str,
        'plain': str}. `plain` is the best plain-text flavor, included so JS can
        tell rich HTML/Markdown apart from an app's plain-text HTML wrapper.
        """
        try:
            from AppKit import NSPasteboard
        except Exception:
            return {'format': 'none', 'content': '', 'plain': ''}
        try:
            pb = NSPasteboard.generalPasteboard()
            types = [str(t) for t in (pb.types() or [])]
            if not types:
                return {'format': 'none', 'content': '', 'plain': ''}

            def _get(t):
                val = pb.stringForType_(t)
                return str(val) if val is not None else ''

            plain = ''
            for t in ('public.utf8-plain-text', 'public.plain-text', 'public.text', 'NSStringPboardType'):
                if t in types:
                    plain = _get(t)
                    if plain:
                        break

            for t in ('text/markdown', 'public.markdown', 'net.daringfireball.markdown'):
                if t in types and _get(t):
                    return {'format': 'markdown', 'content': _get(t), 'plain': plain}
            for t in ('public.html', 'text/html', 'com.microsoft.word.html'):
                if t in types and _get(t):
                    return {'format': 'html', 'content': _get(t), 'plain': plain}
            if plain:
                return {'format': 'text', 'content': plain, 'plain': plain}
            return {'format': 'none', 'content': '', 'plain': ''}
        except Exception:
            log_exception('read clipboard failed')
            return {'format': 'none', 'content': '', 'plain': ''}

    def _cancel_document_output(self):
        if self._output_completion is not None:
            self._output_completion.close()
        self._reload_candidate = None

    def reset_to_untitled(self):
        """Turn the current window into a blank Untitled document without closing it.

        Used when the user closes the last open document window but is not
        quitting the app. The window stays alive as a blank document so Finder
        double-click and Dock reopen can reuse/create windows without a cold
        start.
        """
        try:
            self._cancel_document_output()
            from mdpreview_core.watcher import watcher
            watcher.remove(id(self))
            if self.file_path:
                with _state_lock:
                    _opened_files.discard(os.path.abspath(self.file_path))
            self.document_id = str(uuid.uuid4())
            self.pending_hash = ''
            self.revision = 0
            self.saved_revision = 0
            self.encoding = 'utf-8'
            self.read_error = None
            self.recovery_conflict = False
            self.deleted_on_disk = False
            self.baseline_stamp = None
            self.file_path = None
            self.is_untitled = True
            self.is_dirty = False
            self.cached_content = ''
            self.file_content = ''
            self.close_confirmed = False
            if self.window:
                self.window.set_title('mdCanvas')
                _set_represented_file(self.window, None)
        except Exception:
            log_exception('reset to untitled failed')
        return True

    def _has_external_save_conflict(self, path):
        if not path or self.is_untitled or not self.file_path:
            return False
        if os.path.realpath(path) != os.path.realpath(self.file_path) or not os.path.exists(path):
            return False
        if self.recovery_conflict:
            return True
        # mtime/size are not proof of equality (sync tools may preserve both).
        disk_content, _ = _detect_text_encoding(path)
        return disk_content != self.file_content

    def save_file(self, path, content, force=False, revision=None, document_id=None):
        with self._save_lock:
            try:
                with self._session_lock:
                    identity = self.document_id
                    if document_id and document_id != identity:
                        return {'success': False, 'stale': True, 'error': 'Document changed'}
                    save_revision = self.revision if revision is None else int(revision)
                    if save_revision < self.saved_revision:
                        return {'success': False, 'stale': True, 'error': 'Older save snapshot'}
                    previous_path = self.file_path
                    if previous_path and not self.is_untitled and os.path.realpath(path) == os.path.realpath(previous_path) and not os.path.exists(path):
                        return {'success': False, 'deleted': True, 'error': 'use-save-as'}
                    if self.read_error and previous_path and os.path.realpath(path) == os.path.realpath(previous_path):
                        return {'success': False, 'error': 'Original file could not be read; use Save As to a new path'}
                    encoding = self.encoding or 'utf-8'
                    if not force and self._has_external_save_conflict(path):
                        return {'success': False, 'conflict': True, 'path': path,
                                'message': 'The file has changed on disk.'}
                _safe_write_text(path, content, encoding=encoding)
                with self._session_lock:
                    if identity != self.document_id:
                        return {'success': False, 'stale': True, 'error': 'Document changed during save'}
                    self._reload_candidate = None
                    self.file_path = path
                    self.file_content = content
                    self.saved_revision = save_revision
                    if self.revision <= save_revision:
                        self.revision = save_revision
                        self.cached_content = content
                    self.is_dirty = self.revision > save_revision or self.cached_content != content
                    self.is_untitled = False
                    self.recovery_conflict = False
                    self.deleted_on_disk = False
                    self._record_baseline_stat(path)
                    _remove_draft(previous_path, identity)
                    if previous_path != path:
                        _remove_draft(path, identity)
                    if self.is_dirty:
                        _write_draft(path, self.cached_content, identity, self.revision, hashlib.sha256(content.encode('utf-8')).hexdigest())
                    with _state_lock:
                        if previous_path: _opened_files.discard(os.path.abspath(previous_path))
                        _opened_files.add(os.path.abspath(path))
                add_recent_file(path)
                _remember_save_directory(path)
                return {'success': True, 'encoding': encoding, 'revision': save_revision,
                        'documentId': identity, 'dirty': self.is_dirty}
            except Exception as exc:
                log_exception('save file failed')
                return {'success': False, 'error': str(exc)}

    def _prepare_moved_draft(self, new_path, write_draft):
        """Protect existing recovery data while preparing a destination draft."""
        store = DraftStore(DRAFT_DIR)
        with store.lock:
            record = store.read(new_path, self.document_id)
            draft_path = os.path.join(DRAFT_DIR, store.key(new_path, self.document_id) + '.json')
            if ((record is not None and record.get('documentId') != self.document_id)
                    or (record is None and os.path.lexists(draft_path))):
                return _t('A different recovery draft already exists for the destination.',
                          '目标位置已有其他恢复草稿。')
            if write_draft and not _write_draft(
                    new_path, self.cached_content, self.document_id, self.revision,
                    hashlib.sha256(self.file_content.encode('utf-8')).hexdigest()):
                return _t('Draft could not be saved. Keep this window open and retry saving.',
                          '草稿无法保存。请保持此窗口打开并重试保存。')
        return None

    def rename_document(self, new_name):
        """Rename the current document on disk without losing state or overwriting."""
        import shutil
        if not isinstance(new_name, str):
            return {'success': False, 'error': _t('Rename failed.', '重命名失败。')}
        new_name = new_name.strip()
        if (not new_name or new_name in ('.', '..')
                or '/' in new_name or os.sep in new_name
                or ':' in new_name or '\x00' in new_name):
            return {'success': False, 'error': _t('Rename failed.', '重命名失败。')}
        with self._save_lock:
            try:
                with self._session_lock:
                    old_path = self.file_path
                    if not old_path or self.is_untitled or not os.path.exists(old_path):
                        return {'success': False, 'error': _t('Save the document before renaming.', '请先保存文档再重命名。')}
                    cur_dir = os.path.dirname(os.path.abspath(old_path))
                    new_path = os.path.join(cur_dir, new_name)
                    if os.path.dirname(os.path.abspath(new_path)) != os.path.abspath(cur_dir):
                        return {'success': False, 'error': _t('Rename failed.', '重命名失败。')}
                    if os.path.abspath(old_path) == os.path.abspath(new_path):
                        return {'success': True, 'path': old_path}
                    if os.path.exists(new_path):
                        try:
                            if not os.path.samefile(old_path, new_path):
                                return {'success': False, 'error': _t(
                                    f'A file named “{new_name}” already exists here.',
                                    f'当前位置已存在名为 “{new_name}” 的文件。')}
                        except OSError:
                            return {'success': False, 'error': _t(
                                f'A file named “{new_name}” already exists here.',
                                f'当前位置已存在名为 “{new_name}” 的文件。')}
                    identity = self.document_id
                    draft_error = self._prepare_moved_draft(new_path, self.is_dirty)
                    if draft_error:
                        return {'success': False, 'error': draft_error}
                    if os.path.exists(new_path):
                        tmp_path = os.path.join(cur_dir, f'.mdp-rename-{os.getpid()}-{new_name}')
                        os.rename(old_path, tmp_path)
                        try:
                            os.rename(tmp_path, new_path)
                        except Exception:
                            try:
                                os.rename(tmp_path, old_path)
                            except OSError:
                                pass
                            raise
                    else:
                        shutil.move(old_path, new_path)
                    self.file_path = new_path
                    self._record_baseline_stat(new_path)
                    if DraftStore.key(old_path, identity) != DraftStore.key(new_path, identity):
                        _remove_draft(old_path, identity)
                    with _state_lock:
                        _opened_files.discard(os.path.abspath(old_path))
                        _opened_files.add(os.path.abspath(new_path))
                add_recent_file(new_path)
                _remember_save_directory(new_path)
                return {'success': True, 'path': new_path}
            except Exception as exc:
                log_exception('rename document failed')
                return {'success': False, 'error': str(exc)}

    def move_document(self, dest_dir, save_first=False):
        """Move the current document to another folder with conflict protection."""
        import shutil
        with self._save_lock:
            try:
                with self._session_lock:
                    old_path = self.file_path
                    if not old_path or self.is_untitled or not os.path.exists(old_path):
                        return {'success': False, 'error': _t('Save the document before moving.', '请先保存文档再移动。')}
                    if not os.path.isdir(dest_dir):
                        return {'success': False, 'error': _t('Destination folder does not exist.', '目标文件夹不存在。')}
                    filename = os.path.basename(old_path)
                    new_path = os.path.join(dest_dir, filename)
                    if os.path.realpath(os.path.dirname(os.path.abspath(old_path))) == os.path.realpath(dest_dir):
                        return {'success': True, 'path': old_path, 'noop': True}
                    if os.path.exists(new_path):
                        return {'success': False, 'error': _t(
                            f'A file named “{filename}” already exists here.',
                            f'目标文件夹已存在名为 “{filename}” 的文件。')}
                    identity = self.document_id
                    encoding = self.encoding or 'utf-8'
                    content_to_save = self.cached_content if self.cached_content is not None else self.file_content
                    was_dirty = bool(self.is_dirty)
                    draft_error = self._prepare_moved_draft(new_path, was_dirty and not save_first)
                    if draft_error:
                        return {'success': False, 'error': draft_error}
                    if save_first and was_dirty:
                        _safe_write_text(old_path, content_to_save or '', encoding=encoding)
                    shutil.move(old_path, new_path)
                    self.file_path = new_path
                    if save_first and was_dirty:
                        self.file_content = content_to_save or ''
                        self.saved_revision = self.revision
                        self.is_dirty = False
                    self._record_baseline_stat(new_path)
                    _remove_draft(old_path, identity)
                    with _state_lock:
                        _opened_files.discard(os.path.abspath(old_path))
                        _opened_files.add(os.path.abspath(new_path))
                add_recent_file(new_path)
                _remember_save_directory(new_path)
                return {'success': True, 'path': new_path, 'dirty': self.is_dirty}
            except Exception as exc:
                log_exception('move document failed')
                return {'success': False, 'error': str(exc)}

    def save_as_choose(self, default_name=''):
        """Save As with a native format popup (md/html/pdf/txt).

        Returns {'success': True, 'path': ..., 'format': 'md'|'html'|'pdf'|'txt'}
        or {'success': False, 'cancelled': True}. The caller (JS) decides the
        content per format and writes it via export_as_write.
        """
        if not HAS_COCOA:
            return {'success': False, 'error': 'Cocoa not available'}
        if not _format_panel_lock.acquire(blocking=False):
            # A save/export panel is already up — never stack a second modal.
            return {'success': False, 'cancelled': True}
        try:
            base = os.path.splitext(os.path.basename(default_name or 'Untitled'))[0] or 'Untitled'
            formats = [
                (_t('Markdown (.md)', 'Markdown (.md)'), 'md'),
                (_t('Plain Text (.txt)', '纯文本 (.txt)'), 'txt'),
                (_t('Web Page (.html)', '网页 (.html)'), 'html'),
                (_t('Word Document (.docx)', 'Word 文档 (.docx)'), 'docx'),
                (_t('PNG Image (.png)', 'PNG 图片 (.png)'), 'png'),
                (_t('PDF', 'PDF'), 'pdf'),
            ]
            holder = {}
            _run_format_panel(holder, base, formats, _t('Save', '保存'))
            if holder.get('cancelled'):
                return {'success': False, 'cancelled': True}
            if 'error' in holder:
                return {'success': False, 'error': holder['error']}
            return {'success': True, 'path': holder['path'], 'format': holder.get('format', 'md')}
        except Exception as e:
            log_exception('save as choose failed')
            return {'success': False, 'error': str(e)}
        finally:
            _format_panel_lock.release()

    def export_as_choose(self, default_name=''):
        """Export As with a native format popup (md/html/pdf/txt/docx/png)."""
        if not HAS_COCOA:
            return {'success': False, 'error': 'Cocoa not available'}
        if not _format_panel_lock.acquire(blocking=False):
            # A save/export panel is already up — never stack a second modal.
            return {'success': False, 'cancelled': True}
        try:
            base = os.path.splitext(os.path.basename(default_name or 'Untitled'))[0] or 'Untitled'
            formats = [
                (_t('Web Page (.html)', '网页 (.html)'), 'html'),
                (_t('Word Document (.docx)', 'Word 文档 (.docx)'), 'docx'),
                (_t('PNG Image (.png)', 'PNG 图片 (.png)'), 'png'),
                (_t('PDF', 'PDF'), 'pdf'),
                (_t('Plain Text (.txt)', '纯文本 (.txt)'), 'txt'),
                (_t('Markdown Source (.md)', 'Markdown 源文件 (.md)'), 'md'),
            ]
            holder = {}
            _run_format_panel(holder, base, formats, _t('Export As', '导出为'), _t('Export As:', '导出为：'), prompt=_t('Export', '导出'))
            if holder.get('cancelled'):
                return {'success': False, 'cancelled': True}
            if 'error' in holder:
                return {'success': False, 'error': holder['error']}
            return {'success': True, 'path': holder['path'], 'format': holder.get('format', 'html')}
        except Exception as e:
            log_exception('export as choose failed')
            return {'success': False, 'error': str(e)}
        finally:
            _format_panel_lock.release()

    def set_clipboard_rich(self, html, plain):
        from mdpreview_core.clipboard import set_rich
        return set_rich(html, plain)

    def get_math_export_css(self, families):
        import base64
        import re
        if not isinstance(families, list) or len(families) > 32 or any(not isinstance(f, str) or not re.fullmatch(r'KaTeX_(?:Size[1-4]|[A-Za-z]+)', f) for f in families):
            raise ValueError('invalid-math-fonts')
        with open(get_resource_path('vendor/katex/katex.min.css'), encoding='utf-8') as stream:
            css = stream.read()
        def embed(match):
            block = match.group(0)
            family = re.search(r'font-family\s*:\s*[\"\']?(KaTeX_(?:Size[1-4]|[A-Za-z]+))', block)
            if not family or family.group(1) not in families:
                return ''
            font = re.search(r'url\([\"\']?fonts/([A-Za-z0-9_-]+\.woff2)[\"\']?\)', block)
            if not font:
                raise ValueError('missing-math-font')
            with open(get_resource_path('vendor/katex/fonts/' + font.group(1)), 'rb') as stream:
                data = base64.b64encode(stream.read()).decode('ascii')
            return re.sub(r'src\s*:[^;}]+', 'src:url(data:font/woff2;base64,' + data + ') format(\"woff2\")', block)
        return re.sub(r'@font-face\s*\{[^}]+\}', embed, css)

    def get_export_css(self):
        with open(get_resource_path('VERSION'), encoding='utf-8') as stream:
            version = stream.read().strip()
        chunks = []
        for name in ('tokens', 'content', 'print'):
            with open(get_resource_path('css/' + name + '.css'), encoding='utf-8') as stream:
                chunks.append(stream.read())
        return {'css': '\n'.join(chunks), 'version': version}

    def get_output_settings(self):
        from mdpreview_core.export.settings import defaults, validate
        with _config_lock:
            values = defaults()
            saved = load_config().get('output', {})
            if isinstance(saved, dict):
                for key, value in saved.items():
                    if validate({key: value}):
                        values[key] = value
            return values

    def set_output_settings(self, options):
        from mdpreview_core.export.settings import validate
        if not validate(options):
            return {'success': False, 'error': 'invalid-output-options'}
        with _config_lock:
            values = self.get_output_settings()
            values.update(options)
            update_config({'output': values})
            return {'success': load_config().get('output') == values}

    def print_document(self, options=None):
        from mdpreview_core.export import print_engine
        if not self._output_lock.acquire(blocking=False):
            return {'success': False, 'error': 'output-busy'}
        state = print_engine.Completion()
        self._output_completion = state
        options = options or self.get_output_settings()
        def start():
            if state.result is not None:
                return
            try:
                import webview.platforms.cocoa as cocoa_mod
                bv = cocoa_mod.BrowserView.instances.get(getattr(self.window, 'uid', None))
                if bv is None:
                    state.finish(False, 'closed')
                    return
                info = print_engine.make_print_info(options.get('paper', 'auto'), options.get('margins', 'normal'))
                print_engine.run(bv.webview, bv.window, info, True, state.finish)
            except Exception:
                state.finish(False, 'native-print-failed')
        try:
            AppHelper.callAfter(start)
            return state.wait()
        finally:
            self._output_completion = None
            self._output_lock.release()

    def _no_clobber_output(self):
        return getattr(self, '_headless_lifecycle', None) is not None

    @contextmanager
    def _export_commit_guard(self, completion=None):
        lifecycle = getattr(self, '_headless_lifecycle', None)
        with lifecycle.commit_guard() if lifecycle else nullcontext():
            with completion.commit_guard() if completion else nullcontext():
                yield

    def _export_paged_pdf(self, path, page):
        from mdpreview_core.export import print_engine, pdf_post
        if not self._output_lock.acquire(blocking=False):
            return {'success': False, 'error': 'output-busy'}
        state = print_engine.Completion()
        self._output_completion = state
        temporary = None
        options = (page or {}).get('options') or self.get_output_settings()
        def start():
            if state.result is not None:
                return
            try:
                import webview.platforms.cocoa as cocoa_mod
                bv = cocoa_mod.BrowserView.instances.get(getattr(self.window, 'uid', None))
                if bv is None:
                    state.finish(False, 'closed')
                    return
                info = print_engine.make_print_info(options.get('paper', 'auto'), options.get('margins', 'normal'), temporary)
                def done(success):
                    if not state.finish(success) and os.path.exists(temporary):
                        os.unlink(temporary)
                print_engine.run(bv.webview, bv.window, info, False, done)
            except Exception:
                state.finish(False, 'pdf-generation-failed')
        try:
            fd, temporary = tempfile.mkstemp(suffix='.pdf')
            os.close(fd)
            AppHelper.callAfter(start)
            result = state.wait(600)
            if result is None:
                state.finish(False, 'timeout')
                return state.result
            if not result['success']:
                return result
            meta = dict((page or {}).get('meta') or {})
            meta['pageNumbers'] = options.get('page_numbers', True)
            pdf_post.finalize(temporary, path, meta, lambda: self._export_commit_guard(state), no_clobber=self._no_clobber_output())
            _remember_save_directory(path)
            return {'success': True, 'path': path}
        except Exception:
            return {'success': False, 'error': 'pdf-write-failed'}
        finally:
            try:
                if temporary and os.path.exists(temporary):
                    os.unlink(temporary)
            finally:
                self._output_completion = None
                self._output_lock.release()

    def export_as_write(self, path, fmt, content='', page=None):
        """Write the exported document. md/html/txt are written as text; pdf is
        generated from the current WKWebView render (async). `page` is an
        optional {width, height} dict (CSS px) telling createPDF how much of
        the document to capture — without it only the visible viewport is
        printed."""
        if not HAS_COCOA:
            return {'success': False, 'error': 'Cocoa not available'}
        try:
            if fmt == 'pdf' and ((page or {}).get('options') or self.get_output_settings()).get('pdf_layout', 'paged') != 'continuous':
                return self._export_paged_pdf(path, page)
            if fmt in ('pdf', 'png'):
                from PyObjCTools import AppHelper
                from WebKit import WKPDFConfiguration
                from mdpreview_core.export.print_engine import Completion
                if not self._output_lock.acquire(blocking=False):
                    return {'success': False, 'error': 'output-busy'}
                result_holder = {}
                completed = Completion()
                self._output_completion = completed

                def _run_pdf():
                    if completed.result is not None:
                        return
                    try:
                        import webview.platforms.cocoa as cocoa_mod
                        bv = cocoa_mod.BrowserView.instances.get(getattr(self.window, 'uid', None))
                        webview_native = bv.webview if bv is not None else None
                        if webview_native is None:
                            result_holder['error'] = 'No webview available'
                            completed.finish(False, 'closed')
                            return
                        config = WKPDFConfiguration.alloc().init()
                        if page:
                            w = int(page.get('width') or 0)
                            h = int(page.get('height') or 0)
                            if w > 0 and h > 0:
                                from AppKit import NSMakeRect
                                config.setRect_(NSMakeRect(float(page.get('x') or 0), float(page.get('y') or 0), w, h))

                        def handler(data, error):
                            try:
                                if error is not None:
                                    result_holder['error'] = str(error)
                                    return
                                if data is None or len(data) == 0:
                                    result_holder['error'] = 'Empty PDF data'
                                    return
                                if completed.result is None:
                                    result_holder['data'] = bytes(data)
                            except Exception as e:
                                result_holder['error'] = str(e)
                            finally:
                                completed.finish('data' in result_holder, 'pdf-generation-failed')

                        webview_native.createPDFWithConfiguration_completionHandler_(config, handler)
                    except Exception:
                        completed.finish(False, 'pdf-generation-failed')

                try:
                    AppHelper.callAfter(_run_pdf)
                    result = completed.wait(600)
                    if result is None:
                        completed.finish(False, 'timeout')
                        return completed.result
                    if not result['success']:
                        return result
                    if fmt == 'png':
                        from mdpreview_core.export import snapshot
                        paths = snapshot.render(result_holder['data'], path, commit_guard=lambda: self._export_commit_guard(completed), no_clobber=self._no_clobber_output())
                        _remember_save_directory(path)
                        return {'success': True, 'path': paths[0], 'paths': paths, 'split': len(paths) > 1}
                    with tempfile.TemporaryDirectory() as directory:
                        source = os.path.join(directory, 'source.pdf')
                        converted = os.path.join(directory, 'continuous.pdf')
                        with open(source, 'wb') as stream:
                            stream.write(result_holder['data'])
                        count = _pdf_to_a4_longpage(source, converted)
                        from mdpreview_core.export import pdf_post
                        meta = dict((page or {}).get('meta') or {})
                        meta['pageNumbers'] = False
                        pdf_post.finalize(converted, path, meta, lambda: self._export_commit_guard(completed), no_clobber=self._no_clobber_output())
                    _remember_save_directory(path)
                    return {'success': True, 'path': path, 'pages': count, 'split': count > 1}
                finally:
                    self._output_completion = None
                    self._output_lock.release()

            if fmt == 'docx':
                # JS produces base64 payloads for these binary formats.
                import base64
                try:
                    payload = content
                    if payload.startswith('data:'):
                        payload = payload.split(',', 1)[1]
                    raw = base64.b64decode(payload)
                except Exception as e:
                    log_exception('export base64 decode failed')
                    return {'success': False, 'error': 'Invalid payload: %s' % str(e)}
                if len(raw) == 0:
                    return {'success': False, 'error': 'Empty file data'}
                with self._export_commit_guard():
                    (atomic_create if self._no_clobber_output() else atomic_write)(path, raw)
                _remember_save_directory(path)
                return {'success': True, 'path': path}

            with self._export_commit_guard():
                (atomic_create if self._no_clobber_output() else atomic_write)(path, content.encode('utf-8'))
            _remember_save_directory(path)
            return {'success': True, 'path': path}
        except Exception as e:
            log_exception('export as write failed')
            return {'success': False, 'error': str(e)}

    def save_reading_position(self, position, document_id=None):
        from mdpreview_core.reading_state import remember
        if document_id and document_id != self.document_id:
            return False
        if self.is_untitled or not self.file_path:
            return False
        try:
            with _config_lock:
                values = load_config().get('reading_positions', {})
                update_config({'reading_positions': remember(values, self.file_path, position)})
            return True
        except (ValueError, OSError):
            return False

    def _external_change(self, path, stamp):
        with self._save_lock, self._session_lock:
            if self.file_path != path or not self.window or self.close_confirmed:
                return
            from mdpreview_core.watcher import watcher
            if watcher.stamp(path) != stamp:
                return
            if stamp == self.baseline_stamp:
                return
            self.recovery_conflict = True
            identity = self.document_id
            window = self.window
        if not HAS_COCOA:
            return

        def notify():
            if (self.document_id != identity or self.window is not window or self.file_path != path
                    or self.close_confirmed or stamp == self.baseline_stamp or watcher.stamp(path) != stamp):
                return
            deleted = stamp is None
            if deleted or self.deleted_on_disk:
                title = os.path.basename(path)
                if deleted:
                    title += _t(' (deleted)', '（已删除）')
                if window.events.shown.is_set():
                    window.set_title(_edited_title(title, self.is_dirty))
            self.deleted_on_disk = deleted
            _dispatch_js_to(window, 'handleExternalChange('+json.dumps(identity)+','+json.dumps(deleted)+')')

        AppHelper.callAfter(notify)

    def reload_from_disk(self, document_id, revision):
        from mdpreview_core.watcher import watcher
        with self._save_lock, self._session_lock:
            if document_id != self.document_id or self.is_dirty or revision != self.revision:
                return {'success': False, 'conflict': True}
            if not self.file_path or not os.path.isfile(self.file_path):
                return {'success': False, 'deleted': True}
            try:
                before = watcher.stamp(self.file_path)
                content, encoding = _detect_text_encoding(self.file_path)
                stamp = watcher.stamp(self.file_path)
                if stamp is None or stamp != before:
                    return {'success': False, 'conflict': True}
                candidate = {'id': uuid.uuid4().hex, 'document': document_id, 'revision': revision,
                             'path': self.file_path, 'content': content, 'encoding': encoding,
                             'stamp': stamp, 'verified': False}
                self._reload_candidate = candidate
                return {'success': True, 'content': content, 'documentId': self.document_id,
                        'candidateId': candidate['id']}
            except (OSError, UnicodeError):
                return {'success': False, 'error': 'reload-failed'}

    def _matching_reload_candidate(self, candidate_id, document_id, revision):
        candidate = getattr(self, '_reload_candidate', None)
        if (candidate and candidate['id'] == candidate_id and document_id == self.document_id
                and candidate['document'] == document_id and candidate['revision'] == revision
                and candidate['path'] == self.file_path and self.revision == revision and not self.is_dirty):
            return candidate
        return None

    def ack_reload_from_disk(self, candidate_id, document_id, revision):
        """Validate the disk snapshot while the editor still has its previous content."""
        from mdpreview_core.watcher import watcher
        with self._save_lock, self._session_lock:
            candidate = self._matching_reload_candidate(candidate_id, document_id, revision)
            if not candidate:
                return {'success': False, 'conflict': True}
            self.recovery_conflict = True
            try:
                candidate['verified'] = False
                if watcher.stamp(self.file_path) != candidate['stamp']:
                    return {'success': False, 'conflict': True}
                current, _ = _detect_text_encoding(self.file_path)
                if watcher.stamp(self.file_path) != candidate['stamp'] or current != candidate['content']:
                    return {'success': False, 'conflict': True}
                candidate['verified'] = True
                return {'success': True}
            except (OSError, UnicodeError):
                return {'success': False, 'conflict': True}

    def finalize_reload_from_disk(self, candidate_id, document_id, revision):
        """Commit only after the editor has applied the verified snapshot."""
        from mdpreview_core.watcher import watcher
        with self._save_lock, self._session_lock:
            candidate = self._matching_reload_candidate(candidate_id, document_id, revision)
            if not candidate or not candidate['verified']:
                return {'success': False, 'conflict': True}
            self._reload_candidate = None
            if watcher.stamp(self.file_path) != candidate['stamp']:
                return {'success': False, 'conflict': True}
            self.file_content = self.cached_content = candidate['content']
            self.encoding = candidate['encoding']
            self.read_error = None
            self.baseline_stamp = candidate['stamp']
            self.recovery_conflict = False
            self.deleted_on_disk = False
            return {'success': True}

    def save_image_asset(self, doc_path, base64_data, ext, suggested_name='', document_id=None):
        from mdpreview_core.images import save_asset
        with self._session_lock:
            if document_id and document_id != self.document_id:
                return {'success': False, 'error': 'stale-document'}
            if self.is_untitled or not self.file_path:
                return {'success': False, 'need_save': True}
            if not isinstance(doc_path, str) or os.path.realpath(doc_path) != os.path.realpath(self.file_path):
                return {'success': False, 'error': 'invalid-document'}
            try:
                return save_asset(self.file_path, base64_data, ext)
            except (OSError, ValueError):
                return {'success': False, 'error': 'image-save-failed'}

    def get_credits(self):
        from pathlib import Path
        return Path(get_resource_path('THIRD_PARTY_NOTICES.md')).read_text(encoding='utf-8')

    def get_diagnostics(self):
        from mdpreview_core.watcher import watcher
        return {'version': self.get_export_css()['version'], 'python': sys.version.split()[0],
                'cocoa': HAS_COCOA, 'windows': len(_window_apis),
                'watcher': bool(watcher.thread and watcher.thread.is_alive()),
                'auto_update': self.get_settings()['auto_update']}

    def report_issue(self):
        from mdpreview_core.diagnostics import issue_url
        return self.open_external_link(issue_url(_get_current_version()))

    def export_diagnostics(self):
        if not HAS_COCOA:
            return {'success': False, 'error': 'native-unavailable'}
        from AppKit import NSSavePanel, NSOKButton
        from Foundation import NSThread
        from PyObjCTools import AppHelper
        from mdpreview_core.diagnostics import archive
        selected = {}
        completed = threading.Event()

        def choose():
            try:
                panel = NSSavePanel.savePanel()
                panel.setTitle_(_t('Export Diagnostics', '导出诊断信息'))
                panel.setNameFieldStringValue_('mdCanvas-diagnostics.zip')
                panel.setAllowedFileTypes_(['zip'])
                if panel.runModal() == NSOKButton:
                    selected['path'] = str(panel.URL().path())
            finally:
                completed.set()
        try:
            if NSThread.isMainThread():
                choose()
            else:
                AppHelper.callAfter(choose)
                completed.wait()
            if 'path' not in selected:
                return {'success': False, 'cancelled': True}
            atomic_write(selected['path'], archive(_get_current_version(), load_config(), _update_diagnostics()))
            return {'success': True}
        except Exception:
            return {'success': False, 'error': 'diagnostics-export-failed'}

    def install_cli(self):
        from pathlib import Path
        source = Path(get_resource_path('bin/mdpreview'))
        if not source.is_file():
            return {'success': False, 'error': 'packaged-cli-required'}
        try:
            if not os.access(source, os.X_OK):
                return {'success': False, 'error': 'packaged-cli-not-executable'}
            folder = Path('/usr/local/bin')
            if not folder.is_dir() or not os.access(folder, os.W_OK):
                folder = Path.home() / '.local/bin'
                folder.mkdir(parents=True, exist_ok=True)
            target = folder / 'mdpreview'
            if target.exists() or target.is_symlink():
                return {'success': False, 'error': 'cli-target-exists'}
            target.symlink_to(source)
            return {'success': True, 'path': str(target), 'addToPath': str(folder)}
        except OSError:
            return {'success': False, 'error': 'cli-install-failed'}

    def get_onboarding(self):
        config = load_config()
        version = _get_current_version()
        return {'first': not config.get('onboarded', False), 'version': version,
                'updated': bool(config.get('last_seen_version') and config['last_seen_version'] != version)}

    def get_recent_files(self):
        """Names for the welcome screen. No existence probing: touching Desktop or Documents
        just to draw a list could raise a privacy prompt."""
        recent = []
        for path in load_config().get('recent_files', [])[:10]:
            if isinstance(path, str) and os.path.isabs(path):
                folder = os.path.dirname(path)
                home = os.path.expanduser('~')
                if folder == home or folder.startswith(home + os.sep):
                    folder = '~' + folder[len(home):]
                recent.append({'name': os.path.basename(path), 'folder': folder, 'path': path})
        return recent

    def open_recent_file(self, path):
        # Only paths this app itself recorded can be opened this way.
        if not isinstance(path, str) or path not in load_config().get('recent_files', [])[:10]:
            return {'success': False, 'error': 'not-recent'}
        if not os.path.isfile(path):
            return {'success': False, 'error': 'missing'}
        handle_opened_file(path, self.window, self, prefer_blank=True)
        return {'success': True}

    def acknowledge_onboarding(self):
        update_config({'onboarded': True, 'last_seen_version': _get_current_version()})
        return {'success': True}

    def get_shortcuts(self):
        with open(get_resource_path('frontend/shortcuts.json'), encoding='utf-8') as stream:
            items = json.load(stream)
        try:
            parts = self.get_settings()['toggle_shortcut'].split('+')
            names = {'cmd': 'command', 'alt': 'option', 'shift': 'shift', 'ctrl': 'control'}
            for item in items:
                if item.get('action') == 'toggleView:':
                    item['key'] = parts[-1]
                    item['modifiers'] = [names[x] for x in parts[:-1]]
        except Exception:
            pass
        return items

    def get_example(self):
        with open(get_resource_path('frontend/welcome.json'), encoding='utf-8') as stream:
            examples = json.load(stream)
            return examples.get(_locale_bundle()['locale']) or examples['en']

    def get_release_notes(self):
        import re
        with open(get_resource_path('CHANGELOG.md'), encoding='utf-8') as stream:
            text = stream.read()
        version = _get_current_version()
        match = re.search(r'^## \[?' + re.escape(version) + r'\]?(?:\s[^\n]*)?\n(.*?)(?=^## |\Z)', text, re.M | re.S)
        return {'version': version, 'content': match.group(1).strip() if match else '', 'available': bool(match)}

    def get_i18n(self):
        return _locale_bundle()

    def get_settings(self):
        from mdpreview_core.settings import settings
        return settings(load_config())

    def set_settings(self, patch):
        from mdpreview_core.settings import validated
        try:
            patch = validated(patch)
        except ValueError:
            return {'success': False, 'error': 'invalid-settings'}
        with _config_lock:
            values = self.get_settings()
            values.update(patch)
            update_config({'settings': values})
            if 'appearance' in patch:
                _apply_appearance(values['appearance'])
            if 'toggle_shortcut' in patch:
                try:
                    from PyObjCTools import AppHelper
                    AppHelper.callAfter(_apply_toggle_shortcut, values['toggle_shortcut'])
                except Exception:
                    pass
            success = load_config().get('settings') == values
        if success and 'auto_update' in patch:
            if not values['auto_update']:
                _update_cancel.set()
            _update_wakeup.set()
        return {'success': success, 'settings': values}

    def save_font_size(self, size):
        return self.set_settings({'font_size': size})

    def open_native_settings(self):
        if not HAS_COCOA:
            return {'success': False}
        _open_native_settings()
        return {'success': True}

    def open_linked_document(self, path, hash='', same_window=False):
        if not isinstance(path, str) or not isinstance(hash, str) or type(same_window) is not bool:
            return {'success': False, 'error': 'invalid-link'}
        if not os.path.isabs(path):
            if self.is_untitled or not self.file_path:
                return {'success': False, 'error': 'need-save'}
            path = os.path.join(os.path.dirname(self.file_path), path)
        path = os.path.realpath(path)
        if not os.path.exists(path):
            return {'success': False, 'error': 'not-found'}
        if path.lower().endswith(('.md', '.markdown', '.mdown', '.mkd', '.mkdown', '.txt')) and os.path.isfile(path):
            if same_window and self.is_dirty:
                return {'success': False, 'error': 'dirty-document'}
            if same_window and self.window:
                update_main_window(self.window, self, path, hash)
            else:
                _pending_link_hashes[path] = hash
                handle_opened_file(path)
                for api in list(_window_apis.values()):
                    if api.file_path and os.path.realpath(api.file_path) == path:
                        api.pending_hash = hash
                        if id(api.window) in _windows_js_ready:
                            _dispatch_js_to(api.window, 'scrollToHash('+json.dumps(hash)+')')
            return {'success': True}
        if not HAS_COCOA:
            return {'success': False, 'error': 'native-confirmation-unavailable'}
        result = {}; done = threading.Event()
        def confirm():
            try:
                from AppKit import NSAlert, NSAlertFirstButtonReturn, NSWorkspace
                from Foundation import NSURL
                alert = NSAlert.alloc().init()
                alert.setMessageText_(_t('Open this file with the default application?', '使用系统默认程序打开此文件？'))
                alert.setInformativeText_(path)
                alert.addButtonWithTitle_(_t('Cancel', '取消')); alert.addButtonWithTitle_(_t('Open', '打开'))
                if alert.runModal() == NSAlertFirstButtonReturn + 1:
                    result['success'] = bool(NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(path)))
                else:
                    result.update(success=False, cancelled=True)
            except Exception:
                result.update(success=False, error='open-link-failed')
            finally:
                done.set()
        from Foundation import NSThread
        if NSThread.isMainThread(): confirm()
        else: AppHelper.callAfter(confirm); done.wait()
        return result

    def save_page_width(self, width):
        """Persist the user's preferred page width"""
        from mdpreview_core.settings import PAGE_WIDTH_RANGE
        low, high = PAGE_WIDTH_RANGE
        self.set_settings({'page_width': max(low, min(high, int(width)))})
        return True

    def open_file_dialog(self):
        """Show a native Open panel and open the selected Markdown file."""
        if not HAS_COCOA:
            return {'success': False, 'error': 'Cocoa not available'}
        try:
            from AppKit import NSOpenPanel, NSOKButton
            from PyObjCTools import AppHelper

            result_holder = {}
            completed = threading.Event()

            def _run_panel():
                try:
                    panel = NSOpenPanel.openPanel()
                    panel.setTitle_(_t('Open File', '打开文件'))
                    panel.setCanChooseFiles_(True)
                    panel.setCanChooseDirectories_(False)
                    panel.setAllowsMultipleSelection_(True)
                    panel.setAllowedFileTypes_(['md', 'markdown', 'mdown', 'mkd', 'mkdown', 'txt'])
                    response = panel.runModal()
                    if response != NSOKButton:
                        result_holder['cancelled'] = True
                        return
                    urls = panel.URLs()
                    paths = []
                    for i in range(urls.count()):
                        paths.append(urls.objectAtIndex_(i).path())
                    result_holder['paths'] = paths
                except Exception as e:
                    result_holder['error'] = str(e)
                finally:
                    completed.set()

            # NSOpenPanel 必须在主线程运行，等待用户选择或取消。
            AppHelper.callAfter(_run_panel)
            completed.wait()

            if 'error' in result_holder:
                log_exception('open file dialog failed')
                return {'success': False, 'error': result_holder['error']}
            if result_holder.get('cancelled'):
                return {'success': False, 'cancelled': True}

            opened = []
            for path in result_holder.get('paths', []):
                handle_opened_file(path, self.window, self, prefer_blank=True)
                opened.append(path)
            return {'success': True, 'paths': opened}
        except Exception as e:
            log_exception('open file dialog failed')
            return {'success': False, 'error': str(e)}

    def close_window(self):
        """Handle File > Close / Cmd+W (clean path — JS prompts first when dirty).

        For the last real window we keep the app resident by blanking + hiding
        it; otherwise the window is destroyed through the normal closing flow.
        """
        try:
            window = self.window
            if window is None:
                return {'success': False}
            if self.is_dirty and not self.close_confirmed:
                _dispatch_js_to(window, 'promptBeforeClose(true)')
                return {'success': False, 'confirmation_required': True}
            self._cancel_document_output()
            if _is_last_window(window):
                _hide_last_window(window, self)
                return {'success': True}
            if not _allow_close(window):
                return {'success': False}
            try:
                window.destroy()
            except Exception:
                pass
            return {'success': True}
        except Exception:
            log_exception('close window failed')
            return {'success': False}

    def force_close_window(self, discard=False):
        """Force-close the window (post save-prompt / quit). discard=True drops
        unsaved changes without prompting again."""
        try:
            if discard:
                self.is_dirty = False
                self.close_confirmed = True
                try:
                    self.cached_content = self.file_content or ''
                except Exception:
                    pass
                try:
                    _remove_draft(self.file_path, self.document_id)
                except Exception:
                    pass
            return self.close_window()
        except Exception:
            log_exception('force close window failed')
            return {'success': False}

    def native_save_prompt(self):
        """TextEdit-style keep/save prompt, two-step flow.

        Step 1: a simple native NSAlert (sheet) asking whether to save, with
        vertical buttons Delete (red) / Save / Cancel (top to bottom).
        Step 2: if the user chooses Save, a document that already has a path
        is saved in place immediately; only untitled documents open the
        standard NSSavePanel to pick a name & location.
        Returns {'action': 'save', 'path': ...}, {'action': 'delete'} or
        {'action': 'cancel'}.
        """
        if not HAS_COCOA:
            return {'action': 'cancel'}
        try:
            from AppKit import (NSAlert, NSSavePanel, NSColor, NSOKButton)
            from Foundation import NSURL
            from PyObjCTools import AppHelper

            result_holder = {}
            completed = threading.Event()
            is_untitled = self.is_untitled or not self.file_path
            if is_untitled:
                base_name = 'untitled'
                base_dir = _default_save_directory()
                initial_name = 'untitled.md'
            else:
                base_name = os.path.splitext(os.path.basename(self.file_path or ''))[0] or 'untitled'

            def _run_save_panel():
                try:
                    panel = NSSavePanel.savePanel()
                    panel.setTitle_(_t('Save', '保存'))
                    panel.setCanCreateDirectories_(True)
                    panel.setDirectoryURL_(NSURL.fileURLWithPath_(base_dir))
                    panel.setNameFieldStringValue_(initial_name)
                    panel.setAllowedFileTypes_(['md'])
                    if panel.runModal() == NSOKButton:
                        url = panel.URL()
                        if url:
                            result_holder['path'] = url.path()
                            result_holder['action'] = 'save'
                            return
                    result_holder['action'] = 'cancel'
                except Exception:
                    log_exception('native save panel failed')
                    result_holder['action'] = 'cancel'
                finally:
                    completed.set()

            def handler(code):
                try:
                    code = int(code)
                    if code == 1000:  # Delete
                        result_holder['action'] = 'delete'
                    elif code == 1002:  # Save
                        if is_untitled:
                            # Untitled document: ask for a name & location.
                            AppHelper.callAfter(_run_save_panel)
                        else:
                            # Already has a path: save in place, no Save As panel.
                            result_holder['action'] = 'save'
                            result_holder['path'] = self.file_path
                    else:  # Cancel / Esc
                        result_holder['action'] = 'cancel'
                except Exception:
                    result_holder['action'] = 'cancel'
                finally:
                    if 'action' in result_holder:
                        completed.set()

            def _run():
                try:
                    import webview.platforms.cocoa as cocoa_mod
                    bv = cocoa_mod.BrowserView.instances.get(getattr(self.window, 'uid', None))
                    host = bv.window if bv is not None else None
                    if host is None:
                        from AppKit import NSApp
                        host = NSApp.mainWindow()

                    alert = NSAlert.alloc().init()
                    alert.setMessageText_(
                        (_t('Do you want to save the changes you made to "%s"?',
                           '是否保存对"%s"所做的更改？') % base_name) if not is_untitled else
                        (_t('Do you want to keep this new document "%s"?',
                           '是否保留这个新文档"%s"？') % base_name))
                    alert.setInformativeText_(
                        _t("Your changes will be lost if you don't save them.",
                           '若不保存，您的更改将丢失。'))
                    # Native vertical layout (top to bottom): Delete, Save, Cancel.
                    # Response codes: First=Delete(1000), Second=Cancel(1001),
                    # Third=Save(1002).
                    # "Delete" only fits a brand-new document; for an existing file it
                    # would read as deleting the file itself.
                    alert.addButtonWithTitle_(_t('Delete', '删除') if is_untitled else _t("Don't Save", '不保存'))
                    alert.addButtonWithTitle_(_t('Cancel', '取消'))
                    alert.addButtonWithTitle_(_t('Save', '保存'))
                    buttons = alert.buttons()
                    try:
                        del_btn = buttons.objectAtIndex_(0)
                        del_btn.setHasDestructiveAction_(True)
                        del_btn.setBezelColor_(NSColor.systemRedColor())
                        del_btn.setKeyEquivalent_('')
                        buttons.objectAtIndex_(2).setKeyEquivalent_('\r')  # Save
                    except Exception:
                        pass

                    alert.beginSheetModalForWindow_completionHandler_(host, handler)
                except Exception as e:
                    log_exception('native save alert run failed')
                    result_holder['action'] = 'cancel'
                    result_holder['error'] = str(e)
                    completed.set()

            AppHelper.callAfter(_run)
            completed.wait()
            return result_holder
        except Exception:
            log_exception('native save prompt failed')
            return {'action': 'cancel'}

    def native_conflict_prompt(self, path=''):
        """Native save-conflict alert (sheet): Save Current / Save As / Cancel.

        Shown when the file on disk changed since it was opened or last
        saved. Vertical layout (right to left on macOS): Save Current (red,
        destructive) / Save As / Cancel (default, triggered by Enter).
        Returns {'action': 'overwrite'}, {'action': 'save_as'} or
        {'action': 'cancel'}. The JS side performs the chosen action; Save As
        opens the regular Save-As panel there.
        """
        if not HAS_COCOA:
            return {'action': 'cancel'}
        try:
            from AppKit import NSAlert, NSColor
            from PyObjCTools import AppHelper

            result_holder = {}
            completed = threading.Event()
            name = os.path.basename(path or self.file_path or '') or 'Untitled.md'

            def handler(code):
                try:
                    code = int(code)
                    if code == 1000:  # Save Current (overwrite)
                        result_holder['action'] = 'overwrite'
                    elif code == 1001:  # Save As
                        result_holder['action'] = 'save_as'
                    else:  # Cancel / Esc
                        result_holder['action'] = 'cancel'
                except Exception:
                    result_holder['action'] = 'cancel'
                finally:
                    if 'action' in result_holder:
                        completed.set()

            def _run():
                try:
                    import webview.platforms.cocoa as cocoa_mod
                    bv = cocoa_mod.BrowserView.instances.get(getattr(self.window, 'uid', None))
                    host = bv.window if bv is not None else None
                    if host is None:
                        from AppKit import NSApp
                        host = NSApp.mainWindow()

                    alert = NSAlert.alloc().init()
                    alert.setMessageText_(
                        (_t('The file "%s" has changed on disk since it was opened or last saved.',
                           '文件"%s"自打开或上次保存以来已在磁盘上发生变化。') % name))
                    alert.setInformativeText_(
                        _t('Save Current overwrites the changed file. Save As keeps it untouched and saves this document to a new path.',
                           '「保存当前」将用当前窗口内容覆盖磁盘文件；「另存为」保持磁盘文件不变，将本文档保存到新路径。'))
                    # Response codes follow button order: First=Save Current(1000),
                    # Second=Save As(1001), Third=Cancel(1002).
                    # Colors (right to left): Save Current red/destructive,
                    # Save As blue default (Enter), Cancel plain gray (Esc).
                    alert.addButtonWithTitle_(_t('Save Current', '保存当前'))
                    alert.addButtonWithTitle_(_t('Save As', '另存为'))
                    alert.addButtonWithTitle_(_t('Cancel', '取消'))
                    buttons = alert.buttons()
                    try:
                        del_btn = buttons.objectAtIndex_(0)
                        del_btn.setHasDestructiveAction_(True)
                        del_btn.setBezelColor_(NSColor.systemRedColor())
                        del_btn.setKeyEquivalent_('')
                        buttons.objectAtIndex_(1).setKeyEquivalent_('\r')  # Save As: default (blue)
                        buttons.objectAtIndex_(2).setKeyEquivalent_('')    # Cancel: plain gray
                    except Exception:
                        pass
                    alert.beginSheetModalForWindow_completionHandler_(host, handler)
                except Exception as e:
                    log_exception('native conflict alert run failed')
                    result_holder['action'] = 'cancel'
                    result_holder['error'] = str(e)
                    completed.set()

            AppHelper.callAfter(_run)
            completed.wait()
            return result_holder
        except Exception:
            log_exception('native conflict prompt failed')
            return {'action': 'cancel'}

    def open_external_link(self, url):
        """Open a URL with the system default handler."""
        try:
            import webbrowser
            normalized = ''.join(ch for ch in str(url) if ord(ch) > 32 and ord(ch) != 127)
            if urlsplit(normalized).scheme.lower() not in ('http', 'https', 'mailto', 'tel'):
                return {'success': False, 'error': 'Unsupported link protocol'}
            webbrowser.open(normalized)
            return {'success': True}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def get_chrome_color(self):
        """Tells the page how tall the (transparent) title bar is, so its top bar and outline start below the traffic lights.
        AppKit work happens on the main thread; this call only schedules it and returns the last known height."""
        if not HAS_COCOA:
            return {'overlay': False, 'height': 0}
        delegate = getattr(self.window, '_native_chrome_delegate', None)
        if delegate is not None:
            try:
                from mdpreview_core import native_chrome
                ns_win = getattr(getattr(delegate, 'browser', None), 'window', None)
                h = int(round(native_chrome._titlebar_height(ns_win))) if ns_win is not None else 40
            except Exception:
                h = 40
            return {'overlay': True, 'height': h}
        try:
            from PyObjCTools import AppHelper
            ref = _get_target_window()
            if ref is not None:
                AppHelper.callAfter(_blend_titlebar, ref)
        except Exception:
            pass
        return {'overlay': bool(_TITLEBAR_STATE['overlay']), 'height': _TITLEBAR_STATE['height']}

    def begin_window_drag(self):
        """The page's top bar was grabbed on an empty spot: move the window."""
        if not HAS_COCOA:
            return {'success': False}
        from PyObjCTools import AppHelper
        AppHelper.callAfter(_begin_window_drag)
        return {'success': True}

    def sync_native_chrome(self, state):
        """Synchronize per-document native titlebar state from the web surface."""
        if not HAS_COCOA or self.window is None:
            return False
        from mdpreview_core.native_chrome import sync
        return sync(self.window, state)

    def sync_native_outline(self, state):
        """Synchronize per-document native outline state from the web surface."""
        if not HAS_COCOA or self.window is None:
            return False
        from mdpreview_core.native_outline import sync
        return sync(self.window, state)

    def sync_native_find(self, state):
        """Synchronize per-document native find overlay state from the web surface."""
        if not HAS_COCOA or self.window is None:
            return False
        from mdpreview_core.native_find import sync
        return sync(self.window, state)

    def share_document(self, x=None, y=None):
        """Open the Share sheet next to the footer button that asked for it."""
        if not HAS_COCOA:
            return {'success': False}
        from PyObjCTools import AppHelper
        AppHelper.callAfter(_share_active_document, x, y, self.window)
        return {'success': True}

    def set_as_default_for_md(self):
        """Register mdPreview as the default handler for .md/.markdown files."""
        if not HAS_COCOA:
            return {'success': False, 'error': 'Cocoa not available'}
        try:
            bundle_id = 'tahoeliu.mdpreview'
            extensions = ['md', 'markdown', 'mdown', 'mkd', 'mkdown']
            utis = [
                'net.daringfireball.markdown',
            ]

            try:
                try:
                    from LaunchServices import (
                        LSSetDefaultRoleHandlerForContentType,
                        LSSetDefaultRoleHandlerForExtension,
                        kLSRolesAll,
                    )
                except Exception:
                    from CoreServices import (
                        LSSetDefaultRoleHandlerForContentType,
                        LSSetDefaultRoleHandlerForExtension,
                        kLSRolesAll,
                    )

                for ext in extensions:
                    LSSetDefaultRoleHandlerForExtension(ext, kLSRolesAll, bundle_id)
                for uti in utis:
                    LSSetDefaultRoleHandlerForContentType(uti, kLSRolesAll, bundle_id)
                return {'success': True, 'method': 'launchservices-api'}
            except Exception as api_error:
                # Some frozen Python environments do not ship the PyObjC
                # LaunchServices/CoreServices bridge modules. Still force the
                # app bundle back into the LaunchServices database so Finder and
                # Open With see the updated CFBundleDocumentTypes metadata.
                import subprocess
                from pathlib import Path
                app_path = str(Path(sys.executable).resolve().parents[2]) if getattr(sys, 'frozen', False) else '/Applications/mdCanvas.app'
                lsregister = '/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister'
                result = subprocess.run(
                    [lsregister, '-f', app_path],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if result.returncode != 0:
                    return {
                        'success': False,
                        'error': result.stderr.strip() or str(api_error),
                        'method': 'lsregister',
                    }
                return {
                    'success': True,
                    'method': 'lsregister',
                    'warning': 'Registered the app bundle. If macOS still opens .md elsewhere, choose mdCanvas once from Finder > Open With.',
                }
        except Exception as e:
            log_exception('set as default failed')
            return {'success': False, 'error': str(e)}

    def get_app_info(self):
        """Return app metadata (version, etc.) for the About panel."""
        return {'version': _get_current_version()}

    def get_update_state(self):
        try:
            return _get_update_state().snapshot(public=True)
        except Exception:
            return {'phase': 'failed', 'version': None, 'progress': None, 'error': 'state-unavailable',
                    'detail': _t('Update state could not be read safely. The current app is unchanged.', '无法安全读取更新状态，当前应用未更改。'),
                    'automatic': False, 'nextRetryAt': None}

    def retry_update(self):
        return _request_update(automatic=False, retry=True)

    def perform_auto_install(self):
        return _request_update(automatic=False, retry=True)

    def approve_update(self):
        """用户点击立即更新：helper 就绪后走原正常退出确认。"""
        return _approve_update()

    def decline_update(self):
        """用户选择“稍后”：置 armedForQuit，退出间隙静默安装；本会话不再打扰。"""
        return _decline_update()

    def get_file_properties(self):
        """Return file properties for the Properties dialog"""
        if not self.file_path or not os.path.exists(self.file_path):
            return {
                'name': os.path.basename(self.file_path) if self.file_path else 'Untitled.md',
                'location': '',
                'size': 0,
                'sizeFormatted': '0 B',
                'modified': '',
                'created': '',
                'exists': False,
                'encoding': self.encoding,
            }
        try:
            stat = os.stat(self.file_path)
            size = stat.st_size
            # Format size
            if size < 1024:
                sizeFmt = f'{size} B'
            elif size < 1024 * 1024:
                sizeFmt = f'{size / 1024:.1f} KB'
            else:
                sizeFmt = f'{size / (1024 * 1024):.1f} MB'

            import datetime
            modified = datetime.datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            created = datetime.datetime.fromtimestamp(stat.st_ctime).strftime('%Y-%m-%d %H:%M:%S')

            return {
                'name': os.path.basename(self.file_path),
                'location': os.path.dirname(self.file_path),
                'size': size,
                'sizeFormatted': sizeFmt,
                'modified': modified,
                'created': created,
                'exists': True,
                'ext': os.path.splitext(self.file_path)[1].lstrip('.'),
                'encoding': self.encoding,
            }
        except Exception:
            log_exception('get file properties failed')
            return {'name': 'Unknown', 'location': '', 'size': 0, 'sizeFormatted': '0 B',
                    'modified': '', 'created': '', 'exists': False, 'encoding': self.encoding}


def get_resource_path(filename):
    """Find resource files — works in dev mode and pyinstaller bundle"""
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, filename)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_dir, filename)


def load_config():
    try:
        path = CONFIG_FILE if os.path.exists(CONFIG_FILE) or os.environ.get('MDPREVIEW_DATA_DIR') else LEGACY_CONFIG_FILE
        if os.path.exists(path):
            with open(path, 'r') as f:
                cfg = json.load(f)
            if not isinstance(cfg, dict):
                return {}
            if path == LEGACY_CONFIG_FILE:
                save_config(cfg)
            return cfg
    except Exception:
        log_exception('load config failed')
    return {}


def save_config(cfg):
    with _config_lock:
        try:
            os.makedirs(APP_SUPPORT_DIR, exist_ok=True)
            _safe_write_text(CONFIG_FILE, json.dumps(cfg))
        except Exception:
            log_exception('save config failed')


def update_config(changes=None, remove=()):
    with _config_lock:
        cfg = load_config()
        cfg.update(changes or {})
        for key in remove:
            cfg.pop(key, None)
        save_config(cfg)
        return cfg


_recent_menu_ref = None


def add_recent_file(path):
    if not path:
        return
    # Serialize the whole read-modify-write so concurrent windows never lose
    # each other's recent-file entries.
    with _config_lock:
        try:
            path = os.path.abspath(path)
            cfg = load_config()
            # Do not preflight historical paths with os.path.exists(). On macOS,
            # merely probing Desktop/Documents/Downloads can trigger a TCC prompt
            # during save, before the user explicitly opens a recent item.
            recent = [p for p in cfg.get('recent_files', []) if p != path]
            recent.insert(0, path)
            cfg['recent_files'] = recent[:10]
            save_config(cfg)
        except Exception:
            log_exception('add recent file failed')
    if HAS_COCOA and _recent_menu_ref is not None:
        try:
            AppHelper.callAfter(_populate_recent_menu, _recent_menu_ref)
        except Exception:
            log_exception('refresh recent menu failed')


# --- Global state ---
_opened_files = set()
_initial_file_handled = False
_window_apis = {}  # id(pywebview_window) -> MarkdownAPI
_main_window_ref = None
_main_api_ref = None
_active_window_ref = None
_menus_setup = False
_view_menu_setup = False
_file_menu_setup = False
_app_menu_setup = False
_properties_panel_ref = None
_about_window_ref = None
_window_count = [0]  # list-based counter so it stays mutable inside ObjC callbacks
# Windows that were "closed" by the user but kept alive hidden so the app can
# stay resident without a cold start. Each entry is id(window) -> window.
# Keeping a real (hidden) NSWindow alive is the ONLY reliable way to stay
# resident in pywebview: destroying every window leaves webview.windows empty,
# which makes the next create_window take the fragile 'master' path.
_hidden_windows = {}
WINDOW_OFFSET = 30  # px to offset each new window
WINDOW_BASE_X = 100  # starting position
WINDOW_BASE_Y = 80

# Windows whose JS bridge is fully initialized (pywebview's window.events.loaded
# fired after _pywebviewready). evaluate_js only works reliably after this.
# update_main_window() waits on this instead of blind polling, so a reused
# resident window (already ready) loads a file with ZERO artificial delay,
# while a cold-started window is only delayed by actual page-load time.
_windows_js_ready = set()
WINDOW_JS_READY_TIMEOUT = 6.0  # hard cap for waiting on JS readiness

# Guards for multi-window concurrency: the window-registry collections and the
# config file are shared across threads (bridge threads + UI thread), so every
# read-modify-write must be serialized to avoid lost updates / races.
_state_lock = threading.RLock()
_config_lock = threading.RLock()
# Guards the native save/export panels: only one modal format panel may be up
# at a time. Two overlapping runModal sessions make buttons unresponsive
# (the second panel's clicks get eaten by the first modal session).
_format_panel_lock = threading.Lock()


def _install_native_outline(browser, window):
    from mdpreview_core import native_outline
    native_outline.install(browser, window, translate=_t, notify_web=True)
    try:
        from mdpreview_core import native_doc_popover
        api = _window_apis.get(id(window))

        def _get_doc_state():
            if api is None:
                return {'path': '', 'title': str(browser.window.title() or 'Untitled.md'), 'dirty': False, 'is_untitled': True}
            with api._session_lock:
                path = api.file_path or ''
                is_untitled = bool(api.is_untitled or not path)
                return {
                    'path': path,
                    'title': os.path.basename(path) if (path and not is_untitled) else 'Untitled.md',
                    'dirty': bool(api.is_dirty),
                    'is_untitled': is_untitled,
                    'content': api.cached_content or api.file_content or '',
                }

        def _sync_window_path(new_path):
            name = os.path.basename(new_path)
            if hasattr(browser.window, 'setRepresentedFilename_'):
                browser.window.setRepresentedFilename_(new_path)
            if hasattr(browser.window, 'setTitle_'):
                browser.window.setTitle_(name)
            delegate = getattr(window, '_native_chrome_delegate', None)
            if delegate is not None and hasattr(delegate, '_update_document_control'):
                delegate._update_document_control(name)
            js_path = json.dumps(new_path)
            js_name = json.dumps(name)
            browser.webview.evaluateJavaScript_completionHandler_(
                f"(()=>{{if(typeof filePath!=='undefined')filePath={js_path};document.title={js_name};"
                f"if(window.NativeChrome&&typeof NativeChrome.sync==='function')NativeChrome.sync();}})()",
                None,
            )

        def _on_rename(new_name):
            if api is None:
                return {'success': False, 'error': _t('Rename failed.', '重命名失败。')}
            res = api.rename_document(new_name)
            if res.get('success') and res.get('path'):
                _sync_window_path(res['path'])
            return res

        def _on_move(dest_dir, save_first=False):
            if api is None:
                return {'success': False, 'error': _t('Move failed.', '移动失败。')}
            res = api.move_document(dest_dir, save_first=save_first)
            if res.get('success') and res.get('path'):
                _sync_window_path(res['path'])
            return res

        def _on_save_as(suggested_name):
            js_name = json.dumps(suggested_name or 'Untitled.md')
            browser.webview.evaluateJavaScript_completionHandler_(
                f"(()=>{{if(typeof saveAsFile==='function')saveAsFile({js_name});}})()",
                None,
            )

        native_doc_popover.install(
            browser.window,
            get_state=_get_doc_state,
            on_rename=_on_rename,
            on_move=_on_move,
            on_save_as=_on_save_as,
            translate=_t,
        )
    except Exception:
        log_exception('native doc popover installation failed')


def _mark_window_js_ready(window):
    try:
        with _state_lock:
            _windows_js_ready.add(id(window))
        if HAS_COCOA:
            from mdpreview_core.native_chrome import install
            install(window, _t, on_installed=_install_native_outline)
    except Exception:
        pass


def _subscribe_js_ready(window):
    """Subscribe to pywebview's loaded event (fires when the JS bridge is up)."""
    try:
        window.events.loaded += (lambda: _mark_window_js_ready(window))
    except Exception:
        pass
    _schedule_presentation_fallback(window, _window_apis.get(id(window)))


# ── Quit safety machinery ────────────────────────────────────────────────────
# Root cause of the long-standing "freezes on quit": pywebview's cocoa
# evaluate_js blocks the calling thread forever when the main runloop has
# stopped (after app.stop_ during teardown). pywebview's internal JS-bridge
# result threads are NON-daemon, so Python interpreter shutdown joins them
# forever and the process never exits. Fixes below (see patch_evaluate_js,
# on_window_closing, _start_quit_watchdog).
_QUIT_REQUESTED = threading.Event()  # set only by true app quit paths, not normal window close
QUIT_FORCE_EXIT_DELAY = 1.5          # seconds of "quitting" before force exit
EVALUATE_JS_TIMEOUT = 1.0            # max seconds to wait for a JS round-trip during quit/teardown
EVALUATE_JS_STARTUP_TIMEOUT = 8.0    # cold-start budget before the first screen reports ready
EVALUATE_JS_RUNTIME_TIMEOUT = 2.5    # normal runtime budget once the UI is ready


def _set_active_window(window):
    """Remember the frontmost pywebview window for menu action dispatch."""
    global _active_window_ref
    if window:
        _active_window_ref = window


def _get_target_window():
    """Return the best window target for menu-triggered JavaScript calls."""
    if HAS_COCOA:
        try:
            from AppKit import NSApplication
            import webview.platforms.cocoa as cocoa
            key_window = NSApplication.sharedApplication().keyWindow()
            if key_window:
                for browser in cocoa.BrowserView.instances.values():
                    if browser.window == key_window and id(browser.pywebview_window) in _window_apis:
                        _set_active_window(browser.pywebview_window)
                        return browser.pywebview_window
        except Exception:
            pass
    if _active_window_ref and id(_active_window_ref) in _window_apis:
        return _active_window_ref
    if _main_window_ref and id(_main_window_ref) in _window_apis:
        return _main_window_ref
    for api in list(_window_apis.values()):
        if api.window:
            return api.window
    return None


def _focus_window(window, force_show=False):
    """Show (or unhide) a window and remember it as the active one."""
    try:
        if not window:
            return False
        with _state_lock:
            _hidden_windows.pop(id(window), None)
        api = _window_apis.get(id(window))
        if force_show:
            if api:
                api.presentation_pending = False
            window.show()
        elif not api or not api.presentation_pending:
            window.show()
        _set_active_window(window)
        return True
    except Exception:
        log_exception('focus window failed')
        return False


def _schedule_presentation_fallback(window, api, delay=2.5):
    """Guarantee a newly opened hidden window becomes visible even if JS bridge init stalls."""
    if not HAS_COCOA or '--headless-export' in sys.argv or window is None or api is None:
        return None

    def _reveal():
        try:
            if _QUIT_REQUESTED.is_set():
                return
            with _state_lock:
                if id(window) not in _window_apis or id(window) in _hidden_windows:
                    return
            if not getattr(api, 'presentation_pending', False):
                return
            logging.warning('presentation fallback triggered; showing window')
            api.presentation_pending = False
            try:
                from PyObjCTools import AppHelper
                AppHelper.callAfter(window.show)
            except Exception:
                window.show()
        except Exception:
            log_exception('presentation fallback failed')

    timer = threading.Timer(delay, _reveal)
    timer.daemon = True
    timer.start()
    return timer


def _show_pending_or_unseen_windows():
    """Reveal windows stuck in presentation_pending when the user clicks the Dock icon."""
    shown = False
    with _state_lock:
        hidden_ids = set(_hidden_windows.keys())
        apis = list(_window_apis.values())
    for api in apis:
        window = getattr(api, 'window', None)
        if window is None or id(window) in hidden_ids:
            continue
        if getattr(api, 'presentation_pending', False):
            if _focus_window(window, force_show=True):
                shown = True
    return shown


def _focus_existing_file(file_path):
    target = os.path.abspath(file_path)
    for api in list(_window_apis.values()):
        if api.file_path and os.path.abspath(api.file_path) == target and api.window:
            return _focus_window(api.window)
    return False


def _forget_window(window):
    """Remove a closed window and its file from the app registries."""
    global _active_window_ref, _main_window_ref, _main_api_ref
    with _state_lock:
        api = _window_apis.pop(id(window), None)
        _hidden_windows.pop(id(window), None)
        _windows_js_ready.discard(id(window))
        if api and api.file_path and not api.is_untitled:
            _opened_files.discard(os.path.abspath(api.file_path))
        if _active_window_ref is window:
            _active_window_ref = _main_window_ref if (_main_window_ref and id(_main_window_ref) in _window_apis) else None
        if _main_window_ref is window:
            _main_window_ref = None
            _main_api_ref = None


def _allow_close(window):
    """Allow the close and perform successful-close cleanup."""
    from mdpreview_core.watcher import watcher
    api = _window_apis.get(id(window))
    if api:
        api._cancel_document_output()
        watcher.remove(id(api))
    _forget_window(window)
    return True


def _is_last_window(window):
    """True if this is the only real document window currently open."""
    return len(_window_apis) == 1 and id(window) in _window_apis


def _hide_last_window(window, api):
    """Turn the last window into a hidden blank Untitled document.

    Called when the user closes the last window but is not quitting the app.
    Instead of destroying the window (which leaves pywebview with an empty
    window list and fragile 'master' recreation), we blank its content and
    HIDE it. The NSWindow stays alive, so:
      - the app stays resident with a healthy window-manager state;
      - the red close button / Cmd+W visibly "close" the window;
      - Dock click or a later Finder double-click un-hides it (or reuses it).
    """
    if api:
        api.reset_to_untitled()
    try:
        _dispatch_js_to(window, 'reloadContent()')
    except Exception:
        log_exception('blank window dispatch failed')
    try:
        with _state_lock:
            _hidden_windows[id(window)] = window
        window.hide()
        logging.info('last window hidden; app stays resident')
    except Exception:
        log_exception('hide last window failed')


def _rescue_native_windows(natives, screen_rects, main_visible):
    """If none of these NSWindows can be seen, restore/move them onto the main screen.

    Returns True when something had to be rescued."""
    from AppKit import NSMakePoint
    from mdpreview_core.reading_state import visible_frame
    for native in natives:
        f = native.frame()
        if not native.isMiniaturized() and native.isVisible() and visible_frame(
                [f.origin.x, f.origin.y, max(f.size.width, 680), max(f.size.height, 400)], screen_rects):
            return False  # something is already on screen
    for i, native in enumerate(natives):
        if native.isMiniaturized():
            native.deminiaturize_(None)
        native.setFrameTopLeftPoint_(NSMakePoint(main_visible.origin.x + 60 + 30 * i,
                                                 main_visible.origin.y + main_visible.size.height - 60 - 30 * i))
        native.makeKeyAndOrderFront_(None)
    return bool(natives)


def _rescue_unseen_windows():
    """Dock click with no window the user can see: bring the windows back."""
    import webview.platforms.cocoa as cocoa
    from AppKit import NSScreen
    with _state_lock:
        hidden_ids = set(_hidden_windows.keys())
    rects = [[r.origin.x, r.origin.y, r.size.width, r.size.height]
             for r in (sc.visibleFrame() for sc in NSScreen.screens())]
    natives = [b.window for b in list(cocoa.BrowserView.instances.values())
               if getattr(b, 'window', None) is not None
               and (b.window.isVisible() or b.window.isMiniaturized()
                    or (getattr(b, 'pywebview_window', None) is not None
                        and id(b.pywebview_window) in _window_apis
                        and id(b.pywebview_window) not in hidden_ids))]
    rescued = _rescue_native_windows(natives, rects, NSScreen.mainScreen().visibleFrame())
    if rescued:
        try:
            cocoa.BrowserView.app.activateIgnoringOtherApps_(True)
        except Exception:
            pass
    return rescued


def _move_stranded_windows(natives, screen_rects, main_visible):
    """Every window that exists must be where the user can see it.

    Any visible, non-minimised window that does not overlap a screen is moved onto the main screen, stepping
    down and to the right so several rescued windows do not pile up. Returns how many were moved."""
    from AppKit import NSMakePoint
    from mdpreview_core.reading_state import visible_frame
    moved = 0
    for native in natives:
        f = native.frame()
        if native.isMiniaturized() or not native.isVisible():
            continue
        if visible_frame([f.origin.x, f.origin.y, max(f.size.width, 680), max(f.size.height, 400)], screen_rects):
            continue
        step = 30 * (moved % 6)
        native.setFrameTopLeftPoint_(NSMakePoint(main_visible.origin.x + 60 + step,
                                                 main_visible.origin.y + main_visible.size.height - 60 - step))
        native.orderFront_(None)
        moved += 1
    return moved


def _ensure_windows_visible():
    """Called on start, activation, display changes, Dock click and before quitting."""
    if not HAS_COCOA:
        return 0
    try:
        import webview.platforms.cocoa as cocoa
        from AppKit import NSScreen
        rects = [[r.origin.x, r.origin.y, r.size.width, r.size.height]
                 for r in (sc.visibleFrame() for sc in NSScreen.screens())]
        natives = [b.window for b in list(cocoa.BrowserView.instances.values()) if getattr(b, 'window', None) is not None]
        moved = _move_stranded_windows(natives, rects, NSScreen.mainScreen().visibleFrame())
        if moved:
            logging.info('moved %d off-screen window(s) back onto the screen', moved)
        return moved
    except Exception:
        log_exception('ensure windows visible failed')
        return 0


def _reopen_hidden_window():
    """Show the most recently hidden blank window, if any. Returns True on success."""
    if not _hidden_windows:
        return False
    # Iterate a copy; show the most recently hidden first.
    for wid, window in list(_hidden_windows.items()):
        if id(window) in _window_apis and api_for_window(window):
            try:
                _dispatch_js_to(window, 'convertToBlankDocument()')
            except Exception:
                pass
            return _focus_window(window)
    return False


def api_for_window(window):
    return _window_apis.get(id(window))


def on_window_closing(window):
    """pywebview 'closing' event handler.

    This is the single choke point for window close attempts:
      - window close button  -> windowShouldClose_  -> events.closing
      - File > Close (Cmd+W) -> JS closeWindow() -> window.destroy() -> close
      - app quit teardown may also close windows after applicationShouldTerminate_

    It runs synchronously on the UI path, so it must stay non-blocking. Dirty
    documents are intercepted and handed back to JS for an async Save / Don't
    Save / Cancel prompt. Once the user confirms close, we:
      1. Ask JS to stop all timers / pending bridge traffic so no new
         JS->Python calls fire during WKWebView teardown.
      2. Persist a draft of unsaved content (cached_content is kept fresh by
         debounced JS store_content() calls).
      3. Remove only this window from registries; normal last-window close does
         not mark the app as quitting.
    """
    try:
        _set_active_window(window)
        api = _window_apis.get(id(window)) or _main_api_ref
        if api and api.is_dirty and not api.close_confirmed:
            if api.cached_content is not None:
                try:
                    _write_draft(api.file_path, api.cached_content, api.document_id, api.revision, hashlib.sha256(api.file_content.encode('utf-8')).hexdigest())
                except Exception:
                    log_exception('write draft during close prompt failed')
            try:
                _dispatch_js_to(window, 'promptBeforeClose(true)')
            except Exception:
                pass
            return False
        _save_window_geometry(window)
        # If this is the last window and the user is not explicitly quitting,
        # keep the app alive by blanking it and HIDING it instead of closing.
        # Hiding (rather than destroying) keeps the NSWindow/pywebview state
        # healthy so Finder double-click and Dock reopen work reliably, and the
        # red close button still visibly "closes" the window for the user.
        if (not _QUIT_REQUESTED.is_set() and _is_last_window(window) and
                not (api and api.close_confirmed)):
            _hide_last_window(window, api)
            return False
        try:
            _dispatch_js_to(window, 'prepareForClose()')
        except Exception:
            pass
        if api and api.is_dirty and api.cached_content is not None:
            try:
                _write_draft(api.file_path, api.cached_content, api.document_id, api.revision, hashlib.sha256(api.file_content.encode('utf-8')).hexdigest())
            except Exception:
                log_exception('write draft during close failed')
        return _allow_close(window)
    except Exception:
        log_exception('window closing failed')
        return False


def _is_app_quitting():
    """True only during an explicit app quit, not normal last-window close."""
    if not _QUIT_REQUESTED.is_set():
        return False
    try:
        import webview.platforms.cocoa as cocoa
        if not cocoa.BrowserView.app.isRunning():
            return True
        if not _window_apis and cocoa.BrowserView.instances == {}:
            return True
    except Exception:
        return not _window_apis
    return False


def _start_quit_watchdog():
    """Guarantee the process terminates on quit.

    Normal quit: closing event -> window teardown -> app.stop_ -> start()
    returns -> interpreter shutdown. That path can still deadlock if a
    non-daemon pywebview bridge thread is blocked in evaluate_js while the
    runloop is gone (the historical 'freezes on quit' bug). The watchdog is a
    daemon thread, so it keeps running while the main thread is stuck joining
    non-daemon threads; once the app is in the quitting state for longer than
    QUIT_FORCE_EXIT_DELAY, it force-exits. All user data is already persisted
    to drafts/config before the close was allowed, so os._exit is safe.
    """
    def _watch():
        quitting_since = None
        while True:
            if not _QUIT_REQUESTED.wait(timeout=0.5):
                quitting_since = None
                continue
            if _is_app_quitting():
                now = time.monotonic()
                if quitting_since is None:
                    quitting_since = now
                elif now - quitting_since >= QUIT_FORCE_EXIT_DELAY:
                    os._exit(0)
            else:
                # Some windows are still open -> this was not a real quit.
                quitting_since = None
                _QUIT_REQUESTED.clear()

    threading.Thread(target=_watch, daemon=True, name='quit-watchdog').start()


def patch_evaluate_js():
    """Make pywebview's cocoa evaluate_js deadlock-proof.

    Stock implementation: AppHelper.callAfter(eval) + Semaphore.acquire().
    If the main runloop is gone (teardown after app.stop_), 'eval' never runs
    and the semaphore never releases -> the calling thread blocks forever.
    pywebview's JS-bridge result threads are non-daemon, so interpreter
    shutdown joins them forever -> process never exits. The patched version
    returns immediately when the runloop is not running and bounds the wait
    with EVALUATE_JS_TIMEOUT, so a stuck call degrades to None instead of
    hanging the process.
    """
    if not HAS_COCOA:
        return
    try:
        import webview.platforms.cocoa as cocoa
        BrowserView = cocoa.BrowserView

        def _safe_evaluate_js(self, script, parse_json=True):
            if not self.webview or not BrowserView.app.isRunning():
                raise RuntimeError('native-javascript-window-closed')

            class JSResult:
                result = None
                error = None
                result_semaphore = threading.Semaphore(0)

            def handler(result, error):
                JSResult.error = error
                if parse_json and result:
                    try:
                        JSResult.result = json.loads(result)
                    except Exception:
                        JSResult.result = result
                else:
                    JSResult.result = result
                try:
                    JSResult.result_semaphore.release()
                except Exception:
                    pass

            def eval_():
                try:
                    self.webview.evaluateJavaScript_completionHandler_(script, handler)
                except Exception as error:
                    JSResult.error = error
                    try:
                        JSResult.result_semaphore.release()
                    except Exception:
                        pass

            cocoa.AppHelper.callAfter(eval_)
            timeout = (EVALUATE_JS_TIMEOUT if _QUIT_REQUESTED.is_set()
                       else (EVALUATE_JS_RUNTIME_TIMEOUT if _UI_READY.is_set() else EVALUATE_JS_STARTUP_TIMEOUT))
            if not JSResult.result_semaphore.acquire(timeout=timeout):
                raise TimeoutError('native-javascript-timeout')
            if JSResult.error is not None:
                raise RuntimeError('native-javascript-execution-failed')
            return JSResult.result

        BrowserView.evaluate_js = _safe_evaluate_js
    except Exception:
        log_exception('patch evaluate_js failed')


def _saved_window_geometry():
    from mdpreview_core.reading_state import visible_frame
    frame = load_config().get('window_frame')
    if not HAS_COCOA:
        return {}
    try:
        from AppKit import NSScreen
        screens = [screen.visibleFrame() for screen in NSScreen.screens()]
        rects = [[r.origin.x, r.origin.y, r.size.width, r.size.height] for r in screens]
        if visible_frame(frame, rects):
            # Cocoa 的原点在屏幕下方；pywebview 使用主屏顶部坐标。
            top = NSScreen.screens()[0].frame().size.height
            return {'x': int(frame[0]), 'y': int(top-frame[1]-frame[3]), 'width': int(frame[2]), 'height': int(frame[3])}
    except Exception:
        pass
    return {}


def _save_window_geometry(window):
    try:
        import webview.platforms.cocoa as cocoa
        browser = cocoa.BrowserView.instances.get(getattr(window, 'uid', None))
        native = browser.window if browser is not None else window.native
        frame = native.frame()
        update_config({'window_frame': [frame.origin.x, frame.origin.y, frame.size.width, frame.size.height]})
    except Exception:
        pass


def _placement_for_new_window(width, height):
    """Where a new window goes: (pywebview Screen, x, y, width, height) or None.

    pywebview measures x/y from the top-left of the Screen it is given, so we
    choose the screen first. Preference: beside the window the user is looking
    at (same screen, cascaded); otherwise the last saved frame if it is still
    visible; otherwise None (caller falls back to defaults on the main screen).
    """
    if not HAS_COCOA:
        return None
    try:
        import webview.platforms.cocoa as cocoa
        from AppKit import NSScreen
        from mdpreview_core.reading_state import visible_frame
        ns_screens = list(NSScreen.screens())
        top_left = None  # Cocoa coordinates: (x, y of the window's top edge)
        screen = None
        win = _active_window_ref
        browser = cocoa.BrowserView.instances.get(getattr(win, 'uid', None)) if win else None
        native = browser.window if browser is not None else None
        if native is not None and native.isVisible() and not native.isMiniaturized() and native.screen() is not None:
            f, screen = native.frame(), native.screen()
            vf = screen.visibleFrame()
            width, height = int(f.size.width), int(f.size.height) + 28  # pywebview trims 28pt (title bar)
            x, y_top = f.origin.x + WINDOW_OFFSET, f.origin.y + f.size.height - WINDOW_OFFSET
            if x + width > vf.origin.x + vf.size.width or y_top - height < vf.origin.y:
                step = WINDOW_OFFSET * (1 + _window_count[0] % 5)
                x, y_top = vf.origin.x + step, vf.origin.y + vf.size.height - step
            top_left = (x, y_top)
        else:
            frame = load_config().get('window_frame')
            for candidate in ns_screens:
                vf = candidate.visibleFrame()
                if visible_frame(frame, [[vf.origin.x, vf.origin.y, vf.size.width, vf.size.height]]):
                    screen = candidate
                    top_left = (frame[0], frame[1] + frame[3])
                    width, height = int(frame[2]), int(frame[3]) + 28
                    break
        if screen is None or top_left is None:
            return None
        sf = screen.frame()
        match = next((sc for sc in webview.screens if int(sc.x) == int(sf.origin.x) and int(sc.y) == int(sf.origin.y)
                      and int(sc.width) == int(sf.size.width)), None)
        if match is None:
            return None
        return match, int(top_left[0] - sf.origin.x), int(sf.origin.y + sf.size.height - top_left[1]), width, height
    except Exception:
        log_exception('window placement failed')
        return None


def create_window(file_path=None, x=None, y=None):
    if file_path:
        file_path = os.path.abspath(file_path)
        if file_path in _opened_files:
            _focus_existing_file(file_path)
            return

    placement = _placement_for_new_window(900, 680) if x is None and y is None else None
    screen = None
    geometry = {}
    if placement:
        screen, x, y, width, height = placement
        geometry = {'width': width, 'height': height}
    else:
        # Explicit position (e.g. a tab dragged out), or nothing usable saved:
        # cascade from the default corner of the main screen.
        count = _window_count[0]
        if x is None or y is None:
            x = WINDOW_BASE_X + (count * WINDOW_OFFSET % 150)
            y = WINDOW_BASE_Y + (count * WINDOW_OFFSET % 150)
        saved = _saved_window_geometry()
        geometry = {k: saved[k] for k in ('width', 'height') if k in saved}
        try:
            screen = webview.screens[0] if HAS_COCOA and webview.screens else None  # primary display
        except Exception:
            screen = None

    html_path = get_resource_path('index.html')
    title = os.path.basename(file_path) if file_path else 'mdCanvas'

    if file_path:
        with _state_lock:
            already_open = file_path in _opened_files
            if not already_open:
                _opened_files.add(file_path)
        if already_open:
            _focus_existing_file(file_path)
            return
    win = None
    try:
        api = MarkdownAPI(file_path)
        win = webview.create_window(
            title=title,
            url=html_path,
            js_api=api,
            width=geometry.get('width', 900),
            height=geometry.get('height', 680),
            min_size=(680, 400),
            text_select=True,
            confirm_close=False,
            hidden=HAS_COCOA,
            x=x,
            y=y,
            screen=screen,
        )
        api.window = win
        with _state_lock:
            _window_apis[id(win)] = api
        _set_active_window(win)
        if HAS_COCOA:
            win.events.closing += on_window_closing
            _subscribe_js_ready(win)
        _window_count[0] += 1
        return win
    except Exception:
        if file_path and win is None:
            with _state_lock:
                _opened_files.discard(file_path)
        log_exception('create_window failed')


def _create_window_safely(file_path=None, x=None, y=None):
    """Create a window from whatever thread we are on.

    pywebview's webview.create_window only instantiates the native window
    when called from a Python thread whose name is not 'MainThread' (it
    short-circuits and only registers the window otherwise). And on cocoa, a
    NON-master window is created via AppHelper.callAfter(create), which hops
    back to the AppKit main thread — which is where NSWindow must be
    instantiated.

    So this always calls create_window from a background thread. The 'master
    uid' trap is handled by patch_window_close_behavior: it keeps exactly one
    anchor window in webview.windows after the last window closes, so a
    freshly created window always gets a 'child_*' uid and cocoa always uses
    the callAfter path (never tries to build the NSWindow on our thread).
    """
    if threading.current_thread().name == 'MainThread':
        threading.Thread(
            target=create_window, args=(file_path, x, y), daemon=True
        ).start()
    else:
        create_window(file_path, x, y)


def update_main_window(main_window, main_api, file_path, hash=''):
    """Update the main window with a new file (reused hidden window path)."""
    file_path = os.path.abspath(file_path)
    main_api.reset_to_untitled()
    main_api.file_path = file_path
    main_api.presentation_pending = HAS_COCOA
    main_api.pending_hash = hash or _pending_link_hashes.pop(os.path.realpath(file_path), '')
    main_api.is_untitled = False
    with _state_lock:
        _opened_files.add(file_path)
        _hidden_windows.pop(id(main_window), None)
    _set_active_window(main_window)
    try:
        if not main_api.presentation_pending:
            main_window.show()
    except Exception:
        pass

    def do_update():
        # Event-driven readiness: for a reused resident window the JS bridge is
        # already up (id in _windows_js_ready), so evaluate_js fires IMMEDIATELY.
        # For a cold-started window we fast-poll (50ms) until pywebview's loaded
        # event marks it ready, capped by WINDOW_JS_READY_TIMEOUT. The old code
        # slept a flat 300ms per attempt regardless of state, which wasted time
        # on every resident-window open.
        deadline = time.time() + WINDOW_JS_READY_TIMEOUT
        while True:
            if id(main_window) in _windows_js_ready:
                try:
                    from mdpreview_core.csp_bridge import run_body
                    run_body(main_window, 'reloadContent();')
                    main_window.set_title(_edited_title(os.path.basename(file_path), main_api.is_dirty))
                    _set_represented_file(main_window, file_path)
                    return
                except Exception:
                    pass
            if time.time() > deadline:
                return
            time.sleep(0.05)

    threading.Thread(target=do_update, daemon=True).start()


def _reuse_hidden_window_for_file(file_path):
    """Reuse the hidden blank window (from a last-window close) for a new file.

    Prevents leaking a hidden window: instead of creating a brand-new window
    next to the hidden one, the hidden window is shown, loaded with the file and
    given the file's title.
    """
    for wid, window in list(_hidden_windows.items()):
        api = _window_apis.get(wid)
        if api and api.is_untitled and not api.is_dirty and api.window:
            try:
                update_main_window(window, api, file_path)
            except Exception:
                log_exception('reuse hidden window failed')
            return True
    return False


def handle_opened_file(file_path, main_window=None, main_api=None, prefer_blank=False):
    """Handle a file opened via Apple Event or argv"""
    global _initial_file_handled

    if not file_path or not os.path.isfile(file_path):
        return

    valid_extensions = ('.md', '.markdown', '.mdown', '.mkd', '.mkdown', '.txt')
    if not file_path.lower().endswith(valid_extensions):
        return

    file_path = os.path.abspath(file_path)
    if file_path in _opened_files:
        _focus_existing_file(file_path)
        return

    if prefer_blank and main_window and main_api and main_api.is_untitled and not main_api.is_dirty:
        _initial_file_handled = True
        update_main_window(main_window, main_api, file_path)
        return

    # Prefer reusing a hidden blank window (kept alive after last-window
    # close) over creating a brand-new one, so we never leak hidden windows.
    if _reuse_hidden_window_for_file(file_path):
        _initial_file_handled = True
        return

    can_reuse_main_window = (
        not _initial_file_handled and main_window and main_api and
        main_api.is_untitled and not main_api.is_dirty
    )
    if can_reuse_main_window:
        _initial_file_handled = True
        update_main_window(main_window, main_api, file_path)
    else:
        _initial_file_handled = True
        # NSWindow must be created on the main thread; _create_window_safely
        # hops to the main thread if needed (background threads were fine on
        # old pywebview but now raise NSInternalInconsistencyException).
        _create_window_safely(file_path)


if HAS_COCOA:

    def _make_md_icon():
        """16pt template image with 'md' text (Retina-sharp via drawing handler).

        Measures the actual glyph size and centers it, so BOTH letters ('md')
        always fit inside the 16x16 canvas — drawInRect was clipping the 'd'.
        """
        try:
            from AppKit import (NSImage, NSFont, NSColor, NSDictionary, NSMakePoint,
                                NSFontAttributeName, NSForegroundColorAttributeName)
            from Foundation import NSString

            text = NSString.stringWithString_('md')
            canvas = 16
            # Largest font size that fits the canvas (step 0.5 down until it does).
            font_size = 12.0
            attrs = None
            text_size = None
            while font_size >= 8.0:
                attrs = NSDictionary.dictionaryWithObjects_forKeys_(
                    [NSFont.boldSystemFontOfSize_(font_size), NSColor.labelColor()],
                    [NSFontAttributeName, NSForegroundColorAttributeName])
                text_size = text.sizeWithAttributes_(attrs)
                if text_size.width <= canvas and text_size.height <= canvas:
                    break
                font_size -= 0.5

            def draw(rect):
                x = (rect.size.width - text_size.width) / 2.0
                # Slightly below optical center: drawAtPoint's y is the baseline,
                # and the glyph's visual center sits a touch high when fully
                # centered, so nudge down 2px.
                y = (rect.size.height - text_size.height) / 2.0 - 2.0
                text.drawAtPoint_withAttributes_(NSMakePoint(x, y), attrs)
                return True

            img = NSImage.imageWithSize_flipped_drawingHandler_((canvas, canvas), False, draw)
            img.setTemplate_(True)  # adapts to light/dark menu appearance
            return img
        except Exception:
            log_exception('make md icon failed')
            return None

    def _make_symbol_icon(name):
        try:
            from AppKit import NSImage
            icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, '')
            if icon is not None:
                icon.setTemplate_(True)
            return icon
        except Exception:
            return None

    def _set_symbol_icon(item, name):
        icon = _make_symbol_icon(name)
        if icon is not None:
            item.setImage_(icon)

    def _populate_recent_menu(menu):
        from AppKit import NSMenuItem
        menu.removeAllItems()
        for recent_path in load_config().get('recent_files', [])[:10]:
            # Do not probe privacy-gated paths until the user selects one.
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(os.path.basename(recent_path), 'openRecentFile:', '')
            item.setRepresentedObject_(recent_path)
            item.setToolTip_(recent_path)
            item.setTarget_(_view_menu_handler)
            menu.addItem_(item)

    def setup_all_menus():
        """Set up all custom menu items. Called once menus are ready."""
        global _view_menu_setup, _file_menu_setup, _app_menu_setup, _recent_menu_ref
        try:
            from AppKit import NSApplication, NSMenuItem, NSMenu
            from Foundation import NSObject

            main_menu = NSApplication.sharedApplication().mainMenu()
            if not main_menu:
                _view_menu_handler.performSelector_withObject_afterDelay_(
                    'setupAllMenusRetry:', None, 0.5
                )
                return

            # ── App menu: About + Check for Updates ──
            # Connect the default "About mdPreview" item to our handler
            app_menu_item = main_menu.itemAtIndex_(0)
            app_menu = app_menu_item.submenu()
            if app_menu and app_menu.numberOfItems() > 0 and not _app_menu_setup:
                about_item = app_menu.itemAtIndex_(0)
                if about_item:
                    about_item.setAction_('showAbout:')
                    about_item.setTarget_(_view_menu_handler)
                    _set_symbol_icon(about_item, 'info.circle')
                for idx in range(app_menu.numberOfItems() - 1, 0, -1):
                    item = app_menu.itemAtIndex_(idx)
                    title = str(item.title() or '')
                    action = str(item.action() or '')
                    if title in ('Preferences…', 'Preferences...', '偏好设置…', '偏好设置...') or action == 'showPreferences:':
                        app_menu.removeItemAtIndex_(idx)
                # Insert "Check for Updates…" after the standard About item.
                update_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Check for Updates…", "检查更新…"), "checkForUpdates:", "")
                update_item.setTarget_(_view_menu_handler)
                _set_symbol_icon(update_item, 'arrow.triangle.2.circlepath')
                app_menu.insertItem_atIndex_(update_item, 1)
                _app_menu_setup = True

            # ── View menu: Increase/Decrease Width ──
            if not _view_menu_setup:
                view_menu = None
                for i in range(main_menu.numberOfItems()):
                    item = main_menu.itemAtIndex_(i)
                    sub = item.submenu()
                    if sub and sub.title() in ('View', '显示', '视图', _t('View', '显示')):
                        view_menu = sub
                        break

                if view_menu:
                    # Rebuild the whole menu so separators and native items have
                    # a stable order.
                    first_section_end = view_menu.numberOfItems()
                    for idx in range(view_menu.numberOfItems()):
                        if view_menu.itemAtIndex_(idx).isSeparatorItem():
                            first_section_end = idx + 1
                            break
                    while view_menu.numberOfItems() > first_section_end:
                        view_menu.removeItemAtIndex_(first_section_end)
                    # Every document is its own window, so drop AppKit's tab
                    # and system full-screen items (ours is added below);
                    # otherwise "Enter Full Screen" appears twice.
                    while first_section_end > 0:
                        view_menu.removeItemAtIndex_(0)
                        first_section_end -= 1

                    # Section 2: Preview/Source + Outline.
                    toggle_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                        _t("Toggle Preview / Source", "切换预览 / 源码"), "toggleView:", "e")
                    toggle_item.setKeyEquivalentModifierMask_(1 << 20)  # Command
                    global _toggle_menu_item
                    _toggle_menu_item = toggle_item
                    try:
                        from mdpreview_core.settings import settings as _settings_of
                        _apply_toggle_shortcut(_settings_of(load_config()).get('toggle_shortcut'))
                    except Exception:
                        pass
                    md_icon = _make_md_icon()
                    if md_icon is not None:
                        toggle_item.setImage_(md_icon)
                    toggle_item.setTarget_(_view_menu_handler)
                    view_menu.insertItem_atIndex_(toggle_item, first_section_end)
                    outline_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Show/Hide Outline", "显示/隐藏大纲"), "toggleOutline:", "o")
                    outline_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 19))  # Cmd+Option+O
                    _set_symbol_icon(outline_item, 'list.bullet.rectangle')
                    view_menu.insertItem_atIndex_(outline_item, first_section_end + 1)
                    bar_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Always Show Formatting Bar", "始终显示格式工具条"), "toggleFormatBar:", "t")
                    bar_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 19))  # Cmd+Option+T
                    try:
                        bar_item.setState_(1 if __import__('mdpreview_core.settings', fromlist=['settings']).settings(load_config()).get('format_bar') else 0)
                    except Exception:
                        pass
                    view_menu.insertItem_atIndex_(bar_item, first_section_end + 2)
                    view_menu.insertItem_atIndex_(NSMenuItem.separatorItem(), first_section_end + 3)

                    # Section 3: Full Screen.
                    fullscreen_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Enter Full Screen", "进入全屏幕"), "toggleFullScreen:", "f")
                    fullscreen_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 18))  # Ctrl+Cmd+F，macOS 标准全屏快捷键
                    _set_symbol_icon(fullscreen_item, 'arrow.up.left.and.arrow.down.right')
                    view_menu.insertItem_atIndex_(fullscreen_item, first_section_end + 4)
                    view_menu.insertItem_atIndex_(NSMenuItem.separatorItem(), first_section_end + 5)

                    # Section 4: width and text-size controls.
                    inc_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Increase Width", "加宽"), "increaseWidth:", "=")
                    inc_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 19))
                    _set_symbol_icon(inc_item, 'arrow.left.and.right')
                    view_menu.insertItem_atIndex_(inc_item, first_section_end + 6)
                    dec_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Decrease Width", "变窄"), "decreaseWidth:", "-")
                    dec_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 19))
                    _set_symbol_icon(dec_item, 'arrow.left.and.right')
                    view_menu.insertItem_atIndex_(dec_item, first_section_end + 7)
                    reset_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Reset Width", "重置宽度"), "resetWidth:", "0")
                    reset_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 19))
                    _set_symbol_icon(reset_item, 'arrow.uturn.left')
                    view_menu.insertItem_atIndex_(reset_item, first_section_end + 8)
                    zoom_in_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Bigger Text", "放大文字"), "zoomIn:", "=")
                    zoom_in_item.setKeyEquivalentModifierMask_(1 << 20)
                    _set_symbol_icon(zoom_in_item, 'textformat.size.larger')
                    view_menu.insertItem_atIndex_(zoom_in_item, first_section_end + 9)
                    zoom_out_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Smaller Text", "缩小文字"), "zoomOut:", "-")
                    zoom_out_item.setKeyEquivalentModifierMask_(1 << 20)
                    _set_symbol_icon(zoom_out_item, 'textformat.size.smaller')
                    view_menu.insertItem_atIndex_(zoom_out_item, first_section_end + 10)
                    outline_item.setTarget_(_view_menu_handler)
                    inc_item.setTarget_(_view_menu_handler)
                    dec_item.setTarget_(_view_menu_handler)
                    reset_item.setTarget_(_view_menu_handler)
                    zoom_in_item.setTarget_(_view_menu_handler)
                    zoom_out_item.setTarget_(_view_menu_handler)
                    reset_font = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t('Reset Font Size', '重置字号'), 'resetFontSize:', '0')
                    reset_font.setKeyEquivalentModifierMask_(1 << 20)
                    reset_font.setTarget_(_view_menu_handler)
                    _set_symbol_icon(reset_font, 'textformat.size')
                    view_menu.addItem_(reset_font)
                    preferences = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t('Settings…', '设置…'), 'openSettings:', ',')
                    preferences.setKeyEquivalentModifierMask_(1 << 20)
                    preferences.setTarget_(_view_menu_handler)
                    _set_symbol_icon(preferences, 'gearshape')
                    main_menu.itemAtIndex_(0).submenu().insertItem_atIndex_(preferences, 1)
                    _view_menu_setup = True

            # ── File menu: Properties ──
            if not _file_menu_setup:
                file_menu = None
                file_menu_index = -1
                for i in range(main_menu.numberOfItems()):
                    item = main_menu.itemAtIndex_(i)
                    sub = item.submenu()
                    if sub and sub.title() in ('File', '文件', _t('File', '文件')):
                        file_menu = sub
                        file_menu_index = i
                        break

                if not file_menu:
                    # Create File menu since it doesn't exist
                    file_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("File", "文件"), None, "")
                    file_menu = NSMenu.alloc().initWithTitle_(_t("File", "文件"))
                    file_item.setSubmenu_(file_menu)
                    # Insert at the beginning (before the empty title item or Edit)
                    main_menu.insertItem_atIndex_(file_item, 1)
                    file_menu_index = 1

                if file_menu:
                    file_menu.addItem_(NSMenuItem.separatorItem())
                    open_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Open File…", "打开文件…"), "openFile:", "o")
                    open_item.setTarget_(_view_menu_handler)
                    file_menu.addItem_(open_item)
                    clip_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("New from Clipboard", "从剪贴板新建"), "newFromClipboard:", "n")
                    clip_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 19))  # Option+Command+N
                    clip_item.setTarget_(_view_menu_handler)
                    file_menu.addItem_(clip_item)
                    recent_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Open Recent", "打开最近"), None, "")
                    recent_menu = NSMenu.alloc().initWithTitle_(_t("Open Recent", "打开最近"))
                    _populate_recent_menu(recent_menu)
                    recent_menu.setDelegate_(_view_menu_handler)
                    _recent_menu_ref = recent_menu
                    recent_item.setSubmenu_(recent_menu)
                    file_menu.addItem_(recent_item)
                    close_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Close", "关闭"), "closeWindow:", "w")
                    close_item.setTarget_(_view_menu_handler)
                    file_menu.addItem_(close_item)
                    file_menu.addItem_(NSMenuItem.separatorItem())
                    # Save / Save As: native menu items are needed because macOS
                    # may consume Cmd+S before the webview keydown handler sees it.
                    save_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Save", "保存"), "saveFile:", "s")
                    save_item.setTarget_(_view_menu_handler)
                    file_menu.addItem_(save_item)
                    save_as_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Save As…", "另存为…"), "saveAsFile:", "s")
                    save_as_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 17))  # Cmd+Shift+S
                    save_as_item.setTarget_(_view_menu_handler)
                    file_menu.addItem_(save_as_item)
                    file_menu.addItem_(NSMenuItem.separatorItem())
                    export_as_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                        _t("Export As…", "导出为…"), "exportAs:", "")
                    export_as_item.setTarget_(_view_menu_handler)
                    try:
                        from AppKit import NSImage
                        icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
                            'square.and.arrow.up', '')
                        if icon is not None:
                            export_as_item.setImage_(icon)
                    except Exception:
                        pass
                    file_menu.addItem_(export_as_item)
                    print_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Print…", "打印…"), "printDocument:", "p")
                    print_item.setTarget_(_view_menu_handler)
                    file_menu.addItem_(print_item)
                    share_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Share…", "共享…"), "shareDocument:", "")
                    share_item.setTarget_(_view_menu_handler)
                    try:
                        _set_symbol_icon(share_item, 'square.and.arrow.up')
                    except Exception:
                        pass
                    file_menu.addItem_(share_item)
                    file_menu.addItem_(NSMenuItem.separatorItem())
                    # New File
                    new_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("New", "新建"), "newFile:", "n")
                    new_item.setTarget_(_view_menu_handler)
                    file_menu.addItem_(new_item)
                    # Properties
                    props_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Properties", "属性"), "showProperties:", "i")
                    props_item.setKeyEquivalentModifierMask_(1 << 20)
                    file_menu.addItem_(props_item)
                    props_item.setTarget_(_view_menu_handler)
                    _file_menu_setup = True

            # ── Edit menu: Find ──
            if not _app_menu_setup or not getattr(_view_menu_handler, '_edit_menu_setup', False):
                edit_menu = None
                for i in range(main_menu.numberOfItems()):
                    item = main_menu.itemAtIndex_(i)
                    sub = item.submenu()
                    if sub and sub.title() in ('Edit', '编辑', _t('Edit', '编辑')):
                        edit_menu = sub
                        break

                if edit_menu and not getattr(_view_menu_handler, '_edit_menu_setup', False):
                    # "Paste as Markdown": insert right after the native Paste
                    # item (or at the top of the Edit menu if it is absent).
                    # Cmd+Shift+V overrides macOS' default "Paste and Match Style".
                    # Undo / Redo go to the first responder (the web view), which
                    # owns the editing history. Add them when AppKit's menu has none.
                    existing_actions = [str(edit_menu.itemAtIndex_(i).action() or '')
                                        for i in range(edit_menu.numberOfItems())]
                    if 'undo:' not in existing_actions:
                        undo_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t('Undo', '撤销'), 'undo:', 'z')
                        undo_item.setKeyEquivalentModifierMask_(1 << 20)
                        redo_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t('Redo', '重做'), 'redo:', 'z')
                        redo_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 17))
                        edit_menu.insertItem_atIndex_(undo_item, 0)
                        edit_menu.insertItem_atIndex_(redo_item, 1)
                        edit_menu.insertItem_atIndex_(NSMenuItem.separatorItem(), 2)
                    paste_insert_at = 0
                    for idx in range(edit_menu.numberOfItems()):
                        it = edit_menu.itemAtIndex_(idx)
                        act = str(it.action() or '')
                        if act == 'paste:':
                            paste_insert_at = idx + 1
                            break
                    paste_md_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                        _t("Paste as Markdown", "粘贴为 Markdown"), "pasteAsMarkdown:", "v")
                    paste_md_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 17))  # Cmd+Shift
                    _set_symbol_icon(paste_md_item, 'doc.richtext')
                    paste_md_item.setTarget_(_view_menu_handler)
                    edit_menu.insertItem_atIndex_(paste_md_item, paste_insert_at)
                    for label, action, modifier in [(_t('Copy as Rich Text', '复制为富文本'), 'copyAsRichText:', 1 << 17), (_t('Copy as Markdown', '复制为 Markdown'), 'copyAsMarkdown:', 1 << 19)]:
                        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label, action, 'c')
                        item.setKeyEquivalentModifierMask_((1 << 20) | modifier)
                        item.setTarget_(_view_menu_handler)
                        edit_menu.insertItem_atIndex_(item, paste_insert_at + 1)

                    edit_menu.addItem_(NSMenuItem.separatorItem())
                    find_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Find", "查找"), "findAction:", "f")
                    find_item.setTarget_(_view_menu_handler)
                    edit_menu.addItem_(find_item)
                    find_next_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Find Next", "查找下一个"), "findNextAction:", "g")
                    find_next_item.setTarget_(_view_menu_handler)
                    edit_menu.addItem_(find_next_item)
                    find_prev_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Find Previous", "查找上一个"), "findPrevAction:", "g")
                    find_prev_item.setKeyEquivalentModifierMask_((1 << 20) | (1 << 17))  # Cmd+Shift+G
                    find_prev_item.setTarget_(_view_menu_handler)
                    edit_menu.addItem_(find_prev_item)
                    goto_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t("Go to Heading…", "跳转到标题…"), "openGoToHeading:", "j")
                    goto_item.setKeyEquivalentModifierMask_(1 << 20)  # Cmd+J
                    goto_item.setTarget_(_view_menu_handler)
                    edit_menu.addItem_(goto_item)
                    _view_menu_handler._edit_menu_setup = True

            if not getattr(_view_menu_handler, '_help_menu_setup', False):
                help_menu = NSMenu.alloc().initWithTitle_(_t('Help', '帮助'))
                help_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t('Help', '帮助'), None, '')
                help_item.setSubmenu_(help_menu)
                for title, action in [(_t('mdCanvas Help', 'mdCanvas 帮助'), 'appHelp:'),
                                      (_t('Keyboard Shortcuts', '快捷键一览'), 'keyboardShortcuts:'),
                                      (_t('Open Example', '打开示例文档'), 'openExample:'),
                                      (_t('Report Issue…', '报告问题…'), 'reportIssue:'),
                                      (_t('Export Diagnostics…', '导出诊断信息…'), 'exportDiagnostics:')]:
                    item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, '')
                    item.setTarget_(_view_menu_handler)
                    help_menu.addItem_(item)
                main_menu.addItem_(help_item)
                NSApplication.sharedApplication().setHelpMenu_(help_menu)
                cli_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t('Install Command Line Tool…', '安装命令行工具…'), 'installCommandLine:', '')
                cli_item.setTarget_(_view_menu_handler)
                main_menu.itemAtIndex_(0).submenu().addItem_(cli_item)
                default_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(_t('Set as Default for Markdown Files…', '设为 Markdown 文件的默认打开方式…'), 'setDefaultMarkdownApp:', '')
                default_item.setTarget_(_view_menu_handler)
                main_menu.itemAtIndex_(0).submenu().addItem_(default_item)
                _view_menu_handler._help_menu_setup = True
            with open(get_resource_path('frontend/shortcuts.json'), encoding='utf-8') as stream:
                shortcuts = {item['action']: item for item in json.load(stream)}
            masks = {'command': 1 << 20, 'shift': 1 << 17, 'option': 1 << 19, 'control': 1 << 18}
            def apply_shortcuts(menu):
                for item in menu.itemArray():
                    shortcut = shortcuts.get(str(item.action() or ''))
                    if shortcut:
                        item.setKeyEquivalent_(shortcut['key'])
                        item.setKeyEquivalentModifierMask_(sum(masks[m] for m in shortcut['modifiers']))
                        item.setTitle_(_t(shortcut['en'], shortcut['zh']))
                    if item.submenu():
                        apply_shortcuts(item.submenu())
            apply_shortcuts(main_menu)
            # pywebview 创建的系统标准菜单是英文的：按界面语言重新命名（匹配英文原标题）
            standard_titles = {
                'Edit': _t('Edit', '编辑'), 'View': _t('View', '显示'), 'Undo': _t('Undo', '撤销'), 'Redo': _t('Redo', '重做'),
                'Cut': _t('Cut', '剪切'), 'Copy': _t('Copy', '复制'), 'Paste': _t('Paste', '粘贴'), 'Select All': _t('Select All', '全选'),
                'AutoFill': _t('AutoFill', '自动填充'), 'Start Dictation…': _t('Start Dictation…', '开始听写…'),
                'Emoji & Symbols': _t('Emoji & Symbols', '表情与符号'), 'Services': _t('Services', '服务'),
                'Hide mdCanvas': _t('Hide mdCanvas', '隐藏 mdCanvas'), 'Hide Others': _t('Hide Others', '隐藏其他'),
                'Show All': _t('Show All', '全部显示'), 'Quit mdCanvas': _t('Quit mdCanvas', '退出 mdCanvas'),
                'Quit and Keep Windows': _t('Quit and Keep Windows', '退出并保留窗口'), 'About mdCanvas': _t('About mdCanvas', '关于 mdCanvas'),
                'Hide mdPreview': _t('Hide mdCanvas', '隐藏 mdCanvas'), 'Quit mdPreview': _t('Quit mdCanvas', '退出 mdCanvas'),
                'About mdPreview': _t('About mdCanvas', '关于 mdCanvas'),
            }
            def localize_standard(menu):
                for item in menu.itemArray():
                    title = str(item.title() or '')
                    if title not in standard_titles and item.submenu():
                        title = str(item.submenu().title() or '')
                    if title in standard_titles and standard_titles[title] != title:
                        item.setTitle_(standard_titles[title])
                        if item.submenu():
                            item.submenu().setTitle_(standard_titles[title])
                    if item.submenu():
                        localize_standard(item.submenu())
            localize_standard(main_menu)
        except Exception:
            log_exception('setup menus failed')

    def setup_view_menu():
        """Legacy — delegates to setup_all_menus."""
        setup_all_menus()

    def setup_file_menu():
        """Legacy — delegates to setup_all_menus."""
        setup_all_menus()

    def _dispatch_js_to(window, js_code):
        """Execute JS directly on a specific window's WKWebView (main thread safe).

        Uses evaluateJavaScript:completionHandler: directly (async) instead of
        pywebview's evaluate_js(), which can deadlock on the main thread or after
        the runloop stops.
        """
        if not window or not HAS_COCOA:
            return
        try:
            from webview.platforms.cocoa import BrowserView
            browser = BrowserView.instances.get(window.uid)
            if browser and browser.webview:
                browser.webview.evaluateJavaScript_completionHandler_(js_code, None)
        except Exception:
            pass

    def _dispatch_js(js_code):
        """Execute JS directly on WKWebView from the main thread.
        
        We bypass pywebview's evaluate_js() because it uses
        AppHelper.callAfter + semaphore.acquire() which deadlocks
        when called from the main thread (menu handler).
        Instead, we call WKWebView.evaluateJavaScript:completionHandler:
        directly — it's async and safe on the main thread.
        """
        try:
            from webview.platforms.cocoa import BrowserView
            ref = _get_target_window()
            if not ref:
                return
            browser = BrowserView.instances.get(ref.uid)
            if browser and browser.webview:
                browser.webview.evaluateJavaScript_completionHandler_(js_code, None)
        except Exception:
            log_exception('dispatch js failed')

    def _current_file_properties():
        ref = _get_target_window()
        api = _window_apis.get(id(ref)) if ref else None
        if api is None:
            api = _main_api_ref
        return api.get_file_properties() if api is not None else {
            'name': 'Untitled.md',
            'location': '',
            'size': 0,
            'sizeFormatted': '0 B',
            'modified': '',
            'created': '',
            'exists': False,
            'encoding': '',
        }

    def _show_native_properties_panel():
        """Show file properties in a standard native macOS window."""
        global _properties_panel_ref
        try:
            from AppKit import (
                NSBackingStoreBuffered, NSColor, NSFont, NSImage, NSImageScaleProportionallyUpOrDown,
                NSImageView, NSMakeRect, NSTextField, NSWindow,
                NSWindowStyleMaskClosable, NSWindowStyleMaskTitled,
            )
            props = _current_file_properties()
            name = props.get('name') or 'Untitled.md'
            location = props.get('location') or ''
            path_value = os.path.join(location, name) if location else name
            rows = [
                (_t('Name', '名称'), name),
                (_t('Path', '路径'), path_value),
                (_t('Size', '大小'), f"{props.get('sizeFormatted') or '0 B'} ({props.get('size') or 0} {_t('bytes', '字节')})"),
                (_t('Encoding', '编码'), props.get('encoding') or '-'),
                (_t('Modified', '修改时间'), props.get('modified') or '-'),
                (_t('Created', '创建时间'), props.get('created') or '-'),
            ]

            width = 560
            row_h = 30
            top_pad = 26
            bottom_pad = 24
            left_w = 150
            right_x = left_w + 14
            right_w = width - right_x - 20
            label_w = 78
            value_w = right_w - label_w - 8
            label_font = NSFont.systemFontOfSize_(12)
            value_font = NSFont.systemFontOfSize_(12)
            path_label = _t('Path', '路径')
            try:
                from AppKit import NSFontAttributeName
                from Foundation import NSString
                path_text = NSString.stringWithString_(str(path_value))
                path_width = path_text.sizeWithAttributes_({NSFontAttributeName: value_font}).width
            except Exception:
                path_width = len(str(path_value)) * 7
            path_needs_wrap = path_width > value_w
            row_heights = [52 if label == path_label and path_needs_wrap else row_h for label, _ in rows]
            height = top_pad + bottom_pad + sum(row_heights)
            panel = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, width, height),
                NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
                NSBackingStoreBuffered,
                False,
            )
            panel.setTitle_(_t('File Properties', '文件属性'))
            panel.setReleasedWhenClosed_(False)
            panel.setBackgroundColor_(NSColor.windowBackgroundColor())
            content = panel.contentView()

            icon_size = 72
            icon_x = (left_w - icon_size) / 2 + 8
            icon_y = (height - icon_size) / 2
            icon_view = NSImageView.alloc().initWithFrame_(NSMakeRect(icon_x, icon_y, icon_size, icon_size))
            icon = NSImage.alloc().initWithContentsOfFile_(get_resource_path('doc_icon.icns'))
            if icon is not None:
                icon_view.setImage_(icon)
            icon_view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
            content.addSubview_(icon_view)

            y = height - top_pad
            for (label, value), current_row_h in zip(rows, row_heights):
                is_wrapped_path = label == path_label and path_needs_wrap
                value_h = 46 if is_wrapped_path else 24
                row_bottom = y - current_row_h
                label_field = NSTextField.labelWithString_(label)
                label_field.setFrame_(NSMakeRect(right_x, row_bottom + current_row_h - 22, label_w, 18))
                label_field.setFont_(label_font)
                label_field.setTextColor_(NSColor.secondaryLabelColor())
                content.addSubview_(label_field)

                value_field = NSTextField.alloc().initWithFrame_(NSMakeRect(right_x + label_w + 8, row_bottom + current_row_h - value_h - 2, value_w, value_h))
                value_field.setStringValue_(str(value))
                value_field.setFont_(value_font)
                value_field.setEditable_(False)
                value_field.setSelectable_(True)
                value_field.setBezeled_(False)
                value_field.setDrawsBackground_(False)
                value_field.setLineBreakMode_(0 if is_wrapped_path else 4)
                value_field.setUsesSingleLineMode_(not is_wrapped_path)
                content.addSubview_(value_field)
                y = row_bottom

            panel.center()
            panel.makeKeyAndOrderFront_(None)
            _properties_panel_ref = panel
        except Exception:
            log_exception('show native properties failed')
            try:
                from AppKit import NSAlert
                alert = NSAlert.alloc().init()
                alert.setMessageText_(_t('File Properties', '文件属性'))
                alert.setInformativeText_(_t('Could not open the native properties window.', '无法打开原生属性窗口。'))
                alert.runModal()
            except Exception:
                pass

    # Dynamically create an ObjC class to handle menu actions
    from Foundation import NSObject

    class ViewMenuHandler(NSObject):
        def menuNeedsUpdate_(self, menu):
            _populate_recent_menu(menu)

        def toggleView_(self, sender):
            _dispatch_js('toggleView()')

        def increaseWidth_(self, sender):
            _dispatch_js('adjustPageWidth(40)')

        def decreaseWidth_(self, sender):
            _dispatch_js('adjustPageWidth(-40)')

        def shareDocument_(self, sender):
            _share_active_document()

        def setDefaultMarkdownApp_(self, sender):
            _set_default_markdown_app(announce=True)

        def installCommandLine_(self, sender):
            _dispatch_js("Bridge.call('install_cli').then(r=>showStatus(r.success?'CLI: '+r.path+' — PATH: '+r.addToPath:r.error,!r.success))")

        def appHelp_(self, sender):
            _dispatch_js("Bridge.callSafe('open_external_link','https://github.com/tahoeliu/mdPreview#readme')")

        def keyboardShortcuts_(self, sender):
            _dispatch_js('Onboarding.shortcuts()')

        def openExample_(self, sender):
            _dispatch_js('Onboarding.example()')

        def reportIssue_(self, sender):
            _dispatch_js("Bridge.callSafe('report_issue')")

        def exportDiagnostics_(self, sender):
            _dispatch_js('Onboarding.diagnostics()')

        def openSettings_(self, sender):
            _open_native_settings()

        def resetFontSize_(self, sender):
            _dispatch_js('resetFontSize()')

        def resetWidth_(self, sender):
            _dispatch_js('resetPageWidth()')

        def zoomIn_(self, sender):
            _dispatch_js('zoomIn()')

        def zoomOut_(self, sender):
            _dispatch_js('zoomOut()')

        def toggleOutline_(self, sender):
            _dispatch_js('toggleToc()')

        def toggleFormatBar_(self, sender):
            try:
                sender.setState_(0 if sender.state() else 1)
            except Exception:
                pass
            _dispatch_js('toggleFormatBar()')

        def showProperties_(self, sender):
            _show_native_properties_panel()

        def saveFile_(self, sender):
            _dispatch_js('saveFile()')

        def saveAsFile_(self, sender):
            _dispatch_js('saveAsFile()')

        def openFile_(self, sender):
            _dispatch_js('openFile()')

        def openRecentFile_(self, sender):
            try:
                path = sender.representedObject()
                window = _get_target_window()
                handle_opened_file(str(path), window, api_for_window(window), prefer_blank=True)
            except Exception:
                log_exception('open recent file failed')

        def closeWindow_(self, sender):
            global _properties_panel_ref, _about_window_ref
            try:
                try:
                    from mdpreview_core import native_settings as _ns
                    sc = getattr(_ns, '_controller', None)
                    sw = getattr(sc, 'window', None) if sc is not None else None
                    if sw is not None and sw.isVisible() and sw.isKeyWindow():
                        sc.close_animated()
                        return
                except Exception:
                    pass
                if _properties_panel_ref and _properties_panel_ref.isVisible():
                    _properties_panel_ref.close()
                    return
            except Exception:
                pass
            # Dismiss the standard About panel with Cmd+W. It is not a normal
            # document window, so the default close path would otherwise ignore it.
            try:
                if _about_window_ref is not None and _about_window_ref.isVisible():
                    _about_window_ref.close()
                    return
            except Exception:
                pass
            _dispatch_js('closeWindow()')

        def exportAs_(self, sender):
            _dispatch_js('exportAs()')

        def printDocument_(self, sender):
            _dispatch_js('printDocument()')

        def newFile_(self, sender):
            # Open a new blank window (main-thread safe).
            _create_window_safely(None)

        def newFromClipboard_(self, sender):
            # AI-era entry: copy an answer anywhere, open it rendered at once.
            def run():
                win = create_window(None)
                if not win:
                    return
                deadline = time.time() + 10
                while time.time() < deadline and id(win) not in _windows_js_ready:
                    time.sleep(0.05)
                _dispatch_js_to(win, 'pasteClipboardAndRead()')
            threading.Thread(target=run, daemon=True).start()

        def findAction_(self, sender):
            _dispatch_js('openFindBar()')

        def copyAsRichText_(self, sender):
            _dispatch_js('copyAsRichText()')

        def copyAsMarkdown_(self, sender):
            _dispatch_js('copyAsMarkdown()')

        def pasteAsMarkdown_(self, sender):
            _dispatch_js('pasteAsMarkdown()')

        def findNextAction_(self, sender):
            _dispatch_js('findNext()')

        def openGoToHeading_(self, sender):
            _dispatch_js('openGoToHeading()')

        def findPrevAction_(self, sender):
            _dispatch_js('findPrev()')

        def checkForUpdates_(self, sender):
            _request_update(automatic=False, feedback_window=_get_target_window())

        def showAbout_(self, sender):
            """Show a custom native About window matching the system appearance."""
            global _about_window_ref
            try:
                from AppKit import (
                    NSApp, NSBackingStoreBuffered, NSFont, NSImage, NSImageScaleProportionallyUpOrDown,
                    NSImageView, NSMakeRect, NSTextField, NSWindow, NSWindowStyleMaskClosable,
                    NSWindowStyleMaskTitled, NSColor, NSCenterTextAlignment,
                    NSParagraphStyleAttributeName, NSFullSizeContentViewWindowMask,
                    NSFontAttributeName, NSLineBreakByWordWrapping
                )
                from Foundation import NSURL, NSMutableParagraphStyle, NSMakeRange

                if _about_window_ref is not None and _about_window_ref.isVisible():
                    _about_window_ref.makeKeyAndOrderFront_(None)
                    return

                width = 300
                height = 278
                panel = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                    NSMakeRect(0, 0, width, height),
                    NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSFullSizeContentViewWindowMask,
                    NSBackingStoreBuffered,
                    False,
                )
                panel.setTitlebarAppearsTransparent_(True)
                if hasattr(panel, 'setTitlebarSeparatorStyle_'):
                    panel.setTitlebarSeparatorStyle_(0)
                panel.setTitle_(_t('About mdCanvas', '关于 mdCanvas'))
                panel.setReleasedWhenClosed_(False)
                panel.setBackgroundColor_(NSColor.windowBackgroundColor())
                content = panel.contentView()
                try:
                    from mdpreview_core import native_glass
                    g_view, g_content, _is_native = native_glass.make_liquid_glass_view(
                        NSMakeRect(0, 0, width, height),
                        corner_radius=20.0,
                        light_tint_alpha=0.76,
                        dark_tint_alpha=0.66,
                    )
                    if g_view is not None and g_content is not None:
                        content.addSubview_(g_view)
                        content = g_content
                except Exception:
                    pass

                icon_size = 82
                icon_view = NSImageView.alloc().initWithFrame_(NSMakeRect((width - icon_size) / 2, 148, icon_size, icon_size))
                icon = NSImage.alloc().initWithContentsOfFile_(get_resource_path('app_icon.icns'))
                if icon is not None:
                    icon_view.setImage_(icon)
                icon_view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
                content.addSubview_(icon_view)

                title_font = NSFont.systemFontOfSize_weight_(20, 0.25)
                text_font = NSFont.systemFontOfSize_(13)
                small_font = NSFont.systemFontOfSize_(12)

                title = NSTextField.labelWithString_('mdCanvas')
                title.setFrame_(NSMakeRect(0, 104, width, 26))
                title.setAlignment_(NSCenterTextAlignment)
                title.setFont_(title_font)
                title.setTextColor_(NSColor.labelColor())
                content.addSubview_(title)

                version = NSTextField.labelWithString_(_t('Version ', '版本 ') + _get_current_version())
                version.setFrame_(NSMakeRect(0, 78, width, 20))
                version.setAlignment_(NSCenterTextAlignment)
                version.setFont_(text_font)
                version.setTextColor_(NSColor.secondaryLabelColor())
                content.addSubview_(version)

                credit = NSTextField.labelWithString_('Opensourced on GitHub\n©tahoeliu')
                credit.setFrame_(NSMakeRect(0, 18, width, 44))
                credit.setAlignment_(NSCenterTextAlignment)
                credit.setFont_(small_font)
                credit.setTextColor_(NSColor.secondaryLabelColor())
                credit.setEditable_(False)
                credit.setSelectable_(True)
                credit.setBezeled_(False)
                credit.setDrawsBackground_(False)
                credit.setUsesSingleLineMode_(False)
                credit.setLineBreakMode_(NSLineBreakByWordWrapping)
                try:
                    credit.cell().setWraps_(True)
                except Exception:
                    pass
                content.addSubview_(credit)

                try:
                    github_url = NSURL.URLWithString_('https://github.com/tahoeliu/mdPreview')
                    website_url = NSURL.URLWithString_('https://tahoeliu.com')
                    credit.setAllowsEditingTextAttributes_(True)
                    line_text = 'Opensourced on GitHub\n©tahoeliu'
                    attr = NSMutableAttributedString.alloc().initWithString_(line_text)
                    paragraph = NSMutableParagraphStyle.alloc().init()
                    paragraph.setAlignment_(NSCenterTextAlignment)
                    attr.addAttribute_value_range_(NSFontAttributeName, small_font, NSMakeRange(0, attr.length()))
                    attr.addAttribute_value_range_(NSParagraphStyleAttributeName, paragraph, NSMakeRange(0, attr.length()))
                    gh_start = line_text.index('GitHub')
                    attr.addAttribute_value_range_('NSLink', github_url, NSMakeRange(gh_start, len('GitHub')))
                    ct_start = line_text.index('©tahoeliu')
                    attr.addAttribute_value_range_('NSLink', website_url, NSMakeRange(ct_start, len('©tahoeliu')))
                    credit.setAttributedStringValue_(attr)
                except Exception:
                    pass

                panel.center()
                panel.makeKeyAndOrderFront_(None)
                _about_window_ref = panel
            except Exception:
                log_exception('show custom about failed')
                try:
                    NSApplication.sharedApplication().orderFrontStandardAboutPanel_(sender)
                except Exception:
                    pass

        def setupAllMenusRetry_(self, sender):
            setup_all_menus()

    _view_menu_handler = ViewMenuHandler.alloc().init()

    def patch_app_delegate():
        try:
            import webview.platforms.cocoa as cocoa
            AppDelegateClass = cocoa.BrowserView.AppDelegate

            def applicationShouldTerminateAfterLastWindowClosed_(self, application):
                return False

            def applicationShouldTerminate_(self, application):
                if _QUIT_APPROVED.is_set():
                    from mdpreview_core.settings import settings
                    from mdpreview_core.watcher import watcher
                    if settings(load_config())['restore_session']:
                        update_config({'session': [api.file_path for api in list(_window_apis.values()) if api.file_path and not api.is_untitled]})
                    watcher.stop.set()
                    _QUIT_REQUESTED.set()
                    return 1
                _begin_quit_confirmation()
                return 0  # NSTerminateCancel until each document has approved.

            def applicationShouldHandleReopen_hasVisibleWindows_(self, application, flag):
                """Dock icon click.

                Standard macOS document-app behavior: clicking the Dock icon
                must NOT spawn a new document when windows already exist. It
                only un-hides a hidden blank window (from a previous
                close-last-window) or, as a defensive fallback when the app has
                no windows at all, creates one.
                """
                try:
                    if _reopen_hidden_window():
                        return True
                    if _window_apis:
                        # Windows exist: reveal any window stuck waiting on initial
                        # presentation, or pull minimised/hidden/off-screen windows back.
                        _show_pending_or_unseen_windows()
                        _rescue_unseen_windows()
                        _ensure_windows_visible()
                        return True
                    _create_window_safely(None)
                    return True
                except Exception:
                    log_exception('handle reopen failed')
                    return True

            def applicationDidBecomeActive_(self, notification):
                _ensure_windows_visible()

            def applicationDidChangeScreenParameters_(self, notification):
                _ensure_windows_visible()

            def application_openFiles_(self, application, filenames):
                global _initial_file_handled
                count = filenames.count()
                logging.info('openFiles received: %d file(s)', count)
                for i in range(count):
                    path = str(filenames.objectAtIndex_(i))
                    handle_opened_file(path, _main_window_ref, _main_api_ref)
                application.replyToOpenOrPrint_(0)

            # NOTE: do NOT use objc.classAddMethod here. pywebview's AppDelegate
            # already defines applicationShouldTerminate_ (signature I@:@), and
            # classAddMethod raises BadPrototypeError for existing selectors,
            # which previously aborted the whole patch and left
            # application:openFiles: unregistered — breaking Finder double-click
            # open ("cannot open files in the Markdown Document format").
            # Class-attribute assignment via objc.selector both adds new methods
            # and overrides existing ones, with explicit ObjC signatures.
            def _install(py_name, sel_name, func, signature):
                wrapped = objc.selector(func, selector=sel_name, signature=signature)
                setattr(AppDelegateClass, py_name, wrapped)
                if not AppDelegateClass.instancesRespondToSelector_(sel_name):
                    raise RuntimeError('selector not installed: %r' % sel_name)

            installs = [
                ('applicationShouldTerminateAfterLastWindowClosed_',
                 b'applicationShouldTerminateAfterLastWindowClosed:',
                 applicationShouldTerminateAfterLastWindowClosed_, b'c@:@'),
                ('applicationShouldTerminate_',
                 b'applicationShouldTerminate:',
                 applicationShouldTerminate_, b'I@:@'),
                ('applicationShouldHandleReopen_hasVisibleWindows_',
                 b'applicationShouldHandleReopen:hasVisibleWindows:',
                 applicationShouldHandleReopen_hasVisibleWindows_, b'c@:@c'),
                ('application_openFiles_',
                 b'application:openFiles:',
                 application_openFiles_, b'v@:@@'),
                ('applicationDidBecomeActive_', b'applicationDidBecomeActive:', applicationDidBecomeActive_, b'v@:@'),
                ('applicationDidChangeScreenParameters_', b'applicationDidChangeScreenParameters:', applicationDidChangeScreenParameters_, b'v@:@'),
            ]
            for py_name, sel_name, func, signature in installs:
                try:
                    _install(py_name, sel_name, func, signature)
                except Exception:
                    log_exception('install delegate method failed: %r' % sel_name)
        except Exception:
            log_exception('patch app delegate failed')

    def patch_window_close_behavior():
        """Override windowWillClose_ to keep per-window teardown correct.

        pywebview's WindowDelegate.windowWillClose_ stops the NSApp runloop when
        the last window closes, which exits webview.start() and lets main() hit
        os._exit(0). With the blank-Untitled behavior in on_window_closing(), a
        clean last-window close is intercepted before it reaches here, so the
        app normally stays alive with a valid Untitled window. For the rare case
        where the last window really does close (e.g. the user forced close of a
        dirty document), we mirror pywebview's own cleanup and stop the runloop so
        the process exits cleanly instead of leaving a dead anchor window that
        breaks subsequent window creation.
        """
        try:
            import webview.platforms.cocoa as cocoa
            WD = cocoa.BrowserView.WindowDelegate

            def windowWillClose_(self, notification):
                i = cocoa.BrowserView.get_instance('window', notification.object())
                if i is None:
                    return
                # Per-window teardown (mirrors pywebview's own cleanup).
                i.webview.setNavigationDelegate_(None)
                i.webview.setUIDelegate_(None)
                del cocoa.BrowserView.instances[i.uid]
                if i.pywebview_window in webview.windows:
                    webview.windows.remove(i.pywebview_window)
                i.webview.loadHTMLString_baseURL_('', None)
                i.webview.removeFromSuperview()
                i.webview = None
                i.closed.set()
                if cocoa.BrowserView.instances == {}:
                    cocoa.BrowserView.app.setDelegate_(None)
                    cocoa.BrowserView._shared_app_delegate = None
                    cocoa.BrowserView.app.stop_(self)
                    cocoa.BrowserView.app.abortModal()

            WD.windowWillClose_ = objc.selector(
                windowWillClose_, selector=b'windowWillClose:', signature=b'v@:@')
            if not WD.instancesRespondToSelector_(b'windowWillClose:'):
                raise RuntimeError('windowWillClose: not installed')
        except Exception:
            log_exception('patch window close behavior failed')


def _start_log(stage):
    try:
        logging.info('[startup] %s: %.0fms' % (stage, (time.time() - _START_T0) * 1000))
    except Exception:
        pass


def _register_quicklook():
    """Finder 空格预览：把应用内置的预览扩展登记并启用（每个版本/位置只做一次）。"""
    if os.environ.get('MDPREVIEW_DATA_DIR') or not getattr(sys, 'frozen', False):
        return
    appex = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(sys.executable))), 'PlugIns', 'MDPreviewQuickLook.appex')
    if not os.path.isdir(appex):
        return
    stamp = _get_current_version() + '|' + appex
    config = load_config()
    if config.get('quicklook_registered') == stamp:
        return
    import subprocess
    for args in (['/usr/bin/pluginkit', '-a', appex], ['/usr/bin/pluginkit', '-e', 'use', '-i', 'tahoeliu.mdpreview.quicklook']):
        subprocess.run(args, capture_output=True, timeout=20, check=False)
    config['quicklook_registered'] = stamp
    save_config(config)


def main():
    global _initial_file_handled
    global _main_window_ref, _main_api_ref, _active_window_ref

    if '--headless-export' in sys.argv:
        from mdpreview_core.headless import run
        arguments = sys.argv[sys.argv.index('--headless-export') + 1:]
        os.environ['MDPREVIEW_DISABLE_UPDATES'] = '1'
        def prepare_webview():
            from mdpreview_core.csp_bridge import install
            install(get_resource_path)
            patch_evaluate_js()

        try:
            code = run(arguments, MarkdownAPI, get_resource_path, prepare_webview=prepare_webview)
        except Exception:
            print('headless: initialization or native export failed', file=sys.stderr)
            code = 2
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    from mdpreview_core.csp_bridge import install
    install(get_resource_path)
    _start_log('main entered')
    if HAS_COCOA:
        try:
            # One document per window: hides AppKit's "Show Tab Bar" menu items.
            from AppKit import NSWindow
            NSWindow.setAllowsAutomaticWindowTabbing_(False)
        except Exception:
            log_exception('disable window tabbing failed')
        patch_app_delegate()
        patch_window_close_behavior()
        patch_evaluate_js()

    file_paths = []
    valid_extensions = ('.md', '.markdown', '.mdown', '.mkd', '.mkdown', '.txt')
    if len(sys.argv) > 1:
        for arg in sys.argv[1:]:
            if arg and os.path.isfile(arg) and arg.lower().endswith(valid_extensions):
                file_paths.append(os.path.abspath(arg))
    file_path = file_paths[0] if file_paths else None

    if file_path:
        _initial_file_handled = True
        # macOS also delivers argv files as application:openFiles:; register
        # the path now so that event focuses this window instead of opening a
        # duplicate.
        with _state_lock:
            _opened_files.add(os.path.abspath(file_path))

    main_api = MarkdownAPI(file_path)
    html_path = get_resource_path('index.html')
    title = os.path.basename(file_path) if file_path else 'mdCanvas'

    _start_log('before create_window')
    placement = _placement_for_new_window(900, 680)
    first_screen, px, py, pw, ph = placement if placement else (None, None, None, 900, 680)
    main_window = webview.create_window(
        title=title,
        url=html_path,
        js_api=main_api,
        width=pw,
        height=ph,
        x=px, y=py, screen=first_screen,
        min_size=(680, 400),
        text_select=True,
        confirm_close=False,
        hidden=HAS_COCOA,
    )
    _start_log('after create_window')
    main_api.window = main_window
    _window_apis[id(main_window)] = main_api
    _main_window_ref = main_window
    _main_api_ref = main_api
    _active_window_ref = main_window
    _window_count[0] = 1  # count the main window so subsequent windows are offset

    for extra_path in file_paths[1:]:
        create_window(extra_path)

    if HAS_COCOA:
        # Official pywebview mechanism: subscribe to the 'closing' event.
        # Returning False from the handler cancels the close.
        main_window.events.closing += on_window_closing
        _subscribe_js_ready(main_window)
        setup_view_menu()
        setup_file_menu()

    # Post-startup tasks: run after the runloop starts so they don't delay
    # window display. These are non-critical for the initial render.
    if HAS_COCOA:
        def _post_startup():
            time.sleep(0.5)
            try:
                from mdpreview_core.settings import settings
                if settings(load_config())['restore_session']:
                    for saved_path in load_config().get('session', [])[:300]:
                        if isinstance(saved_path, str) and os.path.isfile(saved_path):
                            handle_opened_file(saved_path, main_window, main_api)
                _check_pending_install()
            except Exception:
                pass
            try:
                _register_quicklook()
            except Exception:
                pass
            if os.environ.get('MDPREVIEW_UPDATE_SMOKE'):
                return
            try:
                time.sleep(1.2)
                _offer_default_handler()
            except Exception:
                pass
        threading.Thread(target=_post_startup, daemon=True).start()
        if not os.environ.get('MDPREVIEW_DISABLE_UPDATES'):
            _schedule_startup_update_check()
    _start_quit_watchdog()
    _maybe_run_selftest(main_window)

    _start_log('before webview.start')
    webview.start(debug=False)
    _start_log('after webview.start')

    # ── Instant exit ──
    # At this point webview.start() has returned, meaning all windows are
    # closed, the runloop has stopped, all drafts/config are persisted by
    # on_window_closing. The Python interpreter would now try to join
    # non-daemon pywebview bridge threads (which can be stuck in semaphore
    # waits for EVALUATE_JS_TIMEOUT), causing a 1-2 second hang with a
    # spinning cursor. Since there is nothing left to do, exit immediately.
    os._exit(0)


_UI_READY_TIMEOUT = float(os.environ.get('MDPREVIEW_UI_READY_TIMEOUT') or 120)


def _write_ui_timeout_report(main_window, timeout):
    """Test mode only: record what the window and page look like when the page never reports ready."""
    report = {'timeout_s': timeout}
    finished = threading.Lock()

    def finish():
        if not finished.acquire(blocking=False):
            return
        try:
            _safe_write_text(os.path.join(APP_SUPPORT_DIR, 'ui-timeout.json'),
                             json.dumps(report, ensure_ascii=False, indent=1))
        except Exception as exc:
            logging.error('ui-timeout report not written: %r', exc)
        done.set()

    def on_main_thread():
        try:
            from AppKit import NSApplication, NSWorkspace
            app = NSApplication.sharedApplication()
            report['appActive'] = bool(app.isActive())
            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            report['frontmostApp'] = str(front.localizedName()) if front else None
            api = _window_apis.get(id(main_window))
            report['presentationPending'] = bool(api.presentation_pending) if api else None
            report['windows'] = [{'title': str(w.title()), 'visible': bool(w.isVisible()),
                                  'key': bool(w.isKeyWindow()), 'occlusionState': int(w.occlusionState())}
                                 for w in app.windows()]
        except Exception as exc:
            report['appError'] = repr(exc)
        try:
            from Quartz import CGSessionCopyCurrentDictionary
            session = CGSessionCopyCurrentDictionary() or {}
            report['screenLocked'] = bool(session.get('CGSSessionScreenIsLocked'))
        except Exception:
            report['screenLocked'] = None
        try:
            from webview.platforms.cocoa import BrowserView
            browser = BrowserView.instances.get(main_window.uid)
            view = browser.webview
            outline = getattr(main_window, '_native_outline', None)
            if outline is not None and getattr(outline, 'installed', False) is True:
                report['nativeOutline'] = {
                    'installed': True,
                    'rows': int(outline.outline.numberOfRows()),
                    'sidebarWidth': float(outline.sidebar_width()),
                    'webWidth': float(view.frame().size.width),
                    'containerWidth': float(browser.window.contentView().bounds().size.width),
                }
            fmt = getattr(main_window, '_native_format', None) or getattr(browser, '_native_format', None)
            if fmt is not None and getattr(fmt, 'installed', False) is True:
                host_view = getattr(fmt, 'host_view', None)
                bar_view = getattr(fmt, 'bar_view', None)
                host_frame = host_view.frame() if host_view is not None else None
                bar_frame = bar_view.frame() if bar_view is not None else None
                report['nativeFormat'] = {
                    'installed': True,
                    'visible': bool(getattr(fmt, '_visible', False)),
                    'barHidden': bool(bar_view.isHidden()) if bar_view is not None else None,
                    'barWidth': float(bar_frame.size.width) if bar_frame is not None else None,
                    'barHeight': float(bar_frame.size.height) if bar_frame is not None else None,
                    'hostWidth': float(host_frame.size.width) if host_frame is not None else None,
                    'hostHeight': float(host_frame.size.height) if host_frame is not None else None,
                    'webWidth': float(view.frame().size.width),
                    'webHeight': float(view.frame().size.height),
                    'webviewInHost': bool(host_view is not None and (view.isDescendantOf_(host_view) if hasattr(view, 'isDescendantOf_') else view.superview() is host_view)),
                    'buttonCount': len(getattr(fmt, 'buttons', {}) or {}),
                }
            find = getattr(main_window, '_native_find', None) or getattr(browser, '_native_find', None)
            if find is not None and getattr(find, 'installed', False) is True:
                host_view = getattr(find, 'host_view', None)
                overlay = getattr(find, 'overlay', None)
                host_frame = host_view.frame() if host_view is not None else None
                overlay_frame = overlay.frame() if overlay is not None else None
                report['nativeFind'] = {
                    'installed': True,
                    'visible': bool(getattr(find, '_visible', False)),
                    'source': bool(getattr(find, '_source', False)),
                    'overlayHidden': bool(overlay.isHidden()) if overlay is not None else None,
                    'overlayX': float(overlay_frame.origin.x) if overlay_frame is not None else None,
                    'overlayY': float(overlay_frame.origin.y) if overlay_frame is not None else None,
                    'overlayWidth': float(overlay_frame.size.width) if overlay_frame is not None else None,
                    'overlayHeight': float(overlay_frame.size.height) if overlay_frame is not None else None,
                    'hostWidth': float(host_frame.size.width) if host_frame is not None else None,
                    'hostHeight': float(host_frame.size.height) if host_frame is not None else None,
                    'overlayInHost': bool(host_view is not None and overlay is not None and overlay.superview() is host_view),
                }
            url = view.URL()
            report['url'] = str(url) if url else None
            report['loading'] = bool(view.isLoading())
            report['progress'] = float(view.estimatedProgress())
            probe = ("JSON.stringify({readyState: document.readyState, href: location.href, "
                     "visibilityState: document.visibilityState, hidden: document.hidden, "
                     "hasBridge: typeof Bridge !== 'undefined', "
                     "nativeChrome: document.documentElement.dataset.nativeChrome === 'true', "
                     "nativeOutline: document.documentElement.dataset.nativeOutline === 'true', "
                     "nativeFormat: document.documentElement.dataset.nativeFormat === 'true', "
                     "nativeFind: document.documentElement.dataset.nativeFind === 'true', "
                     "body: document.body ? document.body.innerText.slice(0, 300) : null})")

            def on_probe(result, error):
                report['probe'] = None if result is None else str(result)
                report['probeError'] = None if error is None else str(error)
                finish()

            view.evaluateJavaScript_completionHandler_(probe, on_probe)
            return
        except Exception as exc:
            report['webError'] = repr(exc)
        finish()

    done = threading.Event()
    try:
        from PyObjCTools import AppHelper
        # document_presented() -> repaint() -> window.show() -> _show() takes
        # two main-thread hops. Defer one extra turn for the post-ready report
        # so it observes post-show visibility instead of racing ahead of show().
        if timeout == 0:
            AppHelper.callAfter(lambda: AppHelper.callAfter(on_main_thread))
        else:
            AppHelper.callAfter(on_main_thread)
    except Exception as exc:
        report['dispatchError'] = repr(exc)
        finish()
    done.wait(15)
    finish()


def _maybe_run_selftest(main_window):
    """Hidden self-test flags to verify the quit path end-to-end.

    --selftest-close : closes the main window via window.destroy() after a
                       short delay (exercises the red-close-button path).
    --selftest-quit  : calls NSApplication terminate after a delay (exercises
                       the Cmd+Q / Quit-menu path).
    Both modes are used by the test harness: the process must exit on its own
    (no forced kill) within a reasonable timeout.
    """
    if not HAS_COCOA:
        return

    def _close_after(delay):
        time.sleep(delay)
        try:
            main_window.destroy()
        except Exception:
            os._exit(3)

    def _quit_after(delay):
        time.sleep(delay)
        try:
            AppHelper.callAfter(lambda: NSApplication.sharedApplication().terminate_(None))
        except Exception:
            os._exit(3)

    if '--selftest-integrity' in sys.argv:
        def run_integrity():
            if not _UI_READY.wait(_UI_READY_TIMEOUT):
                _write_ui_timeout_report(main_window, _UI_READY_TIMEOUT)
                os._exit(5)
            with open(get_resource_path('tests/native-check.js')) as stream:
                script = stream.read()
            AppHelper.callAfter(_dispatch_js_to, main_window, script)
            if '--selftest-window-report' in sys.argv:
                _write_ui_timeout_report(main_window, 0)
        threading.Thread(target=run_integrity, daemon=True).start()
    elif '--selftest-close' in sys.argv:
        threading.Thread(target=_close_after, args=(4.0,), daemon=True).start()
    elif '--selftest-quit' in sys.argv:
        threading.Thread(target=_quit_after, args=(4.0,), daemon=True).start()


# ── Auto-update check ──
DOWNLOAD_URL = 'https://github.com/tahoeliu/mdPreview/releases/latest'
CHECK_INTERVAL = 604800  # 7 days
STARTUP_UPDATE_DELAY = 30  # seconds


def _get_current_version():
    """Read the app's version from Info.plist (works in PyInstaller bundle)."""
    try:
        from Foundation import NSBundle
        info = NSBundle.mainBundle().infoDictionary()
        value = info.get('CFBundleShortVersionString') if info else None
        if value:
            return value
    except Exception:
        pass
    try:
        with open(get_resource_path('VERSION'), encoding='utf-8') as version_file:
            return version_file.read().strip()
    except OSError:
        return '0.0.0'


def _fetch_latest_version():
    """Get the latest release version by following the GitHub releases/latest redirect.

    This avoids the GitHub API rate limit (60 req/hour for unauthenticated API calls)
    by using the HTML redirect instead: releases/latest -> releases/tag/vX.Y.Z
    """
    import urllib.request
    url = 'https://github.com/tahoeliu/mdPreview/releases/latest'
    req = urllib.request.Request(url, headers={'User-Agent': 'mdCanvas'})
    # Don't follow redirects automatically — we want the Location header
    class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None  # don't follow — let it raise
    from mdpreview_core.tls import context
    opener = urllib.request.build_opener(NoRedirectHandler, urllib.request.HTTPSHandler(context=context()))
    from mdpreview_core.update_download import DownloadError
    try:
        with opener.open(req, timeout=5):
            pass
    except urllib.error.HTTPError as error:
        try:
            if error.code in (301, 302, 303, 307, 308):
                location = error.headers.get('Location', '')
                match = re.fullmatch(r'https://github\.com/tahoeliu/mdPreview/releases/tag/v([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)/?', location)
                if match and len(match[1]) <= 32:
                    return match[1]
                raise DownloadError('check', 'invalid-release-version') from None
            raise
        finally:
            error.close()
    raise DownloadError('check', 'release-redirect-missing', 'network', retryable=True)


def _is_newer(remote, local):
    """Compare dot-separated version strings."""
    try:
        r = [int(x) for x in remote.split('.')]
        l = [int(x) for x in local.split('.')]
        # Pad to same length
        while len(r) < len(l): r.append(0)
        while len(l) < len(r): l.append(0)
        return r > l
    except Exception:
        return False


def _update_state_name(kind):
    """每个安装位置各用一份更新状态，两份应用副本互不覆盖对方的待装版本和重试计数。"""
    if not _STARTUP_BUNDLE_SNAPSHOT:
        return kind + '.json'
    from mdpreview_core.update_runtime import update_key_path
    key = hashlib.sha256(os.fsencode(update_key_path(_STARTUP_BUNDLE_SNAPSHOT['path']))).hexdigest()[:16]
    return f'{kind}-{key}.json'


def _update_diagnostics():
    """诊断包里的更新信息：只有固定字段的状态码和阶段名，不含路径、文档或原始日志。"""
    result = {'installable': bool(_STARTUP_BUNDLE_SNAPSHOT)}
    try:
        state = _get_update_state().snapshot()
        result['state'] = {key: state.get(key) for key in (
            'phase', 'version', 'error', 'code', 'stage', 'http', 'attempts', 'retryable',
            'retryCount', 'automatic', 'armedForQuit')}
        result['state']['pending'] = bool(state.get('pending'))
    except Exception:
        result['state'] = 'unreadable'
    try:
        from mdpreview_core.update_storage import private_read
        journal_path = _install_journal_path()
        journal = private_read(journal_path) if journal_path else None
        result['journal'] = journal.get('state') if isinstance(journal, dict) else None
    except FileNotFoundError:
        result['journal'] = None
    except Exception:
        result['journal'] = 'unreadable'
    try:
        from mdpreview_core.update_storage import private_read
        private_read(_opportunistic_marker_path())
        result['unsettled'] = True
    except FileNotFoundError:
        result['unsettled'] = False
    except Exception:
        result['unsettled'] = 'unreadable'
    return result


def _get_update_state():
    global _update_state_store
    from mdpreview_core.update_state import UpdateState
    with _update_state_init_lock:
        if _update_state_store is None:
            _update_state_store = UpdateState(os.path.join(UPDATE_PRIVATE_DIR, _update_state_name('state')))
    return _update_state_store


def _auto_update_enabled():
    from mdpreview_core.settings import settings
    return not os.environ.get('MDPREVIEW_DISABLE_UPDATES') and settings(load_config())['auto_update']


def _broadcast_update(state=None):
    state = _get_update_state().snapshot(public=True)
    code = 'if (typeof updateFeedbackState === "function") updateFeedbackState(' + json.dumps(state) + ');'
    with _state_lock:
        windows = [api.window for api in _window_apis.values() if api.window]
    from mdpreview_core.csp_bridge import run_body
    for window in windows:
        try:
            run_body(window, code)
        except Exception:
            logging.warning('[update] stage=feedback code=bridge-failed')
    if HAS_COCOA:
        try:
            from mdpreview_core import native_settings
            native_settings.notify_update_state(state)
        except Exception:
            pass


def _update_change(**patch):
    if 'error' in patch and patch['error'] is None:
        patch.update(code=None, stage=None, http=None, attempts=0, retryable=False)
    state = _get_update_state().change(**patch)
    _broadcast_update(state)
    return state


def _update_error(error, stage=None):
    from mdpreview_core.update_download import error_info
    info = error_info(error)
    if stage:
        info['stage'] = stage
    messages = {
        'network': ('The update connection was interrupted or timed out.', '更新连接中断或超时。'),
        'incomplete': ('The update download is incomplete or exceeds the size limit.', '更新包不完整或超过大小限制。'),
        'rate_limited': ('The update server is rate limiting requests. A background retry is scheduled when possible.', '更新服务器限制了请求频率，将按计划在后台重试。'),
        'forbidden': ('The update server denied this request.', '更新服务器拒绝了请求。'),
        'not_found': ('The signed manifest or update package is not available for this version.', '此版本的签名清单或更新包暂不可用。'),
        'http': ('The update server returned an unexpected HTTP response.', '更新服务器返回了异常 HTTP 响应。'),
        'verify': ('Update verification failed. The current application is unchanged.', '更新安全校验失败，当前应用未更改。'),
        'unknown': ('Local update processing failed. The current application is unchanged.', '更新本地处理失败，当前应用未更改。'),
    }
    info['detail'] = _t(*messages.get(info['error'], messages['unknown']))
    if info['code'] == 'release-signing-key-not-configured':
        info['detail'] = _t('Updates are unavailable: this build has no release signing key.', '更新不可用：此版本未内置发布签名公钥。')
    logging.warning('[update] %s', json.dumps({key: info.get(key) for key in
                    ('error', 'stage', 'code', 'http', 'retryable', 'attempts', 'cleanup_failed')}, sort_keys=True))
    return info


def _should_check_update():
    return _get_update_state().due(_auto_update_enabled())


def _mark_update_checked():
    # 仅在无需升级时消费七天周期；发现新版本但下载失败不能算完成。
    _update_change(lastCompletedCheck=time.time())
    update_config({'last_update_check': time.time()})


def _request_update(automatic=True, version=None, retry=False, feedback_window=None):
    if version is not None and (not isinstance(version, str) or len(version) > 32
                                or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?', version)):
        return {'success': False, 'error': 'invalid-release-version'}
    if os.environ.get('MDPREVIEW_DISABLE_UPDATES') or (automatic and not _auto_update_enabled()):
        return {'success': False, 'error': 'auto-update-disabled'}
    state = _get_update_state().snapshot()
    if state.get('code') in ('quit-gap-version-unverified', 'quit-gap-inconclusive'):
        return {'success': False, 'error': state['code']}
    if not _update_job_lock.acquire(blocking=False):
        state = _get_update_state().snapshot(public=True)
        if not automatic and feedback_window is not None:
            try:
                from mdpreview_core.csp_bridge import run_body
                run_body(feedback_window, 'showActiveUpdate(' + json.dumps(state) + ');')
            except Exception:
                logging.warning('[update] stage=active-feedback code=bridge-failed')
        return {'success': True, 'joined': True, 'state': state}
    _update_cancel.clear()
    def work():
        try:
            if _get_update_state().snapshot().get('code') == 'quit-gap-settlement-pending':
                _check_pending_install()
                return
            if retry:
                _update_change(retryCount=0, deferCount=0, nextRetryAt=None)
            result = _run_update_job(automatic, version, retry=retry)
            if result == 'up-to-date' and not automatic and feedback_window is not None:
                # A fresh menu check may notify its own window. Snapshots and
                # broadcasts never carry permission to repeat this result.
                try:
                    from mdpreview_core.csp_bridge import run_body
                    run_body(feedback_window, 'showManualUpdateCheckResult();')
                except Exception:
                    logging.warning('[update] stage=manual-result code=bridge-failed')
        except Exception as error:
            try:
                _broadcast_update(_get_update_state().failure(_update_error(error)))
            except Exception:
                logging.error('[update] stage=state code=persistence-failed')
        finally:
            with _update_install_lock:
                prepared = _pending_update_install
                request_quit = (_update_relaunch_requested and prepared
                                and prepared['process'].poll() is None)
                if not request_quit:
                    _cancel_update_relaunch()
                _update_job_lock.release()
            _update_wakeup.set()
            if request_quit:
                AppHelper.callAfter(_begin_prepared_update_quit)
    threading.Thread(target=work, daemon=True, name='update-job').start()
    return {'success': True, 'started': True}


def _run_update_job(automatic, version=None, retry=False):
    store = _get_update_state()
    state = store.snapshot()
    if state.get('code') in ('quit-gap-version-unverified', 'quit-gap-inconclusive'):
        return
    if state.get('code') == 'quit-gap-settlement-pending':
        _check_pending_install()
        return
    pending = state.get('pending')
    if not pending:
        cfg = load_config()
        if cfg.get('pending_staging_app') and cfg.get('pending_update_version'):
            pending = {'staging_app': cfg['pending_staging_app'], 'version': cfg['pending_update_version']}
            _update_change(pending=pending)
    if automatic and (not _auto_update_enabled() or _update_cancel.is_set()):
        return
    # P1-3：手动检查/重试也必须重新发现最新版本，不得复用旧 version，
    # 否则失败后会一直重试同一个已知坏包；显式传入 version 的入口不受影响。
    discovered = version is None
    if discovered:
        _update_change(phase='checking', automatic=automatic, progress=None, lastDiscoveryAt=time.time())
        try:
            version = _fetch_latest_version()
            if not version:
                from mdpreview_core.update_download import DownloadError
                raise DownloadError('check', 'release-unavailable', 'network', retryable=True)
            version_tuple(version)
        except Exception as error:
            _broadcast_update(store.failure(_update_error(error, 'check')))
            return
        if not _is_newer(version, _get_current_version()):
            _update_change(phase='idle', version=None, pending=None, error=None,
                           detail=_t("You're up to date!", '已是最新版本！'), nextRetryAt=None, retryCount=0)
            update_config(remove=('pending_staging_app', 'pending_update_version', 'pending_update_dmg'))
            _mark_update_checked()
            return 'up-to-date'
        # 已终止失败或 helper 能力不兼容时仅低频发现新版；
        # 已安全回退/取消的 retrying 状态仍按原有有界预算重新准备。
        blocked = {'helper-handshake-unavailable'}
        if (automatic and version == state.get('version')
                and (state['phase'] == 'failed' or state.get('code') in blocked)):
            return _update_change(phase=state['phase'], automatic=automatic,
                                  nextRetryAt=time.time() + CHECK_INTERVAL)
    changed = version != state.get('version')
    _update_change(automatic=automatic, version=version, error=None, detail='', nextRetryAt=None,
                   **({'retryCount': 0, 'deferCount': 0} if changed else {}))
    # 只替换当前任务引用；新包下载失败仍保留原有可信资产，绝不删除旧目录。
    candidate = pending if pending and pending['version'] == version else None
    if candidate:
        _update_change(phase='preparing', progress=100)
        try:
            candidate = _verify_pending_update(candidate, extract=False)
        except Exception as error:
            # Preserve evidence, but do not pin every future retry to an unusable asset.
            _update_change(pending=None)
            update_config(remove=('pending_staging_app', 'pending_update_version', 'pending_update_dmg'))
            _broadcast_update(store.failure(_update_error(error, 'pending_verify')))
            return
    else:
        if automatic and (not _auto_update_enabled() or _update_cancel.is_set()):
            return _update_change(phase='idle')
        _update_change(phase='downloading', progress=0)
        result = _download_and_extract(version, progress_callback=lambda percent: _update_change(progress=int(percent)))
        if not result or 'staging_app' not in result:
            _broadcast_update(store.failure(result))
            return
        candidate = result
        # 后台仅验证资产和应用身份；不启动目标 UI，避免预检抢占用户窗口。
    # ready 默认挂起到正常退出；后台准备 helper 不触碰文档或请求退出。
    _update_change(pending=candidate, phase='ready', version=candidate['version'], progress=100,
                   armedForQuit=True, error=None, detail='', nextRetryAt=None)
    update_config(remove=('pending_staging_app', 'pending_update_version', 'pending_update_dmg'))
    return _prepare_update_install(candidate)



def _staged_version_acceptable(staged_version, local_version):
    try:
        return version_tuple(staged_version) >= version_tuple(local_version)
    except ValueError:
        return False


def _download_and_extract_unlocked(version, progress_callback=None, keep_dmg=False):
    from mdpreview_core.update_download import download
    try:
        return download(version, _get_current_version(), UPDATE_STAGING_DIR, _publisher_team_id(), progress_callback)
    except Exception as error:
        return _update_error(error)


def _schedule_startup_update_check():
    global _update_scheduler_started
    with _update_state_init_lock:
        if _update_scheduler_started or os.environ.get('MDPREVIEW_DISABLE_UPDATES'):
            return
        _update_scheduler_started = True
    def scheduler():
        _update_wakeup.wait(STARTUP_UPDATE_DELAY)
        while not _QUIT_REQUESTED.is_set():
            # 更新启动等待首屏回执后恢复调度。
            _update_scheduler_resume.wait()
            _update_wakeup.clear()
            try:
                _check_prepared_update()
                if _should_check_update():
                    _request_update(automatic=True)
            except Exception:
                logging.error('[update] stage=scheduler code=state-unavailable')
            _update_wakeup.wait(60)
    threading.Thread(target=scheduler, daemon=True, name='update-scheduler').start()


_toggle_menu_item = None


def _apply_toggle_shortcut(spec):
    """Give the View ▸ Toggle Preview / Source menu item the user's chosen shortcut (e.g. 'cmd+shift+e')."""
    item = _toggle_menu_item
    if item is None or not spec:
        return
    parts = spec.split('+')
    masks = {'cmd': 1 << 20, 'shift': 1 << 17, 'ctrl': 1 << 18, 'alt': 1 << 19}
    mask = 0
    for name in parts[:-1]:
        mask |= masks.get(name, 0)
    item.setKeyEquivalent_(parts[-1])
    item.setKeyEquivalentModifierMask_(mask)


def _share_active_document(x=None, y=None, window=None):
    """Open the system Share sheet for the front document (file if saved and unchanged, else its text)."""
    try:
        from AppKit import NSSharingServicePicker
        from Foundation import NSURL, NSMakeRect
        from webview.platforms.cocoa import BrowserView
        ref = window if window is not None else _get_target_window()
        api = _window_apis.get(id(ref)) if ref else None
        browser = BrowserView.instances.get(ref.uid) if ref else None
        if api is None or browser is None:
            return
        path = api.file_path
        if path and os.path.isfile(path) and not api.is_dirty:
            items = [NSURL.fileURLWithPath_(path)]
        else:
            text = api.cached_content or ''
            if not text.strip():
                return
            items = [text]
        picker = NSSharingServicePicker.alloc().initWithItems_(items)
        view = browser.webview
        bounds = view.bounds()
        flipped = bool(view.isFlipped())
        if x is None or y is None:
            ax, ay = bounds.size.width - 44, 6
        else:
            ax, ay = float(x), float(y)
        anchor = NSMakeRect(ax, ay if flipped else bounds.size.height - ay, 1, 1)
        picker.showRelativeToRect_ofView_preferredEdge_(anchor, view, 3 if flipped else 1)
    except Exception:
        log_exception('share failed')


def _current_markdown_handler():
    try:
        try:
            from LaunchServices import LSCopyDefaultRoleHandlerForContentType, kLSRolesAll
        except Exception:
            from CoreServices import LSCopyDefaultRoleHandlerForContentType, kLSRolesAll
        return LSCopyDefaultRoleHandlerForContentType('net.daringfireball.markdown', kLSRolesAll)
    except Exception:
        return None


def _set_default_markdown_app(announce=False):
    """由用户明确同意后才把 mdPreview 设为 .md 默认应用。"""
    result = MarkdownAPI().set_as_default_for_md()
    if announce:
        ok = bool(result.get('success'))
        _dispatch_js_to_active("showStatus(%s,%s)" % (json.dumps(_t('mdCanvas is now the default for Markdown files.', 'mdCanvas 已设为 Markdown 文件的默认打开方式。') if ok else _t('Could not change the default app. Use Finder: Get Info → Open with.', '无法更改默认应用，请在访达中“显示简介 → 打开方式”里设置。')), 'false' if ok else 'true'))
    return result


def _dispatch_js_to_active(code):
    try:
        ref = _get_target_window()
        if ref is not None:
            _dispatch_js_to(ref, code)
    except Exception:
        pass


def _offer_default_handler():
    """首次启动只问一次：要不要用 mdPreview 打开 .md 文件。"""
    if not HAS_COCOA or os.environ.get('MDPREVIEW_DATA_DIR') or os.environ.get('MDPREVIEW_DISABLE_UPDATES'):
        return
    if load_config().get('default_handler_offered'):
        return
    update_config({'default_handler_offered': True})
    current = (_current_markdown_handler() or '')
    if current.lower() == 'tahoeliu.mdpreview':
        return
    if 'mdpreview' in current.lower():
        # An earlier mdPreview build the user already chose: carry the choice over silently.
        _set_default_markdown_app()
        return
    def ask():
        try:
            from AppKit import NSAlert, NSAlertFirstButtonReturn
            alert = NSAlert.alloc().init()
            alert.setMessageText_(_t('Open Markdown files with mdCanvas?', '用 mdCanvas 打开 Markdown 文件？'))
            alert.addButtonWithTitle_(_t('Use mdCanvas', '使用 mdCanvas'))
            alert.addButtonWithTitle_(_t('Not Now', '暂不'))
            try:
                from AppKit import NSApp
                NSApp.activateIgnoringOtherApps_(True)  # an inactive app draws the main button grey
                alert.buttons()[0].setKeyEquivalent_('\r')
            except Exception:
                pass
            if alert.runModal() == NSAlertFirstButtonReturn:
                _set_default_markdown_app(announce=True)
        except Exception:
            log_exception('default handler offer failed')
    from PyObjCTools import AppHelper
    AppHelper.callAfter(ask)


def _check_pending_install():
    # 只结算旧事务，不改本进程已登记的正常退出安装。
    with _update_install_lock:
        if _pending_update_install is not None or _QUIT_REQUESTED.is_set() or _QUIT_APPROVED.is_set():
            return
        try:
            blocked = _resolve_opportunistic_outcome()
        except Exception:
            blocked = True
            _fatal_update('quit-gap-inconclusive')
            logging.warning('[update] stage=startup code=quit-gap-detection-failed')
        _broadcast_update()
        state = _get_update_state().snapshot()
    if blocked == 'pending' and not _auto_update_enabled():
        # 自动更新关闭时原调度不发起任务；仅延迟结算，不下载、不准备或请求退出。
        timer = threading.Timer(60, _check_pending_install)
        timer.daemon = True
        timer.start()
    if not blocked and state.get('phase') == 'ready' and state.get('pending') and _auto_update_enabled():
        _request_update(automatic=True, version=state['version'])
    _update_wakeup.set()


def _opportunistic_marker_path():
    return os.path.join(UPDATE_PRIVATE_DIR, _update_state_name('opportunistic'))


def _install_journal_path():
    """与安装助手同一推导：目标包父目录下的 .mdPreview-install-<key>/journal.json。"""
    from mdpreview_core.update_runtime import transaction_root
    if not _STARTUP_BUNDLE_SNAPSHOT:
        return None
    return transaction_root(_STARTUP_BUNDLE_SNAPSHOT['path']) / 'journal.json'


def _resolve_opportunistic_outcome():
    """持目标锁结算；活跃 helper 返回 pending，未知/中断事务保留证据并阻塞。"""
    import fcntl
    import stat
    from pathlib import Path
    from mdpreview_core.update_storage import private_directory, private_read
    from mdpreview_core.release import check_startup_snapshot
    from mdpreview_core.update_runtime import update_key_path
    try:
        marker = private_read(_opportunistic_marker_path())
    except FileNotFoundError:
        return
    if (not isinstance(marker, dict) or set(marker) != {'schema', 'nonce', 'version', 'pid'}
            or type(marker.get('schema')) is not int or marker['schema'] != 1
            or type(marker.get('pid')) is not int or marker['pid'] <= 1):
        _fatal_update('quit-gap-inconclusive')
        return True
    nonce, version = marker.get('nonce'), marker.get('version')
    if (not isinstance(nonce, str) or not re.fullmatch(r'[a-f0-9]{32}', nonce)
            or not isinstance(version, str) or len(version) > 32
            or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?', version)):
        _fatal_update('quit-gap-inconclusive')
        return True
    journal_path = _install_journal_path()
    if journal_path is None:
        _fatal_update('quit-gap-inconclusive')
        return True
    journal_path = Path(journal_path)
    with private_directory(journal_path.parent) as directory:
        # 不创建锁文件；必须是 helper 在原目标目录建立的同一个私有锁。
        fd = os.open('lock', os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
        try:
            locked = os.fstat(fd)
            named = os.stat('lock', dir_fd=directory, follow_symlinks=False)
            if (not stat.S_ISREG(locked.st_mode) or locked.st_uid != os.getuid()
                    or locked.st_nlink != 1 or stat.S_IMODE(locked.st_mode) & 0o077
                    or (locked.st_dev, locked.st_ino) != (named.st_dev, named.st_ino)):
                raise ValueError('install-lock-invalid')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                # 不消耗安装重试预算；现有后台调度到期只重试结算，不发起新安装。
                _broadcast_update(_get_update_state().change(
                    phase='retrying', armedForQuit=False, error=None,
                    code='quit-gap-settlement-pending', stage='quit_gap_install',
                    retryable=False, http=None, attempts=0, nextRetryAt=time.time() + 60, detail=''))
                return 'pending'
            named = os.stat('lock', dir_fd=directory, follow_symlinks=False)
            root, opened_root = journal_path.parent.stat(), os.fstat(directory)
            if ((locked.st_dev, locked.st_ino) != (named.st_dev, named.st_ino)
                    or (root.st_dev, root.st_ino) != (opened_root.st_dev, opened_root.st_ino)):
                raise ValueError('transaction-lock-changed')
            journal = private_read(journal_path)
            fields = {'schema', 'nonce', 'state', 'destination', 'previous', 'prepared',
                      'rejected', 'oldIdentity', 'newIdentity'}
            destination = _STARTUP_BUNDLE_SNAPSHOT['path']
            recorded_destination = journal.get('destination') if isinstance(journal, dict) else None
            renamed = (recorded_destination != destination
                       and recorded_destination == str(update_key_path(destination))
                       and journal.get('state') in ('ready', 'rolled-back', 'cancelled'))
            if (not isinstance(journal, dict) or set(journal) != fields
                    or type(journal.get('schema')) is not int or journal['schema'] != 1
                    or journal.get('nonce') != nonce or (recorded_destination != destination and not renamed)
                    or any(journal.get(key) != str(journal_path.parent / nonce / name)
                           for key, name in (('previous', 'previous.app'), ('prepared', 'prepared.app'),
                                             ('rejected', 'rejected.app')))):
                _fatal_update('quit-gap-inconclusive')
                return True
            status = journal['state']
            if status in ('exchanging', 'exchanged', 'rollback-exchanging', 'launching'):
                # Atomic exchange leaves a complete old or new bundle at the public path.
                # Classify by inode, not by the last journal write before a crash.
                def matches(identity):
                    if not isinstance(identity, dict):
                        return False
                    return all(identity.get(key) == _STARTUP_BUNDLE_SNAPSHOT.get(key)
                               for key in ('device', 'inode', 'executableDevice', 'executableInode'))
                if matches(journal.get('newIdentity')):
                    status = 'ready'
                elif matches(journal.get('oldIdentity')):
                    if status == 'exchanging':
                        from scripts.install_update import _cancel_unreplaced_transaction
                        journal = _cancel_unreplaced_transaction(
                            journal_path, journal, _STARTUP_BUNDLE_SNAPSHOT, fd,
                            (opened_root.st_dev, opened_root.st_ino), _publisher_team_id(), nonce)
                        status = journal['state']
                    elif status == 'rollback-exchanging':
                        status = 'rolled-back'
            if status not in ('ready', 'rolled-back', 'cancelled', 'preparing', 'prepared', 'armed'):
                # moving-old 及之后或未知阶段均不能证明未替换，保留材料人工检查。
                _fatal_update('quit-gap-inconclusive')
                return True
            identity = journal.get('newIdentity' if status == 'ready' else 'oldIdentity')
            old = journal.get('oldIdentity')
            try:
                keys = {'path', 'device', 'inode', 'parentDevice', 'parentInode',
                        'executableDevice', 'executableInode', 'version'}
                for value in (identity, old):
                    if (not isinstance(value, dict) or set(value) != keys
                            or any(type(value[key]) is not int or value[key] < 0
                                   for key in keys - {'path', 'version'})):
                        raise ValueError('transaction-identity-invalid')
                expected_version = version if status == 'ready' else old['version']
                if (old['path'] != recorded_destination or _get_current_version() != expected_version
                        or identity['version'] != expected_version
                        or identity['path'] != (journal['prepared'] if status == 'ready' else recorded_destination)):
                    raise ValueError('transaction-identity-mismatch')
                # prepared 改名后 inode 不变，路径及父目录身份改用原安装目标。
                expected = dict(identity, path=destination, parentDevice=old['parentDevice'],
                                parentInode=old['parentInode'])
                expected.pop('version')
                if expected != _STARTUP_BUNDLE_SNAPSHOT:
                    raise ValueError('running-identity-mismatch')
                check_startup_snapshot(destination, expected)
                if verify_bundle(destination, _publisher_team_id(), expected_version) != expected_version:
                    raise ValueError('running-version-mismatch')
                check_startup_snapshot(destination, expected)
            except Exception:
                _fatal_update('quit-gap-version-unverified')
                return True
            if status in ('preparing', 'prepared', 'armed'):
                from scripts.install_update import _cancel_unreplaced_transaction
                journal = _cancel_unreplaced_transaction(
                    journal_path, journal, _STARTUP_BUNDLE_SNAPSHOT, fd,
                    (opened_root.st_dev, opened_root.st_ino), _publisher_team_id(), nonce)
                status = journal['state']
            elif status in ('ready', 'rolled-back') and journal['state'] != status:
                from scripts.install_update import _settle_exchanged_transaction
                _settle_exchanged_transaction(journal_path, journal, status, expected, fd,
                                             (opened_root.st_dev, opened_root.st_ino))
            if status == 'ready':
                _discard_installed_download(_get_update_state().snapshot().get('pending'))
                _update_change(phase='idle', version=None, pending=None, error=None, nextRetryAt=None,
                               retryCount=0, armedForQuit=False, code=None, retryable=False,
                               detail=_t('Updated to mdCanvas {version}.', '已更新到 mdCanvas {version}。').format(version=version))
                update_config(remove=('pending_staging_app', 'pending_update_version', 'pending_update_dmg'))
            else:
                info = {'error': 'unknown', 'stage': 'quit_gap_install', 'code': 'quit-gap-install-failed',
                        'http': None, 'retryable': True, 'attempts': 0,
                        'detail': _t('The update could not be installed while quitting. The previous version is unchanged; a retry is scheduled.',
                                     '退出时未能完成更新安装，旧版本保持不变，将按计划重试。')}
                _broadcast_update(_get_update_state().failure(info))
            _remove_private_file(_opportunistic_marker_path())
            logging.info('[update] stage=startup code=quit-gap-settled')
        finally:
            os.close(fd)


def _discard_installed_download(pending):
    """The update is installed and verified: its download (archive plus unpacked copy) is no
    longer needed. Only a `signed-*` job folder directly inside our own staging folder is removed."""
    from pathlib import Path
    try:
        root = Path(os.path.abspath(UPDATE_STAGING_DIR)).resolve()
        job = Path(pending['archive']).parent
        if (job.parent != root or not job.name.startswith('signed-') or job.is_symlink()
                or job.resolve() != job or not shutil.rmtree.avoids_symlink_attacks):
            return
        shutil.rmtree(job)
    except Exception:
        logging.info('[update] stage=cleanup code=download-kept')


def _remove_private_file(path):
    from pathlib import Path
    from mdpreview_core.update_storage import private_directory
    path = Path(os.path.abspath(path))
    try:
        with private_directory(path.parent) as directory:
            os.unlink(path.name, dir_fd=directory)
    except FileNotFoundError:
        pass


def _verify_pending_update(pending, extract=True):
    from pathlib import Path
    from mdpreview_core.release_zip import extract_verified
    from mdpreview_core.update_storage import private_directory
    version = pending.get('version')
    if not _staged_version_acceptable(version, _get_current_version()):
        raise ValueError('update-downgrade-refused')
    root = Path(os.path.abspath(UPDATE_STAGING_DIR))
    staged = Path(pending['staging_app'])
    job = staged.parent.parent
    if 'archive' in pending:
        archive = Path(pending['archive'])
        job = archive.parent
    else:
        if not job.is_relative_to(root) or job == root or job.resolve() != job:
            raise ValueError('unsafe-staging-path')
        with private_directory(job):
            archives = list(job.glob('mdPreview-*.zip'))
        if len(archives) != 1:
            raise ValueError('signed-archive-required')
        archive = archives[0]
    if not job.is_relative_to(root) or job == root or job.resolve() != job:
        raise ValueError('unsafe-staging-path')
    manifest = Path(pending.get('manifest', job / 'SHA256SUMS'))
    signature = Path(pending.get('signature', job / 'SHA256SUMS.sig'))
    with private_directory(job):
        for asset in (archive, manifest, signature):
            if asset.parent != job or asset.is_symlink() or not asset.is_file() or asset.stat().st_nlink != 1:
                raise ValueError('unsafe-staging-path')
        if extract:
            verified = extract_verified(archive, manifest, signature, job / ('recheck-' + uuid.uuid4().hex))
        else:
            from mdpreview_core.release_sig import signed_digest
            import hmac
            expected = signed_digest(manifest.read_bytes(), signature.read_bytes(), archive.name)
            digest = hashlib.sha256()
            with archive.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            if not hmac.compare_digest(expected, digest.hexdigest()):
                raise ValueError('signed-digest-mismatch')
            if not staged.is_relative_to(job) or staged.resolve() != staged:
                raise ValueError('unsafe-staging-path')
            verified = staged
    verify_bundle(verified, _publisher_team_id(), version)
    return dict(pending, staging_app=str(verified), archive=str(archive), manifest=str(manifest), signature=str(signature))


def _fatal_update(code):
    """同意路径上的永久性不可安装条件：进入 failed，低频重新发现新版本，不再对同包重试。"""
    messages = {
        'update-requires-running-bundle': ('Automatic installation is only available in a verified application bundle.', '仅已验证的应用包支持自动安装，源码运行不会安装更新。'),
        'helper-handshake-unavailable': ('The current installer does not support normal-quit installation. The current app remains open.', '当前安装助手不支持正常退出安装，当前应用继续运行。'),
        'quit-gap-version-unverified': ('The installation record conflicts with the running version. Evidence is preserved; installation is blocked.', '安装记录与运行版本冲突，已保留证据并阻止再次安装。'),
        'quit-gap-inconclusive': ('The previous installation is unresolved. Evidence is preserved; installation is blocked.', '上次安装结果尚未确定，已保留证据并阻止再次安装。'),
    }
    detail = _t(*messages.get(code, ('Local update processing failed. The current application is unchanged.', '更新本地处理失败，当前应用未更改。')))
    logging.info('[update] stage=prepare code=%s', code)
    info = {'error': 'unknown', 'stage': 'prepare', 'code': code, 'http': None,
            'retryable': False, 'attempts': 0, 'detail': detail}
    _broadcast_update(_get_update_state().failure(info))
    return {'success': False, 'error': code, 'detail': detail}


def _approve_update():
    """立即安装仍须通过原有保存、取消和逐窗退出确认。"""
    global _update_relaunch_requested
    if os.environ.get('MDPREVIEW_DISABLE_UPDATES'):
        return {'success': False, 'error': 'auto-update-disabled'}
    state = _get_update_state().snapshot()
    if state.get('phase') != 'ready' or not state.get('pending'):
        return {'success': False, 'error': 'update-not-ready', 'state': _get_update_state().snapshot(public=True)}
    if state.get('code') in ('quit-gap-version-unverified', 'quit-gap-inconclusive'):
        return {'success': False, 'error': state['code']}
    with _update_install_lock:
        _update_relaunch_requested = True
        prepared = _pending_update_install
        available = (prepared and prepared['plan']['version'] == state['version']
                     and prepared['process'].poll() is None)
        if available:
            _update_cancel.clear()
    if available:
        _update_change(automatic=False, retryCount=0, deferCount=0, nextRetryAt=None)
        AppHelper.callAfter(_begin_prepared_update_quit)
        return {'success': True, 'started': True}
    # 若下载 worker 正在准备 helper，加入该任务；完成后才请求正常退出。
    return _request_update(automatic=False, version=state['version'], retry=True)


def _check_prepared_update():
    """现有后台调度检查失活；不等待进程，也不触碰文档退出确认。"""
    global _pending_update_install
    if not _update_job_lock.acquire(blocking=False):
        return
    try:
        with _update_install_lock:
            prepared = _pending_update_install
            if _QUIT_APPROVED.is_set() or _QUIT_REQUESTED.is_set():
                return
            if not prepared and not _update_relaunch_requested:
                return
            state = _get_update_state().snapshot()
            code, retryable = None, True
            if _update_cancel.is_set():
                code, retryable = 'helper-preflight-cancelled', False
            elif (prepared and (state.get('version') != prepared['plan']['version']
                  or (state.get('pending') or {}).get('version') != prepared['plan']['version'])):
                code, retryable = 'helper-preflight-version-mismatch', False
            elif not prepared or prepared['process'].poll() is not None:
                code = 'helper-preflight-dead'
            elif (state.get('phase') not in ('ready', 'preparing') or not state.get('armedForQuit')
                  or (state['phase'] == 'preparing' and not prepared['relaunch']
                      and not _quit_confirmation_active)):
                code = 'helper-preflight-state-changed'
            if code:
                _cancel_update_relaunch()
                _pending_update_install = None
                if prepared and prepared['process'].poll() is None:
                    from mdpreview_core.update_storage import private_write
                    try:
                        private_write(prepared['plan']['abort'],
                                      {'nonce': prepared['plan']['transactionNonce'], 'success': False})
                    except Exception:
                        logging.error('[update] stage=abort code=receipt-write-failed')
                if state.get('phase') in ('failed', 'retrying'):
                    _broadcast_update()
                    return
                from mdpreview_core.update_download import DownloadError
                info = _update_error(DownloadError('install_preflight', code, 'unknown', retryable=retryable))
                _broadcast_update(_get_update_state().failure(info))
            elif _update_relaunch_requested and state['phase'] == 'ready':
                AppHelper.callAfter(_begin_prepared_update_quit)
    finally:
        _update_job_lock.release()


def _begin_prepared_update_quit():
    if not _update_install_lock.acquire(blocking=False):
        _update_wakeup.set()
        return
    try:
        prepared = _pending_update_install
        if _QUIT_APPROVED.is_set() or _QUIT_REQUESTED.is_set():
            _cancel_update_relaunch()
            return
        if not _update_relaunch_requested:
            return
        if not _update_state_store.lock.acquire(blocking=False):
            _update_wakeup.set()
            return
        try:
            state = dict(_update_state_store.value)
        finally:
            _update_state_store.lock.release()
        if (not prepared or prepared['process'].poll() is not None or _update_cancel.is_set()
                or state.get('phase') != 'ready' or not state.get('armedForQuit')
                or state.get('version') != prepared['plan']['version']
                or (state.get('pending') or {}).get('version') != prepared['plan']['version']):
            _update_wakeup.set()
            return
        prepared['relaunch'] = True
    finally:
        _update_install_lock.release()
    _update_change(phase='preparing', detail='', error=None)
    _begin_quit_confirmation()


def _cancel_update_relaunch():
    global _update_relaunch_requested
    with _update_install_lock:
        _update_relaunch_requested = False
        if _pending_update_install:
            _pending_update_install['relaunch'] = False


def _decline_update():
    _cancel_update_relaunch()
    store = _get_update_state()
    state = store.snapshot()
    if state.get('phase') != 'ready' or not state.get('pending'):
        return {'success': False, 'error': 'update-not-ready', 'state': store.snapshot(public=True)}
    detail = _t('The update is ready and will finish the next time you quit mdCanvas.',
                '更新已就绪，将在下次退出 mdCanvas 时完成安装。')
    updated = _update_change(armedForQuit=True, detail=detail, error=None, nextRetryAt=None)
    return {'success': True, 'state': updated}


def _prepare_update_install(pending):
    """后台只准备安装事务，收到 armed 后登记；不读取或修改文档窗口。"""
    global _pending_update_install
    from pathlib import Path
    from mdpreview_core.update_storage import private_read, private_write
    from mdpreview_core.release import installation_identity, check_startup_snapshot
    from mdpreview_core.update_download import DownloadError
    import subprocess
    token, plan, registered = uuid.uuid4().hex, None, False
    try:
        if not HAS_COCOA or not getattr(sys, 'frozen', False) or _STARTUP_BUNDLE_SNAPSHOT is None:
            return _fatal_update('update-requires-running-bundle')
        with _update_install_lock:
            previous = _pending_update_install
            if (previous and previous['plan']['version'] == pending['version']
                    and previous['process'].poll() is None):
                return {'success': True}
            _pending_update_install = None
        if previous:
            private_write(previous['plan']['abort'], {'nonce': previous['plan']['transactionNonce'], 'success': False})
        pending = _verify_pending_update(pending, extract=False)
        destination = Path(_STARTUP_BUNDLE_SNAPSHOT['path'])
        executable = str(Path(sys.executable).resolve())
        if Path(executable) != destination / 'Contents/MacOS/mdPreview':
            raise ValueError('update-requires-running-bundle')
        check_startup_snapshot(destination, _STARTUP_BUNDLE_SNAPSHOT)
        team_id = _publisher_team_id()
        verify_bundle(destination, team_id, _get_current_version())
        identity = installation_identity(destination)
        check_startup_snapshot(destination, _STARTUP_BUNDLE_SNAPSHOT)
        if identity['version'] != _get_current_version():
            raise ValueError('running-bundle-version-mismatch')
        # 执行当前已签名运行副本的 helper，不依赖目标旧版 helper 能力。
        try:
            probe = subprocess.run([executable, '--install-update-helper', '--capabilities'],
                                   capture_output=True, timeout=10, check=False)
        except subprocess.TimeoutExpired:
            raise DownloadError('install_preflight', 'helper-preflight-timeout', 'unknown', retryable=True) from None
        capabilities = json.loads(probe.stdout) if probe.returncode == 0 else {}
        if capabilities.get('protocol') != 2 or capabilities.get('normalQuit') != 1:
            return _fatal_update('helper-handshake-unavailable')
        directory = Path(UPDATE_PRIVATE_DIR) / 'install' / token
        plan = {'protocol': 2, 'normalQuit': 1, 'transactionNonce': token, 'pid': os.getpid(),
                'destination': str(destination), 'startupIdentity': dict(_STARTUP_BUNDLE_SNAPSHOT),
                'destinationIdentity': identity, 'archive': pending['archive'],
                'manifest': pending['manifest'], 'signature': pending['signature'],
                'staging': pending['staging_app'], 'version': pending['version'], 'teamId': team_id,
                'ready': str(directory / 'ready.json'), 'armed': str(directory / 'armed.json'),
                'commit': str(directory / 'commit.json'), 'abort': str(directory / 'abort.json'),
                'log': str(directory / 'install.log')}
        plan_path = directory / 'install-plan.json'
        private_write(plan_path, plan)
        check_startup_snapshot(destination, _STARTUP_BUNDLE_SNAPSHOT)
        process = subprocess.Popen([executable, '--install-update-helper', '--plan', str(plan_path)],
                                   start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 45
        while True:
            if _update_cancel.is_set() or _QUIT_REQUESTED.is_set() or _QUIT_APPROVED.is_set():
                raise DownloadError('install_preflight', 'helper-preflight-cancelled', 'unknown')
            if process.poll() is not None:
                raise DownloadError('install_preflight', 'helper-preflight-dead', 'unknown', retryable=True)
            try:
                armed = private_read(plan['armed'])
                if _update_cancel.is_set() or _QUIT_REQUESTED.is_set() or _QUIT_APPROVED.is_set():
                    raise DownloadError('install_preflight', 'helper-preflight-cancelled', 'unknown')
                if (not isinstance(armed, dict) or armed.get('nonce') != token
                        or armed.get('success') is not True or armed.get('pid') != process.pid):
                    raise ValueError('helper-preflight-failed')
                break
            except FileNotFoundError:
                if time.monotonic() >= deadline:
                    raise DownloadError('install_preflight', 'helper-preflight-timeout', 'unknown', retryable=True)
                _update_cancel.wait(0.2)
        private_write(_opportunistic_marker_path(),
                      {'schema': 1, 'nonce': token, 'version': pending['version'], 'pid': os.getpid()})
        with _update_install_lock:
            if _QUIT_APPROVED.is_set() or _QUIT_REQUESTED.is_set() or _update_cancel.is_set():
                raise DownloadError('install_preflight', 'helper-preflight-cancelled', 'unknown')
            if process.poll() is not None:
                raise DownloadError('install_preflight', 'helper-preflight-dead', 'unknown', retryable=True)
            _pending_update_install = {'plan': plan, 'process': process, 'relaunch': False}
            registered = True
        return {'success': True}
    except Exception as error:
        _cancel_update_relaunch()
        _broadcast_update(_get_update_state().failure(_update_error(error, 'install_preflight')))
        return {'success': False, 'error': 'install-preflight-failed'}
    finally:
        if plan and not registered:
            try:
                private_write(plan['abort'], {'nonce': token, 'success': False})
            except Exception:
                logging.error('[update] stage=abort code=receipt-write-failed')


def _commit_prepared_update_on_quit():
    """原退出确认全部完成后，仅检查内存事务并写提交回执；失败不阻塞退出。"""
    if not _update_install_lock.acquire(blocking=False):
        return False
    try:
        if not _quit_confirmation_active or _quit_confirmation_queue:
            return False
        prepared = _pending_update_install
        if not prepared or prepared['process'].poll() is not None or _update_cancel.is_set():
            return False
        plan = prepared['plan']
        if not _update_state_store.lock.acquire(blocking=False):
            return False
        try:
            state = dict(_update_state_store.value)
        finally:
            _update_state_store.lock.release()
        if (state.get('phase') not in ('ready', 'preparing') or state.get('armedForQuit') is not True
                or state.get('version') != plan['version']
                or (state.get('pending') or {}).get('version') != plan['version']
                or not _staged_version_acceptable(plan['version'], plan['destinationIdentity']['version'])):
            return False
        from mdpreview_core.update_storage import private_write
        private_write(plan['commit'], {'nonce': plan['transactionNonce'], 'pid': os.getpid(),
                                      'success': True, 'relaunch': bool(prepared['relaunch'])})
        return True
    except Exception:
        logging.warning('[update] stage=quit code=commit-failed')
        return False
    finally:
        _update_install_lock.release()


_QUIT_APPROVED = threading.Event()
_UI_READY = threading.Event()
_quit_confirmation_queue = []
_quit_confirmation_active = False


_QUIT_ACK_SECONDS = 3.0      # how long a window may stay silent before we stop waiting for it
_quit_ack_timer = None


def _cancel_quit_ack():
    global _quit_ack_timer
    timer, _quit_ack_timer = _quit_ack_timer, None
    if timer is not None:
        timer.cancel()


def _begin_quit_confirmation():
    global _quit_confirmation_active
    if _quit_confirmation_active:
        return
    _quit_confirmation_active = True
    _ensure_windows_visible()
    for api in _window_apis.values():
        _dispatch_js_to(api.window, 'setQuitFrozen(true)')
    # Windows with unsaved changes first: they are the ones the person has to answer.
    queue = list(_window_apis.values())
    queue.sort(key=lambda api: 0 if api.is_dirty else 1)
    _quit_confirmation_queue[:] = queue
    _advance_quit_confirmation()


def _quit_ack_timeout(api):
    """A window did not answer in time. Never keep waiting where nobody can see it."""
    with _state_lock:
        waiting = bool(_quit_confirmation_queue) and _quit_confirmation_queue[0] is api
    if not waiting:
        return
    if api.is_dirty:
        # It has unsaved work: stop quitting, show the window and let the person decide.
        logging.info('quit: a window with unsaved changes did not answer; showing it')
        AppHelper.callAfter(lambda: _focus_window(api.window))
        AppHelper.callAfter(_cancel_quit_confirmation)
    else:
        logging.info('quit: a clean window did not answer; continuing')
        _finish_quit_confirmation(api, True)


def _advance_quit_confirmation():
    global _quit_ack_timer
    _cancel_quit_ack()
    if _quit_confirmation_queue:
        api = _quit_confirmation_queue[0]
        # Whoever is asked is brought in front first, so a question is never asked in an invisible window.
        if api.is_dirty:
            _focus_window(api.window)
        _quit_ack_timer = threading.Timer(_QUIT_ACK_SECONDS, _quit_ack_timeout, (api,))
        _quit_ack_timer.daemon = True
        _quit_ack_timer.start()
        _dispatch_js_to(api.window, 'confirmQuitDocument()')
    else:
        _commit_prepared_update_on_quit()
        _QUIT_APPROVED.set()
        AppHelper.callAfter(lambda: NSApplication.sharedApplication().terminate_(None))


def _finish_quit_confirmation(api, approved):
    global _quit_confirmation_active
    if not _quit_confirmation_queue or _quit_confirmation_queue[0] is not api:
        return
    _cancel_quit_ack()
    if not approved:
        _cancel_quit_confirmation()
        return
    _quit_confirmation_queue.pop(0)
    _advance_quit_confirmation()


_update_download_lock = threading.Lock()


def _publisher_team_id():
    # Bundled apps carry the policy at the bundle root; the source tree keeps it in packaging/.
    path = get_resource_path('release-policy.json')
    if not os.path.exists(path):
        path = get_resource_path(os.path.join('packaging', 'release-policy.json'))
    with open(path) as stream:
        return json.load(stream).get('teamId')


def _download_and_extract(version, progress_callback=None, keep_dmg=False):
    if not _update_download_lock.acquire(blocking=False):
        return {'error': 'busy', 'detail': _t('An update is already downloading.', '更新正在下载中。')}
    try:
        return _download_and_extract_unlocked(version, progress_callback, keep_dmg)
    finally:
        _update_download_lock.release()


def _cancel_quit_confirmation():
    global _quit_confirmation_active
    _cancel_quit_ack()
    _quit_confirmation_queue.clear()
    _quit_confirmation_active = False
    _cancel_update_relaunch()
    _QUIT_APPROVED.clear()
    for api in _window_apis.values():
        _dispatch_js_to(api.window, 'setQuitFrozen(false)')
    try:
        if _update_state_store and _update_state_store.snapshot()['phase'] == 'preparing':
            _update_change(phase='ready', error='cancelled', code='quit-cancelled', detail='')
    except Exception:
        logging.warning('[update] stage=quit code=feedback-failed')


if __name__ == '__main__':
    if '--update-check-selftest' in sys.argv:
        # Release gate: look up the latest version over the real network, without opening a window.
        try:
            print(json.dumps({'latest': _fetch_latest_version()}))
            sys.exit(0)
        except Exception as error:
            print(json.dumps({'error': type(error).__name__, 'code': str(error)[:80]}))
            sys.exit(1)
    main()
