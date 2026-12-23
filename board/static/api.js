// Loads the board and saves the owner's changes, and says so when either fails.
import { button, byId, element, pressEnded } from './dom.js';
import { localDay, saveErrorText } from './view.js';

const POLL_MS = 3000;
const REQUEST_TIMEOUT_MS = 5000;
let token = document.querySelector('meta[name="foresight-token"]').content;

let showBoard = null;
let latestLoad = 0;
let drawnVersion = null;
let drawnDemo = null;
let warnings = [];
const saveErrors = new Map(); // what failed -> message, so one save can't hide another's failure

function showMessages(messages) {
  const box = byId('messages');
  if (box.textContent === messages.join('')) return; // don't make a screen reader repeat itself
  box.replaceChildren(...messages.map((message) => element('p', '', message)));
}

function showSaveErrors() {
  byId('save-error').replaceChildren(
    ...[...saveErrors].map(([id, message]) => {
      const line = element('p', '', message + ' ');
      line.append(button('Dismiss', () => clearFailure(id)));
      return line;
    }));
}

/** Show a failure at the top of the page until the owner dismisses it or the same action works. */
export function showFailure(id, message) {
  saveErrors.set(id, message);
  showSaveErrors();
}

export function clearFailure(id) {
  if (saveErrors.delete(id)) showSaveErrors();
}

export async function load() {
  const thisLoad = ++latestLoad;
  try {
    const response = await fetch('/api/board', { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) });
    if (!response.ok) throw new Error('The board request returned ' + response.status);
    const board = await response.json();
    await pressEnded();
    if (thisLoad !== latestLoad) return; // a newer load is on its way
    // Drawing another board here would let text typed for this one be saved into it.
    if (drawnDemo !== null && board.demo !== drawnDemo) {
      showMessages(['A different board is open here now. Reload the page to see it.']);
      return;
    }
    // The day is part of it, because old Done cards leave the board at midnight.
    const version = JSON.stringify([board.start, board.rev, board.demo, board.warnings, localDay(Date.now())]);
    if (version !== drawnVersion) {
      showBoard(board);
      drawnVersion = version;
      drawnDemo = board.demo;
    }
    warnings = board.warnings;
    showMessages(warnings);
  } catch (error) {
    if (thisLoad !== latestLoad) return;
    console.warn(error);
    showMessages([...warnings, "Can't reach Foresight. This may be out of date."]);
  }
}

/** Load the board now and every few seconds, calling `onBoard` whenever it has changed. */
export function startPolling(onBoard) {
  showBoard = onBoard;
  // Browsers slow the timers of hidden tabs, so catch up the moment the owner comes back.
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
  poll();
}

async function poll() {
  await load();
  setTimeout(poll, POLL_MS);
}

function post(path, change) {
  return fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Foresight-Token': token },
    body: JSON.stringify(change),
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
  });
}

/** Get the token of a server that has restarted. Returns false if it now serves a different board. */
async function renewToken() {
  const get = async (path) => fetch(path, { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) });
  if ((await (await get('/api/board')).json()).demo !== drawnDemo) return false;
  const page = new DOMParser().parseFromString(await (await get('/')).text(), 'text/html');
  token = page.querySelector('meta[name="foresight-token"]').content;
  return true;
}

/** Send one change. Returns { saved, message, answer }, where the message says why it wasn't saved. */
export async function send(path, change) {
  let status = 0;
  let answer = {};
  try {
    let response = await post(path, change);
    // Refused means nothing was saved, so trying again can't save it twice.
    if (response.status === 403 && await renewToken()) response = await post(path, change);
    status = response.status;
    answer = await response.json();
  } catch (error) {
    console.warn(error);
    if (error.name === 'TimeoutError') status = 'timeout';
  }
  const saved = status >= 200 && status < 300;
  return { saved, answer, message: saved ? '' : saveErrorText(status, answer.error) };
}

/** Send one change, showing a failure at the top of the page until the same `action` succeeds. */
export async function save(action, path, change) {
  const { saved, message } = await send(path, change);
  if (saved) clearFailure(action.id);
  else showFailure(action.id, action.name + ': ' + message);
  return saved;
}
