// What the panel shows for a task, and for a goal or project.
import { clearFailure, load, send } from './api.js';
import * as Controls from './controls.js';
import { button, element, outsideLink } from './dom.js';
import { action, field, openPanel } from './panel.js';
import { bucketText, jiraValue, localDay, originText, shortDate, sourceLink } from './view.js';

export const KINDS = [{ value: 'goal', text: 'Goal' }, { value: 'project', text: 'Project' }];
const KIND_HINT = "If it's both, choose Goal.";
const STATUSES = [
  { value: 'not_started', text: 'Not started' }, { value: 'in_progress', text: 'In progress' },
  { value: 'blocked', text: 'Blocked' }, { value: 'done', text: 'Done' }
];
const TASK_PLACES = [{ value: 'claude', text: 'On this board' }, { value: 'jira', text: 'In Jira' }];

export const columnOptions = (board) => board.columns.map(({ id, name }) => ({ value: id, text: name }));

/** Goals and projects to choose from. An archived one is offered only if it is the current choice. */
export function bucketOptions(board, currentId) {
  return board.buckets.filter((bucket) => !bucket.archived || bucket.id === currentId)
    .map((bucket) => ({ value: bucket.id, text: bucketText(bucket) }));
}

/** What a card's moves are called when one fails. */
export const moveAction = (taskId) => 'move ' + taskId;

/** Finds what opened the panel, or the card now nearest its place if it has left the board. */
export function focusOn(key) {
  const find = () => document.querySelector('[data-focus="' + key + '"]');
  const column = find()?.closest('.column');
  const cardsIn = (node) => [...node.querySelectorAll('.card')];
  const place = column ? cardsIn(column).indexOf(find().closest('.card')) : 0;
  return () => {
    const now = column && document.querySelector('.column[data-column-id="' + column.dataset.columnId + '"]');
    const near = now && (cardsIn(now)[place] ?? cardsIn(now).at(-1));
    return find() ?? (near ?? document).querySelector('.card [data-focus], h3 [data-focus]') ?? document.querySelector('#add-title');
  };
}

export function openTask(taskId, returnKey = 'task-' + taskId) {
  const path = '/api/tasks/' + taskId;
  const task = (board) => board.tasks.find(({ id }) => id === taskId);
  const text = (name, label, control, more) => field(name, label, {
    control, value: (board) => task(board)[name] ?? '',
    save: (value) => send(path, { changes: { [name]: value } }), ...more
  });

  /** A field that Jira also supplies, with a way to hand it back once the owner has changed it. */
  const shared = (name, label, made) => [made, action('use-jira-' + name, () => "Use Jira's",
    () => send(path + '/use-jira', { name }), {
      label: "Use Jira's " + label.toLowerCase(),
      when: (board) => task(board).fromJira !== null && task(board).ownerSet.includes(name),
      about: (board) => 'Jira has: ' + jiraValue(task(board).fromJira, name)
    })];

  return openPanel({
    title: (board) => task(board).title,
    shape: (board) => JSON.stringify([columnOptions(board), bucketOptions(board, task(board).bucketId)]),
    parts: (board) => [
      action('undo-close', () => 'Undo', () => send(path + '/undo-close', {}), {
        when: (now) => task(now).closedMove !== null, about: (now) => closedText(now, task(now).closedMove)
      }),
      ...shared('title', 'Title', text('title', 'Title', Controls.textInput())),
      text('bucketId', 'Goal or project', Controls.menu(bucketOptions(board, task(board).bucketId))),
      ...shared('column', 'Column', field('columnId', 'Column', {
        control: Controls.menu(columnOptions(board), Number), value: (now) => String(task(now).columnId),
        save: async (columnId) => {
          const result = await send(path + '/move', { columnId });
          if (result.saved) clearFailure(moveAction(taskId));
          return result;
        }
      })),
      ...shared('due', 'Due date', text('due', 'Due', Controls.dateInput())),
      ...shared('waitingOn', 'Waiting on', text('waitingOn', 'Waiting on', Controls.textInput())),
      text('notes', 'Notes', Controls.textArea()),
      ...(task(board).source === 'jira' ? [
        ticketLine(task(board), board.jiraSite),
        ...shared('storyTitle', 'Story', text('storyTitle', 'Story', Controls.textInput())),
        ...shared('epicTitle', 'Epic', text('epicTitle', 'Epic', Controls.textInput()))
      ] : []),
      ...(task(board).origin ? [originLine(task(board))] : []),
      archiveAction(path, task)
    ]
  }, focusOn(returnKey));
}

