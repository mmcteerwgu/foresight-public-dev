// What the board shows, worked out without the DOM or the network, so Node can test it.

const KIND_NAMES = { goal: 'Goal', project: 'Project' };
const KIND_COLORS = { goal: 'goal', project: 'project' };
const DAY_MS = 24 * 60 * 60 * 1000;
const TYPING_TAGS = ['INPUT', 'TEXTAREA', 'SELECT'];
const JIRA_KEY = /^[A-Z][A-Z0-9_]{1,19}-[0-9]{1,9}$/;
const LEFT_THE_OWNER = { reassigned: 'no longer assigned to you', missing: 'not found in Jira' };
const SHORTCUTS = { n: 'add', '/': 'filter', '?': 'help' };

export const NO_FILTER = { text: '', bucketId: '', epic: '' };

// ---- days ----

/** The Mac's calendar day at a moment, as YYYY-MM-DD. */
export function localDay(moment) {
  const date = new Date(moment);
  const pad = (number) => String(number).padStart(2, '0');
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate());
}

/** Whether a Done card has been there longer than the owner wants to see it. */
export function isShelved(task, column, doneDays, today) {
  if (column.category !== 'done' || !task.doneAt) return false;
  return (Date.parse(today) - Date.parse(localDay(task.doneAt))) / DAY_MS > doneDays;
}

export function shortDate(isoDate) {
  // Read and shown in UTC, so the calendar day never shifts with the time zone.
  return new Date(isoDate + 'T00:00:00Z')
    .toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}

// ---- which cards show ----

export function isFiltering(filter) {
  return Object.values(filter).some((value) => value.trim() !== '');
}

export function matches(task, bucket, filter) {
  if (filter.bucketId && bucket.id !== filter.bucketId) return false;
  if (filter.epic && task.epicTitle !== filter.epic) return false;
  const text = [task.title, task.notes, task.waitingOn, task.jiraKey, task.storyTitle, task.epicTitle, task.origin?.name]
    .filter(Boolean).join('\n').toLowerCase();
  return filter.text.toLowerCase().split(/\s+/).every((word) => text.includes(word));
}

function sortedCards(board, today) {
  const buckets = new Map(board.buckets.map((bucket) => [bucket.id, bucket]));
  const columns = new Map(board.columns.map((column) => [column.id, column]));
  return board.tasks.map((task) => ({
    task,
    bucket: buckets.get(task.bucketId),
    away: task.archived || isShelved(task, columns.get(task.columnId), board.settings.doneDays, today)
  }));
}

/** Each column with the cards to show. `total` counts every card on the board, whatever the filter. */
export function columnsWithCards(board, filter, today) {
  const onBoard = sortedCards(board, today).filter((card) => !card.away);
  return board.columns.map((column) => {
    const all = onBoard.filter(({ task }) => task.columnId === column.id);
    return { column, cards: all.filter(({ task, bucket }) => matches(task, bucket, filter)), total: all.length };
  });
}

/** Archived and old Done cards that match, but only when the owner is searching for text. */
export function archivedMatches(board, filter, today) {
  if (!filter.text.trim()) return [];
  return sortedCards(board, today).filter(({ task, bucket, away }) => away && matches(task, bucket, filter));
}

// ---- words on the page ----

export function countText(column, total, shown = null) {
  if (shown !== null) return shown + ' of ' + total;
  return column.limit === null ? String(total) : total + '/' + column.limit;
}

export function bucketText(bucket) {
  return KIND_NAMES[bucket.kind] + ': ' + bucket.title;
}

function sourceText(task) {
  return task.jiraKey || (task.origin ? 'from ' + task.origin.kind : { claude: 'from Claude' }[task.source]);
}

/** The labels on a card, in the owner's chosen order. */
export function cardLabels(task, bucket, settings) {
  const one = (kind, value, text) => (value ? [{ kind, text, color: 'quiet' }] : []);
  const made = {
    bucket: () => [{ kind: 'bucket', text: bucketText(bucket), color: bucket.color || KIND_COLORS[bucket.kind] }],
    source: () => one('source', sourceText(task), sourceText(task)),
    story: () => one('story', task.storyTitle, 'story: ' + task.storyTitle),
    epic: () => one('epic', task.epicTitle, 'epic: ' + task.epicTitle),
    waiting: () => one('waiting', task.waitingOn, 'waiting on ' + task.waitingOn),
    due: () => (task.due ? one('due', task.due, 'due ' + shortDate(task.due)) : [])
  };
  // Shown whatever the settings say, because it asks the owner to decide something.
  const left = LEFT_THE_OWNER[task.fromJira?.state];
  return [...settings.cardLabels.flatMap((name) => made[name]()),
    ...(left ? [{ kind: 'left', text: left, color: 'orange' }] : [])];
}

