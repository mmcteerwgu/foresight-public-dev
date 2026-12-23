// The inputs used in the panel. Each one has:
//   node         what goes on the page
//   get(), set() its contents as text, to compare with what the server has
//   read()       { value } to save, or { problem } when it isn't finished
//   many         true when it is a group of inputs that needs a group label
import { button, element, fillSelect } from './dom.js';

const EARLIEST_YEAR = 1900; // typing 2027 passes through the years 2, 20 and 202

function simple(node, read) {
  return { node, get: () => node.value, set: (text) => { node.value = text; }, read };
}

export function textInput() {
  const node = element('input');
  node.autocomplete = 'off';
  return simple(node, () => ({ value: node.value }));
}

export function textArea() {
  const node = element('textarea');
  node.rows = 4;
  return simple(node, () => ({ value: node.value }));
}

export function dateInput() {
  const node = element('input');
  node.type = 'date';
  return simple(node, () => {
    const unfinished = node.validity.badInput || (node.value && Number(node.value.slice(0, 4)) < EARLIEST_YEAR);
    return unfinished ? { problem: 'Enter a real date.' } : { value: node.value || null };
  });
}

/** A whole number. With `optional`, empty means none. */
export function numberInput({ min, max, optional = false }) {
  const node = element('input');
  Object.assign(node, { type: 'number', min, max, step: 1 });
  return simple(node, () => {
    if (optional && node.value === '' && !node.validity.badInput) return { value: null };
    return node.value !== '' && node.validity.valid
      ? { value: Number(node.value) } : { problem: 'Enter a whole number from ' + min + ' to ' + max + '.' };
  });
}

/** `options` are { value, text }. `toValue` turns the chosen text back into what the server expects. */
export function menu(options, toValue = String) {
  const node = element('select');
  fillSelect(node, options);
  return simple(node, () => ({ value: node.value === '' ? null : toValue(node.value) }));
}

export function checkbox() {
  const node = element('input');
  node.type = 'checkbox';
  return {
    node, get: () => String(node.checked), set: (text) => { node.checked = text === 'true'; },
    read: () => ({ value: node.checked })
  };
}

/** Tell the panel that a group changed through a button rather than an input. */
function announceChange(node) {
  node.dispatchEvent(new Event('input', { bubbles: true }));
  node.dispatchEvent(new Event('change', { bubbles: true }));
}

/** A list to put in order, with a checkbox to leave each item out. `names` maps value -> text. */
export function orderedChoices(names) {
  const node = element('div', 'ordered');
  const chosen = () => [...node.querySelectorAll('input:checked')].map((box) => box.value);

  function move(row, step) {
    const other = step < 0 ? row.previousElementSibling : row.nextElementSibling;
    if (!other) return;
    if (step < 0) other.before(row);
    else other.after(row);
    announceChange(node);
  }

  function row(value, checked) {
    const line = element('div', 'row');
    const label = element('label', 'check');
    const box = element('input');
    Object.assign(box, { type: 'checkbox', value, checked });
    label.append(box, ' ' + names[value]);
    const up = button('Up', () => { move(line, -1); up.focus(); });
    const down = button('Down', () => { move(line, 1); down.focus(); });
    up.setAttribute('aria-label', 'Move ' + names[value] + ' up');
    down.setAttribute('aria-label', 'Move ' + names[value] + ' down');
    line.append(label, up, down);
    return line;
  }

  return {
    node, many: true,
    get: () => JSON.stringify(chosen()),
    set(text) {
      const shown = JSON.parse(text);
      const hidden = Object.keys(names).filter((value) => !shown.includes(value));
      node.replaceChildren(...shown.map((value) => row(value, true)), ...hidden.map((value) => row(value, false)));
    },
    read: () => ({ value: chosen() })
  };
}

export function milestoneList() {
  const node = element('div', 'milestones');
  const rows = element('div');

  function row({ date, label, done }) {
    const line = element('div', 'row milestone');
    const box = element('input', 'milestone-done');
    Object.assign(box, { type: 'checkbox', checked: done });
    box.setAttribute('aria-label', 'Milestone done');
    const name = element('input', 'milestone-label');
    name.value = label;
    name.setAttribute('aria-label', 'Milestone');
    const day = dateInput();
    day.node.classList.add('milestone-date');
    day.set(date || '');
    day.node.setAttribute('aria-label', 'Milestone date');
    line.day = day;
    const remove = button('Remove', () => { line.remove(); add.focus(); announceChange(node); });
    remove.setAttribute('aria-label', 'Remove milestone ' + label);
    line.append(box, name, day.node, remove);
    return line;
  }

  const add = button('Add milestone', () => {
    const line = row({ date: null, label: '', done: false });
    rows.append(line);
    line.querySelector('.milestone-label').focus();
  });
  add.dataset.action = 'add-milestone';
  node.append(rows, add);

  const contents = () => [...rows.children].map((line) => ({
    date: line.day.read(),
    label: line.querySelector('.milestone-label').value.trim(),
    done: line.querySelector('.milestone-done').checked
  }));
  return {
    node, many: true,
    get: () => JSON.stringify(contents().map((milestone) => ({ ...milestone, date: milestone.date.value ?? null }))),
    set: (text) => rows.replaceChildren(...JSON.parse(text).map(row)),
    read() {
      const all = contents();
      const badDate = all.find((milestone) => milestone.date.problem);
      if (badDate) return badDate.date;
      if (all.some((milestone) => !milestone.label)) return { problem: 'Name the milestone.' };
      return { value: all.map((milestone) => ({ ...milestone, date: milestone.date.value })) };
    }
  };
}
