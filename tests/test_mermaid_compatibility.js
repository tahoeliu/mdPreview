const assert = require('node:assert/strict');
const {createApp} = require('./helpers');
(async () => {
  const app = await createApp();
  try {
    const w = app.w;
    const rendered = [];
    w.mermaid = {initialize() {}, render: async (_id, source) => { rendered.push(source); return {svg:'<svg><text>diagram</text></svg>'}; }};
    const accepted = ['flowchart LR\nA <--> B', 'flowchart LR\nA & B --> C', 'flowchart LR\nA["R&D Done!"] --> B', 'flowchart LR\nA["first\\nsecond"] --> B'];
    for (const source of accepted) {
      await app.load('```mermaid\n' + source + '\n```');
      await w.LazyRender.flush();
      assert.equal(rendered.at(-1), source + '\n', source);
      assert.ok(w.document.querySelector('.mermaid-diagram'));
    }
    const count = rendered.length;
    for (const source of ['flowchart LR\nA["<img src=https://example.com/x>"]', 'flowchart LR\nA["&lt;img src=x&gt;"]', 'flowchart LR\nA["`![img](https://example.com/x)`"]', 'flowchart LR\nA@{img:"https://example.com/x"}', 'flowchart LR\nA["#60;img src=x#62;"]']) {
      await app.load('```mermaid\n' + source + '\n```');
      await w.LazyRender.flush();
      assert.equal(rendered.length, count, source);
      assert.ok(w.document.querySelector('.mermaid-error'));
    }
    console.log('Mermaid common arrows and plain labels accepted; resource-bearing/encoded syntax still rejected');
  } finally { app.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
