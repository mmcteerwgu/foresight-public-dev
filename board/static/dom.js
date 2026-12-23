// Small helpers for building the page. Text always goes in as text, never as markup.

export const byId = (id) => document.getElementById(id);

export function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Replace a menu's options, keeping the current choice if it still exists. */
export function fillSelect(select, options) {
  const chosen = select.value;
  select.replaceChildren(...options.map(({ value, text }) => {
    const option = element('option', '', text);
    option.value = value;
    return option;
  }));
  if (options.some(({ value }) => String(value) === chosen)) select.value = chosen;
}

let release = null;
let released = Promise.resolve();

function endPress() {
  const endThis = release; // the next press may start before the timer runs, and must not be ended by it
  setTimeout(() => endThis?.()); // after the click that follows
}
document.addEventListener('pointerdown', () => {
  release?.();
  released = new Promise((resolve) => { release = resolve; });
});
for (const name of ['pointerup', 'pointercancel', 'dragstart']) document.addEventListener(name, endPress);
window.addEventListener('blur', endPress);
document.addEventListener('pointermove', (event) => { if (event.buttons === 0) endPress(); });

/** Resolves when no mouse button is down. Redrawing during a press would replace the button and lose the click. */
export const pressEnded = () => released;

/** A link to another site, in a new tab. */
export function outsideLink(text, address) {
  const node = element('a', '', text);
  Object.assign(node, { href: address, target: '_blank', rel: 'noopener noreferrer', draggable: false });
  return node;
}

export function button(text, onClick, className) {
  const node = element('button', className, text);
  node.type = 'button';
  node.addEventListener('click', onClick);
  return node;
}
