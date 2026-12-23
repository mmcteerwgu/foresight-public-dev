import { after, describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { chromeFound, closeChrome, openBoard } from './browser.js';

const PAGES_AT_ONCE = 8;
const skip = chromeFound ? false : 'Google Chrome not found';

/** A test with its own server, data and browser storage, so these can run side by side. */
function pageTest(name, run, settings) {
  test(name, async () => {
    const board = await openBoard(settings);
    try {
      await run(board);
    } finally {
      await board.close();
    }
  });
}

const boardText = () => document.querySelector('#board').textContent;
const boardHas = (text) => document.querySelector('#board').textContent.includes(text);
const errorHas = (text) => document.querySelector('#save-error').textContent.includes(text);
const focus = (selector) => document.querySelector(selector).focus();
const card = (id) => '[data-focus="task-' + id + '"]';
const inField = (name, rest = 'input') => '[data-name="' + name + '"] ' + rest;
const focused = () => document.activeElement.dataset.focus;
const has = (selector, text = '') => document.querySelector(selector)?.textContent.includes(text);
const lacks = (selector) => !document.querySelector(selector);
const valueOf = (selector) => document.querySelector(selector).value;
const order = (column) => [...document.querySelectorAll('.column')[column].querySelectorAll('[data-focus^="task-"]')]
  .map((node) => Number(node.dataset.focus.slice(5)));
const orderIs = (column, wanted) => [...document.querySelectorAll('.column')[column]
  .querySelectorAll('[data-focus^="task-"]')].map((node) => node.dataset.focus.slice(5)).join() === wanted;
/** Change a field the way finishing an edit does. */
const setField = (selector, value) => {
  const input = document.querySelector(selector);
  if (input.type === 'checkbox') input.checked = value;
  else input.value = value;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
};
async function openTask(page, id) {
  await page.click(card(id));
  await page.waitFor(has, '#panel[open]');
}
const focusedField = () => document.activeElement.closest('[data-name]')?.dataset.name;
const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const titleField = () => [document.querySelector('#add-title').value, document.activeElement.id];
const firstBucket = async (server) => (await server.board()).buckets[0].id;

describe('the page', { concurrency: PAGES_AT_ONCE, skip }, () => {
after(closeChrome);

pageTest('when a task is added by keyboard, expect it on the board after a reload', async ({ page, server }) => {
  await page.evaluate(focus, '#add-title');
  await page.type('Water the beans');
  await page.press('Enter');
  await page.waitFor(boardHas, 'Water the beans');
  assert.deepEqual(await page.evaluate(titleField), ['', 'add-title']);
  await page.reload();
  await page.waitFor(boardHas, 'Water the beans');
  assert.deepEqual(page.errors, []);
});

pageTest('when the board changes while typing a title, expect text and focus kept', async ({ page, server }) => {
  await page.evaluate(focus, '#add-title');
  await page.type('Half a tit');
  await server.post('api/tasks', { bucketId: await firstBucket(server), title: 'From elsewhere' });
  await page.waitFor(boardHas, 'From elsewhere');
  assert.deepEqual(await page.evaluate(titleField), ['Half a tit', 'add-title']);
  assert.deepEqual(page.errors, []);
});

pageTest('when the server restarts, expect the next save to work without a reload', async ({ page, server }) => {
  await page.evaluate(focus, '#add-title');
  await page.type('Keep me');
  await server.restart();
  await page.press('Enter');
  await page.waitFor(boardHas, 'Keep me');
  assert.deepEqual(await page.evaluate(titleField), ['', 'add-title']);
});

pageTest('when a different board starts on the same port, expect no save into it', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('For the demo');
  await server.stop();
  await server.start({ demo: false });
  await page.press('Tab');
  await page.waitFor(has, inField('notes', '.field-error'), 'Reload the page and try again.');
  assert.equal((await server.board()).tasks.find((task) => task.id === 2).notes, '');
});

pageTest('when the page sees the different board before a save, expect a message and no save', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('For the demo');
  await server.stop();
  await server.start({ demo: false });
  await page.comeBack();
  await page.waitFor(has, '#messages', 'A different board is open here now. Reload the page to see it.');
  await page.press('Tab');
  await page.waitFor(has, inField('notes', '.field-error'), 'Reload the page and try again.');
  assert.equal((await server.board()).tasks.find((task) => task.id === 2).notes, '');
});

pageTest('when a backup with the same rev is restored, expect the page to show it', async ({ page, server }) => {
  await server.stop();
  execFileSync('python3', ['-c', 'import sqlite3, sys\nwith sqlite3.connect(sys.argv[1]) as db: '
    + 'db.execute("UPDATE tasks SET title = \'Restored\' WHERE id = 1")', path.join(server.folder, 'foresight.db')]);
  await server.start();
  await page.comeBack();
  await page.waitFor(boardHas, 'Restored');
});

pageTest('when the server stops, expect the out-of-date message', async ({ page, server }) => {
  await server.stop();
  await page.waitFor(() => document.querySelector('#messages').textContent
    === "Can't reach Foresight. This may be out of date.");
});

pageTest('when one save works after another failed, expect the failure still shown', async ({ page, server }) => {
  await page.failSaves(true);
  await page.evaluate(focus, '#add-title');
  await page.type('Unsaved');
  await page.press('Enter');
  await page.waitFor(errorHas, 'Adding a task: Not saved.');
  await page.failSaves(false);
  await page.evaluate(focus, card(1));
  await page.press('ArrowRight', 'Shift');
  await page.waitFor(() => document.querySelectorAll('.column')[1].textContent.includes('Order seeds'));
  assert.equal(await page.evaluate(errorHas, 'Adding a task: Not saved.'), true);
  assert.deepEqual(page.errors, []);
});

pageTest('when a title holds markup, expect it shown as text', async ({ page }) => {
  assert.match(await page.evaluate(boardText), /<b>simple<\/b>/);
  assert.equal(await page.evaluate(() => document.querySelectorAll('#board b').length), 0);
  assert.deepEqual(page.errors, []);
});

pageTest('when a notice is dismissed, expect it gone after a reload', async ({ page, server }) => {
  await server.stop();
  writeFileSync(path.join(server.folder, 'foresight.db'), 'garbage'.repeat(500));
  await server.start();
  await page.reload();
  await page.waitFor(() => document.querySelector('#notices').textContent.includes('The database was damaged'));
  await page.click('#notices button');
  await page.waitFor(() => document.querySelector('#notices').textContent === '');
  await page.reload();
  assert.equal(await page.evaluate(() => document.querySelector('#notices').textContent), '');
});

// ---- the task panel ----

pageTest('when a due date is changed in the panel, expect it on the card after a reload', async ({ page }) => {
  await openTask(page, 2);
  await page.evaluate(setField, inField('due'), '2027-02-03');
  await page.waitFor(has, '#board', 'due Feb 3');
  await page.reload();
  await page.waitFor(has, '#board', 'due Feb 3');
  assert.deepEqual(page.errors, []);
});

pageTest('when every kind of field is edited, expect each one saved', async ({ page, server }) => {
  await openTask(page, 1);
  await page.evaluate(setField, inField('title'), 'Order bulbs');
  await page.evaluate(setField, inField('bucketId', 'select'), 'demo-shed');
  await page.evaluate(setField, inField('columnId', 'select'), '2');
  await page.evaluate(setField, inField('waitingOn'), 'the shop');
  await page.evaluate(setField, inField('notes', 'textarea'), 'one\ntwo');
  await page.evaluate(setField, inField('storyTitle'), 'My story');
  await page.waitFor(has, '#board', 'story: My story');
  const saved = (await server.board()).tasks.find((task) => task.id === 1);
  assert.deepEqual([saved.title, saved.bucketId, saved.columnId, saved.waitingOn, saved.notes],
    ['Order bulbs', 'demo-shed', 2, 'the shop', 'one\ntwo']);
  assert.deepEqual(page.errors, []);
});

pageTest('when another tab edits the open task, expect new values except where typing', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('my note');
  await server.post('api/tasks/2', { changes: { title: 'New title', notes: 'their note' } });
  await page.comeBack();
  await page.waitFor((selector) => document.querySelector(selector).value === 'New title', inField('title'));
  assert.equal(await page.evaluate(valueOf, inField('notes', 'textarea')), 'my note');
});

