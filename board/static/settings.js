// The settings panel, and applying the owner's look to the page.
import { send } from './api.js';
import * as Controls from './controls.js';
import { bucketOptions, columnOptions, focusOn } from './details.js';
import { byId, element } from './dom.js';
import { action, field, fold, openPanel } from './panel.js';
import { bucketText } from './view.js';

const named = (names) => names.map((name) => ({ value: name, text: name[0].toUpperCase() + name.slice(1) }));
const COLORS = named(['gray', 'blue', 'teal', 'green', 'yellow', 'orange', 'red', 'purple']);
const COLORS_OR_NONE = [{ value: '', text: 'Default' }, ...COLORS];
const CATEGORIES = [
  { value: 'next', text: 'Next up' }, { value: 'doing', text: 'In progress' }, { value: 'waiting', text: 'Waiting' },
  { value: 'done', text: 'Done' }, { value: 'other', text: 'Other' }
];
const CATEGORY_HINT = 'Tells Jira updates where to put cards.';
const LABEL_NAMES = {
  bucket: 'Goal or project', source: 'Jira key or source', story: 'Story', epic: 'Epic', waiting: 'Waiting on',
  due: 'Due date'
};
const LOOK = {
  mode: ['Light or dark', named(['system', 'light', 'dark'])],
  accent: ['Accent color', COLORS],
  font: ['Font', named(['system', 'serif', 'rounded', 'mono'])],
  density: ['Spacing', named(['compact', 'normal', 'roomy'])],
  corners: ['Corners', named(['square', 'rounded', 'round'])],
  cardWidth: ['Card width', named(['narrow', 'normal', 'wide'])]
};
const DEFAULT_LOOK = {
  mode: 'system', accent: 'blue', font: 'system', density: 'normal', corners: 'rounded', cardWidth: 'normal'
};
const KEYS = [
  ['n', 'New task'], ['/', 'Filter'], ['?', 'Show these keys'], ['Arrows', 'Go from card to card'],
  ['Shift and arrows', 'Move the card'], ['Enter', 'Open the card'], ['Esc', 'Close the panel']
];

const change = (changes) => send('/api/settings', { changes });
const setting = (name, label, control, more) => field(name, label, {
  control, value: (board) => String(board.settings[name]), save: (value) => change({ [name]: value }), ...more
});

export function applyLook(theme) {
  Object.assign(document.documentElement.dataset, theme);
}

function columnParts(board, column, index) {
  const path = '/api/columns/' + column.id;
  const prefix = 'column-' + column.id + '-';
  const now = (current) => current.columns.find(({ id }) => id === column.id) ?? column;
  const part = (name, label, control, more) => field(prefix + name, label, {
    control, value: (current) => String(now(current)[name] ?? ''),
    save: (value) => send(path, { changes: { [name]: value } }), ...more
  });
  const shift = (step) => (current) => send(path, {
    changes: { position: current.columns.findIndex(({ id }) => id === column.id) + step }
  });
  const holdsTasks = board.tasks.some((task) => task.columnId === column.id);
  const destination = Controls.menu(columnOptions(board).filter(({ value }) => value !== column.id), Number);
  const firstOther = destination.get();
  return fold('column-' + column.id, column.name,
    part('name', 'Name', Controls.textInput()),
    part('category', 'Holds', Controls.menu(CATEGORIES), { hint: CATEGORY_HINT }),
    part('color', 'Color', Controls.menu(COLORS_OR_NONE)),
    part('limit', 'Card limit (optional)', Controls.numberInput({ min: 1, max: 99, optional: true })),
    ...(index > 0 ? [action(prefix + 'up', () => 'Move left', shift(-1))] : []),
    ...(index < board.columns.length - 1 ? [action(prefix + 'down', () => 'Move right', shift(1))] : []),
    ...(holdsTasks ? [field(prefix + 'tasks', 'If deleted, move its tasks to', {
      control: destination, value: () => firstOther, passive: true
    })] : []),
    action(prefix + 'delete', () => 'Delete column', () => (
      send(path + '/delete', destination.get() && holdsTasks ? { moveTo: destination.read().value } : {}))));
}

function newColumnParts() {
  const name = field('new-column-name', 'Name', { control: Controls.textInput(), value: () => '' });
  const category = field('new-column-category', 'Holds', {
    control: Controls.menu(CATEGORIES), value: () => 'other', passive: true, hint: CATEGORY_HINT
  });
  return fold('Add a column', 'Add a column', name, category, action('add-column', () => 'Add column', async () => {
    const result = await send('/api/columns', { name: name.control.get(), category: category.control.get() });
    if (result.saved) {
      name.control.set('');
      name.unsaved = false;
      category.control.set('other');
    }
    return result;
  }));
}

