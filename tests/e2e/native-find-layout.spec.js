const { test, expect } = require('@playwright/test');

const SAMPLE_MD = [
  '# Alpha Heading',
  '',
  'First needle line with **bold** needle text.',
  '',
  '## Beta Heading',
  '',
  'Another needle appears here and one more needle here.',
  '',
  '### Gamma Heading',
  '',
  'Final needle paragraph.',
  '',
].join('\n');

async function setupNative(page, width) {
  await page.setViewportSize({ width, height: 720 });
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && typeof openFindBar === 'function');
  await page.evaluate((md) => {
    window.pywebview = { api: { set_dirty() {}, startup_ready() {}, document_presented() {}, sync_native_chrome() {} } };
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
    loadContent('/tmp/native-find.md', md, 660, false, false);
    const toc = document.getElementById('tocSidebar');
    if (toc) { toc.classList.remove('hidden'); document.body.classList.add('has-toc'); }
  }, SAMPLE_MD);
  await page.waitForTimeout(450);
}

async function measureFrame(page) {
  return page.evaluate(() => {
    const r = el => {
      if (!el) return null;
      const b = el.getBoundingClientRect();
      return { top: Math.round(b.top), left: Math.round(b.left), width: Math.round(b.width), height: Math.round(b.height) };
    };
    const toc = document.getElementById('tocSidebar');
    const editBar = document.querySelector('.edit-bar:not(.source-bar):not([hidden])');
    const sourceBar = document.querySelector('.source-bar:not([hidden])');
    const tabs = document.querySelector('.native-edit-tabs');
    return {
      scrollWrap: r(document.querySelector('.scroll-wrap')),
      page: r(document.getElementById('page')),
      toc: r(toc),
      tocPaddingTop: toc ? getComputedStyle(toc).paddingTop : null,
      editBar: editBar ? r(editBar) : null,
      sourceBar: sourceBar ? r(sourceBar) : null,
      tabs: tabs && !tabs.hidden ? r(tabs) : null,
    };
  });
}

async function assertControlsInsideBarAndViewport(page) {
  const result = await page.evaluate(() => {
    const bar = document.getElementById('findBar');
    const br = bar.getBoundingClientRect();
    const toc = document.getElementById('tocSidebar');
    const tocVisible = toc && !toc.classList.contains('hidden');
    const tocRight = tocVisible ? toc.getBoundingClientRect().right : 0;
    const controls = Array.from(bar.querySelectorAll('input, button')).filter(el => !el.hidden);
    const issues = [];
    for (const el of controls) {
      const er = el.getBoundingClientRect();
      if (er.width <= 0 || er.height <= 0) issues.push(`${el.id || el.className}: zero size`);
      if (er.left < br.left - 1) issues.push(`${el.id || el.className}: clipped left`);
      if (er.right > br.right + 1) issues.push(`${el.id || el.className}: clipped right`);
      if (er.top < br.top - 1) issues.push(`${el.id || el.className}: clipped top`);
      if (er.bottom > br.bottom + 1) issues.push(`${el.id || el.className}: clipped bottom`);
      if (er.right > window.innerWidth + 1) issues.push(`${el.id || el.className}: offscreen right`);
      if (er.left < -1) issues.push(`${el.id || el.className}: offscreen left`);
    }
    return {
      bar: { top: br.top, right: br.right, bottom: br.bottom, left: br.left, width: br.width, height: br.height },
      viewportWidth: window.innerWidth,
      tocRight,
      scrollOverflow: bar.scrollWidth > bar.clientWidth + 1,
      controlCount: controls.length,
      issues,
    };
  });
  expect(result.issues).toEqual([]);
  expect(result.scrollOverflow).toBe(false);
  expect(result.bar.right).toBeLessThanOrEqual(result.viewportWidth + 1);
  if (result.tocRight > 0) {
    expect(result.bar.left).toBeGreaterThanOrEqual(result.tocRight - 1);
  }
  return result;
}

