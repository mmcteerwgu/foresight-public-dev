// Drives a real Chrome over its DevTools protocol, against a real server with demo data
// in a temporary folder. Needs nothing installed beyond Node and Chrome.
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const SERVER = path.join(import.meta.dirname, '..', 'server.py');
const PRESS_MS = 80; // how long a person holds the mouse button down
// The server looks in inbox/ every 3 seconds and the page asks for changes every 3, so up to 6 is normal.
// The rest is room for a busy CI machine. A wait ends as soon as its condition is true.
const WAIT_MS = Number(process.env.WAIT_MS || 20000);
const MODIFIERS = { Alt: 1, Control: 2, Meta: 4, Shift: 8 };
const KEY_CODES = {
  Enter: 13, Escape: 27, Tab: 9, Backspace: 8, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40
};

export const chromeFound = existsSync(CHROME);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Start a program and wait until its output matches `ready`. */
function start(command, args, ready) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let output = '';
    const read = (chunk) => {
      output += chunk;
      const match = output.match(ready);
      if (match) resolve({ child, match });
    };
    child.stdout.on('data', read);
    child.stderr.on('data', read);
    child.on('error', reject);
    child.on('exit', () => reject(new Error(command + ' stopped early:\n' + output)));
  });
}

function stop(child, signal) {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return new Promise((resolve) => { child.on('exit', resolve); child.kill(signal); });
}

let chrome = null;

async function connectToChrome() {
  const profile = mkdtempSync(path.join(tmpdir(), 'foresight-chrome-'));
  const { child, match } = await start(CHROME, ['--headless=new', '--remote-debugging-port=0',
    '--user-data-dir=' + profile, '--no-first-run', '--window-size=1280,900', 'about:blank'],
  /DevTools listening on (ws:\S+)/);
  const socket = new WebSocket(match[1]);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });

  let lastId = 0;
  const waiting = new Map();
  const listeners = new Set();
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    if (!message.id) { listeners.forEach((listener) => listener(message)); return; }
    const { resolve, reject } = waiting.get(message.id);
    waiting.delete(message.id);
    if (message.error) reject(new Error(message.error.message));
    else resolve(message.result);
  };
  return {
    listeners,
    send(method, params = {}, sessionId) {
      const id = ++lastId;
      socket.send(JSON.stringify({ id, method, params, sessionId }));
      return new Promise((resolve, reject) => waiting.set(id, { resolve, reject }));
    },
    async close() {
      socket.close();
      await stop(child, 'SIGTERM');
      rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
    }
  };
}

/** Close the shared Chrome. Call once, after the last test. */
export async function closeChrome() {
  if (chrome) await (await chrome).close();
  chrome = null;
}

