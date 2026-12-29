const { test, expect } = require('@playwright/test');

const SAMPLE_MD = [
  '# Title',
  '',
  'Hello **world** paragraph.',
  '',
  '| A | B |',
  '| --- | --- |',
  '| 1 | 2 |',
  '',
].join('\n');

async function bootNative(page, { width = 960, height = 720, withBridge = true, activateFormat = true } = {}) {
  await page.setViewportSize({ width, height });
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && window.NativeFormat);
  await page.evaluate(({ withBridge, activateFormat }) => {
    window.__formatPayloads = [];
    window.__chromePayloads = [];
    if (withBridge) {
      window.pywebview = {
        api: {
          set_dirty() {},
          startup_ready() {},
          document_presented() {},
          sync_native_chrome(state) {
            if (state && state.format) window.__formatPayloads.push(state.format);
            else window.__chromePayloads.push(state);
            return true;
          },
        },
      };
    } else {
      window.pywebview = undefined;
    }
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
    if (activateFormat) {
      window.__nativeFormatAvailable = true;
      window.__nativeFormatActivate();
    }
  }, { withBridge, activateFormat });
}

test('stays inactive without native install or bridge, activates on readiness, and falls back on deactivate', async ({ page }) => {
  await bootNative(page, { withBridge: false, activateFormat: false });
  await page.evaluate((md) => loadContent('/tmp/fmt-fallback.md', md, 660, false, false), SAMPLE_MD);
  await page.evaluate(() => NativeChrome.toggleEditing());

  // Fallback HTML edit bar and tabs are fully visible when native format is inactive
  expect(await page.evaluate(() => document.documentElement.dataset.nativeFormat)).toBeUndefined();
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeVisible();
  await expect(page.locator('.native-edit-tabs')).toBeVisible();

  // Native ready before bridge attached -> STILL gated, HTML fallback stays usable
  await page.evaluate(() => {
    window.__nativeFormatAvailable = true;
    window.dispatchEvent(new CustomEvent('native-format-ready'));
  });
  expect(await page.evaluate(() => document.documentElement.dataset.nativeFormat)).toBeUndefined();
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeVisible();

  // Bridge attaches + pywebviewready -> activates, hides duplicate DOM bar/tabs, syncs state
  await page.evaluate(() => {
    window.__formatPayloads = [];
    window.pywebview = {
      api: {
        set_dirty() {}, startup_ready() {}, document_presented() {},
        sync_native_chrome(state) {
          if (state && state.format) window.__formatPayloads.push(state.format);
          return true;
        },
      },
    };
    window.dispatchEvent(new Event('pywebviewready'));
  });
  expect(await page.evaluate(() => document.documentElement.dataset.nativeFormat)).toBe('true');
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeHidden();
  await expect(page.locator('.native-edit-tabs')).toBeHidden();
  const last = await page.evaluate(() => window.__formatPayloads[window.__formatPayloads.length - 1]);
  expect(last.visible).toBe(true);
  expect(last.mode).toBe('edit');

  // Deactivate restores HTML fallback immediately
  await page.evaluate(() => window.__nativeFormatDeactivate());
  expect(await page.evaluate(() => document.documentElement.dataset.nativeFormat)).toBeUndefined();
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeVisible();
  await expect(page.locator('.native-edit-tabs')).toBeVisible();
});

