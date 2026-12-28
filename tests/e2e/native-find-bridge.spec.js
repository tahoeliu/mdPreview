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

async function bootPage(page, { width = 920, height = 700, withBridge = true } = {}) {
  await page.setViewportSize({ width, height });
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && typeof openFindBar === 'function' && !!window.NativeFind);
  await page.evaluate(({ withBridge }) => {
    window.__findPayloads = [];
    if (withBridge) {
      window.pywebview = {
        api: {
          set_dirty() {},
          startup_ready() {},
          document_presented() {},
          sync_native_chrome() {},
          sync_native_find(state) { window.__findPayloads.push(state); return true; },
        },
      };
    } else {
      window.pywebview = undefined;
    }
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  }, { withBridge });
}

test('stays inactive until BOTH native install and bridge succeed, preserving DOM find fallback', async ({ page }) => {
  await bootPage(page, { withBridge: false });
  await page.evaluate((md) => loadContent('/tmp/nf-fallback.md', md, 660, false, false), SAMPLE_MD);

  // Script load alone does NOT auto-activate
  expect(await page.evaluate(() => ({
    attr: document.documentElement.dataset.nativeFind,
    active: NativeFind.isActive(),
  }))).toEqual({ attr: undefined, active: false });

  // DOM find fallback works normally
  await page.evaluate(() => openFindBar());
  await expect(page.locator('#findBar')).toHaveClass(/visible/);
  await expect(page.locator('#findInput')).toBeFocused();
  await page.locator('#findInput').fill('needle');
  await expect(page.locator('#findCount')).toHaveText('1/3');
  await page.keyboard.press('Escape');
  await expect(page.locator('#findBar')).not.toHaveClass(/visible/);

  // Native ready without bridge -> still inactive (repeated bind() must be idempotent)
  await page.evaluate(() => {
    NativeFind.bind();
    NativeFind.bind();
    window.__nativeFindAvailable = true;
    window.dispatchEvent(new CustomEvent('native-find-ready'));
  });
  expect(await page.evaluate(() => ({
    attr: document.documentElement.dataset.nativeFind,
    active: NativeFind.isActive(),
  }))).toEqual({ attr: undefined, active: false });

  // Late bridge attaches and fires pywebviewready -> activates and sets data-native-find="true"
  await page.evaluate(() => {
    window.__findPayloads = [];
    window.pywebview = {
      api: {
        set_dirty() {}, startup_ready() {}, document_presented() {}, sync_native_chrome() {},
        sync_native_find(state) { window.__findPayloads.push(state); return true; },
      },
    };
    window.dispatchEvent(new Event('pywebviewready'));
  });
  expect(await page.evaluate(() => ({
    attr: document.documentElement.dataset.nativeFind,
    active: NativeFind.isActive(),
    payloads: window.__findPayloads.length,
  }))).toEqual({ attr: 'true', active: true, payloads: 1 });

  // Re-installing after activation is idempotent and does not duplicate open/sync payloads
  await page.evaluate(() => {
    window.__findPayloads = [];
    NativeFind.install({ available: true });
    NativeFind.install({ available: true });
  });
  expect(await page.evaluate(() => ({
    active: NativeFind.isActive(),
    extraPayloads: window.__findPayloads.length,
  }))).toEqual({ active: true, extraPayloads: 0 });
  await page.evaluate(() => openFindBar());
  expect(await page.evaluate(() => window.__findPayloads.length)).toBe(1);
});