async function openPage(url) {
  chrome ??= connectToChrome();
  const { send, listeners } = await chrome;
  // Each page gets its own context, so tests never share storage.
  const { browserContextId } = await send('Target.createBrowserContext');
  const { targetId } = await send('Target.createTarget', { url: 'about:blank', browserContextId });
  const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
  const command = (method, params) => send(method, params, sessionId);

  const errors = [];
  let onDrag = null;
  const listener = ({ method, params, sessionId: from }) => {
    if (from !== sessionId) return;
    if (method === 'Runtime.exceptionThrown') {
      errors.push(params.exceptionDetails.exception?.description || params.exceptionDetails.text);
    } else if (method === 'Log.entryAdded' && params.entry.level === 'error') {
      errors.push(params.entry.text);
    } else if (method === 'Runtime.consoleAPICalled' && params.type === 'error') {
      errors.push(params.args.map((arg) => arg.value ?? arg.description).join(' '));
    } else if (method === 'Page.javascriptDialogOpening') {
      command('Page.handleJavaScriptDialog', { accept: true });
    } else if (method === 'Input.dragIntercepted') onDrag?.(params.data);
  };
  listeners.add(listener);
  for (const domain of ['Page', 'Runtime', 'Log']) await command(domain + '.enable');

  const page = {
    errors,
    async evaluate(fn, ...args) {
      const { result, exceptionDetails } = await command('Runtime.evaluate', {
        expression: '(' + fn + ')(...' + JSON.stringify(args) + ')',
        awaitPromise: true, returnByValue: true, userGesture: true
      });
      if (exceptionDetails) {
        throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
      }
      return result.value;
    },
    async waitFor(fn, ...args) {
      const deadline = Date.now() + WAIT_MS;
      while (Date.now() < deadline) {
        // A reload destroys the page's context partway through; just look again.
        const found = await page.evaluate(fn, ...args).catch(() => false);
        if (found) return found;
        await sleep(30);
      }
      throw new Error('Never became true: ' + fn + ' ' + JSON.stringify(args)
        + '\nThe page said: ' + await page.evaluate(() => document.body.innerText));
    },
    /** Look for changes now, as the page does when its tab comes back into view. */
    comeBack: () => page.evaluate(() => { document.dispatchEvent(new Event('visibilitychange')); }),
    async press(key, ...modifiers) {
      const plain = modifiers.every((name) => name === 'Shift');
      const text = key === 'Enter' ? '\r' : (key.length === 1 && plain ? key : undefined);
      const event = {
        key, text, modifiers: modifiers.reduce((sum, name) => sum + MODIFIERS[name], 0),
        windowsVirtualKeyCode: KEY_CODES[key] ?? key.toUpperCase().charCodeAt(0)
      };
      await command('Input.dispatchKeyEvent', { type: text ? 'keyDown' : 'rawKeyDown', ...event });
      await command('Input.dispatchKeyEvent', { type: 'keyUp', ...event, text: undefined });
    },
    async type(text) {
      for (const character of text) await page.press(character);
    },
    async click(selector) {
      const { x, y } = await page.center(selector);
      const button = { x, y, button: 'left', clickCount: 1 };
      await command('Input.dispatchMouseEvent', { type: 'mousePressed', ...button });
      await sleep(PRESS_MS);
      await command('Input.dispatchMouseEvent', { type: 'mouseReleased', ...button });
    },
    center(selector) {
      return page.evaluate((wanted) => {
        const node = document.querySelector(wanted);
        if (!node) throw new Error('Not on the page: ' + wanted);
        node.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        const box = node.getBoundingClientRect();
        return { x: box.x + box.width / 2, y: box.y + box.height / 2, height: box.height };
      }, selector);
    },
    /** Drag with the mouse. `where` is how far down the target to drop: 0 is its top, 1 its bottom.
     *  `during` runs while the card is held over the target. */
    async drag(fromSelector, toSelector, where = 0.5, during = async () => {}) {
      const from = await page.center(fromSelector);
      await command('Input.setInterceptDrags', { enabled: true });
      const started = new Promise((resolve) => { onDrag = resolve; });
      const mouse = (type, point) => command('Input.dispatchMouseEvent',
        { type, x: point.x, y: point.y, button: 'left', buttons: 1, clickCount: 1 });
      await mouse('mousePressed', from);
      await mouse('mouseMoved', { x: from.x + 10, y: from.y + 10 });
      const data = await Promise.race([started, sleep(WAIT_MS).then(() => {
        throw new Error('The drag never started: ' + fromSelector);
      })]);
      const target = await page.center(toSelector);
      const point = { x: target.x, y: target.y + target.height * (where - 0.5) };
      // A real drag keeps sending dragOver, including after the page has moved things to make room.
      const send = (type) => command('Input.dispatchDragEvent', { type, ...point, data });
      for (const type of ['dragEnter', 'dragOver', 'dragOver']) await send(type);
      await during();
      await send('drop');
      await mouse('mouseReleased', point);
      await command('Input.setInterceptDrags', { enabled: false });
    },
    /** A picture of the page, as base64 PNG. */
    shot: async () => (await command('Page.captureScreenshot', { format: 'png' })).data,
    /** Make every save fail, or work again, without stopping the server. */
    failSaves(failing) {
      return page.evaluate((fail) => {
        window.realFetch ??= window.fetch;
        window.fetch = (url, options) => (fail && options?.method === 'POST'
          ? Promise.reject(new TypeError('Failed to fetch')) : window.realFetch(url, options));
      }, failing);
    },
    /** Make every save wait before it is sent. */
    slowSaves(delay) {
      return page.evaluate((ms) => {
        const send = window.fetch;
        window.fetch = async (url, options) => {
          if (options?.method === 'POST') await new Promise((resolve) => { setTimeout(resolve, ms); });
          return send(url, options);
        };
      }, delay);
    },
    async open(address) {
      await command('Page.navigate', { url: address });
      await page.waitFor(() => document.querySelector('#status')?.textContent);
    },
    async reload() {
      await page.evaluate(() => { window.beforeReload = true; });
      await command('Page.reload');
      await page.waitFor(() => !window.beforeReload && document.querySelector('#status')?.textContent);
    },
    async close() {
      listeners.delete(listener);
      await send('Target.disposeBrowserContext', { browserContextId });
    }
  };
  await page.open(url);
  return page;
}

