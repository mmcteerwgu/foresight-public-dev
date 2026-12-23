// The side panel. Its fields save themselves, keep unsaved text, and stay current while open.
import { load } from './api.js';
import { button, byId, element } from './dom.js';
import { fieldsToRefresh } from './view.js';

const panel = byId('panel');
let board = null;
let open = null; // { spec, fields, live, shape, returnTo }

// ---- parts a panel is built from ----

let nextId = 0;

/**
 * One labeled input.
 *   control      from controls.js
 *   value(board) what the server has, as text
 *   save(value, board)  sends it and returns { saved, message }; leave it out for a form with its own button
 *   snapBack     true for a switch, which must go back to what the server has when it is refused
 *   passive      true for a choice that a button uses, so leaving it changed loses nothing
 */
export function field(name, label, { control, value, save, hint, passive = false, snapBack = false }) {
  const node = element(control.many ? 'fieldset' : 'div', 'field');
  node.dataset.name = name;
  const input = control.node;
  const caption = element(control.many ? 'legend' : 'label', '', label);
  if (!control.many) {
    input.id = 'field-' + (++nextId);
    caption.htmlFor = input.id;
  }
  const errorLine = element('p', 'field-error');
  errorLine.setAttribute('role', 'alert');
  node.append(caption, input);
  if (hint) {
    const hintLine = element('p', 'hint', hint);
    hintLine.id = 'hint-' + (++nextId);
    (control.many ? node : input).setAttribute('aria-describedby', hintLine.id);
    node.append(hintLine);
  }
  node.append(errorLine);

  let changed = false;
  let savedOver = null; // the board that was showing when this field was last saved
  // A half-typed date or number sends no input event and reads as empty, so the browser has to be asked.
  const isHalfTyped = () => [...node.querySelectorAll('input')].some((one) => one.validity.badInput);
  const made = {
    name, node, control, value, passive, saves: Boolean(save), commit,
    get unsaved() { return changed || (!passive && isHalfTyped()); },
    set unsaved(isUnsaved) { changed = isUnsaved; },
    /** Whether the board still has the value from before the last save, which must not replace the new one. */
    get isAhead() { return savedOver !== null && savedOver === board; }
  };
  let saving = Promise.resolve();

  function showError(message, canRetry) {
    errorLine.replaceChildren(message);
    if (canRetry) errorLine.append(' ', button('Retry', () => commit(), 'retry'));
  }

  /** Save the field if it has something unsaved. Returns whether nothing is left unsaved. */
  function commit({ showProblems = true } = {}) {
    // One at a time, so an older save can never land after a newer one.
    saving = saving.then(async () => {
      if (!made.unsaved || !save) return;
      const { value: given, problem } = control.read();
      if (problem) {
        if (showProblems) showError(problem, false);
        return;
      }
      const sent = control.get();
      const { saved, message } = await save(given, board);
      if (!saved) {
        if (snapBack) {
          control.set(value(board));
          made.unsaved = false;
        }
        showError(message, !snapBack);
        return;
      }
      showError('', false);
      node.dataset.saved = 'true';
      savedOver = board;
      made.unsaved = control.get() !== sent; // something more was typed while it was saving
      if (!open?.fields.some((one) => one.unsaved)) byId('panel-question').hidden = true;
      await load();
    });
    return saving.then(() => !made.unsaved);
  }

  node.addEventListener('input', () => { made.unsaved = !passive; delete node.dataset.saved; });
  if (save) node.addEventListener('change', () => commit({ showProblems: false }));
  node.addEventListener('focusout', (event) => {
    if (node.contains(event.relatedTarget)) return;
    if (made.unsaved) commit();
    else {
      showError('', false);
      refreshFields(); // it was left alone while it had the focus
    }
  });
  return made;
}

/**
 * A button in the panel. `run(board)` returns { saved, message }. The rest keep it current:
 *   text(board)   its wording
 *   when(board)   whether to show it; always, if left out
 *   about(board)  a line above it
 *   label         a fuller name for screen readers
 */
export function action(name, text, run, { when = () => true, about, label } = {}) {
  const node = element('div', 'action');
  const errorLine = element('p', 'field-error');
  errorLine.setAttribute('role', 'alert');
  // Not `disabled`, which would drop the focus.
  const setRunning = (running) => trigger.setAttribute('aria-disabled', running);
  const trigger = button('', async () => {
    if (trigger.ariaDisabled === 'true') return;
    setRunning(true);
    const { saved, message } = await run(board);
    setRunning(false);
    errorLine.textContent = saved ? '' : message;
    if (saved) await load();
  });
  trigger.dataset.action = name;
  if (label) trigger.setAttribute('aria-label', label);
  const aboutLine = element('p', 'hint');
  node.append(...(about ? [aboutLine] : []), trigger, errorLine);
  return {
    node, trigger,
    update() {
      node.hidden = !when(board);
      trigger.textContent = text(board);
      if (about && !node.hidden) aboutLine.textContent = about(board);
    }
  };
}

