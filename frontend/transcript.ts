import { byId } from './lib/dom';

function copyTranscript() {
  const text = byId('transcript-content').innerText;
  if (!('clipboard' in navigator)) {
    appToast('Failed to copy transcript.', { type: 'error' });
    return;
  }
  navigator.clipboard
    .writeText(text)
    .then(() => {
      appToast('Transcript copied to clipboard.', { type: 'success' });
    })
    .catch(() => {
      appToast('Failed to copy transcript.', { type: 'error' });
    });
}

Object.assign(window, { copyTranscript });
