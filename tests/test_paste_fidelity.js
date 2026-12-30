#!/usr/bin/env node
'use strict';
const assert = require('node:assert/strict');
const { createApp } = require('./helpers');

(async () => {
  const app = await createApp();
  const { w } = app;
  try {
    await app.load('Before selected after');
    const content = w.document.getElementById('content');
    content.setAttribute('contenteditable', 'true');
    const node = content.querySelector('p').firstChild;
    const range = w.document.createRange();
    range.setStart(node, 7); range.setEnd(node, 15);
    const selection = w.getSelection();
    selection.removeAllRanges(); selection.addRange(range);
    w.pywebview.api.read_clipboard = async () => {
      selection.removeAllRanges();
      return { format: 'markdown', content: '**new**' };
    };
    await w.pasteAsMarkdown();
    assert.equal(content.textContent.trim(), 'Before new after', 'paste replaces the full saved selection');

    const staleNode = content.querySelector('p').firstChild;
    const staleRange = w.document.createRange();
    staleRange.setStart(staleNode, 0); staleRange.collapse(true);
    selection.removeAllRanges(); selection.addRange(staleRange);
    w.pywebview.api.read_clipboard = async () => {
      content.innerHTML = '<p>Changed document</p>';
      return { format: 'text', content: 'wrong place' };
    };
    await new Promise(resolve => setTimeout(resolve, 60));
    await w.pasteAsMarkdown();
    assert.equal(content.textContent, 'Changed document', 'a detached selection cannot paste at a relocated range');

    content.innerHTML = '<p>before <span contenteditable="false">protected</span> after</p>';
    const paragraph = content.querySelector('p');
    const across = w.document.createRange();
    across.setStart(paragraph.firstChild, 0); across.setEnd(paragraph.lastChild, 3);
    selection.removeAllRanges(); selection.addRange(across);
    w.pywebview.api.read_clipboard = async () => ({ format: 'text', content: 'replace' });
    await new Promise(resolve => setTimeout(resolve, 60));
    await w.pasteAsMarkdown();
    assert.equal(paragraph.textContent, 'before protected after', 'protected content cannot be replaced via captured selection');

    const html = '<p>Inline <span class="katex"><span class="katex-mathml"><math><semantics><mi>x</mi><annotation encoding="application/x-tex">\\frac{a_1}{b}</annotation></semantics></math></span><span class="katex-html">duplicate</span></span>.</p><span class="katex-display"><span class="katex"><math><semantics><annotation encoding="application/x-tex">a+b</annotation></semantics></math></span></span>';
    await w.toggleView();
    const textarea = w.document.getElementById('textarea');
    textarea.value = ''; textarea.setSelectionRange(0, 0);
    w.document.execCommand = (command, ui, text) => {
      if (command !== 'insertText') return false;
      textarea.setRangeText(text, textarea.selectionStart, textarea.selectionEnd, 'end');
      textarea.dispatchEvent(new w.Event('input'));
      return true;
    };
    w.pywebview.api.read_clipboard = async () => ({ format: 'html', content: html });
    await new Promise(resolve => setTimeout(resolve, 60));
    await w.pasteAsMarkdown();
    const md = textarea.value;
    assert.ok(md.includes('$\\frac{a_1}{b}$'), 'inline TeX punctuation survives: ' + md);
    assert.match(md, /\$\$\s*a\+b\s*\$\$/, 'display TeX annotation survives');
    assert.doesNotMatch(md, /duplicate/, 'rendered duplicate is discarded');
    assert.doesNotMatch(w.normalizePastedHtml('<span class="katex"><span>unknown</span></span>'), /unknown/, 'do not invent missing TeX');
    console.log('paste fidelity: passed');
  } finally { app.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
