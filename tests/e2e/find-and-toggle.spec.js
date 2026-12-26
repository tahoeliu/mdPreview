const {test,expect}=require('@playwright/test');
const fs=require('fs');
test.beforeEach(async({page})=>{
  await page.setViewportSize({width:900,height:600});
  await page.goto('/');
  await page.waitForFunction(()=>typeof loadContent==='function');
  await page.evaluate(async()=>{
    const settings={language:'en',appearance:'system',restore_session:false,auto_update:true,format_bar:false,font_size:16,reading_font:'sans',toggle_shortcut:'cmd+e',page_width:720,remote_images:'ask',auto_reload:true};
    window.pywebview={api:{get_export_css(){return Promise.resolve({css:'',version:'2.0.0'});},get_output_settings(){return Promise.resolve({font:'normal'});},get_settings(){return Promise.resolve(settings);},set_dirty(){return Promise.resolve(true);},store_content(){return Promise.resolve({success:true});},startup_ready(){}}};
    await ensureTurndown();
  });
  const md='# T\n\n'+'filler paragraph. '.repeat(400)+'\n\n| Name | Value |\n|---|--:|\n| alpha | 1 |\n| beta | 22 |\n\n- one\n- nested item\n\nHere[^1].\n\n[^1]: The footnote text.\n';
  await page.evaluate(m=>loadContent('/tmp/f.md',m,720,false,false),md);
  await page.waitForTimeout(500);
});
for(const q of ['alpha','beta','nested','footnote text']){
  test('Find highlights and scrolls to a match inside a table, list or footnote: '+q,async({page})=>{
    await page.evaluate(()=>openFindBar());
    await page.fill('#findInput',q); await page.keyboard.press('Enter');
    await expect(page.locator('mark.find-highlight.current')).toHaveCount(1);
    const inView=await page.evaluate(()=>{const r=document.querySelector('mark.current').getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight;});
    expect(inView).toBe(true);
  });
}
test('the outline toggle does not overlap the Find box',async({page})=>{
  await page.evaluate(()=>openFindBar());
  const r=await page.evaluate(()=>{const a=document.querySelector('.toc-toggle').getBoundingClientRect(),b=document.getElementById('findInput').getBoundingClientRect();return {toggleRight:a.right,inputLeft:b.left,toggleVisible:getComputedStyle(document.querySelector('.toc-toggle')).display!=='none'};});
  if(r.toggleVisible) expect(r.inputLeft).toBeGreaterThanOrEqual(r.toggleRight);
});
for (const mode of ['preview','source']) {
  test(`outline stays below the search bar in ${mode} mode`,async({page})=>{
    if(mode==='source') await page.evaluate(()=>toggleView());
    await page.evaluate(()=>{ document.documentElement.style.setProperty('--titlebar-h','38px'); openFindBar(); });
    await page.waitForTimeout(400);
    const bounds=await page.evaluate(()=>({toggle:document.querySelector('#tocToggle').getBoundingClientRect().toJSON(),bar:document.querySelector('#findBar').getBoundingClientRect().toJSON()}));
    expect(bounds.toggle.top).toBeGreaterThanOrEqual(bounds.bar.bottom);
    await page.evaluate(()=>closeFindBar());
    await expect(page.locator('body')).not.toHaveClass(/has-find-bar/);
  });
}
test('typing a query in source view never types into the document',async({page})=>{
  await page.evaluate(()=>{ toggleView(); });
  await page.waitForTimeout(400);
  const before=await page.evaluate(()=>document.getElementById('textarea').value);
  await page.evaluate(()=>openFindBar());
  await page.keyboard.type('beta item',{delay:40});
  const after=await page.evaluate(()=>({doc:document.getElementById('textarea').value,q:document.getElementById('findInput').value}));
  expect(after.q).toBe('beta item');
  expect(after.doc).toBe(before);
});
test('reopening Find restores its results and source navigation keeps the Find input focused', async ({page}) => {
  await page.evaluate(async () => {
    await loadContent('/tmp/find.md', 'İ prefix beta\nBETA', 720, false, false);
    await toggleView();
    document.getElementById('textarea').setSelectionRange(0, 0);
  });
  await page.keyboard.press('Meta+f');
  const query = page.locator('#findInput');
  const count = page.locator('#findCount');
  const selected = () => page.locator('#textarea').evaluate(el => el.value.slice(el.selectionStart, el.selectionEnd));
  await query.fill('beta');
  await expect(count).toHaveText('1/2');
  expect(await selected()).toBe('beta');
  await query.press('Enter');
  await expect(count).toHaveText('2/2');
  expect(await selected()).toBe('BETA');
  await expect(query).toBeFocused();
  await query.press('Meta+Shift+G');
  await expect(count).toHaveText('1/2');
  await query.press('Escape');
  await page.keyboard.press('Meta+f');
  await expect(query).toHaveValue('beta');
  await expect(count).toHaveText('1/2');
  await query.clear();
  await expect(page.locator('#findNext')).toBeDisabled();
});
test('preview Find highlights a literal query across inline Markdown formatting', async ({page}) => {
  await page.evaluate(() => loadContent('/tmp/find.md', 'İ before [**one** two](https://example.test).', 720, false, false));
  await page.keyboard.press('Meta+f');
  await page.locator('#findInput').fill('ONE TWO.');
  await expect(page.locator('#findCount')).toHaveText('1/1');
  const parts = page.locator('#content mark.find-highlight.current');
  await expect(parts).toHaveText(['one', ' two', '.'], {useInnerText: true});
  await page.keyboard.press('Escape');
  await expect(parts).toHaveCount(0);
  await expect(page.locator('#content a strong')).toHaveText('one');
});
test('source Replace All follows case-insensitive Find and inserts replacement text literally', async ({page}) => {
  await page.evaluate(async () => {
    await loadContent('/tmp/find.md', 'a.b A.B axb', 720, false, false);
    await toggleView();
    document.getElementById('textarea').setSelectionRange(0, 0);
  });
  await page.keyboard.press('Meta+f');
  await page.locator('#findInput').fill('a.b');
  await expect(page.locator('#findCount')).toHaveText('1/2');
  await page.locator('#replaceInput').fill('$&');
  await page.getByRole('button', {name: 'Replace all'}).click();
  await expect(page.locator('#textarea')).toHaveValue('$& $& axb');
  await expect(page.locator('#findCount')).toHaveText('0/0');
});
test('Escape closes Find from the replacement field and returns focus to source',async({page})=>{
  await page.evaluate(()=>toggleView());
  await page.keyboard.press('Meta+f');
  await page.locator('#replaceInput').focus();
  await page.keyboard.press('Escape');
  await expect(page.locator('#findBar')).toBeHidden();
  await expect(page.locator('#textarea')).toBeFocused();
  await expect(page.locator('body')).toHaveClass(/has-source-bar/);
});
test('Escape closes Find without closing an active preview toolbar',async({page})=>{
  await page.locator('#content p').first().click();
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  await page.keyboard.press('Meta+f');
  await page.keyboard.press('Escape');
  await expect(page.locator('#findBar')).toBeHidden();
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  await expect(page.locator('#content')).toBeFocused();
});
test('⌘F closes the Find box when it is already active, and the close button is always inside the window',async({page})=>{
  await page.evaluate(()=>openFindBar());
  await expect(page.locator('#findBar')).toBeVisible();
  await expect(page.locator('body')).not.toHaveClass(/has-edit-bar/);
  const r=await page.evaluate(()=>document.getElementById('findClose').getBoundingClientRect().right);
  expect(r).toBeLessThanOrEqual(900);
  await page.keyboard.press('Meta+f');
  await expect(page.locator('#findBar')).toBeHidden();
  await page.keyboard.press('Meta+f');
  await expect(page.locator('#findBar')).toBeVisible();
  await page.locator('#findClose').click();
  await expect(page.locator('#findBar')).toBeHidden();
});
test('Find follows the format toolbar as it appears and disappears',async({page})=>{
  await page.evaluate(()=>{window.formatToolbar.setPinned(true,false);openFindBar();});
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  const geometry=()=>page.evaluate(()=>{
    const bar=document.querySelector('#findBar').getBoundingClientRect();
    const wrap=document.querySelector('.scroll-wrap').getBoundingClientRect();
    const toolbar=document.querySelector('.edit-bar:not([hidden])')?.getBoundingClientRect();
    return {barTop:bar.top,barBottom:bar.bottom,wrapTop:wrap.top,toolbarBottom:toolbar?.bottom};
  });
  await expect.poll(async()=>{const g=await geometry();return Math.abs(g.barTop-g.toolbarBottom)<1&&Math.abs(g.wrapTop-g.barBottom)<1;}).toBe(true);
  await page.evaluate(()=>window.formatToolbar.setPinned(false,false));
  await expect(page.locator('body')).not.toHaveClass(/has-edit-bar/);
  await expect.poll(async()=>{const g=await geometry();return Math.abs(g.wrapTop-g.barBottom)<1&&Math.abs(g.barTop)<1;}).toBe(true);
  await expect(page.locator('#findInput')).toBeFocused();
});
test('Cmd+F keeps the existing unpinned toolbar open and respects reduced motion',async({page})=>{
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.locator('#content p').first().click();
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  await page.keyboard.press('Meta+f');
  await expect(page.locator('#findInput')).toBeFocused();
  await page.waitForTimeout(350); // Let the ordinary delayed focus-away hide run.
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  const state=await page.evaluate(()=>({motion:getComputedStyle(document.querySelector('#findBar')).transitionDuration,
    bar:document.querySelector('#findBar').getBoundingClientRect().bottom,
    content:document.querySelector('.scroll-wrap').getBoundingClientRect().top}));
  expect(state.motion).toBe('0s');
  expect(Math.abs(state.bar-state.content)).toBeLessThan(1);
});
test('Done closes an unpinned toolbar while Find stays open',async({page})=>{
  await page.locator('#content p').first().click();
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  await page.keyboard.press('Meta+f');
  await expect(page.locator('#findInput')).toBeFocused();
  await page.waitForTimeout(350);
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  await page.locator('.edit-bar:not(.source-bar) [data-kind="done"]').click();
  await expect(page.locator('body')).not.toHaveClass(/has-edit-bar/);
  await expect(page.locator('#findBar')).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>{
    const find=document.querySelector('#findBar').getBoundingClientRect();
    const wrap=document.querySelector('.scroll-wrap').getBoundingClientRect();
    return Math.abs(wrap.top-find.bottom)<1;
  })).toBe(true);
});
test('moving focus outside Find and the editor still dismisses the unpinned toolbar',async({page})=>{
  await page.locator('#content p').first().click();
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  await page.keyboard.press('Meta+f');
  await expect(page.locator('#findInput')).toBeFocused();
  await page.locator('#tocToggle').focus();
  await expect(page.locator('body')).not.toHaveClass(/has-edit-bar/);
  await expect(page.locator('#findBar')).toBeVisible();
});
test('an open Find bar stays aligned while switching between preview and source',async({page})=>{
  await page.evaluate(()=>openFindBar());
  await page.evaluate(()=>toggleView());
  await expect(page.locator('body')).toHaveClass(/has-source-bar/);
  const aligned=()=>page.evaluate(()=>{
    const find=document.querySelector('#findBar').getBoundingClientRect();
    const wrap=document.querySelector('.scroll-wrap').getBoundingClientRect();
    const source=document.querySelector('.source-bar:not([hidden])')?.getBoundingClientRect();
    return !!source&&Math.abs(find.top-source.bottom)<1&&Math.abs(wrap.top-find.bottom)<1;
  });
  await expect.poll(aligned).toBe(true);
  await page.evaluate(()=>toggleView());
  await expect(page.locator('body')).not.toHaveClass(/has-source-bar/);
  await expect.poll(()=>page.evaluate(()=>{
    const find=document.querySelector('#findBar').getBoundingClientRect();
    const wrap=document.querySelector('.scroll-wrap').getBoundingClientRect();
    return Math.abs(wrap.top-find.bottom)<1;
  })).toBe(true);
});
for (const colorScheme of ['light','dark']) {
  test(`Find controls fit the minimum window in ${colorScheme} appearance`,async({page})=>{
    await page.emulateMedia({colorScheme,reducedMotion:'reduce'});
    await page.setViewportSize({width:680,height:600});
    await page.evaluate(()=>toggleView());
    await page.keyboard.press('Meta+f');
    const geometry=await page.evaluate(()=>{
      const bar=document.querySelector('#findBar').getBoundingClientRect();
      const wrap=document.querySelector('.scroll-wrap').getBoundingClientRect();
      const controls=[...document.querySelectorAll('#findBar > *')].filter(el=>!el.hidden).map(el=>el.getBoundingClientRect());
      return {barBottom:bar.bottom,wrapTop:wrap.top,controls:controls.map(r=>({left:r.left,right:r.right,width:r.width}))};
    });
    expect(Math.abs(geometry.barBottom-geometry.wrapTop)).toBeLessThan(1);
    expect(geometry.controls.every(r=>r.width>0&&r.left>=0&&r.right<=680)).toBe(true);
    for (let i=1;i<geometry.controls.length;i++) {
      const ordered=[...geometry.controls].sort((a,b)=>a.left-b.left);
      expect(ordered[i].left).toBeGreaterThanOrEqual(ordered[i-1].right-1);
    }
  });
}
test('Done remains visible and usable at the minimum window width with Find open',async({page})=>{
  await page.setViewportSize({width:680,height:600});
  await page.locator('#content p').first().click();
  await expect(page.locator('body')).toHaveClass(/has-edit-bar/);
  await page.keyboard.press('Meta+f');
  await page.waitForTimeout(350);
  const bounds=await page.evaluate(()=>({
    done:document.querySelector('.edit-bar:not(.source-bar) [data-kind="done"]').getBoundingClientRect().toJSON(),
    quote:document.querySelector('.edit-bar:not(.source-bar) [data-kind="quote"]').getBoundingClientRect().toJSON(),
    bar:document.querySelector('.edit-bar:not(.source-bar)').getBoundingClientRect().toJSON(),
    find:document.querySelector('#findBar').getBoundingClientRect().toJSON()
  }));
  expect(bounds.done.left).toBeGreaterThanOrEqual(bounds.bar.left);
  expect(bounds.done.right).toBeLessThanOrEqual(bounds.bar.right);
  expect(bounds.quote.right).toBeLessThanOrEqual(bounds.done.left+1);
  expect(bounds.done.bottom).toBeLessThanOrEqual(bounds.find.top+1);
  await page.locator('.edit-bar:not(.source-bar) [data-kind="done"]').click();
  await expect(page.locator('body')).not.toHaveClass(/has-edit-bar/);
  await expect(page.locator('#findBar')).toBeVisible();
});
test('the code copy button is an icon, not text',async({page})=>{
  await page.evaluate(m=>loadContent('/tmp/c.md',m,720,false,false),'```js\nlet a = 1;\n```\n');
  const b=page.locator('.code-copy-btn');
  await expect(b).toHaveCount(1);
  expect(await b.evaluate(e=>e.textContent.trim())).toBe('');
  await expect(b.locator('svg')).toHaveCount(1);
  expect(await b.getAttribute('aria-label')).toBeTruthy();
});
test('in source view the close button is the last control of the Find bar',async({page})=>{
  await page.evaluate(()=>{toggleView();openFindBar();});
  await page.waitForTimeout(300);
  const r=await page.evaluate(()=>{const els=[...document.querySelectorAll('#findBar > *')].filter(e=>e.offsetParent!==null).map(e=>({id:e.id||e.className,right:e.getBoundingClientRect().right}));return {last:els.reduce((a,b)=>b.right>a.right?b:a),close:els.find(e=>e.id==='findClose')};});
  expect(r.close.right).toBeGreaterThanOrEqual(r.last.right-1);
});
