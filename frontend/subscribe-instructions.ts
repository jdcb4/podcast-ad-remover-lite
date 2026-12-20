import { byId } from './lib/dom';

function selectFeedUrl() {
  const urlField = byId('feedUrl', HTMLInputElement);
  urlField.removeAttribute('readonly');
  urlField.focus();
  urlField.select();
  urlField.setSelectionRange(0, 99999);
  urlField.setAttribute('readonly', 'readonly');
}

async function copyUrl() {
  const urlField = byId('feedUrl', HTMLInputElement);
  hideCopyMessages();

  try {
    if ('clipboard' in navigator && window.isSecureContext) {
      await navigator.clipboard.writeText(urlField.value);
      showCopySuccess();
      return;
    }
  } catch (err) {
    console.warn('Clipboard API copy failed:', err);
  }

  selectFeedUrl();
  let copied = false;
  try {
    copied = document.execCommand('copy');
  } catch (err) {
    console.warn('Fallback copy failed:', err);
  }

  if (copied) {
    showCopySuccess();
  } else {
    showCopyFailure();
  }
}

function hideCopyMessages() {
  byId('copyFeedback').classList.add('hidden');
  byId('copyError').classList.add('hidden');
}

function showCopySuccess() {
  const btnText = byId('btnText');
  const originalText = btnText.innerText;
  const feedback = byId('copyFeedback');

  btnText.innerText = 'Copied!';
  feedback.classList.remove('hidden');
  byId('copyError').classList.add('hidden');

  setTimeout(() => {
    btnText.innerText = originalText;
    feedback.classList.add('hidden');
  }, 2000);
}

function showCopyFailure() {
  const btnText = byId('btnText');
  const originalText = btnText.innerText;

  btnText.innerText = 'Select';
  byId('copyFeedback').classList.add('hidden');
  byId('copyError').classList.remove('hidden');

  setTimeout(() => {
    btnText.innerText = originalText;
  }, 2000);
}

Object.assign(window, { selectFeedUrl, copyUrl });