function bucketParts(board) {
  return fold('Goals and projects', 'Goals and projects', ...board.buckets.map((bucket) => {
    const path = '/api/buckets/' + bucket.id;
    if (bucket.archived) {
      return action('restore-' + bucket.id, () => 'Restore ' + bucketText(bucket),
        () => send(path, { changes: { archived: false } }));
    }
    return field('bucket-' + bucket.id, bucketText(bucket), {
      control: Controls.menu(COLORS_OR_NONE),
      value: (now) => now.buckets.find(({ id }) => id === bucket.id).color ?? '',
      save: (color) => send(path, { changes: { color } })
    });
  }));
}

function defaultParts(board) {
  const first = { value: '', text: 'First one' };
  const part = (name, label, optionsOn, toValue) => field('quickAdd-' + name, label, {
    control: Controls.menu([first, ...optionsOn(board)], toValue),
    // An archived default is no longer offered, and new tasks fall back to the first one.
    value: (now) => String(optionsOn(now).find(({ value }) => value === now.settings.quickAdd[name])?.value ?? ''),
    save: (value) => change({ quickAdd: { [name]: value } })
  });
  return fold('New task defaults', 'New task defaults',
    part('bucketId', 'Goal or project', (now) => bucketOptions(now)),
    part('columnId', 'Column', columnOptions, Number));
}

function captureParts(board) {
  const part = (name, label, control, more) => field('capture-' + name, label, {
    control, value: (now) => String(now.settings.capture[name] ?? ''),
    save: (value) => change({ capture: { [name]: value } }), ...more
  });
  return fold('Email and meetings', 'Email and meetings',
    part('bucketId', 'When no goal fits, put tasks in',
      Controls.menu([{ value: '', text: 'Choose one' }, ...bucketOptions(board)])),
    part('email', 'Read my email', Controls.checkbox(), {
      snapBack: true, hint: 'Mail sent to you or by you. Not mail you are only copied on.'
    }),
    part('meetings', 'Read my meetings', Controls.checkbox(), {
      snapBack: true, hint: 'The AI summary, or the transcript if there is none.'
    }),
    part('skipWords', 'Skip meetings with these words in the title', Controls.textInput(), {
      hint: 'Separate them with commas.',
      value: (now) => now.settings.capture.skipWords.join(', '),
      save: (text) => change({ capture: { skipWords: text.split(',').map((word) => word.trim()).filter(Boolean) } })
    }));
}

function keyList() {
  const list = element('dl', 'keys');
  KEYS.forEach(([key, meaning]) => list.append(element('dt', '', key), element('dd', '', meaning)));
  return list;
}

export function openSettings() {
  return openPanel({
    title: () => 'Settings',
    shape: (board) => JSON.stringify([
      board.columns.map(({ id, name }) => [id, name, board.tasks.some((task) => task.columnId === id)]),
      board.buckets.map(({ id, title, kind, archived }) => [id, title, kind, archived])
    ]),
    parts: (board) => [
      fold('Columns', 'Columns', ...board.columns.map((column, index) => columnParts(board, column, index)),
        newColumnParts()),
      fold('Card labels', 'Card labels', setting('cardLabels', 'Show on cards, in this order',
        Controls.orderedChoices(LABEL_NAMES), { value: (now) => JSON.stringify(now.settings.cardLabels) })),
      bucketParts(board),
      fold('Look', 'Look',
        ...Object.entries(LOOK).map(([name, [label, options]]) => field('theme-' + name, label, {
          control: Controls.menu(options), value: (now) => now.settings.theme[name],
          save: (value) => change({ theme: { [name]: value } })
        })),
        action('reset-look', () => 'Reset look', () => change({ theme: DEFAULT_LOOK }))),
      fold('Done cards', 'Done cards', setting('doneDays', 'Days to keep them on the board',
        Controls.numberInput({ min: 0, max: 365 }), { hint: 'After that, search still finds them.' })),
      defaultParts(board),
      captureParts(board),
      fold('Keyboard', 'Keyboard', setting('singleKeys', 'Use the single keys n, / and ?', Controls.checkbox()), keyList())
    ]
  }, () => byId('settings-button'));
}

export function openHelp() {
  const from = document.activeElement;
  const returnTo = from.dataset.focus ? focusOn(from.dataset.focus) : () => from;
  return openPanel({ title: () => 'Keys', parts: () => [keyList()] }, returnTo);
}
