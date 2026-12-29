const { test, expect } = require('@playwright/test');
test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function');
  await page.evaluate(() => {
    window.pywebview = { api: { set_dirty() {}, startup_ready() {}, document_presented() {}, sync_native_chrome() {} } };
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
});
test('native reading is read-only, explicit editing keeps the sidebar and clean source', async ({ page }) => {
  await page.evaluate(() => loadContent('/tmp/native.md', '# Title\n\nOriginal **words**.\n', 660, false, false));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await page.locator('#content p').first().click();
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeHidden();
  const sidebar = await page.locator('#tocSidebar').getAttribute('class');
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');
  await expect(page.locator('.native-edit-tabs')).toBeVisible();
  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();
  await expect(page.locator('#textarea')).toHaveValue('# Title\n\nOriginal **words**.\n');
  expect(await page.evaluate(() => NativeChrome.snapshot().editing)).toBe(true);
  await expect(page.locator('.native-edit-done')).toHaveCount(0);
  await page.evaluate(() => NativeChrome.performAction('edit'));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  expect(await page.locator('#tocSidebar').getAttribute('class')).toBe(sidebar);
  expect(await page.evaluate(() => isDirty)).toBe(false);
});
test('new blank documents edit immediately; Cmd+E enters source and Escape returns to reading', async ({ page }) => {
  await page.evaluate(() => loadContent('Untitled.md', '', 660, false, false));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');
  await page.evaluate(() => loadContent('/tmp/native.md', '# Existing\n\nText.', 660, false, false));
  await page.keyboard.press('Meta+e');
  await expect(page.locator('#source')).toBeVisible();
  expect(await page.evaluate(() => NativeChrome.snapshot().editing)).toBe(true);
  await page.keyboard.press('Escape');
  await expect(page.locator('#source')).toBeHidden();
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
});
test('legacy shell retains its existing editable preview', async ({ page }) => {
  await page.evaluate(() => { document.body.classList.remove('native-chrome'); delete document.documentElement.dataset.nativeChrome; });
  await page.evaluate(() => loadContent('/tmp/legacy.md', '# Legacy\n\nText.', 720, false, false));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'true');
  await expect(page.locator('.native-edit-tabs')).toBeHidden();
});
test('Edit/Source share the single 42px formatting row on the right in both modes', async ({ page }) => {
  await page.setViewportSize({ width: 1080, height: 720 });
  await page.evaluate(() => loadContent('/tmp/native.md', '# Title\n\nBody text.\n', 660, false, false));
  await page.evaluate(() => NativeChrome.toggleEditing());
  const editBar = page.locator('.edit-bar:not(.source-bar)');
  const sourceBar = page.locator('.source-bar');
  const tabs = page.locator('.native-edit-tabs');
  await expect(editBar).toBeVisible();
  await expect(tabs).toBeVisible();
  await expect(editBar.locator('.edit-done[data-kind="done"]')).toBeHidden();

  const waitRow = async (barLocator) => {
    await expect.poll(async () => page.evaluate(([barSel, tabsSel]) => {
      const b = document.querySelector(barSel).getBoundingClientRect();
      const t = document.querySelector(tabsSel).getBoundingClientRect();
      return {
        bTop: Math.round(b.top), tTop: Math.round(t.top),
        bHeight: Math.round(b.height), tHeight: Math.round(t.height),
        noOverlap: b.right <= t.left + 1,
        rightAligned: Math.abs(t.right - window.innerWidth) <= 1,
      };
    }, [barLocator, '.native-edit-tabs'])).toEqual({
      bTop: 0, tTop: 0, bHeight: 42, tHeight: 42, noOverlap: true, rightAligned: true,
    });
  };

  await waitRow('.edit-bar:not(.source-bar)');
  await tabs.locator('[data-mode="source"]').click();
  await expect(sourceBar).toBeVisible();
  await expect(editBar).toBeHidden();
  await waitRow('.source-bar');
  await tabs.locator('[data-mode="edit"]').click();
  await expect(editBar).toBeVisible();
  await waitRow('.edit-bar:not(.source-bar)');
});
test('narrow viewport keeps same-row geometry and every formatting tool reachable', async ({ page }) => {
  await page.setViewportSize({ width: 520, height: 720 });
  await page.evaluate(() => loadContent('/tmp/native.md', '# Title\n\nNarrow paragraph.\n', 660, false, false));
  await page.evaluate(() => NativeChrome.toggleEditing());
  const editBar = page.locator('.edit-bar:not(.source-bar)');
  const tabs = page.locator('.native-edit-tabs');
  await expect(editBar).toBeVisible();
  await expect(tabs).toBeVisible();

  const checkNarrowReachability = async (barSel) => {
    await expect.poll(async () => page.evaluate((sel) => {
      const bar = document.querySelector(sel);
      const t = document.querySelector('.native-edit-tabs');
      const bRect = bar.getBoundingClientRect();
      const tRect = t.getBoundingClientRect();
      const first = bar.querySelector('[data-kind="insert"]');
      const last = bar.querySelector('[data-kind="quote"]');
      bar.scrollLeft = 0;
      const firstRect = first.getBoundingClientRect();
      bar.scrollLeft = bar.scrollWidth;
      const lastRect = last.getBoundingClientRect();
      return {
        sameRow: Math.round(bRect.top) === 0 && Math.round(tRect.top) === 0 && Math.round(bRect.height) === 42 && Math.round(tRect.height) === 42,
        noOverlap: bRect.right <= tRect.left + 1,
        scrollable: bar.scrollWidth > bar.clientWidth,
        firstVisible: firstRect.left >= bRect.left - 1 && firstRect.right <= bRect.right + 1,
        lastVisible: lastRect.left >= bRect.left - 1 && lastRect.right <= bRect.right + 1,
      };
    }, barSel)).toEqual({
      sameRow: true, noOverlap: true, scrollable: true, firstVisible: true, lastVisible: true,
    });
  };

  await checkNarrowReachability('.edit-bar:not(.source-bar)');
  await tabs.locator('[data-mode="source"]').click();
  await expect(page.locator('.source-bar')).toBeVisible();
  await checkNarrowReachability('.source-bar');
});
test('read-only modes (reading, readError, frozen) keep editing UI hidden and content locked', async ({ page }) => {
  await page.evaluate(() => loadContent('/tmp/err.md', '', 660, false, false, { readError: true }));
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);
  await expect(page.locator('.native-edit-tabs')).toBeHidden();
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeHidden();

  await page.evaluate(() => loadContent('/tmp/frozen.md', '# Frozen\n\nBody.\n', 660, false, false));
  await page.evaluate(() => { NativeChrome.setFrozen(true); NativeChrome.sync(); });
  await page.evaluate(() => NativeChrome.setMode('edit'));
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect(page.locator('#textarea')).toHaveJSProperty('readOnly', true);
  await expect(page.locator('.native-edit-tabs')).toBeHidden();
  await page.evaluate(() => { NativeChrome.setFrozen(false); NativeChrome.sync(); });
});

