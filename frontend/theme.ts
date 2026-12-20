/* Loaded synchronously in <head> so the saved theme applies before first paint. */
const key = 'podcast-ad-remover-theme';
const root = document.documentElement;
let theme = 'dark';
try {
  if (localStorage.getItem(key) === 'light') theme = 'light';
} catch {
  // Storage can be disabled; the toggle still works for the current page.
}

function apply(value: string | null) {
  theme = value === 'light' ? 'light' : 'dark';
  root.classList.toggle('dark', theme === 'dark');
  root.dataset.theme = theme;
  document.querySelectorAll<HTMLElement>('[data-theme-toggle]').forEach((button) => {
    button.setAttribute('aria-pressed', String(theme === 'light'));
    button.setAttribute(
      'aria-label',
      theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode',
    );
    button.title = theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode';
    const label = button.querySelector('[data-theme-label]');
    if (label) label.textContent = theme === 'light' ? 'Light mode' : 'Dark mode';
  });
}
apply(theme);
document.addEventListener('DOMContentLoaded', () => {
  apply(theme);
  document.querySelectorAll<HTMLElement>('[data-theme-toggle]').forEach((button) => {
    button.hidden = false;
    button.addEventListener('click', () => {
      apply(theme === 'light' ? 'dark' : 'light');
      try {
        localStorage.setItem(key, theme);
      } catch {
        /* Optional persistence. */
      }
    });
  });
});
window.addEventListener('storage', (event) => {
  if (event.key === key || event.key === null) apply(event.newValue);
});
