const { test, expect } = require('@playwright/test');

function buildLongSameHeadingMarkdown() {
  const paragraphs = [];
  for (let i = 1; i <= 40; i++) {
    if (i === 18 || i === 28) {
      paragraphs.push(
        `Repeated benchmark paragraph with **bold emphasis** and \`inline code\` for occurrence disambiguation across long sections.`
      );
    } else {
      paragraphs.push(
        `Paragraph ${String(i).padStart(2, '0')} explores **native reading continuity** with [reference link ${i}](https://example.test/p/${i}) and \`token_${i}\` so scrolling mid-section stays anchored without jumping back to the top heading.`
      );
    }
  }
  return `# Long Reading Section\n\n${paragraphs.join('\n\n')}\n`;
}

const LONG_MD = buildLongSameHeadingMarkdown();

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 640 });
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function' && typeof toggleView === 'function');
  await page.evaluate(() => {
    window.pywebview = {
      api: {
        set_dirty() {},
        startup_ready() {},
        document_presented() {},
        sync_native_chrome() {},
      },
    };
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
});

test('native-chrome preserves mid-section paragraph across rendered -> source -> rendered with pristine dirty state', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/long-same-heading.md', md, 660, false, false), LONG_MD);
  await expect(page.locator('#content h1')).toHaveText('Long Reading Section');

  const targetMarker = 'Paragraph 22 explores';

  // Scroll so Paragraph 22 is the topmost visible paragraph in rendered reading mode.
  const before = await page.evaluate((marker) => {
    const wrap = document.querySelector('.scroll-wrap');
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes(marker));
    if (!target) throw new Error('Target paragraph not found');
    const wrapRect = wrap.getBoundingClientRect();
    const top = target.getBoundingClientRect().top - wrapRect.top + wrap.scrollTop + 2;
    wrap.scrollTop = Math.max(0, top);
    wrap.dispatchEvent(new Event('scroll'));
    return { scrollTop: wrap.scrollTop };
  }, targetMarker);

  expect(before.scrollTop).toBeGreaterThan(400);
  await page.waitForTimeout(100);

  // Switch rendered -> source via NativeChrome.
  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();

  const sourceState = await page.evaluate((marker) => {
    const textarea = document.getElementById('textarea');
    const wrap = document.querySelector('.scroll-wrap');
    const md = textarea.value;
    const markerIdx = md.indexOf(marker);
    const markerLine = (md.slice(0, markerIdx).match(/\n/g) || []).length;
    const caretLine = (md.slice(0, textarea.selectionStart).match(/\n/g) || []).length;
    const lineTop = sourceLineTop(markerLine);
    return {
      scrollTop: wrap.scrollTop,
      caretLine,
      markerLine,
      lineInView: lineTop !== null && lineTop >= wrap.scrollTop - 80 && lineTop <= wrap.scrollTop + wrap.clientHeight,
      dirty: isDirty,
      unchanged: md === textarea.value,
      value: md,
    };
  }, targetMarker);

  expect(sourceState.dirty).toBe(false);
  expect(sourceState.value).toBe(LONG_MD);
  expect(sourceState.scrollTop).toBeGreaterThan(200);
  expect(sourceState.caretLine).toBe(sourceState.markerLine);
  expect(sourceState.lineInView).toBe(true);

  // Switch source -> rendered edit mode, verify Paragraph 22 remains visible.
  await page.evaluate(() => NativeChrome.setMode('edit'));
  await expect(page.locator('#content')).toBeVisible();

  const editState = await page.evaluate((marker) => {
    const wrap = document.querySelector('.scroll-wrap');
    const wrapRect = wrap.getBoundingClientRect();
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes(marker));
    const rect = target.getBoundingClientRect();
    return {
      scrollTop: wrap.scrollTop,
      visible: rect.bottom > wrapRect.top && rect.top < wrapRect.bottom,
      nearTop: rect.top - wrapRect.top >= -80 && rect.top - wrapRect.top <= wrapRect.height * 0.6,
      dirty: isDirty,
      value: document.getElementById('textarea').value,
    };
  }, targetMarker);

  expect(editState.dirty).toBe(false);
  expect(editState.value).toBe(LONG_MD);
  expect(editState.scrollTop).toBeGreaterThan(400);
  expect(editState.visible).toBe(true);
  expect(editState.nearTop).toBe(true);

  // Round-trip back to source and leave back to reading mode; verify position & pristine state.
  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();
  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect(page.locator('#content')).toBeVisible();

  const readingState = await page.evaluate((marker) => {
    const wrap = document.querySelector('.scroll-wrap');
    const wrapRect = wrap.getBoundingClientRect();
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes(marker));
    const rect = target.getBoundingClientRect();
    return {
      scrollTop: wrap.scrollTop,
      visible: rect.bottom > wrapRect.top && rect.top < wrapRect.bottom,
      dirty: isDirty,
      value: document.getElementById('textarea').value,
    };
  }, targetMarker);

  expect(readingState.dirty).toBe(false);
  expect(readingState.value).toBe(LONG_MD);
  expect(readingState.scrollTop).toBeGreaterThan(400);
  expect(readingState.visible).toBe(true);
});