pageTest('when the open task is archived elsewhere, expect Restore and the typed text kept', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('my note');
  await server.post('api/tasks/2', { changes: { archived: true } });
  await page.comeBack();
  await page.waitFor(has, '[data-action="archive"]', 'Restore');
  assert.equal(await page.evaluate(valueOf, inField('notes', 'textarea')), 'my note');
  assert.equal(await page.evaluate(lacks, card(2)), true);
});

pageTest('when a field fails to save, expect the text kept, and Retry to save it', async ({ page, server }) => {
  await openTask(page, 2);
  await page.failSaves(true);
  await page.evaluate(setField, inField('notes', 'textarea'), 'Precious');
  await page.waitFor(has, inField('notes', '.field-error'), 'Not saved.');
  await server.post('api/tasks', { bucketId: 'demo-shed', title: 'Causes a redraw' });
  await page.comeBack();
  await page.waitFor(boardHas, 'Causes a redraw');
  assert.equal(await page.evaluate(valueOf, inField('notes', 'textarea')), 'Precious');
  await page.failSaves(false);
  await page.click(inField('notes', '.retry'));
  await page.waitFor(lacks, inField('notes', '.retry'));
  assert.equal((await server.board()).tasks.find((task) => task.id === 2).notes, 'Precious');
});

pageTest('when closing with text that will not save, expect the question first', async ({ page }) => {
  await openTask(page, 2);
  await page.failSaves(true);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('Precious');
  await page.press('Escape');
  await page.waitFor(has, '#panel-question', 'Discard the unsaved change?');
  await page.click('#keep-editing');
  assert.equal(await page.evaluate(valueOf, inField('notes', 'textarea')), 'Precious');
  await page.press('Escape');
  await page.waitFor(has, '#panel-question', 'Discard');
  await page.click('#discard');
  await page.waitFor(lacks, '#panel[open]');
});

pageTest('when Retry works after the discard question, expect the question gone', async ({ page }) => {
  await openTask(page, 2);
  await page.failSaves(true);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('Precious');
  await page.press('Escape');
  await page.waitFor(() => !document.querySelector('#panel-question').hidden);
  await page.failSaves(false);
  await page.click(inField('notes', '.retry'));
  await page.waitFor(() => document.querySelector('#panel-question').hidden);
  assert.equal(await page.evaluate(has, '#panel[open]'), true);
});

pageTest('when Esc is pressed after typing, expect the text saved and focus back on the card', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('Kept');
  await page.press('Escape');
  await page.waitFor(lacks, '#panel[open]');
  assert.equal(await page.evaluate(focused), 'task-2');
  assert.equal((await server.board()).tasks.find((task) => task.id === 2).notes, 'Kept');
});

