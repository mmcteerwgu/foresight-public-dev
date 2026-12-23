import test from 'node:test';
import assert from 'node:assert/strict';
process.env.TZ = 'America/Denver'; // so the calendar-day tests mean the same on any computer

import * as V from '../static/view.js';

test('when a column has a limit, expect count over limit', () => {
  assert.equal(V.countText({ limit: 2 }, 3), '3/2');
  assert.equal(V.countText({ limit: null }, 3), '3');
});

test('when a filter is on, expect how many of the column are shown', () => {
  assert.equal(V.countText({ limit: null }, 5, 2), '2 of 5');
  assert.equal(V.countText({ limit: 2 }, 5, 0), '0 of 5');
});

const ALL_LABELS = ['bucket', 'source', 'story', 'epic', 'waiting', 'due'];
const NO_FILTER = { text: '', bucketId: '', epic: '' };
const GOAL = { id: 'b1', kind: 'goal', title: 'Launch', color: null };
const settings = (changes) => ({ cardLabels: ALL_LABELS, doneDays: 7, ...changes });
const task = (changes) => ({
  id: 1, bucketId: 'b1', columnId: 1, title: 'Task', notes: '', due: null, source: 'you',
  jiraKey: null, waitingOn: null, storyTitle: null, epicTitle: null, doneAt: null, archived: false, fromJira: null, origin: null, ...changes
});
const FULL = task({
  source: 'jira', jiraKey: 'DEMO-1', storyTitle: 'Nav', epicTitle: 'Hub', waitingOn: 'Legal',
  due: '2027-01-19'
});
const MAIL = { kind: 'email', name: 'A Teammate', day: '2027-01-19', url: 'https://mail.example/1' };
const MEETING = { ...MAIL, kind: 'meeting', name: 'Garden planning' };
const texts = (...args) => V.cardLabels(...args).map((label) => label.text);

test('when a task has every label, expect them in the chosen order', () => {
  assert.deepEqual(texts(FULL, GOAL, settings()),
    ['Goal: Launch', 'DEMO-1', 'story: Nav', 'epic: Hub', 'waiting on Legal', 'due Jan 19']);
  assert.deepEqual(texts(FULL, GOAL, settings({ cardLabels: ['due', 'bucket'] })), ['due Jan 19', 'Goal: Launch']);
});

test('when a task has only a bucket, expect one label', () => {
  assert.deepEqual(texts(task(), { ...GOAL, kind: 'project' }, settings()), ['Project: Launch']);
});

test('when a task came from elsewhere, expect its source named', () => {
  const only = settings({ cardLabels: ['source'] });
  assert.deepEqual(texts(task({ source: 'inbox', origin: MAIL }), GOAL, only), ['from email']);
  assert.deepEqual(texts(task({ source: 'inbox', origin: MEETING }), GOAL, only), ['from meeting']);
  assert.deepEqual(texts(task({ source: 'claude' }), GOAL, only), ['from Claude']);
  assert.deepEqual(texts(task(), GOAL, only), []);
});

test('when colors are chosen, expect them, and otherwise the kind sets the color', () => {
  const color = (bucket) => V.cardLabels(FULL, bucket, settings({ cardLabels: ['bucket'] }))[0].color;
  assert.equal(color(GOAL), 'goal');
  assert.equal(color({ ...GOAL, kind: 'project' }), 'project');
  assert.equal(color({ ...GOAL, color: 'red' }), 'red');
});

test('when a due date is the first of a month, expect that same day', () => {
  assert.deepEqual(texts(task({ due: '2027-03-01' }), GOAL, settings({ cardLabels: ['due'] })), ['due Mar 1']);
});

const DONE = { id: 9, name: 'Done', category: 'done', limit: null };
const NEXT = { id: 1, name: 'Next', category: 'next', limit: null };
const DOING = { id: 2, name: 'Doing', category: 'doing', limit: null };

test('when a done card passes its days, expect it shelved the day after', () => {
  const done = task({ doneAt: '2027-01-10T18:00:00+00:00' });
  assert.equal(V.isShelved(done, DONE, 7, '2027-01-17'), false);
  assert.equal(V.isShelved(done, DONE, 7, '2027-01-18'), true);
  assert.equal(V.isShelved(done, DONE, 0, '2027-01-10'), false);
  assert.equal(V.isShelved(done, DONE, 0, '2027-01-11'), true);
  assert.equal(V.isShelved(done, NEXT, 0, '2027-02-11'), false);
});

