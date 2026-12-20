import { string, count, objectResponse } from './lib/contracts';
import { byId } from './lib/dom';
const messages: Record<string, string> = {
  cancelling: 'Finishing the current file before ending the operation.',
  waiting: 'Waiting for running episodes to finish. New processing is paused.',
  paused: 'Processing stays paused. Resume the operation, or end it to allow processing again.',
  complete:
    'Operation complete. Processing can continue. Originals are retained unless you chose cleanup.',
};
function init() {
  const state = document.getElementById('storage-state');
  if (!state) return;
  const active = ['waiting', 'copying', 'cleaning', 'paused', 'error'];
  const refresh = async () => {
    try {
      const response = await fetch('/admin/system/storage/status', {
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) throw new Error('Status unavailable');
      const raw = await objectResponse(response);
      const s = {
        status: string(raw.status),
        completed: count(raw.completed),
        total: count(raw.total),
        retained: count(raw.retained),
        error: string(raw.error ?? raw.availability_error ?? ''),
      };
      state.textContent = s.status.charAt(0).toUpperCase() + s.status.slice(1);
      byId('storage-progress', HTMLProgressElement).max = s.total || 1;
      byId('storage-progress', HTMLProgressElement).value = s.completed;
      byId('storage-count').textContent = `${s.completed} of ${s.total} files complete`;
      byId('storage-job-error').textContent = s.error;
      byId('storage-detail').textContent =
        messages[s.status === 'error' ? 'paused' : s.status] ?? '';
      byId('storage-pause').hidden = !['waiting', 'copying', 'cleaning'].includes(s.status);
      byId('storage-resume').hidden = !['paused', 'error'].includes(s.status);
      byId('storage-cancel').hidden = !active.includes(s.status);
      const retained = document.getElementById('storage-retained');
      if (retained) retained.textContent = `${s.retained} local copies recorded`;
    } catch {
      state.textContent =
        'Cannot refresh progress. Reconnecting; the background operation continues.';
    }
    setTimeout(() => {
      void refresh();
    }, 3000);
  };
  setTimeout(() => {
    void refresh();
  }, 3000);
}
init();