/** Focus a button by name. If it has gone or is hidden, focus the field before it, or the panel's title. */
function focusAction(name) {
  const trigger = panel.querySelector('[data-action="' + CSS.escape(name) + '"]');
  const part = trigger?.closest('.action');
  const target = part?.hidden ? part.previousElementSibling?.querySelector('input, select, textarea') : trigger;
  (target ?? byId('panel-title')).focus();
}

const unfolded = new Set(); // which folds the owner has open, so a rebuild doesn't close them

/** A titled group that folds. `key` names it across rebuilds. */
export function fold(key, title, ...parts) {
  const node = element('details');
  node.open = unfolded.has(key);
  node.addEventListener('toggle', () => (node.open ? unfolded.add(key) : unfolded.delete(key)));
  node.append(element('summary', '', title));
  return { node, holds: parts };
}

// ---- the panel itself ----

function place(parts, parent) {
  for (const part of parts) {
    if (part.control) open.fields.push(part);
    if (part.update) open.live.push(part);
    if (part.holds) place(part.holds, part.node);
    parent.append(part.node ?? part);
  }
}

function build() {
  const choices = (open.fields ?? []).filter((made) => made.passive).map((made) => [made.name, made.control.get()]);
  open.fields = [];
  open.live = [];
  open.shape = open.spec.shape?.(board);
  byId('panel-body').replaceChildren();
  place(open.spec.parts(board), byId('panel-body'));
  open.fields.forEach((made) => made.control.set(made.value(board)));
  // Keep choices made for a button. A menu goes blank if its choice is gone, so the owner has to choose again.
  for (const [name, choice] of choices) open.fields.find((made) => made.name === name)?.control.set(choice);
}

function refreshFields() {
  if (!open) return;
  const byName = (pick) => Object.fromEntries(open.fields.map((made) => [made.name, pick(made)]));
  const busy = open.fields
    .filter((made) => made.unsaved || made.isAhead || !made.saves || made.node.contains(document.activeElement))
    .map((made) => made.name);
  const incoming = byName((made) => made.value(board));
  fieldsToRefresh(byName((made) => made.control.get()), incoming, busy).forEach((name) => {
    open.fields.find((made) => made.name === name).control.set(incoming[name]);
  });
}

/** Where the focus is, in a way that still works after the panel is rebuilt. */
function focusKeeper() {
  const node = document.activeElement;
  if (!byId('panel-body').contains(node)) return () => {};
  const name = node.closest('[data-name]')?.dataset.name ?? '';
  const action = node.dataset.action;
  if (action) return () => focusAction(action);
  return () => {
    const again = panel.querySelector('[data-name="' + CSS.escape(name) + '"] :is(input, select, textarea, button)');
    (again ?? byId('panel-title')).focus();
  };
}

/** Bring the open panel up to date with the board. */
export function refreshPanel(newBoard) {
  board = newBoard;
  if (!open) return;
  const restoreFocus = focusKeeper();
  // A rebuild would lose unsaved text, so it waits until there is none.
  const rebuilds = open.spec.shape?.(board) !== open.shape && !open.fields.some((made) => made.unsaved);
  if (rebuilds) build();
  byId('panel-title').textContent = open.spec.title(board);
  open.live.forEach((part) => part.update());
  refreshFields(); // before the focus moves, because a field with the focus is left alone
  if (rebuilds || document.activeElement.closest('[hidden]')) restoreFocus();
}

/**
 * Open the panel, closing what was there first. Does nothing if unsaved text keeps that open.
 *   title(board), parts(board)
 *   shape(board)  text that changes when the parts need rebuilding, such as when a column is added
 */
export async function openPanel(spec, returnTo) {
  if (open && !await closePanel()) return;
  open = { spec, returnTo };
  build();
  byId('panel-question').hidden = true;
  panel.show();
  refreshPanel(board);
  byId('panel-title').focus();
}

function finishClosing() {
  const { returnTo } = open;
  open = null;
  panel.close();
  byId('panel-body').replaceChildren();
  returnTo?.()?.focus();
}

/** Save what can be saved, then close. Returns whether it closed. */
export async function closePanel() {
  const closing = open;
  await Promise.all(open.fields.map((made) => made.commit()));
  if (open !== closing) return !open;
  if (open.fields.some((made) => made.unsaved)) {
    byId('panel-question').hidden = false;
    byId('keep-editing').focus();
    return false;
  }
  finishClosing();
  return true;
}

byId('panel-close').addEventListener('click', () => closePanel());
byId('discard').addEventListener('click', finishClosing);
byId('keep-editing').addEventListener('click', () => {
  byId('panel-question').hidden = true;
  (open.fields.find((made) => made.unsaved)?.node.querySelector('input, select, textarea')
    ?? byId('panel-title')).focus();
});
document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || event.isComposing || !open) return;
  event.preventDefault();
  if (byId('panel-question').hidden) closePanel();
  else byId('keep-editing').click();
});
window.addEventListener('beforeunload', (event) => {
  if (open?.fields.some((made) => made.unsaved)) event.preventDefault();
});