test('native-chrome tracks source caret/scroll movement to a different paragraph under the same heading', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/long-same-heading.md', md, 660, false, false), LONG_MD);
  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();

  const targetMarker = 'Paragraph 33 explores';
  await page.evaluate((marker) => {
    const textarea = document.getElementById('textarea');
    const md = textarea.value;
    const idx = md.indexOf(marker);
    const line = (md.slice(0, idx).match(/\n/g) || []).length;
    textarea.focus({ preventScroll: true });
    textarea.setSelectionRange(idx, idx);
    scrollTextareaToLine(line, 40);
  }, targetMarker);

  await page.evaluate(() => NativeChrome.toggleEditing());
  await expect(page.locator('#content')).toBeVisible();

  const renderedState = await page.evaluate((marker) => {
    const wrap = document.querySelector('.scroll-wrap');
    const wrapRect = wrap.getBoundingClientRect();
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes(marker));
    const rect = target.getBoundingClientRect();
    return {
      visible: rect.bottom > wrapRect.top && rect.top < wrapRect.bottom,
      dirty: isDirty,
      value: document.getElementById('textarea').value,
    };
  }, targetMarker);

  expect(renderedState.visible).toBe(true);
  expect(renderedState.dirty).toBe(false);
  expect(renderedState.value).toBe(LONG_MD);
});

test('native-chrome preserves caret paragraph in rendered edit mode when switching to source', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/long-same-heading.md', md, 660, false, false), LONG_MD);
  await page.evaluate(() => NativeChrome.setMode('edit'));

  const targetMarker = 'Paragraph 25 explores';
  await page.evaluate((marker) => {
    const wrap = document.querySelector('.scroll-wrap');
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes(marker));
    const wrapRect = wrap.getBoundingClientRect();
    // Scroll so target is in the middle of the viewport, not at the top.
    wrap.scrollTop = Math.max(0, target.getBoundingClientRect().top - wrapRect.top + wrap.scrollTop - 220);
    wrap.dispatchEvent(new Event('scroll'));

    const range = document.createRange();
    range.setStart(target.firstChild, 12);
    range.collapse(true);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    document.dispatchEvent(new Event('selectionchange'));
  }, targetMarker);

  await page.waitForTimeout(50);
  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();

  const sourceState = await page.evaluate((marker) => {
    const textarea = document.getElementById('textarea');
    const md = textarea.value;
    const markerIdx = md.indexOf(marker);
    const markerLine = (md.slice(0, markerIdx).match(/\n/g) || []).length;
    const caretLine = (md.slice(0, textarea.selectionStart).match(/\n/g) || []).length;
    return { caretLine, markerLine, dirty: isDirty, value: md };
  }, targetMarker);

  expect(sourceState.caretLine).toBe(sourceState.markerLine);
  expect(sourceState.dirty).toBe(false);
  expect(sourceState.value).toBe(LONG_MD);
});

