const {test,expect}=require('@playwright/test');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const AxeBuilder=require('@axe-core/playwright').default;
const md='# Document\n\n## Section\n\nReadable **text** and a [link](https://example.test).\n\n- [ ] Task\n\n```js\nconst value = 1;\n```';
for (const colorScheme of ['light','dark']) for(const state of ['reading','editing','source','settings','find']) {
 test(`native surface accessibility: ${state}/${colorScheme}`,async({page})=>{
  await page.emulateMedia({colorScheme,reducedMotion:'reduce'});
  await page.goto(pathToFileURL(path.resolve(__dirname,'../index.html')).href);
  await page.waitForFunction(()=>typeof loadContent==='function');
  await page.evaluate(()=>{
   const settings={language:'en',appearance:'system',restore_session:false,auto_update:false,font_size:16,page_width:660,remote_images:'ask',auto_reload:true,reading_font:'sans',toggle_shortcut:'cmd+e'};
   const output={paper:'auto',margins:'normal',font:'normal',page_numbers:true,show_urls:false,hide_frontmatter:true,h1_new_page:false,pdf_layout:'paged',png_width:'original'};
   window.pywebview={api:{get_settings:async()=>settings,get_output_settings:async()=>output,get_shortcuts:async()=>[],get_export_css:async()=>({version:'2.0.19'}),set_dirty:async()=>true,sync_native_chrome:async()=>true,document_presented:async()=>true,startup_ready:async()=>true}};
   document.documentElement.dataset.nativeChrome='true';document.body.classList.add('native-chrome');
  });
  await page.evaluate(d=>loadContent('/tmp/accessibility.md',d,660,false,false),md);
  if(state==='editing'||state==='source')await page.evaluate(mode=>NativeChrome.setMode(mode),state==='source'?'source':'edit');
  if(state==='settings'){await page.evaluate(()=>openSettings());await expect(page.locator('#modalOverlay')).toHaveClass(/visible/);}
  if(state==='find'){await page.evaluate(()=>openFindBar());await page.locator('#findInput').fill('text');}
  await expect(page.locator('#modeIndicator')).not.toHaveClass(/visible/);
  const result=await new AxeBuilder({page}).analyze();
  expect(result.violations.filter(v=>['serious','critical'].includes(v.impact)).map(v=>({id:v.id,nodes:v.nodes.map(n=>n.html)}))).toEqual([]);
 });
}
