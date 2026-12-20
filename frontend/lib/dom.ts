export function required<E extends Element>(element: E | null, name: string): E {
  if (!element) throw new Error('Missing page element: ' + name);
  return element;
}
export function byId(id: string): HTMLElement;
export function byId<E extends HTMLElement>(id: string, type: { new (): E }): E;
export function byId(id: string, type?: { new (): HTMLElement }): HTMLElement {
  const node = required(document.getElementById(id), id);
  if (type && !(node instanceof type)) throw new Error('Unexpected control type: ' + id);
  return node;
}
export function target(event: Event): Element | null {
  return event.target instanceof Element ? event.target : null;
}
export function message(error: unknown): string {
  return error instanceof Error ? error.message : 'Unexpected error';
}

export function run<E extends Event>(action: (event: E) => Promise<void>): (event: E) => void {
  return (event) => {
    action(event).catch((error) => {
      console.error('Browser action failed', error instanceof Error ? error.name : 'unknown');
      window.appToast('The action could not be completed. Please try again.', { type: 'error' });
    });
  };
}
