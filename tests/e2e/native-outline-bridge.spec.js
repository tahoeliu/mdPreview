const { test, expect } = require('@playwright/test');

const SAMPLE_MD = [
  '# Overview',
  '',
  'Opening paragraph with several words for counting.',
  '',
  '## Architecture',
  '',
  'Paragraph one.\n\n'.repeat(18),
  '### Deep Details',
  '',
  'Paragraph two.\n\n'.repeat(18),
  '## Conclusion',
  '',
  'Final summary words.',
].join('\n');

async function bootNativeChrome(page, { width = 960, height = 720, withBridge = true, activateOutline = true, sidebarWidth = 221 } = {}) {
  await page.setViewportSize({ width, height });
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function');
  await page.evaluate(({ withBridge, activateOutline, sidebarWidth }) => {
    window.__outlinePayloads = [];
    if (withBridge) {
      window.pywebview = {
        api: {
          set_dirty() {},
          startup_ready() {},
          document_presented() {},
          sync_native_chrome() {},
          sync_native_outline(state) { window.__outlinePayloads.push(state); return true; },
        },
      };
    } else {
      window.pywebview = undefined;
    }
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
    if (activateOutline) {
      window.__nativeOutlineAvailable = true;
      window.__nativeOutlineWidth = sidebarWidth;
      window.__nativeOutlineActivate(sidebarWidth);
    }
  }, { withBridge, activateOutline, sidebarWidth });
}

test('native outline stays inactive on failure/missing bridge and activates on late bridge + reload', async ({ page }) => {
  await bootNativeChrome(page, { withBridge: false, activateOutline: false });
  await page.evaluate((md) => loadContent('/tmp/fallback.md', md, 660, false, false), SAMPLE_MD);
  expect(await page.evaluate(() => document.documentElement.dataset.nativeOutline)).toBeUndefined();
  await expect(page.locator('#tocSidebar')).toBeVisible();

  // Native install succeeds before pywebview bridge is attached -> still gated until bridge ready
  await page.evaluate(() => {
    window.__nativeOutlineAvailable = true;
    window.__nativeOutlineWidth = 221;
    window.dispatchEvent(new CustomEvent('native-outline-ready', { detail: { width: 221 } }));
  });
  expect(await page.evaluate(() => document.documentElement.dataset.nativeOutline)).toBeUndefined();
  await expect(page.locator('#tocSidebar')).toBeVisible();

  // Late bridge attaches and fires pywebviewready -> activates and syncs full cached state
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    window.pywebview = {
      api: {
        set_dirty() {}, startup_ready() {}, document_presented() {}, sync_native_chrome() {},
        sync_native_outline(state) { window.__outlinePayloads.push(state); return true; },
      },
    };
    window.dispatchEvent(new Event('pywebviewready'));
  });
  expect(await page.evaluate(() => document.documentElement.dataset.nativeOutline)).toBe('true');
  await expect(page.locator('#tocSidebar')).toBeHidden();
  const payloads = await page.evaluate(() => window.__outlinePayloads);
  expect(payloads.length).toBeGreaterThanOrEqual(1);
  const full = payloads[payloads.length - 1];
  expect(full.headings.map(h => h.text)).toEqual(['Overview', 'Architecture', 'Deep Details', 'Conclusion']);
  expect(full.headings.map(h => h.level)).toEqual([1, 2, 3, 2]);
  expect(full.sidebar).toBe(true);
  expect(full.footerText).toMatch(/\d+/);
});