test('native-chrome disambiguates repeated identical paragraphs by occurrence', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/long-same-heading.md', md, 660, false, false), LONG_MD);

  const repeatedMarker = 'Repeated benchmark paragraph';
  await page.evaluate((marker) => {
    const wrap = document.querySelector('.scroll-wrap');
    const matches = Array.from(document.querySelectorAll('#content p')).filter((p) => p.textContent.includes(marker));
    if (matches.length < 2) throw new Error('Expected at least 2 repeated paragraphs');
    const second = matches[1];
    const wrapRect = wrap.getBoundingClientRect();
    wrap.scrollTop = Math.max(0, second.getBoundingClientRect().top - wrapRect.top + wrap.scrollTop + 2);
    wrap.dispatchEvent(new Event('scroll'));
  }, repeatedMarker);
  await page.waitForTimeout(100);

  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();

  const sourceState = await page.evaluate((marker) => {
    const textarea = document.getElementById('textarea');
    const md = textarea.value;
    const firstIdx = md.indexOf(marker);
    const secondIdx = md.indexOf(marker, firstIdx + 1);
    const firstLine = (md.slice(0, firstIdx).match(/\n/g) || []).length;
    const secondLine = (md.slice(0, secondIdx).match(/\n/g) || []).length;
    const caretLine = (md.slice(0, textarea.selectionStart).match(/\n/g) || []).length;
    return { firstLine, secondLine, caretLine, dirty: isDirty, value: md };
  }, repeatedMarker);

  expect(sourceState.caretLine).toBe(sourceState.secondLine);
  expect(sourceState.caretLine).toBeGreaterThan(sourceState.firstLine);
  expect(sourceState.dirty).toBe(false);
  expect(sourceState.value).toBe(LONG_MD);

  await page.evaluate(() => NativeChrome.setMode('edit'));
  await expect(page.locator('#content')).toBeVisible();

  const backState = await page.evaluate((marker) => {
    const wrap = document.querySelector('.scroll-wrap');
    const wrapRect = wrap.getBoundingClientRect();
    const matches = Array.from(document.querySelectorAll('#content p')).filter((p) => p.textContent.includes(marker));
    const secondRect = matches[1].getBoundingClientRect();
    return {
      secondVisible: secondRect.bottom > wrapRect.top && secondRect.top < wrapRect.bottom,
      dirty: isDirty,
      value: document.getElementById('textarea').value,
    };
  }, repeatedMarker);

  expect(backState.secondVisible).toBe(true);
  expect(backState.dirty).toBe(false);
  expect(backState.value).toBe(LONG_MD);
});

test('legacy mode retains heading-based toggle sync without native-chrome', async ({ page }) => {
  await page.evaluate(() => {
    document.body.classList.remove('native-chrome');
    delete document.documentElement.dataset.nativeChrome;
  });
  await page.evaluate((md) => loadContent('/tmp/legacy-long.md', md, 720, false, false), LONG_MD);

  await page.evaluate(() => {
    const wrap = document.querySelector('.scroll-wrap');
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes('Paragraph 22 explores'));
    const wrapRect = wrap.getBoundingClientRect();
    wrap.scrollTop = Math.max(0, target.getBoundingClientRect().top - wrapRect.top + wrap.scrollTop - 36);
    wrap.dispatchEvent(new Event('scroll'));
  });
  await page.waitForTimeout(100);

  await page.evaluate(() => toggleView());
  await expect(page.locator('#source')).toBeVisible();

  const legacyState = await page.evaluate(() => {
    const textarea = document.getElementById('textarea');
    const caretLine = (textarea.value.slice(0, textarea.selectionStart).match(/\n/g) || []).length;
    return { caretLine, dirty: isDirty };
  });

  expect(legacyState.caretLine).toBe(0);
  expect(legacyState.dirty).toBe(false);
});

function buildRichConstructsMarkdown() {
  const filler = (prefix, count) =>
    Array.from({ length: count }, (_, i) => `${prefix} filler paragraph ${i + 1} with steady vertical height to keep the document scrollable across multiple viewports.`).join('\n\n');

  return [
    '---',
    'title: Rich Position Continuity',
    '---',
    '',
    'Main Setext Title',
    '=================',
    '',
    filler('Intro', 8),
    '',
    '| Metric | Value | Notes |',
    '| --- | --- | --- |',
    '| Latency | 12ms | Measured locally |',
    '| Throughput | 480/s | Sustained load |',
    '',
    filler('Post-table', 6),
    '',
    'Setext Subheading Anchor',
    '------------------------',
    '',
    filler('Post-setext', 6),
    '',
    '    // Indented four-space code block anchor',
    '    const indentedValue = 42;',
    '    console.log(indentedValue);',
    '',
    filler('Post-code', 6),
    '',
    '> Repeated blockquote content for duplicate disambiguation.',
    '',
    filler('Mid-quote', 5),
    '',
    '> Repeated blockquote content for duplicate disambiguation.',
    '',
    '- Outer list item one',
    '  - Nested child A',
    '- Outer list item two target',
    '  - Nested child B',
    '- Outer list item three',
    '',
    filler('Trailing', 10),
    '',
    'Paragraph referencing a footnote[^note1].',
    '',
    '[^note1]: Footnote definition skipped from top-level block mapping.',
    '',
  ].join('\n');
}

