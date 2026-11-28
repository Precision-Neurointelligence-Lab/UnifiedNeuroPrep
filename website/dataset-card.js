// Shared dataset card renderer for the Home bubble cards and the Datasets
// catalog, so both always show the same content. Input: one entry of
// dataset-counts.js ({ name, subjects, about, children? }) and its optional
// dataset-details.js entry (schema in the header of dataset-details.js).
// Fields that are missing are not shown.
(function () {
  const ACCESS = ['open', 'registration', 'application'];
  const CATEGORY = {
    'healthy-lifespan': 'Healthy lifespan',
    'development': 'Development',
    'aging-dementia': 'Aging and dementia',
    'psychiatric': 'Psychiatric',
    'neurological': 'Neurological',
    'clinical-other': 'Other clinical'
  };

  const safeUrl = url => (typeof url === 'string' && /^https?:\/\//i.test(url) ? url : '');
  const sitesOf = detail => (detail && Number(detail.sites) > 1 ? Number(detail.sites) : 0);
  const accessOf = detail => String((detail && detail.source && detail.source.access) || '').toLowerCase();
  const categoryLabel = slug => CATEGORY[slug] || String(slug || '');

  function title(item, detail) {
    const sites = sitesOf(detail);
    return item.name + ' · ' + item.subjects.toLocaleString() + ' subjects' +
      (sites ? ' · ' + sites.toLocaleString() + ' sites' : '') +
      (item.counted === false ? ' · not counted' : '');
  }

  function maker(doc) {
    return (tag, cls, text) => {
      const node = doc.createElement(tag);
      if (cls) node.className = cls;
      if (text != null) node.textContent = text;
      return node;
    };
  }

  function accessBadge(detail, doc) {
    const access = accessOf(detail);
    if (!access) return null;
    return maker(doc)('span', 'dataset-access' + (ACCESS.indexOf(access) >= 0 ? ' ' + access : ''), access);
  }

  // Design, Groups, Treatment, Ages, Overlap, Parts, Known issues, Source, Paper as a <dl>;
  // null when the dataset has none of them.
  // What UnifiedNeuroPrep can run on the modalities the source provides (whether or not the atlas
  // processed them). MRI routes other than sMRI need the T1w of the same visit.
  const NOT_COVERED = ['ASL', 'MEG', 'PET'];
  // A card may set `routes` itself when the source anatomy is unusual (e.g. a synthetic T1 map used as T1w).
  function routesOf(detail) {
    detail = detail || {};
    if (Array.isArray(detail.routes)) return { routes: detail.routes.slice(), notCovered: NOT_COVERED.filter(m => (detail.modalities || []).includes(m)) };
    let mods = Array.isArray(detail.modalities) ? detail.modalities.slice() : [];
    if (!mods.length && Array.isArray(detail.parts)) {
      detail.parts.forEach(part => (part.modalities || []).forEach(m => { if (!mods.includes(m)) mods.push(m); }));
    }
    if (!mods.length) return null;
    const has = m => mods.includes(m);
    const t1 = has('T1w');
    const routes = [];
    if (t1) routes.push('sMRI');
    if (t1 && has('rest fMRI')) routes.push('resting fMRI');
    else if (t1 && has('task fMRI')) routes.push('task fMRI preprocessing');
    if (t1 && has('DWI')) routes.push('DWI');
    if (has('EEG')) routes.push('EEG');
    if (t1 && has('FLAIR')) routes.push('FLAIR / WMH');
    return { routes: routes, notCovered: NOT_COVERED.filter(has) };
  }
  function routesText(detail) {
    const r = routesOf(detail);
    if (!r || (!r.routes.length && !r.notCovered.length)) return '';
    const text = r.routes.length ? r.routes.join(' · ') : 'none of the current routes';
    return text + (r.notCovered.length ? ' (not covered: ' + r.notCovered.join(', ') + ')' : '');
  }

  function buildFacts(item, detail, doc) {
    doc = doc || document;
    detail = detail || {};
    const el = maker(doc);
    const link = ref => {
      const url = safeUrl(ref.url);
      if (!url) return el('span', '', ref.label || '');
      const a = el('a', '', ref.label || url);
      a.href = url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      return a;
    };
    const facts = el('dl', 'dataset-sheet-facts');
    const row = (label, value) => {
      if (value == null || value === '') return;
      facts.appendChild(el('dt', '', label));
      const dd = el('dd');
      if (typeof value === 'string') dd.textContent = value;
      else dd.appendChild(value);
      facts.appendChild(dd);
    };
    row('Design', detail.design);
    row('Groups', detail.groups);
    row('Treatment', detail.treatment);
    row('Ages', detail.ages);
    row('Overlap', detail.overlap);   // the same people in another entry (dataset-counts.js rule 9)
    row('UnifiedNeuroPrep routes', routesText(detail));
    if (Array.isArray(detail.parts) && detail.parts.length) {
      const list = el('ul', 'dataset-parts');
      detail.parts.forEach(part => {
        const li = el('li', '', part.name + ' ');
        li.appendChild(el('b', '', Number(part.subjects).toLocaleString()));
        list.appendChild(li);
      });
      row('Parts', list);
    }
    if (Array.isArray(detail.issues) && detail.issues.length) {
      const list = el('ul', 'dataset-issues');
      detail.issues.forEach(text => list.appendChild(el('li', '', text)));
      row('Known issues', list);
    }
    if (detail.source && (detail.source.label || safeUrl(detail.source.url))) {
      const wrap = el('span');
      wrap.appendChild(link(detail.source));
      const badge = accessBadge(detail, doc);
      if (badge) wrap.appendChild(badge);
      row('Source', wrap);
    }
    if (detail.paper && (detail.paper.label || safeUrl(detail.paper.url))) row('Paper', link(detail.paper));
    return facts.childNodes.length ? facts : null;
  }

  // URL-safe id of a dataset name (also the #ds-<slug> anchor on datasets.html).
  const slug = name => String(name || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

  // Action row: an optional link (e.g. "Open in catalog"); null when there is nothing to show.
  // options = { href, hrefLabel }
  function actions(item, detail, doc, options) {
    doc = doc || document;
    options = options || {};
    if (!options.href) return null;
    const el = maker(doc);
    const row = el('div', 'dataset-actions');
    const a = el('a', 'dataset-action', options.hrefLabel || 'Open');
    a.href = options.href;
    row.appendChild(a);
    return row;
  }

  // Full card: title line, the one-line about, then the facts.
  function build(item, detail, doc, options) {
    doc = doc || document;
    options = options || {};
    const el = maker(doc);
    const body = doc.createDocumentFragment();
    const head = el(options.titleTag || 'h3', 'dataset-sheet-title', title(item, detail));
    if (options.titleId) head.id = options.titleId;
    body.appendChild(head);
    if (item.about) body.appendChild(el('p', 'dataset-sheet-about', item.about));
    const facts = buildFacts(item, detail, doc);
    if (facts) body.appendChild(facts);
    const acts = options.actions && actions(item, detail, doc, options.actions);
    if (acts) body.appendChild(acts);
    return body;
  }

  window.UNPDatasetCard = { build, buildFacts, actions, routesOf, routesText, slug, title, accessBadge, sitesOf, accessOf, categoryLabel,
    ACCESS, CATEGORY };
})();
