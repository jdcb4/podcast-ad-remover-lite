import { count, list as parseList, record, string } from './lib/contracts';
import { byId, run, message as reason } from './lib/dom';
function counts(value: unknown) {
  return Object.fromEntries(Object.entries(record(value)).map(([k, v]) => [k, count(v)]));
}
function batch(value: unknown) {
  const row = record(value);
  return { id: count(row.id), status: string(row.status), counts: counts(row.counts) };
}
function parsePreview(value: unknown) {
  const row = record(value);
  const items = parseList(row.items, (raw) => {
    const item = record(raw);
    const data = record(item.entry);
    return {
      entry: {
        guid: string(data.guid),
        title: string(data.title),
        pub_date: string(data.pub_date ?? ''),
      },
      episode_id: item.episode_id === null ? null : count(item.episode_id),
      candidates: parseList(item.candidates, count),
    };
  });
  if (!['feed', 'archive'].includes(string(row.kind)) || items.length !== count(row.total))
    throw new Error('Invalid preview');
  const existing_episodes = parseList(row.existing_episodes, (raw) => {
    const ep = record(raw);
    return { id: count(ep.id), title: string(ep.title), pub_date: string(ep.pub_date ?? '') };
  });
  return {
    items,
    existing_episodes,
    total: items.length,
    kind: string(row.kind),
    preview_id: string(row.preview_id),
    counts: counts(row.counts),
  };
}
function init() {
  const root = document.getElementById('podcast-operations');
  if (!root) return;
  const base = '/subscriptions/' + root.dataset.subscriptionId,
    status = byId('podcast-operation-status'),
    dialog = byId('podcast-operation-dialog', HTMLDialogElement);
  let preview: ReturnType<typeof parsePreview> | null = null;
  const request = (path: string, payload?: object) => requestOperation(base, path, payload);
  bindBatches(status, request);
  root.querySelectorAll<HTMLButtonElement>('[data-preview-operation]').forEach((button) =>
    button.addEventListener(
      'click',
      run(async () => {
        button.disabled = true;
        status.textContent = 'Discovering available history…';
        try {
          preview = parsePreview(
            await request('/operations/preview', {
              kind: button.dataset.previewOperation,
              url:
                button.dataset.previewOperation === 'feed'
                  ? byId('replacement-feed', HTMLInputElement).value
                  : null,
            }),
          );
          if (preview.kind !== button.dataset.previewOperation) throw Error('Unexpected preview');
          renderPreview(preview, dialog);
          status.textContent = 'Review ready';
          dialog.showModal();
        } catch (error) {
          status.textContent = reason(error);
        } finally {
          button.disabled = false;
        }
      }),
    ),
  );
  byId('confirm-podcast-operation').addEventListener(
    'click',
    run(async (event) => {
      const button = event.currentTarget,
        output = byId('podcast-confirm-status');
      if (!(button instanceof HTMLButtonElement) || !preview) return;
      const current = preview;
      button.disabled = true;
      try {
        const choices = new Map<string, number | null>();
        for (const field of dialog.querySelectorAll<HTMLSelectElement>('select[data-guid]')) {
          if (!field.value || !field.dataset.guid) throw Error('Review every unmatched episode.');
          const value =
            field.value === 'other'
              ? Number(
                  field.nextElementSibling instanceof HTMLInputElement
                    ? field.nextElementSibling.value
                    : NaN,
                )
              : Number(field.value);
          if (
            field.value !== 'new' &&
            (!Number.isSafeInteger(value) || !current.existing_episodes.some((x) => x.id === value))
          )
            throw Error('Choose a valid existing episode from the list.');
          choices.set(field.dataset.guid, field.value === 'new' ? null : value);
        }
        if (
          record(
            await request('/operations/confirm', {
              preview_id: current.preview_id,
              choices: Object.fromEntries(choices),
            }),
          ).status !== 'ok'
        )
          throw Error('Unexpected result');
        dialog.close();
        status.textContent = 'Podcast action confirmed.';
        if (preview.kind === 'archive') {
          const keep = document.querySelector<HTMLInputElement>('[name=keep_whole_show]');
          if (keep) keep.checked = true;
          const inherited = document.querySelector<HTMLInputElement>('[name=inherit_retention]');
          if (inherited) {
            inherited.checked = false;
            inherited.dispatchEvent(new Event('change', { bubbles: true }));
          }
        }
        window.location.reload();
      } catch (error) {
        output.textContent = reason(error);
      } finally {
        button.disabled = false;
      }
    }),
  );
}
init();