test('bridges rendered edit formatting, style/insert menus, table picker, contextual table controls, and link popover', async ({ page }) => {
  await bootNative(page, { width: 920, height: 720 });
  await page.evaluate(async (md) => {
    await ensureTurndown();
    loadContent('/tmp/fmt-edit.md', md, 660, false, false);
  }, SAMPLE_MD);

  // Reading mode keeps native format hidden
  expect(await page.evaluate(() => NativeFormat.snapshot().visible)).toBe(false);

  // Enter explicit editing -> no duplicate DOM bar or tabs visible
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.visible)).toBe(true);
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeHidden();
  await expect(page.locator('.native-edit-tabs')).toBeHidden();

  // Select "Hello" and toggle bold via native bridge -> mutates editor and updates active state
  await page.evaluate(() => {
    const p = document.querySelector('#content p');
    const r = document.createRange();
    r.setStart(p.firstChild, 0);
    r.setEnd(p.firstChild, 5);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    window.__nativeFormatAction('bold', 240);
  });
  await expect.poll(() => page.evaluate(() => getCurrentMarkdown())).toContain('**Hello**');
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.active.includes('bold'))).toBe(true);

  // Insert menu opens anchored cleanly below native row (top >= 6, not clipped) with all 7 items + table hover picker
  await page.evaluate(() => window.__nativeFormatAction('insert', 20));
  const menu = page.locator('.edit-menu:not(.edit-picker)');
  await expect(menu).toBeVisible();
  const menuInfo = await menu.evaluate((el) => ({
    top: Math.round(el.getBoundingClientRect().top),
    left: Math.round(el.getBoundingClientRect().left),
    kinds: [...el.querySelectorAll('[role="menuitem"]')].map(b => b.dataset.kind),
  }));
  expect(menuInfo.top).toBe(92);
  expect(menuInfo.left).toBe(20);
  expect(menuInfo.kinds).toEqual(['table', 'codeblock', 'image', 'diagram', 'formula', 'note', 'rule']);

  await menu.locator('[data-kind="table"]').hover();
  const picker = page.locator('.edit-picker');
  await expect(picker).toBeVisible();
  const pickerRect = await picker.evaluate(el => el.getBoundingClientRect().toJSON());
  expect(pickerRect.top).toBeGreaterThanOrEqual(6);
  expect(pickerRect.left).toBeGreaterThan(menuInfo.left);

  // Clicking Insert again toggles the menu closed
  await page.evaluate(() => window.__nativeFormatAction('insert', 20));
  await expect(menu).toBeHidden();

  // Style menu opens anchored to anchorX and updates styleLabel
  await page.evaluate(() => {
    const h = document.querySelector('#content h1');
    const r = document.createRange();
    r.selectNodeContents(h);
    r.collapse(true);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    formatToolbar.refresh();
  });
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.styleLabel)).toMatch(/Heading 1|一级标题/);
  await page.evaluate(() => window.__nativeFormatAction('style', 180));
  await expect(menu).toBeVisible();
  await menu.locator('[data-kind="h2"]').click();
  await expect.poll(() => page.evaluate(() => getCurrentMarkdown())).toContain('## Title');

  // Caret inside table reveals contextual table controls (inTable: true) and addrow works via bridge
  await page.evaluate(() => {
    const td = document.querySelector('#content table tbody td');
    const r = document.createRange();
    r.selectNodeContents(td);
    r.collapse(true);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    formatToolbar.refresh();
  });
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.inTable)).toBe(true);
  const rowsBefore = await page.locator('#content table tr').count();
  await page.evaluate(() => window.__nativeFormatAction('addrow', 520));
  await expect.poll(() => page.locator('#content table tr').count()).toBe(rowsBefore + 1);

  // Link popover opens anchored inside WKWebView (top: 6, focused input), applies link, then hides cleanly
  await page.evaluate(() => {
    const p = document.querySelector('#content p');
    const r = document.createRange();
    r.selectNodeContents(p);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    window.__nativeFormatAction('link', 420);
  });
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover?.open)).toBe(true);
  const openLp = await page.evaluate(() => window.__formatPayloads.at(-1));
  expect(openLp.linkPopover.href).toBe('');
  expect(openLp.linkPopover.existing).toBe(false);
  expect(openLp.active).toContain('link');
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeHidden();
  await expect(page.locator('.edit-link-popover')).toBeHidden();
  await page.evaluate(() => window.__nativeFormatLinkApply('https://example.com'));
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover?.open)).toBe(false);
  await expect.poll(() => page.evaluate(() => getCurrentMarkdown())).toContain('https://example.com');

  // Cmd+K shortcut also opens the native link popover state cleanly without duplicate DOM UI
  await page.evaluate(() => {
    const a = document.querySelector('#content a');
    const r = document.createRange();
    r.selectNodeContents(a);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    document.getElementById('content').focus();
  });
  await page.keyboard.press('Meta+k');
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover?.open)).toBe(true);
  const existingLp = await page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover);
  expect(existingLp.href).toBe('https://example.com');
  expect(existingLp.existing).toBe(true);
  await expect(page.locator('.edit-link-popover')).toBeHidden();
  // Cancel preserves existing link
  await page.evaluate(() => window.__nativeFormatLinkCancel(true));
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover?.open)).toBe(false);
  expect(await page.evaluate(() => getCurrentMarkdown())).toContain('https://example.com');
  // Re-open and remove link
  await page.keyboard.press('Meta+k');
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover?.open)).toBe(true);
  await page.evaluate(() => window.__nativeFormatLinkRemove());
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.linkPopover?.open)).toBe(false);
  await expect.poll(() => page.evaluate(() => getCurrentMarkdown())).not.toContain('https://example.com');
});