pageTest('when a year is half typed, expect no wrong date saved', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(setField, inField('due'), '0002-01-19');
  await page.press('Escape');
  await page.waitFor(has, inField('due', '.field-error'), 'Enter a real date.');
  assert.equal((await server.board()).tasks.find((task) => task.id === 2).due, null);
});

pageTest('when a date is left half typed, expect it pointed out and the panel kept open', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('due'));
  await page.type('0203');
  await page.evaluate(focus, inField('waitingOn'));
  await page.waitFor(has, inField('due', '.field-error'), 'Enter a real date.');
  await page.press('Escape');
  await page.waitFor(has, '#panel-question', 'Discard the unsaved change?');
  await page.waitFor(() => !document.querySelector('#panel-question').hidden);
  assert.equal((await server.board()).tasks.find((task) => task.id === 2).due, null);
});

pageTest('when a milestone date is left half typed, expect the panel kept open', async ({ page }) => {
  await page.click('[data-focus="bucket-of-1"]');
  await page.waitFor(has, '#panel[open]');
  await page.click('[data-action="add-milestone"]');
  await page.type('Beds');
  await page.press('Tab');
  await page.type('0203');
  await page.press('Escape');
  await page.waitFor(() => !document.querySelector('#panel-question').hidden);
  await page.waitFor(has, inField('milestones', '.field-error'), 'Enter a real date.');
});

pageTest('when another card is clicked right after typing, expect the text saved and that card open', async ({ page, server }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('Kept');
  await page.click(card(5));
  await page.waitFor(has, '#panel-title', 'Sort the hand tools');
  assert.equal((await server.board()).tasks.find((task) => task.id === 2).notes, 'Kept');
});

pageTest('when the mouse moves just before another card is clicked, expect that card open', async ({ page }) => {
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('Kept');
  // The move's timer is still waiting when the press starts, and the save redraws the board during the press.
  await page.evaluate(() => window.addEventListener('pointerdown', () => {
    document.dispatchEvent(new PointerEvent('pointermove', { buttons: 0 }));
  }, { capture: true, once: true }));
  await page.click(card(5));
  await page.waitFor(has, '#panel-title', 'Sort the hand tools');
});

pageTest('when more is typed during a slow save, expect it kept as unsaved', async ({ page }) => {
  await openTask(page, 2);
  await page.slowSaves(500);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('one');
  await page.press('Escape');
  await page.type(' two');
  await page.waitFor(() => !document.querySelector('#panel-question').hidden);
  assert.equal(await page.evaluate(valueOf, inField('notes', 'textarea')), 'one two');
});

pageTest('when the open task is archived, expect focus kept in the panel and then near its place', async ({ page }) => {
  await openTask(page, 2);
  await page.evaluate(focus, '[data-action="archive"]');
  await page.press('Enter');
  await page.waitFor(has, '[data-action="archive"]', 'Restore');
  await page.waitFor(() => document.activeElement.dataset.action === 'archive');
  await page.press('Escape');
  await page.waitFor(lacks, '#panel[open]');
  assert.equal(await page.evaluate(focused), 'task-3');
});

pageTest('when an older answer arrives after a newer one, expect the newer board kept', async ({ page, server }) => {
  await page.evaluate(() => {
    const send = window.fetch;
    let first = true;
    window.fetch = async (url, options) => {
      const isFirst = first && url === '/api/board';
      if (isFirst) first = false;
      const answer = await send(url, options);
      if (isFirst) await new Promise((resolve) => { setTimeout(resolve, 500); });
      return answer;
    };
  });
  await page.comeBack();
  await pause(100);
  await server.post('api/tasks', { bucketId: 'demo-shed', title: 'Newer' });
  await page.comeBack();
  await page.waitFor(boardHas, 'Newer');
  await pause(600);
  assert.equal(await page.evaluate(boardHas, 'Newer'), true);
});

// ---- Jira ----

const ORDER_SEEDS = {
  key: 'DEMO-12', summary: 'Order seeds', type: 'Task', status: 'new', due: '2027-01-19'
};
const PLOT_MAP = { key: 'DEMO-14', summary: 'Draw the plot map', type: 'Task', status: 'indeterminate' };
const jira = (tickets, checked = {}) => ({ ok: true, tickets, checked });

pageTest('when a refresh file arrives, expect its card and an open panel undisturbed', async ({ page, server }) => {
  await openTask(page, 1);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('half a no');
  server.refresh(jira([{ ...ORDER_SEEDS, summary: 'Order bulbs' }, PLOT_MAP,
    { key: 'DEMO-20', summary: 'Buy <i>twine</i>', type: 'Bug', status: 'new' }]));
  await page.waitFor(boardHas, 'Buy <i>twine</i>');
  await page.waitFor((selector) => document.querySelector(selector).value === 'Order bulbs', inField('title'));
  assert.equal(await page.evaluate(valueOf, inField('notes', 'textarea')), 'half a no');
  assert.equal(await page.evaluate(focusedField), 'notes');
  assert.deepEqual(page.errors, []);
});

pageTest('when a closed card is undone, expect it back in its column after a reload', async ({ page, server }) => {
  server.refresh(jira([ORDER_SEEDS], { 'DEMO-14': 'closed' }));
  await page.waitFor(orderIs, 3, '4,8,9,10');
  await openTask(page, 4);
  await page.waitFor(has, '#panel', 'so it moved here from Doing.');
  await page.click('[data-action="undo-close"]');
  await page.waitFor(orderIs, 1, '5,4');
  assert.equal(await page.evaluate(() => document.querySelector('[data-action="undo-close"]').offsetParent), null);
  await page.reload();
  assert.deepEqual(await page.evaluate(order, 1), [5, 4]);
});

