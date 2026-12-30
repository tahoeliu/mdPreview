// 文档渲染调度、DOM装饰与光标落点：由入口显式注入依赖。
window.MarkdownRendering = {
  create(deps) {
    const {
      document, window, Node, clearTimeout, t, renderFrontmatter,
      applyHeadingAnchors, highlightRenderedCodeBlocks,
      balanceTableColumns, buildToc, hasRenderableMermaid, renderMermaidDiagrams, state,
    } = deps;
    function appendParsedMarkdown(markdown, container, options = {}) {
      const keepExisting = !!options.keepExisting;
      let frontmatter = '';
      let body = markdown || '';
      const fmMatch = deps.MarkdownPipeline.frontmatter(body);
      if (fmMatch) {
        frontmatter = fmMatch[0].trimStart().replace(/\r?\n$/, '');
        body = body.substring(fmMatch[0].length);
      }

      const fragment = document.createDocumentFragment();

      if (frontmatter) {
        const fmDiv = document.createElement('div');
        fmDiv.className = 'frontmatter';
        fmDiv.setAttribute('contenteditable', 'false');
        fmDiv.setAttribute('data-frontmatter', 'true');
        fmDiv.setAttribute('data-raw', frontmatter);
        // Front matter is plain text: show the real lines in a plain-text editing area, so what you edit is what is saved.
        fmDiv.innerHTML = '<button class="frontmatter-toggle">' + t('Collapse', '折叠') + '</button>';
        const fmBody = document.createElement('pre');
        fmBody.className = 'frontmatter-body'; fmBody.setAttribute('contenteditable', 'plaintext-only'); fmBody.setAttribute('spellcheck', 'false');
        fmBody.textContent = frontmatter;
        fmDiv.appendChild(fmBody);
        fragment.appendChild(fmDiv);
      }

      const bodyDiv = document.createElement('div');
      const html = deps.RenderPerformance.sync('parse',()=>deps.MarkdownPipeline.parse(body));
      deps.RenderPerformance.sync('dom',()=>{bodyDiv.innerHTML = html;});
      while (bodyDiv.firstChild) fragment.appendChild(bodyDiv.firstChild);

      const work = document.createElement('div');
      work.appendChild(fragment);

      if (!keepExisting) container.innerHTML = '';
      while (work.firstChild) container.appendChild(work.firstChild);
    }

    function finalizeRenderedMarkdown(container, content, options = {}) {
      applyHeadingAnchors(container, options.usedAnchors);
      rewriteRelativeImages(container);
      const tables = container.querySelectorAll('table:not(.table-wrap table)');
      for (const table of tables) {
        if (table.parentElement && table.parentElement.classList.contains('table-wrap')) continue;
        const wrap = document.createElement('div');
        wrap.className = 'table-wrap';
        table.parentNode.insertBefore(wrap, table);
        wrap.appendChild(table);
      }
      deps.RenderPerformance.sync('highlight',()=>highlightRenderedCodeBlocks(container));
      protectComplexBlocks(container);
      balanceTableColumns(container);
      // A piece of a progressively rendered document is finished later, as a whole.
      if (options.piece) return;
      ensureBlockCaretLandingZones(container, content);
      state.lastRenderedHash = content;
    }

    function postProcessPastedContent(root) {
      const generation = state.renderJobId;
      // Update derived presentation without rebuilding the root/caret spacers:
      // the existing selection and browser undo history must remain intact.
      highlightRenderedCodeBlocks(root);
      applyHeadingAnchors(root);
      buildToc(root);
      const math = [...root.querySelectorAll('.math-inline:not([data-rendered]),.math-block:not([data-rendered])')];
      const diagrams = [...root.querySelectorAll('code.language-mermaid')];
      void (async () => {
        for (const node of math) {
          if (generation !== state.renderJobId || state.closing || !root.contains(node)) return;
          await deps.MathRenderer.renderMath(node);
        }
        for (const node of diagrams) {
          if (generation !== state.renderJobId || state.closing || !root.contains(node)) return;
          await renderMermaidDiagrams(node);
        }
      })().catch(() => {
        if (generation === state.renderJobId && !state.closing) deps.showStatus(t('Preview could not finish loading. Switch to Source to continue.', '预览未能完整加载，请切换至源码继续。'), true);
      });
    }

    function ensureBlockCaretLandingZones(container, source) {
      container.querySelectorAll('.render-caret-spacer').forEach((node) => node.remove());
      const blockSelector = '.table-wrap, table, pre, blockquote, ul, ol, .mermaid-diagram, .math-block, .frontmatter';
      const blocks = Array.from(container.querySelectorAll(blockSelector));
      for (const block of blocks) {
        if (!block.parentNode || block.closest('.table-wrap table')) continue;
        // A list nested in a list item already has the item's own text to land the caret on; a spacer there only adds a blank line.
        if (block.matches('ul, ol') && block.parentNode.closest && block.parentNode.closest('li')) continue;
        let next = block.nextSibling;
        while (next && next.nodeType === Node.TEXT_NODE && !next.textContent.trim()) next = next.nextSibling;
        const hasEditableLanding = next && next.nodeType === Node.ELEMENT_NODE && !next.matches(blockSelector);
        if (hasEditableLanding) continue;
        block.parentNode.insertBefore(createRenderCaretSpacer(), block.nextSibling);
      }
      if (/\n\s*$/.test(String(source || ''))) {
        const last = container.lastElementChild;
        if (!last || !last.classList.contains('render-caret-spacer')) container.appendChild(createRenderCaretSpacer());
      }
    }

    function createRenderCaretSpacer() {
      const p = document.createElement('p');
      p.className = 'render-caret-spacer';
      p.setAttribute('data-render-only', 'true');
      p.innerHTML = '<br>';
      return p;
    }

    function placeCaretInRenderSpacer(spacer) {
      if (!spacer) return false;
      const sel = window.getSelection();
      if (!sel) return false;
      const range = document.createRange();
      range.selectNodeContents(spacer);
      range.collapse(false);
      sel.removeAllRanges();
      sel.addRange(range);
      const content = document.getElementById('content');
      try { content.focus({ preventScroll: true }); } catch (e) { content.focus(); }
      return true;
    }

    function placeCaretAtSafeRenderedLanding(content) {
      const spacers = content ? content.querySelectorAll('.render-caret-spacer') : [];
      if (spacers && spacers.length && placeCaretInRenderSpacer(spacers[spacers.length - 1])) return true;
      const sel = window.getSelection();
      if (!sel || !content) return false;
      const range = document.createRange();
      range.selectNodeContents(content);
      range.collapse(false);
      sel.removeAllRanges();
      sel.addRange(range);
      try { content.focus({ preventScroll: true }); } catch (e) { content.focus(); }
      return true;
    }

    function documentLanguage(text) {
      const front = deps.MarkdownPipeline.frontmatter(text);
      const declared = front && front[1].match(/^lang:\s*["']?([a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*)["']?\s*$/m);
      return declared ? declared[1] : ((String(text).match(/[㐀-鿿]/g) || []).length / Math.max(1,text.length) > 0.1 ? 'zh-CN' : 'en');
    }

    // ── Progressive rendering of long documents ──
    // The first screenful is parsed and shown at once; the rest is parsed in slices between
    // frames and appended below. Pieces always start at a top-level heading, so a list, quote
    // or code block is never cut in half. Constructs that can cross those cuts
    // (such as raw HTML blocks or document-wide references) are parsed in one go.
    const PROGRESSIVE_MIN_CHARS = 120000, FIRST_PIECE_CHARS = 14000, NEXT_PIECE_CHARS = 90000;
    function planProgressive(text) {
      if (text.length < PROGRESSIVE_MIN_CHARS) return null;
      const cuts = [0];
      let fence = '', previousBlank = true, last = 0, target = FIRST_PIECE_CHARS;
      const frontmatter = deps.MarkdownPipeline.frontmatter(text);
      let position = frontmatter ? frontmatter[0].length : 0;
      while (position < text.length) {
        let end = text.indexOf('\n', position);
        if (end < 0) end = text.length;
        const line = text.slice(position, end);
        const marker = /^ {0,3}(`{3,}|~{3,})/.exec(line);
        if (marker) {
          const rest = line.slice(marker[0].length);
          if (!fence && (marker[1][0] === '~' || !rest.includes('`'))) fence = marker[1];
          else if (fence && marker[1][0] === fence[0] && marker[1].length >= fence.length && !rest.trim()) fence = '';
        } else if (!fence) {
          // A reference label can span lines, so its closing marker is enough
          // to rule out a cut even when its opening bracket was on a prior line.
          if (/\]:|\$\$|\\\[|^[ \t]*</.test(line)) return null;
          if (previousBlank && position - last >= target && /^#{1,6}(?:[ \t\r]|$)/.test(line)) {
            cuts.push(position); last = position; target = NEXT_PIECE_CHARS;
          }
        }
        previousBlank = !line.trim();
        position = end + 1;
      }
      if (cuts.length < 2) return null;
      cuts.push(text.length);
      return cuts.slice(0, -1).map((start, index) => text.slice(start, cuts[index + 1]));
    }

    let renderProgressNode = null, tailPromise = null;
    function showRenderProgress(fraction) {
      if (!renderProgressNode) {
        renderProgressNode = document.createElement('div');
        renderProgressNode.className = 'render-progress';
        renderProgressNode.setAttribute('role', 'status');
        renderProgressNode.setAttribute('data-render-only', 'true');
        renderProgressNode.innerHTML = '<span class="render-progress-ring"></span><span class="render-progress-text"></span>';
        document.body.appendChild(renderProgressNode);
      }
      renderProgressNode.lastChild.textContent = t('Loading the rest…', '正在载入后续内容…') + ' ' + Math.min(99, Math.round(fraction * 100)) + '%';
    }
    function hideRenderProgress() {
      if (renderProgressNode) { renderProgressNode.remove(); renderProgressNode = null; }
    }
    function nextSlice() {
      // Let the browser paint between slices; a timer fallback keeps going when frames are paused (hidden window).
      return new Promise((resolve) => {
        let settled = false;
        const go = () => { if (!settled) { settled = true; resolve(); } };
        if (window.requestAnimationFrame) window.requestAnimationFrame(() => setTimeout(go, 0));
        setTimeout(go, 60);
      });
    }
    window.__mdRenderComplete = () => tailPromise || Promise.resolve();

    async function finishRender(container, content, jobId) {
      if (hasRenderableMermaid(container)) {
        await deps.LazyRender.observe(container.querySelectorAll('code.language-mermaid'),node=>deps.RenderPerformance.async('mermaid',()=>renderMermaidDiagrams(node)));
        if (jobId !== state.renderJobId || state.closing) return;
        protectComplexBlocks(container);
        balanceTableColumns(container);
      }
    }

    async function renderProgressive(content, container, pieces, jobId) {
      const used = new Map();
      const endRender = deps.RenderPerformance.start('render-first-screen');
      window.__mdPartialRender = true;
      container.setAttribute('data-partial', 'true');
      deps.RenderPerformance.sync('parse-dom',()=>appendParsedMarkdown(pieces[0], container, { keepExisting: false }));
      finalizeRenderedMarkdown(container, content, { piece: true, usedAnchors: used });
      buildToc(container);
      await deps.MathRenderer.renderMath(container, { eager: false });
      endRender();
      if (jobId !== state.renderJobId || state.closing) return;
      showRenderProgress(pieces[0].length / content.length);
      let done = pieces[0].length;
      tailPromise = (async () => {
        for (let index = 1; index < pieces.length; index++) {
          await nextSlice();
          if (jobId !== state.renderJobId || state.closing) return;
          const work = document.createElement('div');
          appendParsedMarkdown(pieces[index], work, { keepExisting: false });
          finalizeRenderedMarkdown(work, content, { piece: true, usedAnchors: used });
          await deps.MathRenderer.renderMath(work, { eager: false });
          if (jobId !== state.renderJobId || state.closing) return;
          while (work.firstChild) container.appendChild(work.firstChild);
          done += pieces[index].length;
          showRenderProgress(done / content.length);
        }
        await nextSlice();
        if (jobId !== state.renderJobId || state.closing) return;
        deps.RenderPerformance.sync('toc',()=>buildToc(container));
        ensureBlockCaretLandingZones(container, content);
        deps.RenderPerformance.sync('reading',()=>deps.ReadingFeatures.decorate(container,content));
        await finishRender(container, content, jobId);
        if (jobId !== state.renderJobId || state.closing) return;
        state.lastRenderedHash = content;
        container.removeAttribute('data-partial');
        window.__mdPartialRender = false;
        hideRenderProgress();
      })();
      // Observe the rejection even when nothing awaits output, while keeping
      // the original promise rejected for callers that need a complete preview.
      tailPromise.catch(() => {
        if (jobId !== state.renderJobId || state.closing) return;
        state.lastRenderedHash = null;
        hideRenderProgress();
        deps.showStatus(t('Preview could not finish loading. Switch to Source to continue.', '预览未能完整加载，请切换至源码继续。'), true);
      });
    }

    async function renderMarkdown(content, container, options = {}) {
      if (container && container.id === 'content' && deps.ReadingFeatures && deps.ReadingFeatures.resetHistory) {
        deps.ReadingFeatures.resetHistory();
      }
      document.documentElement.lang = documentLanguage(content);
      const jobId = ++state.renderJobId;
      clearTimeout(state.deferredRenderTimer);
      window.__mdPartialRender = false;
      container.removeAttribute('data-partial');
      hideRenderProgress();
      tailPromise = null;
      // A complete token stream is required for fences, references and footnotes.
      // No delayed full-document replacement is allowed to overwrite user input.
      deps.LazyRender.reset();
      const plan = options.progressive ? planProgressive(content) : null;
      if (plan) return renderProgressive(content, container, plan, jobId);
      const endRender = deps.RenderPerformance.start('render');
      deps.RenderPerformance.sync('parse-dom',()=>appendParsedMarkdown(content, container, { keepExisting: false }));
      deps.RenderPerformance.sync('finalize',()=>finalizeRenderedMarkdown(container, content));
      deps.RenderPerformance.sync('toc',()=>buildToc(container));
      deps.RenderPerformance.sync('reading',()=>deps.ReadingFeatures.decorate(container,content));
      await deps.MathRenderer.renderMath(container,{eager:false});
      endRender();
      if (jobId !== state.renderJobId || state.closing) return;
      await finishRender(container, content, jobId);
    }

    function toggleFrontmatter(btn) {
      const box = btn.closest('.frontmatter');
      if (!box) return;
      const collapsed = box.classList.toggle('collapsed');
      btn.textContent = collapsed ? t('Expand', '展开') : t('Collapse', '折叠');
    }

    function rewriteRelativeImages(container) {
      const hasDocBase = state.filePath && state.filePath !== 'Untitled.md';
      const base = hasDocBase ? state.filePath.split('/').slice(0, -1).map(encodeURIComponent).join('/') : '';
      container.querySelectorAll('img[src]').forEach((img) => {
        const src = img.getAttribute('src') || '';
        if (!src || /^(https?:|file:|data:|\/\/)/i.test(src)) return;
        if (src.startsWith('/')) {
          const encoded = src.split('/').map((seg) => {
            try { return encodeURIComponent(decodeURIComponent(seg)); }
            catch (e) { return encodeURIComponent(seg); }
          }).join('/');
          img.src = 'file://' + encoded;
          img.setAttribute('data-original-src', src);
          return;
        }
        if (!hasDocBase) return;
        img.src = 'file://' + base + '/' + src.replace(/^\.\//, '');
        img.setAttribute('data-original-src', src);
      });
    }


    function protectComplexBlocks(container) {
      container.querySelectorAll('.frontmatter, .mermaid-diagram').forEach((node) => {
        node.setAttribute('contenteditable', 'false');
      });
      container.querySelectorAll('div, section, article').forEach((node) => {
        if (node.querySelector('.frontmatter, .mermaid-diagram')) return;
        const hasMarkdownClass = node.classList.contains('frontmatter') || node.classList.contains('mermaid-diagram');
        if (hasMarkdownClass) node.setAttribute('contenteditable', 'false');
      });
    }


    return {
      appendParsedMarkdown, finalizeRenderedMarkdown, ensureBlockCaretLandingZones, createRenderCaretSpacer, 
      placeCaretInRenderSpacer, placeCaretAtSafeRenderedLanding, documentLanguage, renderMarkdown, 
      toggleFrontmatter, rewriteRelativeImages, protectComplexBlocks, postProcessPastedContent,
    };
  }
};
