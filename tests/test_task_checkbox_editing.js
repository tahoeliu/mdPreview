const assert = require('node:assert/strict');
const { createApp } = require('./helpers');

(async () => {
  const a = await createApp();
  try {
    const w = a.w;
    const doc = w.document;

    // 1. Edit body text -> first click on task immediately toggles without re-render or "Toggle again"
    const initial = 'Hello world\n\n- [ ] Task **bold** and [link](https://example.com)\n  - [ ] Nested child\n- [x] Done item';
    await a.load(initial, '/tmp/tasks.md');
    const root = doc.getElementById('content');
    const p = root.querySelector('p');
    const firstBox = root.querySelectorAll('.task-toggle')[0];

    // Simulate a native text edit on <p>
    p.textContent = 'Hello world edited';
    root.dispatchEvent(new w.Event('input', { bubbles: true }));

    firstBox.click();
    assert.equal(root.querySelectorAll('.task-toggle')[0], firstBox, 'clicking task must not rebuild #content DOM');
    assert.equal(firstBox.getAttribute('aria-checked'), 'true', 'first click after body edit must toggle immediately');
    assert.equal(firstBox.dataset.taskMarker, '[x] ');
    assert.ok(!(doc.getElementById('status')?.textContent || '').includes('Toggle again'), 'must not ask user to toggle again');
    assert.match(w.getCurrentMarkdown(), /Hello world edited/);
    assert.match(w.getCurrentMarkdown(), /- \[x\] Task \*\*bold\*\* and \[link\]\(https:\/\/example\.com\)/);

    // 2. Undo task toggle preserves body edit; redo restores task toggle
    assert.equal(w.ReadingFeatures.canUndoTask(), true);
    assert.equal(w.ReadingFeatures.undoTaskStep(), true);
    assert.equal(firstBox.getAttribute('aria-checked'), 'false');
    assert.equal(p.textContent, 'Hello world edited', 'undoing task must keep body edit');
    assert.equal(w.ReadingFeatures.canRedoTask(), true);
    assert.equal(w.ReadingFeatures.redoTaskStep(), true);
    assert.equal(firstBox.getAttribute('aria-checked'), 'true');
    assert.equal(p.textContent, 'Hello world edited');

    // 3. Repeated toggle on same task (on -> off -> on) and nested task
    firstBox.click(); // true -> false
    assert.equal(firstBox.getAttribute('aria-checked'), 'false');
    const nestedBox = root.querySelectorAll('.task-toggle')[1];
    nestedBox.click(); // false -> true
    assert.equal(nestedBox.getAttribute('aria-checked'), 'true');
    assert.match(w.getCurrentMarkdown(), /- \[ \] Task \*\*bold\*\* and \[link\]\(https:\/\/example\.com\)/);
    assert.match(w.getCurrentMarkdown(), /  - \[x\] Nested child/);

    // Undo nested, undo firstBox toggle, redo both
    assert.equal(w.ReadingFeatures.undoTaskStep(), true);
    assert.equal(nestedBox.getAttribute('aria-checked'), 'false');
    assert.equal(w.ReadingFeatures.undoTaskStep(), true);
    assert.equal(firstBox.getAttribute('aria-checked'), 'true');
    assert.equal(w.ReadingFeatures.redoTaskStep(), true);
    assert.equal(firstBox.getAttribute('aria-checked'), 'false');
    assert.equal(w.ReadingFeatures.redoTaskStep(), true);
    assert.equal(nestedBox.getAttribute('aria-checked'), 'true');

    // 4. Switch to Source verifies exact Markdown round-trip
    await w.toggleView();
    assert.equal(doc.getElementById('content').classList.contains('hidden'), true);
    const taVal = doc.getElementById('textarea').value;
    assert.match(taVal, /Hello world edited/);
    assert.match(taVal, /- \[ \] Task \*\*bold\*\* and \[link\]\(https:\/\/example\.com\)/);
    assert.match(taVal, /  - \[x\] Nested child/);
    assert.match(taVal, /- \[x\] Done item/);

    // 5. Read-only reading mode (native-chrome) must not toggle or mark dirty
    doc.body.classList.add('native-chrome');
    doc.documentElement.dataset.nativeChrome = 'true';
    await a.load('- [ ] Readonly task', '/tmp/readonly.md');
    const roBox = root.querySelector('.task-toggle');
    assert.equal(root.getAttribute('contenteditable'), 'false');
    roBox.click();
    assert.equal(roBox.getAttribute('aria-checked'), 'false', 'read-only click must not toggle');
    assert.equal(w.NativeChrome.snapshot().dirty, false, 'read-only click must not dirty document');

    // 6. Document switch must clear task history (no cross-document undo leak)
    await w.NativeChrome.setMode('edit');
    roBox.click();
    assert.equal(roBox.getAttribute('aria-checked'), 'true');
    assert.equal(w.ReadingFeatures.canUndoTask(), true);
    await a.load('- [ ] Second document task', '/tmp/second.md');
    await w.NativeChrome.setMode('edit');
    assert.equal(w.ReadingFeatures.canUndoTask(), false, 'switching document must clear prior task history');
    assert.equal(w.ReadingFeatures.undoTaskStep(), false);

    // 7. Interleaved sequence: body edit 1 -> toggle t0 -> body edit 2 -> toggle t1 -> 4 undos -> 4 redos
    await a.load('Hello\n\n- [ ] Alpha\n- [ ] Beta', '/tmp/interleaved.md');
    await w.NativeChrome.setMode('edit');
    const ip = root.querySelector('p');
    const it0 = root.querySelectorAll('.task-toggle')[0];
    const it1 = root.querySelectorAll('.task-toggle')[1];

    ip.textContent = 'Hello1';
    root.dispatchEvent(new w.Event('input', { bubbles: true }));
    it0.click();
    ip.textContent = 'Hello12';
    root.dispatchEvent(new w.Event('input', { bubbles: true }));
    it1.click();

    assert.equal(ip.textContent, 'Hello12');
    assert.equal(it0.getAttribute('aria-checked'), 'true');
    assert.equal(it1.getAttribute('aria-checked'), 'true');

    assert.equal(w.ReadingFeatures.undoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello12');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'true');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'false');

    assert.equal(w.ReadingFeatures.undoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello1');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'true');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'false');

    assert.equal(w.ReadingFeatures.undoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello1');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'false');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'false');

    assert.equal(w.ReadingFeatures.undoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'false');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'false');

    assert.equal(w.ReadingFeatures.redoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello1');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'false');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'false');

    assert.equal(w.ReadingFeatures.redoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello1');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'true');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'false');

    assert.equal(w.ReadingFeatures.redoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello12');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'true');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'false');

    assert.equal(w.ReadingFeatures.redoStep(), true);
    assert.equal(root.querySelector('p').textContent, 'Hello12');
    assert.equal(root.querySelectorAll('.task-toggle')[0].getAttribute('aria-checked'), 'true');
    assert.equal(root.querySelectorAll('.task-toggle')[1].getAttribute('aria-checked'), 'true');

    console.log('任务复选框编辑、嵌套/富文本回写、只读保护与跨文档隔离单测通过');
  } finally {
    a.close();
  }
})().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
