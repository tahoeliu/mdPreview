const {test,expect}=require('@playwright/test');
const longDocument='# Opening title\n\n'+Array.from({length:70},(_,i)=>`## Section ${i}\n\n${'Readable paragraph. '.repeat(30)}\n`).join('\n');
test.beforeEach(async({page})=>{
  await page.goto('/');
  await page.waitForFunction(()=>typeof loadContent==='function');
  await page.evaluate(()=>{
    window.__positions=[];
    window.pywebview={api:{set_dirty(){},startup_ready(){},document_presented(){},save_reading_position(p){window.__positions.push(p);}}};
  });
});
test('resident window opens a fresh document at its visible title, without old caret or fragment',async({page})=>{
  await page.evaluate(md=>loadContent('/tmp/old.md',md,720,false,false),longDocument);
  await page.evaluate(()=>{
    const p=document.querySelectorAll('#content p')[30];
    p.focus();const r=document.createRange();r.selectNodeContents(p);getSelection().addRange(r);
    history.replaceState(null,'','#section-30');
    document.querySelector('.scroll-wrap').scrollTop=10000;
  });
  await page.evaluate(md=>loadContent('/tmp/new.md',md,720,false,false,{readingPosition:{}}),longDocument);
  await expect.poll(()=>page.evaluate(()=>document.querySelector('.scroll-wrap').scrollTop)).toBe(0);
  const title=await page.locator('#content h1').boundingBox();
  expect(title.y).toBeGreaterThanOrEqual(0);expect(title.y).toBeLessThan(200);
  expect(await page.evaluate(()=>location.hash)).toBe('');
  expect(await page.evaluate(()=>getSelection().rangeCount)).toBe(0);
});
test('opening starts at the top even with saved progress, reader scrolling still writes progress',async({page})=>{
  await page.evaluate(md=>loadContent('/tmp/resume.md',md,720,false,false,{readingPosition:{ratio:0.4}}),longDocument);
  await expect.poll(()=>page.evaluate(()=>document.querySelector('.scroll-wrap').scrollTop)).toBe(0);
  await page.waitForTimeout(650);
  expect(await page.evaluate(()=>window.__positions.length)).toBe(0);
  await page.mouse.move(650,400);await page.mouse.wheel(0,450);
  await expect.poll(()=>page.evaluate(()=>window.__positions.length)).toBeGreaterThan(0);
});
test('saved heading does not move an opening document, but an explicit heading link does',async({page})=>{
  await page.evaluate(md=>loadContent('/tmp/resume.md',md,720,false,false,{readingPosition:{headingId:'section-30',ratio:0.4}}),longDocument);
  await expect.poll(()=>page.evaluate(()=>document.querySelector('.scroll-wrap').scrollTop)).toBe(0);
  await page.evaluate(md=>loadContent('/tmp/linked.md',md,720,false,false,{hash:'section-30',readingPosition:{ratio:0.1}}),longDocument);
  await expect.poll(()=>page.evaluate(()=>document.querySelector('.scroll-wrap').scrollTop)).toBeGreaterThan(1000);
});
test('switching from Source opens the next document in Preview at the top',async({page})=>{
  await page.evaluate(async md=>{await loadContent('/tmp/source.md',md,720,false,false);await toggleView();document.querySelector('.scroll-wrap').scrollTop=8000;},longDocument);
  await page.evaluate(md=>loadContent('/tmp/preview.md',md,720,false,false),longDocument);
  await expect(page.locator('#content')).toBeVisible();
  await expect(page.locator('#source')).toBeHidden();
  await expect.poll(()=>page.evaluate(()=>document.querySelector('.scroll-wrap').scrollTop)).toBe(0);
});
