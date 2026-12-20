import { run, target } from './lib/dom';
function init() {
  const overlay = document.getElementById('subscription-help-overlay');
  const input = document.getElementById('subscription-help-url');
  const closeButton = document.getElementById('subscription-help-close');
  const copyButton = document.getElementById('subscription-help-copy');
  const copyStatus = document.getElementById('subscription-help-copy-status');
  let previousFocus: HTMLElement | null = null;

  if (
    !overlay ||
    !(input instanceof HTMLInputElement) ||
    !closeButton ||
    !copyButton ||
    !copyStatus
  )
    return;

  const closeDialog = () => {
    overlay.classList.add('hidden');
    copyStatus.textContent = '';
    if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
  };

  const openDialog = (link: HTMLElement) => {
    previousFocus = link;
    input.value = link.dataset.feedUrl ?? '';
    copyStatus.textContent = '';
    overlay.classList.remove('hidden');
    copyButton.focus();
  };

  const copyFeedUrl = async () => {
    let copied = false;
    try {
      await navigator.clipboard.writeText(input.value);
      copied = true;
    } catch {
      input.select();
      copied = document.execCommand('copy');
    }
    copyStatus.textContent = copied
      ? 'Feed URL copied.'
      : 'Could not copy automatically. Select the URL and copy it manually.';
  };

  document.addEventListener('click', (event) => {
    const link = target(event)?.closest<HTMLElement>('[data-subscription-help]');
    if (!link) return;
    event.preventDefault();
    openDialog(link);
  });
  closeButton.addEventListener('click', closeDialog);
  copyButton.addEventListener('click', run(copyFeedUrl));
  overlay.addEventListener('click', (event) => {
    if (event.target === overlay) closeDialog();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !overlay.classList.contains('hidden')) closeDialog();
  });
}
init();
