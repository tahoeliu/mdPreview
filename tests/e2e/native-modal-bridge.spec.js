const { test, expect } = require('@playwright/test');

const SAMPLE_MD = [
  '# Alpha Heading',
  '',
  'First needle line with **bold** needle text.',
  '',
  '## Beta Heading',
  '',
  'Another needle appears here.',
  '',
].join('\n');

const IMG_DATA_URI =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR42mP8z8BQz0AEYBxVAJ8BAwH9v1K8AAAAAElFTkSuQmCC';

async function bootNativeAll(page, { md = SAMPLE_MD, mode = 'edit' } = {}) {
  await page.setViewportSize({ width: 960, height: 720 });
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && window.NativeChrome && window.NativeFormat && window.NativeFind);
  await page.evaluate(async ({ md, mode }) => {
    await ensureTurndown();
    window.__formatPayloads = [];
    window.__chromePayloads = [];
    window.__findPayloads = [];
    window.__shareCalls = 0;
    window.pywebview = {
      api: {
        set_dirty() {},
        startup_ready() {},
        document_presented() {},
        share_document() { window.__shareCalls += 1; return { success: true }; },
        get_settings: () => ({ appearance: 'light', font_size: 15, page_width: 720, language: 'en' }),
        get_output_settings: () => ({}),
        get_shortcuts: () => [],
        get_export_css: () => ({ version: '1.0.0' }),
        sync_native_chrome(state) {
          if (state && state.format) window.__formatPayloads.push(state.format);
          else window.__chromePayloads.push(state);
          return true;
        },
        sync_native_find(state) {
          window.__findPayloads.push(state);
          return true;
        },
      },
    };
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
    window.__nativeFormatAvailable = true;
    window.__nativeFormatActivate();
    NativeFind.install({ available: true });
    await loadContent('/tmp/modal-bridge.md', md, 660, false, false);
    if (mode === 'edit' || mode === 'source') {
      await NativeChrome.setMode(mode);
    }
  }, { md, mode });
  if (mode === 'edit' || mode === 'source') {
    await expect.poll(() => page.evaluate(() => NativeChrome.snapshot().editing)).toBe(true);
    await expect.poll(() => page.evaluate(() => NativeFormat.snapshot().readOnly)).toBe(false);
  }
}