function closedText(board, { from, at }) {
  const name = board.columns.find(({ id }) => id === from)?.name ?? 'a deleted column';
  return 'Jira closed this on ' + shortDate(localDay(at)) + ', so it moved here from ' + name + '.';
}

function originLine(task) {
  const line = element('p', 'hint', originText(task.origin));
  const address = sourceLink(task);
  if (address) line.append(' ', outsideLink('Open it', address));
  return line;
}

function ticketLine(task, site) {
  const line = element('p', 'hint', 'Jira ticket ');
  const address = sourceLink(task, site);
  line.append(address ? outsideLink(task.jiraKey, address) : task.jiraKey);
  return line;
}

function archiveAction(path, record) {
  let archived = false;
  return action('archive', (board) => {
    archived = record(board).archived;
    return archived ? 'Restore' : 'Archive';
  }, () => send(path, { changes: { archived: !archived } }));
}

export function openBucket(bucketId, returnTo) {
  const path = '/api/buckets/' + bucketId;
  const bucket = (board) => board.buckets.find(({ id }) => id === bucketId);
  const tasks = (board) => board.tasks.filter((task) => task.bucketId === bucketId && !task.archived);
  const part = (name, label, control, more) => field(name, label, {
    control, value: (board) => bucket(board)[name] ?? '',
    save: (value) => send(path, { changes: { [name]: value } }), ...more
  });

  return openPanel({
    title: (board) => bucketText(bucket(board)),
    shape: (board) => JSON.stringify([columnOptions(board), bucket(board).tasksIn,
      tasks(board).map(({ id, title, columnId }) => [id, title, columnId])]),
    parts: (board) => [
      part('title', 'Title', Controls.textInput()),
      part('kind', 'Kind', Controls.menu(KINDS), { hint: KIND_HINT }),
      part('status', 'Status', Controls.menu(STATUSES)),
      part('due', 'Due', Controls.dateInput()),
      part('doneWhen', 'What done looks like', Controls.textArea()),
      part('milestones', 'Milestones', Controls.milestoneList(), {
        value: (now) => JSON.stringify(bucket(now).milestones.map(({ date, label, done }) => ({ date, label, done })))
      }),
      part('tasksIn', 'Where its tasks live', Controls.menu(TASK_PLACES)),
      ...(bucket(board).tasksIn === 'jira' ? [part('jiraScope', 'Jira project key', Controls.textInput(), {
        hint: 'Leave blank for everything else assigned to you.'
      })] : []),
      taskList(board, tasks(board)),
      archiveAction(path, bucket)
    ]
  }, returnTo);
}

function taskList(board, tasks) {
  const node = element('section');
  node.append(element('h3', '', 'Tasks (' + tasks.length + ')'));
  const list = element('ul', 'plain');
  board.columns.forEach((column) => {
    tasks.filter((task) => task.columnId === column.id).forEach((task) => {
      const line = element('li');
      line.append(button(task.title, () => openTask(task.id), 'link'), element('span', 'hint', ' ' + column.name));
      list.append(line);
    });
  });
  node.append(list);
  return node;
}

export function openNewBucket(returnTo) {
  const inputs = {
    title: Controls.textInput(), kind: Controls.menu(KINDS), due: Controls.dateInput(), doneWhen: Controls.textArea()
  };
  const labels = { title: 'Title', kind: 'Kind', due: 'Due (optional)', doneWhen: 'What done looks like (optional)' };
  const made = Object.entries(inputs).map(([name, control]) => field(name, labels[name], {
    control, value: () => (name === 'kind' ? 'goal' : ''), hint: name === 'kind' ? KIND_HINT : undefined
  }));

  async function create() {
    const { value: due, problem } = inputs.due.read();
    if (problem) return { saved: false, message: problem };
    const result = await send('/api/buckets', {
      title: inputs.title.get(), kind: inputs.kind.get(), due, doneWhen: inputs.doneWhen.get()
    });
    if (result.saved) {
      made.forEach((one) => { one.unsaved = false; });
      await load();
      await openBucket(result.answer.id, returnTo);
    }
    return result;
  }
  const add = action('create', () => 'Add', create);
  inputs.title.node.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) add.trigger.click();
  });
  return openPanel({ title: () => 'New goal or project', parts: () => [...made, add] }, returnTo);
}