test('when done late in the evening or across a clock change, expect local calendar days', () => {
  // 04:00 UTC on the 11th is still the evening of the 10th in Denver
  assert.equal(V.isShelved(task({ doneAt: '2027-01-11T04:00:00+00:00' }), DONE, 0, '2027-01-11'), true);
  const beforeChange = task({ doneAt: '2027-03-13T19:00:00+00:00' }); // clocks change on March 14
  assert.equal(V.isShelved(beforeChange, DONE, 1, '2027-03-14'), false);
  assert.equal(V.isShelved(beforeChange, DONE, 1, '2027-03-15'), true);
});

test('when text is searched, expect every text field and every word to count', () => {
  const found = (text) => V.matches({ ...FULL, title: 'Fix menu', notes: 'Ask Sam' }, GOAL, { ...NO_FILTER, text });
  for (const text of ['MENU', 'sam', 'legal', 'demo-1', 'nav', 'hub', 'menu  sam', '', '  ']) {
    assert.equal(found(text), true, text);
  }
  assert.equal(found('menu bob'), false);
});

test('when a menu filter is chosen, expect only exact matches', () => {
  const found = (changes) => V.matches(FULL, GOAL, { ...NO_FILTER, ...changes });
  assert.deepEqual([found({ bucketId: 'b1' }), found({ bucketId: 'b2' })], [true, false]);
  assert.deepEqual([found({ epic: 'Hub' }), found({ epic: 'Hu' })], [true, false]);
});

const BOARD = {
  columns: [NEXT, DOING, DONE], buckets: [GOAL], settings: settings(),
  tasks: [
    task({ id: 7, title: 'Red one' }), task({ id: 5, title: 'Blue' }), task({ id: 6, title: 'Red two' }),
    task({ id: 4, title: 'Red archived', archived: true }),
    task({ id: 3, columnId: 9, title: 'Red old', doneAt: '2026-12-01T18:00:00+00:00' }),
    task({ id: 2, columnId: 9, title: 'Fresh', doneAt: '2027-01-10T18:00:00+00:00' })
  ]
};
const ids = (cards) => cards.map((card) => card.task.id);

test('when tasks are archived or shelved, expect them left out and the order kept', () => {
  assert.deepEqual(V.columnsWithCards(BOARD, NO_FILTER, '2027-01-11').map((c) => [c.column.name, ids(c.cards), c.total]),
    [['Next', [7, 5, 6], 3], ['Doing', [], 0], ['Done', [2], 1]]);
  assert.deepEqual(V.archivedMatches(BOARD, NO_FILTER, '2027-01-11'), []);
});

test('when text is searched, expect fewer cards, the same totals and archived matches', () => {
  const red = { ...NO_FILTER, text: 'red' };
  assert.deepEqual(V.columnsWithCards(BOARD, red, '2027-01-11').map((c) => [ids(c.cards), c.total]),
    [[[7, 6], 3], [[], 0], [[], 1]]);
  assert.deepEqual(ids(V.archivedMatches(BOARD, red, '2027-01-11')), [4, 3]);
});

const LAID_OUT = [
  { column: NEXT, cards: [7, 5, 6].map((id) => ({ task: { id } })) },
  { column: DOING, cards: [] },
  { column: DONE, cards: [2].map((id) => ({ task: { id } })) }
];

test('when arrows are pressed, expect the nearest card in that direction', () => {
  const go = (id, key) => V.neighbor(LAID_OUT, id, key);
  assert.deepEqual([go(7, 'ArrowUp'), go(7, 'ArrowDown'), go(6, 'ArrowDown')], [null, 5, null]);
  assert.deepEqual([go(6, 'ArrowRight'), go(2, 'ArrowLeft'), go(7, 'ArrowLeft')], [2, 7, null]);
});

test('when Shift and arrows are pressed, expect where the card goes, or nothing at an edge', () => {
  const go = (id, key) => V.keyMove(LAID_OUT, id, key);
  assert.deepEqual(go(5, 'ArrowUp'), { columnId: 1, beforeId: 7 });
  assert.deepEqual(go(7, 'ArrowDown'), { columnId: 1, beforeId: 6 });
  assert.deepEqual(go(5, 'ArrowDown'), { columnId: 1, beforeId: null });
  assert.deepEqual(go(7, 'ArrowRight'), { columnId: 2, beforeId: null });
  assert.deepEqual([go(7, 'ArrowUp'), go(6, 'ArrowDown'), go(7, 'ArrowLeft'), go(2, 'ArrowRight')],
    [null, null, null, null]);
});

