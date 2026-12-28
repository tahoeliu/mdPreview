/* 跳转到标题（⌘J）：长文档里按名称快速定位；只读，不改文档。 */
window.GoToHeading = (() => {
  function match(query, text) {
    const q = query.trim().toLowerCase(), s = text.toLowerCase();
    if (!q) return 1;
    const at = s.indexOf(q);
    if (at >= 0) return 1000 - at;          // 子串优先，越靠前越好
    let i = 0;                              // 否则按字符顺序的模糊匹配
    for (const ch of s) if (ch === q[i] && ++i === q.length) return 1;
    return 0;
  }
  function rank(items, query) {
    return items.map((item, order) => ({ item, order, score: match(query, item.text) }))
      .filter(x => x.score > 0)
      .sort((a, b) => b.score - a.score || a.order - b.order).map(x => x.item);
  }
  function headings(root) {
    return [...root.querySelectorAll('h1,h2,h3,h4,h5,h6')]
      .map(el => ({ el, level: Number(el.tagName[1]), text: el.textContent.trim() })).filter(x => x.text);
  }
  function open() {
    const content = document.getElementById('content');
    const t = (en, zh) => (window.I18n && I18n.t ? I18n.t(en, zh) : en);
    if (!content || content.classList.contains('hidden')) { showStatus(t('Switch to preview to jump to a heading', '请先切换到预览再跳转标题')); return; }
    const all = headings(content);
    if (!all.length) { showStatus(t('This document has no headings', '此文档没有标题')); return; }
    close();
    const overlay = document.createElement('div'); overlay.className = 'goto-overlay'; overlay.id = 'gotoOverlay';
    const box = document.createElement('div'); box.className = 'goto-box'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', t('Go to heading', '跳转到标题'));
    const header = document.createElement('div'); header.className = 'goto-header';
    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    icon.setAttribute('class', 'goto-icon'); icon.setAttribute('viewBox', '0 0 16 16');
    icon.setAttribute('width', '15'); icon.setAttribute('height', '15');
    icon.setAttribute('fill', 'none'); icon.setAttribute('stroke', 'currentColor');
    icon.setAttribute('stroke-width', '1.6'); icon.setAttribute('stroke-linecap', 'round');
    icon.setAttribute('aria-hidden', 'true');
    const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    c.setAttribute('cx', '7'); c.setAttribute('cy', '7'); c.setAttribute('r', '4.7');
    const ln = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    ln.setAttribute('d', 'M10.6 10.6L14 14');
    icon.append(c, ln);
    const input = document.createElement('input'); input.type = 'text'; input.placeholder = t('Go to heading…', '跳转到标题…'); input.setAttribute('aria-label', input.placeholder);
    const esc = document.createElement('kbd'); esc.className = 'goto-esc'; esc.textContent = 'Esc';
    header.append(icon, input, esc);
    const list = document.createElement('ul'); list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', t('Headings', '标题')); list.tabIndex = 0;
    box.append(header, list); overlay.append(box); document.body.append(overlay);
    let shown = [], active = 0;
    function render() {
      shown = rank(all, input.value).slice(0, 80); active = Math.min(active, Math.max(0, shown.length - 1));
      list.textContent = '';
      for (const [index, item] of shown.entries()) {
        const li = document.createElement('li'); li.setAttribute('role', 'option'); li.style.paddingLeft = (12 + (item.level - 1) * 14) + 'px';
        li.textContent = item.text; if (index === active) li.className = 'active';
        li.addEventListener('mousedown', e => { e.preventDefault(); go(item); });
        list.append(li);
      }
      if (!shown.length) { const li = document.createElement('li'); li.className = 'empty'; li.textContent = t('No matching heading', '没有匹配的标题'); list.append(li); }
      list.querySelector('.active')?.scrollIntoView({ block: 'nearest' });
    }
    function go(item) {
      close();
      const wrap = document.querySelector('.scroll-wrap');
      if (window.Folding) Folding.reveal(item.el);
      if (wrap) wrap.scrollTo({ top: Math.max(0, item.el.getBoundingClientRect().top - wrap.getBoundingClientRect().top + wrap.scrollTop - 20), behavior: 'auto' });
      else item.el.scrollIntoView({ block: 'start' });
    }
    input.addEventListener('input', () => { active = 0; render(); });
    box.addEventListener('keydown', e => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(shown.length - 1, active + 1); render(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(0, active - 1); render(); }
      else if (e.key === 'Enter') { e.preventDefault(); if (shown[active]) go(shown[active]); }
    });
    box.addEventListener('focusout', () => setTimeout(() => { if (!box.contains(document.activeElement)) close(); }, 120));
    overlay.addEventListener('mousedown', e => { if (e.target === overlay) close(); });
    render(); input.focus();
  }
  function close() { document.getElementById('gotoOverlay')?.remove(); }
  return { open, close, rank, match, headings };
})();
window.openGoToHeading = () => GoToHeading.open();