const RICH_MD = buildRichConstructsMarkdown();

test('native-chrome anchors tables, setext headings, indented code, duplicate blockquotes, and nested lists with frontmatter and footnotes', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/rich-constructs.md', md, 660, false, false), RICH_MD);
  await expect(page.locator('#content h1')).toHaveText('Main Setext Title');

  const checks = [
    {
      name: 'table',
      locate: () => document.querySelector('#content .table-wrap'),
      marker: '| Metric | Value | Notes |',
    },
    {
      name: 'setext heading',
      locate: () => Array.from(document.querySelectorAll('#content h2')).find((h) => h.textContent.includes('Setext Subheading Anchor')),
      marker: 'Setext Subheading Anchor',
    },
    {
      name: 'indented code block',
      locate: () => Array.from(document.querySelectorAll('#content pre')).find((p) => p.textContent.includes('indentedValue')),
      marker: '    // Indented four-space code block anchor',
    },
    {
      name: 'second duplicate blockquote',
      locate: () => Array.from(document.querySelectorAll('#content blockquote'))[1],
      marker: '> Repeated blockquote content for duplicate disambiguation.',
      occurrence: 2,
    },
    {
      name: 'nested list outer item',
      locate: () => Array.from(document.querySelectorAll('#content > ul > li'))[1],
      marker: '- Outer list item two target',
    },
  ];

  for (const item of checks) {
    await page.evaluate(({ name }) => {
      const wrap = document.querySelector('.scroll-wrap');
      let el = null;
      if (name === 'table') el = document.querySelector('#content .table-wrap');
      else if (name === 'setext heading') el = Array.from(document.querySelectorAll('#content h2')).find((h) => h.textContent.includes('Setext Subheading Anchor'));
      else if (name === 'indented code block') el = Array.from(document.querySelectorAll('#content pre')).find((p) => p.textContent.includes('indentedValue'));
      else if (name === 'second duplicate blockquote') el = Array.from(document.querySelectorAll('#content blockquote'))[1];
      else if (name === 'nested list outer item') el = Array.from(document.querySelectorAll('#content > ul > li'))[1];
      if (!el) throw new Error('Element not found for ' + name);
      const wrapRect = wrap.getBoundingClientRect();
      wrap.scrollTop = Math.max(0, el.getBoundingClientRect().top - wrapRect.top + wrap.scrollTop + 2);
      wrap.dispatchEvent(new Event('scroll'));
    }, { name: item.name });
    await page.waitForTimeout(50);

    await page.evaluate(() => NativeChrome.setMode('source'));
    await expect(page.locator('#source')).toBeVisible();

    const sourceState = await page.evaluate(({ marker, occurrence }) => {
      const textarea = document.getElementById('textarea');
      const md = textarea.value;
      let idx = md.indexOf(marker);
      if (occurrence === 2) idx = md.indexOf(marker, idx + 1);
      const expectedLine = (md.slice(0, idx).match(/\n/g) || []).length;
      const caretLine = (md.slice(0, textarea.selectionStart).match(/\n/g) || []).length;
      return { expectedLine, caretLine, dirty: isDirty, pristine: md === textarea.value, value: md };
    }, { marker: item.marker, occurrence: item.occurrence || 1 });

    expect(sourceState.caretLine, `${item.name} caretLine`).toBe(sourceState.expectedLine);
    expect(sourceState.dirty, `${item.name} dirty`).toBe(false);
    expect(sourceState.value).toBe(RICH_MD);

    await page.evaluate(() => NativeChrome.toggleEditing());
    await expect(page.locator('#content')).toBeVisible();

    const backVisible = await page.evaluate(({ name }) => {
      const wrap = document.querySelector('.scroll-wrap');
      const wrapRect = wrap.getBoundingClientRect();
      let el = null;
      if (name === 'table') el = document.querySelector('#content .table-wrap');
      else if (name === 'setext heading') el = Array.from(document.querySelectorAll('#content h2')).find((h) => h.textContent.includes('Setext Subheading Anchor'));
      else if (name === 'indented code block') el = Array.from(document.querySelectorAll('#content pre')).find((p) => p.textContent.includes('indentedValue'));
      else if (name === 'second duplicate blockquote') el = Array.from(document.querySelectorAll('#content blockquote'))[1];
      else if (name === 'nested list outer item') el = Array.from(document.querySelectorAll('#content > ul > li'))[1];
      const rect = el.getBoundingClientRect();
      return { visible: rect.bottom > wrapRect.top && rect.top < wrapRect.bottom, dirty: isDirty };
    }, { name: item.name });

    expect(backVisible.visible, `${item.name} visible after return`).toBe(true);
    expect(backVisible.dirty, `${item.name} pristine after return`).toBe(false);
  }
});

