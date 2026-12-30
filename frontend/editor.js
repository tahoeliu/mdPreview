/* 源码编辑统一走 insertText，让原生撤销栈记录每次替换。 */
window.EditorFeatures=(()=>{
  function replace(ta,start,end,text,selection){ta.focus();ta.setSelectionRange(start,end);if(!document.execCommand('insertText',false,text))throw new Error('undoable-edit-unavailable');if(selection)ta.setSelectionRange(...selection);}
  // Prefer WebKit's editing command so the browser can record the edit for undo.
  function replaceRenderedRange(content,range,text){
    const selection=window.getSelection();
    content.focus();selection.removeAllRanges();selection.addRange(range);
    try{if(document.execCommand('insertText',false,text))return;}catch(_){}
    range.deleteContents();range.insertNode(document.createTextNode(text));
  }
  function key(event){
    const ta=document.getElementById('textarea');if(event.target!==ta||!isSource||event.isComposing)return;
    const value=ta.value,start=ta.selectionStart,end=ta.selectionEnd,selected=value.slice(start,end),cmd=event.metaKey||event.ctrlKey;
    if(cmd&&!event.altKey&&['b','i','k'].includes(event.key.toLowerCase())){
      event.preventDefault();event.stopImmediatePropagation();const k=event.key.toLowerCase(),marker=k==='b'?'**':'*';
      if(k==='k'){if(value.slice(start-1,start)==='['&&value.slice(end,end+3)===']()')replace(ta,start-1,end+3,selected,[start-1,end-1]);else replace(ta,start,end,'['+selected+']()',[start+selected.length+3,start+selected.length+3]);}
      else if(value.slice(start-marker.length,start)===marker&&value.slice(end,end+marker.length)===marker)replace(ta,start-marker.length,end+marker.length,selected,[start-marker.length,end-marker.length]);
      else replace(ta,start,end,marker+selected+marker,[start+marker.length,end+marker.length]);return;
    }
    if(event.key==='Enter'&&!cmd&&!event.altKey){
      const lineStart=value.lastIndexOf('\n',start-1)+1,line=value.slice(lineStart,start),match=/^(\s*)([-*]|\d+\.|>)(\s+)(\[[ xX]\]\s+)?(.*)$/.exec(line);
      if(match&&start===end){event.preventDefault();event.stopImmediatePropagation();if(!match[5].trim())replace(ta,lineStart,start,'');else {const marker=/^\d/.test(match[2])?(parseInt(match[2],10)+1)+'.':match[2];replace(ta,start,end,'\n'+match[1]+marker+match[3]+(match[4]?'[ ] ':''));}}return;
    }
    if(event.key==='Tab'&&!cmd&&!event.altKey){event.preventDefault();event.stopImmediatePropagation();const from=value.lastIndexOf('\n',start-1)+1,to=end>start&&value[end-1]==='\n'?end-1:end;const lines=value.slice(from,to).split('\n');const text=lines.map(line=>event.shiftKey?line.replace(/^ {1,2}/,''):'  '+line).join('\n');replace(ta,from,to,text,[from,from+text.length]);}
  }
  function canEdit(){return isSource?!document.getElementById('textarea').readOnly:document.getElementById('content')?.getAttribute('contenteditable')==='true'&&!window.__mdPartialRender;}
  async function image(file){
    if(!canEdit())return;
    const sourceMode=isSource;
    const session=documentSession.snapshot();
    const textarea=document.getElementById('textarea');
    const sourceSelection=sourceMode?{start:textarea.selectionStart,end:textarea.selectionEnd,value:textarea.value}:null;
    const savedSel=sourceMode?null:window.captureRenderedSelection?.();
    if(!sourceMode&&!savedSel)return;
    if(!filePath||filePath==='Untitled.md'){showStatus(t('Save the document before inserting an image','请先保存文档再插入图片'),true);await saveAsFile();if(!filePath||filePath==='Untitled.md')return;}
    const path=filePath;
    const stillValid=()=>documentSession.isCurrent(session)&&sourceMode===isSource&&canEdit()&&filePath===path&&(!sourceMode||textarea.value===sourceSelection.value);
    if(!stillValid())return;
    const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;reader.readAsDataURL(file);});
    const ext={'image/png':'png','image/jpeg':'jpg','image/gif':'gif','image/webp':'webp'}[file.type];if(!ext)throw new Error('unsupported-image');
    if(!stillValid())return;
    const result=await Bridge.call('save_image_asset',path,data,ext,file.name,session.id);
    if(!stillValid())return;if(!result.success)throw new Error('image-save-failed');
    const markdown='\n!['+(file.name||'图片').replace(/[\[\]\\]/g,'_')+']('+result.path+')\n';
    if(sourceMode){textarea.setSelectionRange(sourceSelection.start,sourceSelection.end);insertMarkdownSnippet(markdown);}
    else window.pasteMdIntoRendered?.(markdown,savedSel);
  }
  function install(){
    document.addEventListener('keydown',key,true);
    document.addEventListener('paste',event=>{
      if(!event.target.closest?.('#textarea,#content')||!canEdit()||event.clipboardData?.getData('text/plain'))return;
      if(!isSource&&event.target.closest('[contenteditable="false"]'))return;
      const item=[...(event.clipboardData?.items||[])].find(i=>i.kind==='file'&&i.type.startsWith('image/'));if(!item)return;
      event.preventDefault();event.stopImmediatePropagation();image(item.getAsFile()).catch(()=>showStatus(t('Image save failed','图片保存失败'),true));
    },true);
    const bar=document.getElementById('findBar'),input=document.createElement('input');input.hidden=!isSource;input.id='replaceInput';input.placeholder=t('Replace with','替换为');input.setAttribute('aria-label',input.placeholder);bar.append(input);
    for(const all of [false,true]){const button=document.createElement('button');button.textContent=all?t('Replace all','全部替换'):t('Replace','替换');button.dataset.replaceAll=String(all);button.className='replace-action';button.hidden=!isSource;button.addEventListener('click',()=>{
      const needle=document.getElementById('findInput').value;if(!needle||!canEdit())return;
      if(isSource){
        const ta=document.getElementById('textarea');
        const pattern = DocumentFind.literalPattern(needle);
        if (all) {
          const updated = ta.value.replace(pattern, () => input.value);
          if (updated !== ta.value) replace(ta, 0, ta.value.length, updated);
        } else {
          pattern.lastIndex = ta.selectionStart;
          const match = pattern.exec(ta.value);
          if (match) replace(ta, match.index, match.index + match[0].length, input.value);
        }
        doFind();
        return;
      }
      const content=document.getElementById('content');if(!content)return;
      if(all){
        const existingMarks=Array.from(content.querySelectorAll('mark.find-highlight'));
        for(const m of existingMarks){
          const parent=m.parentNode;
          if(!parent)continue;
          while(m.firstChild)parent.insertBefore(m.firstChild,m);
          parent.removeChild(m);
        }
        content.normalize();
        const SKIP_SELECTOR='[contenteditable="false"],[data-render-only],.katex,.mermaid-diagram,.code-block-header,.code-copy-btn,.fold-toggle,.remote-image-bar,svg,button,script,style';
        const BLOCK_SELECTOR='p,h1,h2,h3,h4,h5,h6,li,td,th,blockquote,pre,dt,dd,figcaption';
        const isSkippedNode=(node)=>{
          const el=node&&node.nodeType===1?node:node&&node.parentElement;
          return !!(el&&el.closest&&el.closest(SKIP_SELECTOR));
        };
        const replaceInScope=(scope)=>{
          const nodes=[];
          const walker=document.createTreeWalker(scope,NodeFilter.SHOW_TEXT);
          let node;
          while((node=walker.nextNode())){
            if(isSkippedNode(node))continue;
            const hostBlock=node.parentElement&&node.parentElement.closest&&node.parentElement.closest(BLOCK_SELECTOR);
            if(scope!==content&&hostBlock&&hostBlock!==scope)continue;
            nodes.push(node);
          }
          if(!nodes.length)return false;
          const ranges=[];
          let text='';
          for(const n of nodes){
            const start=text.length;
            text+=n.nodeValue;
            ranges.push({node:n,start,end:text.length});
          }
          const pattern=DocumentFind.literalPattern(needle);
          const hits=[];
          let match;
          while((match=pattern.exec(text))!==null){
            if(!match[0].length){pattern.lastIndex++;continue;}
            hits.push({start:match.index,end:match.index+match[0].length});
          }
          if(!hits.length)return false;
          const locate=(off,isEnd)=>{
            for(const seg of ranges){
              if(isEnd?off>=seg.start&&off<=seg.end:off>=seg.start&&off<seg.end){
                return {node:seg.node,offset:off-seg.start};
              }
            }
            return null;
          };
          let replaced=false;
          for(let i=hits.length-1;i>=0;i--){
            const s=locate(hits[i].start,false),e=locate(hits[i].end,true);
            if(!s||!e)continue;
            const r=document.createRange();
            r.setStart(s.node,s.offset);
            r.setEnd(e.node,e.offset);
            if(r.cloneContents().querySelector(SKIP_SELECTOR))continue;
            replaceRenderedRange(content,r,input.value);
            replaced=true;
          }
          return replaced;
        };
        let changed=false;
        const blocks=Array.from(content.querySelectorAll(BLOCK_SELECTOR)).filter(el=>!isSkippedNode(el));
        if(blocks.length){
          for(const block of blocks)changed=replaceInScope(block)||changed;
        }
        // Also handle any direct bare text nodes under #content outside block elements.
        const bareNodes=Array.from(content.childNodes).filter(n=>n.nodeType===3);
        for(const n of bareNodes){
          const pat=DocumentFind.literalPattern(needle);
          const next=n.nodeValue.replace(pat,()=>input.value);
          if(next!==n.nodeValue){const range=document.createRange();range.selectNodeContents(n);replaceRenderedRange(content,range,next);changed=true;}
        }
        if(!changed)return;
        content.normalize();
        content.dispatchEvent(new Event('input',{bubbles:true}));
        doFind();
        return;
      }
      const marks=Array.from(content.querySelectorAll('mark.find-highlight'));
      if(!marks.length)return;
      const currentMarks=Array.from(content.querySelectorAll('mark.find-highlight.current'));
      const targets=currentMarks.length?currentMarks:[marks[0]];
      const first=targets[0];
      if(targets.some(m=>m.closest('[contenteditable="false"],[data-render-only],.katex,.mermaid-diagram,.code-block-header,.code-copy-btn,.fold-toggle,.remote-image-bar,svg,button,script,style')))return;
      if(first&&first.parentNode){
        const range=document.createRange();
        range.setStartBefore(first);range.setEndAfter(targets[targets.length-1]);
        if(range.cloneContents().querySelector('[contenteditable="false"],[data-render-only],.katex,.mermaid-diagram,.code-block-header,.code-copy-btn,.fold-toggle,.remote-image-bar,svg,button,script,style'))return;
        replaceRenderedRange(content,range,input.value);
      }
      content.normalize();
      content.dispatchEvent(new Event('input',{bubbles:true}));
      doFind();
    });bar.append(button);}
  }
  return {install,image,replace};
})();
