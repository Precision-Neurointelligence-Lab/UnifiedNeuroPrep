(function () {
  const data = window.UNP_DATASET_COUNTS || [];
  const details = window.UNP_DATASET_DETAILS || {};
  const card = window.UNPDatasetCard;  // shared renderer from dataset-card.js
  const stage = document.getElementById('dataset-bubbles');
  if (!stage || !data.length) return;

  // camelCase parts of a name (SelfRegulation -> Self, Regulation); short capitals like pSOPT or CogTE stay whole
  const camelParts = text => text.replace(/([a-z]{2})([A-Z][a-z])/g, '$1\u0000$2').split('\u0000');
  // real text width (canvas) in the bubble font: capitals, digits and the bold weight are wider than an estimate
  const canvas = document.createElement('canvas');
  const measure = canvas.getContext ? canvas.getContext('2d') : null;  // none: estimate 0.62 em per letter
  const maxCount = Math.max(...data.map(item => item.subjects));
  const total = window.UNPSubjectTotal ? window.UNPSubjectTotal(data) :
    data.reduce((sum, item) => sum + (item.counted === false ? 0 : item.subjects), 0);
  const tip = document.createElement('div');
  tip.className = 'dataset-tip';
  tip.setAttribute('aria-hidden', 'true');
  let tipNode = null;
  document.getElementById('dataset-count').textContent =
    (window.UNPDatasetTotal ? window.UNPDatasetTotal(data) : data.length).toLocaleString();
  document.getElementById('dataset-subjects').textContent = total.toLocaleString();

  const nodes = data.slice().sort((a, b) => b.subjects - a.subjects).map((item, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'dataset-bubble' + (item.counted === false ? ' uncounted' : '');
    const label = document.createElement('span');
    label.className = 'dataset-bubble-name';
    // A long camelCase word (SelfRegulation) may break before an inner capital: a zero-width space is a break
    // opportunity used only when the word does not fit (screen readers use the aria-label below).
    label.textContent = camelParts(item.name).join('\u200b');
    button.appendChild(label);
    const countType = item.countLabel || (item.source === 'available derivatives' ?
      'subjects with available derivatives' : 'indexed subjects');
    const fullLabel = item.name + ': ' + item.subjects.toLocaleString() + ' ' + countType +
      (item.children ? ' across ' + item.children.length + ' substudies' : '') +
      (item.counted === false ? ' (not counted: the same people as ' + (item.overlap || 'another entry') + ')' : '') +
      (item.about ? '. ' + item.about : '');
    button.setAttribute('aria-label', fullLabel);
    button.style.setProperty('--hue', String([210, 181, 258, 36, 151][index % 5]));
    const minis = [];
    if (item.children) {
      button.classList.add('has-children');
      const largestChild = Math.max(...item.children);
      item.children.forEach(count => {
        const mini = document.createElement('span');
        mini.className = 'dataset-mini';
        mini.setAttribute('aria-hidden', 'true');
        mini.style.width = (3 + 3.4 * Math.sqrt(count / largestChild)).toFixed(1) + 'px';
        mini.style.height = mini.style.width;
        button.appendChild(mini);
        minis.push(mini);
      });
    }
    stage.appendChild(button);
    const node = { item, button, minis, x: 0, y: 0, vx: 0, vy: 0, radius: 0, seed: index * 2.39996 };
    button.addEventListener('mouseenter', () => showTip(node, true));
    button.addEventListener('focus', () => showTip(node, true));
    // Touch screens have no hover: a tap shows the same label.
    button.addEventListener('touchstart', () => showTip(node, true), { passive: true });
    button.addEventListener('mouseleave', hideTip);
    button.addEventListener('blur', hideTip);
    // Click, tap, Enter or Space opens the dataset card; again closes it.
    button.setAttribute('aria-haspopup', 'dialog');
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-controls', 'dataset-sheet');
    button.addEventListener('click', () => {
      if (cardNode === node) closeCard(true);
      else openCard(node);
    });
    return node;
  });
  stage.appendChild(tip);

  // One card at a time, placed over the chart (bottom sheet on phones).
  const host = stage.closest('.dataset-card') || stage.parentNode;
  const sheet = document.createElement('div');
  sheet.className = 'dataset-sheet';
  sheet.id = 'dataset-sheet';
  sheet.setAttribute('role', 'dialog');
  sheet.setAttribute('aria-modal', 'false');
  sheet.setAttribute('aria-labelledby', 'dataset-sheet-title');
  sheet.tabIndex = -1;
  sheet.hidden = true;
  const closeButton = document.createElement('button');
  closeButton.type = 'button';
  closeButton.className = 'dataset-sheet-close';
  closeButton.setAttribute('aria-label', 'Close dataset card');
  closeButton.textContent = '×';
  const sheetBody = document.createElement('div');
  sheetBody.className = 'dataset-sheet-body';
  sheet.appendChild(closeButton);
  sheet.appendChild(sheetBody);
  host.appendChild(sheet);
  let cardNode = null;

  function openCard(node) {
    if (cardNode) cardNode.button.setAttribute('aria-expanded', 'false');
    if (cardNode) cardNode.button.classList.remove('selected');
    cardNode = node;
    hideTip();
    sheetBody.textContent = '';
    if (card) {
      const target = node.item.children ? 'datasets.html?collection=' + encodeURIComponent(node.item.name)
        : 'datasets.html#ds-' + card.slug(node.item.name);
      sheetBody.appendChild(card.build(node.item, details[node.item.name], document, { titleId: 'dataset-sheet-title',
        actions: { href: target, hrefLabel: 'Open in catalog →' } }));
    }
    else sheetBody.textContent = node.item.name;
    // Keep the chosen bubble visible: card on the other half of the panel.
    const hostBox = host.getBoundingClientRect();
    const bubbleBox = node.button.getBoundingClientRect();
    sheet.classList.toggle('at-top', bubbleBox.top + bubbleBox.height / 2 > hostBox.top + hostBox.height / 2);
    node.button.setAttribute('aria-expanded', 'true');
    node.button.classList.add('selected');
    sheet.hidden = false;
    sheet.scrollTop = 0;
    closeButton.focus({ preventScroll: true });
  }

  function closeCard(returnFocus) {
    if (!cardNode) return;
    const node = cardNode;
    cardNode = null;
    sheet.hidden = true;
    node.button.setAttribute('aria-expanded', 'false');
    node.button.classList.remove('selected');
    if (returnFocus) node.button.focus({ preventScroll: true });
  }

  closeButton.addEventListener('click', () => closeCard(true));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && cardNode) {
      event.preventDefault();
      closeCard(sheet.contains(document.activeElement) || document.activeElement === cardNode.button);
    }
  });
  // pointerdown, not click: iOS Safari sends no click to the document for taps on plain areas.
  document.addEventListener('pointerdown', event => {
    if (!cardNode || sheet.contains(event.target)) return;
    if (event.target.closest && event.target.closest('.dataset-bubble')) return;
    closeCard(false);
  });

  function placeTip() {
    if (!tipNode) return;
    const half = tip.offsetWidth / 2;
    const x = Math.max(half + 4, Math.min(width - half - 4, tipNode.x));
    const above = tipNode.y - tipNode.radius - 6;
    tip.classList.toggle('below', above < tip.offsetHeight + 4);
    const y = above < tip.offsetHeight + 4 ? tipNode.y + tipNode.radius + 6 : above;
    tip.style.left = x.toFixed(1) + 'px';
    tip.style.top = y.toFixed(1) + 'px';
  }

  function showTip(node, withAbout) {
    tipNode = node;
    tip.textContent = '';
    const head = document.createElement('b');
    head.textContent = node.item.name + ' · ' + node.item.subjects.toLocaleString() + ' subjects';
    tip.appendChild(head);
    tip.classList.toggle('about', Boolean(withAbout && node.item.about));
    if (withAbout && node.item.about) {
      const line = document.createElement('span');
      line.textContent = node.item.about;
      tip.appendChild(line);
    }
    tip.classList.add('show');
    placeTip();
  }

  function hideTip() {
    tipNode = null;
    tip.classList.remove('show');
  }


  let width = 0;
  let height = 0;
  let paused = false;
  let lastFrame = 0;
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function separate() {
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i], b = nodes[j];
        let dx = b.x - a.x, dy = b.y - a.y;
        let distance = Math.hypot(dx, dy);
        if (distance < 0.01) {
          dx = Math.cos(a.seed - b.seed);
          dy = Math.sin(a.seed - b.seed);
          distance = 1;
        }
        const overlap = a.radius + b.radius + 2 - distance;
        if (overlap > 0) {
          const push = overlap * 0.46 / distance;
          a.x -= dx * push;
          a.y -= dy * push;
          b.x += dx * push;
          b.y += dy * push;
        }
      }
    }
    for (const node of nodes) {
      node.x = Math.max(node.radius + 2, Math.min(width - node.radius - 2, node.x));
      node.y = Math.max(node.radius + 2, Math.min(height - node.radius - 2, node.y));
    }
  }

  function draw() {
    for (const node of nodes) {
      node.button.style.transform = 'translate(' + (node.x - node.radius).toFixed(1) + 'px,' +
        (node.y - node.radius).toFixed(1) + 'px)';
    }
    placeTip();
  }

  function layout() {
    width = stage.clientWidth;
    height = stage.clientHeight;
    const scale = Math.min(1, Math.sqrt(width * height / (540 * 460)));
    nodes.forEach((node, index) => {
      node.radius = (18 + 26 * Math.sqrt(node.item.subjects / maxCount)) * scale;
      node.button.style.width = (node.radius * 2).toFixed(1) + 'px';
      node.button.style.height = (node.radius * 2).toFixed(1) + 'px';
      // Names wrap at spaces or hyphens; shrink the text so the widest word fits, measured in the real font. When a
      // whole word would need a font below 7 px, size for its camelCase parts instead (the label breaks there).
      if (measure && window.getComputedStyle) {
        const style = getComputedStyle(node.button);
        measure.font = style.fontWeight + ' 10px ' + style.fontFamily;
      }
      const room = node.radius * 2 * (node.item.children ? 0.66 : 0.72) - 6;
      const fit = parts => room * 10 / Math.max(...parts.map(word => (measure ? measure.measureText(word).width * 0.975 + 0.5 : word.length * 6.2)));
      const words = node.item.name.split(/[\s-]+/);
      let fitWord = fit(words);
      if (fitWord < 7) fitWord = Math.max(fitWord, fit(words.flatMap(camelParts)));
      node.button.style.fontSize = Math.max(5.5, Math.min(10, node.radius * 0.27, fitWord)).toFixed(1) + 'px';
      node.minis.forEach((mini, i) => {
        const angle = (i / node.minis.length) * Math.PI * 2 - Math.PI / 2;
        const largestChild = Math.max(...node.item.children);
        const size = (3 + 3.4 * Math.sqrt(node.item.children[i] / largestChild)) *
          Math.min(1, node.radius / 30);
        mini.style.width = size.toFixed(1) + 'px';
        mini.style.height = mini.style.width;
        const ring = node.radius * 0.78;
        mini.style.left = (node.radius + ring * Math.cos(angle) - size / 2).toFixed(1) + 'px';
        mini.style.top = (node.radius + ring * Math.sin(angle) - size / 2).toFixed(1) + 'px';
      });
      node.x = width * (0.12 + 0.76 * ((index * 0.61803398875) % 1));
      node.y = height * (0.12 + 0.76 * ((index * 0.75487766625) % 1));
      node.vx = 0;
      node.vy = 0;
    });
    for (let i = 0; i < 150; i++) separate();
    draw();
  }

  function animate(time) {
    requestAnimationFrame(animate);
    if (reduceMotion || paused || cardNode || document.hidden || time - lastFrame < 33) return;
    lastFrame = time;
    nodes.forEach(node => {
      const dx = node.x - width / 2;
      const dy = node.y - height / 2;
      node.vx = (node.vx - dy * 0.00009 - dx * 0.000035 +
        Math.sin(time * 0.00019 + node.seed) * 0.003) * 0.93;
      node.vy = (node.vy + dx * 0.00009 - dy * 0.000035 +
        Math.cos(time * 0.00017 + node.seed) * 0.003) * 0.93;
      node.x += node.vx;
      node.y += node.vy;
    });
    separate();
    draw();
  }

  stage.addEventListener('mouseenter', () => { paused = true; });
  stage.addEventListener('mouseleave', () => { paused = false; });
  stage.addEventListener('focusin', () => { paused = true; });
  stage.addEventListener('focusout', () => { paused = false; });
  window.addEventListener('resize', layout);
  layout();
  // label sizes are measured in the web font: measure again once it has loaded
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(layout);
  if (!reduceMotion) requestAnimationFrame(animate);
})();
