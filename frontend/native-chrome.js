/* State adapter for AppKit chrome. Document mutations still use the production editor. */
window.NativeChrome = (() => {
  let editing = false, frozen = false, readError = false, transitioning = false;
  let lastDocument = null;
  let tabs = null, tabsObserver = null, savedRange = null;
  const active = () => typeof document !== 'undefined' && !!document && !!document.body && document.body.classList.contains('native-chrome');
  const source = () => typeof isSource !== 'undefined' && isSource;
  const hasBlockingModal = () => !!(document && document.querySelector('.modal-overlay.visible, .image-lightbox.visible, .goto-overlay:not([hidden])'));
  const label = (en, zh) => window.I18n ? I18n.t(en, zh) : en;
  function syncTabsWidth() {
    const width = active() && editing && tabs && !tabs.hidden ? Math.ceil(tabs.getBoundingClientRect().width) : 0;
    document.body.style.setProperty('--native-tabs-w', width + 'px');
    if (width && window.FormatToolbarKit) {
      document.querySelectorAll('.edit-bar:not([hidden])').forEach(bar => FormatToolbarKit.layoutBar(bar));
    }
  }
  function snapshot() {
    return { editing: active() && editing, mode: source() ? 'source' : 'edit', source: source(),
      dirty: typeof isDirty !== 'undefined' && isDirty, title: document.title,
      sidebar: !document.getElementById('tocSidebar')?.classList.contains('hidden'),
      modalOpen: hasBlockingModal() };
  }
  function performAction(action) {
    if (!active() || hasBlockingModal()) return false;
    if (action === 'sidebar') {
      if (typeof toggleToc === 'function') { toggleToc(); return true; }
      return false;
    }
    if (action === 'edit') {
      void toggleEditing();
      return true;
    }
    if (action === 'find') {
      if (typeof openFindBar === 'function') { openFindBar(); return true; }
      return false;
    }
    if (action === 'copy') {
      if (typeof copyAsRichText === 'function') { void copyAsRichText(); return true; }
      return false;
    }
    if (action === 'export') {
      if (typeof exportAs === 'function') { void exportAs(); return true; }
      return false;
    }
    if (action === 'share') {
      if (window.Bridge && typeof Bridge.callSafe === 'function') { Bridge.callSafe('share_document'); return true; }
      return false;
    }
    if (action === 'settings') {
      if (typeof openSettings === 'function') { void openSettings(); return true; }
      return false;
    }
    return false;
  }
  function makeTabs() {
    if (tabs) return;
    tabs = document.createElement('div'); tabs.className = 'native-edit-tabs';
    tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', label('Editing controls', '编辑操作'));
    const modes = document.createElement('div'); modes.className = 'native-mode-tabs';
    modes.setAttribute('role', 'tablist'); modes.setAttribute('aria-label', label('Editing mode', '编辑模式'));
    tabs.append(modes);
    for (const [mode, en, zh] of [['edit', 'Edit', '编辑'], ['source', 'Source', '源码']]) {
      const button = document.createElement('button'); button.type = 'button';
      button.className = 'native-edit-tab'; button.dataset.mode = mode;
      button.setAttribute('role', 'tab'); button.textContent = label(en, zh);
      button.setAttribute('aria-controls', mode === 'source' ? 'source' : 'content');
      button.addEventListener('keydown', async event => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const next = event.key === 'Home' ? 'edit' : event.key === 'End' ? 'source' : mode === 'edit' ? 'source' : 'edit';
        await setMode(next);
        tabs.querySelector(`[data-mode="${next}"]`).focus({ preventScroll: true });
      });
      button.addEventListener('mousedown', event => event.preventDefault());
      button.addEventListener('click', () => { void setMode(mode); }); modes.append(button);
    }
    document.body.append(tabs);
    if (window.ResizeObserver && !tabsObserver) {
      tabsObserver = new ResizeObserver(syncTabsWidth);
      tabsObserver.observe(tabs);
    }
  }
  const EDIT_TOOLBAR_EXTRA_PAD = 48;
  let editGlideTimer = null;
  function isSingleLineDocument() {
    if (source()) {
      const ta = document.getElementById('textarea');
      const lines = (ta ? ta.value : '').split('\n').filter(l => l.trim().length > 0);
      return lines.length <= 1;
    }
    const content = document.getElementById('content');
    if (!content) return false;
    const text = (content.innerText || content.textContent || '').trim();
    const lines = text ? text.split('\n').filter(l => l.trim().length > 0) : [];
    return lines.length <= 1;
  }
  function sync() {
    if (!active()) return;
    makeTabs();
    if (typeof filePath !== 'undefined' && filePath) {
      const title = filePath.split('/').pop();
      if (document.title !== title) document.title = title;
    }
    const wasEditing = document.body.classList.contains('native-editing');
    const scroller = document.querySelector('.scroll-wrap');
    const nativeFormatOn = document.documentElement.dataset.nativeFormat === 'true';
    if (nativeFormatOn && editing !== wasEditing) {
      clearTimeout(editGlideTimer);
      if (editing && isSingleLineDocument()) {
        document.body.classList.add('native-editing-glide');
        document.body.classList.toggle('native-editing', true);
        editGlideTimer = setTimeout(() => { document.body.classList.remove('native-editing-glide'); }, 300);
      } else {
        document.body.classList.remove('native-editing-glide');
        document.body.classList.toggle('native-editing', editing);
        if (scroller) {
          if (editing) {
            if (scroller.scrollTop > 0) {
              scroller.scrollTop += EDIT_TOOLBAR_EXTRA_PAD;
            }
          } else if (scroller.scrollTop > 0) {
            scroller.scrollTop = Math.max(0, scroller.scrollTop - EDIT_TOOLBAR_EXTRA_PAD);
          }
        }
      }
    } else {
      document.body.classList.toggle('native-editing', editing);
    }
    document.body.classList.toggle('native-source-mode', source());
    tabs.hidden = !editing;
    tabs.querySelectorAll('[role=tab]').forEach(tab => {
      const selected = tab.dataset.mode === (source() ? 'source' : 'edit');
      const title = tab.dataset.mode === 'source' ? label('Source', '源码') : label('Edit', '编辑');
      if (tab.textContent !== title) tab.textContent = title;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
    });
    tabs.setAttribute('aria-label', label('Editing controls', '编辑操作'));
    tabs.querySelector('[role=tablist]').setAttribute('aria-label', label('Editing mode', '编辑模式'));
    const content = document.getElementById('content'), textarea = document.getElementById('textarea');
    const writable = editing && !frozen && !readError && content.getAttribute('aria-busy') !== 'true';
    const editable = String(writable && !source());
    if (content.getAttribute('contenteditable') !== editable) content.setAttribute('contenteditable', editable);
    if (!editing) {
      const hint = document.getElementById('editHintBubble');
      if (hint) hint.classList.remove('visible');
    }
    textarea.readOnly = !writable;
    if (window.formatToolbar) formatToolbar.setPinned(editing && !source(), false);
    document.querySelectorAll('.edit-bar').forEach(bar => {
      bar.classList.remove('leaving');
      if (!editing || (bar.classList.contains('source-bar') ? !source() : source())) bar.hidden = true;
    });
    syncTabsWidth();
    if (window.Bridge && Bridge.ready()) Bridge.callSafe('sync_native_chrome', snapshot());
  }
  function beforeToggle() { if (active() && !transitioning && !hasBlockingModal()) { editing = true; sync(); } }
  async function setMode(mode) {
    if (!active() || !['edit', 'source'].includes(mode) || frozen || readError || transitioning || hasBlockingModal()) return snapshot();
    const wasSource = source();
    editing = true; transitioning = true;
    try { if (source() !== (mode === 'source')) await toggleView(); }
    finally { transitioning = false; sync(); }
    const target = document.getElementById(source() ? 'textarea' : 'content');
    const scroller = document.querySelector('.scroll-wrap'), top = scroller.scrollTop;
    target.focus({ preventScroll: true });
    if (!source() && !wasSource && savedRange && document.getElementById('content').contains(savedRange.startContainer)) {
      const selection = getSelection(); selection.removeAllRanges(); selection.addRange(savedRange); savedRange = null;
    }
    scroller.scrollTop = top; return snapshot();
  }
  async function leave() {
    if (!active() || transitioning || frozen || hasBlockingModal()) return snapshot();
    const selection = getSelection(), content = document.getElementById('content');
    if (!source() && selection.rangeCount && content.contains(selection.anchorNode)) savedRange = selection.getRangeAt(0).cloneRange();
    transitioning = true;
    editing = false;
    try { if (source()) await toggleView(); }
    finally { transitioning = false; editing = false; sync(); }
    document.activeElement?.blur(); return snapshot();
  }
  async function toggleEditing() { return editing ? leave() : setMode('edit'); }
  function documentLoaded({ path, content, readError: error }) {
    lastDocument = { path, content, readError: !!error };
    if (!active()) return;
    readError = !!error; savedRange = null;
    editing = !readError && (path === 'Untitled.md' || !path) && !(content || '').trim(); sync();
  }
  document.addEventListener('keydown', event => {
    if (!active() || event.defaultPrevented || event.isComposing || event.key !== 'Escape' || !editing) return;
    if (document.querySelector('.modal-overlay.visible, .image-lightbox.visible, .find-bar.visible, .goto-overlay:not([hidden]), .edit-menu, .edit-link-popover')) return;
    event.preventDefault(); event.stopImmediatePropagation(); void leave();
  }, true);
  document.addEventListener('click', event => {
    if (active() && event.target.closest('.edit-done[data-kind=done]')) {
      event.preventDefault(); event.stopImmediatePropagation(); void leave();
    }
  }, true);
  document.addEventListener('dblclick', event => {
    if (!active() || editing || source() || frozen || readError || transitioning || hasBlockingModal()) return;
    const content = document.getElementById('content');
    if (!content || !content.contains(event.target)) return;
    if (event.target.closest && event.target.closest('a, button, input, textarea, select, img, svg, .task-toggle, .code-copy-btn, .mermaid, .katex, .welcome-overlay')) return;
    if (document.caretRangeFromPoint) {
      const range = document.caretRangeFromPoint(event.clientX, event.clientY);
      if (range && content.contains(range.startContainer)) {
        range.collapse(true);
        savedRange = range;
      }
    }
    event.preventDefault();
    void setMode('edit');
  });
  document.addEventListener('DOMContentLoaded', () => {
    const freezeDocument = window.setQuitFrozen;
    window.setQuitFrozen = function(value) {
      const enabled = active();
      if (enabled) frozen = !!value;
      const result = freezeDocument(value);
      if (enabled) sync();
      return result;
    };
    const content = document.getElementById('content');
    content.addEventListener('click', event => {
      if (active() && !editing && event.target.closest('.task-toggle, .render-caret-spacer')) { event.preventDefault(); event.stopImmediatePropagation(); }
    }, true);
    for (const type of ['beforeinput', 'paste', 'cut', 'drop']) content.addEventListener(type, event => {
      const opensDocument = type === 'drop' && Array.from(event.dataTransfer?.files || []).every(file => /\.(md|markdown|mdown|mkd|mkdown|txt)$/i.test(file.name)) && event.dataTransfer?.files.length;
      if (active() && (!editing || frozen || readError) && !opensDocument) { event.preventDefault(); event.stopImmediatePropagation(); }
    }, true);
    content.addEventListener('mouseup', event => { if (active() && !editing) event.stopImmediatePropagation(); }, true);
    let pendingSnapshot = false, lastSnapshotSig = null;
    function pushSnapshot() {
      if (!active() || pendingSnapshot) return;
      pendingSnapshot = true;
      queueMicrotask(() => {
        pendingSnapshot = false;
        if (!active() || !window.Bridge || !Bridge.ready()) return;
        const snap = snapshot();
        const sig = JSON.stringify(snap);
        if (sig !== lastSnapshotSig) {
          lastSnapshotSig = sig;
          Bridge.callSafe('sync_native_chrome', snap);
        }
      });
    }
    let wasActive = active();
    const observedOverlays = new WeakSet();
    const modalObserver = new MutationObserver(() => {
      if (typeof document === 'undefined' || !document || !document.body) return;
      pushSnapshot();
    });
    const observeOverlay = node => {
      if (!node || observedOverlays.has(node)) return;
      observedOverlays.add(node);
      modalObserver.observe(node, { attributes: true, attributeFilter: ['class', 'aria-hidden', 'hidden'] });
    };
    for (const id of ['modalOverlay', 'imageLightbox', 'gotoOverlay']) observeOverlay(document.getElementById(id));
    new MutationObserver(records => {
      if (typeof document === 'undefined' || !document || !document.body) return;
      for (const rec of records) {
        if (rec.type === 'childList') {
          let touchedModal = false;
          for (const node of [...rec.addedNodes, ...rec.removedNodes]) {
            if (node && node.nodeType === 1 && node.matches?.('.modal-overlay, .image-lightbox, .goto-overlay')) {
              if (rec.addedNodes.length && node.isConnected) observeOverlay(node);
              touchedModal = true;
            }
          }
          if (touchedModal) pushSnapshot();
        }
      }
      const enabled = active();
      if (enabled !== wasActive) {
        wasActive = enabled;
        lastSnapshotSig = null;
        if (enabled) {
          const currentPath = typeof filePath === 'undefined' ? '' : filePath;
          const currentContent = document.getElementById('textarea').value;
          const cached = lastDocument && lastDocument.path === currentPath ? lastDocument : null;
          documentLoaded({ path: currentPath, content: currentContent, readError: cached ? cached.readError : false });
        }
        else {
          editing = false;
          if (tabs) tabs.hidden = true;
          document.body.classList.remove('native-editing', 'native-source-mode');
          document.body.style.removeProperty('--native-tabs-w');
        }
      }
    }).observe(document.body, { childList: true, attributes: true, attributeFilter: ['class'] });
    if (window.NativeFind) NativeFind.install();
    if (active()) sync();
  });
  return { toggleEditing, performAction, snapshot, setMode, documentLoaded, beforeToggle, sync, setFrozen(value) { frozen = !!value; } };
})();
