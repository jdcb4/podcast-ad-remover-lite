function init() {
  const page = document.querySelector<HTMLElement>('[data-stats-page]');
  if (!page) return;
  let scope = 'mine';
  let period = page.dataset.initialPeriod ?? 'all';
  const render = () => {
    for (const [attribute, selected] of [
      ['scope', scope],
      ['period', period],
    ]) {
      page.querySelectorAll<HTMLElement>(`[data-stats-${attribute}]`).forEach((button) => {
        const active =
          button.dataset[attribute === 'scope' ? 'statsScope' : 'statsPeriod'] === selected;
        button.setAttribute('aria-pressed', String(active));
        button.classList.toggle('btn-primary', active);
        button.classList.toggle('btn-secondary', !active);
      });
    }
    page.querySelectorAll<HTMLElement>('[data-stats-collection]').forEach((panel) => {
      panel.hidden = panel.dataset.statsCollection !== scope;
    });
    page.querySelectorAll<HTMLElement>('[data-stats-history]').forEach((panel) => {
      panel.hidden = panel.dataset.statsHistory !== period;
    });
  };
  page.addEventListener('click', (event) => {
    if (!(event.target instanceof Element)) return;
    const button = event.target.closest<HTMLElement>('[data-stats-scope], [data-stats-period]');
    if (!button || !page.contains(button)) return;
    if (button.dataset.statsScope) scope = button.dataset.statsScope;
    if (button.dataset.statsPeriod) period = button.dataset.statsPeriod;
    render();
  });
  render();
}
init();
