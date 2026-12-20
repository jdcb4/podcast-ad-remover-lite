import { objectResponse, string, count } from './lib/contracts';
const set = (id: string, text: string) => {
  const node = document.getElementById(id);
  if (node) node.textContent = text;
};
async function refresh() {
  try {
    const response = await fetch('/admin/ai/cuda/status', { credentials: 'same-origin' });
    if (!response.ok) throw new Error('Status unavailable');
    const raw = await objectResponse(response);
    const state = {
      phase: string(raw.phase),
      message: string(raw.message ?? ''),
      effective_device: string(raw.effective_device ?? 'cpu'),
      effective_compute_type: string(raw.effective_compute_type ?? 'float32'),
      downloaded: count(raw.downloaded ?? 0),
    };
    set('cuda-phase', state.phase || 'idle');
    set('cuda-message', state.message || '');
    set(
      'cuda-effective',
      `${(state.effective_device || 'cpu').toUpperCase()} (${state.effective_compute_type || 'float32'})`,
    );
    set(
      'cuda-download',
      state.phase === 'downloading'
        ? `${Math.round((state.downloaded || 0) / 1048576)} MB downloaded`
        : '',
    );
    // Avoid a reload: the user may be editing unsaved settings.
    if (state.phase === 'ready')
      set(
        'cuda-message',
        `${state.message} Refresh this page to see the saved device and precision choices.`,
      );
  } catch {
    set('cuda-message', 'Cannot refresh device status. Retrying…');
  }
}
const timer = setInterval(() => {
  void refresh();
}, 3000);
window.addEventListener('pagehide', () => clearInterval(timer), { once: true });
