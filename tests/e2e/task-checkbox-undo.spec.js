const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.waitForFunction(() => typeof loadContent === 'function');
  await page.evaluate(() => {
    window.pywebview = {
      api: {
        set_dirty() {},
        store_content() { return { success: true }; },
        startup_ready() {},
        sync_native_chrome() {},
        document_presented() {},
      },
    };
    document.body.classList.add('native-chrome');
    document.documentElement.dataset.nativeChrome = 'true';
  });
});

test('5 consecutive rounds: edit body -> toggle task on first click -> undo task -> undo body -> redo both (keyboard & toolbar)', async ({ page }) => {
  for (let round = 1; round <= 5; round++) {
    await page.evaluate(async (r) => {
      await ensureTurndown();
      await loadContent(`/tmp/task-round-${r}.md`, `Round ${r} body\n\n- [ ] Alpha\n- [ ] Beta`, 720, false, false);
      await NativeChrome.setMode('edit');
      const p = document.querySelector('#content p');
      const range = document.createRange();
      range.selectNodeContents(p);
      range.collapse(false);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      document.getElementById('content').focus();
    }, round);

    await page.keyboard.type(' edited');
    await expect(page.locator('#content > p:not(.render-caret-spacer)')).toHaveText(`Round ${round} body edited`);

    // First click must toggle immediately (no "Toggle again" and no full re-render)
    await page.locator('.task-toggle').first().click();
    await expect(page.locator('.task-toggle').first()).toHaveAttribute('aria-checked', 'true');
    await expect(page.locator('#content > p:not(.render-caret-spacer)')).toHaveText(`Round ${round} body edited`);

    // First Undo: reverts task only, preserves body edit
    if (round % 2 === 1) {
      await page.keyboard.press('Meta+z');
    } else {
      await page.locator('.edit-bar button[data-kind="undo"]').click();
    }
    await expect(page.locator('.task-toggle').first()).toHaveAttribute('aria-checked', 'false');
    await expect(page.locator('#content > p:not(.render-caret-spacer)')).toHaveText(`Round ${round} body edited`);

    // Second Undo: reverts body edit
    if (round % 2 === 1) {
      await page.keyboard.press('Meta+z');
    } else {
      await page.locator('.edit-bar button[data-kind="undo"]').click();
    }
    await expect(page.locator('#content > p:not(.render-caret-spacer)')).toHaveText(`Round ${round} body`);
    await expect(page.locator('.task-toggle').first()).toHaveAttribute('aria-checked', 'false');

    // First Redo: restores body edit
    if (round % 2 === 1) {
      await page.keyboard.press('Shift+Meta+z');
    } else {
      await page.locator('.edit-bar button[data-kind="redo"]').click();
    }
    await expect(page.locator('#content > p:not(.render-caret-spacer)')).toHaveText(`Round ${round} body edited`);
    await expect(page.locator('.task-toggle').first()).toHaveAttribute('aria-checked', 'false');

    // Second Redo: restores task toggle
    if (round % 2 === 1) {
      await page.keyboard.press('Shift+Meta+z');
    } else {
      await page.locator('.edit-bar button[data-kind="redo"]').click();
    }
    await expect(page.locator('#content > p:not(.render-caret-spacer)')).toHaveText(`Round ${round} body edited`);
    await expect(page.locator('.task-toggle').first()).toHaveAttribute('aria-checked', 'true');
  }
});

test('interleaved sequence: type 1 -> toggle t0 -> type 2 -> toggle t1 -> 4 exact undos -> 4 exact redos', async ({ page }) => {
  await page.evaluate(async () => {
    await ensureTurndown();
    await loadContent('/tmp/task-interleaved.md', 'Hello\n\n- [ ] Alpha\n- [ ] Beta', 720, false, false);
    await NativeChrome.setMode('edit');
    const p = document.querySelector('#content > p:not(.render-caret-spacer)');
    const r = document.createRange();
    r.selectNodeContents(p);
    r.collapse(false);
    getSelection().removeAllRanges();
    getSelection().addRange(r);
    document.getElementById('content').focus();
  });

  const p = page.locator('#content > p:not(.render-caret-spacer)');
  const t0 = page.locator('.task-toggle').nth(0);
  const t1 = page.locator('.task-toggle').nth(1);

  await page.keyboard.type('1');
  await t0.click();
  await page.keyboard.type('2');
  await t1.click();

  await expect(p).toHaveText('Hello12');
  await expect(t0).toHaveAttribute('aria-checked', 'true');
  await expect(t1).toHaveAttribute('aria-checked', 'true');

  // 4 sequential undos: each reverts EXACTLY one step in reverse order
  await page.keyboard.press('Meta+z');
  await expect(p).toHaveText('Hello12');
  await expect(t0).toHaveAttribute('aria-checked', 'true');
  await expect(t1).toHaveAttribute('aria-checked', 'false');

  await page.keyboard.press('Meta+z');
  await expect(p).toHaveText('Hello1');
  await expect(t0).toHaveAttribute('aria-checked', 'true');
  await expect(t1).toHaveAttribute('aria-checked', 'false');

  await page.keyboard.press('Meta+z');
  await expect(p).toHaveText('Hello1');
  await expect(t0).toHaveAttribute('aria-checked', 'false');
  await expect(t1).toHaveAttribute('aria-checked', 'false');

  await page.keyboard.press('Meta+z');
  await expect(p).toHaveText('Hello');
  await expect(t0).toHaveAttribute('aria-checked', 'false');
  await expect(t1).toHaveAttribute('aria-checked', 'false');

  // 4 sequential redos: each restores EXACTLY one step in forward order
  await page.keyboard.press('Shift+Meta+z');
  await expect(p).toHaveText('Hello1');
  await expect(t0).toHaveAttribute('aria-checked', 'false');
  await expect(t1).toHaveAttribute('aria-checked', 'false');

  await page.keyboard.press('Shift+Meta+z');
  await expect(p).toHaveText('Hello1');
  await expect(t0).toHaveAttribute('aria-checked', 'true');
  await expect(t1).toHaveAttribute('aria-checked', 'false');

  await page.keyboard.press('Shift+Meta+z');
  await expect(p).toHaveText('Hello12');
  await expect(t0).toHaveAttribute('aria-checked', 'true');
  await expect(t1).toHaveAttribute('aria-checked', 'false');

  await page.keyboard.press('Shift+Meta+z');
  await expect(p).toHaveText('Hello12');
  await expect(t0).toHaveAttribute('aria-checked', 'true');
  await expect(t1).toHaveAttribute('aria-checked', 'true');
});

