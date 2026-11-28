(function () {
  const cards = [
    ['Structural MRI', 'T1w anatomy becomes FreeSurfer regional measures, structural images and an anatomical QC report.', 't1_brain.png'],
    ['Resting fMRI', 'BOLD and T1w become corrected images, regional time series and functional connectivity in the downstream route.', 'bold_raw.png'],
    ['Diffusion MRI', 'QSIPrep corrects the diffusion series; reconstruction and atlas mapping can yield structural connectivity.', 'dwi_ref.png'],
    ['EEG', 'Sensor preprocessing produces spectral measures and flags; specialized routes add ICA and source features.', 'eeg_topo.jpg'],
    ['FLAIR / WMH', 'LST-AI produces lesion probability and masks for anatomical review.', 'flair_wmh.png']
  ];
  let index = 0;
  const dots = document.getElementById('carousel-dots');
  let interval;
  dots.innerHTML = cards.map((card, i) => `<button type="button" aria-label="Show ${card[0]}" data-slide="${i}"></button>`).join('');
  function render() {
    const card = cards[index];
    document.getElementById('carousel-name').textContent = card[0];
    document.getElementById('carousel-text').textContent = card[1];
    document.getElementById('carousel-count').textContent = String(index + 1).padStart(2, '0') + ' / 05';
    const image = document.getElementById('carousel-image');
    image.src = 'assets/case_study/' + card[2];
    image.alt = card[0] + ' example output';
    dots.querySelectorAll('button').forEach((dot, i) => dot.setAttribute('aria-current', String(i === index)));
  }
  function show(next) { index = (next + cards.length) % cards.length; render(); }
  function stop() { clearInterval(interval); }
  function start() {
    stop();
    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches && !document.hidden)
      interval = setInterval(() => show(index + 1), 6000);
  }
  document.getElementById('carousel-prev').addEventListener('click', () => { show(index - 1); start(); });
  document.getElementById('carousel-next').addEventListener('click', () => { show(index + 1); start(); });
  dots.addEventListener('click', event => { const dot = event.target.closest('[data-slide]'); if (dot) { show(Number(dot.dataset.slide)); start(); } });
  const section = document.querySelector('.home-carousel');
  section.addEventListener('mouseenter', stop);
  section.addEventListener('mouseleave', start);
  section.addEventListener('focusin', stop);
  section.addEventListener('focusout', start);
  document.addEventListener('visibilitychange', start);
  render();
  start();
})();