test('when single keys are pressed, expect shortcuts only outside fields and alone', () => {
  const press = (key, changes) => ({ key, target: { tagName: 'BODY' }, ...changes });
  assert.deepEqual(['n', '/', '?', 'x'].map((key) => V.shortcutFor(press(key), true)), ['add', 'filter', 'help', null]);
  for (const changes of [{ metaKey: true }, { ctrlKey: true }, { altKey: true }, { isComposing: true },
    { target: { tagName: 'INPUT' } }, { target: { tagName: 'TEXTAREA' } }, { target: { tagName: 'SELECT' } }]) {
    assert.equal(V.shortcutFor(press('n', changes), true), null, JSON.stringify(changes));
  }
  assert.equal(V.shortcutFor(press('n'), false), null);
});

test('when a field is being typed in, expect only the others refreshed', () => {
  assert.deepEqual(V.fieldsToRefresh(
    { title: 'A', notes: 'x', due: '' }, { title: 'B', notes: 'y', due: '' }, ['notes']), ['title']);
});

const FROM_JIRA = {
  title: 'Order seeds', due: '2027-01-19', waitingOn: null, storyTitle: 'Plan', epicTitle: null, status: 'new', state: 'open'
};

test('when a ticket left the owner, expect a label whatever the settings', () => {
  const labels = (state) => V.cardLabels(task({ source: 'jira', fromJira: { ...FROM_JIRA, state } }), GOAL,
    settings({ cardLabels: [] })).map((label) => label.text);
  assert.deepEqual([labels('open'), labels('closed')], [[], []]);
  assert.deepEqual(labels('reassigned'), ['no longer assigned to you']);
  assert.deepEqual(labels('missing'), ['not found in Jira']);
});

test('when a card has a Jira key, expect a link only with a site and a real key', () => {
  assert.equal(V.jiraLink('https://jira.example', 'DEMO-12'), 'https://jira.example/browse/DEMO-12');
  for (const [site, key] of [[null, 'DEMO-12'], ['https://jira.example', null], ['https://jira.example', '../x']]) {
    assert.equal(V.jiraLink(site, key), null);
  }
});

test('when Jira has a value for a field, expect it in words', () => {
  const says = (name, changes) => V.jiraValue({ ...FROM_JIRA, ...changes }, name);
  assert.deepEqual([says('title'), says('due'), says('waitingOn'), says('epicTitle')],
    ['Order seeds', 'Jan 19', 'nothing', 'nothing']);
  assert.deepEqual([says('column'), says('column', { status: 'indeterminate' }), says('column', { waitingOn: 'Sam' }),
    says('column', { waitingOn: 'Sam', state: 'closed' })], ['to do', 'in progress', 'waiting', 'done']);
});

test('when the token is old, expect a reload message', () => {
  assert.equal(V.saveErrorText(403), 'Not saved. Reload the page and try again.');
});

test('when the server is down, expect the message to say so', () => {
  assert.equal(V.saveErrorText(0), "Not saved. Foresight isn't running.");
});

test('when the server is slow to answer, expect no claim that it was not saved', () => {
  assert.equal(V.saveErrorText('timeout'),
    "Foresight didn't answer in time. Check the board before trying again.");
});

test('when the server gives a reason, expect it in the message', () => {
  assert.equal(V.saveErrorText(400, 'Enter a title.'), 'Not saved. Enter a title.');
});

test('when a card has a source, expect a link only to a safe address', () => {
  assert.equal(V.sourceLink(task({ origin: MAIL }), null), 'https://mail.example/1');
  assert.equal(V.sourceLink(task({ jiraKey: 'DEMO-1' }), 'https://jira.example'), 'https://jira.example/browse/DEMO-1');
  assert.equal(V.sourceLink(task({ origin: { ...MAIL, url: 'javascript:alert(1)' } }), null), null);
  assert.equal(V.sourceLink(task({ origin: { ...MAIL, url: null } }), null), null);
  assert.equal(V.sourceLink(task(), 'https://jira.example'), null);
});

test('when a card was found, expect its source described', () => {
  assert.equal(V.originText(MAIL), 'Found in an email from A Teammate, Jan 19.');
  assert.equal(V.originText({ ...MAIL, name: 'You' }), 'Found in an email you sent, Jan 19.');
  assert.equal(V.originText(MEETING), 'Found in the meeting "Garden planning", Jan 19.');
});

test('when searching for a sender, expect the cards found in their email', () => {
  assert.equal(V.matches(task({ origin: MAIL }), GOAL, { ...NO_FILTER, text: 'teammate' }), true);
  assert.equal(V.matches(task(), GOAL, { ...NO_FILTER, text: 'teammate' }), false);
});
