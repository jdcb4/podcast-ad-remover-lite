(function () {
  const search = document.getElementById('public-podcast-search');
  const cards = Array.from(document.querySelectorAll<HTMLElement>('.public-podcast-card'));
  const count = document.getElementById('public-podcast-count');
  if (!(search instanceof HTMLInputElement) || !count) return;

  search.addEventListener('input', function () {
    const term = this.value.trim().toLowerCase();
    let visible = 0;
    cards.forEach((card) => {
      const match = !term || (card.dataset.title ?? '').includes(term);
      card.style.display = match ? '' : 'none';
      if (match) visible++;
    });
    count.textContent = visible + ' podcast' + (visible === 1 ? '' : 's');
  });
})();
