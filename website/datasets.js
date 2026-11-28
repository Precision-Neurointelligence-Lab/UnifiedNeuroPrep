// Datasets page: searchable catalog built from dataset-counts.js and
// dataset-details.js, rendered with the shared dataset-card.js.
// Umbrellas (entries with `children`, e.g. OpenNeuro, CoRR, FCON1000) are split:
// every item of their details `parts` becomes its own row "<Umbrella> · <part>".
// An umbrella without details parts stays one row. Rows whose name starts with
// "<Umbrella> " (e.g. "CoRR SWU4") or whose details set `collection` belong to
// that collection for the Collection filter.
(function () {
  const card = window.UNPDatasetCard;
  const MODALITY_ORDER = ['T1w', 'T2w', 'FLAIR', 'rest fMRI', 'task fMRI', 'DWI', 'EEG'];
  const ROUTE_ORDER = ['sMRI', 'resting fMRI', 'task fMRI preprocessing', 'DWI', 'EEG', 'FLAIR / WMH'];
  const PHENOTYPE_ORDER = ['age', 'sex', 'diagnosis', 'cognition'];

  function buildRows(counts, details) {
    details = details || {};
    const umbrellas = counts.filter(item => item.children).map(item => item.name);
    const rows = [];
    counts.forEach(item => {
      const detail = details[item.name] || null;
      const parts = detail && Array.isArray(detail.parts) ? detail.parts.filter(p => p && p.name) : [];
      if (item.children && parts.length) {
        parts.forEach(part => rows.push({
          name: item.name + ' · ' + part.name,
          item: { name: item.name + ' · ' + part.name, subjects: Number(part.subjects) || 0, about: part.about || '' },
          detail: Object.assign({}, part, { parts: undefined }),
          collection: item.name,
          added: part.added || ''
        }));
        return;
      }
      const prefix = umbrellas.find(name => name !== item.name && item.name.indexOf(name + ' ') === 0);
      rows.push({
        name: item.name,
        item: item,
        detail: detail,
        collection: (detail && detail.collection) || (item.children ? item.name : prefix || ''),
        added: item.added || (detail && detail.added) || ''
      });
    });
    rows.forEach(row => {
      const d = row.detail || {};
      const r = card.routesOf(row.detail);
      row.routes = r ? r.routes : [];
      row.age = ageRange(d.ages);
      row.search = normalize([row.name, row.item.about, d.design, d.groups, row.collection,
        (d.parts || []).map(p => p && p.name).join(' '), d.treatment, d.source && d.source.label].filter(Boolean).join(' '));
    });
    return rows;
  }

  function normalize(text) {
    return String(text || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
      .replace(/[\u2010-\u2015]/g, '-').replace(/[\u2018\u2019]/g, "'").toLowerCase();
  }

  const list = value => (Array.isArray(value) ? value : []);

  // Age text on the card ("18–30 y", "4–33 months", "36–90+ y", "9–10 y at baseline") -> { lo, hi } in years.
  // "90+" has no upper bound. Text that cannot be read gives null.
  function ageRange(text) {
    const m = /(\d+(?:\.\d+)?)\s*[\u2010-\u2015-]\s*(\d+(?:\.\d+)?)(\+)?\s*(months?|mo|y)/i.exec(String(text || ''));
    if (!m) return null;
    const scale = /^m/i.test(m[4]) ? 1 / 12 : 1;
    return { lo: Number(m[1]) * scale, hi: m[3] ? Infinity : Number(m[2]) * scale };
  }
  const isSet = value => value != null && value !== '' && !isNaN(Number(value));

  // filter = { q, collection, category, modalities[], routes[], phenotypes[], longitudinal, treatment, multisite, access, min, max,
  //           ageMin, ageMax }
  // Age: a row matches when its age range overlaps [ageMin, ageMax] (years).
  // A row without the field is left out while that filter is active.
  function matches(row, f) {
    const d = row.detail;
    const words = normalize(f.q).split(/\s+/).filter(Boolean);
    if (words.some(word => row.search.indexOf(word) < 0)) return false;
    if (f.collection) {
      if (f.collection === '(none)' ? row.collection : row.collection !== f.collection) return false;
    }
    if (f.min != null && f.min !== '' && row.item.subjects < Number(f.min)) return false;
    if (f.max != null && f.max !== '' && row.item.subjects > Number(f.max)) return false;
    if (isSet(f.ageMin) || isSet(f.ageMax)) {
      const age = row.age || ageRange(d && d.ages);
      if (!age) return false;
      if (isSet(f.ageMin) && age.hi < Number(f.ageMin)) return false;
      if (isSet(f.ageMax) && age.lo > Number(f.ageMax)) return false;
    }
    const needsDetail = f.category || f.access || f.longitudinal || f.treatment || f.multisite ||
      list(f.modalities).length || list(f.routes).length || list(f.phenotypes).length;
    if (!needsDetail) return true;
    if (!d) return false;
    if (f.category && d.category !== f.category) return false;
    if (f.access && card.accessOf(d) !== f.access) return false;
    if (f.longitudinal === 'yes' && d.longitudinal !== true) return false;
    if (f.longitudinal === 'no' && d.longitudinal !== false) return false;
    if (f.treatment === 'yes' && !d.treatment) return false;
    if (f.treatment === 'no' && d.treatment) return false;
    if (f.multisite === 'yes' && !card.sitesOf(d)) return false;
    if (f.multisite === 'no' && card.sitesOf(d)) return false;
    if (list(f.modalities).some(m => list(d.modalities).indexOf(m) < 0)) return false;
    if (list(f.routes).some(r => list(row.routes).indexOf(r) < 0)) return false;
    if (list(f.phenotypes).some(p => list(d.phenotypes).indexOf(p) < 0)) return false;
    return true;
  }

  // Sort modes: subjects (most first), fewest, added (newest first; undated rows last), name.
  function sortRows(rows, mode) {
    const byName = (a, b) => a.name.localeCompare(b.name, 'en', { sensitivity: 'base' });
    const bySubjects = (a, b) => b.item.subjects - a.item.subjects || byName(a, b);
    const compare = {
      name: byName,
      fewest: (a, b) => a.item.subjects - b.item.subjects || byName(a, b),
      added: (a, b) => String(b.added || '').localeCompare(String(a.added || '')) || bySubjects(a, b)
    }[mode] || bySubjects;
    return rows.slice().sort(compare);
  }

  function ordered(values, order) {
    const seen = Array.from(new Set(values.filter(Boolean)));
    return seen.sort((a, b) => {
      const ia = order.indexOf(a), ib = order.indexOf(b);
      if (ia >= 0 || ib >= 0) return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
      return String(a).localeCompare(String(b));
    });
  }

  // Filter options present in the data; a filter without options is hidden.
  function facets(rows) {
    const ds = rows.map(row => row.detail || {});
    return {
      collection: ordered(rows.map(row => row.collection), []),
      category: ordered(ds.map(d => d.category), Object.keys(card.CATEGORY)),
      modalities: ordered([].concat(...ds.map(d => list(d.modalities))), MODALITY_ORDER),
      routes: ordered([].concat(...rows.map(row => list(row.routes))), ROUTE_ORDER),
      phenotypes: ordered([].concat(...ds.map(d => list(d.phenotypes))), PHENOTYPE_ORDER),
      access: ordered(ds.map(d => card.accessOf(d)), card.ACCESS),
      longitudinal: ds.some(d => typeof d.longitudinal === 'boolean'),
      treatment: ds.some(d => d.treatment),
      ages: ds.some(d => ageRange(d.ages)),
      multisite: ds.some(d => Object.keys(d).length)
    };
  }

  window.UNPDatasetCatalog = { buildRows, matches, sortRows, facets, normalize, ageRange };

  const root = document.getElementById('dataset-catalog');
  if (!root || !card) return;
  const rows = buildRows(window.UNP_DATASET_COUNTS || [], window.UNP_DATASET_DETAILS || {});
  const options = facets(rows);
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  let uid = 0;
  const controls = [];

  // Toolbar: search, sort and the result counter.
  const bar = el('div', 'ds-bar');
  const searchLabel = el('label', 'ds-search');
  searchLabel.appendChild(el('span', 'ds-visually-hidden', 'Search datasets'));
  const search = el('input');
  search.type = 'search';
  search.placeholder = 'Search name, design, groups…';
  search.autocomplete = 'off';
  searchLabel.appendChild(search);
  bar.appendChild(searchLabel);
  const sortLabel = el('label', 'ds-sort', 'Sort ');
  const sort = selectOf([['subjects', 'Subjects, most first'], ['fewest', 'Subjects, fewest first'],
    ['added', 'Recently added'], ['name', 'Name A–Z']]);
  sortLabel.appendChild(sort);
  bar.appendChild(sortLabel);
  // Grid / list view toggle.
  const views = el('div', 'ds-view');
  views.setAttribute('role', 'group');
  views.setAttribute('aria-label', 'Layout');
  const viewButtons = [['grid', 'Grid'], ['list', 'List']].map(pair => {
    const button = el('button', 'ds-view-btn', pair[1]);
    button.type = 'button';
    button.setAttribute('data-view', pair[0]);
    button.addEventListener('click', () => { setView(pair[0]); render(); });
    views.appendChild(button);
    return button;
  });
  bar.appendChild(views);
  let view = 'grid';
  function setView(name) {
    view = name === 'list' ? 'list' : 'grid';
    grid.classList.toggle('ds-list', view === 'list');
    viewButtons.forEach(button => button.setAttribute('aria-pressed', String(button.getAttribute('data-view') === view)));
  }
  const counter = el('p', 'ds-count');
  counter.setAttribute('role', 'status');
  counter.setAttribute('aria-live', 'polite');
  bar.appendChild(counter);
  root.appendChild(bar);

  const layout = el('div', 'ds-layout');
  const panel = el('details', 'ds-filters');
  panel.appendChild(el('summary', '', 'Filters'));
  const form = el('div', 'ds-filter-groups');
  panel.appendChild(form);
  layout.appendChild(panel);
  const results = el('div', 'ds-results');
  const grid = el('div', 'ds-grid');
  results.appendChild(grid);
  const empty = el('div', 'ds-empty');
  empty.hidden = true;
  empty.appendChild(el('p', '', 'No datasets match these filters.'));
  results.appendChild(empty);
  layout.appendChild(results);
  root.appendChild(layout);

  function selectOf(pairs) {
    const select = el('select');
    pairs.forEach(pair => {
      const option = el('option', '', pair[1]);
      option.value = pair[0];
      select.appendChild(option);
    });
    select.value = pairs[0][0];
    return select;
  }

  function group(label, control) {
    const box = el('div', 'ds-group');
    const id = 'ds-f' + (++uid);
    const head = el('label', 'ds-group-label', label);
    head.htmlFor = id;
    control.id = id;
    box.appendChild(head);
    box.appendChild(control);
    form.appendChild(box);
    return control;
  }

  // Chip groups fold (closed by default) so the whole filter list fits on screen;
  // the summary shows how many chips are ticked, and a group with ticks opens.
  const folds = [];
  function chips(label, values, text) {
    const fold = el('details', 'ds-fold');
    const summary = el('summary', 'ds-fold-head');
    summary.appendChild(el('span', 'ds-group-label', label));
    const badge = el('span', 'ds-fold-count', '');
    summary.appendChild(badge);
    fold.appendChild(summary);
    const box = el('fieldset', 'ds-group ds-chips');
    box.appendChild(el('legend', 'ds-visually-hidden', label));
    fold.appendChild(box);
    const inputs = values.map(value => {
      const chip = el('label', 'ds-chip');
      const input = el('input');
      input.type = 'checkbox';
      input.value = value;
      chip.appendChild(input);
      chip.appendChild(el('span', '', text ? text(value) : value));
      box.appendChild(chip);
      controls.push(input);
      return input;
    });
    form.appendChild(fold);
    folds.push({ fold, badge, inputs });
    return inputs;
  }
  function syncFolds() {
    folds.forEach(g => {
      const n = g.inputs.filter(input => input.checked).length;
      g.badge.textContent = n ? String(n) : '';
      if (n) g.fold.open = true;
    });
  }

  const anyYesNo = [['', 'Any'], ['yes', 'Yes'], ['no', 'No']];
  const f = {};
  if (options.collection.length) {
    f.collection = group('Collection', selectOf([['', 'Any']].concat(
      options.collection.map(c => [c, c]), [['(none)', 'None (single studies)']])));
  }
  if (options.category.length) {
    f.category = group('Category', selectOf([['', 'Any']].concat(options.category.map(c => [c, card.categoryLabel(c)]))));
  }
  if (options.modalities.length) f.modalities = chips('Modalities', options.modalities);
  if (options.longitudinal) f.longitudinal = group('Longitudinal', selectOf(anyYesNo));
  if (options.treatment) f.treatment = group('Treatment / intervention', selectOf(anyYesNo));
  // Min–max number pair; returns [minInput, maxInput].
  function rangeGroup(label, what, step) {
    const range = el('div', 'ds-range');
    const pair = [el('input'), el('input')];
    [['Minimum ' + what, 'min'], ['Maximum ' + what, 'max']].forEach((spec, i) => {
      const input = pair[i];
      input.type = 'number';
      input.min = '0';
      input.step = step;
      input.inputMode = step === '1' ? 'numeric' : 'decimal';
      input.placeholder = spec[1];
      input.setAttribute('aria-label', spec[0]);
      range.appendChild(input);
      if (i === 0) range.appendChild(el('span', '', '–'));
    });
    const box = el('div', 'ds-group');
    box.appendChild(el('span', 'ds-group-label', label));
    box.appendChild(range);
    form.appendChild(box);
    return pair;
  }
  [f.min, f.max] = rangeGroup('Subjects', 'subjects', '1');
  if (options.ages) [f.ageMin, f.ageMax] = rangeGroup('Age (years)', 'age in years', 'any');
  if (options.phenotypes.length) f.phenotypes = chips('Phenotypes', options.phenotypes);
  const reset = el('button', 'btn ds-reset', 'Reset filters');
  reset.type = 'button';
  form.appendChild(reset);
  const emptyReset = el('button', 'btn', 'Reset filters');
  emptyReset.type = 'button';
  empty.appendChild(emptyReset);

  [search, sort, f.collection, f.category, f.longitudinal, f.treatment, f.multisite, f.access, f.min, f.max, f.ageMin, f.ageMax]
    .filter(Boolean).forEach(control => controls.push(control));
  controls.forEach(control => {
    control.addEventListener('input', render);
    control.addEventListener('change', render);
  });
  function resetAll() {
    controls.forEach(control => {
      if (control.type === 'checkbox') control.checked = false;
      else if (control === sort) control.value = 'subjects';
      else control.value = '';
    });
    openSlug = '';
    render();
  }
  reset.addEventListener('click', resetAll);
  emptyReset.addEventListener('click', resetAll);

  // Open the filter panel by default on wide screens; phones start collapsed.
  panel.open = !(window.matchMedia && window.matchMedia('(max-width: 900px)').matches);

  // One compact card per row; clicking it expands the full shared card.
  rows.forEach(row => {
    const slug = 'ds-' + card.slug(row.name);
    row.slug = slug;
    const article = el('article', 'ds-item');
    article.id = slug;
    const head = el('button', 'ds-item-head');
    head.type = 'button';
    head.setAttribute('aria-expanded', 'false');
    head.setAttribute('aria-controls', slug + '-more');
    head.appendChild(el('span', 'ds-item-name', row.name));
    const sites = card.sitesOf(row.detail);
    head.appendChild(el('span', 'ds-item-meta', row.item.subjects.toLocaleString() + ' subjects' +
      (sites ? ' · ' + sites.toLocaleString() + ' sites' : '') +
      (row.detail && row.detail.ages ? ' · ' + row.detail.ages : '') +
      (row.item.counted === false ? ' · not counted (same people as ' + (row.item.overlap || 'another entry') + ')' : '')));
    if (row.item.about) head.appendChild(el('span', 'ds-item-about', row.item.about));
    const d = row.detail || {};
    const tags = el('span', 'ds-tags');
    if (row.collection && row.collection !== row.name) tags.appendChild(el('span', 'ds-tag ds-tag-collection', row.collection));
    if (d.category) tags.appendChild(el('span', 'ds-tag', card.categoryLabel(d.category)));
    list(d.modalities).forEach(m => tags.appendChild(el('span', 'ds-tag', m)));
    if (d.longitudinal === true) tags.appendChild(el('span', 'ds-tag', 'Longitudinal'));
    if (d.treatment) tags.appendChild(el('span', 'ds-tag', 'Treatment'));
    const badge = card.accessBadge(d, document);
    if (badge) tags.appendChild(badge);
    if (tags.childNodes.length) head.appendChild(tags);
    head.appendChild(el('span', 'ds-item-toggle', ''));
    article.appendChild(head);
    const more = el('div', 'ds-item-more');
    more.id = slug + '-more';
    more.hidden = true;
    article.appendChild(more);
    head.addEventListener('click', () => {
      const open = head.getAttribute('aria-expanded') !== 'true';
      toggle(row, open);
      openSlug = open ? slug : (openSlug === slug ? '' : openSlug);
      syncUrl();
    });
    row.article = article;
    row.head = head;
    row.more = more;
  });

  function toggle(row, open) {
    const head = row.head;
    const more = row.more;
    if (open && !more.childNodes.length) {
      const facts = card.buildFacts(row.item, row.detail, document);
      more.appendChild(facts || el('p', 'ds-item-none', 'No further details yet.'));
    }
    head.setAttribute('aria-expanded', String(open));
    row.article.classList.toggle('open', open);
    more.hidden = !open;
  }

  // The search, filters, sort and layout live in the URL query; an open card is the #ds-<slug> anchor,
  // so a search or a single dataset can be shared as a link.
  let openSlug = '';
  const loc = window.location || { href: '', search: '', hash: '', pathname: '' };
  const canUrl = typeof URLSearchParams !== 'undefined';
  const PARAMS = { q: 'q', collection: 'collection', category: 'category', longitudinal: 'longitudinal', treatment: 'treatment',
    multisite: 'multisite', access: 'access', min: 'min', max: 'max', ageMin: 'agemin', ageMax: 'agemax' };
  function syncUrl() {
    if (!canUrl || !window.history || !window.history.replaceState) return;
    const current = state();
    const params = new URLSearchParams();
    Object.keys(PARAMS).forEach(key => { if (current[key]) params.set(PARAMS[key], current[key]); });
    if (current.modalities.length) params.set('modality', current.modalities.join(','));
    if (current.routes.length) params.set('route', current.routes.join(','));
    if (current.phenotypes.length) params.set('phenotype', current.phenotypes.join(','));
    if (sort.value !== 'subjects') params.set('sort', sort.value);
    if (view !== 'grid') params.set('view', view);
    const query = params.toString();
    window.history.replaceState(null, '', loc.pathname + (query ? '?' + query : '') + (openSlug ? '#' + openSlug : ''));
  }
  function restoreFromUrl() {
    if (!canUrl) { setView('grid'); return; }
    const params = new URLSearchParams(loc.search);
    const setValue = (control, value) => {
      if (!control || value == null) return;
      if (control.tagName === 'SELECT' && !Array.from(control.options || control.childNodes || []).some(o => o.value === value)) return;
      control.value = value;
    };
    setValue(search, params.get('q'));
    setValue(f.collection, params.get('collection'));
    setValue(f.category, params.get('category'));
    setValue(f.longitudinal, params.get('longitudinal'));
    setValue(f.treatment, params.get('treatment'));
    setValue(f.multisite, params.get('multisite'));
    setValue(f.access, params.get('access'));
    setValue(f.min, params.get('min'));
    setValue(f.max, params.get('max'));
    setValue(f.ageMin, params.get('agemin'));
    setValue(f.ageMax, params.get('agemax'));
    setValue(sort, params.get('sort'));
    const tick = (inputs, value) => {
      const wanted = String(value || '').split(',').filter(Boolean);
      (inputs || []).forEach(input => { input.checked = wanted.indexOf(input.value) >= 0; });
    };
    tick(f.modalities, params.get('modality'));
    tick(f.routes, params.get('route'));
    tick(f.phenotypes, params.get('phenotype'));
    setView(params.get('view'));
    openSlug = decodeURIComponent((loc.hash || '').slice(1));
  }

  function state() {
    const checked = inputs => (inputs || []).filter(input => input.checked).map(input => input.value);
    const value = control => (control ? control.value : '');
    return {
      q: search.value, collection: value(f.collection), category: value(f.category),
      longitudinal: value(f.longitudinal), treatment: value(f.treatment), multisite: value(f.multisite), access: value(f.access),
      min: f.min.value, max: f.max.value, ageMin: value(f.ageMin), ageMax: value(f.ageMax), modalities: checked(f.modalities), routes: checked(f.routes), phenotypes: checked(f.phenotypes)
    };
  }

  function render() {
    syncFolds();
    const current = state();
    const shown = sortRows(rows.filter(row => matches(row, current)), sort.value);
    grid.textContent = '';
    shown.forEach(row => grid.appendChild(row.article));
    // entries with counted: false (the same people as another entry) are listed but not counted
    const counted = shown.filter(row => row.item.counted !== false);
    const subjects = counted.reduce((sum, row) => sum + row.item.subjects, 0);
    counter.textContent = counted.length.toLocaleString() + (counted.length === 1 ? ' dataset' : ' datasets') +
      ' · ' + subjects.toLocaleString() + ' subjects';
    empty.hidden = shown.length > 0;
    syncUrl();
  }
  restoreFromUrl();
  render();
  // A shared #ds-<slug> link opens and shows that dataset, even when the filters hide it.
  if (openSlug) {
    let target = rows.find(row => row.slug === openSlug);
    if (target && grid.childNodes && Array.prototype.indexOf.call(grid.childNodes, target.article) < 0) {
      resetAll();
      openSlug = target.slug;
    }
    if (target) {
      toggle(target, true);
      syncUrl();
      target.article.scrollIntoView({ block: 'start' });
    } else {
      openSlug = '';
      syncUrl();
    }
  }
})();