function renderPreview(preview: ReturnType<typeof parsePreview>, dialog: HTMLDialogElement) {
  byId('podcast-operation-title').textContent =
    preview.kind === 'archive' ? 'Process whole show' : 'Change source feed';
  byId('podcast-operation-summary').textContent =
    `${preview.total} available episodes: ` +
    Object.entries(preview.counts)
      .map(([k, v]) => `${v} ${k}`)
      .join(', ');
  byId('podcast-operation-warning').textContent =
    preview.kind === 'archive'
      ? 'Confirmation keeps the whole show and disables automatic retention for this podcast. Processing may take a long time, use substantial storage and incur provider charges. Only available RSS history is included. The page reloads after confirmation; save any other podcast-setting edits first.'
      : 'Review unmatched entries. Existing publications and subscription links will be preserved. New entries will follow normal download settings. The page reloads after confirmation; save any other podcast-setting edits first.';
  const list = byId('podcast-operation-items');
  list.replaceChildren();
  if (preview.kind === 'feed') {
    for (const item of preview.items.filter((x) => x.episode_id === null)) {
      const label = document.createElement('label'),
        name = document.createElement('span'),
        select = document.createElement('select');
      label.className = 'setting-row';
      select.className = 'select';
      select.dataset.guid = item.entry.guid;
      name.textContent = item.entry.title + ' (' + (item.entry.pub_date || 'unknown date') + ')';
      select.add(new Option('Choose how to handle this episode', ''));
      select.add(new Option('Treat as a new episode', 'new'));
      for (const id of item.candidates) {
        const candidate = preview.existing_episodes.find((x) => x.id === id);
        if (!candidate) throw Error('Invalid episode match');
        select.add(
          new Option(
            'Possible match: ' +
              candidate.title +
              ' (' +
              (candidate.pub_date || 'unknown date') +
              ')',
            String(candidate.id),
          ),
        );
      }
      select.add(new Option('Choose another existing episode…', 'other'));
      const existing = document.createElement('input');
      existing.className = 'input';
      existing.hidden = true;
      existing.setAttribute('list', 'existing-episode-choices');
      existing.setAttribute('aria-label', 'Existing episode ID or title');
      select.addEventListener('change', () => {
        existing.hidden = select.value !== 'other';
      });
      label.append(name, select, existing);
      list.append(label);
    }
  }
  let catalog = document.getElementById('existing-episode-choices');
  if (!catalog) {
    catalog = document.createElement('datalist');
    catalog.id = 'existing-episode-choices';
    dialog.append(catalog);
  }
  catalog.replaceChildren();
  for (const candidate of preview.existing_episodes) {
    catalog.append(
      new Option(
        candidate.title + ' (' + (candidate.pub_date || 'unknown date') + ')',
        String(candidate.id),
      ),
    );
  }
  byId('podcast-confirm-status').textContent = '';
}

function bindBatches(
  status: HTMLElement,
  request: (path: string, payload?: object) => Promise<unknown>,
) {
  const batches = async () => {
    try {
      const data = parseList(await request('/archive-batches'), batch),
        list = byId('archive-batches');
      list.replaceChildren();
      for (const batch of data) {
        const section = document.createElement('section'),
          p = document.createElement('p');
        p.textContent =
          `Archive batch ${batch.id}: ${batch.status} — ` +
          Object.entries(batch.counts)
            .map(([key, value]) => `${value} ${key}`)
            .join(', ');
        section.append(p);
        if (['active', 'paused'].includes(batch.status)) {
          for (const action of [batch.status === 'paused' ? 'resume' : 'pause', 'cancel']) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'btn-secondary';
            button.textContent = action.charAt(0).toUpperCase() + action.slice(1);
            button.addEventListener(
              'click',
              run(async () => {
                button.disabled = true;
                try {
                  if (
                    record(await request('/archive-batches/' + batch.id, { action })).status !==
                    'ok'
                  )
                    throw Error('Unknown response');
                  status.textContent =
                    'Batch updated. Active episodes finish; retention stays unchanged.';
                  await batches();
                } catch (error) {
                  status.textContent = reason(error);
                } finally {
                  button.disabled = false;
                }
              }),
            );
            section.append(button);
          }
        }
        list.append(section);
      }
    } catch (error) {
      status.textContent = reason(error);
    }
  };
  batches().catch(() => console.error('podcast-operations: batches failed'));
  setInterval(() => {
    if (!document.hidden)
      batches().catch(() => console.error('podcast-operations: batches failed'));
  }, 15000);
}

async function requestOperation(base: string, path: string, payload?: object) {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const options: RequestInit = { headers };
  if (payload) {
    options.method = 'POST';
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(base + path, options);
  if (response.redirected) throw Error('Session expired. Reload the page and sign in again.');
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw Error(
      `Unexpected server response (HTTP ${response.status}). Reload the page and try again.`,
    );
  }
  if (!response.ok) {
    const err = record(data);
    const message = [err.detail, err.message, err.error].find(
      (value) => typeof value === 'string' && value,
    );
    throw Error(typeof message === 'string' ? message : 'Could not complete the action.');
  }
  return data;
}