test('source mode preserves native focus (no textarea focus steal or source mutation) across typing, Cmd+G, Shift+Cmd+G, Cmd+F, Esc', async ({ page }) => {
  await bootPage(page, { withBridge: true });
  await page.evaluate(async () => {
    await loadContent('/tmp/nf-source.md', 'İ prefix beta\nBETA\ngamma', 660, false, false);
    await NativeChrome.setMode('source');
    document.getElementById('textarea').setSelectionRange(0, 0);
    NativeFind.install({ available: true });
    window.__findPayloads = [];
  });

  const beforeDoc = await page.locator('#textarea').inputValue();

  // Open find -> syncs visible=true, source=true, focus='find'
  await page.evaluate(() => openFindBar());
  const openPayload = await page.evaluate(() => window.__findPayloads[window.__findPayloads.length - 1]);
  expect(openPayload.visible).toBe(true);
  expect(openPayload.source).toBe(true);
  expect(openPayload.focus).toBe('find');

  // Simulate AppKit NSSearchField taking native focus (document loses focus)
  await page.evaluate(() => {
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    NativeFind.setNativeFocus(true, 'find');
    NativeFind.setQuery('beta');
  });
  const afterType = await page.evaluate(() => {
    const ta = document.getElementById('textarea');
    return {
      doc: ta.value,
      activeId: document.activeElement ? document.activeElement.id : null,
      selected: ta.value.slice(ta.selectionStart, ta.selectionEnd),
      count: document.getElementById('findCount').textContent,
    };
  });
  expect(afterType.doc).toBe(beforeDoc);
  expect(afterType.activeId).not.toBe('textarea');
  expect(afterType.selected).toBe('beta');
  expect(afterType.count).toBe('1/2');

  // Next (Cmd+G) and Prev (Shift+Cmd+G) must NOT steal focus to textarea
  await page.evaluate(() => NativeFind.next());
  const afterNext = await page.evaluate(() => {
    const ta = document.getElementById('textarea');
    return {
      activeId: document.activeElement ? document.activeElement.id : null,
      selected: ta.value.slice(ta.selectionStart, ta.selectionEnd),
      count: document.getElementById('findCount').textContent,
    };
  });
  expect(afterNext.activeId).not.toBe('textarea');
  expect(afterNext.selected).toBe('BETA');
  expect(afterNext.count).toBe('2/2');

  await page.evaluate(() => NativeFind.prev());
  const afterPrev = await page.evaluate(() => {
    const ta = document.getElementById('textarea');
    return {
      activeId: document.activeElement ? document.activeElement.id : null,
      selected: ta.value.slice(ta.selectionStart, ta.selectionEnd),
      count: document.getElementById('findCount').textContent,
    };
  });
  expect(afterPrev.activeId).not.toBe('textarea');
  expect(afterPrev.selected).toBe('beta');
  expect(afterPrev.count).toBe('1/2');

  // Cmd+F again while native find is focused toggles close and returns focus to textarea
  await page.evaluate(() => openFindBar());
  const afterToggleClose = await page.evaluate(() => ({
    visible: document.getElementById('findBar').classList.contains('visible'),
    activeId: document.activeElement ? document.activeElement.id : null,
    lastVisible: window.__findPayloads[window.__findPayloads.length - 1].visible,
  }));
  expect(afterToggleClose).toEqual({ visible: false, activeId: 'textarea', lastVisible: false });

  // Re-open, then Esc (NativeFind.close) closes and returns focus to textarea
  await page.evaluate(() => {
    openFindBar();
    NativeFind.setNativeFocus(true, 'replace');
    NativeFind.close();
  });
  expect(await page.evaluate(() => ({
    visible: document.getElementById('findBar').classList.contains('visible'),
    activeId: document.activeElement ? document.activeElement.id : null,
  }))).toEqual({ visible: false, activeId: 'textarea' });
});

