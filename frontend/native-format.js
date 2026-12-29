/* Bridge between the native AppKit formatting row and existing WebKit toolbars.
   Never reimplements formatting/undo/save; delegates actions to the real
   format-toolbar.js / source-toolbar.js buttons and NativeChrome mode controls. */
window.NativeFormat = (() => {
  let active = false;
  let pending = false;
  let lastSignature = null;
  let lastStyleLabel = '';
  let linkPopoverState = null;
  let linkPopoverToken = 0;
  let bodyObserver = null;
  const barObservers = new WeakSet();

  const t = (en, zh) => (window.I18n && typeof I18n.t === 'function' ? I18n.t(en, zh) : en);
  const chromeActive = () => !!(typeof document !== 'undefined' && document && document.body && document.body.classList.contains('native-chrome'));
  const hasBlockingModal = () => !!(typeof document !== 'undefined' && document && document.querySelector('.modal-overlay.visible, .image-lightbox.visible, .goto-overlay:not([hidden])'));
  const getApi = () => (
    typeof window !== 'undefined' && window && window.pywebview && window.pywebview.api && typeof window.pywebview.api.sync_native_chrome === 'function'
      ? window.pywebview.api.sync_native_chrome : null
  );
  const isActive = () => !!(active && typeof document !== 'undefined' && document && document.documentElement && document.documentElement.dataset.nativeFormat === 'true');

  const TITLES = {
    insert: () => t('Insert', '插入'),
    undo: () => t('Undo (⌘Z)', '撤销 (⌘Z)'),
    redo: () => t('Redo (⇧⌘Z)', '重做 (⇧⌘Z)'),
    clear: () => t('Clear formatting', '清除格式'),
    style: () => t('Text style', '文字样式'),
    bold: () => t('Bold (⌘B)', '加粗 (⌘B)'),
    italic: () => t('Italic (⌘I)', '斜体 (⌘I)'),
    strike: () => t('Strikethrough', '删除线'),
    code: () => t('Code', '代码'),
    ul: () => t('Bulleted list', '无序列表'),
    ol: () => t('Numbered list', '有序列表'),
    task: () => t('Task list', '任务列表'),
    outdent: () => t('Decrease indent (lists and quotes)', '减少缩进（列表与引用）'),
    indent: () => t('Increase indent', '增加缩进'),
    link: () => t('Link', '链接'),
    quote: () => t('Quote', '引用'),
    addrow: () => t('Add row below', '在下方加一行'),
    delrow: () => t('Delete row', '删除此行'),
    addcol: () => t('Add column right', '在右侧加一列'),
    delcol: () => t('Delete column', '删除此列'),
    deltable: () => t('Delete table', '删除表格'),
  };

  function getActiveBar(mode) {
    return mode === 'source'
      ? document.querySelector('.source-bar')
      : document.querySelector('.edit-bar:not(.source-bar)');
  }

  function localizedTitles(mode) {
    const out = {};
    for (const [kind, fn] of Object.entries(TITLES)) {
      out[kind] = kind === 'outdent' && mode === 'source' ? t('Decrease indent', '减少缩进') : fn();
    }
    return out;
  }

  function snapshot() {
    const chrome = window.NativeChrome && typeof NativeChrome.snapshot === 'function'
      ? NativeChrome.snapshot() : { editing: false, mode: 'edit', source: false };
    const editing = !!(chromeActive() && chrome.editing);
    const mode = chrome.source ? 'source' : 'edit';
    const content = document.getElementById('content');
    const textarea = document.getElementById('textarea');
    const writable = editing && (
      mode === 'source'
        ? !!(textarea && !textarea.readOnly)
        : !!(content && content.getAttribute('contenteditable') === 'true' && content.getAttribute('aria-busy') !== 'true')
    );
    const blocked = hasBlockingModal();
    const frozen = editing && (!writable || blocked);
    const readOnly = !editing || !writable || blocked;
    const bar = getActiveBar(mode);
    const linkOpen = !!(linkPopoverState && linkPopoverState.open && mode === 'edit' && editing && !blocked && writable);
    if (!editing || mode !== 'edit' || blocked || !writable) linkPopoverState = null;

    const activeKinds = [];
    const disabledKinds = [];
    let styleLabel = mode === 'source' ? t('Text style', '文字样式') : (lastStyleLabel || t('Body', '正文'));
    let inTable = false;

    if (!editing) lastStyleLabel = '';
    if (editing && bar) {
      for (const btn of bar.querySelectorAll('button[data-kind]')) {
        const kind = btn.dataset.kind;
        if (!kind || kind === 'done') continue;
        if (btn.classList.contains('on')) activeKinds.push(kind);
        if (btn.disabled) disabledKinds.push(kind);
      }
      if (linkOpen && !activeKinds.includes('link')) activeKinds.push('link');
      if (mode === 'edit') {
        const styleEl = bar.querySelector('button[data-kind="style"] .edit-label');
        if (styleEl && styleEl.textContent.trim()) {
          styleLabel = styleEl.textContent.trim();
          lastStyleLabel = styleLabel;
        }
        const tableGroup = bar.querySelector('.edit-table-group');
        inTable = !!(tableGroup && !tableGroup.hidden);
      }
    }

    return {
      visible: editing && !blocked,
      mode,
      frozen,
      readOnly,
      inTable,
      styleLabel,
      insertLabel: t('Insert', '插入'),
      editLabel: t('Edit', '编辑'),
      sourceLabel: t('Source', '源码'),
      doneLabel: t('Done', '完成'),
      active: activeKinds,
      disabled: disabledKinds,
      titles: localizedTitles(mode),
      linkPopover: linkOpen
        ? { open: true, href: linkPopoverState.href, existing: !!linkPopoverState.existing, token: linkPopoverState.token }
        : { open: false },
    };
  }

  function pushState(force = false) {
    if (!isActive()) return false;
    const api = getApi();
    if (!api) return false;
    const state = snapshot();
    const signature = JSON.stringify(state);
    if (!force && signature === lastSignature) return false;
    lastSignature = signature;
    try {
      const res = api.call(window.pywebview.api, { format: state });
      if (res && typeof res.catch === 'function') res.catch(() => {});
    } catch (e) { /* keep web fallback resilient */ }
    return true;
  }

  function scheduleSync(force = false) {
    if (!isActive()) return;
    if (force) {
      lastSignature = null;
    }
    if (pending) return;
    pending = true;
    queueMicrotask(() => {
      pending = false;
      pushState(false);
    });
  }

  function positionMenu(anchorX) {
    const menu = document.querySelector('.edit-menu:not(.edit-picker)');
    if (!menu) return;
    const x = Number.isFinite(Number(anchorX)) ? Number(anchorX) : 12;
    const width = menu.offsetWidth || 168;
    const left = Math.max(8, Math.min(x, window.innerWidth - width - 8));
    menu.style.left = Math.round(left) + 'px';
    const tb = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--titlebar-h')) || 40;
    menu.style.top = Math.round(tb + 52) + 'px';
  }

  function openLinkPopover({ href = '', existing = false } = {}) {
    if (!isActive()) return false;
    linkPopoverState = { open: true, href: String(href || ''), existing: !!existing, token: ++linkPopoverToken };
    return pushState(true);
  }

  function observeBar(bar) {
    if (!bar || barObservers.has(bar)) return;
    barObservers.add(bar);
    const observer = new MutationObserver(() => {
      if (!isActive()) return;
      scheduleSync();
    });
    observer.observe(bar, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['class', 'disabled', 'hidden', 'aria-label', 'data-tip'],
    });
  }

  function attachObservers() {
    document.querySelectorAll('.edit-bar, .native-edit-tabs').forEach(observeBar);
    if (bodyObserver || !document.body) return;
    bodyObserver = new MutationObserver((records) => {
      if (typeof document === 'undefined' || !document || !document.body) return;
      for (const rec of records) {
        if (rec.type === 'childList') {
          for (const node of rec.addedNodes) {
            if (node && node.nodeType === 1 && (node.classList.contains('edit-bar') || node.classList.contains('native-edit-tabs'))) {
              observeBar(node);
            }
          }
        }
      }
      if (!chromeActive()) {
        if (isActive()) deactivate();
        return;
      }
      if (window.__nativeFormatAvailable && !isActive()) {
        tryActivate();
        return;
      }
      scheduleSync();
    });
    bodyObserver.observe(document.body, {
      childList: true,
      attributes: true,
      attributeFilter: ['class'],
    });
    for (const id of ['content', 'textarea']) {
      const el = document.getElementById(id);
      if (el) {
        new MutationObserver(() => scheduleSync()).observe(el, {
          attributes: true,
          attributeFilter: ['contenteditable', 'readonly', 'class', 'aria-busy', 'data-partial'],
        });
      }
    }
    for (const id of ['modalOverlay', 'imageLightbox']) {
      const el = document.getElementById(id);
      if (el) {
        new MutationObserver(() => scheduleSync()).observe(el, {
          attributes: true,
          attributeFilter: ['class', 'aria-hidden'],
        });
      }
    }
    document.addEventListener('selectionchange', () => {
      if (isActive()) scheduleSync();
    });
  }

  function tryActivate() {
    if (!window.__nativeFormatAvailable || !chromeActive() || !getApi()) return false;
    if (!window.NativeChrome || typeof NativeChrome.snapshot !== 'function') return false;
    active = true;
    document.documentElement.dataset.nativeFormat = 'true';
    attachObservers();
    pushState(true);
    return true;
  }

  function deactivate() {
    active = false;
    lastSignature = null;
    linkPopoverState = null;
    if (window.formatToolbar && typeof formatToolbar.cancelPendingLink === 'function') {
      formatToolbar.cancelPendingLink(false);
    }
    delete document.documentElement.dataset.nativeFormat;
    document.documentElement.style.removeProperty('--native-link-x');
  }

  function performAction(kind, anchorX) {
    if (!isActive() || typeof kind !== 'string' || !kind || hasBlockingModal()) return false;
    const state = snapshot();
    if (!state.visible || state.frozen || state.readOnly) return false;
    if (state.mode === 'source' && window.SourceToolbar && !document.querySelector('.source-bar')) {
      SourceToolbar.sync();
    }
    const bar = getActiveBar(state.mode);
    if (!bar) return false;
    if (state.mode === 'edit' && !bar.firstChild && window.formatToolbar) {
      formatToolbar.refresh();
    }
    const btn = bar.querySelector('button[data-kind="' + kind + '"]');
    if (!btn || btn.disabled) return false;

    btn.click();

    if (kind === 'insert' || kind === 'style') {
      positionMenu(anchorX);
    }

    scheduleSync();
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => scheduleSync());
    }
    return true;
  }

  function setMode(mode) {
    if (!isActive() || (mode !== 'edit' && mode !== 'source') || hasBlockingModal()) return false;
    const state = snapshot();
    if (!state.visible || state.frozen || state.readOnly) return false;
    linkPopoverState = null;
    if (window.formatToolbar && typeof formatToolbar.cancelPendingLink === 'function') {
      formatToolbar.cancelPendingLink(false);
    }
    if (window.FormatToolbarKit && typeof FormatToolbarKit.closeMenu === 'function') {
      FormatToolbarKit.closeMenu();
    }
    const promise = window.NativeChrome && typeof NativeChrome.setMode === 'function'
      ? NativeChrome.setMode(mode) : null;
    if (promise && typeof promise.then === 'function') {
      promise.then(() => scheduleSync(true), () => scheduleSync(true));
    } else {
      scheduleSync(true);
    }
    return true;
  }

  function done() {
    if (!isActive() || hasBlockingModal()) return false;
    const state = snapshot();
    if (!state.visible || state.frozen) return false;
    linkPopoverState = null;
    if (window.formatToolbar && typeof formatToolbar.cancelPendingLink === 'function') {
      formatToolbar.cancelPendingLink(false);
    }
    if (window.FormatToolbarKit && typeof FormatToolbarKit.closeMenu === 'function') {
      FormatToolbarKit.closeMenu();
    }
    const doneBtn = document.querySelector('.native-edit-done');
    if (doneBtn) {
      doneBtn.click();
    } else if (window.NativeChrome && typeof NativeChrome.toggleEditing === 'function') {
      void NativeChrome.toggleEditing();
    }
    scheduleSync(true);
    return true;
  }

  function pickMenuItem(menuKind, itemKey) {
    if (!isActive() || (menuKind !== 'insert' && menuKind !== 'style') || typeof itemKey !== 'string' || !itemKey || hasBlockingModal()) return false;
    const state = snapshot();
    if (!state.visible || state.frozen || state.readOnly) return false;
    if (state.mode === 'source' && window.SourceToolbar && !document.querySelector('.source-bar')) {
      SourceToolbar.sync();
    }
    const bar = getActiveBar(state.mode);
    if (!bar) return false;
    if (state.mode === 'edit' && !bar.firstChild && window.formatToolbar) {
      formatToolbar.refresh();
    }
    const trigger = bar.querySelector('button[data-kind="' + menuKind + '"]');
    if (!trigger || trigger.disabled) return false;
    trigger.click();
    const menuEl = document.querySelector('.edit-menu:not(.edit-picker)');
    if (menuEl) {
      const choice = menuEl.querySelector('button[data-kind="' + itemKey + '"]');
      if (choice) choice.click();
    }
    if (window.FormatToolbarKit && typeof FormatToolbarKit.closeMenu === 'function') {
      FormatToolbarKit.closeMenu();
    }
    scheduleSync();
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => scheduleSync());
    }
    return true;
  }

  window.__nativeFormatActivate = () => tryActivate();
  window.__nativeFormatDeactivate = () => deactivate();
  window.__nativeFormatAction = (kind, anchorX) => performAction(kind, anchorX);
  window.__nativeFormatMenuPick = (menuKind, itemKey) => pickMenuItem(menuKind, itemKey);
  window.__nativeFormatSetMode = (mode) => setMode(mode);
  window.__nativeFormatDone = () => done();
  window.__nativeFormatLinkApply = (href) => {
    linkPopoverState = null;
    if (window.formatToolbar && typeof formatToolbar.applyPendingLink === 'function') formatToolbar.applyPendingLink(href);
    scheduleSync(true);
  };
  window.__nativeFormatLinkRemove = () => {
    linkPopoverState = null;
    if (window.formatToolbar && typeof formatToolbar.removePendingLink === 'function') formatToolbar.removePendingLink();
    scheduleSync(true);
  };
  window.__nativeFormatLinkCancel = (restoreFocus) => {
    linkPopoverState = null;
    if (window.formatToolbar && typeof formatToolbar.cancelPendingLink === 'function') formatToolbar.cancelPendingLink(restoreFocus !== false);
    scheduleSync(true);
  };

  window.addEventListener('native-format-ready', () => { tryActivate(); });
  window.addEventListener('native-chrome-ready', () => { if (window.__nativeFormatAvailable) tryActivate(); });
  window.addEventListener('pywebviewready', () => { if (window.__nativeFormatAvailable) tryActivate(); });
  document.addEventListener('DOMContentLoaded', () => {
    attachObservers();
    if (window.__nativeFormatAvailable) tryActivate();
  });

  return { isActive, snapshot, sync: () => pushState(true), activate: tryActivate, deactivate, openLinkPopover };
})();