pageTest("when Use Jira's is pressed, expect Jira's value and later refreshes to update it", async ({ page, server }) => {
  server.refresh(jira([ORDER_SEEDS, PLOT_MAP]), { minutesAgo: 2 });
  await page.waitFor(async () => (await (await fetch('/api/board')).json()).refresh.good);
  await openTask(page, 1);
  await page.waitFor(lacks, '[data-action="use-jira-title"]:not([hidden] *)');
  await page.evaluate(setField, inField('title'), 'My words');
  await page.waitFor(boardHas, 'My words');
  await page.waitFor(has, '#panel', 'Jira has: Order seeds');
  await page.evaluate(focus, '[data-action="use-jira-title"]');
  await page.press('Enter');
  await page.waitFor(boardHas, 'Order seeds');
  await page.waitFor((selector) => document.querySelector(selector).value === 'Order seeds', inField('title'));
  assert.equal(await page.evaluate(focusedField), 'title');
  server.refresh(jira([{ ...ORDER_SEEDS, summary: 'Order bulbs' }, PLOT_MAP]));
  await page.waitFor(boardHas, 'Order bulbs');
});

/** Change a title Jira supplies, then focus the button that hands it back. */
async function focusUseJira(page, server) {
  server.refresh(jira([ORDER_SEEDS, PLOT_MAP]));
  await page.waitFor(async () => (await (await fetch('/api/board')).json()).refresh.good);
  await openTask(page, 1);
  await page.evaluate(setField, inField('title'), 'My words');
  await page.waitFor(has, '#panel', 'Jira has: Order seeds');
  await page.evaluate(focus, '[data-action="use-jira-title"]');
}
const titleIs = (selector, wanted) => document.querySelector(selector).value === wanted;

pageTest("when the board is checked again just as Use Jira's finishes, expect the focus on the field", async ({ page, server }) => {
  await focusUseJira(page, server);
  await page.evaluate(() => {
    const send = window.fetch;
    let saved = false;
    window.fetch = async (url, options) => {
      const response = await send(url, options);
      if (options?.method === 'POST') saved = true;
      else if (saved && url === '/api/board') {
        // The first look after the save is overtaken by a second, which takes longer.
        window.fetch = async (...request) => {
          const later = await send(...request);
          await new Promise((resolve) => { setTimeout(resolve, 300); });
          return later;
        };
        document.dispatchEvent(new Event('visibilitychange'));
      }
      return response;
    };
  });
  await page.press('Enter');
  await page.waitFor(titleIs, inField('title'), 'Order seeds');
  await pause(200);
  assert.equal(await page.evaluate(focusedField), 'title');
});

pageTest("when Use Jira's finishes before the browser redraws, expect the focus on the field", async ({ page, server }) => {
  await focusUseJira(page, server);
  await page.evaluate(() => {
    window.fetch = async (url, { method = 'GET', headers = {}, body } = {}) => {
      const request = new XMLHttpRequest();
      request.open(method, url, false); // holds up the page, so nothing is drawn until the answer is in
      Object.entries(headers).forEach(([name, value]) => request.setRequestHeader(name, value));
      request.send(body);
      return { ok: request.status < 300, status: request.status, json: async () => JSON.parse(request.responseText) };
    };
  });
  await page.press('Enter');
  await page.waitFor(titleIs, inField('title'), 'Order seeds');
  await pause(200);
  assert.equal(await page.evaluate(focusedField), 'title');
});

pageTest('when Jira failed, expect the reason and the time of the last good read', async ({ page, server }) => {
  await server.post('api/buckets', { kind: 'goal', title: 'Work' });
  await server.post('api/buckets/goal-work', { changes: { tasksIn: 'jira' } });
  server.refresh(jira([ORDER_SEEDS]), { minutesAgo: 1 });
  await page.waitFor(has, '#status', 'Jira ok');
  const updated = await page.evaluate(() => document.querySelector('#status').textContent.split(' · ')[0]);
  server.refresh({ ok: false, error: 'Timed out' });
  await page.waitFor(has, '#refresh-problem', ': Timed out');
  assert.equal(await page.evaluate(() => document.querySelector('#status').textContent.split(' · ')[0]), updated);
  assert.match(updated, /^Updated /);
  const link = await page.evaluate(() => {
    const node = document.querySelector('#board .label.source a');
    return [node.href, node.textContent, node.target, node.rel];
  });
  assert.deepEqual(link, ['https://example.atlassian.net/browse/DEMO-12', 'DEMO-12', '_blank', 'noopener noreferrer']);
  assert.deepEqual(page.errors, []);
}, { demo: false });

pageTest('when a goal takes its tasks from Jira, expect its project key asked for', async ({ page, server }) => {
  await page.click('[data-focus="bucket-of-3"]');
  await page.waitFor(has, '#panel[open]', 'Where its tasks live');
  assert.equal(await page.evaluate(lacks, inField('jiraScope')), true);
  await page.evaluate(setField, inField('tasksIn', 'select'), 'jira');
  await page.waitFor((selector) => document.querySelector(selector), inField('jiraScope'));
  await page.evaluate(setField, inField('jiraScope'), 'demo');
  await page.waitFor((selector) => document.querySelector(selector).value === 'DEMO', inField('jiraScope'));
  assert.equal((await server.board()).buckets.find((bucket) => bucket.id === 'demo-shed').jiraScope, 'DEMO');
});