test('editing representation tabs support arrow keys and keep keyboard focus', async ({ page }) => {
  await page.evaluate(() => loadContent('/tmp/keyboard.md', '# Keyboard\n\nText.', 660, false, false));
  await page.evaluate(() => NativeChrome.toggleEditing());
  const edit = page.locator('.native-edit-tab[data-mode="edit"]');
  const source = page.locator('.native-edit-tab[data-mode="source"]');
  await edit.focus();
  await edit.press('ArrowRight');
  await expect(source).toBeFocused();
  await expect(source).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('#source')).toBeVisible();
  await source.press('Home');
  await expect(edit).toBeFocused();
  await expect(page.locator('#source')).toBeHidden();
  await expect(edit).toHaveAttribute('tabindex', '0');
  await expect(source).toHaveAttribute('tabindex', '-1');
  expect(await page.evaluate(() => isDirty)).toBe(false);
});

test('formatting row leaves the first outline entry unobscured', async ({ page }) => {
 await page.setViewportSize({width:1200,height:760});
 await page.evaluate(()=>loadContent('/tmp/outline.md','# Document\n\n## Section\n\nParagraph.',660,false,false));
 await page.evaluate(()=>{if(!document.body.classList.contains('has-toc'))toggleToc();});
 await page.evaluate(()=>NativeChrome.toggleEditing());
 const boxes=await page.evaluate(()=>({sidebar:document.getElementById('tocSidebar').getBoundingClientRect().toJSON(),toolbar:formatToolbar.bar.getBoundingClientRect().toJSON(),first:document.querySelector('#tocSidebar a').getBoundingClientRect().toJSON()}));
 expect(boxes.toolbar.left).toBeGreaterThanOrEqual(boxes.sidebar.right);
 expect(boxes.first.top).toBeGreaterThanOrEqual(0);
});

