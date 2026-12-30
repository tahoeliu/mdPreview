const assert = require('node:assert/strict');
const { unzipSync } = require('fflate');
const { createApp } = require('./helpers');

(async () => {
  const app = await createApp();
  const failures = [];
  const check = async (name, fn) => {
    try { await fn(); console.log('PASS', name); }
    catch (error) { failures.push(name); console.error('FAIL', name, error.message); }
  };
  try {
    const w = app.w;
    let written;
    w.pywebview.api.export_as_write = (path, format, content) => { written = content; return { success: true }; };
    w.pywebview.api.read_image_for_export = () => ({ success: false, error: 'missing' });
    await check('HTML respects never-load remote image preference', async () => {
      w.eval("appSettings.remote_images = 'never'");
      await app.load('![private](https://example.com/tracker.png)');
      const html = await w.buildHtml();
      const exported = new w.DOMParser().parseFromString(html, 'text/html');
      assert.equal(exported.querySelector('article img[src]'), null);
      assert.match(exported.querySelector('article').textContent, /private/);
    });
    await check('missing HTML image retains prose and reports degradation', async () => {
      await app.load('Before\n\n![missing asset](gone.png)\n\nAfter');
      const result = await w.exportAsWrite('/tmp/resilience.html', 'html');
      assert.equal(result.success, true);
      assert.ok(result.warnings.length);
      assert.match(written, /Before/);
      assert.match(written, /missing asset/);
      assert.match(written, /After/);
      assert.doesNotMatch(written, /file:\/\//);
    });
    await check('DOCX renders Alert tokens instead of literal marker', async () => {
      await app.load('> [!NOTE]\n> Keep this advice.');
      assert.equal((await w.exportAsWrite('/tmp/resilience.docx', 'docx')).success, true);
      const zip = unzipSync(Buffer.from(written, 'base64'));
      const xml = Buffer.from(zip['word/document.xml']).toString();
      assert.match(xml, /Keep this advice/);
      assert.doesNotMatch(xml, /\[!NOTE\]/);
    });
    await check('DOCX missing image and failed diagram preserve source with warnings', async () => {
      w.mermaid = { initialize() {}, render: async () => { throw new Error('fixture diagram failure'); } };
      await app.load('Before\n\n![missing asset](gone.png)\n\n```mermaid\nflowchart LR\nA-->B\n```\n\nAfter');
      const result = await w.exportAsWrite('/tmp/resilience.docx', 'docx');
      assert.equal(result.success, true);
      assert.equal(result.warnings.length, 2);
      const zip = unzipSync(Buffer.from(written, 'base64'));
      const xml = Buffer.from(zip['word/document.xml']).toString();
      for (const text of ['Before', 'missing asset', 'A--&gt;B', 'After']) assert.ok(xml.includes(text), text);
    });
    await check('DOCX frontmatter uses the shared parser and output option', async () => {
      w.pywebview.api.get_output_settings = () => ({ font: 'normal', hide_frontmatter: true });
      await app.load('---\nprivate_key: keep-out\n...\n\nBody');
      await w.exportAsWrite('/tmp/resilience.docx', 'docx');
      let xml = Buffer.from(unzipSync(Buffer.from(written, 'base64'))['word/document.xml']).toString();
      assert.doesNotMatch(xml, /keep-out/);
      w.pywebview.api.get_output_settings = () => ({ font: 'normal', hide_frontmatter: false });
      await w.exportAsWrite('/tmp/resilience.docx', 'docx');
      xml = Buffer.from(unzipSync(Buffer.from(written, 'base64'))['word/document.xml']).toString();
      assert.match(xml, /keep-out/);
    });
    await check('document switches abort export rather than writing stale content as degradation', async () => {
      let release;
      const started = new Promise(resolve => {
        w.pywebview.api.read_image_for_export = () => new Promise(finish => {release=finish;resolve();});
      });
      await app.load('Original\n\n![missing](gone.png)');
      written = undefined;
      const pending = w.exportAsWrite('/tmp/resilience.html', 'html');
      await started;
      await app.load('Replacement','/tmp/replacement.md');
      release({success:false,error:'stale-document'});
      assert.deepEqual({...await pending}, {success:false,error:'stale-document'});
      assert.equal(written, undefined);
    });
    await check('cancelled source export does not switch the replacement document into source', async () => {
      w.document.body.classList.add('native-chrome');
      w.document.documentElement.dataset.nativeChrome='true';
      await app.load('Original\n\n![missing](gone.png)','/tmp/original.md');
      await w.NativeChrome.setMode('source');
      let release;
      const started = new Promise(resolve => {
        w.pywebview.api.read_image_for_export = () => new Promise(finish => {release=finish;resolve();});
      });
      const pending = w.exportAsWrite('/tmp/resilience.html','html');
      await started;
      await app.load('Replacement','/tmp/replacement.md');
      release({success:false,error:'stale-document'});
      assert.equal((await pending).success,false);
      assert.equal(w.document.getElementById('source').classList.contains('visible'),false);
      assert.equal(w.document.getElementById('content').getAttribute('contenteditable'),'false');
    });
  } finally { app.close(); }
  assert.equal(failures.length, 0, failures.join('; '));
})().catch(error => { console.error(error); process.exitCode = 1; });