pageTest('when proposals are answered, expect a card for the accepted one and the tray gone', async ({ page, server }) => {
  assert.equal(await page.evaluate(() => document.querySelector('#tray').hidden), true);
  await server.post('api/buckets', { kind: 'goal', title: 'Learn to swim' });
  server.refresh({ ok: false, error: 'Timed out' }, {
    proposals: [{ bucketId: 'goal-learn-to-swim', text: 'Find a pool' }, { bucketId: 'goal-learn-to-swim', text: 'Buy goggles' }]
  });
  await page.waitFor(has, '#tray:not([hidden])', 'Find a pool');
  assert.match(await page.evaluate(() => document.querySelector('#tray li').textContent),
    /Find a pool.*Goal: Learn to swim.*Proposed by Claude/);
  await page.evaluate(focus, '#tray [data-focus="accept-1"]');
  await page.press('Enter');
  await page.waitFor(has, '#board .column', 'Find a pool');
  await page.waitFor(() => document.activeElement.dataset.focus === 'accept-2');
  await page.click('#tray [data-focus="decline-2"]');
  await page.waitFor(() => document.querySelector('#tray').hidden);
  assert.equal(await page.evaluate(boardHas, 'Buy goggles'), false);
  assert.deepEqual(page.errors, []);
});

// ---- goals and projects ----

pageTest('when a goal is added on an empty board, expect it offered for new tasks', async ({ page, server }) => {
  await page.click('#add-bucket-button');
  await page.waitFor(has, '#panel[open]');
  await page.evaluate(setField, inField('title'), 'Learn to swim');
  await page.click('[data-action="create"]');
  await page.waitFor(has, '#add-bucket', 'Goal: Learn to swim');
  assert.match(readFileSync(path.join(server.folder, 'goals', 'goal-learn-to-swim.md'), 'utf8'), /Learn to swim/);
  assert.deepEqual(page.errors, []);
}, { demo: false });

pageTest('when a bucket label is pressed, expect its details and tasks', async ({ page, server }) => {
  await page.click('[data-focus="bucket-of-1"]');
  await page.waitFor(has, '#panel[open]', 'Draw the plot map');
  await page.evaluate(setField, inField('status', 'select'), 'blocked');
  await page.click('[data-action="add-milestone"]');
  await page.evaluate(setField, inField('milestones', '.milestone-label'), 'Beds built');
  await page.waitFor(() => document.querySelector('[data-name="milestones"]').dataset.saved === 'true');
  const saved = (await server.board()).buckets.find((bucket) => bucket.id === 'demo-garden');
  assert.deepEqual([saved.status, saved.milestones], ['blocked', [{ date: null, label: 'Beds built', done: false }]]);
  await page.click('[data-action="archive"]');
  await page.waitFor(has, '#panel', 'open tasks first.');
  assert.deepEqual(page.errors.filter((text) => !text.includes('400')), []);
});

pageTest('when a button is pressed before the board catches up with a save, expect the press to count', async ({ page }) => {
  await page.click('[data-focus="bucket-of-1"]');
  await page.waitFor(has, '#panel[open]', 'Draw the plot map');
  await page.evaluate(() => {
    const send = window.fetch;
    window.fetch = (url, options) => (url === '/api/board' ? new Promise(() => {}) : send(url, options));
  });
  await page.click('[data-action="add-milestone"]');
  await page.evaluate(setField, inField('milestones', '.milestone-label'), 'Beds built');
  await page.waitFor(() => document.querySelector('[data-name="milestones"]').dataset.saved === 'true');
  await page.click('[data-action="archive"]');
  await page.waitFor(has, '#panel', 'open tasks first.');
  assert.equal(await page.evaluate(valueOf, inField('milestones', '.milestone-label')), 'Beds built');
});

// ---- filter ----

pageTest('when text matches an archived card, expect it under Archived', async ({ page, server }) => {
  await server.post('api/tasks/5', { changes: { archived: true } });
  await page.comeBack();
  await page.waitFor(lacks, card(5));
  await page.evaluate(focus, '#filter-text');
  await page.type('hand tools');
  await page.waitFor(has, '#archived', 'Archived (1)');
  assert.equal(await page.evaluate(has, '#board', '0 of 3'), true);
  await page.click(card(5));
  await page.waitFor(has, '[data-action="archive"]', 'Restore');
  await page.click('#filter-clear');
  await page.waitFor(orderIs, 0, '1,2,3');
});

pageTest('when a new tab opens, expect no filter, but a reload keeps it', async ({ page, newTab }) => {
  await page.evaluate(setField, '#filter-bucket', 'demo-shed');
  await page.waitFor(orderIs, 1, '5');
  await page.reload();
  assert.deepEqual(await page.evaluate(order, 1), [5]);
  const other = await newTab();
  assert.deepEqual(await other.evaluate(order, 1), [4, 5]);
  await other.close();
});

pageTest('when a saved filter has a choice the page no longer offers, expect it ignored', async ({ page }) => {
  await page.evaluate(() => sessionStorage.setItem('foresight-filter', '{"tag":"weekend"}'));
  await page.reload();
  await page.waitFor(orderIs, 1, '4,5');
  assert.equal(await page.evaluate(() => document.querySelector('#filter-clear').hidden), true);
});

// ---- drag and drop, and keys ----

