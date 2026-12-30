const assert = require('node:assert/strict');
const { createApp } = require('./helpers');

(async () => {
  const app = await createApp();
  const w = app.w;
  try {
    await app.load('alpha alpha');
    const content = w.document.getElementById('content');
    w.openFindBar();
    w.document.getElementById('findInput').value = 'alpha';
    w.doFind();
    content.setAttribute('contenteditable', 'false');
    assert.equal(w.NativeFind.snapshot().canReplace, false);
    assert.equal(w.NativeFind.replaceAll('omega'), false);
    w.document.querySelector('.replace-action[data-replace-all="true"]').click();
    assert.match(content.textContent, /alpha alpha/);
    let saved = 0;
    w.pywebview.api.save_image_asset = () => { saved++; return { success: true, path: 'image.png' }; };
    const paste = new w.Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(paste, 'clipboardData', { value: { getData: () => '', items: [{ kind: 'file', type: 'image/png', getAsFile: () => new w.File(['x'], 'x.png', { type: 'image/png' }) }] } });
    content.dispatchEvent(paste);
    await new Promise(resolve => setTimeout(resolve, 30));
    assert.equal(saved, 0);
    assert.equal(w.document.getElementById('source').classList.contains('visible'), false);

    await app.load('alpha');
    const p = content.querySelector('p');
    p.innerHTML = 'alpha <span contenteditable="false">alpha</span>';
    w.document.getElementById('findInput').value = 'alpha';
    w.doFind();
    w.NativeFind.replaceAll('omega');
    assert.equal(p.querySelector('span').textContent, 'alpha');
    assert.match(p.textContent, /^omega alpha/);

    p.innerHTML = 'left<span contenteditable="false">hidden</span>right';
    w.document.getElementById('findInput').value = 'leftright';
    w.doFind();
    w.NativeFind.replaceAll('oops');
    assert.equal(p.textContent, 'lefthiddenright');

    p.innerHTML = '<span contenteditable="false">alpha</span> alpha';
    w.document.getElementById('findInput').value = 'alpha';
    w.doFind();
    w.NativeFind.replaceOne('oops');
    assert.equal(p.querySelector('span').textContent, 'alpha');

    p.innerHTML = 'alpha';
    w.document.getElementById('findInput').value = 'alpha';
    w.doFind();
    let command = 0;
    w.document.execCommand = (name, _ui, text) => {
      assert.equal(name, 'insertText'); command++;
      const range = w.getSelection().getRangeAt(0);
      range.deleteContents(); range.insertNode(w.document.createTextNode(text));
      return true;
    };
    w.NativeFind.replaceOne('omega');
    assert.equal(command, 1);
    assert.equal(p.textContent, 'omega');
    delete w.document.execCommand;
    p.textContent = 'before after';
    const imageRange = w.document.createRange();
    imageRange.setStart(p.firstChild, 7); imageRange.collapse(true);
    w.getSelection().removeAllRanges(); w.getSelection().addRange(imageRange);
    await w.EditorFeatures.image(new w.File(['x'], 'x.png', { type: 'image/png' }));
    assert.equal(saved, 1);
    assert.ok(p.querySelector('img'), 'rendered image is inserted at the captured caret');
    assert.match(p.innerHTML, /^before <img[^>]*>after$/);
    assert.equal(p.textContent, 'before after');
    assert.equal(w.document.getElementById('source').classList.contains('visible'), false);
    await app.load('abcdef', '/tmp/source.md');
    await w.toggleView();
    const textarea = w.document.getElementById('textarea');
    textarea.setSelectionRange(2, 2);
    let finishSave, startedSave;
    const started = new Promise(resolve => { startedSave = resolve; });
    w.pywebview.api.save_image_asset = () => { startedSave(); return new Promise(resolve => { finishSave = resolve; }); };
    w.document.execCommand = (name, _ui, text) => {
      assert.equal(name, 'insertText');
      textarea.setRangeText(text, textarea.selectionStart, textarea.selectionEnd, 'end');
      return true;
    };
    const pending = w.EditorFeatures.image(new w.File(['x'], 'x.png', { type: 'image/png' }));
    await started;
    textarea.setSelectionRange(6, 6);
    finishSave({ success: true, path: 'image.png' });
    await pending;
    assert.match(textarea.value, /^ab\n!\[x\.png\]\(image\.png\)\ncdef$/);

    await app.load('first', '/tmp/first.md', false, { documentId: 'same-id' });
    if (!w.document.getElementById('source').classList.contains('visible')) await w.toggleView();
    textarea.setSelectionRange(0, 0);
    let startStale, finishStale;
    const staleStarted = new Promise(resolve => { startStale = resolve; });
    w.pywebview.api.save_image_asset = () => { startStale(); return new Promise(resolve => { finishStale = resolve; }); };
    const stale = w.EditorFeatures.image(new w.File(['x'], 'x.png', { type: 'image/png' }));
    await staleStarted;
    await app.load('second', '/tmp/first.md', false, { documentId: 'same-id' });
    finishStale({ success: true, path: 'image.png' });
    await stale;
    assert.equal(textarea.value, 'second');
    console.log('编辑只读边界、不可编辑区域和浏览器编辑命令断言通过');
  } finally { app.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
