import { byId } from './lib/dom';

const toastRegion = byId('toast-region');
const dialogOverlay = byId('app-dialog-overlay', HTMLDialogElement);
const dialogTitle = byId('app-dialog-title');
const dialogMessage = byId('app-dialog-message');
const dialogPromptWrap = byId('app-dialog-prompt-wrap');
const dialogInput = byId('app-dialog-input', HTMLInputElement);
const dialogCancel = byId('app-dialog-cancel', HTMLButtonElement);
const dialogConfirm = byId('app-dialog-confirm', HTMLButtonElement);

const toastTitles: Record<string, string> = {
  success: 'Success',
  error: 'Needs attention',
  warning: 'Check this',
  info: 'Notice',
};

function removeToast(toast: HTMLElement) {
  if (toast.classList.contains('toast-removing')) return;
  toast.classList.add('toast-removing');
  setTimeout(() => toast.remove(), 160);
}

window.appToast = function (message, options = {}) {
  const type =
    options.type && ['success', 'error', 'warning', 'info'].includes(options.type)
      ? options.type
      : 'info';
  const toast = document.createElement('div');
  toast.className = `toast-card toast-${type}`;
  toast.setAttribute('role', type === 'error' ? 'alert' : 'status');

  const icon = document.createElement('span');
  icon.className = 'toast-icon';
  icon.setAttribute('aria-hidden', 'true');

  const body = document.createElement('div');
  const title = document.createElement('p');
  title.className = 'toast-title';
  title.textContent = options.title ?? toastTitles[type] ?? 'Notice';
  const text = document.createElement('p');
  text.className = 'toast-message';
  text.textContent = message;
  body.append(title, text);

  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'toast-close';
  close.setAttribute('aria-label', 'Dismiss notification');
  close.textContent = 'x';
  close.addEventListener('click', () => removeToast(toast));

  toast.append(icon, body, close);
  toastRegion.appendChild(toast);

  const timeout =
    typeof options.timeout === 'number' && Number.isFinite(options.timeout)
      ? options.timeout
      : 4500;
  if (timeout > 0) setTimeout(() => removeToast(toast), timeout);
  return toast;
};

function openDialog(options: DialogOptions & { mode: 'confirm' | 'prompt'; message: string }) {
  return new Promise<string | boolean | null>((resolve) => {
    const mode = options.mode;
    const isPrompt = mode === 'prompt';
    dialogTitle.textContent = options.title ?? (isPrompt ? 'Input required' : 'Confirm action');
    dialogMessage.textContent = options.message;
    dialogConfirm.textContent = options.confirmText ?? (isPrompt ? 'Save' : 'Continue');
    dialogCancel.textContent = options.cancelText ?? 'Cancel';
    dialogConfirm.className = options.danger ? 'btn-danger btn-sm' : 'btn-primary btn-sm';
    dialogPromptWrap.classList.toggle('hidden', !isPrompt);
    dialogInput.type = options.inputType ?? 'text';
    dialogInput.value = options.defaultValue ?? '';
    const previousFocus = document.activeElement;
    dialogOverlay.classList.remove('hidden');
    dialogOverlay.showModal();

    function cleanup(value: string | boolean | null) {
      dialogOverlay.close();
      dialogInput.value = '';
      dialogOverlay.classList.add('hidden');
      dialogConfirm.removeEventListener('click', onConfirm);
      dialogCancel.removeEventListener('click', onCancel);
      dialogOverlay.removeEventListener('click', onOverlay);
      document.removeEventListener('keydown', onKeydown);
      if (previousFocus instanceof HTMLElement) previousFocus.focus();
      resolve(value);
    }

    function onConfirm() {
      cleanup(isPrompt ? dialogInput.value : true);
    }

    function onCancel() {
      cleanup(isPrompt ? null : false);
    }

    function onOverlay(event: MouseEvent) {
      if (event.target === dialogOverlay) onCancel();
    }

    function onKeydown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        onCancel();
      }
      if (event.key === 'Enter' && isPrompt && event.target === dialogInput) {
        event.preventDefault();
        onConfirm();
      }
    }

    dialogConfirm.addEventListener('click', onConfirm);
    dialogCancel.addEventListener('click', onCancel);
    dialogOverlay.addEventListener('click', onOverlay);
    document.addEventListener('keydown', onKeydown);
    (isPrompt ? dialogInput : dialogCancel).focus();
  });
}

window.appConfirm = async (message, options = {}) =>
  (await openDialog({ ...options, mode: 'confirm', message })) === true;
window.appPrompt = async (message, options = {}) => {
  const result = await openDialog({ ...options, mode: 'prompt', message });
  return typeof result === 'string' ? result : null;
};
window.appConfirmSubmit = (form, message, options = {}) => {
  window
    .appConfirm(message, options)
    .then((confirmed) => {
      if (confirmed && form) HTMLFormElement.prototype.submit.call(form);
    })
    .catch(() => appToast('Unable to confirm this action.', { type: 'error' }));
  return false;
};
document.addEventListener('DOMContentLoaded', () => {
  for (const notice of document.querySelectorAll<HTMLElement>('[data-toast-type]')) {
    const type = notice.dataset.toastType;
    appToast(notice.textContent, { type: type === 'error' ? 'error' : 'success' });
  }
});