/** Open the board in a new browser. `demo: false` starts with an empty board. */
export async function openBoard({ demo = true } = {}) {
  const folder = mkdtempSync(path.join(tmpdir(), 'foresight-page-'));
  let running;
  let port = 0;
  let files = 0;
  /** Leave a file in inbox/ the way a scheduled run does. */
  function deliver(kind, minutesAgo, contents) {
    const inbox = path.join(folder, 'inbox');
    const name = path.join(inbox, kind + '-' + (++files));
    const started = new Date(Date.now() - minutesAgo * 60000).toISOString().slice(0, 19) + 'Z';
    mkdirSync(inbox, { recursive: true });
    writeFileSync(name + '.tmp', JSON.stringify({ version: 1, started, ...contents(started) }));
    renameSync(name + '.tmp', name + '.json');
  }
  const server = {
    folder,
    async start({ demo: asDemo = demo } = {}) {
      const options = ['-B', SERVER, '--port', String(port), '--data-dir', folder];
      running = await start('python3', asDemo ? [...options, '--demo'] : options, /localhost:(\d+)/);
      port = Number(running.match[1]);
      server.url = 'http://localhost:' + port + '/';
    },
    stop: () => stop(running.child, 'SIGINT'),
    async restart() { await server.stop(); await server.start(); },
    board: async () => (await fetch(server.url + 'api/board')).json(),
    /** `minutesAgo` is when the run read Jira. */
    refresh: (jira, { minutesAgo = 0, proposals = [] } = {}) => deliver('update', minutesAgo, () => ({ jira, proposals })),
    /** `email` is a list of items, or an error. */
    foundInEmail: (email) => deliver('found', 0, (through) => ({
      email: Array.isArray(email) ? { ok: true, through, items: email } : { ok: false, error: email }
    })),
    /** Save something the way another tab would. */
    async post(address, change) {
      const token = (await (await fetch(server.url)).text()).match(/foresight-token" content="([^"]+)"/)[1];
      const response = await fetch(server.url + address, {
        method: 'POST', body: JSON.stringify(change),
        headers: {
          'Content-Type': 'application/json', 'X-Foresight-Token': token, Origin: server.url.slice(0, -1)
        }
      });
      const answer = await response.json();
      if (!response.ok) throw new Error(address + ': ' + answer.error);
      return answer;
    }
  };
  await server.start();
  const page = await openPage(server.url);
  return {
    page, server,
    newTab: () => openPage(server.url),
    async close() {
      await page.close();
      await server.stop();
      rmSync(folder, { recursive: true, force: true });
    }
  };
}