test('ignores native chrome/format/find actions behind #modalOverlay (settings) without mutating or stealing focus, then recovers', async ({ page }) => {
  await bootNativeAll(page, { mode: 'edit' });

  // Open real modal via setModal and focus an input inside it
  await page.evaluate(() => {
    setModal('Settings', '<input id="testModalInput" type="text" value="keep">', '<button class="modal-close">Close</button>');
    document.getElementById('testModalInput').focus();
    window.__findPayloads = [];
    window.__formatPayloads = [];
  });
  await expect(page.locator('#modalOverlay')).toHaveClass(/visible/);
  await expect(page.locator('#testModalInput')).toBeFocused();

  // Wait for MutationObserver sync to report blocked/frozen state across all bridges
  await expect.poll(() => page.evaluate(() => {
    const last = window.__formatPayloads.at(-1);
    return last ? { frozen: last.frozen, readOnly: last.readOnly } : null;
  })).toEqual({ frozen: true, readOnly: true });
  await expect.poll(() => page.evaluate(() => {
    const last = window.__chromePayloads.at(-1);
    return last ? last.modalOpen : null;
  })).toBe(true);
  await expect.poll(() => page.evaluate(() => {
    const last = window.__findPayloads.at(-1);
    return last ? last.disabled : null;
  })).toBe(true);

  const before = await page.evaluate(() => ({
    md: getCurrentMarkdown(),
    chrome: NativeChrome.snapshot(),
    shareCalls: window.__shareCalls,
    findQuery: document.getElementById('findInput').value,
    findVisible: document.getElementById('findBar').classList.contains('visible'),
  }));

  // Select text behind modal and try every native bridge entrypoint
  const results = await page.evaluate(async () => {
    const p = document.querySelector('#content p');
    const r = document.createRange();
    r.setStart(p.firstChild, 0);
    r.setEnd(p.firstChild, 5);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    // Restore focus to modal input as user is actively inside the modal
    const modalInput = document.getElementById('testModalInput');
    modalInput.focus();

    const formatBold = window.__nativeFormatAction('bold', 240);
    const formatInsert = window.__nativeFormatAction('insert', 120);
    const formatSetMode = window.__nativeFormatSetMode('source');
    const formatDone = window.__nativeFormatDone();

    const chromeSetSource = await NativeChrome.setMode('source');
    const chromeToggle = await NativeChrome.toggleEditing();
    const actionSidebar = NativeChrome.performAction('sidebar');
    const actionEdit = NativeChrome.performAction('edit');
    const actionFind = NativeChrome.performAction('find');
    const actionShare = NativeChrome.performAction('share');

    NativeFind.setNativeFocus(true, 'find');
    const findFocused = NativeFind.isFocused();
    const findOpen = NativeFind.open();
    const findQuery = NativeFind.setQuery('needle');
    const findReplace = NativeFind.setReplace('MUTATED');
    const findNext = NativeFind.next();
    const findPrev = NativeFind.prev();
    const findReplaceOne = NativeFind.replaceOne('MUTATED');
    const findReplaceAll = NativeFind.replaceAll('MUTATED');
    const findClose = NativeFind.close();

    NativeFind.sync({ force: true, focus: 'find', selectAll: true });
    const lastFindPayload = window.__findPayloads.at(-1) || {};

    return {
      formatBold, formatInsert, formatSetMode, formatDone,
      chromeSetSource, chromeToggle,
      actionSidebar, actionEdit, actionFind, actionShare,
      sidebarAfter: NativeChrome.snapshot().sidebar,
      shareCallsAfter: window.__shareCalls,
      findFocused, findOpen, findQuery, findReplace, findNext, findPrev,
      findReplaceOne, findReplaceAll, findClose,
      findDisabled: NativeFind.snapshot().disabled,
      lastFindHasFocus: 'focus' in lastFindPayload && lastFindPayload.focus !== undefined,
      lastFindHasSelectAll: 'selectAll' in lastFindPayload && lastFindPayload.selectAll !== undefined,
      activeId: document.activeElement ? document.activeElement.id : null,
      hasEditMenu: !!document.querySelector('.edit-menu'),
      mdAfter: getCurrentMarkdown(),
      findQueryAfter: document.getElementById('findInput').value,
      findVisibleAfter: document.getElementById('findBar').classList.contains('visible'),
    };
  });

  expect(results.formatBold).toBe(false);
  expect(results.formatInsert).toBe(false);
  expect(results.formatSetMode).toBe(false);
  expect(results.formatDone).toBe(false);
  expect(results.chromeSetSource.editing).toBe(before.chrome.editing);
  expect(results.chromeSetSource.source).toBe(before.chrome.source);
  expect(results.chromeToggle.editing).toBe(before.chrome.editing);
  expect(results.actionSidebar).toBe(false);
  expect(results.actionEdit).toBe(false);
  expect(results.actionFind).toBe(false);
  expect(results.actionShare).toBe(false);
  expect(results.sidebarAfter).toBe(before.chrome.sidebar);
  expect(results.shareCallsAfter).toBe(before.shareCalls);
  expect(results.findFocused).toBe(false);
  expect(results.findOpen).toBe(false);
  expect(results.findQuery).toBe(false);
  expect(results.findReplace).toBe(false);
  expect(results.findNext).toBe(false);
  expect(results.findPrev).toBe(false);
  expect(results.findReplaceOne).toBe(false);
  expect(results.findReplaceAll).toBe(false);
  expect(results.findClose).toBe(false);
  expect(results.findDisabled).toBe(true);
  expect(results.lastFindHasFocus).toBe(false);
  expect(results.lastFindHasSelectAll).toBe(false);
  expect(results.activeId).toBe('testModalInput');
  expect(results.hasEditMenu).toBe(false);
  expect(results.mdAfter).toBe(before.md);
  expect(results.findQueryAfter).toBe(before.findQuery);
  expect(results.findVisibleAfter).toBe(before.findVisible);

  // Close modal -> format, chrome, and find snapshots recover and native actions work again
  await page.evaluate(() => closeModal());
  await expect(page.locator('#modalOverlay')).not.toHaveClass(/visible/);
  await expect.poll(() => page.evaluate(() => NativeFormat.snapshot().frozen)).toBe(false);
  await expect.poll(() => page.evaluate(() => NativeFormat.snapshot().readOnly)).toBe(false);
  await expect.poll(() => page.evaluate(() => window.__chromePayloads.at(-1)?.modalOpen)).toBe(false);
  await expect.poll(() => page.evaluate(() => window.__findPayloads.at(-1)?.disabled)).toBe(false);

  // Verify find open/close works again after modal closes
  expect(await page.evaluate(() => NativeFind.open())).toBe(true);
  await expect(page.locator('#findBar')).toHaveClass(/visible/);
  expect(await page.evaluate(() => NativeFind.close())).toBe(true);
  await expect(page.locator('#findBar')).not.toHaveClass(/visible/);
});

