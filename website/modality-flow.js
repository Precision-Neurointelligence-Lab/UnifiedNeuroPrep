// Home modality carousel: the current card sits in the middle, two cards on
// each side are angled and smaller. Arrows, dots, side-card clicks and
// arrow keys move it; it also advances on a timer and pauses on hover/focus.
(function () {
  const root = document.getElementById('modality-flow');
  if (!root) return;
  const cards = Array.from(root.querySelectorAll('.mflow-card'));
  const dots = root.querySelector('.mflow-dots');
  const n = cards.length;
  let index = 0;
  let timer = null;
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  dots.innerHTML = cards.map((card, i) =>
    '<button type="button" aria-label="Show ' + card.querySelector('b').textContent +
    '" data-slide="' + i + '"></button>').join('');

  const lastOffset = cards.map(() => null);

  function render() {
    cards.forEach((card, i) => {
      let offset = (i - index + n) % n;
      if (offset > n / 2) offset -= n;
      // A card wrapping from one end to the other jumps instead of sliding behind the rest.
      const wraps = lastOffset[i] !== null && Math.abs(offset - lastOffset[i]) > 2;
      card.classList.toggle('jump', wraps);
      if (wraps) void card.offsetWidth;
      lastOffset[i] = offset;
      card.dataset.pos = offset === 0 ? 'center' : offset === -1 ? 'left' :
        offset === 1 ? 'right' : offset < 0 ? 'far-left' : 'far-right';
      const active = offset === 0;
      card.tabIndex = active ? 0 : -1;
      card.setAttribute('aria-current', String(active));
    });
    dots.querySelectorAll('button').forEach((dot, i) =>
      dot.setAttribute('aria-current', String(i === index)));
  }

  function show(next) {
    index = (next + n) % n;
    render();
  }

  function stop() {
    clearInterval(timer);
    timer = null;
  }

  function start() {
    stop();
    if (!reduceMotion && !document.hidden) timer = setInterval(() => show(index + 1), 4500);
  }

  root.querySelector('.mflow-nav.prev').addEventListener('click', () => { show(index - 1); start(); });
  root.querySelector('.mflow-nav.next').addEventListener('click', () => { show(index + 1); start(); });
  dots.addEventListener('click', event => {
    const dot = event.target.closest('[data-slide]');
    if (dot) { show(Number(dot.dataset.slide)); start(); }
  });
  // A side card first rotates to the middle; the middle card opens its route.
  cards.forEach((card, i) => card.addEventListener('click', event => {
    if (card.dataset.pos !== 'center') { event.preventDefault(); show(i); start(); }
  }));
  root.addEventListener('keydown', event => {
    if (event.key === 'ArrowLeft') { show(index - 1); start(); }
    if (event.key === 'ArrowRight') { show(index + 1); start(); }
  });
  root.addEventListener('mouseenter', stop);
  root.addEventListener('mouseleave', start);
  root.addEventListener('focusin', stop);
  root.addEventListener('focusout', start);
  document.addEventListener('visibilitychange', start);

  render();
  start();
})();
