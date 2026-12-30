/* 预览模式的顶部格式工具条：光标落在正文里就是编辑状态，工具条出现；Esc、「完成」或点正文以外就回到阅读。
   像 Word 一样加粗、改标题、做列表、插入并编辑表格，无需认识 Markdown 语法。
   只调用浏览器原生编辑命令与少量 DOM 操作，修改经现有 input 管线写回 Markdown。 */
window.FormatToolbar = (() => {
  const BLOCKED = 'pre, .math-block, .math-inline, .mermaid-diagram, .frontmatter, .footnotes, .markdown-alert';
  function safeHref(value) {
    const text = String(value || '').trim();
    if (!text) return '';
    if (/^(https?:|mailto:|#|\.{0,2}\/)/i.test(text)) return text;
    if (/^[a-z][a-z0-9+.-]*:/i.test(text)) return '';            // 其他协议一律拒绝
    return /^[\w.-]+\.[a-z]{2,}(\/|$)/i.test(text) ? 'https://' + text : text;
  }
  function create(deps = {}) {
    const content = deps.content || document.getElementById('content');
    const t = deps.t || ((en, zh) => (window.I18n && I18n.t ? I18n.t(en, zh) : en));
    const storage = deps.setPinned || (() => {});
    if (!content) return null;
    const bar = document.createElement('div');
    bar.className = 'edit-bar'; bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', t('Format', '格式')); bar.hidden = true;
    document.body.append(bar);
    let pinned = false, editing = false, lastRange = null;
    let pendingLink = null, linkPopover = null, linkOutsideHandler = null, linkOutsideTimer = 0;

    function currentElement() {
      const node = getSelection().anchorNode;
      return node && (node.nodeType === 1 ? node : node.parentElement);
    }
    function inside(tag) { const el = currentElement(); return el && el.closest && content.contains(el) ? el.closest(tag) : null; }
    const previewLoading = () => content.hasAttribute('data-partial');
    function blocked() { const el = currentElement(); return previewLoading() || !!(el && el.closest && el.closest(BLOCKED)); }
    function changed() { content.dispatchEvent(new Event('input', { bubbles: true })); }
    function run(command, value) { if (blocked()) return; content.focus(); document.execCommand(command, false, value); }
    function toggleBlock(tag) { run('formatBlock', inside(tag) ? 'p' : tag); }
    function toggleCode() {
      if (blocked()) return;
      const existing = inside('code');
      if (existing && !existing.closest('pre')) { existing.replaceWith(document.createTextNode(existing.textContent)); changed(); return; }
      const text = getSelection().toString();
      if (text) run('insertHTML', '<code>' + text.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c])) + '</code>');
    }
    function closeDomLinkPopover() {
      clearTimeout(linkOutsideTimer); linkOutsideTimer = 0;
      if (linkOutsideHandler) { document.removeEventListener('mousedown', linkOutsideHandler, true); linkOutsideHandler = null; }
      if (linkPopover) { linkPopover.remove(); linkPopover = null; }
    }
    function restorePendingLink(focus = true) {
      if (!pendingLink || !pendingLink.range) return;
      const selection = getSelection();
      selection.removeAllRanges();
      selection.addRange(pendingLink.range);
      if (focus) content.focus();
    }
    function applyPendingLink(rawHref) {
      if (!pendingLink) return false;
      const { existing } = pendingLink;
      restorePendingLink(true);
      pendingLink = null;
      closeDomLinkPopover();
      const href = safeHref(rawHref);
      if (href) run('createLink', href);
      else if (existing || !String(rawHref || '').trim()) run('unlink');
      refresh();
      return true;
    }
    function removePendingLink() {
      if (!pendingLink) return false;
      restorePendingLink(true);
      pendingLink = null;
      closeDomLinkPopover();
      run('unlink');
      refresh();
      return true;
    }
    function cancelPendingLink(restoreFocus = true) {
      if (!pendingLink) { closeDomLinkPopover(); return false; }
      if (restoreFocus) restorePendingLink(true);
      pendingLink = null;
      closeDomLinkPopover();
      refresh();
      return true;
    }
    function positionDomLinkPopover() {
      if (!linkPopover) return;
      const width = linkPopover.offsetWidth || 340;
      const anchor = bar.querySelector('button[data-kind="link"]');
      const barRect = bar.getBoundingClientRect();
      let centerX = window.innerWidth / 2;
      if (anchor) {
        const anchorRect = anchor.getBoundingClientRect();
        if (anchorRect.width > 0) centerX = anchorRect.left + anchorRect.width / 2;
      }
      const left = Math.max(8, Math.min(centerX - width / 2, window.innerWidth - width - 8));
      const top = Math.max(8, barRect.bottom + 8);
      linkPopover.style.left = Math.round(left) + 'px';
      linkPopover.style.top = Math.round(top) + 'px';
    }
    function linkEditor() {
      if (linkPopover) { cancelPendingLink(true); return; }
      const selection = getSelection(), range = selection.rangeCount ? selection.getRangeAt(0).cloneRange() : null;
      if (!range || blocked()) return;
      const existing = inside('a');
      const href = existing ? existing.getAttribute('href') || '' : '';
      closeMenu();
      pendingLink = { range, existing };
      if (document.documentElement.dataset.nativeFormat === 'true' && window.NativeFormat && typeof NativeFormat.openLinkPopover === 'function') {
        NativeFormat.openLinkPopover({ href, existing: !!existing });
        return;
      }
      const popover = document.createElement('div');
      popover.className = 'edit-link-popover';
      popover.setAttribute('role', 'dialog');
      popover.setAttribute('aria-label', t('Insert link', '插入链接'));
      const leading = document.createElement('span');
      leading.className = 'edit-link-icon';
      leading.setAttribute('aria-hidden', 'true');
      leading.innerHTML = icon('link');
      const input = document.createElement('input');
      input.type = 'text';
      input.placeholder = t('Paste or enter a link', '粘贴或输入链接');
      input.value = href;
      input.setAttribute('aria-label', input.placeholder);
      const apply = document.createElement('button');
      apply.type = 'button';
      apply.className = 'edit-link-apply';
      apply.textContent = t('Apply', '应用');
      const syncApplyDisabled = () => { apply.disabled = !existing && !input.value.trim(); };
      syncApplyDisabled();
      popover.append(leading, input, apply);
      if (existing) {
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'edit-link-remove';
        remove.textContent = t('Remove', '移除');
        remove.addEventListener('mousedown', e => e.preventDefault());
        remove.addEventListener('click', () => { removePendingLink(); });
        popover.append(remove);
      }
      document.body.append(popover);
      linkPopover = popover;
      positionDomLinkPopover();
      input.focus();
      input.select();
      input.addEventListener('input', syncApplyDisabled);
      apply.addEventListener('mousedown', e => e.preventDefault());
      apply.addEventListener('click', () => { if (!apply.disabled) applyPendingLink(input.value); });
      input.addEventListener('keydown', e => {
        e.stopPropagation();
        if (e.key === 'Escape') { e.preventDefault(); cancelPendingLink(true); }
        else if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); if (!apply.disabled) applyPendingLink(input.value); }
      });
      linkOutsideTimer = setTimeout(() => {
        if (!linkPopover) return;
        linkOutsideHandler = e => {
          if (!linkPopover || linkPopover.contains(e.target)) return;
          const linkBtn = bar.querySelector('button[data-kind="link"]');
          if (linkBtn && linkBtn.contains(e.target)) return;
          cancelPendingLink(false);
        };
        document.addEventListener('mousedown', linkOutsideHandler, true);
      }, 0);
    }
    // ----- 表格 -----（一律经 insertHTML 写入，这样 ⌘Z / ⇧⌘Z 能撤销和重做）
    function topBlock() { let el = currentElement(); while (el && el.parentElement !== content) el = el.parentElement; return el; }
    function placeCaret(el) { const r = document.createRange(); r.selectNodeContents(el); r.collapse(true); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
    function insertHTML(html) { content.focus(); document.execCommand('insertHTML', false, html); }
    // Where a new block goes: at the end of the current text block (the engines then split it cleanly), or right after other blocks.
    function placeInsertionPoint(block) {
      const r = document.createRange();
      if (/^(P|H[1-6])$/.test(block.tagName)) { r.selectNodeContents(block); r.collapse(false); } else { r.setStartAfter(block); r.collapse(true); }
      const s = getSelection(); s.removeAllRanges(); s.addRange(r);
    }
    function insertTable(rows = 3, cols = 3) {
      const block = topBlock(); if (!block || blocked()) return;
      rows = Math.max(1, Math.min(rows, 30)); cols = Math.max(1, Math.min(cols, 12));
      const head = Array.from({ length: cols }, (_, i) => '<th>' + t('Column', '列') + ' ' + (i + 1) + '</th>').join('');
      const row = '<tr>' + '<td><br></td>'.repeat(cols) + '</tr>';
      placeInsertionPoint(block);
      const count = [...content.querySelectorAll('table')].filter(x => x === block || x.compareDocumentPosition(block) & Node.DOCUMENT_POSITION_FOLLOWING).length;
      insertHTML('<table><thead><tr>' + head + '</tr></thead>' + (rows > 1 ? '<tbody>' + row.repeat(rows - 1) + '</tbody>' : '') + '</table>' + (block.nextElementSibling ? '' : '<p><br></p>'));
      const fresh = content.querySelectorAll('table')[count];
      if (fresh) placeCaret(fresh.querySelector('tbody td') || fresh.querySelector('th'));
      changed();
    }
    function cellInfo() { const cell = inside('td, th'); return cell ? { cell, row: cell.parentElement, table: cell.closest('table'), index: cell.cellIndex, rowIndex: cell.parentElement.rowIndex } : null; }
    // 复制整张表、改完后整体替换：浏览器把它记成一步可撤销的编辑
    function rewrite(info, mutate, rowIndex, colIndex) {
      if (previewLoading()) return;
      const tableIndex = [...content.querySelectorAll('table')].indexOf(info.table);
      const copy = info.table.cloneNode(true); mutate(copy);
      const r = document.createRange(); r.selectNode(info.table);
      const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      insertHTML(copy.rows.length ? copy.outerHTML : '<p><br></p>');
      const fresh = content.querySelectorAll('table')[tableIndex];
      if (fresh && rowIndex != null) { const row = fresh.rows[Math.min(rowIndex, fresh.rows.length - 1)]; if (row) placeCaret(row.cells[Math.min(colIndex, row.cells.length - 1)]); }
      changed();
    }
    function blankCell(head) { const cell = document.createElement(head ? 'th' : 'td'); if (head) cell.textContent = t('Column', '列'); else cell.innerHTML = '<br>'; return cell; }
    function addRow() {
      const info = cellInfo(); if (!info) return;
      const inHead = info.row.parentElement.tagName === 'THEAD';
      rewrite(info, copy => {
        const fresh = document.createElement('tr');
        for (let i = 0; i < info.row.cells.length; i++) fresh.append(blankCell(false));
        if (inHead) (copy.tBodies[0] || copy.createTBody()).prepend(fresh); else copy.rows[info.rowIndex].after(fresh);
      }, info.rowIndex + 1, info.index);
    }
    function removeRow() {
      const info = cellInfo(); if (!info || info.row.parentElement.tagName === 'THEAD') return;
      rewrite(info, copy => copy.rows[info.rowIndex].remove(), info.rowIndex, info.index);
    }
    function addColumn() {
      const info = cellInfo(); if (!info) return;
      rewrite(info, copy => { for (const row of copy.rows) row.cells[info.index].after(blankCell(row.parentElement.tagName === 'THEAD')); }, info.rowIndex, info.index + 1);
    }
    function removeColumn() {
      const info = cellInfo(); if (!info || info.row.cells.length < 2) return;
      rewrite(info, copy => { for (const row of copy.rows) row.cells[info.index]?.remove(); }, info.rowIndex, info.index);
    }
    function removeTable() {
      const info = cellInfo(); if (!info) return;
      rewrite(info, copy => copy.replaceChildren());
    }

    // ----- 在光标所在块之后插入整块内容（均可 ⌘Z 撤销）-----
    function insertBlockHTML(html, caretSelector) {
      const block = topBlock(); if (!block || blocked()) return;
      placeInsertionPoint(block);
      const before = content.children.length;
      insertHTML(html + (block.nextElementSibling ? '' : '<p><br></p>'));
      if (caretSelector) {
        const target = [...content.querySelectorAll(caretSelector)].find(el => block.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
        if (target) placeCaret(target);
      }
      changed();
      return before;
    }
    function insertCodeBlock() { insertBlockHTML('<pre><code><br></code></pre>', 'pre code'); }
    async function insertRendered(markdown) {
      if (!window.renderFragment) return;
      const html = await window.renderFragment(markdown);
      if (html) insertBlockHTML(html);
    }
    const insertDiagram = () => insertRendered('```mermaid\ngraph TD\n  A[Start] --> B[Next step]\n  B --> C[Finish]\n```');
    const insertMath = () => insertRendered('$$\nE = mc^2\n$$');
    const insertNote = () => insertRendered('> [!NOTE]\n> ' + t('Write your note here.', '在这里写提示内容。'));
    function insertImage() {
      if (previewLoading()) return;
      const path = filePath;
      const id = documentSession.id;
      if (!path || path === 'Untitled.md') {
        showStatus(t('Save the document before inserting an image', '请先保存文档再插入图片'), true);
        return;
      }
      const picker = document.createElement('input'); picker.type = 'file'; picker.accept = 'image/png,image/jpeg,image/gif,image/webp';
      picker.addEventListener('change', async () => {
        const file = picker.files && picker.files[0]; if (!file) return;
        try {
          const data = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = reject; reader.readAsDataURL(file); });
          if (id !== documentSession.id || path !== filePath || closing || previewLoading()) return;
          const ext = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp' }[file.type]; if (!ext) throw new Error('unsupported');
          const saved = await Bridge.call('save_image_asset', path, data, ext, file.name, id);
          if (id !== documentSession.id || path !== filePath || closing) return;
          if (!saved || !saved.success) throw new Error('save-failed');
          const paragraph = document.createElement('p');
          const img = document.createElement('img');
          img.setAttribute('src', saved.path);
          img.alt = (file.name || '').replace(/\.[^.]+$/, '');
          paragraph.append(img);
          window.rewriteRelativeImages(paragraph);
          insertBlockHTML(paragraph.outerHTML);
        } catch (e) { showStatus(t('Image save failed', '图片保存失败'), true); }
      });
      picker.click();
    }
    // 缩进：列表里是嵌套；普通段落先变成列表项（Markdown 里段落本身没有缩进）
    function indentMore() { if (blocked()) return; if (inside('li')) run('indent'); else run('insertUnorderedList'); changed(); }
    function indentLess() { if (blocked()) return; if (inside('li')) run('outdent'); else if (inside('blockquote')) run('formatBlock', 'p'); changed(); }
    function canOutdent() { return !!(inside('li') || inside('blockquote')); }
    function clearFormat() {
      if (blocked()) return;
      run('removeFormat'); if (inside('h1, h2, h3, blockquote')) run('formatBlock', 'p'); run('unlink'); changed();
    }
    function addTask() {
      if (blocked()) return;
      const makeBox = () => window.ReadingFeatures && ReadingFeatures.createTaskToggle
        ? ReadingFeatures.createTaskToggle(false)
        : (() => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'task-toggle';
            b.contentEditable = 'false';
            b.setAttribute('role', 'checkbox');
            b.setAttribute('aria-label', t('Toggle task', '切换任务状态'));
            b.setAttribute('aria-checked', 'false');
            b.textContent = '\u2610';
            b.dataset.taskMarker = '[ ] ';
            return b;
          })();
      const apply = () => {
        const currentLi = inside('li');
        if (currentLi) {
          const existingBox = currentLi.querySelector(':scope > .task-toggle, :scope > p > .task-toggle');
          if (existingBox) {
            existingBox.remove();
            currentLi.removeAttribute('data-task');
            return;
          }
          currentLi.setAttribute('data-task', '');
          const target = currentLi.firstElementChild?.tagName === 'P' ? currentLi.firstElementChild : currentLi;
          target.prepend(makeBox());
          return;
        }
        const el = currentElement();
        const block = el && el.closest && content.contains(el)
          ? el.closest('p, h1, h2, h3, h4, h5, h6, .render-caret-spacer')
          : null;
        if (!block || !content.contains(block)) return;
        const ul = document.createElement('ul');
        const li = document.createElement('li');
        li.setAttribute('data-task', '');
        const box = makeBox();
        li.appendChild(box);
        while (block.firstChild) li.appendChild(block.firstChild);
        if (li.childNodes.length === 1) li.appendChild(document.createElement('br'));
        ul.appendChild(li);
        block.replaceWith(ul);
        const sel = window.getSelection();
        if (sel) {
          const r = document.createRange();
          r.selectNodeContents(li);
          r.collapse(false);
          sel.removeAllRanges();
          sel.addRange(r);
        }
        content.focus({ preventScroll: true });
      };
      if (window.ReadingFeatures && ReadingFeatures.recordDomMutation) {
        ReadingFeatures.recordDomMutation(apply);
      } else {
        apply();
        changed();
      }
    }
    function inList() { return !!inside('li'); }
    // ----- 图标（细线条）-----
    const ICONS = {
      plus: '<path d="M12 4v16M4 12h16"/>',
      undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10a5.5 5.5 0 0 1 0 11h-3.5"/>',
      redo: '<path d="m15 14 5-5-5-5"/><path d="M20 9H10a5.5 5.5 0 0 0 0 11h3.5"/>',
      eraser: '<path d="m7 21-4-4a1.6 1.6 0 0 1 0-2.2l9.8-9.8a1.6 1.6 0 0 1 2.2 0l5.6 5.6a1.6 1.6 0 0 1 0 2.2L13 21"/><path d="M21 21H7M5.5 11.5l9 9"/>',
      bold: '<path d="M7 4.5h6a3.4 3.4 0 0 1 0 6.8H7zM7 11.3h7.2a3.6 3.6 0 0 1 0 7.2H7z"/>',
      italic: '<path d="M10 5h7M7 19h7M14 5 10 19"/>',
      strike: '<path d="M16.8 7.4C16.3 5.6 14.6 4.5 12.2 4.5 9.6 4.5 7.8 5.8 7.8 7.7c0 1.5 1 2.4 2.7 3M13.8 13.2c1.8.6 2.8 1.6 2.8 3.2 0 2-2 3.3-4.6 3.3-2.5 0-4.3-1.1-4.9-3M3.5 12h17"/>',
      code: '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.6 6.5l-3.2 11"/>',
      ul: '<path d="M11 5h9M11 12h9M11 19h9"/><circle cx="5.2" cy="5" r="1.2" fill="currentColor" stroke="none"/><circle cx="5.2" cy="12" r="1.2" fill="currentColor" stroke="none"/><circle cx="5.2" cy="19" r="1.2" fill="currentColor" stroke="none"/>',
      ol: '<path d="M11 5h9M11 12h9M11 19h9"/><path stroke-width=".9" d="M3.9 4 5.2 3v4M3.9 10.9c.1-.7.6-1.1 1.3-1.1s1.2.4 1.2 1.1c0 .4-.3.8-.7 1.1L3.9 13.6h2.7M3.9 17.6c.2-.6.6-.9 1.2-.9.8 0 1.2.4 1.2.9s-.4.9-1.1.9c.7 0 1.3.3 1.3.9s-.6 1-1.4 1c-.7 0-1.1-.3-1.3-.8"/>',
      task: '<path d="M18.5 12.5v4.8a2.2 2.2 0 0 1-2.2 2.2H6.7a2.2 2.2 0 0 1-2.2-2.2V7.7a2.2 2.2 0 0 1 2.2-2.2h8.8"/><path d="m8.5 11.5 3 3L20 6"/>',
      outdent: '<path d="M20 5H9M20 12h-7M20 19H9M7 9.5 3.5 12 7 14.5"/>',
      indent: '<path d="M20 5H9M20 12h-7M20 19H9M3.5 9.5 7 12l-3.5 2.5"/>',
      link: '<path d="M10 13.5a4.2 4.2 0 0 0 6 .3l3-3a4.2 4.2 0 0 0-6-6l-1.2 1.2M14 10.5a4.2 4.2 0 0 0-6-.3l-3 3a4.2 4.2 0 0 0 6 6l1.2-1.2"/>',
      quote: '<path d="M5 4v16M10 7h10M10 12h7M10 17h10"/>',
      table: '<rect x="3" y="4" width="18" height="16" rx="2.2"/><path d="M3 9.5h18M3 14.5h18M9 4v16"/>',
      rule: '<path d="M3 12h18M5 6.5h2.5M10.8 6.5h2.4M16.5 6.5H19M5 17.5h2.5M10.8 17.5h2.4M16.5 17.5H19"/>',
      rowAdd: '<rect x="3" y="3" width="18" height="12" rx="2"/><path d="M3 9h18M12 18v4M10 20h4"/>',
      rowDel: '<rect x="3" y="3" width="18" height="12" rx="2"/><path d="M3 9h18M10 20h4"/>',
      colAdd: '<rect x="3" y="3" width="12" height="18" rx="2"/><path d="M9 3v18M18 10v4M16 12h4"/>',
      colDel: '<rect x="3" y="3" width="12" height="18" rx="2"/><path d="M9 3v18M16 12h4"/>',
      codeblock: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 9-3 3 3 3M14 9l3 3-3 3"/>',
      image: '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="10" r="1.6"/><path d="m4 18 5-5 4 4 3-3 4 4"/>',
      diagram: '<rect x="3" y="3.5" width="7" height="5.5" rx="1.5"/><rect x="14" y="3.5" width="7" height="5.5" rx="1.5"/><rect x="8.5" y="15" width="7" height="5.5" rx="1.5"/><path d="M6.5 9v2.5h11V9M12 11.5V15"/>',
      formula: '<path d="M18 5H7l5.5 7L7 19h11"/>',
      note: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
      back: '<path d="m15 5-7 7 7 7"/>',
      trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    };
    // Every icon is drawn on a 24-grid and then fitted to the same 18-unit square with the same stroke weight,
    // so none looks bigger or heavier than its neighbours.
    function icon(name) { return '<svg class="edit-icon" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><g>' + ICONS[name] + '</g></svg>'; }
    function fitIcons(root) {
      for (const svg of root.querySelectorAll('svg.edit-icon:not([data-fit])')) {
        const g = svg.firstElementChild; if (!g) continue;
        try {
          const box = g.getBBox(); if (!box.width && !box.height) continue;
          const scale = Math.min(17 / Math.max(box.width, 1), 17 / Math.max(box.height, 1), 1.6);
          const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
          g.setAttribute('transform', 'translate(12 12) scale(' + scale.toFixed(4) + ') translate(' + (-cx).toFixed(3) + ' ' + (-cy).toFixed(3) + ')');
          svg.setAttribute('data-fit', '1');
        } catch (e) { /* not rendered yet: retried on the next build / refresh */ }
      }
    }
    const CARET = '<svg class="edit-caret" viewBox="0 0 10 6" width="8" height="5" aria-hidden="true"><path d="M0 0h10L5 6z" fill="currentColor"/></svg>';
    // ----- 下拉菜单 -----
    let menu = null;
    // ----- 表格大小选择（悬停表格项，在右侧弹出网格）-----
    let picker = null;
    function closePicker() { if (picker) { picker.remove(); picker = null; } }
    function showPicker(anchorItem) {
      if (picker) return;
      const SIZE = 8;
      picker = document.createElement('div'); picker.className = 'edit-menu edit-picker'; picker.setAttribute('aria-label', t('Table size', '表格大小'));
      const head = document.createElement('div'); head.className = 'edit-picker-head';
      const title = document.createElement('span'); title.textContent = t('Table', '表格');
      const size = document.createElement('span'); size.className = 'edit-picker-size'; size.textContent = '0 × 0';
      head.append(title, size);
      const grid = document.createElement('div'); grid.className = 'edit-picker-grid'; grid.style.gridTemplateColumns = 'repeat(' + SIZE + ', 22px)';
      const cells = [];
      for (let r = 1; r <= SIZE; r++) for (let c = 1; c <= SIZE; c++) {
        const cell = document.createElement('button'); cell.type = 'button'; cell.className = 'edit-picker-cell'; cell.dataset.r = r; cell.dataset.c = c; cell.setAttribute('aria-label', r + ' × ' + c);
        cell.addEventListener('mousedown', e => e.preventDefault());
        cell.addEventListener('mouseenter', () => paint(r, c));
        cell.addEventListener('click', () => { closeMenu(); insertTable(r, c); requestAnimationFrame(refresh); });
        cells.push(cell); grid.append(cell);
      }
      function paint(r, c) { size.textContent = r + ' × ' + c; for (const cell of cells) cell.classList.toggle('on', +cell.dataset.r <= r && +cell.dataset.c <= c); }
      picker.append(head, grid); document.body.append(picker);
      const box = anchorItem.getBoundingClientRect();
      const left = box.right + 6 + picker.offsetWidth > innerWidth - 8 ? box.left - picker.offsetWidth - 6 : box.right + 6;
      picker.style.left = Math.max(8, left) + 'px'; picker.style.top = Math.max(8, Math.min(box.top - 6, innerHeight - picker.offsetHeight - 8)) + 'px';
    }
    function closeMenu() { closePicker(); if (menu) { menu.remove(); menu = null; } }
    function openMenu(anchor, items) {
      const same = menu && menu.anchor === anchor; closeMenu(); if (same) return;
      menu = document.createElement('div'); menu.className = 'edit-menu'; menu.setAttribute('role', 'menu'); menu.anchor = anchor;
      for (const [label, action, kind, iconName, glyph] of items) {
        const item = document.createElement('button'); item.type = 'button'; item.setAttribute('role', 'menuitem'); item.dataset.kind = kind;
        item.innerHTML = (glyph ? '<span class="edit-glyph" aria-hidden="true">' + glyph + '</span>' : iconName ? icon(iconName) : '') + '<span></span>'; item.lastChild.textContent = label;
        item.addEventListener('mousedown', e => e.preventDefault());
        item.addEventListener('click', () => { closeMenu(); action(); requestAnimationFrame(refresh); });
        if (kind === 'table') { item.classList.add('has-sub'); item.addEventListener('mouseenter', () => showPicker(item)); }
        else item.addEventListener('mouseenter', closePicker);
        menu.append(item);
      }
      document.body.append(menu); fitIcons(menu);
      const box = anchor.getBoundingClientRect(); menu.style.left = Math.max(8, Math.min(box.left, innerWidth - menu.offsetWidth - 8)) + 'px'; menu.style.top = (box.bottom + 4) + 'px';
    }
    document.addEventListener('mousedown', e => { if (menu && !menu.contains(e.target) && !(picker && picker.contains(e.target)) && !(menu.anchor && menu.anchor.contains(e.target))) closeMenu(); }, true);
    const insertItems = () => [
      [t('Table', '表格'), insertTable, 'table', 'table'],
      [t('Code block', '代码块'), insertCodeBlock, 'codeblock', 'codeblock'],
      [t('Image…', '图片…'), insertImage, 'image', 'image'],
      [t('Diagram', '流程图'), insertDiagram, 'diagram', 'diagram'],
      [t('Formula', '公式'), insertMath, 'formula', 'formula'],
      [t('Note', '提示块'), insertNote, 'note', 'note'],
      [t('Divider', '分隔线'), () => run('insertHorizontalRule'), 'rule', 'rule']];
    const headingName = n => [t('Heading 1', '一级标题'), t('Heading 2', '二级标题'), t('Heading 3', '三级标题'), t('Heading 4', '四级标题'), t('Heading 5', '五级标题'), t('Heading 6', '六级标题')][n - 1];
    const styleItems = () => [[t('Body', '正文'), () => run('formatBlock', 'p'), 'p', null, 'T'], ...[1, 2, 3, 4, 5, 6].map(n => [headingName(n), () => { if (!inside('h' + n)) run('formatBlock', 'h' + n); }, 'h' + n, null, 'H<sub>' + n + '</sub>'])];
    // type: icon = 单个图标；menu = 带文字和下拉箭头
    const buttons = [
      { type: 'menu', icon: 'plus', label: () => t('Insert', '插入'), title: t('Insert', '插入'), items: insertItems, kind: 'insert' },
      '|',
      { icon: 'undo', title: t('Undo (⌘Z)', '撤销 (⌘Z)'), action: () => { content.focus(); if (!(window.ReadingFeatures && ReadingFeatures.undoStep && ReadingFeatures.undoStep())) document.execCommand('undo'); refresh(); }, kind: 'undo' },
      { icon: 'redo', title: t('Redo (⇧⌘Z)', '重做 (⇧⌘Z)'), action: () => { content.focus(); if (!(window.ReadingFeatures && ReadingFeatures.redoStep && ReadingFeatures.redoStep())) document.execCommand('redo'); refresh(); }, kind: 'redo' },
      { icon: 'eraser', title: t('Clear formatting', '清除格式'), action: clearFormat, kind: 'clear' },
      '|',
      { type: 'menu', label: () => { for (let n = 1; n <= 6; n++) if (inside('h' + n)) return headingName(n); return t('Body', '正文'); }, title: t('Text style', '文字样式'), items: styleItems, kind: 'style' },
      '|',
      { icon: 'bold', title: t('Bold (⌘B)', '加粗 (⌘B)'), action: () => run('bold'), kind: 'bold' },
      { icon: 'italic', title: t('Italic (⌘I)', '斜体 (⌘I)'), action: () => run('italic'), kind: 'italic' },
      { icon: 'strike', title: t('Strikethrough', '删除线'), action: () => run('strikeThrough'), kind: 'strike' },
      { icon: 'code', title: t('Code', '代码'), action: toggleCode, kind: 'code' },
      '|',
      { icon: 'ul', title: t('Bulleted list', '无序列表'), action: () => run('insertUnorderedList'), kind: 'ul' },
      { icon: 'ol', title: t('Numbered list', '有序列表'), action: () => run('insertOrderedList'), kind: 'ol' },
      { icon: 'task', title: t('Task list', '任务列表'), action: addTask, kind: 'task' },
      { icon: 'outdent', title: t('Decrease indent (lists and quotes)', '减少缩进（列表与引用）'), action: indentLess, kind: 'outdent' },
      { icon: 'indent', title: t('Increase indent', '增加缩进'), action: indentMore, kind: 'indent' },
      '|',
      { icon: 'link', title: t('Link', '链接'), action: linkEditor, kind: 'link' },
      { icon: 'quote', title: t('Quote', '引用'), action: () => toggleBlock('blockquote'), kind: 'quote' },
    ];
    const tableButtons = [
      { icon: 'rowAdd', title: t('Add row below', '在下方加一行'), action: addRow, kind: 'addrow' },
      { icon: 'rowDel', title: t('Delete row', '删除此行'), action: removeRow, kind: 'delrow' },
      { icon: 'colAdd', title: t('Add column right', '在右侧加一列'), action: addColumn, kind: 'addcol' },
      { icon: 'colDel', title: t('Delete column', '删除此列'), action: removeColumn, kind: 'delcol' },
      { icon: 'trash', title: t('Delete table', '删除表格'), action: removeTable, kind: 'deltable' },
    ];
    function addButton(parent, spec) {
      const button = document.createElement('button'); button.type = 'button'; button.dataset.tip = spec.title; button.dataset.kind = spec.kind;
      if (spec.type === 'menu') {
        button.className = 'edit-menu-btn';
        button.innerHTML = (spec.icon ? icon(spec.icon) : '') + '<span class="edit-label"></span>' + CARET;
        if (spec.kind === 'insert') button.title = spec.title;
        const label = button.querySelector('.edit-label');
        const paint = () => { const text = spec.label(); label.textContent = text; button.setAttribute('aria-label', spec.kind === 'style' ? text + ', ' + spec.title : text); };
        paint(); button.labelFn = paint; button.setAttribute('aria-haspopup', 'menu');
        button.addEventListener('mousedown', e => e.preventDefault());
        button.addEventListener('click', () => openMenu(button, spec.items()));
      } else {
        button.innerHTML = icon(spec.icon); button.setAttribute('aria-label', spec.title);
        button.addEventListener('mousedown', e => e.preventDefault());       // 保持选区
        button.addEventListener('click', () => { closeMenu(); spec.action(); if (spec.kind !== 'link') requestAnimationFrame(refresh); });
      }
      parent.append(button);
    }
    // Measure the full toolbar each time, so table tools and translated labels
    // also count. Restore the text as soon as the full layout fits again.
    function layoutBar(target) {
      if (target.hidden) return;
      target.classList.remove('edit-compact-insert');
      target.classList.toggle('edit-compact-insert', target.scrollWidth > target.clientWidth + 1);
      if (target === bar && linkPopover) positionDomLinkPopover();
    }
    const resizeObserver = window.ResizeObserver ? new ResizeObserver(entries => {
      for (const entry of entries) layoutBar(entry.target);
    }) : null;
    function observeBar(target) {
      if (resizeObserver) resizeObserver.observe(target);
      else window.addEventListener('resize', () => layoutBar(target));
    }
    observeBar(bar);
    function build() {
      bar.textContent = '';
      for (const item of buttons) {
        if (item === '|') { bar.append(Object.assign(document.createElement('span'), { className: 'edit-sep' })); continue; }
        addButton(bar, item);
      }
      const group = document.createElement('span'); group.className = 'edit-table-group'; group.hidden = true;
      group.append(Object.assign(document.createElement('span'), { className: 'edit-sep' }));
      for (const item of tableButtons) addButton(group, item);
      bar.append(group);
      const done = document.createElement('button'); done.type = 'button'; done.className = 'edit-done'; done.textContent = t('Done', '完成'); done.dataset.kind = 'done';
      done.addEventListener('mousedown', e => e.preventDefault());
      done.addEventListener('click', () => { leave(true); });
      bar.append(done); fitIcons(bar);
    }
    function refresh() {
      if (bar.hidden) return;
      if (!bar.firstChild) build();
      fitIcons(bar);
      const enabled = name => { try { return document.queryCommandEnabled(name); } catch (e) { return true; } };
      const active = { bold: !!inside('strong, b'), italic: !!inside('em, i'), strike: !!inside('s, del, strike'),
        code: !!inside('code'), link: !!pendingLink || !!inside('a'), ul: !!inside('ul'), ol: !!inside('ol'), quote: !!inside('blockquote'), task: !!inside('li[data-task]') };
      const off = blocked();
      for (const button of bar.querySelectorAll('button')) {
        const kind = button.dataset.kind;
        button.classList.toggle('on', !!active[kind]);
        if (button.labelFn) button.labelFn();
        if (kind === 'done') continue;
        const canUndo = !!(window.ReadingFeatures && ReadingFeatures.canUndo && ReadingFeatures.canUndo()) || enabled('undo');
        const canRedo = !!(window.ReadingFeatures && ReadingFeatures.canRedo && ReadingFeatures.canRedo()) || enabled('redo');
        button.disabled = off || (kind === 'undo' && !canUndo) || (kind === 'redo' && !canRedo) || (kind === 'outdent' && !canOutdent());
      }
      const group = bar.querySelector('.edit-table-group'); if (group) group.hidden = !inside('table');
      layoutBar(bar);
    }
    function show() {
      if (content.classList.contains('hidden')) return;
      editing = true; document.body.classList.add('is-editing');
      clearTimeout(leaveTimer); bar.classList.remove('leaving');
      if (bar.hidden) { bar.hidden = false; if (!bar.firstChild) build(); }
      refresh();
    }
    let leaveTimer = 0;
    function hide() {
      closeMenu(); hideTip(); cancelPendingLink(false); editing = false; document.body.classList.remove('is-editing');
      if (bar.hidden) return;
      const calm = !(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
      if (!calm) { bar.hidden = true; bar.textContent = ''; return; }
      bar.classList.add('leaving');
      clearTimeout(leaveTimer);
      leaveTimer = setTimeout(() => { if (bar.classList.contains('leaving')) { bar.hidden = true; bar.textContent = ''; bar.classList.remove('leaving'); } }, 190);
    }
    // 回到阅读：隐藏工具条并收起光标（固定显示时只放下光标）
    function leave(blur) {
      if (blur) { const a = document.activeElement; if (a && content.contains(a)) a.blur(); getSelection().removeAllRanges(); }
      if (!pinned) hide();
    }
    function setPinned(value, persist = true) {
      pinned = !!value; document.body.classList.toggle('edit-pinned', pinned);
      if (pinned) { if (bar.hidden) { bar.hidden = false; build(); } refresh(); } else if (!editing) hide();
      if (persist) storage(pinned);
    }
    function togglePinned() { setPinned(!pinned); return pinned; }
    new MutationObserver(() => document.body.classList.toggle('has-edit-bar', !bar.hidden)).observe(bar, { attributes: true, attributeFilter: ['hidden'] });
    new MutationObserver(() => { if (content.classList.contains('hidden')) { if (pinned) bar.hidden = true; else hide(); } else if (pinned && bar.hidden) { bar.hidden = false; build(); refresh(); } }).observe(content, { attributes: true, attributeFilter: ['class'] });
    new MutationObserver(refresh).observe(content, { attributes: true, attributeFilter: ['data-partial'] });

    // 只有用户亲手点击/键入才算进入编辑；程序自动移动光标（打开文件、跳转标题）不触发
    content.addEventListener('mouseup', e => {
      if (e.button !== 0) return;
      const target = e.target.nodeType === 1 ? e.target : e.target.parentElement;
      if (target && target.closest('a, .task-toggle, input, button, .code-copy-btn, .fold-toggle, .remote-image-bar, img, .mermaid-diagram')) return;
      setTimeout(() => { const s = getSelection(); if (s && s.rangeCount && content.contains(s.anchorNode)) show(); }, 0);
    });
    content.addEventListener('keydown', e => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.key === 'Escape' || e.key.length > 1 && !['Enter', 'Backspace', 'Delete'].includes(e.key)) return;
      if (!editing) show();
    });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && (editing || !bar.hidden) && !document.querySelector('.modal-overlay.visible, .find-bar.visible, .goto-overlay:not([hidden]), .edit-link-popover')) leave(true); });
    const findBar = document.getElementById('findBar');
    content.addEventListener('focusout', () => setTimeout(() => {
      const a = document.activeElement;
      // Find is part of the current editing context: moving focus there must
      // not dismiss a toolbar which was already open.
      if (a && (content.contains(a) || bar.contains(a) || (linkPopover && linkPopover.contains(a)) || findBar.contains(a))) return;
      if (!pinned) hide(); else editing = false;
    }, 0));
    findBar.addEventListener('focusout', () => setTimeout(() => {
      const a = document.activeElement;
      if (a && (content.contains(a) || bar.contains(a) || (linkPopover && linkPopover.contains(a)) || findBar.contains(a))) return;
      if (!pinned) hide(); else editing = false;
    }, 0));
    document.addEventListener('selectionchange', () => { if (!bar.hidden) setTimeout(refresh, 40); });

    // ----- 渲染模式下的格式快捷键：⌘B 加粗、⌘I 斜体、⌘K 链接 -----
    content.addEventListener('keydown', e => {
      if (!e.metaKey || e.ctrlKey || e.altKey || e.shiftKey || e.isComposing) return;
      const key = e.key.toLowerCase();
      if (!['b', 'i', 'k'].includes(key) || content.classList.contains('hidden') || blocked()) return;
      e.preventDefault(); e.stopPropagation();
      if (!editing) show();
      if (key === 'b') run('bold'); else if (key === 'i') run('italic'); else linkEditor();
      requestAnimationFrame(refresh);
    }, true);
    // ----- 表格里的键盘：Enter / Tab 在单元格间移动，不会把表格拆坏 -----
    function stepCell(forward, vertical) {
      const info = cellInfo(); if (!info) return;
      const rows = [...info.table.rows], at = info.rowIndex, col = info.index;
      let row = at, c = col;
      if (vertical) row = forward ? at + 1 : at - 1;
      else if (forward) { c = col + 1; if (c >= info.row.cells.length) { c = 0; row = at + 1; } }
      else { c = col - 1; if (c < 0) { row = at - 1; c = info.row.cells.length - 1; } }
      if (row < 0) return;
      if (row >= rows.length) {
        rewrite(info, copy => { const fresh = document.createElement('tr'); for (let i = 0; i < info.row.cells.length; i++) fresh.append(blankCell(false)); (copy.tBodies[0] || copy.createTBody()).append(fresh); }, row, c);
        return;
      }
      placeCaret(rows[row].cells[Math.min(c, rows[row].cells.length - 1)]);
    }
    content.addEventListener('keydown', e => {
      if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey || !cellInfo()) return;
      if (e.key === 'Enter') { e.preventDefault(); if (!e.shiftKey) stepCell(true, true); }
      else if (e.key === 'Tab') { e.preventDefault(); stepCell(!e.shiftKey, false); }
      else if (e.key === 'Backspace' || e.key === 'Delete') {
        const s = getSelection(); if (!s.isCollapsed || !s.rangeCount) return;
        const cell = cellInfo().cell, r = s.getRangeAt(0), probe = document.createRange(); probe.selectNodeContents(cell);
        if (e.key === 'Backspace') { probe.setEnd(r.startContainer, r.startOffset); if (!probe.toString().length && !probe.cloneContents().querySelector('img')) e.preventDefault(); }
        else { probe.setStart(r.endContainer, r.endOffset); if (!probe.toString().length) e.preventDefault(); }
      }
    }, true);
    // ----- 工具栏提示：悬停约 0.15 秒就出现 -----
    let tip = null, tipTimer = 0;
    function hideTip() { clearTimeout(tipTimer); if (tip) { tip.remove(); tip = null; } }
    function tipFor(button) {
      const text = button.dataset.tip; if (!text) return;
      hideTip();
      tipTimer = setTimeout(() => {
        tip = document.createElement('div'); tip.className = 'edit-tip'; tip.textContent = text; document.body.append(tip);
        const box = button.getBoundingClientRect();
        tip.style.left = Math.max(6, Math.min(box.left + box.width / 2 - tip.offsetWidth / 2, innerWidth - tip.offsetWidth - 6)) + 'px';
        tip.style.top = (box.bottom + 6) + 'px';
      }, 150);
    }
    bar.addEventListener('mouseover', e => { const b = e.target.closest('button'); if (b && bar.contains(b)) tipFor(b); });
    bar.addEventListener('mouseout', e => { if (e.target.closest('button')) hideTip(); });
    bar.addEventListener('mousedown', hideTip);
    // Table controls live outside the editable document: neither the rails nor
    // the selection highlight can leak into saved Markdown or undo snapshots.
    function setupTableControls() {
      const overlay = document.createElement('div'); overlay.className = 'table-controls'; overlay.hidden = true;
      const highlights = document.createElement('div'); highlights.className = 'table-selection';
      const rails = document.createElement('div'); rails.className = 'table-rails';
      const actions = document.createElement('div'); actions.className = 'table-actions'; actions.setAttribute('role', 'menu'); actions.hidden = true;
      overlay.append(highlights, rails, actions); document.body.append(overlay);
      let table = null, selected = null, dismissTimer = 0, frame = 0;
      function cancelDismiss() { clearTimeout(dismissTimer); dismissTimer = 0; }
      const usable = () => table && content.contains(table) && !previewLoading() && !content.classList.contains('hidden') && table.isContentEditable && !table.closest(BLOCKED);
      function dismiss() {
        cancelDismiss(); table = null; selected = null; overlay.hidden = true;
        actions.hidden = true; rails.replaceChildren(); highlights.replaceChildren();
      }
      function rect(el, box) {
        Object.assign(el.style, { left: box.left + 'px', top: box.top + 'px', width: Math.max(0, box.width) + 'px', height: Math.max(0, box.height) + 'px' });
      }
      function position() {
        frame = 0;
        if (!usable()) { dismiss(); return; }
        const bounds = table.getBoundingClientRect();
        const top = Math.max(0, parseFloat(getComputedStyle(bar).top) || 0) + (!bar.hidden ? bar.offsetHeight : 0);
        // Clip the rails at the viewport/chrome, rather than letting a scrolled
        // table's controls cover the title bar or unrelated content.
        overlay.style.clipPath = 'inset(' + top + 'px 0 0 0)';
        if (bounds.bottom < top || bounds.top > innerHeight) { dismiss(); return; }
        for (const handle of rails.children) {
          const index = +handle.dataset.index, axis = handle.dataset.axis;
          const cell = axis === 'column' ? table.rows[0]?.cells[index] : table.rows[index];
          if (!cell) continue;
          const box = cell.getBoundingClientRect();
          rect(handle, axis === 'column'
            ? { left: box.left, top: bounds.top - 12, width: box.width, height: 12 }
            : { left: bounds.left - 12, top: box.top, width: 12, height: box.height });
          handle.classList.toggle('selected', !!selected && selected.axis === axis && selected.index === index);
          handle.setAttribute('aria-expanded', String(!!selected && selected.axis === axis && selected.index === index));
        }
        highlights.replaceChildren();
        if (!selected) return;
        const cells = selected.axis === 'row' ? [...(table.rows[selected.index]?.cells || [])]
          : [...table.rows].map(row => row.cells[selected.index]).filter(Boolean);
        for (const cell of cells) {
          const shade = document.createElement('span'); rect(shade, cell.getBoundingClientRect()); highlights.append(shade);
        }
        const anchor = rails.querySelector('[data-axis="' + selected.axis + '"][data-index="' + selected.index + '"]');
        if (!anchor) return;
        const box = anchor.getBoundingClientRect();
        const left = selected.axis === 'row' ? bounds.left + 8 : box.left;
        const preferredTop = selected.axis === 'row' ? box.top + (box.height - actions.offsetHeight) / 2 : box.top - actions.offsetHeight - 8;
        actions.style.left = Math.max(8, Math.min(left, innerWidth - actions.offsetWidth - 8)) + 'px';
        actions.style.top = Math.max(top + 8, Math.min(preferredTop, innerHeight - actions.offsetHeight - 8)) + 'px';
      }
      function schedulePosition() { if (table && !frame) frame = requestAnimationFrame(position); }
      function perform(operation) {
        if (!usable() || !selected) { dismiss(); return; }
        const { axis, index } = selected;
        const rowIndex = axis === 'row' ? index : 0, colIndex = axis === 'column' ? index : 0;
        const row = table.rows[rowIndex], cell = row?.cells[colIndex];
        if (!cell) { dismiss(); return; }
        const inHead = row.parentElement.tagName === 'THEAD' || rowIndex === 0;
        if (axis === 'row' && inHead && operation !== 'after') return;
        if (axis === 'column' && operation === 'delete' && row.cells.length <= 1) return;
        const info = { table, row, cell, rowIndex, index: colIndex };
        dismiss(); closeMenu();
        rewrite(info, copy => {
          if (axis === 'row') {
            if (operation === 'delete') copy.rows[index].remove();
            else {
              const fresh = document.createElement('tr');
              for (let i = 0; i < row.cells.length; i++) fresh.append(blankCell(false));
              if (inHead) (copy.tBodies[0] || copy.createTBody()).prepend(fresh);
              else if (operation === 'before') copy.rows[index].before(fresh);
              else copy.rows[index].after(fresh);
            }
          } else {
            for (const target of copy.rows) {
              if (operation === 'delete') target.cells[index].remove();
              else {
                const fresh = blankCell(target.parentElement.tagName === 'THEAD');
                if (operation === 'before') target.cells[index].before(fresh); else target.cells[index].after(fresh);
              }
            }
          }
        }, axis === 'row' && operation === 'after' ? rowIndex + 1 : rowIndex,
        axis === 'column' && operation === 'after' ? colIndex + 1 : colIndex);
        show();
      }
      function select(axis, index) {
        closeMenu(); hideTip(); cancelDismiss();
        selected = { axis, index }; actions.replaceChildren();
        actions.setAttribute('aria-label', axis === 'row' ? t('Row actions', '行操作') : t('Column actions', '列操作'));
        const specs = axis === 'row' ? [
          ['before', t('Insert row above', '在上方插入行'), 'rowAdd'],
          ['after', t('Insert row below', '在下方插入行'), 'rowAdd'],
          ['delete', t('Delete row', '删除行'), 'trash'],
        ] : [
          ['before', t('Insert column left', '在左侧插入列'), 'colAdd'],
          ['after', t('Insert column right', '在右侧插入列'), 'colAdd'],
          ['delete', t('Delete column', '删除列'), 'trash'],
        ];
        for (const [operation, label, name] of specs) {
          const button = document.createElement('button'); button.type = 'button'; button.dataset.operation = operation;
          button.setAttribute('role', 'menuitem'); button.setAttribute('aria-label', label); button.title = label;
          button.innerHTML = icon(name); button.className = 'table-action-' + operation;
          if (axis === 'row' && index === 0) button.disabled = operation !== 'after';
          if (axis === 'column' && table.rows[0].cells.length === 1) button.disabled = operation === 'delete';
          button.addEventListener('click', () => perform(operation)); actions.append(button);
        }
        actions.hidden = false; fitIcons(actions); position();
      }
      function reveal(next) {
        cancelDismiss();
        if (next === table) return;
        table = next; selected = null; actions.hidden = true; rails.replaceChildren();
        const make = (axis, index) => {
          const button = document.createElement('button'); button.type = 'button'; button.className = 'table-handle';
          button.dataset.axis = axis; button.dataset.index = index;
          button.setAttribute('aria-label', axis === 'row' ? t('Row {n} actions', '第 {n} 行操作').replace('{n}', index + 1) : t('Column {n} actions', '第 {n} 列操作').replace('{n}', index + 1));
          button.setAttribute('aria-haspopup', 'menu');
          button.addEventListener('click', () => select(axis, index));
          button.addEventListener('keydown', event => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowRight') {
              event.preventDefault(); select(axis, index); actions.querySelector('button:not(:disabled)')?.focus();
            }
          });
          rails.append(button);
        };
        for (let i = 0; i < (table.rows[0]?.cells.length || 0); i++) make('column', i);
        for (let i = 0; i < table.rows.length; i++) make('row', i);
        overlay.hidden = false; position();
      }
      overlay.addEventListener('mousedown', event => event.preventDefault());
      actions.addEventListener('keydown', event => {
        if (!['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const buttons = [...actions.querySelectorAll('button:not(:disabled)')], index = buttons.indexOf(document.activeElement);
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (index + (event.key === 'ArrowLeft' ? -1 : 1) + buttons.length) % buttons.length;
        buttons[next]?.focus();
      });
      document.addEventListener('mousemove', event => {
        if (overlay.contains(event.target)) { cancelDismiss(); return; }
        const next = event.target.closest?.('table');
        if (next && content.contains(next) && !previewLoading() && next.isContentEditable && !content.classList.contains('hidden') && !next.closest(BLOCKED)) {
          if (!selected) reveal(next); else cancelDismiss();
        } else if (!selected && table && !dismissTimer) dismissTimer = setTimeout(dismiss, 160);
      });
      document.addEventListener('mousedown', event => { if (table && !overlay.contains(event.target)) dismiss(); }, true);
      document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && selected) {
          event.preventDefault(); event.stopImmediatePropagation();
          const { axis, index } = selected; selected = null; actions.hidden = true; position();
          rails.querySelector('[data-axis="' + axis + '"][data-index="' + index + '"]')?.focus();
        }
      }, true);
      document.addEventListener('mouseleave', () => { if (!selected) dismiss(); });
      window.addEventListener('blur', dismiss);
      window.addEventListener('resize', schedulePosition);
      document.addEventListener('scroll', schedulePosition, true);
      content.addEventListener('input', dismiss);
      new MutationObserver(schedulePosition).observe(content, { subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'contenteditable'] });
      if (window.ResizeObserver) new ResizeObserver(schedulePosition).observe(content);
    }
    setupTableControls();
    window.FormatToolbarKit = { icon, fitIcons, CARET, openMenu, closeMenu, addButton, layoutBar, observeBar };
    return { refresh, bar, safeHref, setPinned, togglePinned, isEditing: () => editing, isPinned: () => pinned, leave, applyPendingLink, removePendingLink, cancelPendingLink, isLinkEditorOpen: () => !!pendingLink };
  }
  return { create, safeHref };
})();
document.addEventListener('DOMContentLoaded', () => { window.formatToolbar = FormatToolbar.create({ setPinned: v => { try { Bridge.callSafe('set_settings', { format_bar: v }); } catch (e) {} } }); });