test('caches headings on scroll/active updates and jumps in rendered and source modes', async ({ page }) => {
  await bootNativeChrome(page, { width: 980, height: 720 });
  await page.evaluate((md) => {
    window.__outlinePayloads = [];
    loadContent('/tmp/scroll.md', md, 660, false, false);
  }, SAMPLE_MD);
  await page.waitForTimeout(100);

  // Initial document load sent the 4 headings once; rebuilding identical TOC does not re-send headings
  const initialHeadingsPayloads = await page.evaluate(() => window.__outlinePayloads.filter(p => 'headings' in p));
  expect(initialHeadingsPayloads.length).toBeGreaterThanOrEqual(1);
  expect(initialHeadingsPayloads[initialHeadingsPayloads.length - 1].headings.map(h => h.id)).toEqual([
    'overview', 'architecture', 'deep-details', 'conclusion',
  ]);
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    buildToc(document.getElementById('content'));
  });
  expect(await page.evaluate(() => window.__outlinePayloads.some(p => 'headings' in p))).toBe(false);

  // Scroll rendered view -> only activeId updates are sent, never headings
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    const wrap = document.querySelector('.scroll-wrap');
    wrap.scrollTop = document.getElementById('deep-details').offsetTop;
    updateScrollSpy();
  });
  const scrollPayloads = await page.evaluate(() => window.__outlinePayloads);
  expect(scrollPayloads.length).toBeGreaterThanOrEqual(1);
  expect(scrollPayloads.every(p => !('headings' in p))).toBe(true);
  expect(scrollPayloads[scrollPayloads.length - 1].activeId).toBe('deep-details');

  // Native click jump in rendered mode
  await page.evaluate(() => scrollToHash('#conclusion'));
  await expect.poll(() => page.evaluate(() => getActiveTocTarget())).toBe('conclusion');

  // Switch to source mode (panel independent) and verify native jump + highlight without re-sending headings
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    NativeChrome.toggleEditing();
    NativeChrome.setMode('source');
    scrollToHash('#architecture');
  });
  await expect(page.locator('#source')).toBeVisible();
  const srcState = await page.evaluate(() => ({
    active: getActiveTocTarget(),
    headingsResent: window.__outlinePayloads.some(p => 'headings' in p),
    sidebarStillOpen: document.body.classList.contains('has-toc'),
  }));
  expect(srcState.active).toBe('architecture');
  expect(srcState.headingsResent).toBe(false);
  expect(srcState.sidebarStillOpen).toBe(true);
});

test('prevents double sidebar offsets on page, edit-bar, and find-bar', async ({ page }) => {
  await bootNativeChrome(page, { width: 760, height: 720, sidebarWidth: 221 });
  await page.evaluate((md) => loadContent('/tmp/layout.md', md, 660, false, false), SAMPLE_MD);
  await page.evaluate(() => {
    NativeChrome.toggleEditing();
    openFindBar();
  });
  await page.waitForTimeout(260);

  const metrics = await page.evaluate(() => {
    const pageRect = document.getElementById('page').getBoundingClientRect();
    const editRect = document.querySelector('.edit-bar:not(.source-bar)').getBoundingClientRect();
    const findRect = document.getElementById('findBar').getBoundingClientRect();
    const findStyle = getComputedStyle(document.getElementById('findBar'));
    return {
      vw: window.innerWidth,
      pageLeft: Math.round(pageRect.left),
      pageRight: Math.round(pageRect.right),
      editLeft: Math.round(editRect.left),
      findMaxWidth: parseFloat(findStyle.maxWidth),
      findRight: Math.round(findRect.right),
      tocDisplay: getComputedStyle(document.getElementById('tocSidebar')).display,
    };
  });
  expect(metrics.tocDisplay).toBe('none');
  expect(metrics.editLeft).toBe(0);
  // Native outline is a GPU-composited overlay sidebar over a full-width WKWebView:
  // #page MUST clear the 221pt sidebar on the left so content and gutter are never occluded.
  expect(metrics.pageLeft).toBeGreaterThanOrEqual(221);
  // Find bar max-width is calc(100vw - 24px) at 760px, NOT subtracting 224/232px
  expect(metrics.findMaxWidth).toBeGreaterThanOrEqual(metrics.vw - 34);
  expect(metrics.findRight).toBeLessThanOrEqual(metrics.vw);
});

