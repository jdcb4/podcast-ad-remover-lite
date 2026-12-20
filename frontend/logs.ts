import { byId, run } from './lib/dom';

const logContent = byId('log_content');
const logContainer = byId('log_container');
const filterInput = byId('log_filter', HTMLInputElement);
const levelSelect = byId('log_level', HTMLSelectElement);
const autoRefreshCheckbox = byId('auto_refresh', HTMLInputElement);
const countdownSpan = byId('countdown');
let originalContent = logContent.textContent;
const refreshInterval = 10;
let countdown = refreshInterval;
let intervalId: number | null = null;

function highlightLog(line: string) {
  const el = document.createElement('span');
  el.textContent = line;
  if (
    line.includes('Application startup') ||
    line.includes('Started server') ||
    line.includes('running on')
  )
    el.className = 'log-startup';
  else if (
    line.includes('Shutting down') ||
    line.includes('shutdown') ||
    line.includes('Finished server')
  )
    el.className = 'log-shutdown';
  else if (line.includes('ERROR')) el.className = 'log-error';
  else if (line.includes('WARNING')) el.className = 'log-warning';
  else if (line.includes('AUTH')) el.className = 'log-auth';
  return el;
}
function filterLogs() {
  const filterText = filterInput.value.toLowerCase();
  const level = levelSelect.value;
  const lines = originalContent.split('\n');

  const filtered = lines.filter((line) => {
    if (filterText && !line.toLowerCase().includes(filterText)) return false;
    if (level && !line.includes(level)) return false;
    return true;
  });

  logContent.replaceChildren();
  for (const line of filtered) {
    if (logContent.firstChild) logContent.append('\n');
    logContent.append(highlightLog(line));
  }
}
function scrollToBottom() {
  logContainer.scrollTop = logContainer.scrollHeight;
}

const copy = byId('copy-logs', HTMLButtonElement);
copy.addEventListener(
  'click',
  run(async () => {
    try {
      await navigator.clipboard.writeText(logContent.innerText);
      const previous = Array.from(copy.childNodes);
      copy.textContent = '✓ Copied!';
      copy.disabled = true;
      setTimeout(() => {
        copy.replaceChildren(...previous);
        copy.disabled = false;
      }, 2000);
    } catch {
      appToast('Failed to copy logs.', { type: 'error' });
    }
  }),
);
let refreshing = false;
const refreshLogs = run(async () => {
  if (refreshing) return;
  refreshing = true;
  try {
    const response = await fetch(window.location.href);
    if (!response.ok || response.redirected) throw Error('Logs unavailable');
    const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
    const updated = doc.getElementById('log_content');
    if (!updated) throw Error('Missing log content');
    originalContent = updated.textContent;
    filterLogs();
    scrollToBottom();
  } catch {
    appToast('Log refresh failed.', { type: 'error' });
  } finally {
    refreshing = false;
    countdown = refreshInterval;
  }
});
byId('refresh-logs').addEventListener('click', refreshLogs);
byId('logs-bottom').addEventListener('click', scrollToBottom);
function startAutoRefresh() {
  if (intervalId) clearInterval(intervalId);
  countdown = refreshInterval;
  countdownSpan.textContent = countdown + 's';

  intervalId = setInterval(() => {
    countdown--;
    countdownSpan.textContent = countdown + 's';
    if (countdown <= 0 && !refreshing) byId('refresh-logs').click();
  }, 1000);
}

function stopAutoRefresh() {
  if (intervalId) {
    clearInterval(intervalId);
    intervalId = null;
  }
  countdownSpan.textContent = '--';
}

filterInput.addEventListener('input', filterLogs);
levelSelect.addEventListener('change', filterLogs);
autoRefreshCheckbox.addEventListener('change', function () {
  if (this.checked) {
    startAutoRefresh();
  } else {
    stopAutoRefresh();
  }
});

if (autoRefreshCheckbox.checked) startAutoRefresh();
filterLogs();
scrollToBottom();
