// The "Needs your OK" tray: steps Claude proposes, which become cards only if the owner accepts them.
import { load, save } from './api.js';
import { button, byId, element } from './dom.js';
import { bucketText } from './view.js';

async function answer({ id, text }, choice) {
  const saved = await save({ id: 'proposal ' + id, name: 'Answering "' + text + '"' },
    '/api/proposals/' + id + '/' + choice, {});
  if (!saved) return;
  await load();
  // The answered line is gone, so go to the next one, or to the page's first field after the last.
  if (document.activeElement === document.body) (byId('tray').querySelector('button') ?? byId('add-title')).focus();
}

function drawProposal(proposal, bucket) {
  const line = element('li', 'proposal');
  const choice = (name, text) => {
    const node = button(text, () => answer(proposal, name));
    node.dataset.focus = name + '-' + proposal.id;
    node.setAttribute('aria-label', text + ': ' + proposal.text);
    return node;
  };
  line.append(element('span', 'proposal-text', proposal.text),
    element('span', 'hint', ' ' + bucketText(bucket) + ' · Proposed by Claude '),
    choice('accept', 'Accept'), choice('decline', 'Decline'));
  return line;
}

export function drawTray(board) {
  const waiting = board.proposals.filter(({ state }) => state === 'waiting');
  const focused = document.activeElement.dataset.focus;
  byId('tray').hidden = waiting.length === 0;
  byId('tray-list').replaceChildren(...waiting.map((proposal) => (
    drawProposal(proposal, board.buckets.find(({ id }) => id === proposal.bucketId)))));
  if (focused) byId('tray').querySelector('[data-focus="' + focused + '"]')?.focus({ preventScroll: true });
}