test('ignores native actions behind #imageLightbox without mutating or stealing focus, and ignores behind #gotoOverlay', async ({ page }) => {
  await bootNativeAll(page, { md: `# Pic\n\n![sample](${IMG_DATA_URI})\n\nSome needle text.`, mode: 'edit' });

  // Open image viewer via real click in edit mode (imageViewer is enabled whenever !isSource)
  await page.locator('#content img').waitFor({ state: 'visible' });
  await page.locator('#content img').evaluate(img => img.complete && img.naturalWidth > 0 ? true : new Promise(r => { img.onload = () => r(true); img.onerror = () => r(false); }));
  await page.locator('#content img').click();
  await expect(page.locator('#imageLightbox')).toHaveClass(/visible/);
  await expect(page.locator('#imageLightbox [data-viewer="close"]')).toBeFocused();

  const imgResults = await page.evaluate(async () => {
    const before = NativeChrome.snapshot();
    const beforeMd = getCurrentMarkdown();
    const formatAction = window.__nativeFormatAction('bold', 240);
    const formatSetMode = window.__nativeFormatSetMode('source');
    const formatDone = window.__nativeFormatDone();
    const afterToggle = await NativeChrome.toggleEditing();
    const afterMode = await NativeChrome.setMode('source');
    const actionSidebar = NativeChrome.performAction('sidebar');
    const actionEdit = NativeChrome.performAction('edit');
    const actionFind = NativeChrome.performAction('find');
    const actionShare = NativeChrome.performAction('share');
    const findOpen = NativeFind.open();
    const findQuery = NativeFind.setQuery('needle');
    const findClose = NativeFind.close();
    const formatSnapshot = NativeFormat.snapshot();
    return {
      before, afterToggle, afterMode,
      actionSidebar, actionEdit, actionFind, actionShare,
      formatAction, formatSetMode, formatDone,
      findOpen, findQuery, findClose,
      chromeModalOpen: NativeChrome.snapshot().modalOpen,
      findDisabled: NativeFind.snapshot().disabled,
      formatFrozen: formatSnapshot.frozen,
      formatReadOnly: formatSnapshot.readOnly,
      mdUnchanged: getCurrentMarkdown() === beforeMd,
      viewerStillFocused: !!document.activeElement?.closest('#imageLightbox'),
    };
  });

  expect(imgResults.formatAction).toBe(false);
  expect(imgResults.formatSetMode).toBe(false);
  expect(imgResults.formatDone).toBe(false);
  expect(imgResults.actionSidebar).toBe(false);
  expect(imgResults.actionEdit).toBe(false);
  expect(imgResults.actionFind).toBe(false);
  expect(imgResults.actionShare).toBe(false);
  expect(imgResults.afterToggle.editing).toBe(imgResults.before.editing);
  expect(imgResults.afterMode.source).toBe(imgResults.before.source);
  expect(imgResults.findOpen).toBe(false);
  expect(imgResults.findQuery).toBe(false);
  expect(imgResults.findClose).toBe(false);
  expect(imgResults.chromeModalOpen).toBe(true);
  expect(imgResults.findDisabled).toBe(true);
  expect(imgResults.formatFrozen).toBe(true);
  expect(imgResults.formatReadOnly).toBe(true);
  expect(imgResults.mdUnchanged).toBe(true);
  expect(imgResults.viewerStillFocused).toBe(true);

  // Close image viewer via Escape
  await page.keyboard.press('Escape');
  await expect(page.locator('#imageLightbox')).not.toHaveClass(/visible/);

  // Enter edit mode and open Go To Heading overlay
  await page.evaluate(() => NativeChrome.setMode('edit'));
  await page.evaluate(() => openGoToHeading());
  await expect(page.locator('#gotoOverlay')).toBeVisible();
  await expect(page.locator('#gotoOverlay input')).toBeFocused();
  await expect.poll(() => page.evaluate(() => window.__chromePayloads.at(-1)?.modalOpen)).toBe(true);
  await expect.poll(() => page.evaluate(() => window.__findPayloads.at(-1)?.disabled)).toBe(true);

  const gotoResults = await page.evaluate(async () => {
    const beforeMd = getCurrentMarkdown();
    const formatAction = window.__nativeFormatAction('bold', 200);
    const formatSetMode = window.__nativeFormatSetMode('source');
    const formatDone = window.__nativeFormatDone();
    const chromeSetSource = await NativeChrome.setMode('source');
    const actionSidebar = NativeChrome.performAction('sidebar');
    const actionEdit = NativeChrome.performAction('edit');
    const actionFind = NativeChrome.performAction('find');
    const actionShare = NativeChrome.performAction('share');
    const findOpen = NativeFind.open();
    const findQuery = NativeFind.setQuery('needle');
    return {
      formatAction, formatSetMode, formatDone,
      actionSidebar, actionEdit, actionFind, actionShare,
      sourceChanged: chromeSetSource.source,
      findOpen, findQuery,
      mdUnchanged: getCurrentMarkdown() === beforeMd,
      gotoFocused: !!document.activeElement?.closest('#gotoOverlay'),
    };
  });

  expect(gotoResults.formatAction).toBe(false);
  expect(gotoResults.formatSetMode).toBe(false);
  expect(gotoResults.formatDone).toBe(false);
  expect(gotoResults.actionSidebar).toBe(false);
  expect(gotoResults.actionEdit).toBe(false);
  expect(gotoResults.actionFind).toBe(false);
  expect(gotoResults.actionShare).toBe(false);
  expect(gotoResults.sourceChanged).toBe(false);
  expect(gotoResults.findOpen).toBe(false);
  expect(gotoResults.findQuery).toBe(false);
  expect(gotoResults.mdUnchanged).toBe(true);
  expect(gotoResults.gotoFocused).toBe(true);

  await page.evaluate(() => GoToHeading.close());
  await expect(page.locator('#gotoOverlay')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.__chromePayloads.at(-1)?.modalOpen)).toBe(false);
  await expect.poll(() => page.evaluate(() => window.__findPayloads.at(-1)?.disabled)).toBe(false);
});

