const assert = require('node:assert/strict');
const {createApp} = require('./helpers');
(async () => {
  const app = await createApp();
  try {
    await app.load('| A | B |\n|---|---|\n| one | two |');
    const w=app.w, cell=w.document.querySelector('#content td');
    cell.dispatchEvent(new w.MouseEvent('click',{bubbles:true}));
    cell.dispatchEvent(new w.InputEvent('beforeinput',{bubbles:true,inputType:'insertText',data:'x'}));
    cell.dispatchEvent(new w.InputEvent('input',{bubbles:true,inputType:'insertText',data:'x'}));
    assert.equal(w.document.getElementById('editHintBubble').classList.contains('visible'),false,'editable table interactions must not repeatedly request Source mode');
    console.log('Editable tables remain free of redundant source-mode hints');
  } finally {app.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
