// 目录布局、滚动跟踪与双视图定位：由入口显式注入依赖。
window.DocumentOutline = {
  create(deps) {
    const {
      document, window, Node, NodeFilter, history, getComputedStyle, requestAnimationFrame, escHtml, t, 
      getPageWidth, placeCaretAtSafeRenderedLanding, state,
    } = deps;
    function syncTocToggle(hidden) {
      const toggle = document.getElementById('tocToggle');
      if (!toggle) return;
      toggle.classList.toggle('collapsed', hidden);
      toggle.setAttribute('aria-expanded', hidden ? 'false' : 'true');
      toggle.setAttribute('aria-label', hidden ? t('Show outline', '显示大纲') : t('Hide outline', '隐藏大纲'));
      toggle.setAttribute('title', hidden ? t('Show outline', '显示大纲') : t('Hide outline', '隐藏大纲'));
    }


    let nativeOutlineActive = false;
    let nativeSidebarWidth = Number.isFinite(window.__nativeOutlineWidth) ? window.__nativeOutlineWidth : 0;
    const initialExpanded = Number(window.__nativeOutlineExpandedWidth);
    let lastExpandedNativeWidth = (Number.isFinite(initialExpanded) && initialExpanded > 0)
      ? initialExpanded
      : (nativeSidebarWidth > 0 ? nativeSidebarWidth : 204);
    let cachedNativeHeadings = [];
    let lastNativeHeadingsKey = null;
    let lastNativeActiveId = undefined;
    let lastNativeSidebar = undefined;
    let lastNativeFooterText = undefined;
    let lastNativeModalOpen = undefined;
    let modalObserverStarted = false;
    let pendingModalPush = false;
    const BLOCKING_MODAL_SELECTOR = '.modal-overlay.visible, .image-lightbox.visible, .goto-overlay:not([hidden])';
    const hasBlockingModal = () => !!(document && typeof document.querySelector === 'function' && document.querySelector(BLOCKING_MODAL_SELECTOR));

    function getNativeOutlineApi() {
      return window.pywebview && window.pywebview.api && typeof window.pywebview.api.sync_native_outline === 'function'
        ? window.pywebview.api.sync_native_outline : null;
    }

    function isNativeOutlineActive() {
      return nativeOutlineActive || document.documentElement.dataset.nativeOutline === 'true';
    }

    function pushNativeOutlineState(patch, force = false) {
      if (!isNativeOutlineActive()) return;
      const api = getNativeOutlineApi();
      if (!api) return;
      const payload = {};
      if (Object.prototype.hasOwnProperty.call(patch, 'headings')) {
        const key = patch.headingsKey !== undefined ? patch.headingsKey : JSON.stringify(patch.headings);
        if (force || key !== lastNativeHeadingsKey) {
          lastNativeHeadingsKey = key;
          payload.headings = patch.headings;
        }
      }
      if (Object.prototype.hasOwnProperty.call(patch, 'activeId')) {
        const nextActive = patch.activeId || null;
        if (force || nextActive !== lastNativeActiveId) {
          lastNativeActiveId = nextActive;
          payload.activeId = nextActive;
        }
      }
      if (Object.prototype.hasOwnProperty.call(patch, 'sidebar')) {
        const nextSidebar = !!patch.sidebar;
        if (force || nextSidebar !== lastNativeSidebar) {
          lastNativeSidebar = nextSidebar;
          payload.sidebar = nextSidebar;
        }
      }
      if (Object.prototype.hasOwnProperty.call(patch, 'footerText')) {
        const nextFooter = typeof patch.footerText === 'string' ? patch.footerText : '';
        if (force || nextFooter !== lastNativeFooterText) {
          lastNativeFooterText = nextFooter;
          payload.footerText = nextFooter;
        }
      }
      if (Object.prototype.hasOwnProperty.call(patch, 'modalOpen')) {
        const nextModal = !!patch.modalOpen;
        if (force || nextModal !== lastNativeModalOpen) {
          lastNativeModalOpen = nextModal;
          payload.modalOpen = nextModal;
        }
      }
      if (Object.prototype.hasOwnProperty.call(patch, 'countMenu') && patch.countMenu && typeof patch.countMenu === 'object') {
        payload.countMenu = patch.countMenu;
      }
      if (!Object.keys(payload).length) return;
      try {
        const res = api.call(window.pywebview.api, payload);
        if (res && typeof res.catch === 'function') res.catch(() => {});
      } catch (e) {}
    }

    function setNativeSidebarWidth(width) {
      const w = Number(width);
      if (!Number.isFinite(w) || w < 0) return;
      const hasToc = document.body.classList.contains('has-toc');
      const prevEffective = hasToc ? (nativeSidebarWidth > 0 ? nativeSidebarWidth : lastExpandedNativeWidth) : 0;
      nativeSidebarWidth = w;
      if (w > 0) lastExpandedNativeWidth = w;
      const ew = Number(window.__nativeOutlineExpandedWidth);
      if (Number.isFinite(ew) && ew > 0) lastExpandedNativeWidth = ew;
      const nextEffective = hasToc ? (nativeSidebarWidth > 0 ? nativeSidebarWidth : lastExpandedNativeWidth) : 0;
      if (isNativeOutlineActive() && Math.abs(nextEffective - prevEffective) > 0.5) updateTocAwarePageLayout();
    }

    function currentFooterText() {
      const label = document.querySelector('#tocSidebar .toc-count-label');
      return label ? (label.textContent || '').trim() : '';
    }

    function scheduleModalPush() {
      if (!isNativeOutlineActive() || pendingModalPush) return;
      pendingModalPush = true;
      queueMicrotask(() => {
        pendingModalPush = false;
        pushNativeOutlineState({ modalOpen: hasBlockingModal() });
      });
    }

    function ensureModalObserver() {
      if (modalObserverStarted || typeof MutationObserver !== 'function' || !document) return;
      modalObserverStarted = true;
      const observedOverlays = new WeakSet();
      const attrObserver = new MutationObserver(() => scheduleModalPush());
      const observeOverlay = (node) => {
        if (!node || observedOverlays.has(node)) return;
        observedOverlays.add(node);
        attrObserver.observe(node, { attributes: true, attributeFilter: ['class', 'aria-hidden', 'hidden'] });
      };
      for (const id of ['modalOverlay', 'imageLightbox', 'gotoOverlay']) observeOverlay(document.getElementById(id));
      if (document.body) {
        new MutationObserver((records) => {
          let touched = false;
          for (const rec of records) {
            if (rec.type !== 'childList') continue;
            for (const node of [...rec.addedNodes, ...rec.removedNodes]) {
              if (node && node.nodeType === 1 && node.matches && node.matches('.modal-overlay, .image-lightbox, .goto-overlay')) {
                if (node.isConnected) observeOverlay(node);
                touched = true;
              }
            }
          }
          if (touched) scheduleModalPush();
        }).observe(document.body, { childList: true });
      }
    }

    function tryActivateNativeOutline(width) {
      const ew = Number(window.__nativeOutlineExpandedWidth);
      if (Number.isFinite(ew) && ew > 0) lastExpandedNativeWidth = ew;
      if (width !== undefined) setNativeSidebarWidth(width);
      if (!window.__nativeOutlineAvailable || !getNativeOutlineApi()) return false;
      const wasActive = nativeOutlineActive && document.documentElement.dataset.nativeOutline === 'true';
      nativeOutlineActive = true;
      document.documentElement.dataset.nativeOutline = 'true';
      ensureModalObserver();
      if (!wasActive) {
        applyTocVisibility();
        updateTocAwarePageLayout();
      }
      const toc = document.getElementById('tocSidebar');
      pushNativeOutlineState({
        headings: cachedNativeHeadings,
        headingsKey: lastNativeHeadingsKey !== null ? lastNativeHeadingsKey : JSON.stringify(cachedNativeHeadings),
        activeId: getActiveTocTarget(),
        sidebar: !!(toc && !toc.classList.contains('hidden')),
        footerText: state.tocHasContent ? currentFooterText() : '',
        modalOpen: hasBlockingModal(),
      }, true);
      return true;
    }

    window.__nativeOutlineActivate = (width) => tryActivateNativeOutline(width);
    window.__nativeOutlineSetWidth = (width) => setNativeSidebarWidth(width);
    window.addEventListener('native-outline-ready', (e) => {
      tryActivateNativeOutline(e && e.detail ? e.detail.width : window.__nativeOutlineWidth);
    });
    window.addEventListener('pywebviewready', () => {
      if (window.__nativeOutlineAvailable) tryActivateNativeOutline(window.__nativeOutlineWidth);
    });

    function isTocAutoHideWidth() {
      const effectiveWidth = nativeOutlineActive ? window.innerWidth + (nativeSidebarWidth || 0) : window.innerWidth;
      return effectiveWidth < deps.TOC_AUTO_HIDE_WIDTH;
    }

    function shouldAutoShowToc() {
      return state.tocHasContent && !isTocAutoHideWidth();
    }

    // 目录宽度随标题长度与窗口宽度自适应：最长标题决定理想宽度，夹在 168–220px 且不超过窗口的 20%。
    let tocMeasure = null;
    function computeTocWidth(entries) {
      const base = deps.TOC_WIDTH || 200;
      if (!entries || !entries.length || /jsdom/i.test(navigator.userAgent)) return base;
      try {
        tocMeasure = tocMeasure || document.createElement('canvas').getContext('2d');
        const style = getComputedStyle(document.getElementById('tocSidebar'));
        tocMeasure.font = '600 ' + style.fontSize + ' ' + style.fontFamily;
        let widest = 0;
        for (const { text, indent } of entries) widest = Math.max(widest, tocMeasure.measureText(text).width + indent);
        const ideal = Math.ceil(widest + 16 + 12);
        return Math.round(Math.max(168, Math.min(ideal, 220, window.innerWidth * 0.2)));
      } catch (e) { return base; }
    }
    function tocWidthNow() { return computeTocWidth(state.tocEntries); }

    function updateTocAwarePageLayout() {
      const page = document.getElementById('page');
      if (!page) return;

      if (document.body.classList.contains('is-source')) {
        const hasToc = document.body.classList.contains('has-toc');
        const nativeActive = isNativeOutlineActive();
        const sidebarW = nativeActive
          ? (nativeSidebarWidth > 0 ? nativeSidebarWidth : lastExpandedNativeWidth)
          : tocWidthNow();
        if (hasToc) {
          document.body.style.setProperty('--outline-width', sidebarW + 'px');
          if (!nativeActive) document.getElementById('tocSidebar').style.width = sidebarW + 'px';
        }
        const left = hasToc ? sidebarW : 0;
        const width = Math.max(0, window.innerWidth - left);
        page.style.setProperty('--toc-aware-page-left', Math.round(left) + 'px');
        page.style.setProperty('--toc-aware-page-width', Math.round(width) + 'px');
        document.body.classList.add('page-measured');
        return;
      }

      if (!document.body.classList.contains('has-toc')) {
        // Keep an explicit pixel position (centred) so showing / hiding the outline can glide instead of jumping.
        const pw = Math.min(getPageWidth(), window.innerWidth);
        page.style.setProperty('--toc-aware-page-left', Math.max(0, Math.round((window.innerWidth - pw) / 2)) + 'px');
        page.style.setProperty('--toc-aware-page-width', Math.round(pw) + 'px');
        document.body.classList.add('page-measured');
        return;
      }
      document.body.classList.add('page-measured');

      const nativeActive = isNativeOutlineActive();
      const sidebarW = nativeActive
        ? (nativeSidebarWidth > 0 ? nativeSidebarWidth : lastExpandedNativeWidth)
        : tocWidthNow();
      document.body.style.setProperty('--outline-width', sidebarW + 'px');
      const tw = sidebarW;
      const windowWidth = window.innerWidth;
      if (!nativeActive) {
        document.getElementById('tocSidebar').style.width = sidebarW + 'px';
      }
      const pageWidth = getPageWidth();
      const compressedWidth = Math.max(0, windowWidth - tw);
      let targetWidth = Math.min(pageWidth, compressedWidth);
      let targetLeft = tw;

      if (windowWidth > tw + pageWidth) {
        targetWidth = pageWidth;
        const rightPaneCenterMaxWidth = Math.max(deps.TOC_RIGHT_PANE_CENTER_MAX_WIDTH, tw * 2 + pageWidth);
        const rightPaneCenteredLeft = tw + (Math.min(windowWidth, rightPaneCenterMaxWidth) - tw - pageWidth) / 2;
        const fullWindowCenteredLeft = (windowWidth - pageWidth) / 2;
        targetLeft = windowWidth <= rightPaneCenterMaxWidth + tw
          ? rightPaneCenteredLeft
          : fullWindowCenteredLeft;
      }

      // leave room for the section arrows that sit just left of the headings, and the same room on the
      // right, so the column stays centred between the outline and the window edge in narrow windows
      const minLeft = tw + 26;
      if (targetLeft < minLeft) {
        targetWidth = Math.min(targetWidth, Math.max(0, windowWidth - tw - 52));
        targetLeft = tw + (windowWidth - tw - targetWidth) / 2;
      }
      page.style.setProperty('--toc-aware-page-left', Math.round(targetLeft) + 'px');
      page.style.setProperty('--toc-aware-page-width', Math.round(targetWidth) + 'px');
    }

    let anchorRaf = 0;
    function captureViewportAnchor(wrap, refY) {
      const content = document.getElementById('content');
      if (!content) return null;
      const cr = content.getBoundingClientRect();
      if (document.caretRangeFromPoint && cr.width > 8) {
        const range = document.caretRangeFromPoint(cr.left + Math.min(80, cr.width * 0.25), refY + 6);
        if (range && content.contains(range.startContainer)) {
          const rr = range.getBoundingClientRect();
          if (rr && (rr.height > 0 || rr.top !== 0)) {
            return { range, offset: rr.top - refY };
          }
        }
      }
      const blocks = content.querySelectorAll('h1,h2,h3,h4,h5,h6,p,li,pre,blockquote,tr,figure');
      for (const el of blocks) {
        const r = el.getBoundingClientRect();
        if (r.bottom > refY + 2) {
          return { el, offset: r.top - refY };
        }
      }
      return null;
    }

    function pinViewportAnchor(wrap, anchor, refY, durationMs) {
      if (anchorRaf) { cancelAnimationFrame(anchorRaf); anchorRaf = 0; }
      if (!anchor || !wrap) return;
      const endAt = performance.now() + durationMs;
      const tick = () => {
        const rect = anchor.range ? anchor.range.getBoundingClientRect() : anchor.el.getBoundingClientRect();
        if (rect) {
          const delta = rect.top - (refY + anchor.offset);
          if (Math.abs(delta) > 0.5) wrap.scrollTop += delta;
        }
        if (performance.now() < endAt) {
          anchorRaf = requestAnimationFrame(tick);
        } else {
          anchorRaf = 0;
        }
      };
      anchorRaf = requestAnimationFrame(tick);
    }

    function setTocVisible(visible) {
      const toc = document.getElementById('tocSidebar');
      const page = document.getElementById('page');
      const show = !!visible;
      const animate = !!setTocVisible.animate;
      setTocVisible.animate = false;
      const shouldGlide = !!(document.body.classList.contains('has-toc') !== show && animate && page);
      const reduceMotion = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      const prevRect = (shouldGlide && !reduceMotion) ? page.getBoundingClientRect() : null;
      if (setTocVisible.timer) { clearTimeout(setTocVisible.timer); setTocVisible.timer = 0; }
      if (typeof setTocVisible.cleanup === 'function') { setTocVisible.cleanup(); setTocVisible.cleanup = null; }
      if (shouldGlide && !reduceMotion) document.body.classList.add('toc-animating');
      toc.classList.toggle('hidden', !show);
      const changed = document.body.classList.contains('has-toc') !== show;
      const wrap = (changed && !state.isSource && !setTocVisible.suppressAnchor) ? document.querySelector('.scroll-wrap') : null;
      let anchor = null, refY = 0;
      if (wrap && wrap.scrollTop > 2) {
        const tb = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--titlebar-h')) || 40;
        const topPad = tb + (document.body.classList.contains('native-editing') ? 68 : 20);
        refY = wrap.getBoundingClientRect().top + topPad;
        anchor = captureViewportAnchor(wrap, refY);
      }
      document.body.classList.toggle('has-toc', show);
      syncTocToggle(!show);
      updateTocAwarePageLayout();
      if (anchor && wrap) {
        const rect = anchor.range ? anchor.range.getBoundingClientRect() : anchor.el.getBoundingClientRect();
        if (rect) {
          const delta = rect.top - (refY + anchor.offset);
          if (Math.abs(delta) > 0.5) wrap.scrollTop += delta;
        }
      }
      if (shouldGlide && !reduceMotion && prevRect) {
        const nextRect = page.getBoundingClientRect();
        const dx = Math.abs(nextRect.left - prevRect.left);
        const dw = Math.abs(nextRect.width - prevRect.width);
        if (dx <= 1) {
          document.body.classList.remove('toc-animating');
          if (dw > 1 && window.Folding) Folding.place();
        } else {
          let finished = false;
          const finish = () => {
            if (finished) return;
            finished = true;
            if (setTocVisible.timer) { clearTimeout(setTocVisible.timer); setTocVisible.timer = 0; }
            page.removeEventListener('transitionend', onEnd);
            if (setTocVisible.cleanup === finish) setTocVisible.cleanup = null;
            document.body.classList.remove('toc-animating');
            if (dw > 1 && window.Folding) Folding.place();
          };
          const onEnd = (e) => {
            if (e.target === page && e.propertyName === 'margin-left') finish();
          };
          setTocVisible.cleanup = finish;
          page.addEventListener('transitionend', onEnd);
          setTocVisible.timer = setTimeout(finish, 320);
        }
      }
      pushNativeOutlineState({ sidebar: show }, animate);
    }

    function cancelViewportAnchor() {
      if (anchorRaf) { cancelAnimationFrame(anchorRaf); anchorRaf = 0; }
    }

    function applyTocVisibility() {
      if (isTocAutoHideWidth() && state.tocManualOverride !== true) {
        setTocVisible(false);
        return;
      }
      setTocVisible(state.tocManualOverride === null ? shouldAutoShowToc() : state.tocManualOverride);
    }

    function handleTocResize() {
      if (isTocAutoHideWidth()) {
        if (state.tocManualOverride === true) state.tocManualOverride = null;
        setTocVisible(false);
        return;
      }
      applyTocVisibility();
      updateTocAwarePageLayout();
      if (!state.isSource) scheduleScrollSpy();
    }


    // ── 字数统计：目录最底部，随目录一起收起 / 展开 ──
    const COUNT_MODES = ['words', 'chars', 'charsWithSpaces', 'tokens'];
    function countMode() { try { const v = localStorage.getItem('mdp-count-mode'); return COUNT_MODES.includes(v) ? v : 'words'; } catch (e) { return 'words'; } }
    function countText(root) {
      const clone = root.cloneNode(true);
      clone.querySelectorAll('.code-copy-btn, .fold-more, .fold-toggle, .task-toggle, .read-end, style, script').forEach(el => el.remove());
      return (clone.textContent || '').replace(/ /g, ' ');
    }
    function countAll(text) {
      const noBreaks = text.replace(/[\r\n]+/g, '');
      const cjk = (text.match(/[㐀-鿿豈-﫿぀-ヿ가-힯]/gu) || []).length;
      const latin = (text.replace(/[㐀-鿿豈-﫿぀-ヿ가-힯]/gu, ' ').match(/[\p{L}\p{N}]+(?:['’\-][\p{L}\p{N}]+)*/gu) || []).length;
      const nonCjk = noBreaks.replace(/[㐀-鿿豈-﫿぀-ヿ가-힯]/gu, '').length;
      const tokens = noBreaks.trim().length ? Math.max(1, Math.round(cjk * 0.75 + nonCjk / 4)) : 0;
      return { words: cjk + latin, chars: noBreaks.replace(/\s/g, '').length, charsWithSpaces: noBreaks.length, tokens };
    }
    function formatCount(mode, n) {
      const number = n.toLocaleString(document.documentElement.lang || undefined);
      if (mode === 'words') return t('{n} words', '{n} 个字').replace('{n}', number);
      if (mode === 'tokens') return t('~{n} tokens', '约 {n} tokens').replace('{n}', number);
      return t('{n} characters', '{n} 个字符').replace('{n}', number);
    }
    function isCountHidden() {
      try { return localStorage.getItem('mdp-count-hidden') === '1'; } catch (e) { return false; }
    }
    let countMenu = null;
    function closeCountMenu() { if (countMenu) { countMenu.remove(); countMenu = null; } }
    function refreshCount() {
      const footer = document.querySelector('#tocSidebar .toc-count');
      if (!footer) return;
      const content = document.getElementById('content');
      const textarea = document.getElementById('textarea');
      if (!content && !textarea) return;
      const sourceText = state.isSource ? (textarea ? textarea.value : '') : countText(content);
      const totals = countAll(sourceText);
      footer.dataset.totals = JSON.stringify(totals);
      const mode = countMode();
      const hidden = isCountHidden();
      const labelText = hidden ? '' : formatCount(mode, totals[mode]);
      footer.hidden = hidden;
      const labelEl = footer.querySelector('.toc-count-label');
      if (labelEl) labelEl.textContent = labelText;
      pushNativeOutlineState({
        footerText: labelText,
        countMenu: { mode, words: totals.words || 0, chars: totals.chars || 0, charsWithSpaces: totals.charsWithSpaces || 0, tokens: totals.tokens || 0, hidden },
      });
    }
    function applyCountMode(mode) {
      if (mode === 'hidden') {
        try { localStorage.setItem('mdp-count-hidden', '1'); } catch (e) {}
        closeCountMenu();
        refreshCount();
        return true;
      }
      if (mode === 'show') {
        try { localStorage.setItem('mdp-count-hidden', '0'); } catch (e) {}
        refreshCount();
        return true;
      }
      if (COUNT_MODES.includes(mode)) {
        try { localStorage.setItem('mdp-count-hidden', '0'); localStorage.setItem('mdp-count-mode', mode); } catch (e) {}
        closeCountMenu();
        refreshCount();
        return true;
      }
      return false;
    }
    window.__nativeOutlineSetCountMode = applyCountMode;
    function openCountMenu(anchorButton, nativeAnchor = false) {
      const footer = document.querySelector('#tocSidebar .toc-count');
      if (!footer) return false;
      if (!footer.dataset.totals) refreshCount();
      const totals = JSON.parse(footer.dataset.totals || '{}'), current = countMode();
      const names = { words: t('Words', '字数'), chars: t('Characters (no spaces)', '字符数（不计空格）'), charsWithSpaces: t('Characters (with spaces)', '字符数（计空格）'), tokens: t('Est. tokens', '估算 Token') };
      countMenu = document.createElement('div'); countMenu.className = 'count-menu'; countMenu.setAttribute('role', 'menu');
      countMenu.setAttribute('aria-label', t('Word count', '字数统计'));
      const items = [];
      for (const mode of COUNT_MODES) {
        const item = document.createElement('button'); item.type = 'button'; item.setAttribute('role', 'menuitemradio'); item.setAttribute('aria-checked', String(mode === current));
        item.innerHTML = '<span class="count-check">' + (mode === current ? '✓' : '') + '</span><span class="count-name"></span><span class="count-num"></span>';
        item.querySelector('.count-name').textContent = names[mode]; item.querySelector('.count-num').textContent = (totals[mode] || 0).toLocaleString();
        item.addEventListener('click', () => { applyCountMode(mode); });
        countMenu.append(item);
        items.push(item);
      }
      const sep = document.createElement('div'); sep.className = 'count-sep';
      sep.style.cssText = 'height:1px;margin:4px 8px;background:var(--ui-line,rgba(0,0,0,.08));';
      countMenu.append(sep);
      const hideItem = document.createElement('button'); hideItem.type = 'button'; hideItem.setAttribute('role', 'menuitem');
      hideItem.innerHTML = '<span class="count-check"></span><span class="count-name"></span>';
      hideItem.querySelector('.count-name').textContent = t('Hide word count', '隐藏字数统计');
      hideItem.addEventListener('click', () => { applyCountMode('hidden'); });
      countMenu.append(hideItem);
      items.push(hideItem);
      countMenu.addEventListener('keydown', (e) => {
        const idx = items.indexOf(document.activeElement);
        if (e.key === 'ArrowDown') { e.preventDefault(); items[(idx + 1 + items.length) % items.length].focus(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); items[(idx - 1 + items.length) % items.length].focus(); }
        else if (e.key === 'Home') { e.preventDefault(); items[0].focus(); }
        else if (e.key === 'End') { e.preventDefault(); items[items.length - 1].focus(); }
      });
      document.body.append(countMenu);
      if (nativeAnchor || isNativeOutlineActive() || !anchorButton) {
        countMenu.style.left = '12px';
        countMenu.style.bottom = '12px';
        const activeItem = items.find(el => el.getAttribute('aria-checked') === 'true') || items[0];
        if (activeItem) activeItem.focus();
      } else {
        const box = anchorButton.getBoundingClientRect();
        countMenu.style.left = Math.max(8, box.left) + 'px';
        countMenu.style.bottom = (innerHeight - box.top + 6) + 'px';
      }
      return true;
    }
    window.__nativeOutlineToggleCountMenu = () => {
      if (hasBlockingModal()) return false;
      if (countMenu) { closeCountMenu(); return false; }
      return openCountMenu(null, true);
    };
    function addCountFooter(toc) {
      const footer = document.createElement('div'); footer.className = 'toc-count';
      const button = document.createElement('button'); button.type = 'button'; button.setAttribute('aria-haspopup', 'menu');
      button.innerHTML = '<span class="toc-count-label"></span><svg viewBox="0 0 10 6" width="8" height="5" aria-hidden="true"><path d="m1 1 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
      button.addEventListener('click', () => {
        if (countMenu) { closeCountMenu(); return; }
        openCountMenu(button, false);
      });
      footer.append(button); toc.append(footer);
      refreshCount();
    }
    document.addEventListener('mousedown', (e) => { if (countMenu && !countMenu.contains(e.target) && !e.target.closest('.toc-count')) closeCountMenu(); }, true);
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeCountMenu(); }, true);
    let countTimer = 0;
    let liveTocTimer = 0;
    function parseSourceHeadings(md) {
      const lines = String(md || '').split('\n');
      const used = new Map();
      const out = [];
      let inFence = false;
      for (const line of lines) {
        if (/^\s*(```|~~~)/.test(line)) { inFence = !inFence; continue; }
        if (inFence) continue;
        const m = line.match(/^(#{1,6})\s+(.+?)\s*#*\s*$/);
        if (!m) continue;
        const level = m[1].length;
        const rawText = m[2].replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/[`*_~]/g, '').trim();
        let id = slugifyHeading(rawText);
        const count = used.get(id) || 0;
        used.set(id, count + 1);
        if (count > 0) id = id + '-' + count;
        out.push({ id, text: rawText, level });
      }
      return out;
    }
    let lastBuiltHeadingsKey = null;
    function refreshLiveToc() {
      const toc = document.getElementById('tocSidebar');
      const toggle = document.getElementById('tocToggle');
      if (!toc) return;
      if (state.isSource) {
        const ta = document.getElementById('textarea');
        if (!ta) return;
        const headings = parseSourceHeadings(ta.value);
        const key = JSON.stringify(headings);
        if (key === lastNativeHeadingsKey) return;
        const levels = Array.from(new Set(headings.map(h => h.level))).sort((a, b) => a - b);
        state.tocHasContent = headings.length >= 2;
        if (toggle) toggle.style.display = state.tocHasContent ? '' : 'none';
        state.tocEntries = headings.map(h => ({ text: h.text, indent: Math.max(0, levels.indexOf(h.level)) * 12 }));
        toc.innerHTML = '<ul>' + headings.map(h => {
          const rel = Math.max(0, levels.indexOf(h.level)) * 12;
          return `<li><a class="toc-level-${h.level}" style="padding-left: ${rel}px;" href="#${encodeURIComponent(h.id)}" data-target="${escHtml(h.id)}" title="${escHtml(h.text)}">${escHtml(h.text)}</a></li>`;
        }).join('') + '</ul>';
        if (state.tocHasContent) addCountFooter(toc);
        cachedNativeHeadings = headings;
        applyTocVisibility();
        pushNativeOutlineState({
          headings: cachedNativeHeadings,
          headingsKey: key,
          sidebar: !toc.classList.contains('hidden'),
          footerText: state.tocHasContent ? currentFooterText() : '',
          ...(state.tocHasContent ? {} : { activeId: null }),
        });
        updateSourceTocHighlight();
        return;
      }
      const content = document.getElementById('content');
      if (!content) return;
      applyHeadingAnchors(content);
      const headings = Array.from(content.querySelectorAll('h1, h2, h3, h4, h5, h6')).map(h => {
        let text;
        if (h.querySelector('.fold-toggle')) {
          const clone = h.cloneNode(true);
          clone.querySelectorAll('.fold-toggle').forEach(el => el.remove());
          text = (clone.textContent || '').trim();
        } else {
          text = (h.textContent || '').trim();
        }
        return { id: h.id, text, level: parseInt(h.tagName.slice(1), 10) || 1 };
      });
      if (JSON.stringify(headings) !== lastBuiltHeadingsKey) {
        buildToc(content);
      }
    }
    function scheduleLiveToc() {
      clearTimeout(liveTocTimer);
      liveTocTimer = setTimeout(refreshLiveToc, 120);
    }
    document.addEventListener('input', (e) => {
      const id = e.target && e.target.id;
      if (id === 'content' || id === 'textarea') {
        clearTimeout(countTimer);
        countTimer = setTimeout(refreshCount, 400);
        scheduleLiveToc();
      }
    });
    if (typeof MutationObserver === 'function') {
      const attachLiveTocObserver = () => {
        const content = document.getElementById('content');
        if (!content || content._liveTocObserved) return;
        content._liveTocObserved = true;
        new MutationObserver((mutations) => {
          if (state.isSource || !content.isContentEditable) return;
          const isOnlyFindHighlight = mutations.length > 0 && mutations.every(m => {
            if (m.type !== 'childList') return false;
            const touched = [...m.addedNodes, ...m.removedNodes];
            const hasMark = touched.some(n => n.nodeType === 1 && n.matches && n.matches('mark.find-highlight'));
            return hasMark && touched.every(n =>
              n.nodeType === 3 || (n.nodeType === 1 && n.matches && n.matches('mark.find-highlight'))
            );
          });
          if (!isOnlyFindHighlight) scheduleLiveToc();
        }).observe(content, { childList: true, subtree: true, characterData: true });
      };
      if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', attachLiveTocObserver);
      else attachLiveTocObserver();
    }

    function buildToc(container) {
      const toc = document.getElementById('tocSidebar');
      const toggle = document.getElementById('tocToggle');
      const headings = Array.from(container.querySelectorAll('h1, h2, h3, h4, h5, h6'));
      const visibleHeadingLevels = Array.from(new Set(headings
        .map(h => parseInt(h.tagName.slice(1), 10))
        .filter(level => Number.isFinite(level))))
        .sort((a, b) => a - b);
      state.tocHasContent = headings.length >= 2;
      if (toggle) toggle.style.display = state.tocHasContent ? '' : 'none';
      state.tocEntries = headings.map(h => ({ text: h.textContent.trim(), indent: Math.max(0, visibleHeadingLevels.indexOf(parseInt(h.tagName.slice(1), 10))) * 12 }));
      toc.innerHTML = '<ul>' + headings.map((h, index) => {
        const level = parseInt(h.tagName.slice(1), 10);
        const relativeIndent = Math.max(0, visibleHeadingLevels.indexOf(level)) * 12;
        return `<li><a class="toc-level-${level}" style="padding-left: ${relativeIndent}px;" href="#${encodeURIComponent(h.id)}" data-target="${escHtml(h.id)}" title="${escHtml(h.textContent)}">${escHtml(h.textContent)}</a></li>`;
      }).join('') + '</ul>';
      if (state.tocHasContent) addCountFooter(toc, container);
      cachedNativeHeadings = headings.map(h => {
        let text;
        if (h.querySelector('.fold-toggle')) {
          const clone = h.cloneNode(true);
          clone.querySelectorAll('.fold-toggle').forEach(el => el.remove());
          text = (clone.textContent || '').trim();
        } else {
          text = (h.textContent || '').trim();
        }
        return { id: h.id, text, level: parseInt(h.tagName.slice(1), 10) || 1 };
      });
      const headingsKey = JSON.stringify(cachedNativeHeadings);
      lastBuiltHeadingsKey = headingsKey;
      if (window.__nativeOutlineAvailable && !nativeOutlineActive) tryActivateNativeOutline(window.__nativeOutlineWidth);
      applyTocVisibility();
      pushNativeOutlineState({
        headings: cachedNativeHeadings,
        headingsKey,
        sidebar: !toc.classList.contains('hidden'),
        footerText: state.tocHasContent ? currentFooterText() : '',
        ...(state.tocHasContent ? {} : { activeId: null }),
      });
      setupScrollSpy(headings);
      // Re-sync the highlight once layout settles (e.g. after mermaid reflow).
      requestAnimationFrame(() => { if (!state.isSource) updateScrollSpy(); });
    }

    // ── Scroll-spy: keep the TOC highlight in sync with the rendered view ──
    // Deterministic geometric spy: the "current" heading is the last heading
    // whose top has scrolled to/above a small band near the top of the
    // viewport. This replaces the previous IntersectionObserver-based spy,
    // whose result depended on WHEN the browser delivered intersection
    // callbacks (throttled/coalesced differently in WKWebView vs Blink) and on
    // the exact landing geometry of the scroll, so it could disagree with the
    // entry the user actually clicked. An explicitly-clicked TOC target
    // (explicitTocTarget) temporarily wins over the spy until the user scrolls.
    let scrollSpyRaf = null;
    function setupScrollSpy(headings) {
      if (!headings || headings.length === 0) return;
      updateScrollSpy();
    }

    function updateScrollSpy() {
      if (state.isSource) return; // source mode maintains its own highlight
      if (explicitTocTarget) return; // a click is in flight; don't clobber it
      const content = document.getElementById('content');
      const toc = document.getElementById('tocSidebar');
      if (!content || !toc) return;
      const headings = Array.from(content.querySelectorAll('h1, h2, h3, h4, h5, h6'));
      const links = toc.querySelectorAll('a');
      if (headings.length === 0 || links.length === 0) return;
      const scrollY = document.querySelector('.scroll-wrap').scrollTop;
      let currentId = null;
      for (const h of headings) {
        if (h.offsetTop - TOC_SPY_BAND <= scrollY) currentId = h.id;
        else break;
      }
      if (!currentId) currentId = headings[0].id;
      setTocActive(currentId);
      ensureTocActiveVisible();
    }

    function scheduleScrollSpy() {
      if (scrollSpyRaf) return;
      scrollSpyRaf = requestAnimationFrame(() => { scrollSpyRaf = null; updateScrollSpy(); });
    }

    // Mode-aware scroll handler: as soon as the user scrolls (i.e. the wrap
    // moves away from the position our own code last set programmatically),
    // the explicitly-clicked target expires and the spy takes over again.
    function scheduleTocSync() {
      const wrap = document.querySelector('.scroll-wrap');
      if (explicitTocTarget && wrap && Date.now() > smoothUntil && Math.abs(wrap.scrollTop - lastProgrammaticScrollTop) > 2) {
        explicitTocTarget = null;
      }
      if (state.isSource) scheduleSourceTocHighlight();
      else scheduleScrollSpy();
    }

    function toggleToc() {
      const toc = document.getElementById('tocSidebar');
      const nextVisible = toc.classList.contains('hidden');
      state.tocManualOverride = nextVisible;
      if (!nextVisible) {
        const bar = document.getElementById('findBar');
        if (bar && bar.classList.contains('visible')) {
          if (window.NativeFind && typeof NativeFind.isActive === 'function' && NativeFind.isActive()) {
            NativeFind.close();
          } else if (typeof window.closeFindBar === 'function') {
            window.closeFindBar();
          }
        }
      }
      setTocVisible.animate = true;   // only a deliberate open / close glides; loading a document must not
      setTocVisible(nextVisible);
      setTocVisible.animate = false;
    }


    function slugifyHeading(text) {
      return (text || '')
        .trim()
        .toLowerCase()
        .replace(/[\s\u00A0]+/g, '-')
        .replace(/[^\w\-\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g, '')
        .replace(/-+/g, '-')
        .replace(/^-|-$/g, '') || 'heading';
    }

    function applyHeadingAnchors(container, used = new Map()) {
      container.querySelectorAll('h1, h2, h3, h4, h5, h6').forEach((heading) => {
        let id = heading.getAttribute('id') || slugifyHeading(heading.textContent);
        const count = used.get(id) || 0;
        used.set(id, count + 1);
        if (count > 0) id = id + '-' + count;
        heading.setAttribute('id', id);
      });
    }

    function scrollToHash(hash) {
      if (!hash || hash === '#') return false;
      const raw = hash.slice(1);
      let id = raw;
      try { id = decodeURIComponent(raw); } catch (e) {}

      // In source mode, scroll the textarea to the heading line instead of
      // looking for a DOM element (which only exists in rendered mode).
      if (state.isSource) {
        const textarea = document.getElementById('textarea');
        const md = textarea.value;
        const line = findHeadingLineInMarkdown(md, id);
        if (line >= 0) {
          let pos = 0;
          const lines = md.split('\n');
          for (let i = 0; i < line; i++) {
            pos += lines[i].length + 1;
          }
          textarea.setSelectionRange(pos, pos);
          // Scroll first, then focus with preventScroll: focusing a textarea
          // reveals the caret and may scroll its scrollport, which would fight
          // the explicit scroll (and WKWebView can do so asynchronously).
          scrollTextareaToLine(line);
          try { textarea.focus({ preventScroll: true }); } catch (e) { textarea.focus(); }
          markExplicitTocTarget(id);
          return true;
        }
        return false;
      }

      const target = document.getElementById(id) || document.getElementById(raw);
      if (!target) return false;
      // Highlight the clicked entry immediately (explicit user intent) instead
      // of relying on the scroll-spy to observe where the scroll landed, and
      // scroll with the same measured math used elsewhere (a plain
      // scrollIntoView leaves the final geometry up to the engine).
      if (window.Folding) Folding.reveal(target);
      markExplicitTocTarget(id);
      scrollToTocTarget(id, true);
      // Reflect the jump in the URL; harmless if the engine refuses on file://.
      try {
        if (history && history.replaceState) history.replaceState(null, '', '#' + encodeURIComponent(target.id));
      } catch (e) {}
      return true;
    }


    // ── TOC-based position sync ──
    // When toggling between source and rendered modes, instead of trying to
    // map the exact cursor position (which is fragile), we use the currently
    // active TOC entry as the anchor point and scroll to that heading.

    function getActiveTocTarget() {
      const toc = document.getElementById('tocSidebar');
      if (!toc) return null;
      const active = toc.querySelector('a.toc-active');
      return active ? active.getAttribute('data-target') : null;
    }

    // The heading is "current" when its top is at/above this band below the
    // viewport top. Used by both the rendered-mode scroll-spy and the
    // source-mode reference line so the two modes agree on the active heading.
    const TOC_SPY_BAND = 80;

    // The heading the user explicitly clicked (or that a mode switch scrolled
    // to). While set, the scroll-spy keeps its hands off the highlight, so the
    // entry the user chose stays highlighted even when the landing geometry
    // disagrees (e.g. a heading near the document end that cannot reach the
    // top of the viewport). Cleared as soon as the user scrolls.
    let explicitTocTarget = null;
    // The scrollTop our own code last set programmatically; used by
    // scheduleTocSync() to tell programmatic scrolls from user-initiated ones.
    let lastProgrammaticScrollTop = -1;

    function setTocActive(headingId) {
      const toc = document.getElementById('tocSidebar');
      if (!toc) return;
      toc.querySelectorAll('a').forEach((a) => {
        const active = a.getAttribute('data-target') === headingId;
        a.classList.toggle('toc-active', active);
        if (active) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
      });
      pushNativeOutlineState({ activeId: headingId || null });
    }

    function markExplicitTocTarget(headingId) {
      explicitTocTarget = headingId || null;
      if (explicitTocTarget) setTocActive(headingId);
    }

    // Place the caret at the very start of a rendered heading. Used before
    // focusing the contenteditable so the browser's reveal-caret scroll points
    // at the heading instead of the document start.
    function placeCaretAtHeading(headingId) {
      if (!headingId) return;
      const h = document.getElementById(headingId);
      if (!h) return;
      const sel = window.getSelection();
      if (!sel) return;
      const range = document.createRange();
      const node = h.firstChild && h.firstChild.nodeType === Node.TEXT_NODE ? h.firstChild : h;
      range.setStart(node, 0);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
    }

    // Collect every heading line in a markdown source together with its slug,
    // applying the SAME duplicate-suffix rule as applyHeadingAnchors() uses for
    // the rendered DOM ("foo", "foo-1", "foo-2"). Without this, the source-side
    // lookup produced the plain slug for repeated headings while the rendered
    // heading had a -N suffix, so TOC clicks and highlight sync missed (or hit
    // the wrong copy of) duplicate headings. Fence-aware: heading-looking lines
    // inside ``` fenced code blocks are ignored.
    let cachedHeadingText = null;
    let cachedHeadings = [];
    function collectMarkdownHeadingSlugs(md) {
      if (md === cachedHeadingText) return cachedHeadings;
      const slugs = [];
      const used = new Map();
      const lines = md.split('\n');
      let inFence = false;
      let fenceMarker = '';
      for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        const fm = line.match(/^[ \t]*(`{3,}|~{3,})/);
        if (fm) {
          if (!inFence) { inFence = true; fenceMarker = fm[1][0]; }
          else if (fm[1][0] === fenceMarker) { inFence = false; }
          continue;
        }
        if (inFence) continue;
        const m = line.match(/^(#{1,6})\s+(.+)$/);
        if (!m) continue;
        let slug = slugifyHeading(m[2].trim().replace(/\s+#+\s*$/, ''));
        const count = used.get(slug) || 0;
        used.set(slug, count + 1);
        if (count > 0) slug = slug + '-' + count;
        slugs.push({ line: i, slug });
      }
      cachedHeadingText = md;
      cachedHeadings = slugs;
      return slugs;
    }

    function findHeadingLineInMarkdown(md, headingId) {
      if (!headingId) return -1;
      const found = collectMarkdownHeadingSlugs(md).find((s) => s.slug === headingId);
      return found ? found.line : -1;
    }

    // ── Source-mode geometry ──
    // All source-mode positioning is based on the browser's ACTUAL rendered
    // geometry of the highlight layer (Range.getClientRects), never on
    // line-number × line-height math. The math is invalid for two reasons:
    //  1. The rendered line pitch can differ from CSS line-height (native
    //     text rendering / sub-pixel rounding), an error that accumulates
    //     linearly with depth.
    //  2. Long lines WRAP under white-space:pre-wrap, so a logical line is
    //     several visual lines tall; a "top = lineN × pitch" formula lands
    //     below the real heading (this is why the caret was correct — the
    //     browser placed it at the true geometry — but the content was not at
    //     the top of the viewport).

    // Top (in the scroll-wrap's content coordinates) of the given logical line
    // of the highlight layer — i.e. the scrollTop that puts that line at the
    // very top of the viewport. Empty lines return null.
    function sourceLineTop(line) {
      const layer = document.getElementById('highlightLayer');
      const wrap = document.querySelector('.scroll-wrap');
      if (!layer || !wrap || !state._sourceLineStarts) return null;
      const start = state._sourceLineStarts[line];
      if (start === undefined) return null;
      const nl = state._sourceLayerText.indexOf('\n', start);
      const end = nl === -1 ? state._sourceLayerText.length : nl;
      if (end === start) return null; // empty line
      const range = findRangeBetween(layer, start, end);
      if (!range) return null;
      const rects = range.getClientRects();
      if (!rects || !rects.length) return null;
      const wrapRect = wrap.getBoundingClientRect();
      return rects[0].top - wrapRect.top + wrap.scrollTop;
    }

    // Scroll the source view so that the given logical line sits `offset`
    // pixels below the top of the viewport, using its measured real position.
    function scrollTextareaToLine(line, offset = 12) {
      if (line < 0) return;
      const wrap = document.querySelector('.scroll-wrap');
      const top = sourceLineTop(line);
      if (top === null) return;
      wrap.scrollTo({ top: Math.max(0, top - offset), behavior: 'auto' });
      lastProgrammaticScrollTop = wrap.scrollTop;
    }

    let smoothUntil = 0;
    function scrollToTocTarget(headingId, smooth) {
      if (!headingId) return;
      const target = document.getElementById(headingId);
      if (!target) return;
      const wrap = document.querySelector('.scroll-wrap');
      if (wrap) {
        // Scroll the wrap directly so the heading lands near the top — more
        // reliable than scrollIntoView inside the embedded WebView.
        const top = target.getBoundingClientRect().top - wrap.getBoundingClientRect().top + wrap.scrollTop - 20;
        const calm = smooth && !(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
        if (calm) {
          const goal = Math.max(0, Math.min(top, wrap.scrollHeight - wrap.clientHeight));
          smoothUntil = Date.now() + 1200;                  // glide to the heading instead of jumping
          wrap.scrollTo({ top: goal, behavior: 'smooth' });
          lastProgrammaticScrollTop = goal;
        } else {
          wrap.scrollTo({ top: Math.max(0, top), behavior: 'auto' });
          lastProgrammaticScrollTop = wrap.scrollTop;
        }
      } else {
        target.scrollIntoView({ behavior: 'auto', block: 'start' });
      }
    }

    // ── Native-chrome block/caret position sync ──
    // Maps authoritative MarkdownPipeline.lex top-level tokens 1:1 to meaningful
    // top-level DOM children of #content, captured once right before toggleView.
    const RENDER_SKIP = '[data-render-only], .frontmatter, .remote-image-bar, .footnotes, .markdown-definitions, .fold-more, .read-end';
    const RELOAD_BLOCKS = 'h1,h2,h3,h4,h5,h6,p,pre,li,blockquote,.table-wrap,.math-block,.mermaid-diagram';
    const CHROME_IGNORE = '.code-copy-btn, .fold-more, .fold-toggle, .task-toggle, .read-end, style, script';
    const SKIP_TOKENS = new Set(['space', 'def', 'footnote', 'footnotes']);
    let cachedTokenMd = null, cachedTokens = [];

    const isNativeChrome = () => !!(document.body && document.body.classList.contains('native-chrome'));
    const directListItems = (el) => Array.from(el.children).filter((c) => c.tagName === 'LI');
    const getTopRenderedBlocks = (content) => content ? Array.from(content.children).filter((el) => !el.matches(RENDER_SKIP)) : [];

    function countNewlines(str, from, to) {
      let n = 0;
      for (let i = from; i < to; i++) if (str.charCodeAt(i) === 10) n++;
      return n;
    }

    function domBlockType(el) {
      const tag = el.tagName;
      if (/^H[1-6]$/.test(tag)) return 'heading';
      if (tag === 'P') return 'paragraph';
      if (tag === 'PRE' || el.classList.contains('mermaid-diagram')) return 'code';
      if (tag === 'TABLE' || el.classList.contains('table-wrap')) return 'table';
      if (tag === 'BLOCKQUOTE' || el.classList.contains('markdown-alert')) return 'blockquote';
      if (tag === 'UL' || tag === 'OL') return 'list';
      if (tag === 'HR') return 'hr';
      return el.classList.contains('math-block') ? 'blockMath' : 'html';
    }

    function trimNewlineSpan(text, start, end) {
      while (start < end && text[start] === '\n') start++;
      while (end > start && text[end - 1] === '\n') end--;
      return [start, end];
    }

    function getTopSourceTokens(md) {
      if (md === cachedTokenMd) return cachedTokens;
      const pipeline = window.MarkdownPipeline;
      if (!pipeline || typeof pipeline.lex !== 'function') return [];
      const text = String(md || '');
      const fm = pipeline.frontmatter ? pipeline.frontmatter(text) : null;
      const fmOffset = fm ? fm[0].length : 0;
      const body = text.slice(fmOffset);
      const result = [];
      let cursor = 0, prevPos = 0, prevLine = 0;
      for (const tok of pipeline.lex(body) || []) {
        if (!tok || !tok.raw) continue;
        const idx = body.indexOf(tok.raw, cursor);
        if (idx < 0) continue;
        cursor = idx + tok.raw.length;
        if (SKIP_TOKENS.has(tok.type)) continue;
        if (tok.type === 'html' && /^\s*(?:<!--[\s\S]*?-->\s*)+$/.test(tok.raw)) continue;
        const [s, e] = trimNewlineSpan(body, idx, cursor);
        const startOffset = fmOffset + s, endOffset = fmOffset + e;
        prevLine += countNewlines(text, prevPos, startOffset);
        const startLine = prevLine;
        const endLine = startLine + countNewlines(text, startOffset, endOffset);
        prevPos = startOffset;
        result.push({
          type: tok.type, raw: tok.raw, rawOffset: fmOffset + idx,
          startOffset, endOffset, startLine, endLine,
          items: tok.type === 'list' ? tok.items : null,
        });
      }
      cachedTokenMd = md;
      cachedTokens = result;
      return result;
    }

    function listItemSpans(md, tok) {
      const spans = [];
      let cur = 0;
      for (const item of tok.items || []) {
        if (!item.raw) continue;
        const local = tok.raw.indexOf(item.raw, cur);
        if (local < 0) continue;
        cur = local + item.raw.length;
        const [s, e] = trimNewlineSpan(tok.raw, local, cur);
        const startOffset = tok.rawOffset + s, endOffset = tok.rawOffset + e;
        spans.push({ startOffset, endOffset, startLine: tok.startLine + countNewlines(md, tok.startOffset, startOffset) });
      }
      return spans;
    }

    function directChildOf(parent, node) {
      let el = node && node.nodeType === Node.ELEMENT_NODE ? node : node && node.parentElement;
      while (el && el.parentElement !== parent) el = el.parentElement;
      return el && el.parentElement === parent ? el : null;
    }

    function directListItemOf(listEl, node) {
      if (!listEl || (listEl.tagName !== 'UL' && listEl.tagName !== 'OL')) return -1;
      const li = directChildOf(listEl, node);
      return li && li.tagName === 'LI' ? directListItems(listEl).indexOf(li) : -1;
    }

    function captureRenderedAnchor() {
      if (!isNativeChrome()) return null;
      const content = document.getElementById('content'), wrap = document.querySelector('.scroll-wrap');
      if (!content || !wrap || content.classList.contains('hidden')) return null;
      const wrapRect = wrap.getBoundingClientRect(), blocks = getTopRenderedBlocks(content);
      const sel = window.getSelection();
      if (sel && sel.rangeCount) {
        const range = sel.getRangeAt(0);
        const topEl = content.contains(range.startContainer) ? directChildOf(content, range.startContainer) : null;
        if (topEl && !topEl.matches(RENDER_SKIP)) {
          const rects = range.getClientRects(), elRect = topEl.getBoundingClientRect();
          const caretRect = rects && rects.length ? rects[0] : elRect;
          const index = blocks.indexOf(topEl);
          if (index >= 0 && elRect.height && caretRect.bottom > wrapRect.top && caretRect.top < wrapRect.bottom) {
            const itemIndex = directListItemOf(topEl, range.startContainer);
            return { index, totalBlocks: blocks.length, type: domBlockType(topEl), itemIndex, offset: (itemIndex >= 0 ? caretRect.top : elRect.top) - wrapRect.top };
          }
        }
      }
      if (wrap.scrollTop <= 1) return { atTop: true };
      const pos = window.ReadingFeatures?.captureReloadPosition?.(false);
      if (!pos || !pos.anchor) return null;
      const allBlocks = Array.from(content.querySelectorAll(RELOAD_BLOCKS)).filter((b) => !b.closest('[data-render-only]'));
      const target = allBlocks.filter((b) => b.tagName === pos.anchor.tag && b.textContent === pos.anchor.text)[pos.anchor.occurrence];
      const topEl = target ? directChildOf(content, target) : null;
      if (!topEl) return null;
      if (topEl.classList.contains('frontmatter')) return { atTop: true };
      const index = blocks.indexOf(topEl);
      if (index < 0) return null;
      const itemIndex = directListItemOf(topEl, target);
      const offset = target === topEl || itemIndex >= 0 ? pos.anchor.offset : topEl.getBoundingClientRect().top - wrapRect.top;
      return { index, totalBlocks: blocks.length, type: domBlockType(topEl), itemIndex, offset };
    }

    function captureSourceAnchor() {
      if (!isNativeChrome()) return null;
      const textarea = document.getElementById('textarea'), wrap = document.querySelector('.scroll-wrap');
      if (!textarea || !wrap) return null;
      const md = textarea.value, tokens = getTopSourceTokens(md);
      if (!tokens.length) return null;
      const wrapTop = wrap.scrollTop, wrapHeight = wrap.clientHeight;
      if (document.activeElement === textarea) {
        const pos = textarea.selectionStart, cursorLine = countNewlines(md, 0, pos);
        const cursorTop = sourceLineTop(cursorLine);
        if (cursorTop !== null && cursorTop >= wrapTop - 4 && cursorTop <= wrapTop + wrapHeight - 8) {
          if (pos < tokens[0].startOffset) return { atTop: true };
          let idx = tokens.findIndex((t) => pos <= t.endOffset);
          if (idx < 0) idx = tokens.length - 1;
          const tok = tokens[idx];
          const spans = tok.type === 'list' ? listItemSpans(md, tok) : [];
          const itemIndex = spans.length ? spans.findIndex((s) => pos <= s.endOffset) : -1;
          const lineTop = sourceLineTop(itemIndex >= 0 ? spans[itemIndex].startLine : tok.startLine);
          return { index: idx, totalBlocks: tokens.length, type: tok.type, itemIndex, offset: lineTop !== null ? lineTop - wrapTop : cursorTop - wrapTop, atTop: wrapTop <= 1 && cursorLine === 0 };
        }
      }
      if (wrapTop <= 1) return { atTop: true };
      let low = 0, high = tokens.length - 1, cand = -1;
      while (low <= high) {
        const mid = (low + high) >> 1, top = sourceLineTop(tokens[mid].startLine);
        if (top === null) { low = mid + 1; continue; }
        if (top <= wrapTop + 4) { cand = mid; low = mid + 1; } else high = mid - 1;
      }
      let idx = cand >= 0 ? cand : 0;
      if (cand >= 0) {
        const endTop = sourceLineTop(tokens[cand].endLine);
        if (endTop !== null && endTop + 16 < wrapTop && cand + 1 < tokens.length) idx = cand + 1;
      }
      const tok = tokens[idx];
      let itemIndex = -1, lineForOffset = tok.startLine;
      if (tok.type === 'list') {
        const spans = listItemSpans(md, tok);
        itemIndex = spans.findIndex((s) => { const t = sourceLineTop(s.startLine); return t !== null && t >= wrapTop - 16; });
        if (itemIndex >= 0) lineForOffset = spans[itemIndex].startLine;
      }
      const tokTop = sourceLineTop(lineForOffset);
      return { index: idx, totalBlocks: tokens.length, type: tok.type, itemIndex, offset: tokTop !== null ? tokTop - wrapTop : 12, atTop: false };
    }

    function placeCaretInRenderedBlock(block) {
      const sel = block && window.getSelection();
      if (!sel) return;
      const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT, null, false);
      let textNode = null, node;
      while ((node = walker.nextNode())) {
        if (node.parentElement && node.parentElement.closest(CHROME_IGNORE)) continue;
        if (node.textContent && node.textContent.trim()) { textNode = node; break; }
      }
      const range = document.createRange();
      range.setStart(textNode || block, 0);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
    }

    function syncPositionToSource(anchor) {
      const textarea = document.getElementById('textarea');
      const md = textarea.value;
      if (isNativeChrome() && anchor) {
        const wrap = document.querySelector('.scroll-wrap');
        if (anchor.atTop) {
          textarea.setSelectionRange(0, 0);
          if (wrap) { wrap.scrollTo({ top: 0, behavior: 'auto' }); lastProgrammaticScrollTop = wrap.scrollTop; }
          try { textarea.focus({ preventScroll: true }); } catch (e) { textarea.focus(); }
          explicitTocTarget = null; updateSourceTocHighlight(); return;
        }
        const tokens = getTopSourceTokens(md);
        if (tokens.length === anchor.totalBlocks && anchor.index >= 0 && anchor.index < tokens.length && tokens[anchor.index].type === anchor.type) {
          const tok = tokens[anchor.index];
          const span = tok.type === 'list' && anchor.itemIndex >= 0 ? listItemSpans(md, tok)[anchor.itemIndex] : null;
          const charOffset = span ? span.startOffset : tok.startOffset, targetLine = span ? span.startLine : tok.startLine;
          textarea.setSelectionRange(charOffset, charOffset);
          const desiredOffset = Number.isFinite(anchor.offset) ? Math.max(-60, Math.min(anchor.offset, wrap ? Math.max(12, wrap.clientHeight - 48) : 12)) : 12;
          scrollTextareaToLine(targetLine, desiredOffset);
          try { textarea.focus({ preventScroll: true }); } catch (e) { textarea.focus(); }
          explicitTocTarget = null; updateSourceTocHighlight(); return;
        }
      }
      const headingId = getActiveTocTarget();
      const line = findHeadingLineInMarkdown(md, headingId);
      if (line >= 0) {
        const lines = md.split('\n');
        let pos = 0;
        for (let i = 0; i < line; i++) {
          pos += lines[i].length + 1;
        }
        textarea.setSelectionRange(pos, pos);
        scrollTextareaToLine(line);
      }
      try { textarea.focus({ preventScroll: true }); } catch (e) { textarea.focus(); }
      updateSourceTocHighlight();
    }
    syncPositionToSource.capture = captureRenderedAnchor;

    // Called after switching to rendered mode: scroll the rendered content to
    // the heading that was active in the TOC. The heading id is captured by the
    // caller BEFORE re-rendering, because renderMarkdown() -> buildToc() rebuilds
    // the TOC and clears the active class.
    function syncPositionToRendered(headingId, anchor) {
      const content = document.getElementById('content');
      if (isNativeChrome() && anchor) {
        const wrap = document.querySelector('.scroll-wrap');
        if (anchor.atTop) {
          if (wrap) { wrap.scrollTo({ top: 0, behavior: 'auto' }); lastProgrammaticScrollTop = wrap.scrollTop; }
          if (content && content.getAttribute('contenteditable') === 'true') {
            placeCaretAtSafeRenderedLanding(content);
            try { content.focus({ preventScroll: true }); } catch (e) { content.focus(); }
            if (wrap) { wrap.scrollTo({ top: 0, behavior: 'auto' }); lastProgrammaticScrollTop = wrap.scrollTop; }
          }
          explicitTocTarget = null; updateScrollSpy(); return;
        }
        const blocks = getTopRenderedBlocks(content);
        if (wrap && blocks.length === anchor.totalBlocks && anchor.index >= 0 && anchor.index < blocks.length && domBlockType(blocks[anchor.index]) === anchor.type) {
          let targetEl = blocks[anchor.index];
          if (anchor.type === 'list' && anchor.itemIndex >= 0) targetEl = directListItems(targetEl)[anchor.itemIndex] || targetEl;
          if (window.Folding) Folding.reveal(targetEl);
          const desiredOffset = Number.isFinite(anchor.offset) ? Math.max(-60, Math.min(anchor.offset, Math.max(20, wrap.clientHeight - 48))) : 20;
          const scrollToEl = () => {
            const top = targetEl.getBoundingClientRect().top - wrap.getBoundingClientRect().top + wrap.scrollTop - desiredOffset;
            wrap.scrollTo({ top: Math.max(0, top), behavior: 'auto' });
            lastProgrammaticScrollTop = wrap.scrollTop;
          };
          scrollToEl();
          if (content && content.getAttribute('contenteditable') === 'true') {
            placeCaretInRenderedBlock(targetEl);
            try { content.focus({ preventScroll: true }); } catch (e) { content.focus(); }
            scrollToEl();
          }
          explicitTocTarget = null; updateScrollSpy(); return;
        }
      }
      if (headingId === undefined) headingId = getActiveTocTarget();
      if (!headingId) {
        placeCaretAtSafeRenderedLanding(content);
        return;
      }
      scrollToTocTarget(headingId);
      // Place the caret at the target heading BEFORE focusing: focusing a
      // contenteditable reveals the caret and scrolls it into view, and with
      // no caret at the target the browser scrolls back to the document start
      // (observed in both WKWebView and Blink).
      placeCaretAtHeading(headingId);
      try { content.focus({ preventScroll: true }); } catch (e) { content.focus(); }
      // Focus can trigger an async reveal-caret scroll; run the final
      // positioning after it so the heading always ends up at the top.
      scrollToTocTarget(headingId);
      markExplicitTocTarget(headingId);
      ensureTocActiveVisible();
    }
    syncPositionToRendered.capture = captureSourceAnchor;

    // ── TOC active-state tracking & auto-reveal ──
    // In source mode the rendered headings don't exist, so the TOC highlight is
    // derived from the markdown itself: the most recent heading whose REAL
    // rendered position (measured from the highlight layer) is at/above the top
    // band of the viewport. In both modes the TOC sidebar auto-scrolls to keep
    // the active entry visible, but only when that entry has scrolled outside
    // the TOC's visible range.

    // The slug of the heading that defines "where the user is" in source mode:
    // the heading under the caret when the caret is inside the visible viewport
    // (so moving the caret tracks the outline), otherwise the last heading
    // whose measured top is within TOC_SPY_BAND of the viewport top. Both
    // cases use the highlight layer's real rendered geometry, never line math.
    function sourceActiveHeadingSlug() {
      const textarea = document.getElementById('textarea');
      const wrap = document.querySelector('.scroll-wrap');
      if (!textarea || !wrap) return null;
      const headings = collectMarkdownHeadingSlugs(textarea.value);
      if (headings.length === 0) return null;
      const lastHeadingAtOrAbove = (refLine) => {
        let active = null;
        for (const s of headings) {
          if (s.line > refLine) break;
          active = s.slug;
        }
        return active;
      };
      // Caret inside the visible viewport → follow the caret's heading.
      if (document.activeElement === textarea) {
        const pos = textarea.selectionStart;
        const cursorLine = (textarea.value.slice(0, pos).match(/\n/g) || []).length;
        const cursorTop = sourceLineTop(cursorLine);
        if (cursorTop !== null && cursorTop >= wrap.scrollTop && cursorTop <= wrap.scrollTop + wrap.clientHeight) {
          return lastHeadingAtOrAbove(cursorLine);
        }
      }
      // Otherwise the last heading at/above the top band of the viewport.
      const limit = wrap.scrollTop + TOC_SPY_BAND;
      let active = null;
      let low = 0, high = headings.length - 1;
      while (low <= high) {
        const middle = (low + high) >> 1;
        const top = sourceLineTop(headings[middle].line);
        if (top !== null && top <= limit) { active = headings[middle].slug; low = middle + 1; }
        else high = middle - 1;
      }
      return active;
    }

    // Scroll the TOC panel so the active entry is visible — only when it has
    // scrolled outside the TOC's visible range (up or down).
    function ensureTocActiveVisible() {
      const toc = document.getElementById('tocSidebar');
      if (!toc || toc.classList.contains('hidden')) return;
      const active = toc.querySelector('a.toc-active');
      if (!active) return;
      const tocTop = toc.getBoundingClientRect().top;
      const style = getComputedStyle(toc);
      const padTop = parseFloat(style.paddingTop) || 0;
      const padBottom = parseFloat(style.paddingBottom) || 0;
      const viewTop = tocTop + padTop;
      const viewBottom = tocTop + toc.clientHeight - padBottom;
      const actTop = active.getBoundingClientRect().top;
      const actBottom = active.getBoundingClientRect().bottom;
      if (actTop >= viewTop && actBottom <= viewBottom) return;
      if (actTop < viewTop) {
        toc.scrollTo({ top: Math.max(0, toc.scrollTop - (viewTop - actTop) - 4), behavior: 'smooth' });
      } else {
        toc.scrollTo({ top: toc.scrollTop + (actBottom - viewBottom) + 4, behavior: 'smooth' });
      }
    }

    function updateSourceTocHighlight() {
      if (!state.isSource) return;
      if (explicitTocTarget) return; // a click is in flight; don't clobber it
      const toc = document.getElementById('tocSidebar');
      if (!toc) return;
      const slug = sourceActiveHeadingSlug();
      let found = false;
      toc.querySelectorAll('a').forEach(a => {
        const on = slug !== null && a.getAttribute('data-target') === slug;
        a.classList.toggle('toc-active', on);
        if (on) found = true;
      });
      if (found) ensureTocActiveVisible();
      pushNativeOutlineState({ activeId: found ? slug : null });
    }

    // Fallback: derive the target heading directly from the current source
    // position, independent of TOC highlight state.
    function getSourceActiveHeading() {
      return sourceActiveHeadingSlug();
    }

    let sourceTocHighlightRaf = null;
    function scheduleSourceTocHighlight() {
      if (!state.isSource) return;
      if (sourceTocHighlightRaf) return;
      sourceTocHighlightRaf = requestAnimationFrame(() => {
        sourceTocHighlightRaf = null;
        updateSourceTocHighlight();
      });
    }

    function findRangeBetween(root, startOff, endOff) {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null, false);
      let current = 0;
      let sn = null, so = 0, en = null, eo = 0;
      let node;
      while (node = walker.nextNode()) {
        const len = node.textContent.length;
        if (!sn && current + len > startOff) { sn = node; so = Math.min(startOff - current, len); }
        if (current + len >= endOff) { en = node; eo = Math.min(endOff - current, len); break; }
        current += len;
      }
      if (!sn) return null;
      const range = document.createRange();
      range.setStart(sn, so);
      range.setEnd(en || sn, en ? eo : so);
      return range;
    }


    if (window.__nativeOutlineAvailable) tryActivateNativeOutline(window.__nativeOutlineWidth);

    return {
      syncTocToggle, isTocAutoHideWidth, shouldAutoShowToc, updateTocAwarePageLayout, setTocVisible, cancelViewportAnchor,
      applyTocVisibility, handleTocResize, buildToc, setupScrollSpy, updateScrollSpy, scheduleScrollSpy, 
      scheduleTocSync, toggleToc, slugifyHeading, applyHeadingAnchors, scrollToHash, getActiveTocTarget, 
      setTocActive, markExplicitTocTarget, placeCaretAtHeading, collectMarkdownHeadingSlugs, 
      findHeadingLineInMarkdown, sourceLineTop, scrollTextareaToLine, scrollToTocTarget, syncPositionToSource, 
      syncPositionToRendered, sourceActiveHeadingSlug, ensureTocActiveVisible, updateSourceTocHighlight, 
      getSourceActiveHeading, scheduleSourceTocHighlight, findRangeBetween,
    };
  }
};