test('effective window width avoids 800-1021px auto-hide oscillation', async ({ page }) => {
  // Simulate a 900px window split into 221px native sidebar + 679px WKWebView
  await bootNativeChrome(page, { width: 679, height: 720, sidebarWidth: 221 });
  await page.evaluate((md) => {
    loadContent('/tmp/osc.md', md, 660, false, false);
    if (!document.body.classList.contains('has-toc')) toggleToc();
    window.__nativeOutlineSetWidth(221);
    handleTocResize();
  }, SAMPLE_MD);
  // 679 + 221 = 900 >= 800 -> must stay visible, no auto-hide oscillation
  expect(await page.evaluate(() => ({
    autoHide: isTocAutoHideWidth(),
    hasToc: document.body.classList.contains('has-toc'),
  }))).toEqual({ autoHide: false, hasToc: true });

  // Shrink window to 760px (WKWebView 539px + 221px = 760 < 800) -> auto-hides cleanly
  await page.setViewportSize({ width: 539, height: 720 });
  await page.evaluate(() => handleTocResize());
  expect(await page.evaluate(() => ({
    autoHide: isTocAutoHideWidth(),
    hasToc: document.body.classList.contains('has-toc'),
  }))).toEqual({ autoHide: true, hasToc: false });

  // After native collapses to 0 and WKWebView widens to 760px -> stays hidden (760 < 800)
  await page.setViewportSize({ width: 760, height: 720 });
  await page.evaluate(() => {
    window.__nativeOutlineSetWidth(0);
    handleTocResize();
  });
  expect(await page.evaluate(() => ({
    autoHide: isTocAutoHideWidth(),
    hasToc: document.body.classList.contains('has-toc'),
  }))).toEqual({ autoHide: true, hasToc: false });
});

test('native word count footer reuses existing count popup with visible anchoring and keyboard support', async ({ page }) => {
  await bootNativeChrome(page, { width: 880, height: 720, sidebarWidth: 221 });
  await page.evaluate((md) => {
    try { localStorage.removeItem('mdp-count-mode'); } catch (e) {}
    loadContent('/tmp/count.md', md, 660, false, false);
  }, SAMPLE_MD);

  const initialFooter = await page.evaluate(() => {
    const p = [...window.__outlinePayloads].reverse().find(x => typeof x.footerText === 'string' && x.footerText);
    return p ? p.footerText : '';
  });
  expect(initialFooter).toMatch(/words|个字/);

  // Open count menu via native footer callback -> visible, bottom-left anchored inside WKWebView
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    window.__nativeOutlineToggleCountMenu();
  });
  const menu = page.locator('.count-menu');
  await expect(menu).toBeVisible();
  const rect = await menu.evaluate((el) => el.getBoundingClientRect().toJSON());
  expect(rect.left).toBeGreaterThanOrEqual(8);
  expect(rect.left).toBeLessThanOrEqual(24);
  expect(rect.bottom).toBeLessThanOrEqual(720);
  expect(rect.top).toBeGreaterThanOrEqual(0);

  // Keyboard navigation switches mode from words -> chars and syncs new footerText
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(menu).toBeHidden();
  const updatedFooter = await page.evaluate(() => {
    const p = [...window.__outlinePayloads].reverse().find(x => typeof x.footerText === 'string');
    return { footerText: p ? p.footerText : '', mode: localStorage.getItem('mdp-count-mode') };
  });
  expect(updatedFooter.mode).toBe('chars');
  expect(updatedFooter.footerText).toMatch(/characters|个字符/);

  // Re-open and close with Escape
  await page.evaluate(() => window.__nativeOutlineToggleCountMenu());
  await expect(menu).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
});