test('retains original literal across-formatting preview Find and case-insensitive source Replace / Replace All', async ({ page }) => {
  await bootPage(page, { withBridge: true });
  await page.evaluate(() => {
    loadContent('/tmp/nf-semantics.md', 'İ before [**one** two](https://example.test).', 660, false, false);
    NativeFind.install({ available: true });
  });

  // Preview mode: literal match across inline Markdown formatting
  await page.evaluate(() => {
    openFindBar();
    NativeFind.setNativeFocus(true, 'find');
    NativeFind.setQuery('ONE TWO.');
  });
  await expect(page.locator('#findCount')).toHaveText('1/1');
  await expect(page.locator('#content mark.find-highlight.current')).toHaveText(['one', ' two', '.'], { useInnerText: true });
  await page.evaluate(() => NativeFind.close());
  await expect(page.locator('#content mark.find-highlight.current')).toHaveCount(0);
  await expect(page.locator('#content a strong')).toHaveText('one');

  // Source mode: case-insensitive literal Replace and Replace All with $& literal replacement
  await page.evaluate(async () => {
    await loadContent('/tmp/nf-replace.md', 'a.b A.B axb', 660, false, false);
    await NativeChrome.setMode('source');
    document.getElementById('textarea').setSelectionRange(0, 0);
    window.__findPayloads = [];
    openFindBar();
    NativeFind.setNativeFocus(true, 'find');
    NativeFind.setQuery('a.b');
  });
  await expect(page.locator('#findCount')).toHaveText('1/2');

  await page.evaluate(() => {
    NativeFind.setNativeFocus(true, 'replace');
    NativeFind.replaceOne('$&');
  });
  await expect(page.locator('#textarea')).toHaveValue('$& A.B axb');
  await expect(page.locator('#findCount')).toHaveText('1/1');
  const afterReplacePayload = await page.evaluate(() => window.__findPayloads[window.__findPayloads.length - 1]);
  expect(afterReplacePayload.focus).toBe('replace');

  await page.evaluate(() => NativeFind.replaceAll('$&'));
  await expect(page.locator('#textarea')).toHaveValue('$& $& axb');
  await expect(page.locator('#findCount')).toHaveText('0/0');
});

test('no frame push and no double toolbar offset across reading, edit, and native-format modes', async ({ page }) => {
  await bootPage(page, { withBridge: true });
  await page.evaluate(async (md) => {
    await loadContent('/tmp/nf-layout.md', md, 660, false, false);
    NativeFind.install({ available: true });
  }, SAMPLE_MD);

  const measure = () => page.evaluate(() => {
    const r = (el) => {
      const b = el.getBoundingClientRect();
      return { top: Math.round(b.top), left: Math.round(b.left), width: Math.round(b.width), height: Math.round(b.height) };
    };
    return { scrollWrap: r(document.querySelector('.scroll-wrap')), page: r(document.getElementById('page')) };
  });

  // Wait for WebKit layout/fonts to settle before taking the baseline reading measurement
  await page.evaluate(async () => {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  });

  // Reading mode: topOffset clears native titlebar (tb + 4 = 44), no frame push
  const readingBefore = await measure();
  await page.evaluate(() => { window.__findPayloads = []; openFindBar(); });
  const readingAfter = await measure();
  expect(readingAfter).toEqual(readingBefore);
  expect(await page.evaluate(() => window.__findPayloads[window.__findPayloads.length - 1].topOffset)).toBe(44);
  await page.evaluate(() => NativeFind.close());

  // Rendered edit mode with web edit-bar: topOffset clears web edit-bar, no frame push
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect(page.locator('.edit-bar:not(.source-bar)')).toBeVisible();
  const editBefore = await measure();
  await page.evaluate(() => { window.__findPayloads = []; openFindBar(); });
  const editAfter = await measure();
  expect(editAfter).toEqual(editBefore);
  const webBarOffset = await page.evaluate(() => window.__findPayloads[window.__findPayloads.length - 1].topOffset);
  expect(webBarOffset).toBeGreaterThan(0);

  // When native format bar owns top chrome (data-native-format="true"), topOffset clears native titlebar + format bar (tb + 52 = 92)
  await page.evaluate(() => {
    document.documentElement.dataset.nativeFormat = 'true';
    window.__findPayloads = [];
    NativeFind.sync({ force: true });
  });
  expect(await page.evaluate(() => window.__findPayloads[window.__findPayloads.length - 1].topOffset)).toBe(92);
});