pageTest('when a card is dragged to another column, expect it there', async ({ page }) => {
  await page.drag(card(1), '.column:nth-child(2) h2');
  await page.waitFor(orderIs, 1, '1,4,5');
  await page.reload();
  assert.deepEqual(await page.evaluate(order, 1), [1, 4, 5]);
  assert.deepEqual(page.errors, []);
});

pageTest('when dropped beside a card while a filter hides others, expect it beside that card', async ({ page, server }) => {
  await server.post('api/tasks/2', { changes: { title: 'Hidden' } });
  await page.comeBack();
  await page.waitFor(boardHas, 'Hidden');
  for (const id of [1, 3, 4]) await server.post('api/tasks/' + id, { changes: { epicTitle: 'Show' } });
  await page.comeBack();
  await page.waitFor(() => [...document.querySelectorAll('#filter-epic option')].some((o) => o.value === 'Show'));
  await page.evaluate(setField, '#filter-epic', 'Show');
  await page.waitFor(orderIs, 0, '1,3');
  await page.drag(card(4), '.column:nth-child(1) .card:nth-child(2)', 0.1);
  await page.waitFor(orderIs, 0, '1,4,3');
  await page.click('#filter-clear');
  await page.waitFor(orderIs, 0, '1,2,4,3');
});

pageTest('when the board changes during a drag, expect the change to wait for the drop', async ({ page, server }) => {
  await page.drag(card(1), '.column:nth-child(2) h2', 0.5, async () => {
    await server.post('api/tasks', { bucketId: 'demo-shed', title: 'From elsewhere' });
    await page.comeBack();
    await pause(300);
    assert.equal(await page.evaluate(() => document.querySelectorAll('.dragged').length), 1);
    assert.equal(await page.evaluate(boardHas, 'From elsewhere'), false);
  });
  await page.waitFor(orderIs, 1, '1,4,5');
  await page.waitFor(boardHas, 'From elsewhere');
});

pageTest('when Shift and arrows move a card, expect focus to follow and the move announced', async ({ page }) => {
  await page.evaluate(focus, card(1));
  await page.press('ArrowDown');
  assert.equal(await page.evaluate(focused), 'task-2');
  await page.press('ArrowUp', 'Shift');
  await page.waitFor(orderIs, 0, '2,1,3');
  await page.press('ArrowRight', 'Shift');
  await page.waitFor(orderIs, 1, '4,5,2');
  await page.waitFor(has, '#moved', 'Moved to Doing, 3 of 3.');
  assert.equal(await page.evaluate(focused), 'task-2');
});

pageTest('when Shift and Right are pressed twice quickly, expect the card two columns over', async ({ page }) => {
  await page.evaluate(focus, card(1));
  await page.press('ArrowRight', 'Shift');
  await page.press('ArrowRight', 'Shift');
  await page.waitFor(orderIs, 2, '6,7,1');
  assert.equal(await page.evaluate(focused), 'task-1');
});

pageTest('when a failed move works later from the panel, expect the old error gone', async ({ page }) => {
  await page.failSaves(true);
  await page.evaluate(focus, card(1));
  await page.press('ArrowRight', 'Shift');
  await page.waitFor(errorHas, 'Moving "Order seeds": Not saved.');
  await page.failSaves(false);
  await openTask(page, 1);
  await page.evaluate(setField, inField('columnId', 'select'), '2');
  await page.waitFor(orderIs, 1, '4,5,1');
  await page.waitFor(() => document.querySelector('#save-error').textContent === '');
});

pageTest('when a card is archived elsewhere during a drag, expect a message and no error', async ({ page, server }) => {
  await page.drag(card(1), '.column:nth-child(2) h2', 0.5, async () => {
    await server.post('api/tasks/1', { changes: { archived: true } });
    await page.comeBack();
    await pause(300);
  });
  await page.waitFor(errorHas, 'That task is no longer on the board.');
  await page.click('#save-error button');
  await page.waitFor(() => document.querySelector('#save-error').textContent === '');
  assert.deepEqual(page.errors, []);
});

pageTest('when shortcut letters are typed, expect them to work only outside fields', async ({ page }) => {
  await page.press('n');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'add-title');
  await openTask(page, 2);
  await page.evaluate(focus, inField('notes', 'textarea'));
  await page.type('n/?');
  assert.equal(await page.evaluate(valueOf, inField('notes', 'textarea')), 'n/?');
});

// ---- email and meetings ----

const SEED_EMAIL = {
  id: 'm1', name: 'A Teammate', day: '2027-01-19', url: 'https://outlook.office365.com/owa/?ItemID=1',
  tasks: [{ title: 'Send the seed list', bucketId: 'demo-garden' }]
};
const readEmail = (server) => server.post('api/settings', { changes: { capture: { email: true, bucketId: 'demo-shed' } } });

pageTest('when a found file arrives, expect a card that links to its email', async ({ page, server }) => {
  await readEmail(server);
  server.foundInEmail([SEED_EMAIL]);
  await page.waitFor(boardHas, 'Send the seed list');
  const id = (await server.board()).tasks.find(({ title }) => title === 'Send the seed list').id;
  const link = () => [...document.querySelectorAll('#board .label a')].map((node) => [node.textContent, node.href, node.target, node.rel]);
  assert.deepEqual(await page.evaluate(link), [['from email', SEED_EMAIL.url, '_blank', 'noopener noreferrer']]);
  await openTask(page, id);
  await page.waitFor(has, '#panel', 'Found in an email from A Teammate, Jan 19. Open it');
  assert.equal(await page.evaluate(() => document.querySelector('#panel .hint a').href), SEED_EMAIL.url);
  assert.deepEqual(page.errors, []);
});