test('native-chrome preserves position across dirty edits in both rendered and source modes', async ({ page }) => {
  await page.evaluate((md) => loadContent('/tmp/dirty-position.md', md, 660, false, false), LONG_MD);
  await page.evaluate(() => NativeChrome.setMode('edit'));

  // Edit Paragraph 24 in rendered mode (marks renderedDirty + isDirty).
  await page.evaluate(() => {
    const wrap = document.querySelector('.scroll-wrap');
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes('Paragraph 24 explores'));
    const wrapRect = wrap.getBoundingClientRect();
    wrap.scrollTop = Math.max(0, target.getBoundingClientRect().top - wrapRect.top + wrap.scrollTop - 160);
    target.firstChild.textContent = 'Paragraph 24 edited-in-rendered explores ';
    const range = document.createRange();
    range.setStart(target.firstChild, 15);
    range.collapse(true);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    document.getElementById('content').dispatchEvent(new Event('input', { bubbles: true }));
  });

  await page.evaluate(() => NativeChrome.setMode('source'));
  await expect(page.locator('#source')).toBeVisible();

  const afterRenderedEdit = await page.evaluate(() => {
    const textarea = document.getElementById('textarea');
    const md = textarea.value;
    const idx = md.indexOf('Paragraph 24 edited-in-rendered');
    const expectedLine = (md.slice(0, idx).match(/\n/g) || []).length;
    const caretLine = (md.slice(0, textarea.selectionStart).match(/\n/g) || []).length;
    return { found: idx >= 0, expectedLine, caretLine, dirty: isDirty };
  });

  expect(afterRenderedEdit.found).toBe(true);
  expect(afterRenderedEdit.caretLine).toBe(afterRenderedEdit.expectedLine);
  expect(afterRenderedEdit.dirty).toBe(true);

  // Now edit Paragraph 31 in source mode and switch back to rendered edit mode.
  await page.evaluate(() => {
    const textarea = document.getElementById('textarea');
    const marker = 'Paragraph 31 explores';
    const nextVal = textarea.value.replace(marker, 'Paragraph 31 edited-in-source explores');
    textarea.value = nextVal;
    const idx = nextVal.indexOf('Paragraph 31 edited-in-source');
    const line = (nextVal.slice(0, idx).match(/\n/g) || []).length;
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    textarea.focus({ preventScroll: true });
    textarea.setSelectionRange(idx, idx);
    scrollTextareaToLine(line, 40);
  });

  await page.evaluate(() => NativeChrome.setMode('edit'));
  await expect(page.locator('#content')).toBeVisible();

  const afterSourceEdit = await page.evaluate(() => {
    const wrap = document.querySelector('.scroll-wrap');
    const wrapRect = wrap.getBoundingClientRect();
    const target = Array.from(document.querySelectorAll('#content p')).find((p) => p.textContent.includes('Paragraph 31 edited-in-source'));
    if (!target) return { found: false, visible: false, dirty: isDirty };
    const rect = target.getBoundingClientRect();
    return { found: true, visible: rect.bottom > wrapRect.top && rect.top < wrapRect.bottom, dirty: isDirty };
  });

  expect(afterSourceEdit.found).toBe(true);
  expect(afterSourceEdit.visible).toBe(true);
  expect(afterSourceEdit.dirty).toBe(true);
});
