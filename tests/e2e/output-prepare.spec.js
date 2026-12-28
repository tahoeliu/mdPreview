const {test,expect}=require('@playwright/test');
test('T06 输出失败恢复样式优先级并拒绝冲突',async({page})=>{
 await page.goto('/');
 await page.evaluate(async()=>{
  pywebview={api:{set_dirty(){},startup_ready(){},store_content(){},get_output_settings(){return {font:'normal'}},export_as_write(){return new Promise(r=>window.finishOutput=r)}}};
  await loadContent('/tmp/prep.md','# 标题\n\n正文',720,false,false);
  document.documentElement.style.setProperty('--print-font-size','13pt','important');
  window.pending=exportAsWrite('/tmp/prep.pdf','pdf');
 });
 await expect.poll(()=>page.evaluate(()=>typeof finishOutput)).toBe('function');
 expect(await page.evaluate(()=>exportAsWrite('/tmp/other.pdf','pdf'))).toEqual({success:false,error:'output-busy'});
 await page.evaluate(async()=>{finishOutput({success:false,error:'test'});await pending});
 expect(await page.evaluate(()=>[document.documentElement.getAttribute('data-output'),document.documentElement.style.getPropertyValue('--print-font-size'),document.documentElement.style.getPropertyPriority('--print-font-size')])).toEqual([null,'13pt','important']);
});

test('source export completes and restores the editor when animation frames are suspended',async({page})=>{
 await page.goto('/');
 await page.evaluate(async()=>{
  window.pywebview={api:{set_dirty(){},startup_ready(){},store_content(){},get_output_settings(){return {font:'normal'}},async get_export_css(){return {version:'2.0.19',css:(await Promise.all(['tokens','content','print'].map(async name=>(await fetch('/css/'+name+'.css')).text()))).join('\n')}},export_as_write(){return {success:true}}}};
  await loadContent('/tmp/occluded.md','# Occluded\n\nText.',660,false,false);
  await toggleView();
 });
 const result=await page.evaluate(async()=>{
  const original=requestAnimationFrame;
  window.requestAnimationFrame=()=>0;
  try{
   const output=await exportAsWrite('/tmp/occluded.html','html');
   return {output,source:isSource,text:document.getElementById('textarea').value,dirty:isDirty,kind:document.documentElement.getAttribute('data-output')};
  }finally{window.requestAnimationFrame=original;}
 });
 expect(result).toEqual({output:{success:true},source:true,text:'# Occluded\n\nText.',dirty:false,kind:null});
});