for (const width of [680, 1200]) {
  test(`reading, rendered edit, and source modes keep frame stable with floating find at ${width}px`, async ({ page }) => {
    await setupNative(page, width);

    // 1. Reading mode
    const readingBefore = await measureFrame(page);
    await page.evaluate(() => openFindBar());
    await expect(page.locator('#findBar')).toHaveClass(/visible/);
    await expect(page.locator('#findInput')).toBeFocused();
    await page.locator('#findInput').fill('needle');
    await expect(page.locator('#findCount')).toHaveText('1/5');
    await page.waitForTimeout(260);
    const readingAfter = await measureFrame(page);
    expect(readingAfter).toEqual(readingBefore);

    const readingBar = await assertControlsInsideBarAndViewport(page);
    expect(readingBar.bar.width).toBeLessThan(width - 100);
    expect(readingBar.bar.top).toBeGreaterThanOrEqual(8);
    expect(readingBar.bar.top).toBeLessThanOrEqual(24);
    expect(readingBar.controlCount).toBe(4);
    await expect(page.locator('#replaceInput')).toBeHidden();
    await page.keyboard.press('Enter');
    await expect(page.locator('#findCount')).toHaveText('2/5');
    await page.keyboard.press('Escape');
    await expect(page.locator('#findBar')).not.toHaveClass(/visible/);

    // 2. Rendered edit mode
    await page.evaluate(() => NativeChrome.toggleEditing());
    await expect(page.locator('.edit-bar:not(.source-bar)')).toBeVisible();
    await page.waitForTimeout(450);
    const editBefore = await measureFrame(page);
    await page.evaluate(() => openFindBar());
    await expect(page.locator('#findBar')).toHaveClass(/visible/);
    await expect(page.locator('#findInput')).toBeFocused();
    await page.waitForTimeout(260);
    const editAfter = await measureFrame(page);
    expect(editAfter).toEqual(editBefore);

    const editBarInfo = await assertControlsInsideBarAndViewport(page);
    expect(editBarInfo.bar.width).toBeLessThan(width - 100);
    expect(editBarInfo.bar.top).toBeGreaterThanOrEqual(editBefore.editBar.top + editBefore.editBar.height - 1);
    await page.keyboard.press('Escape');
    await expect(page.locator('#findBar')).not.toHaveClass(/visible/);

    // 3. Source mode (two-row floating panel with Replace controls)
    await page.evaluate(() => NativeChrome.setMode('source'));
    await expect(page.locator('.source-bar')).toBeVisible();
    await page.waitForTimeout(450);
    const sourceBefore = await measureFrame(page);
    await page.evaluate(() => openFindBar());
    await expect(page.locator('#findBar')).toHaveClass(/visible/);
    await expect(page.locator('#findInput')).toBeFocused();
    await page.waitForTimeout(260);
    const sourceAfter = await measureFrame(page);
    expect(sourceAfter).toEqual(sourceBefore);

    const sourceBarInfo = await assertControlsInsideBarAndViewport(page);
    expect(sourceBarInfo.bar.width).toBeLessThan(width - 100);
    expect(sourceBarInfo.bar.top).toBeGreaterThanOrEqual(sourceBefore.sourceBar.top + sourceBefore.sourceBar.height - 1);
    expect(sourceBarInfo.controlCount).toBe(7);

    // Close button stays on Row 1; Replace row sits below Row 1
    const rows = await page.evaluate(() => {
      const r = id => document.querySelector(id).getBoundingClientRect();
      return {
        find: r('#findInput'),
        close: r('#findClose'),
        replace: r('#replaceInput'),
        replaceBtn: r('.replace-action[data-replace-all="false"]'),
        replaceAllBtn: r('.replace-action[data-replace-all="true"]'),
      };
    });
    expect(Math.abs(rows.close.top - rows.find.top)).toBeLessThanOrEqual(6);
    expect(rows.replace.top).toBeGreaterThanOrEqual(rows.find.bottom - 1);
    expect(rows.replaceBtn.top).toBeGreaterThanOrEqual(rows.find.bottom - 1);
    expect(rows.replaceAllBtn.top).toBeGreaterThanOrEqual(rows.find.bottom - 1);

    // Replace single and Replace all work in source mode
    await page.locator('#findInput').fill('needle');
    await expect(page.locator('#findCount')).toHaveText(/\d+\/5/);
    await page.locator('#replaceInput').fill('THREAD');
    await page.locator('.replace-action[data-replace-all="false"]').click();
    expect(await page.locator('#textarea').inputValue()).toContain('THREAD');
    await expect(page.locator('#findCount')).toHaveText(/\d+\/4/);
    await page.locator('.replace-action[data-replace-all="true"]').click();
    const finalText = await page.locator('#textarea').inputValue();
    expect(finalText).not.toContain('needle');
    expect((finalText.match(/THREAD/g) || []).length).toBe(5);
    await expect(page.locator('#findCount')).toHaveText('0/0');

    // Escape closes and returns focus to source textarea
    await page.locator('#findInput').focus();
    await page.keyboard.press('Escape');
    await expect(page.locator('#findBar')).not.toHaveClass(/visible/);
    await expect(page.locator('#textarea')).toBeFocused();
  });
}

test('long German translation labels fit without clipping in narrow 680px source mode', async ({ page }) => {
  await setupNative(page, 680);
  await page.evaluate(() => {
    NativeChrome.setMode('source');
    const ri = document.getElementById('replaceInput');
    ri.placeholder = 'Ersetzen durch';
    ri.setAttribute('aria-label', ri.placeholder);
    document.querySelector('.replace-action[data-replace-all="false"]').textContent = 'Ersetzen';
    document.querySelector('.replace-action[data-replace-all="true"]').textContent = 'Alle ersetzen';
    openFindBar();
  });
  await page.waitForTimeout(260);
  await assertControlsInsideBarAndViewport(page);
});

test('legacy non-native shell still offsets scroll-wrap when find bar opens', async ({ page }) => {
  await page.setViewportSize({ width: 1080, height: 720 });
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && typeof openFindBar === 'function');
  await page.evaluate((md) => {
    loadContent('/tmp/legacy-find.md', md, 720, false, false);
    openFindBar();
  }, SAMPLE_MD);
  await page.waitForTimeout(300);
  const top = await page.evaluate(() => Math.round(document.querySelector('.scroll-wrap').getBoundingClientRect().top));
  expect(top).toBe(42);
});
