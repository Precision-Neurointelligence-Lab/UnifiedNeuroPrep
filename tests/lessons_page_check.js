// Node check for website/lessons.js on the real lessons-data.js, with a tiny mock DOM.
// Run by tests/test_lessons_web.py (skipped when node is missing); prints "ok" on success.
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const site = path.join(__dirname, '..', 'website');

class ClassList {
  constructor(node) { this.node = node; }
  get set() { return new Set(String(this.node.className || '').split(/\s+/).filter(Boolean)); }
  contains(name) { return this.set.has(name); }
  add(name) { this.toggle(name, true); }
  remove(name) { this.toggle(name, false); }
  toggle(name, force) {
    const set = this.set;
    const on = force === undefined ? !set.has(name) : !!force;
    if (on) set.add(name); else set.delete(name);
    this.node.className = Array.from(set).join(' ');
    return on;
  }
}

class Node {
  constructor(tag, text) {
    this.tagName = tag ? tag.toUpperCase() : '#text';
    this.childNodes = [];
    this.attributes = {};
    this.listeners = {};
    this.className = '';
    this.hidden = false;
    this.value = '';
    this.checked = false;
    this.classList = new ClassList(this);
    if (text != null) this.text = String(text);
  }
  appendChild(child) {
    if (child.parentNode) child.parentNode.childNodes = child.parentNode.childNodes.filter(c => c !== child);
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  get textContent() { return this.text != null ? this.text : this.childNodes.map(c => c.textContent).join(''); }
  set textContent(value) {
    this.childNodes.forEach(c => { c.parentNode = null; });
    this.childNodes = [];
    this.text = undefined;
    if (value !== '' && value != null) this.appendChild(new Node(null, value));
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return name in this.attributes ? this.attributes[name] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  dispatch(type, extra) {
    const event = Object.assign({ type, target: this, preventDefault() { this.defaultPrevented = true; } }, extra || {});
    (this.listeners[type] || []).forEach(fn => fn(event));
    return event;
  }
  click() { this.dispatch('click'); }
  focus() { focused = this; }
  scrollIntoView() { scrolled = this; }
  walk(fn) { fn(this); this.childNodes.forEach(c => c.walk(fn)); }
  find(pred) { let hit = null; this.walk(n => { if (!hit && pred(n)) hit = n; }); return hit; }
  findAll(pred) { const out = []; this.walk(n => { if (pred(n)) out.push(n); }); return out; }
}

let focused = null;
let scrolled = null;

function load(search, hash) {
  const app = new Node('div');
  app.id = 'lessons-app';
  const doc = new Node('#document');
  doc.getElementById = id => (id === 'lessons-app' ? app : null);
  doc.createElement = tag => new Node(tag);
  doc.createTextNode = text => new Node(null, text);
  const location = { pathname: '/lessons.html', search: search || '', hash: hash || '' };
  const urls = [];
  const win = {
    location,
    history: { replaceState: (s, t, url) => { urls.push(url); } },
    matchMedia: () => ({ matches: false }),
    listeners: {},
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  };
  const context = { window: win, document: doc, URLSearchParams, console };
  vm.createContext(context);
  for (const file of ['lessons-data.js', 'lessons.js']) {
    vm.runInContext(fs.readFileSync(path.join(site, file), 'utf8'), context, { filename: file });
  }
  return { app, doc, win, urls, data: win.UNP_LESSONS, api: win.UNPLessons };
}

const byClass = cls => n => n.classList && n.classList.contains(cls);
const items = app => app.find(byClass('ls-list')).childNodes;
const count = app => app.find(byClass('ds-count')).textContent;
const search = app => app.find(n => n.tagName === 'INPUT' && n.type === 'search');
const chip = (app, value) => app.find(n => n.tagName === 'INPUT' && n.type === 'checkbox' && n.value === value);

// Pure helpers.
{
  const { api, data } = load();
  const total = data.lessons.length;
  assert.ok(total > 200, 'expected the full lesson list');
  const prepared = api.prepare(data);
  const all = { q: '', modalities: [], stages: [] };
  assert.strictEqual(prepared.lessons.filter(l => api.matches(l, all)).length, total);
  const fmri = prepared.lessons.filter(l => api.matches(l, { q: '', modalities: ['fmri'], stages: [] }));
  assert.ok(fmri.length > 0 && fmri.every(l => l.modalities.includes('fmri')));
  const either = prepared.lessons.filter(l => api.matches(l, { q: '', modalities: ['eeg', 'flair'], stages: [] }));
  assert.ok(either.length === prepared.lessons.filter(l => l.modalities.includes('eeg') || l.modalities.includes('flair')).length);
  const both = prepared.lessons.filter(l => api.matches(l, { q: '', modalities: ['dwi'], stages: ['preflight'] }));
  assert.ok(both.length > 0 && both.every(l => l.modalities.includes('dwi') && l.stage === 'preflight'));
  // Words are ANDed in any order, case and accents ignored.
  const words = prepared.lessons.filter(l => api.matches(l, { q: 'SIGPIPE grep', modalities: [], stages: [] }));
  assert.ok(words.length >= 1 && words.every(l => /sigpipe/i.test(l.why + l.fix) && /grep/i.test(l.symptom + l.why + l.fix)));
  assert.strictEqual(prepared.lessons.filter(l => api.matches(l, { q: 'zzzz-not-a-lesson', modalities: [], stages: [] })).length, 0);
  // Facet counts ignore their own facet but apply the others.
  const counts = api.facetCounts(prepared.lessons, { q: '', modalities: ['dwi'], stages: [] });
  assert.strictEqual(counts.modalities.fmri, fmri.length);
  assert.strictEqual(Object.values(counts.stages).reduce((a, b) => a + b, 0),
    prepared.lessons.filter(l => l.modalities.includes('dwi')).length);
  // URL state round trip; unknown values are dropped.
  const known = { modalities: data.modalities.map(p => p[0]), stages: data.stages.map(p => p[0]) };
  const query = api.writeQuery({ q: 'field map', modalities: ['fmri', 'dwi'], stages: ['qc'] });
  assert.deepStrictEqual(JSON.parse(JSON.stringify(api.readQuery(query, known))),
    { q: 'field map', modalities: ['fmri', 'dwi'], stages: ['qc'] });
  assert.deepStrictEqual(JSON.parse(JSON.stringify(api.readQuery('?modality=fmri,bogus&stage=nope', known))),
    { q: '', modalities: ['fmri'], stages: [] });
  assert.strictEqual(api.writeQuery(all), '');
  // Shortening keeps code spans balanced.
  const short = api.shorten('Use `a very long code span that is cut` here and more words follow', 30);
  assert.ok(short.endsWith(' …') && (short.match(/`/g) || []).length % 2 === 0);
}

// Page behaviour.
{
  const { app, doc, win, urls, data } = load();
  const total = data.lessons.length;
  assert.strictEqual(items(app).length, total);
  assert.strictEqual(count(app), total + ' known problems');
  // Lesson text is never parsed as HTML: code spans become <code> nodes.
  const withCode = data.lessons.find(l => l.symptom.includes('`'));
  const article = app.find(n => n.id === 'lesson-' + withCode.id);
  assert.ok(article.find(n => n.tagName === 'H2').find(n => n.tagName === 'CODE'));
  // Search filters, updates the counter and the URL.
  const box = search(app);
  box.value = 'pipefail';
  box.dispatch('input');
  const hits = items(app).length;
  assert.ok(hits > 0 && hits < total);
  assert.strictEqual(count(app), hits + ' of ' + total + ' known problems');
  assert.strictEqual(urls[urls.length - 1], '/lessons.html?q=pipefail');
  assert.ok(app.find(byClass('ls-list')).classList.contains('ls-expand-all'));
  // Chips combine with the search; counts are shown on chips.
  box.value = '';
  box.dispatch('input');
  const stage = chip(app, 'transfer');
  stage.checked = true;
  stage.dispatch('change');
  const transfer = data.lessons.filter(l => l.stage === 'transfer').length;
  assert.strictEqual(items(app).length, transfer);
  assert.strictEqual(urls[urls.length - 1], '/lessons.html?stage=transfer');
  assert.strictEqual(chip(app, 'qc').parentNode.textContent.trim().split(' ').pop(),
    String(data.lessons.filter(l => l.stage === 'qc').length));
  // No match shows the empty state; its reset button restores everything.
  box.value = 'zzzz-not-a-lesson';
  box.dispatch('input');
  const empty = app.find(byClass('ds-empty'));
  assert.strictEqual(items(app).length, 0);
  assert.strictEqual(empty.hidden, false);
  empty.find(n => n.tagName === 'BUTTON').click();
  assert.strictEqual(items(app).length, total);
  assert.strictEqual(stage.checked, false);
  assert.strictEqual(urls[urls.length - 1], '/lessons.html');
  // Show all / Show less on a long lesson, with aria-expanded.
  const longOne = app.find(byClass('ls-more'));
  assert.ok(longOne, 'expected at least one long lesson');
  const item = longOne.parentNode.parentNode;
  longOne.click();
  assert.ok(item.classList.contains('open'));
  assert.strictEqual(longOne.getAttribute('aria-expanded'), 'true');
  assert.strictEqual(longOne.textContent, 'Show less');
  longOne.click();
  assert.strictEqual(longOne.getAttribute('aria-expanded'), 'false');
  // "/" focuses the search box, but not while typing in a field.
  const key = doc.dispatch('keydown', { key: '/', target: { tagName: 'BODY' } });
  assert.strictEqual(focused, box);
  assert.ok(key.defaultPrevented);
  focused = null;
  doc.dispatch('keydown', { key: '/', target: { tagName: 'INPUT' } });
  assert.strictEqual(focused, null);
  // hashchange to a lesson hidden by the filters resets them and opens it.
  stage.checked = true;
  stage.dispatch('change');
  const hidden = data.lessons.find(l => l.stage !== 'transfer' && l.why.length + l.fix.length > 400);
  win.location.hash = '#lesson-' + hidden.id;
  win.listeners.hashchange.forEach(fn => fn());
  assert.strictEqual(items(app).length, total);
  assert.strictEqual(scrolled.id, 'lesson-' + hidden.id);
  assert.ok(scrolled.classList.contains('open') && scrolled.classList.contains('ls-target'));
}

// State restored from a shared URL.
{
  const { app, data } = load('?q=QSIRecon&modality=dwi&stage=preprocessing,qc');
  const expected = data.lessons.filter(l => /qsirecon/i.test([l.symptom, l.why, l.fix, l.ref].join(' ')) &&
    l.modalities.includes('dwi') && ['preprocessing', 'qc'].includes(l.stage)).length;
  assert.ok(expected > 0);
  assert.strictEqual(items(app).length, expected);
  assert.strictEqual(search(app).value, 'QSIRecon');
  assert.ok(chip(app, 'dwi').checked && chip(app, 'qc').checked && !chip(app, 'fmri').checked);
}

console.log('ok');
