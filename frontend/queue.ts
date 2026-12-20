import { objectResponse, count, string, list, record } from './lib/contracts';
import { byId } from './lib/dom';
import { queueState } from './lib/queue';
const toggle = byId('auto-refresh-toggle', HTMLInputElement);
const intervalInput = byId('refresh-interval', HTMLInputElement);
const countdownDisplay = byId('refresh-countdown');
const failure = byId('queue-refresh-status');
const saved = localStorage.getItem('queue-refresh-enabled');
if (saved !== null) toggle.checked = saved === 'true';
intervalInput.value = localStorage.getItem('queue-refresh-interval') ?? intervalInput.value;
let busy = false;
let seconds = 30;
let timeLeft = seconds;
function startTimer() {
  seconds = Math.min(300, Math.max(5, Number.parseInt(intervalInput.value, 10) || 5));
  intervalInput.value = String(seconds);
  timeLeft = seconds;
  countdownDisplay.textContent = toggle.checked ? String(timeLeft) + 's' : 'Off';
  for (const style of ['bg-primary-500/20', 'text-link'])
    countdownDisplay.classList.toggle(style, toggle.checked);
  for (const style of ['bg-ink/5', 'text-text-muted'])
    countdownDisplay.classList.toggle(style, !toggle.checked);
}
startTimer();
for (const element of [toggle, intervalInput])
  element.addEventListener('change', () => {
    startTimer();
    localStorage.setItem('queue-refresh-interval', intervalInput.value);
    localStorage.setItem('queue-refresh-enabled', String(toggle.checked));
  });
function metric(value: unknown) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0)
    throw Error('Invalid measurement');
  return value;
}
function operationStatus(value: unknown) {
  const row = record(value);
  const disk = record(row.disk);
  const used = metric(disk.used_percent);
  if (used > 100) throw Error('Invalid disk usage');
  const active = row.active_job === null ? null : record(row.active_job);
  const worker = record(row.worker);
  const retry = row.next_retry === null ? null : record(row.next_retry);
  return {
    next_feed_check: string(row.next_feed_check),
    next_retry: retry ? { next_run_at: string(retry.next_run_at) } : null,
    step: active ? string(active.processing_step ?? 'running') : string(worker.label),
    memory: row.memory === null ? null : metric(record(row.memory).used_percent),
    load: row.load_average === null ? null : metric(record(row.load_average).one_minute),
    free: string(disk.free_display),
    used,
    breakdown: list(disk.breakdown, (value) => {
      const item = record(value);
      count(item.bytes);
      return { label: string(item.label), display: string(item.display) };
    }),
  };
}
function setLocalTime(el: HTMLElement, iso: string, prefix: string) {
  const lt = window.AppLocalTime;
  const local = lt ? lt.formatIso(iso, 'datetime') : '';
  el.textContent = prefix + (local || iso);
  // Assigning textContent discards the hydrated <time> element along
  // with its tooltip, so carry the UTC instant on the wrapper.
  el.title = local && local !== iso ? `${local} (UTC: ${iso})` : iso || '';
}

function show(selector: string, value: number | string, root: ParentNode = document) {
  const node = root.querySelector(selector);
  if (node) node.textContent = String(value);
}
function storageLine(item: { label: string; display: string }) {
  const div = document.createElement('div');
  div.className = 'flex justify-between gap-3 text-xs';
  const label = document.createElement('span');
  label.className = 'text-text-muted truncate';
  label.textContent = item.label;
  const size = document.createElement('span');
  size.className = 'text-text-secondary font-mono';
  size.textContent = item.display;
  div.append(label, size);
  return div;
}
function renderStatus(status: ReturnType<typeof operationStatus>) {
  show('[data-disk-free]', status.free);
  show('[data-disk-used]', status.used);
  const diskBar = document.querySelector<HTMLElement>('[data-disk-used-bar]');
  if (diskBar) diskBar.style.width = String(status.used) + '%';
  document
    .querySelector('[data-storage-breakdown]')
    ?.replaceChildren(...status.breakdown.map(storageLine));
  if (status.memory !== null) show('[data-memory-used]', status.memory);
  if (status.load !== null) show('[data-load-average]', status.load);
  const feedCheck = document.querySelector<HTMLElement>('[data-next-feed-check]');
  if (feedCheck) setLocalTime(feedCheck, status.next_feed_check, '');
  const retry = document.querySelector<HTMLElement>('[data-next-retry]');
  if (retry) {
    if (status.next_retry) setLocalTime(retry, status.next_retry.next_run_at, 'Retry: ');
    else {
      retry.textContent = 'No retries scheduled';
      retry.removeAttribute('title');
    }
  }
  show('[data-active-job-step]', status.step);
}
async function refreshQueueState() {
  busy = true;
  try {
    const response = await fetch('/api/queue/status', { headers: { Accept: 'application/json' } });
    if (!response.ok) throw Error('Queue status unavailable');
    const payload = await objectResponse(response);
    const items = list(payload.queue, queueState);
    const status = operationStatus(payload.operation_status);
    if (new Set(items.map((item) => item.id)).size !== items.length)
      throw Error('Duplicate queue item');
    const cards = Array.from(document.querySelectorAll<HTMLElement>('[data-queue-item]'));
    if (
      cards.length !== items.length ||
      items.some(
        (item, i) =>
          cards[i]?.dataset.queueItem !== String(item.id) ||
          cards[i].dataset.currentStatus !== item.status,
      )
    ) {
      window.location.reload();
      return;
    }
    cards.forEach((card, i) => {
      const item = items[i];
      if (!item) return;
      show('[data-progress-step]', item.processing_step ?? '', card);
      show('[data-progress-percent]', String(item.progress) + '%', card);
      const bar = card.querySelector<HTMLElement>('[data-progress-bar]');
      if (bar) bar.style.width = String(item.progress) + '%';
    });
    renderStatus(status);
    failure.textContent = '';
  } catch {
    failure.textContent = 'Queue refresh failed. Showing the last available status.';
  } finally {
    busy = false;
    timeLeft = seconds;
  }
}
setInterval(() => {
  if (!toggle.checked || busy) return;
  timeLeft--;
  if (timeLeft <= 0) void refreshQueueState();
  countdownDisplay.textContent = String(timeLeft) + 's';
}, 1000);
