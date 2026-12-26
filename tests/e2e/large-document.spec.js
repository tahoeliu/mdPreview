const { test, expect } = require('@playwright/test');

test('paste cannot modify a partially rendered preview or remove its unread tail', async ({ page }) => {
  await page.goto('/');
  const result = await page.evaluate(async () => {
    const doc = Array.from({length: 15}, (_, i) => '## Section ' + i + '\n\n' + 'ordinary paragraph '.repeat(450) + '\n\n').join('');
    let clipboardReads = 0;
    window.pywebview = {api: {read_clipboard() {
      clipboardReads++;
      return {format: 'markdown', content: 'Unexpected clipboard text'};
    }}};
    await loadContent('/tmp/large-paste.md', doc, 720, false, false, {readingPosition: {}});
    const partial = window.__mdPartialRender;
    const content = document.getElementById('content');
    const heading = content.querySelector('h2');
    const range = document.createRange();
    range.selectNodeContents(heading);
    range.collapse(false);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
    pasteMdIntoRendered('Unexpected direct paste');
    await pasteAsMarkdown();
    await window.__mdRenderComplete();
    return {
      partial, clipboardReads, textUnchanged: getCurrentMarkdown() === doc,
      lastHeading: content.querySelector('h2:last-of-type')?.textContent,
    };
  });
  expect(result).toEqual({partial: true, clipboardReads: 0, textUnchanged: true, lastHeading: 'Section 14'});
});

test('normal large-document opens still render progressively with native reading-position metadata', async ({ page }) => {
  await page.goto('/');
  const rendered = await page.evaluate(async () => {
    const doc = Array.from({length: 15}, (_, i) => '## Section ' + i + '\n\n' + 'ordinary paragraph '.repeat(450) + '\n\n').join('');
    await loadContent('/tmp/large-document.md', doc, 720, false, false, {readingPosition: {}});
    const content = document.getElementById('content');
    const initialHeadingCount = content.querySelectorAll('h2').length;
    await window.__mdRenderComplete();
    return {initialHeadingCount, finalHeadingCount: content.querySelectorAll('h2').length};
  });
  expect(rendered.initialHeadingCount).toBeGreaterThan(0);
  expect(rendered.initialHeadingCount).toBeLessThan(15);
  expect(rendered.finalHeadingCount).toBe(15);
});

test('preview formatting is available only after the whole large document has rendered', async ({ page }) => {
  await page.goto('/');
  const result = await page.evaluate(async () => {
    const doc = Array.from({length: 15}, (_, i) =>
      '## Section ' + i + '\n\n`example` ' + 'ordinary paragraph '.repeat(450) + '\n\n').join('');
    await loadContent('/tmp/large-document.md', doc, 720, false, false, {settings: {format_bar: true}});
    const content = document.getElementById('content');
    const firstCode = content.querySelector('code');
    const selection = getSelection();
    selection.collapse(firstCode.firstChild, 0);
    const button = document.querySelector('.edit-bar [data-kind="code"]');
    // Dispatch directly to verify the editing entry point as well as the
    // toolbar state. Some actions edit DOM without an input event beforehand.
    button.dispatchEvent(new MouseEvent('click'));
    const keptCode = firstCode.isConnected;
    window.formatToolbar.refresh();
    const disabledWhileLoading = button.disabled;
    await window.__mdRenderComplete();
    return {keptCode, disabledWhileLoading, enabledAfterLoading: !button.disabled};
  });
  expect(result).toEqual({keptCode: true, disabledWhileLoading: true, enabledAfterLoading: true});
});

test('a failed progressive render keeps the partial preview read-only and blocks output', async ({ page }) => {
  await page.goto('/');
  const result = await page.evaluate(async () => {
    const doc = ('## Section\n\n' + 'ordinary paragraph '.repeat(450) + '\n\n').repeat(15);
    const parse = MarkdownPipeline.parse;
    MarkdownPipeline.parse = text => {
      if (text !== doc && text.startsWith('## Section') && document.getElementById('content').querySelector('h2')) {
        throw new Error('injected progressive parse failure');
      }
      return parse(text);
    };
    await loadContent('/tmp/partial-failure.md', doc, 720, false, false);
    let outputBlocked = false;
    try {
      const restore = await OutputPrep.prepare('pdf');
      restore();
    } catch (error) {
      outputBlocked = error.message === 'injected progressive parse failure';
    } finally {
      MarkdownPipeline.parse = parse;
    }
    const content = document.getElementById('content');
    const beforeInput = new InputEvent('beforeinput', {bubbles: true, cancelable: true});
    const editingBlocked = !content.dispatchEvent(beforeInput) && content.hasAttribute('data-partial');
    await toggleView();
    const originalIntact = document.getElementById('textarea').value === doc;
    await toggleView();
    const recovered = !content.hasAttribute('data-partial') && content.querySelectorAll('h2').length === 15;
    return {outputBlocked, editingBlocked, originalIntact, recovered};
  });
  expect(result).toEqual({outputBlocked: true, editingBlocked: true, originalIntact: true, recovered: true});
});