test('repeated toggles, nested/formatted tasks, new toolbar task, source round-trip, read-only guard, and document isolation', async ({ page }) => {
  await page.evaluate(async () => {
    await ensureTurndown();
    await loadContent(
      '/tmp/task-complex.md',
      'Intro\n\n- [ ] **Bold** and [link](https://example.com)\n  - [ ] Nested task\n\nPlain line',
      720,
      false,
      false
    );
  });

  // Read-only reading mode: clicking task must not mutate or dirty
  await page.locator('.task-toggle').first().click({ force: true });
  await expect(page.locator('.task-toggle').first()).toHaveAttribute('aria-checked', 'false');
  expect(await page.evaluate(() => isDirty)).toBe(false);

  // Enter edit mode
  await page.evaluate(() => NativeChrome.setMode('edit'));

  // Toggle same task on -> off -> on, plus nested task
  const first = page.locator('.task-toggle').nth(0);
  const nested = page.locator('.task-toggle').nth(1);
  await first.click();
  await expect(first).toHaveAttribute('aria-checked', 'true');
  await first.click();
  await expect(first).toHaveAttribute('aria-checked', 'false');
  await first.click();
  await expect(first).toHaveAttribute('aria-checked', 'true');
  await nested.click();
  await expect(nested).toHaveAttribute('aria-checked', 'true');

  // Undo nested & last toggle, then redo both
  await page.keyboard.press('Meta+z');
  await expect(nested).toHaveAttribute('aria-checked', 'false');
  await page.keyboard.press('Meta+z');
  await expect(first).toHaveAttribute('aria-checked', 'false');
  await page.keyboard.press('Shift+Meta+z');
  await expect(first).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Shift+Meta+z');
  await expect(nested).toHaveAttribute('aria-checked', 'true');

  // Create a new task from "Plain line" via format toolbar, toggle it, undo toggle & creation, redo
  await page.evaluate(() => {
    const ps = document.querySelectorAll('#content > p:not(.render-caret-spacer)');
    const target = ps[ps.length - 1];
    const r = document.createRange();
    r.selectNodeContents(target);
    r.collapse(false);
    getSelection().removeAllRanges();
    getSelection().addRange(r);
    document.getElementById('content').focus();
  });
  await page.locator('.edit-bar button[data-kind="task"]').click();
  await expect(page.locator('.task-toggle')).toHaveCount(3);
  const created = page.locator('.task-toggle').nth(2);
  await created.click();
  await expect(created).toHaveAttribute('aria-checked', 'true');

  await page.keyboard.press('Meta+z');
  await expect(created).toHaveAttribute('aria-checked', 'false');
  await page.keyboard.press('Meta+z');
  await expect(page.locator('.task-toggle')).toHaveCount(2);
  await page.keyboard.press('Shift+Meta+z');
  await expect(page.locator('.task-toggle')).toHaveCount(3);
  await page.keyboard.press('Shift+Meta+z');
  await expect(page.locator('.task-toggle').nth(2)).toHaveAttribute('aria-checked', 'true');

  // Switch to Source and verify saved Markdown matches
  await page.evaluate(() => toggleView());
  const sourceMd = await page.evaluate(() => document.getElementById('textarea').value);
  expect(sourceMd).toContain('- [x] **Bold** and [link](https://example.com)');
  expect(sourceMd).toContain('  - [x] Nested task');
  expect(sourceMd).toContain('- [x] Plain line');

  // Switching to a new document must isolate history (cannot undo previous doc)
  await page.evaluate(async () => {
    await loadContent('/tmp/task-other.md', '- [ ] Fresh doc', 720, false, false);
    await NativeChrome.setMode('edit');
  });
  await page.keyboard.press('Meta+z');
  await expect(page.locator('#content')).toContainText('Fresh doc');
  await expect(page.locator('.task-toggle').first()).toHaveAttribute('aria-checked', 'false');
});