test('tracks all three blocking web modals via actual entrypoints, guards dispatch, and preserves find/count usability', async ({ page }) => {
  await bootNativeChrome(page, { width: 960, height: 720, sidebarWidth: 221 });
  const mdWithImage = SAMPLE_MD + '\n\n![sample](data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==)\n';
  await page.evaluate((md) => loadContent('/tmp/modals.md', md, 660, false, false), mdWithImage);
  const lastModalOpen = () => page.evaluate(() => {
    const p = [...window.__outlinePayloads].reverse().find(x => 'modalOpen' in x);
    return p ? p.modalOpen : undefined;
  });
  expect(await lastModalOpen()).toBe(false);

  // 1) Settings modal via openSettings() / closeModal()
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    window.pywebview.api.get_settings = () => ({ lang: 'en', theme: 'light', font: 'sans', toggle_shortcut: 'cmd+e', remote_images: 'ask' });
    window.pywebview.api.get_output_settings = () => ({ width: 'standard', spacing: 'standard' });
    window.pywebview.api.get_shortcuts = () => ([]);
    void openSettings();
  });
  await expect(page.locator('#modalOverlay')).toHaveClass(/visible/);
  await expect.poll(lastModalOpen).toBe(true);
  expect(await page.evaluate(() => window.__nativeOutlineToggleCountMenu())).toBe(false);
  await expect(page.locator('.count-menu')).toHaveCount(0);
  await page.evaluate(() => closeModal());
  await expect(page.locator('#modalOverlay')).not.toHaveClass(/visible/);
  await expect.poll(lastModalOpen).toBe(false);

  // 2) Image lightbox via clicking rendered image / Escape
  await page.evaluate(() => { window.__outlinePayloads = []; });
  await page.locator('#content img').first().click();
  await expect(page.locator('#imageLightbox')).toHaveClass(/visible/);
  await expect.poll(lastModalOpen).toBe(true);
  expect(await page.evaluate(() => window.__nativeOutlineToggleCountMenu())).toBe(false);
  await page.keyboard.press('Escape');
  await expect(page.locator('#imageLightbox')).not.toHaveClass(/visible/);
  await expect.poll(lastModalOpen).toBe(false);

  // 3) Go-to overlay via openGoToHeading() / Escape
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    openGoToHeading();
  });
  await expect(page.locator('#gotoOverlay')).toBeVisible();
  await expect.poll(lastModalOpen).toBe(true);
  expect(await page.evaluate(() => window.__nativeOutlineToggleCountMenu())).toBe(false);
  await page.keyboard.press('Escape');
  await expect(page.locator('#gotoOverlay')).toHaveCount(0);
  await expect.poll(lastModalOpen).toBe(false);

  // After close, count popup and find bar remain usable and do NOT emit modalOpen: true
  await page.evaluate(() => {
    window.__outlinePayloads = [];
    window.__nativeOutlineToggleCountMenu();
    openFindBar();
  });
  await expect(page.locator('.count-menu')).toBeVisible();
  await expect(page.locator('#findBar')).toHaveClass(/visible/);
  expect(await page.evaluate(() => window.__outlinePayloads.some(p => p.modalOpen === true))).toBe(false);
  await page.evaluate(() => {
    window.__nativeOutlineToggleCountMenu();
    document.getElementById('findClose')?.click();
  });
});

test('activation while a blocking modal is already open reports modalOpen true', async ({ page }) => {
  await bootNativeChrome(page, { withBridge: true, activateOutline: false });
  await page.evaluate((md) => {
    loadContent('/tmp/modal-init.md', md, 660, false, false);
    document.getElementById('modalOverlay').classList.add('visible');
    window.__outlinePayloads = [];
    window.__nativeOutlineAvailable = true;
    window.__nativeOutlineWidth = 221;
    window.__nativeOutlineActivate(221);
  }, SAMPLE_MD);
  const last = await page.evaluate(() => window.__outlinePayloads.at(-1));
  expect(last?.modalOpen).toBe(true);
  await page.evaluate(() => document.getElementById('modalOverlay').classList.remove('visible'));
  await expect.poll(() => page.evaluate(() => window.__outlinePayloads.at(-1)?.modalOpen)).toBe(false);
});