test('failure of an older progressive render leaves the new document loading', async ({ page }) => {
  await page.goto('/');
  const result = await page.evaluate(async () => {
    const makeDoc = heading => ('## ' + heading + '\n\n' + 'ordinary paragraph '.repeat(450) + '\n\n').repeat(15);
    const original = MathRenderer.renderMath;
    let firstWaiting, secondWaiting, rejectFirst, resumeSecond;
    const firstReached = new Promise(resolve => { firstWaiting = resolve; });
    const secondReached = new Promise(resolve => { secondWaiting = resolve; });
    MathRenderer.renderMath = async (root, options) => {
      if (root.isConnected) return original(root, options);
      if (root.querySelector('h2')?.textContent === 'First') {
        return new Promise((resolve, reject) => { rejectFirst = reject; firstWaiting(); });
      }
      if (!resumeSecond) {
        return new Promise(resolve => { resumeSecond = resolve; secondWaiting(); });
      }
    };
    await loadContent('/tmp/first.md', makeDoc('First'), 720, false, false);
    const oldComplete = window.__mdRenderComplete().catch(() => {});
    await firstReached;
    await loadContent('/tmp/second.md', makeDoc('Second'), 720, false, false);
    await secondReached;
    rejectFirst(new Error('injected stale math failure'));
    await oldComplete;
    const content = document.getElementById('content');
    const stayedPartial = window.__mdPartialRender && content.hasAttribute('data-partial');
    resumeSecond();
    MathRenderer.renderMath = original;
    await window.__mdRenderComplete();
    return {stayedPartial, completed: !content.hasAttribute('data-partial') && content.querySelectorAll('h2').length === 15};
  });
  expect(result).toEqual({stayedPartial: true, completed: true});
});

test('large documents preserve raw HTML blocks across headings', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(async () => {
    const padding = 'ordinary paragraph '.repeat(7000);
    const doc = '<pre>\n' + padding + '\n\n## Literal inside HTML\n</pre>\n\n## Visible heading';
    await loadContent('/tmp/large-html.md', doc, 720, false, false);
    await window.__mdRenderComplete();
  });
  await expect(page.locator('#content pre')).toContainText('## Literal inside HTML');
  await expect(page.locator('#content h2')).toHaveText('Visible heading');
});

test('large documents resolve multi-line reference definitions across headings', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(async () => {
    const padding = 'ordinary paragraph '.repeat(7000);
    const doc = '[Guide][multi line]\n\n' + padding +
      '\n\n## After the first piece\n\n[multi\nline]:\n  https://example.com/guide\n';
    await loadContent('/tmp/large-reference.md', doc, 720, false, false);
    await window.__mdRenderComplete();
  });
  await expect(page.locator('#content').getByRole('link', { name: 'Guide' })).toHaveAttribute('href', 'https://example.com/guide');
});

// parse5 8.1.1 逆序移除兄弟节点时，jsdom 逐次计算索引会产生二次开销。
// 用浏览器测量完整管线，保留原有样本和时间上限。
test('大文档解析在 20 秒内完成', async ({ page, browserName }) => {
  await page.goto('/');
  const { parseMs, headings } = await page.evaluate(() => {
    const sample = Array.from({ length: 4000 }, (_, i) => '## 节 ' + i + '\n\n正文 **粗** 与 `code`\n\n- a\n- b\n').join('\n');
    const start = performance.now();
    const html = window.MarkdownPipeline.parse(sample);
    const parseMs = performance.now() - start;
    return { parseMs, headings: (html.match(/<h2\b/g) || []).length };
  });
  console.log(browserName, '大文档解析用时', parseMs, 'ms');
  expect(headings).toBe(4000);
  expect(parseMs).toBeLessThan(20000);
});
