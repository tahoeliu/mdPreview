const { test, expect } = require('@playwright/test');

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
