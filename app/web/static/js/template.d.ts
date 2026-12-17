// Defined by base.html before loading page scripts.
declare function appToast(
  message: string,
  options?: { type?: string; title?: string; timeout?: number },
): void;
declare function appConfirm(
  message: string,
  options?: { title?: string; danger?: boolean; confirmText?: string; cancelText?: string },
): Promise<boolean>;