test('bridges source mode tools, mode segmented switch, Done, locale sync, guards, and no double top offsets', async ({ page }) => {
  await bootNative(page, { width: 880, height: 720 });
  await page.evaluate((md) => loadContent('/tmp/fmt-src.md', md, 660, false, false), '# Heading\n\nPlain line.\n');
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.visible)).toBe(true);

  // Floating find bar sits at top: 12px (NO double 54px offset when native format row owns top 42pt)
  await page.evaluate(() => openFindBar());
  await expect(page.locator('#findBar')).toHaveClass(/visible/);
  await page.waitForTimeout(240);
  const findTop = await page.locator('#findBar').evaluate(el => Math.round(el.getBoundingClientRect().top));
  expect(findTop).toBe(12);
  await page.keyboard.press('Escape');

  // Switch to Source mode via native mode bridge -> source-bar hidden (no duplicate), source tools work
  await page.evaluate(() => window.__nativeFormatSetMode('source'));
  await expect(page.locator('#source')).toBeVisible();
  await expect(page.locator('.source-bar')).toBeHidden();
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.mode)).toBe('source');

  // Source bold wraps selection via real source-toolbar.js
  await page.evaluate(() => {
    const ta = document.getElementById('textarea');
    ta.focus();
    const idx = ta.value.indexOf('Plain');
    ta.setSelectionRange(idx, idx + 5);
    window.__nativeFormatAction('bold', 240);
  });
  await expect(page.locator('#textarea')).toHaveValue(/# Heading\n\n\*\*Plain\*\* line\./);

  // Source insert menu opens cleanly anchored
  await page.evaluate(() => window.__nativeFormatAction('insert', 16));
  const menu = page.locator('.edit-menu:not(.edit-picker)');
  await expect(menu).toBeVisible();
  await menu.locator('[data-kind="rule"]').click();
  await expect(page.locator('#textarea')).toHaveValue(/---/);

  // Runtime locale change propagates localized labels & tooltips to native format payload
  await page.evaluate(() => {
    I18n.configure({ locale: 'zh-Hans', messages: {} });
    NativeChrome.sync();
  });
  await expect.poll(() => page.evaluate(() => {
    const p = window.__formatPayloads.at(-1);
    return p ? [p.insertLabel, p.editLabel, p.sourceLabel, p.doneLabel] : null;
  })).toEqual(['插入', '编辑', '源码', '完成']);

  // Frozen guard blocks native format actions, mode switches, and Done
  await page.evaluate(() => { window.setQuitFrozen(true); });
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.frozen)).toBe(true);
  expect(await page.evaluate(() => window.__nativeFormatAction('italic', 260))).toBe(false);
  expect(await page.evaluate(() => window.__nativeFormatSetMode('edit'))).toBe(false);
  expect(await page.evaluate(() => window.__nativeFormatDone())).toBe(false);
  await page.evaluate(() => { window.setQuitFrozen(false); });
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.frozen)).toBe(false);

  // Done exits editing and syncs visible: false
  expect(await page.evaluate(() => window.__nativeFormatDone())).toBe(true);
  await expect(page.locator('#source')).toBeHidden();
  await expect(page.locator('#content')).toHaveAttribute('contenteditable', 'false');
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.visible)).toBe(false);

  // Read-only / readError keeps native format hidden and blocks actions
  await page.evaluate(() => loadContent('/tmp/err.md', '', 660, false, false, { readError: true }));
  await page.evaluate(() => NativeChrome.toggleEditing());
  expect(await page.evaluate(() => NativeFormat.snapshot().visible)).toBe(false);
  expect(await page.evaluate(() => window.__nativeFormatAction('bold', 240))).toBe(false);
});

test('entering edit mode at scrollTop 0 keeps H1 clear of titlebar and floating format bar', async ({ page }) => {
  await bootNative(page, { width: 960, height: 720 });
  await page.evaluate(() => {
    document.documentElement.style.setProperty('--titlebar-h', '40px');
  });
  await page.evaluate((md) => loadContent('/tmp/h1-clearance.md', md, 660, false, false), SAMPLE_MD);
  await expect(page.locator('#content h1')).toHaveText('Title');

  // Verify body does NOT clobber --titlebar-h back to 0px
  const inheritedTb = await page.evaluate(() => getComputedStyle(document.body).getPropertyValue('--titlebar-h').trim());
  expect(inheritedTb).toBe('40px');

  await page.evaluate(() => {
    document.querySelector('.scroll-wrap').scrollTop = 0;
  });
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect.poll(() => page.evaluate(() => window.__formatPayloads.at(-1)?.visible)).toBe(true);

  const metrics = await page.evaluate(() => {
    const wrap = document.querySelector('.scroll-wrap');
    const h1 = document.querySelector('#content h1');
    return {
      scrollTop: wrap.scrollTop,
      wrapTop: Math.round(wrap.getBoundingClientRect().top),
      h1Top: Math.round(h1.getBoundingClientRect().top),
    };
  });
  expect(metrics.scrollTop).toBe(0);
  expect(metrics.wrapTop).toBe(0);
  // 40pt titlebar + 6pt gap + 42pt floating format pill = 88pt; H1 must sit cleanly below it.
  expect(metrics.h1Top).toBeGreaterThanOrEqual(92);
});
