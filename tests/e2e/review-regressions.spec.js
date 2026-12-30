const {test, expect} = require('@playwright/test');

test.beforeEach(async ({page}) => {
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function');
  await page.evaluate(() => {
    window.pywebview = {api:{set_dirty(){},store_content(){return {success:true};},startup_ready(){},sync_native_chrome(){},document_presented(){}}};
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
});

test('rendered clipboard paste replaces the selection and can be undone', async ({page}) => {
  await page.evaluate(async () => {
    await loadContent('/tmp/review.md', 'Before selected after', 720, false, false);
    await NativeChrome.setMode('edit');
    const root = document.getElementById('content'); root.focus();
    const range = document.createRange(); range.setStart(root.querySelector('p').firstChild,7); range.setEnd(root.querySelector('p').firstChild,15);
    getSelection().removeAllRanges();getSelection().addRange(range);
    pywebview.api.read_clipboard = async () => {getSelection().removeAllRanges();return {format:'markdown',content:'**new**'};};
    await pasteAsMarkdown();
  });
  await expect(page.locator('#content')).toHaveText('Before new after');
  await page.keyboard.press('Meta+z');
  await expect(page.locator('#content')).toHaveText('Before selected after');
});

test('native replace preserves reading and single replacement is undoable', async ({page}) => {
  await page.evaluate(async () => {
    await loadContent('/tmp/review.md', 'alpha alpha', 720, false, false);
    document.getElementById('findInput').value='alpha';doFind();
    NativeFind.replaceAll('omega');
  });
  await expect(page.locator('#content')).toHaveText('alpha alpha');
  expect(await page.evaluate(() => isDirty)).toBe(false);
  await page.evaluate(async () => {await NativeChrome.setMode('edit');doFind();NativeFind.replaceOne('omega');});
  await expect(page.locator('#content')).toHaveText('omega alpha');
  await page.keyboard.press('Meta+z');
  await expect(page.locator('#content')).toHaveText('alpha alpha');
});

test('replace-all across blocks remains undoable', async ({page, browserName}) => {
  await page.evaluate(async () => {
    await loadContent('/tmp/review.md', 'alpha alpha\n\nalpha', 720, false, false);
    await NativeChrome.setMode('edit');
    document.getElementById('findInput').value='alpha';doFind();NativeFind.replaceAll('omega');
  });
  await expect(page.locator('#content')).toHaveText(/omega omega\s+omega/);
  await page.keyboard.press('Meta+z');
  // WebKit (the shipped engine) groups the command sequence in one undo step.
  // Chromium records separate entries; every change must still be reversible.
  if (browserName === 'chromium') for (let i=0;i<2;i++) {
    if (!/omega/.test(await page.locator('#content').textContent())) break;
    await page.keyboard.press('Meta+z');
  }
  await expect(page.locator('#content')).toHaveText(/alpha alpha\s+alpha/);
});

test('pasted headings, math, and fenced code finish rendering in place', async ({page}) => {
  await page.evaluate(async () => {
    await loadContent('/tmp/review.md', 'Start', 720, false, false);
    await NativeChrome.setMode('edit');
    const root = document.getElementById('content');root.focus();
    const range=document.createRange();range.selectNodeContents(root);range.collapse(false);
    getSelection().removeAllRanges();getSelection().addRange(range);
    pywebview.api.read_clipboard=()=>({format:'markdown',content:'## Pasted heading\n\n$x^2$\n\n```js\nconst answer = 42;\n```'});
    await pasteAsMarkdown();
  });
  await expect(page.locator('#content .math-inline .katex')).toHaveCount(1);
  await expect(page.locator('#content code .tok-keyword')).toHaveCount(1);
  await expect(page.locator('#tocSidebar')).toContainText('Pasted heading');
  await expect(page.locator('#content')).toHaveAttribute('contenteditable','true');
});

test('real Mermaid accepts ordinary arrows and punctuation without remote resources', async ({page}) => {
  const remoteRequests=[];
  page.on('request', request => {if(!request.url().startsWith('http://127.0.0.1:29381') && !request.url().startsWith('data:'))remoteRequests.push(request.url());});
  for(const source of ['flowchart LR\nA <--> B','flowchart LR\nA & B --> C','flowchart LR\nA["R&D Done!"] --> B']) {
    await page.evaluate(source => loadContent('/tmp/review.md','```mermaid\n'+source+'\n```',720,false,false),source);
    await page.evaluate(() => LazyRender.flush());
    await expect(page.locator('#content .mermaid-diagram svg')).toHaveCount(1);
    await expect(page.locator('.mermaid-error')).toHaveCount(0);
  }
  // This report example is rejected by the bundled Mermaid parser itself.
  await page.evaluate(() => loadContent('/tmp/review.md','```mermaid\nflowchart LR\nA <-- B\n```',720,false,false));
  await page.evaluate(() => LazyRender.flush());
  await expect(page.locator('.mermaid-error')).toContainText('Parse error');
  await page.evaluate(() => loadContent('/tmp/review.md','```mermaid\nflowchart LR\nA["`![track](https://example.com/track.png)`"]\n```',720,false,false));
  await page.evaluate(() => LazyRender.flush());
  await expect(page.locator('.mermaid-error')).toHaveCount(1);
  expect(remoteRequests).toEqual([]);
});

test('image insertion respects reading mode and stays at the rendered caret', async ({page}) => {
  const result = await page.evaluate(async () => {
    await ensureTurndown();
    await loadContent('/tmp/review.md','Before after',720,false,false);
    let writes=0;
    pywebview.api.save_image_asset=()=>{writes++;return {success:true,path:'image.png'};};
    const image=()=>new File(['fixture'],'fixture.png',{type:'image/png'});
    await EditorFeatures.image(image());
    const readOnlyWrites=writes;
    await NativeChrome.setMode('edit');
    const root=document.getElementById('content');root.focus();
    const range=document.createRange();range.setStart(root.querySelector('p').firstChild,7);range.collapse(true);
    getSelection().removeAllRanges();getSelection().addRange(range);
    await EditorFeatures.image(image());
    return {readOnlyWrites,writes,source:isSource,markdown:getCurrentMarkdown()};
  });
  expect(result.readOnlyWrites).toBe(0);
  expect(result.writes).toBe(1);
  expect(result.source).toBe(false);
  expect(result.markdown).toMatch(/Before[\s\S]*!\[fixture.png\]\(image.png\)[\s\S]*after/);
  await page.keyboard.press('Meta+z');
  await expect(page.locator('#content img')).toHaveCount(0);
  expect(await page.evaluate(()=>getCurrentMarkdown())).toMatch(/Before after/);
});
