/* Bridge adapter for AppKit floating Find/Replace overlay.
 * Keeps existing DocumentFind + EditorFeatures search/replace semantics intact.
 * Does NOT auto-enable on load: main must call bind()/activate()/install().
 */
window.NativeFind = (() => {
  let bound = false;
  let active = false;
  let nativeFocused = false;
  let nativeFocusField = null;
  let inNativeAction = false;
  let lastSignature = null;
  let observer = null;
  let origOpenFindBar = null;
  let origCloseFindBar = null;
  let pendingSync = false;

  function getApi() {
    return window.pywebview && window.pywebview.api && typeof window.pywebview.api.sync_native_find === 'function'
      ? window.pywebview.api.sync_native_find
      : null;
  }

  function isActive() {
    return active && document.documentElement.dataset.nativeFind === 'true';
  }

  function hasBlockingModal() {
    return !!(typeof document !== 'undefined' && document && document.querySelector('.modal-overlay.visible, .image-lightbox.visible, .goto-overlay:not([hidden])'));
  }

  function isFocused() {
    return isActive() && nativeFocused;
  }

  function focusedField() {
    return isActive() ? nativeFocusField : null;
  }

  function isSourceMode() {
    const src = document.getElementById('source');
    if (src && src.classList.contains('visible')) return true;
    return typeof window.isSource === 'boolean' ? window.isSource : false;
  }

  function canReplace() {
    return isSourceMode() ? !!document.getElementById('textarea') && !document.getElementById('textarea').readOnly : document.getElementById('content')?.getAttribute('contenteditable') === 'true' && !window.__mdPartialRender;
  }

  function computeTopOffset() {
    if (document.documentElement.dataset.nativeChrome === 'true') {
      const tb = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--titlebar-h')) || 40;
      const editing = document.documentElement.dataset.nativeFormat === 'true' && document.body.classList.contains('native-editing');
      return editing ? Math.round(tb + 52) : Math.round(tb + 4);
    }
    if (document.documentElement.dataset.nativeFormat === 'true') return 0;
    const bars = document.querySelectorAll('.edit-bar:not([hidden])');
    let maxBottom = 0;
    for (const bar of bars) {
      const style = window.getComputedStyle(bar);
      if (style.display === 'none' || style.visibility === 'hidden') continue;
      const rect = bar.getBoundingClientRect();
      const bottom = Math.max(bar.offsetHeight || 0, Math.ceil(rect.bottom));
      if (bottom > maxBottom) maxBottom = bottom;
    }
    return Math.max(0, Math.min(120, maxBottom));
  }

  function collectLabels() {
    const findInput = document.getElementById('findInput');
    const replaceInput = document.getElementById('replaceInput');
    const replaceOne = document.querySelector('.replace-action[data-replace-all="false"]');
    const replaceAll = document.querySelector('.replace-action[data-replace-all="true"]');
    const prev = document.getElementById('findPrev');
    const next = document.getElementById('findNext');
    const close = document.getElementById('findClose');
    const labels = {};
    if (findInput && findInput.placeholder) labels.findPlaceholder = findInput.placeholder;
    if (replaceInput && replaceInput.placeholder) labels.replacePlaceholder = replaceInput.placeholder;
    if (replaceOne && replaceOne.textContent) labels.replace = replaceOne.textContent.trim();
    if (replaceAll && replaceAll.textContent) labels.replaceAll = replaceAll.textContent.trim();
    if (prev && prev.title) labels.prevTitle = prev.title;
    if (next && next.title) labels.nextTitle = next.title;
    if (close && close.title) labels.closeTitle = close.title;
    return labels;
  }

  function snapshot(extra = {}) {
    const bar = document.getElementById('findBar');
    const findInput = document.getElementById('findInput');
    const replaceInput = document.getElementById('replaceInput');
    const countEl = document.getElementById('findCount');
    const nextBtn = document.getElementById('findNext');
    const state = {
      visible: !!(bar && bar.classList.contains('visible')),
      source: isSourceMode(),
      query: findInput ? findInput.value : '',
      replace: replaceInput ? replaceInput.value : '',
      countText: countEl ? (countEl.textContent || '') : '',
      hasMatches: !!(nextBtn && !nextBtn.disabled),
      canReplace: canReplace(),
      disabled: hasBlockingModal(),
      topOffset: computeTopOffset(),
      labels: collectLabels(),
    };
    if (extra && extra.focus !== undefined) state.focus = extra.focus;
    if (extra && extra.selectAll !== undefined) state.selectAll = !!extra.selectAll;
    return state;
  }

  function sync(options = {}) {
    if (!isActive()) return false;
    const api = getApi();
    if (!api) return false;
    const blocked = hasBlockingModal();
    const effectiveOptions = blocked ? { ...options, focus: undefined, selectAll: undefined } : options;
    const payload = snapshot(effectiveOptions);
    const sig = JSON.stringify({
      visible: payload.visible,
      source: payload.source,
      query: payload.query,
      replace: payload.replace,
      countText: payload.countText,
      hasMatches: payload.hasMatches,
      canReplace: payload.canReplace,
      disabled: payload.disabled,
      topOffset: payload.topOffset,
      labels: payload.labels,
    });
    const hasFocusDirective = !blocked && options && (options.focus === 'find' || options.focus === 'replace');
    if (!options.force && !hasFocusDirective && sig === lastSignature) return false;
    lastSignature = sig;
    try {
      const res = api.call(window.pywebview.api, payload);
      if (res && typeof res.catch === 'function') res.catch(() => {});
      return true;
    } catch (e) {
      return false;
    }
  }

  function scheduleSync() {
    if (!isActive() || pendingSync) return;
    pendingSync = true;
    queueMicrotask(() => {
      pendingSync = false;
      sync();
    });
  }

  function onReadyEvent() {
    if (bound && !isActive()) activate();
  }

  function wrapGlobals() {
    if (typeof window.openFindBar === 'function' && !origOpenFindBar) {
      origOpenFindBar = window.openFindBar;
      window.openFindBar = function wrappedOpenFindBar(...args) {
        const hadSelection = !!(window.getSelection && window.getSelection().toString());
        const result = origOpenFindBar.apply(this, args);
        if (isActive()) {
          const bar = document.getElementById('findBar');
          const visible = !!(bar && bar.classList.contains('visible'));
          if (visible && !hasBlockingModal()) {
            const toc = document.getElementById('tocSidebar');
            if (toc && toc.classList.contains('hidden') && typeof toggleToc === 'function') {
              toggleToc();
            }
            sync({ force: true, focus: 'find', selectAll: !hadSelection });
          } else {
            nativeFocused = false;
            nativeFocusField = null;
            sync({ force: true });
          }
        }
        return result;
      };
    }

    if (typeof window.closeFindBar === 'function' && !origCloseFindBar) {
      origCloseFindBar = window.closeFindBar;
      window.closeFindBar = function wrappedCloseFindBar(...args) {
        nativeFocused = false;
        nativeFocusField = null;
        const result = origCloseFindBar.apply(this, args);
        if (isActive()) sync({ force: true });
        return result;
      };
    }
  }

  function bind() {
    wrapGlobals();
    if (bound) return true;
    bound = true;
    window.addEventListener('native-find-ready', onReadyEvent);
    window.addEventListener('pywebviewready', onReadyEvent);

    if (typeof MutationObserver === 'function' && !observer) {
      const observedOverlays = new WeakSet();
      const observeOverlay = (node) => {
        if (!node || observedOverlays.has(node)) return;
        observedOverlays.add(node);
        observer.observe(node, { attributes: true, attributeFilter: ['class', 'aria-hidden', 'hidden'] });
      };
      observer = new MutationObserver((records) => {
        for (const rec of records) {
          if (rec.type === 'childList') {
            for (const node of rec.addedNodes) {
              if (node && node.nodeType === 1 && node.matches &&
                  node.matches('.modal-overlay, .image-lightbox, .goto-overlay')) {
                observeOverlay(node);
              }
            }
          }
        }
        if (!inNativeAction) scheduleSync();
      });
      const bar = document.getElementById('findBar');
      const count = document.getElementById('findCount');
      const next = document.getElementById('findNext');
      const prev = document.getElementById('findPrev');
      const source = document.getElementById('source');
      if (bar) observer.observe(bar, { attributes: true, attributeFilter: ['class', 'hidden'] });
      if (count) observer.observe(count, { childList: true, characterData: true, subtree: true });
      if (next) observer.observe(next, { attributes: true, attributeFilter: ['disabled'] });
      if (prev) observer.observe(prev, { attributes: true, attributeFilter: ['disabled'] });
      if (source) observer.observe(source, { attributes: true, attributeFilter: ['class'] });
      const content = document.getElementById('content');
      const textarea = document.getElementById('textarea');
      if (content) observer.observe(content, { attributes: true, attributeFilter: ['contenteditable'] });
      if (textarea) observer.observe(textarea, { attributes: true, attributeFilter: ['readonly'] });
      observeOverlay(document.getElementById('modalOverlay'));
      observeOverlay(document.getElementById('imageLightbox'));
      observeOverlay(document.getElementById('gotoOverlay'));
      observer.observe(document.body, { childList: true, attributes: true, attributeFilter: ['class'] });
    }
    return true;
  }

  function activate() {
    if (!window.__nativeFindAvailable || !getApi()) return false;
    bind();
    const wasActive = isActive();
    active = true;
    document.documentElement.dataset.nativeFind = 'true';
    if (!wasActive) lastSignature = null;
    sync({ force: !wasActive });
    return true;
  }

  function install(options = {}) {
    if (options && options.available === true) window.__nativeFindAvailable = true;
    bind();
    return activate();
  }

  function deactivate() {
    active = false;
    nativeFocused = false;
    nativeFocusField = null;
    lastSignature = null;
    delete document.documentElement.dataset.nativeFind;
  }

  function setNativeFocus(focused, field) {
    if (focused && hasBlockingModal()) return;
    nativeFocused = !!focused;
    nativeFocusField = nativeFocused && (field === 'find' || field === 'replace') ? field : null;
  }

  function setQuery(query) {
    if (hasBlockingModal()) return false;
    const input = document.getElementById('findInput');
    if (!input) return false;
    inNativeAction = true;
    try {
      const nextVal = String(query == null ? '' : query);
      if (input.value !== nextVal) input.value = nextVal;
      if (typeof window.doFind === 'function') window.doFind();
      else input.dispatchEvent(new Event('input', { bubbles: true }));
    } finally {
      inNativeAction = false;
    }
    sync({ force: true });
    return true;
  }

  function setReplace(text) {
    if (hasBlockingModal()) return false;
    const input = document.getElementById('replaceInput');
    if (!input) return false;
    inNativeAction = true;
    try {
      input.value = String(text == null ? '' : text);
    } finally {
      inNativeAction = false;
    }
    return true;
  }

  function next() {
    if (hasBlockingModal()) return false;
    inNativeAction = true;
    try {
      if (typeof window.findNext === 'function') window.findNext();
      else document.getElementById('findNext')?.click();
    } finally {
      inNativeAction = false;
    }
    sync({ force: true });
    return true;
  }

  function prev() {
    if (hasBlockingModal()) return false;
    inNativeAction = true;
    try {
      if (typeof window.findPrev === 'function') window.findPrev();
      else document.getElementById('findPrev')?.click();
    } finally {
      inNativeAction = false;
    }
    sync({ force: true });
    return true;
  }

  function runReplace(all, text) {
    if (hasBlockingModal()) return false;
    if (!canReplace()) return false;
    const replaceInput = document.getElementById('replaceInput');
    const btn = document.querySelector(`.replace-action[data-replace-all="${all ? 'true' : 'false'}"]`);
    if (!btn) return false;
    const restoreField = nativeFocused ? (nativeFocusField || 'replace') : null;
    inNativeAction = true;
    try {
      if (replaceInput && text !== undefined) replaceInput.value = String(text == null ? '' : text);
      btn.click();
    } finally {
      inNativeAction = false;
    }
    sync({ force: true, focus: restoreField || undefined });
    return true;
  }

  function replaceOne(text) {
    return runReplace(false, text);
  }

  function replaceAll(text) {
    return runReplace(true, text);
  }

  function close() {
    if (hasBlockingModal()) return false;
    nativeFocused = false;
    nativeFocusField = null;
    inNativeAction = true;
    try {
      if (typeof window.closeFindBar === 'function') window.closeFindBar();
      else document.getElementById('findClose')?.click();
    } finally {
      inNativeAction = false;
    }
    sync({ force: true });
    return true;
  }

  function open() {
    if (hasBlockingModal()) return false;
    const toc = document.getElementById('tocSidebar');
    if (toc && toc.classList.contains('hidden') && typeof toggleToc === 'function') {
      toggleToc();
    }
    if (typeof window.openFindBar === 'function') window.openFindBar();
    return true;
  }

  return {
    bind,
    activate,
    install,
    deactivate,
    isActive,
    isFocused,
    focusedField,
    setNativeFocus,
    snapshot,
    sync,
    setQuery,
    setReplace,
    next,
    prev,
    replaceOne,
    replaceAll,
    close,
    open,
  };
})();
