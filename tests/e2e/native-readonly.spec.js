const { test, expect } = require('@playwright/test');

const INITIAL_MD = '# Title\n\nOriginal **words**.\n';
const CLIPBOARD_MD = '## Pasted Heading\n\nPasted **snippet**.';

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && typeof pasteAsMarkdown === 'function');
  await page.evaluate((clip) => {
    window.__readClipboardCalls = 0;
    window.pywebview = {
      api: {
        set_dirty() {},
        startup_ready() {},
        document_presented() {},
        sync_native_chrome() {},
        read_clipboard() {
          window.__readClipboardCalls += 1;
          return { format: 'markdown', content: clip, plain: clip };
        },
      },
    };
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  }, CLIPBOARD_MD);
});

test('programmatic pasteAsMarkdown cannot mutate while native reading', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/native.md', md, 660, false, false), INITIAL_MD);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);

  const beforeText = await page.locator('#content').textContent();
  await page.evaluate(async () => {
    await pasteAsMarkdown();
  });

  await expect(page.locator('#content')).toHaveText(beforeText);
  await expect(page.locator('#content')).not.toContainText('Pasted Heading');
  await expect(page.locator('#textarea')).toHaveValue(INITIAL_MD);
  expect(await page.evaluate(() => window.__readClipboardCalls)).toBe(0);
  expect(await page.evaluate(() => isDirty)).toBe(false);
});

test('source editing pasteAsMarkdown still mutates source and keeps dirty state consistent', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/native.md', md, 660, false, false), INITIAL_MD);
  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', false);

  await page.evaluate(async () => {
    const ta = document.getElementById('textarea');
    ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);
    await pasteAsMarkdown();
  });

  const editedSource = await page.locator('#textarea').inputValue();
  expect(editedSource).toContain('## Pasted Heading');
  expect(editedSource).toContain('Pasted **snippet**.');
  expect(await page.evaluate(() => window.__readClipboardCalls)).toBe(1);
  expect(await page.evaluate(() => isDirty)).toBe(true);

  await page.evaluate(() => NativeChrome.setMode('edit'));
  await expect(page.locator('#content')).toContainText('Pasted Heading');
  await expect(page.locator('#content')).toContainText('Pasted snippet.');
  expect(await page.evaluate(() => isDirty)).toBe(true);
  await expect(page.locator('#textarea')).toHaveValue(editedSource);
});

test('legacy editable shell retains pasteAsMarkdown mutation and source consistency', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.remove('native-chrome');
    delete document.documentElement.dataset.nativeChrome;
  });
  await page.evaluate((md) => loadContent('/tmp/legacy.md', md, 720, false, false), INITIAL_MD);
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');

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
  await expect(page.locator('#content')).toContainText('Pasted snippet.');
  expect(await page.evaluate(() => window.__readClipboardCalls)).toBe(1);
  expect(await page.evaluate(() => isDirty)).toBe(true);

  await page.evaluate(() => toggleView());
  await expect(page.locator('#source')).toBeVisible();
  const legacySource = await page.locator('#textarea').inputValue();
  expect(legacySource).toContain('Pasted Heading');
  expect(legacySource).toContain('Pasted');
  expect(await page.evaluate(() => isDirty)).toBe(true);
});
