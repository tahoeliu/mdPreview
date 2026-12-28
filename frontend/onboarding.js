window.Onboarding=(()=>{
 let first=false;
 async function acknowledge(){await Bridge.call('acknowledge_onboarding');first=false;}
 async function example(){try{
  const markdown=await Bridge.call('get_example');
  setModal(t('Open Example','打开示例文档'),'','');
  const article=document.createElement('article');article.className='markdown';article.lang=I18n.locale;article.contentEditable='false';
  article.innerHTML=MarkdownPipeline.parse(markdown.replace(/^---\n[\s\S]*?\n---\n/,''));document.getElementById('modalBody').append(article);
  await MathRenderer.renderMath(article,{eager:true});await renderMermaidDiagrams(article);
  document.querySelector('#modalActions button')?.focus();
  await acknowledge();
  return true;
 }catch(error){showStatus(t('Could not open example','无法打开示例'),true);return false;}}
 async function shortcuts(){try{
  const definitions=await Bridge.call('get_shortcuts');setModal(t('Keyboard Shortcuts','快捷键一览'),'','');
  const table=document.createElement('table');const symbols={command:'⌘',option:'⌥',shift:'⇧',control:'⌃'};
  for(const item of definitions){const row=table.insertRow();row.insertCell().textContent=t(item.en,item.zh);row.insertCell().textContent=item.modifiers.map(x=>symbols[x]).join('')+item.key.toUpperCase();}
  document.getElementById('modalBody').append(table);
 }catch(error){showStatus(t('Could not load shortcuts','无法加载快捷键'),true);}}
 async function notes(){try{const data=await Bridge.call('get_release_notes');setModal(t('Release Notes','更新说明')+' '+data.version,'','');
  const article=document.createElement('article');article.className='markdown';article.innerHTML=data.available?MarkdownPipeline.parse(data.content):'';
  if(!data.available)article.textContent=t('No bundled notes for this version.','此版本没有内置更新说明。');document.getElementById('modalBody').append(article);await acknowledge();document.getElementById('releaseNotesNotice')?.remove();
 }catch(error){showStatus(t('Could not load release notes','无法加载更新说明'),true);}}
 function decorate(overlay){if(!first||overlay.querySelector('[data-onboarding]'))return;
  const actions=document.createElement('div');actions.dataset.onboarding='true';
  async function setDefault(){
   const result=await Bridge.call('set_as_default_for_md');
   if(!result?.success)throw new Error('action-failed');
   await acknowledge();
   return true;
  }
  for(const [label,run] of [[t('Open Example','打开示例文档'),example],[t('Set as default for .md','设为 .md 默认打开方式'),setDefault]]){
   const button=document.createElement('button');button.textContent=label;
   button.addEventListener('click',async event=>{
    event.stopPropagation();
    const buttons=[...actions.querySelectorAll('button')];
    buttons.forEach(button=>{button.disabled=true;});
    try{if(await run())actions.remove();}
    catch(error){showStatus(t('Action failed','操作失败'),true);}
    finally{buttons.forEach(button=>{button.disabled=false;});}
   });
   actions.append(button);
  }const row=overlay.querySelector('.welcome-actions');if(row)row.after(actions);else overlay.append(actions);
 }
 const ICONS={
  open:'<path d="M3.5 7.6a2 2 0 0 1 2-2h3.7l2 2.2h7.3a2 2 0 0 1 2 2v7.6a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
  paste:'<rect x="6" y="5" width="12" height="15.5" rx="2"/><path d="M9.5 5v-.8a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1V5M9.2 10.6h5.6M9.2 14.2h5.6"/>'
 };
 async function attempt(run){
  try{const result=await run();if(result&&result.success===false&&!result.cancelled)throw new Error('action-failed');}
  catch(error){showStatus(t('Action failed','操作失败'),true);}
 }
 function tile(kind,label,run){
  const button=document.createElement('button');button.type='button';button.className='welcome-tile';button.dataset.kind=kind;
  button.innerHTML='<span class="welcome-tile-icon"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+ICONS[kind]+'</svg></span><span class="welcome-tile-label"></span>';
  button.querySelector('.welcome-tile-label').textContent=label;
  button.addEventListener('click',()=>void attempt(run));
  return button;
 }
 function canonicalRecentKey(p){
  return String(p||'').replace(/^\/private\/(tmp|var)\//,'/$1/');
 }
 const recentRequests=new WeakMap();
 async function refresh(overlay){
  const list=overlay.querySelector('.welcome-recents');
  if(!Bridge.ready()||!window.pywebview.api.get_recent_files)return;
  const request=Bridge.call('get_recent_files');
  recentRequests.set(list,request);
  let files;
  try{files=await request;}catch(error){files=[];}
  if(overlay.id!=='welcomeOverlay'||recentRequests.get(list)!==request)return;
  const seen=new Set();
  const items=[];
  for(const file of (Array.isArray(files)?files:[])){
   if(!file||typeof file.name!=='string'||typeof file.path!=='string')continue;
   const key=canonicalRecentKey(file.path);
   if(seen.has(key))continue;
   seen.add(key);items.push(file);
   if(items.length>=3)break;
  }
  const paths=items.map(file=>file.path);
  if(JSON.stringify(paths)===list.dataset.paths)return;
  list.dataset.paths=JSON.stringify(paths);
  list.hidden=!items.length;
  const heading=document.createElement('div');heading.className='welcome-recents-label';heading.textContent=t('Recent Documents','最近文档');
  const rows=document.createElement('ul');
  const folderOf=item=>item.folder||item.path.slice(0,item.path.lastIndexOf('/'))||'/';
  const nameCounts=new Map();
  for(const file of items)nameCounts.set(file.name,(nameCounts.get(file.name)||0)+1);
  for(const file of items){
   const row=document.createElement('li');
   const button=document.createElement('button');button.type='button';
   const docIcon=document.createElementNS('http://www.w3.org/2000/svg','svg');
   docIcon.setAttribute('class','welcome-recent-icon');docIcon.setAttribute('viewBox','0 0 16 16');
   docIcon.setAttribute('width','14');docIcon.setAttribute('height','14');
   docIcon.setAttribute('fill','none');docIcon.setAttribute('stroke','currentColor');
   docIcon.setAttribute('stroke-width','1.3');docIcon.setAttribute('stroke-linecap','round');docIcon.setAttribute('stroke-linejoin','round');
   docIcon.setAttribute('aria-hidden','true');
   docIcon.innerHTML='<path d="M4 2.2h5.2L12.5 5.5v8.3a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3.2a1 1 0 0 1 1-1z"/><path d="M9 2.2V5.5h3.5"/>';
   const name=document.createElement('span');name.className='welcome-recent-name';name.textContent=file.name;
   const folder=folderOf(file), parts=folder.split('/').filter(Boolean);
   const shortFolder=parts.length?parts[parts.length-1]:'/';
   if(nameCounts.get(file.name)>1){
    const context=document.createElement('span');context.className='welcome-recent-folder';context.textContent=shortFolder;
    button.title=folder;
    button.append(docIcon,name,context);
   }else{
    button.append(docIcon,name);
   }
   button.addEventListener('click',()=>void attempt(()=>Bridge.call('open_recent_file',file.path)));
   row.append(button);rows.append(row);
  }
  list.replaceChildren(heading,rows);
 }
 function build(overlay,recover){
  const title=document.createElement('div');title.className='welcome-title';title.textContent='mdPreview';
  const hint=document.createElement('div');hint.className='welcome-hint';hint.textContent=t('Or start typing.','也可直接输入。');
  const actions=document.createElement('div');actions.className='welcome-actions';
  actions.append(tile('open',t('Open File…','打开文件…'),()=>Bridge.call('open_file_dialog')),tile('paste',t('Paste to Preview','粘贴查看'),()=>pasteClipboardAndRead()));
  const recents=document.createElement('section');recents.className='welcome-recents';recents.hidden=true;
  const recovery=document.createElement('button');recovery.type='button';recovery.className='welcome-recovery';recovery.hidden=true;
  recovery.textContent=t('Recover documents','恢复文档');recovery.addEventListener('click',recover);
  overlay.append(title,actions,hint,recents,recovery);
  decorate(overlay);void refresh(overlay);
 }
 async function initialize(){if(!Bridge.ready()||!window.pywebview.api.get_onboarding)return;
  try{const state=await Bridge.call('get_onboarding');first=state.first;const overlay=document.getElementById('welcomeOverlay');if(overlay)decorate(overlay);
   if(state.updated){let button=document.getElementById('releaseNotesNotice');if(!button){button=document.createElement('button');button.id='releaseNotesNotice';button.className='release-notes-notice';button.addEventListener('click',notes);document.body.append(button);}button.textContent=t('Updated to','已更新到')+' '+state.version+' · '+t('See changes','查看新功能');clearTimeout(button._hideTimer);button.classList.remove('is-leaving');button._hideTimer=setTimeout(()=>{acknowledge().catch(()=>{});button.classList.add('is-leaving');setTimeout(()=>button.remove(),400);},10000);}
   else if(!first)await acknowledge();
  }catch(error){showStatus(t('Could not load welcome state','无法加载欢迎状态'),true);}
 }
 async function diagnostics(){try{const result=await Bridge.call('export_diagnostics');if(!result.success&&!result.cancelled)throw new Error('export-failed');}catch(error){showStatus(t('Diagnostics export failed','诊断导出失败'),true);}}
 return {initialize,decorate,build,refresh,example,shortcuts,notes,diagnostics};
})();