pageTest('when email failed but Jira worked, expect only the email problem', async ({ page, server }) => {
  await readEmail(server);
  server.refresh(jira([ORDER_SEEDS, PLOT_MAP]));
  server.foundInEmail('Timed out');
  await page.waitFor(has, '#refresh-problem', 'Timed out');
  await page.waitFor(has, '#status', 'Jira ok');
  assert.match(await page.evaluate(() => document.querySelector('#refresh-problem').textContent),
    /^Email failed at [\d:]+ [AP]M: Timed out$/);
});

pageTest('when email is switched on with no goal chosen, expect the reason and the switch still off', async ({ page, server }) => {
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.click(inField('capture-email'));
  await page.waitFor(has, '[data-name="capture-email"] .field-error', 'Choose where tasks go when no goal fits.');
  assert.equal(await page.evaluate(() => document.querySelector('[data-name="capture-email"] input').checked), false);
  await page.evaluate(setField, inField('capture-bucketId', 'select'), 'demo-shed');
  await page.waitFor(() => document.querySelector('[data-name="capture-bucketId"]').dataset.saved);
  await page.click(inField('capture-email'));
  await page.waitFor(() => document.querySelector('[data-name="capture-email"]').dataset.saved);
  assert.equal((await server.board()).settings.capture.email, true);
});

pageTest('when a skip word is added, expect it kept after a reload', async ({ page, server }) => {
  await openSettings(page);
  await page.evaluate(unfoldAll);
  assert.equal(await page.evaluate(valueOf, inField('capture-skipWords')), 'interview, performance');
  await page.evaluate(setField, inField('capture-skipWords'), 'interview,  salary review ,');
  await page.waitFor(() => document.querySelector('[data-name="capture-skipWords"]').dataset.saved);
  assert.deepEqual((await server.board()).settings.capture.skipWords, ['interview', 'salary review']);
  await page.reload();
  await openSettings(page);
  assert.equal(await page.evaluate(valueOf, inField('capture-skipWords')), 'interview, salary review');
});

// ---- settings ----

const openSettings = async (page) => {
  await page.click('#settings-button');
  await page.waitFor(has, '#panel[open]', 'Settings');
};

pageTest('when a settings section is opened, expect it still open after the panel is rebuilt', async ({ page }) => {
  await openSettings(page);
  assert.equal(await page.evaluate(() => document.querySelectorAll('#panel details[open]').length), 0);
  await page.click('#panel details > summary');
  await page.click('#panel details details > summary');
  await page.evaluate(setField, inField('column-1-name'), 'Up next');
  await page.waitFor(has, '#panel details details > summary', 'Up next');
  assert.equal(await page.evaluate(() => document.querySelectorAll('#panel details[open]').length), 2);
});

const unfoldAll = () => document.querySelectorAll('#panel details').forEach((fold) => { fold.open = true; });

pageTest('when a column is renamed in settings, expect the heading to change without a reload', async ({ page }) => {
  await openSettings(page);
  await page.evaluate(setField, inField('column-1-name'), 'Up next');
  await page.waitFor(has, '#board h2', 'Up next');
  assert.deepEqual(page.errors, []);
});

pageTest('when columns are added, moved and deleted, expect the board to follow and no task lost', async ({ page }) => {
  const names = () => [...document.querySelectorAll('#board h2 .name')].map((node) => node.textContent).join();
  const namesAre = (wanted) => [...document.querySelectorAll('#board h2 .name')]
    .map((node) => node.textContent).join() === wanted;
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.evaluate(setField, inField('new-column-name'), 'Someday');
  await page.click('[data-action="add-column"]');
  await page.waitFor(namesAre, 'Next,Doing,Waiting,Done,Someday');
  await page.waitFor(() => document.querySelector('[data-action="column-5-up"]'));
  await page.evaluate(unfoldAll);
  await page.click('[data-action="column-5-up"]');
  await page.waitFor(namesAre, 'Next,Doing,Waiting,Someday,Done');
  await page.evaluate(setField, inField('column-2-tasks', 'select'), '5');
  await page.click('[data-action="column-2-delete"]');
  await page.waitFor(namesAre, 'Next,Waiting,Someday,Done');
  assert.deepEqual(await page.evaluate(order, 2), [4, 5], await page.evaluate(names));
  assert.deepEqual(page.errors, []);
});

pageTest('when a column is moved right after renaming it, expect both saved', async ({ page }) => {
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.evaluate(focus, inField('column-1-name'));
  await page.type('X');
  await page.click('[data-action="column-1-down"]');
  await page.waitFor(() => [...document.querySelectorAll('#board h2 .name')].map((node) => node.textContent)
    .join().match(/^Doing,(NextX|XNext),Waiting,Done$/));
});

pageTest('when a column is moved by keyboard, expect focus to stay on the button', async ({ page }) => {
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.evaluate(focus, '[data-action="column-1-down"]');
  await page.press('Enter');
  await page.waitFor(() => document.querySelector('#board h2 .name').textContent === 'Doing');
  await page.waitFor(() => document.activeElement.dataset.action === 'column-1-down');
});

