const { test, expect } = require('@playwright/test');

const INITIAL_MD = '# Initial Title\n\nOriginal **body**.\n';
const RELOADED_MD = '# Reloaded Title\n\nUpdated **body** from disk.\n';
const CLIPBOARD_MD = '## Pasted Heading\n\nPasted **snippet**.';

function installBridge(page, { reloadContent = RELOADED_MD, clipboard = CLIPBOARD_MD } = {}) {
  return page.evaluate(({ reloadContent, clipboard }) => {
    window.__readClipboardCalls = 0;
    window.__reloadCalls = [];
    window.pywebview = {
      api: {
        set_dirty() {},
        startup_ready() {},
        document_presented() {},
        sync_native_chrome() {},
        read_clipboard() {
          window.__readClipboardCalls += 1;
          return { format: 'markdown', content: clipboard, plain: clipboard };
        },
        reload_from_disk(id, revision) {
          window.__reloadCalls.push(['reload', id, revision]);
          return { success: true, content: reloadContent, candidateId: 'cand-1' };
        },
        ack_reload_from_disk(candidateId, id, revision) {
          window.__reloadCalls.push(['ack', candidateId, id, revision]);
          return { success: true };
        },
        finalize_reload_from_disk(candidateId, id, revision) {
          window.__reloadCalls.push(['finalize', candidateId, id, revision]);
          return { success: true };
        },
      },
    };
  }, { reloadContent, clipboard });
}

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && typeof reloadFromDisk === 'function' && typeof pasteAsMarkdown === 'function');
  await installBridge(page);
});

test('native reading reload remains readonly and menu paste cannot mutate', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
  await page.evaluate((md) => loadContent('/tmp/native-read.md', md, 660, false, false), INITIAL_MD);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);

  const reloaded = await page.evaluate(() => reloadFromDisk());
  expect(reloaded).toBe(true);
  await expect(page.locator('#content h1')).toHaveText('Reloaded Title');
  await expect(page.locator('#textarea')).toHaveValue(RELOADED_MD);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);
  expect(await page.evaluate(() => NativeChrome.snapshot().editing)).toBe(false);

  const beforeText = await page.locator('#content').textContent();
  await page.evaluate(() => pasteAsMarkdown());
  await expect(page.locator('#content')).toHaveText(beforeText);
  await expect(page.locator('#content')).not.toContainText('Pasted Heading');
  await expect(page.locator('#textarea')).toHaveValue(RELOADED_MD);
  expect(await page.evaluate(() => window.__readClipboardCalls)).toBe(0);
  expect(await page.evaluate(() => isDirty)).toBe(false);
  expect(await page.evaluate(() => window.__reloadCalls.map((c) => c[0]))).toEqual(['reload', 'ack', 'finalize']);
});

test('native editing reload remains editable', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
  await page.evaluate((md) => loadContent('/tmp/native-edit.md', md, 660, false, false), INITIAL_MD);
  await page.evaluate(() => NativeChrome.setMode('edit'));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', false);

  const reloaded = await page.evaluate(() => reloadFromDisk());
  expect(reloaded).toBe(true);
  await expect(page.locator('#content h1')).toHaveText('Reloaded Title');
  await expect(page.locator('#textarea')).toHaveValue(RELOADED_MD);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', false);
  expect(await page.evaluate(() => NativeChrome.snapshot().editing)).toBe(true);
  expect(await page.evaluate(() => isDirty)).toBe(false);
});

test('native source editing reload keeps source writable and preview readonly', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
  await page.evaluate((md) => loadContent('/tmp/native-source.md', md, 660, false, false), INITIAL_MD);
  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', false);

  const reloaded = await page.evaluate(() => reloadFromDisk());
  expect(reloaded).toBe(true);
  await expect(page.locator('#textarea')).toHaveValue(RELOADED_MD);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', false);
  expect(await page.evaluate(() => NativeChrome.snapshot().mode)).toBe('source');
});

test('native frozen and readError states stay noneditable after reload', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
  await page.evaluate((md) => loadContent('/tmp/native-frozen.md', md, 660, false, false), INITIAL_MD);
  await page.evaluate(() => {
    NativeChrome.setMode('edit');
    NativeChrome.setFrozen(true);
    NativeChrome.sync();
  });
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);

  expect(await page.evaluate(() => reloadFromDisk())).toBe(true);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);

  await page.evaluate(() => {
    NativeChrome.setFrozen(false);
    loadContent('/tmp/native-err.md', '', 660, false, false, { readError: 'Permission denied' });
  });
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);

  expect(await page.evaluate(() => reloadFromDisk())).toBe(true);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);
});

test('late native activation preserves readError guard', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.remove('native-chrome');
    delete document.documentElement.dataset.nativeChrome;
  });
  await page.evaluate(() => loadContent('/tmp/late-err.md', 'Unreadable placeholder text', 660, false, false, { readError: 'Permission denied' }));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);

  await page.evaluate(async () => {
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
    await Promise.resolve();
  });
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);

  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);
  expect(await page.evaluate(() => NativeChrome.snapshot().editing)).toBe(false);

  expect(await page.evaluate(() => reloadFromDisk())).toBe(true);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);
});

test('late native activation clears prior readError after a subsequent clean load', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.remove('native-chrome');
    delete document.documentElement.dataset.nativeChrome;
  });
  await page.evaluate(() => loadContent('/tmp/late-err.md', '', 660, false, false, { readError: 'Permission denied' }));
  await page.evaluate((md) => loadContent('/tmp/late-ok.md', md, 660, false, false), INITIAL_MD);

  await page.evaluate(async () => {
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
    await Promise.resolve();
  });
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', false);
});

test('legacy shell reload remains editable and unaffected', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.remove('native-chrome');
    delete document.documentElement.dataset.nativeChrome;
  });
  await page.evaluate((md) => loadContent('/tmp/legacy.md', md, 720, false, false), INITIAL_MD);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');

  const reloaded = await page.evaluate(() => reloadFromDisk());
  expect(reloaded).toBe(true);
  await expect(page.locator('#content h1')).toHaveText('Reloaded Title');
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', false);

  await page.evaluate(async () => {
    const content = document.getElementById('content');
    content.focus();
    const range = document.createRange();
    range.selectNodeContents(content);
    range.collapse(false);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    await pasteAsMarkdown();
  });
  await expect(page.locator('#content')).toContainText('Pasted Heading');
  expect(await page.evaluate(() => window.__readClipboardCalls)).toBe(1);
  expect(await page.evaluate(() => isDirty)).toBe(true);
});

test('failed finalize_reload_from_disk keeps native reading state locked', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
    pywebview.api.finalize_reload_from_disk = () => ({ success: false, conflict: true });
  });
  await page.evaluate((md) => loadContent('/tmp/native-conflict.md', md, 660, false, false), INITIAL_MD);
  const reloaded = await page.evaluate(() => reloadFromDisk());
  expect(reloaded).toBe(false);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);
});
