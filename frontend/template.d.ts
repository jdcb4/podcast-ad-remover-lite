// Defined by base.html before loading page scripts.
declare function appToast(
  message: string,
  options?: { type?: string; title?: string; timeout?: number },
): void;
interface DialogOptions {
  title?: string;
  danger?: boolean;
  confirmText?: string;
  cancelText?: string;
  defaultValue?: string;
  inputType?: string;
}
declare function appConfirm(message: string, options?: DialogOptions): Promise<boolean>;
declare function appPrompt(message: string, options?: DialogOptions): Promise<string | null>;
declare function appConfirmSubmit(
  form: HTMLFormElement | null,
  message: string,
  options?: DialogOptions,
): false;

interface Window {
  AppLocalTime?: {
    hydrate: (root?: ParentNode | null) => void;
    formatIso: (iso: string, fmt: string) => string;
  };
}