test('existing formatting toolbar command enters and leaves explicit editing',async({page})=>{
 await page.evaluate(()=>loadContent('/tmp/tools.md','# Tools\n\nOriginal.',660,false,false));
 const sidebar=await page.locator('#tocSidebar').getAttribute('class');
 await page.evaluate(()=>toggleFormatBar());
 await expect(page.locator('#content')).toHaveAttribute('contenteditable','true');
 await expect(page.locator('.native-edit-tabs')).toBeVisible();
 await page.evaluate(()=>toggleFormatBar());
 await expect(page.locator('#content')).toHaveAttribute('contenteditable','false');
 await expect(page.locator('.native-edit-tabs')).toBeHidden();
 expect(await page.locator('#tocSidebar').getAttribute('class')).toBe(sidebar);
 expect(await page.evaluate(()=>isDirty)).toBe(false);
});

test('quit freeze restores the native read-only or editing state after cancellation',async({page})=>{
 await page.evaluate(()=>loadContent('/tmp/frozen.md','# Frozen\n\nOriginal.',660,false,false));
 await page.evaluate(()=>{setQuitFrozen(true);setQuitFrozen(false);});
 await expect(page.locator('#content')).toHaveAttribute('contenteditable','false');
 await page.evaluate(()=>NativeChrome.setMode('source'));
 await page.evaluate(()=>setQuitFrozen(true));
 await expect(page.locator('#textarea')).toHaveJSProperty('readOnly',true);
 await page.evaluate(()=>setQuitFrozen(false));
 await expect(page.locator('#textarea')).toHaveJSProperty('readOnly',false);
 await expect(page.locator('#content')).toHaveAttribute('contenteditable','false');
 expect(await page.evaluate(()=>isDirty)).toBe(false);
});

test('editing controls follow document and preference language changes',async({page})=>{
 await page.evaluate(()=>loadContent('/tmp/localized.md','# 中文\n\n正文。',660,false,true));
 await page.evaluate(()=>NativeChrome.toggleEditing());
 await expect(page.locator('.native-edit-tab[data-mode="edit"]')).toHaveText('编辑');
 await expect(page.locator('.native-edit-tab[data-mode="source"]')).toHaveText('源码');
 await expect(page.locator('.native-edit-done')).toHaveCount(0);
 await page.evaluate(()=>{I18n.configure({locale:'en',messages:{}});applyStaticUiLanguage();});
 await expect(page.locator('.native-edit-tab[data-mode="edit"]')).toHaveText('Edit');
 await expect(page.locator('.native-edit-done')).toHaveCount(0);
});

test('insert link popover stays detached from edit bar and supports apply, remove, and escape',async({page})=>{
 await page.evaluate(()=>loadContent('/tmp/link-popover.md','Hello world paragraph.',660,false,false));
 await page.evaluate(()=>NativeChrome.toggleEditing());
 await page.evaluate(()=>{
  const p=document.querySelector('#content p');
  const range=document.createRange();
  range.selectNodeContents(p);
  const sel=getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
 });
 await page.locator('.edit-bar:not(.source-bar) button[data-kind="link"]').click();
 const popover=page.locator('.edit-link-popover');
 await expect(popover).toBeVisible();
 // Toolbar buttons must stay intact while the detached popover is open
 await expect(page.locator('.edit-bar:not(.source-bar) button[data-kind="bold"]')).toBeVisible();
 const input=popover.locator('input');
 await input.fill('https://example.com');
 await popover.locator('.edit-link-apply').click();
 await expect(popover).toHaveCount(0);
 await expect(page.locator('#content a')).toHaveAttribute('href','https://example.com');
 // Re-open on existing link and dismiss with Escape without unlinking
 await page.evaluate(()=>{
  const a=document.querySelector('#content a');
  const range=document.createRange();
  range.selectNodeContents(a);
  const sel=getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
 });
 await page.locator('.edit-bar:not(.source-bar) button[data-kind="link"]').click();
 await expect(popover).toBeVisible();
 await expect(popover.locator('.edit-link-remove')).toBeVisible();
 await popover.locator('input').press('Escape');
 await expect(popover).toHaveCount(0);
 await expect(page.locator('#content a')).toHaveAttribute('href','https://example.com');
 // Re-open and remove link
 await page.locator('.edit-bar:not(.source-bar) button[data-kind="link"]').click();
 await popover.locator('.edit-link-remove').click();
 await expect(popover).toHaveCount(0);
 await expect(page.locator('#content a')).toHaveCount(0);
});