pageTest('when columns change after choosing where tasks go, expect the choice kept or asked for again', async ({ page, server }) => {
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.evaluate(setField, inField('column-1-tasks', 'select'), '3');
  await server.post('api/columns', { name: 'Soon', category: 'next' });
  await page.comeBack();
  await page.waitFor(() => document.querySelector('[data-name="column-5-name"]'));
  assert.equal(await page.evaluate(valueOf, inField('column-1-tasks', 'select')), '3');
  await server.post('api/columns/3/delete', { moveTo: 2 });
  await page.comeBack();
  await page.waitFor(lacks, '[data-name="column-3-name"]');
  await page.click('[data-action="column-1-delete"]');
  await page.waitFor(has, '#panel', 'Choose where its 3 tasks go.');
  assert.deepEqual(await page.evaluate(order, 0), [1, 2, 3]);
});

pageTest('when a column has already moved, expect Move right to go on from there', async ({ page }) => {
  const secondIs = (wanted) => document.querySelectorAll('#board h2 .name')[wanted].textContent === 'Next';
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.evaluate(focus, inField('new-column-name'));
  await page.type('Some'); // unsaved text stops the panel being rebuilt
  await page.click('[data-action="column-1-down"]');
  await page.waitFor(secondIs, 1);
  await page.click('[data-action="column-1-down"]');
  await page.waitFor(secondIs, 2);
});

pageTest('when the default goal is archived, expect First one chosen', async ({ page, server }) => {
  await server.post('api/buckets', { kind: 'goal', title: 'Brief' });
  await server.post('api/settings', { changes: { quickAdd: { bucketId: 'goal-brief' } } });
  await server.post('api/buckets/goal-brief', { changes: { archived: true } });
  await page.reload();
  await openSettings(page);
  assert.equal(await page.evaluate(() => (
    document.querySelector('[data-name="quickAdd-bucketId"] select').selectedOptions[0]?.textContent)), 'First one');
});

pageTest('when the keys list closes after a redraw, expect focus back where it was', async ({ page, server }) => {
  await page.evaluate(focus, card(2));
  await page.press('?', 'Shift');
  await page.waitFor(has, '#panel-title', 'Keys');
  await server.post('api/tasks', { bucketId: 'demo-shed', title: 'From elsewhere' });
  await page.comeBack();
  await page.waitFor(boardHas, 'From elsewhere');
  await page.press('Escape');
  await page.waitFor(lacks, '#panel[open]');
  assert.equal(await page.evaluate(focused), 'task-2');
});

pageTest('when columns change while one is being named, expect the typed name kept', async ({ page, server }) => {
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.evaluate(focus, inField('new-column-name'));
  await page.type('Some');
  await server.post('api/columns', { name: 'Soon', category: 'next' });
  await page.comeBack();
  await page.waitFor(has, '#board', 'Soon');
  assert.equal(await page.evaluate(valueOf, inField('new-column-name')), 'Some');
});

pageTest('when settings are rebuilt, expect focus to stay in the same field', async ({ page, server }) => {
  await openSettings(page);
  await page.evaluate(unfoldAll);
  await page.evaluate(focus, inField('column-1-limit'));
  await server.post('api/columns', { name: 'Soon', category: 'next' });
  await page.comeBack();
  await page.waitFor(() => document.querySelector('[data-name="column-5-name"]'));
  assert.equal(await page.evaluate(focusedField), 'column-1-limit');
});

pageTest('when dark mode is chosen, expect it after a reload', async ({ page }) => {
  await openSettings(page);
  await page.evaluate(setField, inField('theme-mode', 'select'), 'dark');
  await page.waitFor(() => getComputedStyle(document.documentElement).colorScheme === 'dark');
  await page.reload();
  assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme), 'dark');
});

pageTest('when a label is turned off, expect it gone from cards', async ({ page }) => {
  await openSettings(page);
  await page.evaluate(setField, inField('cardLabels', '[value="due"]'), false);
  await page.waitFor(() => !document.querySelector('#board').textContent.includes('due Jan'));
  assert.deepEqual(page.errors, []);
});

pageTest('when a default goal is set, expect new tasks to start with it', async ({ page }) => {
  await openSettings(page);
  await page.evaluate(setField, inField('quickAdd-bucketId', 'select'), 'demo-shed');
  await page.waitFor(() => document.querySelector('#add-bucket').value === 'demo-shed');
  await page.reload();
  assert.equal(await page.evaluate(valueOf, '#add-bucket'), 'demo-shed');
});

pageTest('when any color is used in either mode, expect readable contrast', async ({ page }) => {
  const worst = await page.evaluate(() => {
    const light = ([r, g, b]) => [r, g, b].map((v) => v / 255)
      .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
      .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    const rgb = (text) => text.match(/[\d.]+/g).slice(0, 3).map(Number);
    const ratio = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const results = [];
    const probe = document.createElement('span');
    document.querySelector('.card').append(probe);
    for (const mode of ['light', 'dark']) {
      document.documentElement.dataset.mode = mode;
      const backgrounds = ['body', '.card'].map((s) => getComputedStyle(document.querySelector(s)).backgroundColor);
      for (const color of ['gray', 'blue', 'teal', 'green', 'yellow', 'orange', 'red', 'purple', 'goal', 'project', 'text', 'quiet', 'problem']) {
        probe.className = 'tone';
        probe.dataset.color = color;
        const tone = light(rgb(getComputedStyle(probe).color));
        for (const background of backgrounds) results.push([ratio(tone, light(rgb(background))), mode, color]);
      }
    }
    return results.sort((a, b) => a[0] - b[0])[0].concat(new Set(results.map((r) => r[0])).size);
  });
  assert.ok(worst[0] >= 4.5, 'Lowest contrast: ' + worst);
  assert.ok(worst[3] > 30, 'The colors did not change between checks');
});

});
