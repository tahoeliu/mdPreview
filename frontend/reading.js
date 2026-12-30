/* 阅读交互：任务只定位 lexer 识别的列表项，不扫描代码块中的标记。 */
window.ReadingFeatures = (() => {
  let allowedDocument=null;
  function tasks(markdown) {
    const found=[];
    // lexer 的 item.text / quote.text 去掉了前缀；将字符映射回 raw 的绝对位置。
    function mapText(text,raw,map){
      const result=[];let cursor=0;
      for(const [index,line] of text.split('\n').entries()){
        if(index){result.push(map[cursor-1]);}
        const end=raw.indexOf('\n',cursor),stop=end<0?raw.length:end;
        const at=raw.slice(cursor,stop).lastIndexOf(line);if(at<0)return null;
        for(let i=0;i<line.length;i++)result.push(map[cursor+at+i]);
        cursor=stop+1;
      }return result;
    }
    function visit(tokens,source,map){
      let cursor=0;
      for(const token of tokens||[]){
        if(!token.raw)continue;
        const offset=source.indexOf(token.raw,cursor);if(offset<0)continue;cursor=offset+token.raw.length;
        const tokenMap=map.slice(offset,cursor);
        if(token.type==='list'){
          let itemCursor=0;
          for(const item of token.items){
            const local=token.raw.indexOf(item.raw,itemCursor);if(local<0)continue;itemCursor=local+item.raw.length;
            const itemMap=tokenMap.slice(local,itemCursor),marker=/^[ \t]*(?:[-+*]|\d+[.)])[ \t]+\[([ xX])\]/.exec(item.raw);
            if(item.task&&marker)found.push({offset:itemMap[marker[0].lastIndexOf('[')+1],checked:!!item.checked});
            const mapped=mapText(item.text,item.raw,itemMap);if(mapped)visit(item.tokens,item.text,mapped);
          }
        }else if(token.type==='blockquote'&&!/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]/.test(token.text)){
          const mapped=mapText(token.text,token.raw,tokenMap);if(mapped)visit(token.tokens,token.text,mapped);
        }
      }
    }
    // 没有任务列表标记就不必再对整篇文档做一次 lexer 与逐字符位置映射（大文档下代价很高）。
    if(!/^[ \t>]*(?:[-+*]|\d+[.)])[ \t]+\[[ xX]\]/m.test(markdown))return found;
    const front=MarkdownPipeline.frontmatter(markdown),offset=front?front[0].length:0;
    const body=markdown.slice(offset);
    visit(MarkdownPipeline.lex(body),body,Array.from({length:body.length},(_,i)=>i+offset));return found.sort((a,b)=>a.offset-b.offset);
  }
  const delegatedRoots = new WeakSet();
  const MAX_HISTORY = 200;
  const BURST_GAP_MS = 600;
  let historySession = null;
  let baselineChildren = null;
  let undoStack = [];
  let redoStack = [];
  let openBurst = null;
  let lastSelection = null;
  let applyingHistory = false;
  let composing = false;
  let historyKeyListenerInstalled = false;
  let selectionListenerInstalled = false;

  function sessionKey() {
    return typeof documentSession !== 'undefined' && documentSession
      ? `${documentSession.id}:${documentSession.epoch}`
      : 'default';
  }
  function serializeTopNode(node) {
    if (!node) return '';
    if (node.nodeType === 1) return node.outerHTML;
    if (node.nodeType === 3) return '\0T:' + node.nodeValue;
    if (node.nodeType === 8) return '\0C:' + node.nodeValue;
    return '';
  }
  function parseTopNode(serialized) {
    if (serialized.startsWith('\0T:')) return document.createTextNode(serialized.slice(3));
    if (serialized.startsWith('\0C:')) return document.createComment(serialized.slice(3));
    const holder = document.createElement('div');
    holder.innerHTML = serialized;
    const el = holder.firstChild;
    if (el) el.remove();
    return el;
  }
  function snapshotChildren(root) {
    return root ? Array.from(root.childNodes, serializeTopNode) : [];
  }
  function resetHistory() {
    historySession = sessionKey();
    baselineChildren = null;
    undoStack = [];
    redoStack = [];
    openBurst = null;
    lastSelection = null;
    applyingHistory = false;
    composing = false;
  }
  function ensureHistorySession() {
    const key = sessionKey();
    if (historySession !== key) resetHistory();
  }
  function ensureBaseline(root) {
    if (!root || root.id !== 'content') return false;
    ensureHistorySession();
    if (baselineChildren === null) {
      baselineChildren = snapshotChildren(root);
    }
    return true;
  }
  function syncBaseline(root) {
    if (!root || root.id !== 'content') return;
    ensureHistorySession();
    baselineChildren = snapshotChildren(root);
    openBurst = null;
    lastSelection = captureSelection(root);
  }
  function nodePath(root, node) {
    if (!root || !node || !root.contains(node)) return null;
    const path = [];
    let cur = node;
    while (cur && cur !== root) {
      const parent = cur.parentNode;
      if (!parent) return null;
      path.push(Array.prototype.indexOf.call(parent.childNodes, cur));
      cur = parent;
    }
    return cur === root ? path.reverse() : null;
  }
  function resolvePath(root, path) {
    if (!root || !Array.isArray(path)) return null;
    let cur = root;
    for (let i = 0; i < path.length; i++) {
      const idx = path[i];
      if (!cur || !cur.childNodes || idx < 0 || idx >= cur.childNodes.length) return null;
      cur = cur.childNodes[idx];
    }
    return cur;
  }
  function captureSelection(root) {
    if (!root) return null;
    const sel = window.getSelection && window.getSelection();
    if (!sel || !sel.rangeCount) return null;
    const range = sel.getRangeAt(0);
    if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return null;
    const startPath = nodePath(root, range.startContainer);
    const endPath = nodePath(root, range.endContainer);
    if (!startPath || !endPath) return null;
    return {
      start: { path: startPath, offset: range.startOffset },
      end: { path: endPath, offset: range.endOffset },
    };
  }
  function clampOffset(node, offset) {
    const max = node.nodeType === 3 ? node.data.length : node.childNodes.length;
    return Math.max(0, Math.min(offset, max));
  }
  function restoreSelection(root, selData) {
    if (!root || !selData) return;
    const sel = window.getSelection && window.getSelection();
    if (!sel) return;
    const startNode = resolvePath(root, selData.start && selData.start.path);
    const endNode = resolvePath(root, selData.end && selData.end.path);
    if (!startNode || !endNode) {
      root.focus({ preventScroll: true });
      return;
    }
    try {
      const range = document.createRange();
      range.setStart(startNode, clampOffset(startNode, selData.start.offset));
      range.setEnd(endNode, clampOffset(endNode, selData.end.offset));
      root.focus({ preventScroll: true });
      sel.removeAllRanges();
      sel.addRange(range);
    } catch (e) {
      try { root.focus({ preventScroll: true }); } catch (err) {}
    }
  }
  function diffChildren(before, after) {
    let start = 0;
    const minLen = Math.min(before.length, after.length);
    while (start < minLen && before[start] === after[start]) start++;
    let beforeEnd = before.length;
    let afterEnd = after.length;
    while (beforeEnd > start && afterEnd > start && before[beforeEnd - 1] === after[afterEnd - 1]) {
      beforeEnd--;
      afterEnd--;
    }
    if (start === before.length && start === after.length) return null;
    return {
      kind: 'blocks',
      start,
      beforeSlice: before.slice(start, beforeEnd),
      afterSlice: after.slice(start, afterEnd),
    };
  }
  function applyBlockDiff(root, start, removeCount, insertHtmls) {
    const parsed = [];
    for (let i = 0; i < insertHtmls.length; i++) {
      const node = parseTopNode(insertHtmls[i]);
      if (node) parsed.push(node);
    }
    const nodes = root.childNodes;
    const refNode = (start + removeCount < nodes.length) ? nodes[start + removeCount] : null;
    const frag = document.createDocumentFragment();
    for (let i = 0; i < parsed.length; i++) frag.appendChild(parsed[i]);
    for (let i = removeCount - 1; i >= 0; i--) {
      const victim = nodes[start + i];
      if (victim) victim.remove();
    }
    root.insertBefore(frag, refNode);
    if (!baselineChildren) baselineChildren = snapshotChildren(root);
    else baselineChildren.splice(start, removeCount, ...insertHtmls);
  }
  function pushHistory(entry) {
    undoStack.push(entry);
    if (undoStack.length > MAX_HISTORY) undoStack.shift();
    redoStack = [];
  }
  function inputCategory(e) {
    const it = e && e.inputType ? e.inputType : '';
    if (it === 'insertText' || it === 'insertCompositionText') return 'insert';
    if (it === 'deleteContentBackward' || it === 'deleteContentForward') return 'delete';
    return 'atomic';
  }
  function flushBurst() {
    if (!openBurst) return;
    const burst = openBurst;
    openBurst = null;
    const diff = diffChildren(burst.before, burst.after);
    if (diff) {
      diff.beforeSel = burst.beforeSel;
      diff.afterSel = burst.afterSel;
      pushHistory(diff);
      baselineChildren = burst.after;
    }
  }
  function applyTaskToggleState(button, checked) {
    const on = !!checked;
    button.setAttribute('aria-checked', String(on));
    button.textContent = on ? '\u2611' : '\u2610';
    button.dataset.taskMarker = on ? '[x] ' : '[ ] ';
  }
  function createTaskToggle(checked) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'task-toggle';
    button.contentEditable = 'false';
    button.setAttribute('role', 'checkbox');
    button.setAttribute('aria-label', t('Toggle task', '切换任务状态'));
    applyTaskToggleState(button, checked);
    return button;
  }
  function canEditTasks(root) {
    if (!root || (typeof outputBusy !== 'undefined' && outputBusy) || (typeof closing !== 'undefined' && closing) || window.__mdPartialRender) return false;
    if (typeof isSource !== 'undefined' && isSource) return false;
    return root.getAttribute('contenteditable') === 'true';
  }
  function notifyTaskMutation() {
    if (typeof markRenderedContentEdited === 'function') {
      markRenderedContentEdited();
    } else {
      renderedDirty = true;
      setDirty(true);
      schedulePythonSync(typeof PYTHON_SYNC_DEBOUNCE_MS === 'number' ? PYTHON_SYNC_DEBOUNCE_MS : 700);
      if (typeof dismissWelcomeOverlay === 'function') dismissWelcomeOverlay();
    }
    if (typeof ensureTurndown === 'function') void ensureTurndown();
    if (window.formatToolbar && typeof formatToolbar.refresh === 'function') formatToolbar.refresh();
  }
  function updateBaselineBlockForNode(root, node) {
    if (!baselineChildren || !root || !node) return;
    let top = node;
    while (top && top.parentNode !== root) top = top.parentNode;
    if (!top) return;
    const idx = Array.prototype.indexOf.call(root.childNodes, top);
    if (idx >= 0 && idx < baselineChildren.length) baselineChildren[idx] = serializeTopNode(top);
  }
  function toggleTaskBox(box, root) {
    if (!box || !root || !root.contains(box) || !canEditTasks(root)) return false;
    ensureHistorySession();
    flushBurst();
    if (root.id === 'content') ensureBaseline(root);
    const prev = box.getAttribute('aria-checked') === 'true';
    const next = !prev;
    const index = Array.prototype.indexOf.call(root.querySelectorAll('.task-toggle'), box);
    applyTaskToggleState(box, next);
    if (root.id === 'content') {
      updateBaselineBlockForNode(root, box);
      pushHistory({ kind: 'toggle', index, prev, next });
    }
    notifyTaskMutation();
    return true;
  }
  function recordDomMutation(fn) {
    const root = document.getElementById('content');
    if (!root || typeof fn !== 'function') return;
    ensureHistorySession();
    flushBurst();
    ensureBaseline(root);
    const before = baselineChildren.slice();
    const beforeSel = captureSelection(root) || lastSelection;
    applyingHistory = true;
    try {
      fn(root);
    } finally {
      applyingHistory = false;
    }
    const after = snapshotChildren(root);
    const afterSel = captureSelection(root);
    const diff = diffChildren(before, after);
    if (diff) {
      diff.beforeSel = beforeSel;
      diff.afterSel = afterSel;
      pushHistory(diff);
      baselineChildren = after;
    }
    lastSelection = afterSel;
    notifyTaskMutation();
  }
  function canUndo() {
    ensureHistorySession();
    return undoStack.length > 0 || !!openBurst;
  }
  function canRedo() {
    ensureHistorySession();
    return redoStack.length > 0;
  }
  function undoStep() {
    const root = document.getElementById('content');
    if (!canEditTasks(root)) return false;
    ensureHistorySession();
    flushBurst();
    if (!undoStack.length) return false;
    const entry = undoStack.pop();
    redoStack.push(entry);
    applyingHistory = true;
    try {
      if (entry.kind === 'toggle') {
        const box = root.querySelectorAll('.task-toggle')[entry.index];
        if (box) {
          applyTaskToggleState(box, entry.prev);
          updateBaselineBlockForNode(root, box);
        }
      } else if (entry.kind === 'blocks') {
        applyBlockDiff(root, entry.start, entry.afterSlice.length, entry.beforeSlice);
        if (entry.beforeSel) restoreSelection(root, entry.beforeSel);
      }
    } finally {
      applyingHistory = false;
    }
    lastSelection = captureSelection(root);
    notifyTaskMutation();
    return true;
  }
  function redoStep() {
    const root = document.getElementById('content');
    if (!canEditTasks(root)) return false;
    ensureHistorySession();
    if (!redoStack.length) return false;
    const entry = redoStack.pop();
    undoStack.push(entry);
    applyingHistory = true;
    try {
      if (entry.kind === 'toggle') {
        const box = root.querySelectorAll('.task-toggle')[entry.index];
        if (box) {
          applyTaskToggleState(box, entry.next);
          updateBaselineBlockForNode(root, box);
        }
      } else if (entry.kind === 'blocks') {
        applyBlockDiff(root, entry.start, entry.beforeSlice.length, entry.afterSlice);
        if (entry.afterSel) restoreSelection(root, entry.afterSel);
      }
    } finally {
      applyingHistory = false;
    }
    lastSelection = captureSelection(root);
    notifyTaskMutation();
    return true;
  }
  function recordNativeInput(root, e) {
    if (applyingHistory || composing) return;
    if (e && (e.inputType === 'historyUndo' || e.inputType === 'historyRedo')) return;
    if (!ensureBaseline(root)) return;
    const cat = inputCategory(e);
    const now = Date.now();
    const after = snapshotChildren(root);
    const afterSel = captureSelection(root);
    if (openBurst && (cat === 'atomic' || openBurst.category !== cat || now - openBurst.lastTime > BURST_GAP_MS)) {
      flushBurst();
    }
    if (!openBurst) {
      openBurst = {
        before: baselineChildren.slice(),
        beforeSel: lastSelection,
        after,
        afterSel,
        category: cat,
        lastTime: now,
      };
    } else {
      openBurst.after = after;
      openBurst.afterSel = afterSel;
      openBurst.lastTime = now;
    }
    if (cat === 'atomic') {
      flushBurst();
    }
    lastSelection = afterSel;
    if (window.formatToolbar && typeof formatToolbar.refresh === 'function') formatToolbar.refresh();
  }
  function installTaskDelegation(root) {
    if (!root || root.id !== 'content' || delegatedRoots.has(root)) return;
    delegatedRoots.add(root);
    root.addEventListener('mousedown', e => {
      if (e.target && e.target.closest && e.target.closest('.task-toggle') && canEditTasks(root)) {
        e.preventDefault();
      }
    });
    root.addEventListener('click', e => {
      const box = e.target && e.target.closest ? e.target.closest('.task-toggle') : null;
      if (!box || !root.contains(box)) return;
      e.preventDefault();
      e.stopPropagation();
      toggleTaskBox(box, root);
    });
    root.addEventListener('compositionstart', () => {
      composing = true;
      ensureBaseline(root);
      if (!openBurst) lastSelection = captureSelection(root);
    });
    root.addEventListener('compositionend', () => {
      composing = false;
      if (!ensureBaseline(root)) return;
      const after = snapshotChildren(root);
      const afterSel = captureSelection(root);
      if (!openBurst) {
        openBurst = {
          before: baselineChildren.slice(),
          beforeSel: lastSelection,
          after,
          afterSel,
          category: 'insert',
          lastTime: Date.now(),
        };
      } else {
        openBurst.after = after;
        openBurst.afterSel = afterSel;
        openBurst.lastTime = Date.now();
      }
      flushBurst();
      lastSelection = afterSel;
      if (window.formatToolbar && typeof formatToolbar.refresh === 'function') formatToolbar.refresh();
    });
    root.addEventListener('beforeinput', e => {
      if (!canEditTasks(root)) return;
      if (e.inputType === 'historyUndo') {
        if (undoStep()) e.preventDefault();
        return;
      }
      if (e.inputType === 'historyRedo') {
        if (redoStep()) e.preventDefault();
        return;
      }
      if (!openBurst && !composing) {
        lastSelection = captureSelection(root);
      }
    }, true);
    root.addEventListener('input', e => {
      recordNativeInput(root, e);
    });
    if (!selectionListenerInstalled) {
      selectionListenerInstalled = true;
      document.addEventListener('selectionchange', () => {
        if (applyingHistory || composing || openBurst) return;
        const content = document.getElementById('content');
        if (!content || !canEditTasks(content)) return;
        const captured = captureSelection(content);
        if (captured) lastSelection = captured;
      });
    }
    if (!historyKeyListenerInstalled) {
      historyKeyListenerInstalled = true;
      document.addEventListener('keydown', e => {
        if ((typeof isSource !== 'undefined' && isSource) || e.isComposing) return;
        const key = (e.key || '').toLowerCase();
        const isZ = (e.metaKey || e.ctrlKey) && !e.altKey && key === 'z';
        const isY = e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey && key === 'y';
        if (!isZ && !isY) return;
        const content = document.getElementById('content');
        const active = document.activeElement;
        const inForeignField = active && active.closest && active.closest('input, textarea, .frontmatter-body');
        if (inForeignField || !canEditTasks(content)) return;
        const isRedo = isY || e.shiftKey;
        if (isRedo ? redoStep() : undoStep()) {
          e.preventDefault();
          e.stopImmediatePropagation();
        }
      }, true);
    }
  }
  function decorate(root,markdown){
    installTaskDelegation(root);
    for(const pre of root.querySelectorAll('pre:not(.frontmatter-body)')){
      if(pre.querySelector('.code-copy-btn'))continue;
      const button=document.createElement('button');button.type='button';button.className='code-copy-btn';button.contentEditable='false';
      const icon=d=>'<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+d+'</svg>';
      const copyIcon=icon('<rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M5 15V6.5A2.5 2.5 0 0 1 7.5 4H15"/>'),doneIcon=icon('<path d="M5 12.5l4.5 4.5L19 7.5"/>');
      button.innerHTML=copyIcon;button.title=t('Copy code','复制代码');button.setAttribute('aria-label',t('Copy code','复制代码'));
      button.addEventListener('click',async e=>{e.preventDefault();e.stopPropagation();if(await copyTextToClipboard(pre.querySelector('code')?.textContent||'')){button.innerHTML=doneIcon;button.classList.add('done');button.title=t('Copied','已复制');setTimeout(()=>{button.innerHTML=copyIcon;button.classList.remove('done');button.title=t('Copy code','复制代码');},1500);}});pre.append(button);
    }
    if(window.Folding)Folding.decorate(root);
    const positions=tasks(markdown);let index=0;
    if(root.querySelectorAll('li[data-task]:not(.markdown-alert li):not(.footnotes li)').length===positions.length){
      for(const li of root.querySelectorAll('li[data-task]')){
        if(li.closest('.markdown-alert,.footnotes'))continue;
        const target=li.firstElementChild?.tagName==='P'?li.firstElementChild:li;
        const text=[...target.childNodes].find(n=>n.nodeType===3&&/^\[[ xX]\]\s/.test(n.textContent));
        if(!text)continue;
        const task=positions[index++];if(!task)continue;
        text.textContent=text.textContent.replace(/^\[[ xX]\]\s*/,'');
        const button=createTaskToggle(task.checked);
        text.before(button);
      }
    }
    remoteBar(root);
    if(root && root.id === 'content') syncBaseline(root);
  }
  function reset(){allowedDocument=null;resetHistory();}
  function loadRemote(root){
    for(const img of root.querySelectorAll('img[data-remote-src],img[data-remote-srcset],source[data-remote-srcset]')){
      const src=img.dataset.remoteSrc;
      if(src&&/^(?:https?:|\/\/)/i.test(src)&&MarkdownPipeline.safeURL(src.startsWith('//')?'https:'+src:src,true))img.setAttribute('src',src.startsWith('//')?'https:'+src:src);
      const candidates=(img.dataset.remoteSrcset||'').split(',').map(value=>value.trim()).filter(Boolean);
      if(candidates.length&&candidates.every(value=>/^(?:https?:\/\/|\/\/)[^\s,]+(?:\s+(?:\d+(?:\.\d+)?x|\d+w))?$/.test(value)))img.setAttribute('srcset',candidates.map(value=>value.startsWith('//')?'https:'+value:value).join(', '));
    }
    root.querySelector('.remote-image-bar')?.remove();
  }
  function remoteBar(root){
    const images=root.querySelectorAll('img[data-remote-src],img[data-remote-srcset]');if(!images.length)return;
    if(appSettings.remote_images==='always'||allowedDocument===documentSession.id){loadRemote(root);return;}
    if(appSettings.remote_images==='never')return;
    const bar=document.createElement('div');bar.className='remote-image-bar';bar.contentEditable='false';bar.textContent=t('Remote images: {count}. Loading reveals this visit to the remote server.','远程图片：{count} 张。加载后对方服务器会知道此次访问。').replace('{count}',images.length);
    for(const [title,always] of [[t('Load','加载'),false],[t('Always load','总是加载'),true]]){const button=document.createElement('button');button.textContent=title;button.addEventListener('click',async()=>{if(always){const result=await Bridge.call('set_settings',{remote_images:'always'});if(!result.success)return;appSettings=result.settings;}allowedDocument=documentSession.id;loadRemote(root);});bar.append(button);}root.prepend(bar);
  }
  async function beforeOutput(kind){
    if(kind==='html'||appSettings.remote_images==='never')return;
    const root=document.getElementById('content');
    if((root.querySelector('img[data-remote-src]:not([src])')||root.querySelector('img[data-remote-srcset]:not([srcset])'))&&window.confirm(t('Load remote images for output? The remote server will learn about this visit.','输出包含未加载的远程图片。是否加载？对方服务器将获知此次访问。'))){allowedDocument=documentSession.id;loadRemote(root);}
  }
  function resetOpeningView() {
    // A resident window can still have a caret, fragment and scroll offset
    // belonging to the previous document. Drop them before replacing its DOM.
    const active = document.activeElement;
    if (active && (active.closest('#page') || active.closest('.toc-sidebar'))) active.blur();
    window.getSelection()?.removeAllRanges();
    try { history.replaceState(null, '', location.pathname + location.search); } catch (e) {}
    const scroller = document.querySelector('.scroll-wrap');
    scroller.scrollTop = 0;
    scroller.scrollLeft = 0;
    return scroller;
  }
  function presentWhenReady(callback) {
    let presented = false;
    const present = () => { if (!presented) { presented = true; callback(); } };
    // Hidden WKWebViews can pause animation frames. The timer must be able to
    // show a prepared native window without waiting for a scroll or focus.
    requestAnimationFrame(present);
    setTimeout(present, 60);
  }
  // Reload positions are transient: never persist document text in preferences.
  const positionBlocks = 'h1,h2,h3,h4,h5,h6,p,pre,li,blockquote,.table-wrap,.math-block,.mermaid-diagram';
  function reloadPositionBlocks() {
    return [...document.getElementById('content').querySelectorAll(positionBlocks)]
      .filter(block => !block.closest('[data-render-only]'));
  }
  function captureReloadPosition(sourceMode) {
    const scroller = document.querySelector('.scroll-wrap');
    const position = {ratio: scroller.scrollTop / Math.max(1, scroller.scrollHeight - scroller.clientHeight)};
    if (!scroller.scrollTop || sourceMode) return position;
    const top = scroller.getBoundingClientRect().top;
    const blocks = reloadPositionBlocks();
    let target, box;
    for (const block of blocks) {
      const rect = block.getBoundingClientRect();
      if (!rect.height || rect.bottom <= top) continue;
      if (!target || (rect.top <= top && rect.height < box.height)) { target = block; box = rect; }
      if (rect.top > top && target) break;
    }
    if (target) {
      const text = target.textContent;
      const matches = blocks.filter(block => block.tagName === target.tagName && block.textContent === text);
      position.anchor = {tag: target.tagName, text, occurrence: matches.indexOf(target), offset: box.top - top};
    }
    return position;
  }
  function restoreReloadPosition(position) {
    const scroller = document.querySelector('.scroll-wrap');
    const anchor = position.anchor;
    if (anchor) {
      const matches = reloadPositionBlocks()
        .filter(block => block.tagName === anchor.tag && block.textContent === anchor.text);
      const target = matches[anchor.occurrence];
      if (target) {
        scroller.scrollTop += target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - anchor.offset;
        return;
      }
    }
    scroller.scrollTop = position.ratio * Math.max(0, scroller.scrollHeight - scroller.clientHeight);
  }
  return {tasks,decorate,reset,resetHistory,syncBaseline,createTaskToggle,toggleTaskBox,recordDomMutation,canUndo,canRedo,undoStep,redoStep,canUndoTask:canUndo,canRedoTask:canRedo,undoTaskStep:undoStep,redoTaskStep:redoStep,beforeOutput,resetOpeningView,presentWhenReady,captureReloadPosition,restoreReloadPosition};
})();
