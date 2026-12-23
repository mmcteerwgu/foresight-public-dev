// Draws the columns and cards, and moves cards by mouse and by keyboard.
import { load, save, showFailure } from './api.js';
import { moveAction, openBucket, openTask } from './details.js';
import { button, byId, element, outsideLink } from './dom.js';
import * as View from './view.js';

const ARROWS = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'];

let layout = []; // the columns and cards now on the page
let draggedId = null;
let waitingDraw = null; // a redraw that arrived during a drag

const cardId = (node) => Number(node.dataset.taskId);
const focusTask = (id) => document.querySelector('[data-focus="task-' + id + '"]')?.focus();

async function moveCard(taskId, { columnId, beforeId }) {
  const task = layout.flatMap(({ cards }) => cards).find((card) => card.task.id === taskId)?.task;
  if (!task) {
    showFailure(moveAction(taskId), 'That task is no longer on the board.');
    return;
  }
  const saved = await save({ id: moveAction(taskId), name: 'Moving "' + task.title + '"' },
    '/api/tasks/' + taskId + '/move', beforeId === null ? { columnId } : { columnId, beforeId });
  await load();
  const landed = layout.find(({ column }) => column.id === columnId);
  const place = landed?.cards.findIndex((card) => card.task.id === taskId) ?? -1;
  if (saved && place >= 0) {
    byId('moved').textContent =
      'Moved to ' + landed.column.name + ', ' + (place + 1) + ' of ' + landed.cards.length + '.';
  }
}

// ---- drawing ----

function drawLabel(label, task, bucket, jiraSite) {
  const line = element('li', 'label ' + label.kind + ' tone');
  line.dataset.color = label.color;
  const address = label.kind === 'source' && View.sourceLink(task, jiraSite);
  if (address) {
    const link = outsideLink(label.text, address);
    link.dataset.focus = 'source-of-' + task.id;
    line.append(link);
    return line;
  }
  if (label.kind !== 'bucket') {
    line.textContent = label.text;
    return line;
  }
  const focusKey = 'bucket-of-' + task.id;
  const opener = button(label.text, () => {
    openBucket(bucket.id, () => document.querySelector('[data-focus="' + focusKey + '"]'));
  }, 'link');
  opener.dataset.focus = focusKey;
  line.append(opener);
  return line;
}

function drawCard({ task, bucket }, { settings, jiraSite }) {
  const card = element('li', 'card');
  card.dataset.taskId = task.id;
  const heading = element('h3');
  const opener = button(task.title, () => openTask(task.id), 'link');
  opener.dataset.focus = 'task-' + task.id;
  heading.append(opener);
  const labels = element('ul', 'labels');
  labels.append(...View.cardLabels(task, bucket, settings).map((label) => drawLabel(label, task, bucket, jiraSite)));
  card.append(heading, labels);
  return card;
}

function drawColumn({ column, cards, total }, board, filtering) {
  const node = element('section', 'column tone');
  if (column.color) node.dataset.color = column.color;
  node.dataset.columnId = column.id;
  const heading = element('h2');
  heading.append(element('span', 'name', column.name),
    element('span', 'count', ' (' + View.countText(column, total, filtering ? cards.length : null) + ')'));
  if (column.limit !== null && total > column.limit) heading.append(element('span', 'over', ' over limit'));
  const list = element('ul', 'cards');
  list.append(...cards.map((card) => {
    const node = drawCard(card, board);
    node.draggable = true;
    return node;
  }));
  node.append(heading, list);
  return node;
}

export function drawBoard(board, filter) {
  if (draggedId !== null) {
    waitingDraw = [board, filter];
    return;
  }
  const today = View.localDay(Date.now());
  layout = View.columnsWithCards(board, filter, today);
  const focused = document.activeElement.dataset.focus;
  const filtering = View.isFiltering(filter);
  byId('board').replaceChildren(...layout.map((column) => drawColumn(column, board, filtering)));

  const found = View.archivedMatches(board, filter, today);
  const archived = byId('archived');
  archived.hidden = found.length === 0;
  const list = element('ul', 'cards');
  list.append(...found.map((card) => drawCard(card, board)));
  archived.replaceChildren(element('h2', '', 'Archived (' + found.length + ')'), list);

  if (focused) document.querySelector('[data-focus="' + focused + '"]')?.focus({ preventScroll: true });
}

// ---- keyboard ----

let keyMoves = Promise.resolve(); // one at a time, so each starts from where the last one landed

byId('board').addEventListener('keydown', (event) => {
  const card = event.target.closest('.card');
  if (!card || !ARROWS.includes(event.key) || event.metaKey || event.ctrlKey || event.altKey) return;
  event.preventDefault();
  const id = cardId(card);
  if (!event.shiftKey) {
    const next = View.neighbor(layout, id, event.key);
    if (next !== null) focusTask(next);
    return;
  }
  const { key } = event;
  keyMoves = keyMoves.then(async () => {
    const target = View.keyMove(layout, id, key);
    if (target) await moveCard(id, target);
  });
});

// ---- drag and drop ----

const dropLine = element('li', 'drop-line');
dropLine.setAttribute('aria-hidden', 'true');

/** The card that the dragged one would land above, or null for the end of the column. */
function cardBelow(column, y) {
  const others = [...column.querySelectorAll('.card')].filter((card) => cardId(card) !== draggedId);
  return others.find((card) => {
    const box = card.getBoundingClientRect();
    return y < box.top + box.height / 2;
  }) ?? null;
}

byId('board').addEventListener('dragstart', (event) => {
  const card = event.target.closest?.('.card');
  if (!card) return;
  draggedId = cardId(card);
  event.dataTransfer.effectAllowed = 'move';
  event.dataTransfer.setData('text/plain', card.querySelector('h3').textContent);
  card.classList.add('dragged');
});

function showLanding(event) {
  const column = event.target.closest('.column');
  if (draggedId === null || !column) return;
  event.preventDefault(); // allows a drop here
  const below = cardBelow(column, event.clientY);
  if (below) below.before(dropLine);
  else column.querySelector('.cards').append(dropLine);
}
byId('board').addEventListener('dragenter', showLanding);
byId('board').addEventListener('dragover', showLanding);

byId('board').addEventListener('drop', (event) => {
  const column = event.target.closest('.column');
  if (draggedId === null || !column) return;
  event.preventDefault();
  const id = draggedId;
  const columnId = Number(column.dataset.columnId);
  const below = cardBelow(column, event.clientY);
  const beforeId = below ? cardId(below) : null;
  endDrag();
  const cards = layout.find((one) => one.column.id === columnId)?.cards ?? [];
  const from = cards.findIndex(({ task }) => task.id === id);
  const unmoved = from >= 0 && (cards[from + 1]?.task.id ?? null) === beforeId;
  if (!unmoved) moveCard(id, { columnId, beforeId });
});

function endDrag() {
  draggedId = null;
  dropLine.remove();
  document.querySelector('.dragged')?.classList.remove('dragged');
  if (waitingDraw) {
    const args = waitingDraw;
    waitingDraw = null;
    drawBoard(...args);
  }
}
document.addEventListener('dragend', endDrag);