/** The address of a card's ticket, or null if it has none that is safe to link to. */
export function jiraLink(site, key) {
  return site && JIRA_KEY.test(key) ? site + '/browse/' + key : null;
}

/** The address of a card's ticket, email or meeting, or null. */
export function sourceLink(task, site) {
  if (task.jiraKey) return jiraLink(site, task.jiraKey);
  // The server only keeps addresses on known sites. This is the last check before one becomes a link.
  return task.origin?.url?.startsWith('https://') ? task.origin.url : null;
}

/** Where a found card came from, in words. */
export function originText({ kind, name, day }) {
  if (kind === 'meeting') return 'Found in the meeting "' + name + '", ' + shortDate(day) + '.';
  return 'Found in an email ' + (name === 'You' ? 'you sent' : 'from ' + name) + ', ' + shortDate(day) + '.';
}

/** What Jira last said for one of a card's fields, in words. */
export function jiraValue(fromJira, name) {
  if (name === 'column') {
    if (fromJira.state === 'closed') return 'done';
    if (fromJira.waitingOn) return 'waiting';
    return fromJira.status === 'indeterminate' ? 'in progress' : 'to do';
  }
  const value = fromJira[name];
  return (name === 'due' && value ? shortDate(value) : value) || 'nothing';
}

export function saveErrorText(httpStatus, serverMessage) {
  if (httpStatus === 'timeout') {
    return "Foresight didn't answer in time. Check the board before trying again.";
  }
  if (httpStatus === 0) return "Not saved. Foresight isn't running.";
  if (httpStatus === 403) return 'Not saved. Reload the page and try again.';
  return 'Not saved. ' + serverMessage;
}

// ---- keys ----

function locate(columns, taskId) {
  for (const [across, { cards }] of columns.entries()) {
    const down = cards.findIndex(({ task }) => task.id === taskId);
    if (down >= 0) return { across, down, cards };
  }
  return null;
}

/** The card an arrow key goes to, or null. Left and right skip empty columns. */
export function neighbor(columns, taskId, key) {
  const here = locate(columns, taskId);
  if (!here) return null;
  if (key === 'ArrowUp') return here.cards[here.down - 1]?.task.id ?? null;
  if (key === 'ArrowDown') return here.cards[here.down + 1]?.task.id ?? null;
  const step = key === 'ArrowLeft' ? -1 : 1;
  for (let across = here.across + step; columns[across]; across += step) {
    const { cards } = columns[across];
    if (cards.length) return cards[Math.min(here.down, cards.length - 1)].task.id;
  }
  return null;
}

/** Where Shift and an arrow key send a card, or null at an edge. */
export function keyMove(columns, taskId, key) {
  const here = locate(columns, taskId);
  if (!here) return null;
  const { across, down, cards } = here;
  const columnId = columns[across].column.id;
  if (key === 'ArrowUp') return down > 0 ? { columnId, beforeId: cards[down - 1].task.id } : null;
  if (key === 'ArrowDown') {
    return down < cards.length - 1 ? { columnId, beforeId: cards[down + 2]?.task.id ?? null } : null;
  }
  const target = columns[across + (key === 'ArrowLeft' ? -1 : 1)];
  return target ? { columnId: target.column.id, beforeId: null } : null;
}

/** What a single key does anywhere on the page, or null if the owner is typing or using a menu. */
export function shortcutFor(event, singleKeys) {
  const busy = event.metaKey || event.ctrlKey || event.altKey || event.isComposing
    || TYPING_TAGS.includes(event.target.tagName);
  return singleKeys && !busy && Object.hasOwn(SHORTCUTS, event.key) ? SHORTCUTS[event.key] : null;
}

// ---- the panel ----

/** Which fields to update from the server. Fields being typed in, or not yet saved, are left alone. */
export function fieldsToRefresh(shown, incoming, busy) {
  return Object.keys(shown).filter((name) => shown[name] !== incoming[name] && !busy.includes(name));
}
