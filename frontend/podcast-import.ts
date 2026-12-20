import { objectResponse, string, record, list as parseList } from './lib/contracts';
import { byId, run, message } from './lib/dom';
function item(value: unknown) {
  const row = record(value);
  const status = string(row.status);
  if (
    !['ready', 'join', 'error', 'duplicate', 'existing', 'added', 'joined', 'invalid'].includes(
      status,
    )
  )
    throw new Error('Unknown import result');
  return {
    url: string(row.url),
    title: string(row.title ?? ''),
    detail: string(row.detail ?? ''),
    status,
  };
}
type Row = ReturnType<typeof item>;
async function post(url: string, data: FormData) {
  const response = await fetch(url, {
    method: 'POST',
    body: data,
    headers: { Accept: 'application/json' },
  });
  if (response.redirected) throw new Error('Your session expired. Log in again, then retry.');
  const body = await objectResponse(response);
  if (!response.ok)
    throw new Error(
      typeof body.detail === 'string'
        ? body.detail
        : 'Could not read the import. Check the file or feed URLs and retry.',
    );
  return body;
}

const labels: Record<string, string> = {
  ready: 'New feed — checked when imported',
  join: 'Add from library',
  duplicate: 'Repeated in this import',
  existing: 'Already in My Podcasts',
  added: 'Imported',
  joined: 'Added from library',
};
const eligible = (row: Row) => ['ready', 'join', 'error'].includes(row.status);
function renderItems(
  list: HTMLElement,
  rows: (Row & { selected: boolean })[],
  busy: boolean,
  updateButton: () => void,
) {
  list.replaceChildren();
  rows.forEach((row) => {
    const li = document.createElement('li');
    const label = document.createElement('label');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = row.selected;
    checkbox.disabled = busy || !eligible(row);
    checkbox.addEventListener('change', () => {
      row.selected = checkbox.checked;
      updateButton();
    });
    const content = document.createElement('span');
    const title = document.createElement('strong');
    title.textContent = row.title || row.url;
    const url = document.createElement('span');
    url.textContent = row.title ? row.url : '';
    const status = document.createElement('span');
    status.className = 'import-status';
    status.textContent = labels[row.status] ?? (row.detail || row.status);
    content.append(title, url, status);
    label.append(checkbox, content);
    li.append(label);
    list.append(li);
  });
}
function init() {
  const form = document.getElementById('import-form');
  if (!(form instanceof HTMLFormElement)) return;
  const error = byId('import-error');
  const review = byId('import-review');
  const list = byId('import-items');
  const progress = byId('import-progress');
  const start = byId('start-import', HTMLButtonElement);
  const stop = byId('stop-import', HTMLButtonElement);
  let rows: (Row & { selected: boolean })[] = [],
    busy = false;
  const stopped = () => stop.disabled;
  form.addEventListener('input', () => {
    if (!busy) {
      review.hidden = true;
      rows = [];
    }
  });
  function showError(message: string) {
    error.textContent = message;
    error.hidden = !message;
  }
  const updateButton = () => {
    const count = rows.filter((row) => row.selected && eligible(row)).length;
    start.textContent = `Import selected (${count})`;
    start.disabled = busy || count === 0;
  };
  const render = () => {
    renderItems(list, rows, busy, updateButton);
    updateButton();
  };
  const lock = (value: boolean) => {
    busy = value;
    for (const input of form.querySelectorAll<
      HTMLInputElement | HTMLTextAreaElement | HTMLButtonElement
    >('button,input,textarea'))
      input.disabled = value;
    list.setAttribute('aria-busy', String(value));
    stop.hidden = !value;
    start.disabled = value;
  };
  form.addEventListener(
    'submit',
    run(async (event) => {
      event.preventDefault();
      if (busy) return;
      showError('');
      review.hidden = true;
      const data = new FormData(form);
      lock(true);
      stop.hidden = true;
      byId('preview-import').textContent = 'Reviewing…';
      try {
        const result = await post('/import/preview', data);
        rows = parseList(result.items, item).map((row) => ({ ...row, selected: eligible(row) }));
        review.hidden = false;
        progress.textContent = `${rows.length} entries reviewed. Uncheck any feeds you don’t want to add.`;
        byId('import-review-title').focus();
      } catch (err) {
        showError(message(err) || 'Unable to review this import. Please retry.');
      } finally {
        lock(false);
        byId('preview-import').textContent = 'Review import';
        render();
      }
    }),
  );
  stop.addEventListener('click', () => {
    stop.disabled = true;
    stop.textContent = 'Stopping after this feed…';
  });
  start.addEventListener(
    'click',
    run(async () => {
      if (busy) return;
      showError('');
      stop.disabled = false;
      lock(true);
      render();
      let completed = 0;
      const selected = rows.filter((row) => row.selected && eligible(row));
      for (const row of selected) {
        if (stopped()) break;
        progress.textContent = `Importing ${completed + 1} of ${selected.length}: ${row.title || row.url}`;
        const data = new FormData();
        data.set('feed_url', row.url);
        try {
          Object.assign(row, item(await post('/import/add', data)), { selected: false });
        } catch (err) {
          row.status = 'error';
          row.detail = message(err) || 'Could not import this feed. Retry it below.';
        }
        completed += 1;
        render();
      }
      lock(false);
      const wasStopped = stopped();
      stop.disabled = false;
      stop.textContent = 'Stop after this feed';
      render();
      const failed = rows.filter((row) => row.status === 'error').length;
      progress.textContent = `${wasStopped ? 'Stopped' : 'Import finished'}. ${completed} feeds checked${failed ? `; ${failed} failed. Retry selected feeds below.` : '.'}`;
    }),
  );
  window.addEventListener('beforeunload', (event) => {
    if (busy) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
}
init();
