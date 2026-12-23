// Starts the page: keeps the board up to date, and runs the header, filter and add form.
import { load, save, startPolling } from './api.js';
import { drawBoard } from './board.js';
import { bucketOptions, columnOptions, openNewBucket } from './details.js';
import { button, byId, element, fillSelect } from './dom.js';
import { refreshPanel } from './panel.js';
import { applyLook, openHelp, openSettings } from './settings.js';
import { statusLine } from './refresh.js';
import { drawTray } from './tray.js';
import { isFiltering, NO_FILTER, shortcutFor } from './view.js';

const STATUS_MS = 30000; // a refresh can become late while nothing else changes
const FILTER_KEY = 'foresight-filter';
const FILTER_INPUTS = { text: 'filter-text', bucketId: 'filter-bucket', epic: 'filter-epic' };

let board = null;
let defaultsUsed = null;
// Kept for this browser tab only, so a new tab never opens with cards hidden.
let filter = savedFilter();

function savedFilter() {
  const saved = JSON.parse(sessionStorage.getItem(FILTER_KEY) || '{}');
  // Only the choices this page has, in case an earlier version saved others.
  return Object.fromEntries(Object.keys(NO_FILTER).map((name) => [name, saved[name] ?? NO_FILTER[name]]));
}

function drawStatus() {
  const { text, problem } = statusLine(board, new Date());
  byId('status').textContent = text;
  // Only when it changes, so a screen reader doesn't repeat it.
  if (byId('refresh-problem').textContent !== problem) byId('refresh-problem').textContent = problem;
}

function drawNotices() {
  byId('notices').replaceChildren(...board.notices.map((notice) => {
    const line = element('p', '', notice.text + ' ');
    line.append(button('Dismiss', async () => {
      await save({ id: 'dismiss', name: 'Dismissing a message' }, '/api/notices/' + notice.id + '/dismiss', {});
      await load();
    }));
    return line;
  }));
}

function drawFilter() {
  const values = (list) => [...new Set(list)].sort((a, b) => a.localeCompare(b))
    .map((value) => ({ value, text: value }));
  const choices = {
    bucketId: ['Any goal or project', bucketOptions(board, filter.bucketId)],
    epic: ['Any epic', values(board.tasks.map((task) => task.epicTitle).concat(filter.epic).filter(Boolean))]
  };
  for (const [name, [any, options]] of Object.entries(choices)) {
    fillSelect(byId(FILTER_INPUTS[name]), [{ value: '', text: any }, ...options]);
    byId(FILTER_INPUTS[name]).value = filter[name];
  }
  if (byId('filter-text').value !== filter.text) byId('filter-text').value = filter.text;
  byId('filter-clear').hidden = !isFiltering(filter);
}

function setFilter(changes) {
  filter = { ...filter, ...changes };
  sessionStorage.setItem(FILTER_KEY, JSON.stringify(filter));
  drawFilter();
  drawBoard(board, filter);
}

function drawAddForm() {
  const buckets = bucketOptions(board);
  const inputs = { bucketId: byId('add-bucket'), columnId: byId('add-column') };
  fillSelect(inputs.bucketId, buckets);
  fillSelect(inputs.columnId, columnOptions(board));
  // Apply the defaults at the start and when they change, and otherwise leave the owner's choice alone.
  const defaults = JSON.stringify(board.settings.quickAdd);
  if (defaults !== defaultsUsed) {
    for (const [name, select] of Object.entries(inputs)) {
      const wanted = String(board.settings.quickAdd[name] ?? '');
      const found = [...select.options].findIndex((option) => option.value === wanted);
      select.selectedIndex = Math.max(found, 0);
    }
    defaultsUsed = defaults;
  }
  byId('add-form').hidden = buckets.length === 0;
  byId('no-buckets').hidden = buckets.length > 0;
}

byId('add-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const submit = event.target.querySelector('button');
  const input = byId('add-title');
  const title = input.value;
  submit.disabled = true;
  const saved = await save({ id: 'add', name: 'Adding a task' }, '/api/tasks', {
    title, bucketId: byId('add-bucket').value, columnId: Number(byId('add-column').value)
  });
  submit.disabled = false;
  if (saved && input.value === title) input.value = ''; // keep anything typed while it was saving
  input.focus();
  await load();
});

for (const [name, id] of Object.entries(FILTER_INPUTS)) {
  byId(id).addEventListener('input', () => setFilter({ [name]: byId(id).value }));
}
byId('filter-form').addEventListener('submit', (event) => event.preventDefault());
byId('filter-clear').addEventListener('click', () => {
  setFilter(NO_FILTER);
  byId('filter-text').focus();
});
byId('settings-button').addEventListener('click', openSettings);
byId('add-bucket-button').addEventListener('click', () => openNewBucket(() => byId('add-bucket-button')));

const SHORTCUT_ACTIONS = {
  add: () => byId('add-title').focus(), filter: () => byId('filter-text').focus(), help: openHelp
};
document.addEventListener('keydown', (event) => {
  const shortcut = board && shortcutFor(event, board.settings.singleKeys);
  if (!shortcut) return;
  event.preventDefault(); // so the letter isn't typed into the field that gets the focus
  SHORTCUT_ACTIONS[shortcut]();
});

startPolling((loaded) => {
  board = loaded;
  applyLook(board.settings.theme);
  drawStatus();
  drawNotices();
  drawTray(board);
  drawFilter();
  drawAddForm();
  drawBoard(board, filter);
  refreshPanel(board);
});
setInterval(() => { if (board) drawStatus(); }, STATUS_MS);
