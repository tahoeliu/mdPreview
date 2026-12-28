// 文档查找与匹配定位：由入口显式注入依赖。
window.DocumentFind = {
  literalPattern(query) {
    return new RegExp(query.replace(/[.*+?^$[{}()|\]\\]/g, '\\$&'), 'giu');
  },
  create(deps) {
    const {
      document, window, scrollTextareaToLine, findRangeBetween, state,
    } = deps;
    let findState = { matches: [], currentIdx: -1 };
    let highlights = [];

    function isNativeFindActive() {
      return document.documentElement.dataset.nativeFind === 'true';
    }

    function isNativeFindFocused() {
      return isNativeFindActive() && !!(window.NativeFind && typeof window.NativeFind.isFocused === 'function' && window.NativeFind.isFocused());
    }

    function openFindBar() {
      const bar = document.getElementById('findBar');
      const input = document.getElementById('findInput');
      // ⌘F again (or Edit ▸ Find) while the box is active closes it, like ⎋ does.
      if (bar.classList.contains('visible') && (document.activeElement === input || isNativeFindFocused())) { closeFindBar(); return; }
      bar.classList.add('visible');
      document.body.classList.add('has-find-bar');
      if (!isNativeFindActive()) input.focus();
      const sel = window.getSelection().toString();
      if (sel) { input.value = sel; doFind(); }
      else { if (!isNativeFindActive()) input.select(); doFind(); }
    }

    function closeFindBar() {
      const bar = document.getElementById('findBar');
      bar.classList.remove('visible');
      document.body.classList.remove('has-find-bar');
      clearFindHighlights();
      document.getElementById('findCount').textContent = '';
      findState = { matches: [], currentIdx: -1 };
      updateFindButtons();
      if (state.isSource) document.getElementById('textarea').focus();
      else document.getElementById('content').focus();
    }

    document.getElementById('findBar').addEventListener('keydown', e => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeFindBar(); }
    });

    function getSearchableText() {
      if (state.isSource) return document.getElementById('textarea');
      return document.getElementById('content');
    }

    function doFind() {
      const query = document.getElementById('findInput').value;
      if (!query) {
        clearFindHighlights();
        document.getElementById('findCount').textContent = '';
        findState = { matches: [], currentIdx: -1 };
        updateFindButtons();
        return;
      }

      if (state.isSource) {
        findInTextarea(query);
      } else {
        findInContentEditable(query);
      }
    }

    function collectMatches(text, query) {
      findState.text = text;
      findState.query = query;
      findState.isSource = state.isSource;
      return findState.matches = Array.from(text.matchAll(DocumentFind.literalPattern(query)),
        match => ({ start: match.index, end: match.index + match[0].length }));
    }

    function findInTextarea(query) {
      const textarea = document.getElementById('textarea');
      const matches = collectMatches(textarea.value, query);

      const countEl = document.getElementById('findCount');
      if (matches.length === 0) {
        countEl.textContent = '0/0';
        findState.currentIdx = -1;
      } else {
        const cursor = textarea.selectionStart;
        let idx = 0;
        for (let i = 0; i < matches.length; i++) {
          if (matches[i].start >= cursor) { idx = i; break; }
          idx = i;
        }
        findState.currentIdx = idx;
        countEl.textContent = (idx + 1) + '/' + matches.length;
        scrollToTextareaMatch(idx, true);
      }
      updateFindButtons();
    }

    function scrollToTextareaMatch(idx, keepFocus) {
      const textarea = document.getElementById('textarea');
      const { start, end } = findState.matches[idx];
      const lines = textarea.value.substring(0, start).split('\n').length; // 1-based
      // Scroll first (leaving ~100px of context above), then select and focus:
      // focusing reveals the caret, and a pre-scrolled caret doesn't fight it.
      scrollTextareaToLine(lines - 1, 100);
      textarea.setSelectionRange(start, end);
      // While the person is still typing the query (or native AppKit find holds focus),
      // focus must stay in the Find box, or the rest of the query would be typed into the document.
      if (keepFocus || isNativeFindActive()) return;
      try { textarea.focus({ preventScroll: true }); } catch (e) { textarea.focus(); }
    }

    function clearFindHighlights() {
      for (const mark of highlights) {
        const parent = mark.parentNode;
        if (!parent) continue;
        mark.replaceWith(...mark.childNodes);
        parent.normalize();
      }
      highlights = [];
    }

    function findInContentEditable(query) {
      clearFindHighlights();
      const content = document.getElementById('content');
      const matches = collectMatches(content.textContent || '', query);

      const countEl = document.getElementById('findCount');
      if (matches.length === 0) {
        countEl.textContent = '0/0';
        findState.currentIdx = -1;
      } else {
        findState.currentIdx = 0;
        countEl.textContent = '1/' + matches.length;
        highlightCurrentMatch();
      }
      updateFindButtons();
    }

    function highlightCurrentMatch() {
      clearFindHighlights();
      const content = document.getElementById('content');
      if (findState.currentIdx < 0 || findState.currentIdx >= findState.matches.length) return;
      const { start, end } = findState.matches[findState.currentIdx];
      const range = findRangeBetween(content, start, end);
      if (!range) return;
      const nodes = [];
      const root = range.commonAncestorContainer;
      if (root.nodeType === window.Node.TEXT_NODE) {
        nodes.push(root);
      } else {
        const walker = document.createTreeWalker(root, window.NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          if (range.intersectsNode(node)) nodes.push(node);
        }
      }
      const segments = nodes.map(node => ({
        node,
        from: node === range.startContainer ? range.startOffset : 0,
        to: node === range.endContainer ? range.endOffset : node.length,
      })).filter(({ from, to }) => to > from);
      for (const { node, from, to } of segments) {
        const part = document.createRange();
        part.setStart(node, from);
        part.setEnd(node, to);
        const mark = document.createElement('mark');
        mark.className = 'find-highlight current';
        part.surroundContents(mark);
        highlights.push(mark);
        if (window.Folding) window.Folding.reveal(mark);
      }
      const firstMark = highlights[0];
      if (!firstMark) return;
      const rect = firstMark.getBoundingClientRect();
      const wrap = document.querySelector('.scroll-wrap');
      const wrapRect = wrap.getBoundingClientRect();
      if (rect.top < wrapRect.top + 60 || rect.bottom > wrapRect.bottom) {
        wrap.scrollTo({ top: wrap.scrollTop + rect.top - wrapRect.top - 80, behavior: 'auto' });
      }
    }

    function navigate(step) {
      if (!document.getElementById('findBar').classList.contains('visible')) return;
      const searchable = getSearchableText();
      const text = state.isSource ? searchable.value : searchable.textContent;
      if (findState.isSource !== state.isSource || findState.text !== text) {
        doFind();
        return;
      }
      if (findState.matches.length === 0) return;
      findState.currentIdx = (findState.currentIdx + step + findState.matches.length) % findState.matches.length;
      if (state.isSource) {
        const keepFocus = isNativeFindActive() || !!(document.activeElement && document.activeElement.closest('#findBar'));
        scrollToTextareaMatch(findState.currentIdx, keepFocus);
      } else {
        highlightCurrentMatch();
      }
      document.getElementById('findCount').textContent = (findState.currentIdx + 1) + '/' + findState.matches.length;
      updateFindButtons();
    }

    function findNext() { navigate(1); }
    function findPrev() { navigate(-1); }

    function updateFindButtons() {
      const has = findState.matches.length > 0;
      document.getElementById('findNext').disabled = !has;
      document.getElementById('findPrev').disabled = !has;
    }


    updateFindButtons();
    return {
      openFindBar, closeFindBar, getSearchableText, doFind, findInTextarea, scrollToTextareaMatch, 
      clearFindHighlights, findInContentEditable, highlightCurrentMatch, findNext, findPrev, updateFindButtons,
    };
  }
};