test('allows original find surface and preserves format popover/link toolbar interaction without modal block', async ({ page }) => {
  await bootNativeAll(page, { mode: 'edit' });

  // Open original find bar -> NOT blocked
  await page.evaluate(() => openFindBar());
  await expect(page.locator('#findBar')).toHaveClass(/visible/);
  const findOpenSnap = await page.evaluate(() => NativeFormat.snapshot());
  expect(findOpenSnap.frozen).toBe(false);
  expect(findOpenSnap.readOnly).toBe(false);
  expect(await page.evaluate(() => NativeChrome.snapshot().modalOpen)).toBe(false);
  expect(await page.evaluate(() => NativeFind.snapshot().disabled)).toBe(false);

  // Native find actions work while #findBar is open (no blocking modal)
  expect(await page.evaluate(() => NativeFind.setQuery('needle'))).toBe(true);
  await expect(page.locator('#findCount')).toHaveText('1/3');
  expect(await page.evaluate(() => NativeFind.close())).toBe(true);
  await expect(page.locator('#findBar')).not.toHaveClass(/visible/);

  // Format style/insert popover menu (.edit-menu) is NOT treated as a blocking modal
  await page.evaluate(() => window.__nativeFormatAction('insert', 120));
  await expect(page.locator('.edit-menu')).toBeVisible();
  const menuSnap = await page.evaluate(() => NativeFormat.snapshot());
  expect(menuSnap.frozen).toBe(false);
  expect(menuSnap.readOnly).toBe(false);
  expect(await page.evaluate(() => NativeChrome.snapshot().modalOpen)).toBe(false);
  await page.evaluate(() => FormatToolbarKit.closeMenu());

  // Link popover toolbar (.edit-bar containing input) is NOT treated as a blocking modal
  await page.evaluate(() => {
    const p = document.querySelector('#content p');
    const r = document.createRange();
    r.setStart(p.firstChild, 0);
    r.setEnd(p.firstChild, 5);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    window.__nativeFormatAction('link', 240);
  });
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover?.open)).toBe(true);
  const linkSnap = await page.evaluate(() => NativeFormat.snapshot());
  expect(linkSnap.frozen).toBe(false);
  expect(linkSnap.readOnly).toBe(false);
  expect(linkSnap.active).toContain('link');
  expect(await page.evaluate(() => NativeChrome.snapshot().modalOpen)).toBe(false);
});
