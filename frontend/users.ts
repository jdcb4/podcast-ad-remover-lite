const authEnabledCheckbox = document.getElementById('auth_enabled');
const authSettingsIP = document.getElementById('auth_settings');
if (authEnabledCheckbox instanceof HTMLInputElement && authSettingsIP) {
  authEnabledCheckbox.addEventListener('change', function () {
    authSettingsIP.style.display = this.checked ? 'block' : 'none';
  });
}

const loginFilter = document.getElementById('login-filter');
if (loginFilter instanceof HTMLInputElement) {
  loginFilter.addEventListener('input', function () {
    const filter = loginFilter.value.toLowerCase();
    const rows = document.querySelectorAll<HTMLElement>('.login-row');
    let count = 0;
    rows.forEach((row) => {
      const match = row.textContent.toLowerCase().includes(filter);
      row.style.display = match ? '' : 'none';
      if (match) count++;
    });
    const loginCount = document.getElementById('login-count');
    if (loginCount) loginCount.textContent = `Showing ${count} entries`;
  });
}

const sortDirection: Record<number, boolean> = {};
function sortTable(colIndex: number) {
  const tbody = document.getElementById('login-tbody');
  if (!tbody) return;
  const rows = Array.from(tbody.querySelectorAll('tr'));
  sortDirection[colIndex] = !sortDirection[colIndex];
  const dir = sortDirection[colIndex] ? 1 : -1;
  rows.sort(
    (a, b) =>
      (a.cells[colIndex]?.textContent ?? '')
        .trim()
        .localeCompare((b.cells[colIndex]?.textContent ?? '').trim()) * dir,
  );
  rows.forEach((row) => tbody.appendChild(row));
}

for (const button of document.querySelectorAll<HTMLButtonElement>('[data-sort-logins]')) {
  button.addEventListener('click', () => sortTable(Number(button.dataset.sortLogins)));
}
