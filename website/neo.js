// Neo, the project assistant's mascot in the guided conversation.
// Builds a small inline SVG (no external files) and switches its CSS state:
// idle, thinking, waiting, done, error. Styles and animations live in workbench.css.
(() => {
  const NS = 'http://www.w3.org/2000/svg';
  const STATES = ['idle', 'thinking', 'waiting', 'done', 'error'];
  // Short-lived states return to idle on their own.
  const RETURN_MS = {done: 2600, error: 6000};
  let serial = 0;

  // [tag, attributes, children]; class names are the hooks for the CSS states.
  function spec(gradient) {
    const fill = `url(#${gradient})`;
    return ['svg', {viewBox: '0 0 64 64', class: 'neo-svg', 'aria-hidden': 'true', focusable: 'false'}, [
      ['defs', {}, [
        ['linearGradient', {id: gradient, x1: '0', y1: '0', x2: '0.35', y2: '1'}, [
          ['stop', {offset: '0', class: 'neo-stop-a', 'stop-color': '#168d80'}],
          ['stop', {offset: '1', class: 'neo-stop-b', 'stop-color': '#326ec1'}]
        ]]
      ]],
      ['ellipse', {class: 'neo-shadow', cx: '32', cy: '61', rx: '14', ry: '2'}],
      ['g', {class: 'neo-sparks'}, [
        ['path', {class: 'neo-link', d: 'M21 9 L32 5 L43 9'}],
        ['circle', {class: 'neo-spark s1', cx: '21', cy: '9', r: '2.2'}],
        ['circle', {class: 'neo-spark s2', cx: '32', cy: '5', r: '2.6'}],
        ['circle', {class: 'neo-spark s3', cx: '43', cy: '9', r: '2.2'}]
      ]],
      ['g', {class: 'neo-ask'}, [
        ['circle', {class: 'neo-bubble', cx: '54', cy: '10', r: '7'}],
        ['path', {class: 'neo-q', d: 'M51.7 8.2 Q51.7 5.6 54 5.6 Q56.4 5.6 56.4 7.9 Q56.4 9.5 54.2 10.3 L54.2 11.6'}],
        ['circle', {class: 'neo-q-dot', cx: '54.2', cy: '14.2', r: '1'}]
      ]],
      ['g', {class: 'neo-bob'}, [
        ['g', {class: 'neo-tilt'}, [
          ['ellipse', {class: 'neo-foot', cx: '25', cy: '55.6', rx: '4.2', ry: '2.3'}],
          ['ellipse', {class: 'neo-foot', cx: '39', cy: '55.6', rx: '4.2', ry: '2.3'}],
          ['ellipse', {class: 'neo-arm left', cx: '9.6', cy: '43', rx: '3', ry: '4.4', transform: 'rotate(20 9.6 43)', fill}],
          ['ellipse', {class: 'neo-arm right', cx: '54.4', cy: '43', rx: '3', ry: '4.4', transform: 'rotate(-20 54.4 43)', fill}],
          ['g', {class: 'neo-hand'}, [
            ['ellipse', {class: 'neo-arm raised', cx: '55.2', cy: '29', rx: '3.2', ry: '5', transform: 'rotate(25 55.2 29)', fill}]
          ]],
          // A soft, rounded body with three gentle lobes on top.
          ['path', {class: 'neo-body', fill,
            d: 'M10 37 C8 29 12 21 19 20 C21 14 28 12 32 15 C36 12 43 14 45 20 C52 21 56 29 54 37 C56 46 48 55 38 55 L26 55 C16 55 8 46 10 37 Z'}],
          ['path', {class: 'neo-fold', d: 'M20 25 Q24 22 28 25 M36 23 Q40 20.5 44 24 M32 16.5 L32 21'}],
          ['ellipse', {class: 'neo-cheek', cx: '17.5', cy: '44', rx: '3.4', ry: '2'}],
          ['ellipse', {class: 'neo-cheek', cx: '46.5', cy: '44', rx: '3.4', ry: '2'}],
          ['path', {class: 'neo-brows', d: 'M19.5 30.6 L26.5 28.6 M37.5 28.6 L44.5 30.6'}],
          ['g', {class: 'neo-eyes'}, [
            ['g', {class: 'neo-look'}, [
              ['ellipse', {class: 'neo-eye', cx: '24', cy: '37', rx: '4.6', ry: '5.6'}],
              ['ellipse', {class: 'neo-eye', cx: '40', cy: '37', rx: '4.6', ry: '5.6'}],
              ['circle', {class: 'neo-glint', cx: '25.7', cy: '34.8', r: '1.8'}],
              ['circle', {class: 'neo-glint', cx: '41.7', cy: '34.8', r: '1.8'}],
              ['circle', {class: 'neo-glint small', cx: '22.6', cy: '39.4', r: '0.85'}],
              ['circle', {class: 'neo-glint small', cx: '38.6', cy: '39.4', r: '0.85'}]
            ]]
          ]],
          ['path', {class: 'neo-happy', d: 'M19.6 38.4 Q24 32.6 28.4 38.4 M35.6 38.4 Q40 32.6 44.4 38.4'}],
          ['path', {class: 'neo-mouth smile', d: 'M29 44.2 Q32 47.4 35 44.2'}],
          ['path', {class: 'neo-mouth grin', d: 'M27.8 43.6 Q32 50.4 36.2 43.6 Z'}],
          ['path', {class: 'neo-mouth worry', d: 'M29 46.6 Q32 44.2 35 46.6'}],
          ['path', {class: 'neo-drop', d: 'M51 21 Q53.6 25 53.6 26.6 A2.6 2.6 0 0 1 48.4 26.6 Q48.4 25 51 21 Z'}]
        ]]
      ]]
    ]];
  }

  function build(doc, node) {
    const [tag, attrs, children = []] = node;
    const el = doc.createElementNS(NS, tag);
    for (const [key, val] of Object.entries(attrs)) el.setAttribute(key, val);
    children.forEach(child => el.appendChild(build(doc, child)));
    return el;
  }

  function svg(doc) {
    serial += 1;
    return build(doc, spec('neo-grad-' + serial));
  }

  // Fill an existing placeholder element (for example <span id="neo">) once.
  function mount(el, options = {}) {
    if (!el) return el;
    const doc = el.ownerDocument || document;
    if (!el.classList.contains('neo')) el.classList.add('neo');
    if (options.still) el.classList.add('neo-still');
    el.setAttribute('aria-hidden', 'true');
    if (!el.querySelector || !el.querySelector('svg')) el.appendChild(svg(doc));
    if (!el.dataset || !el.dataset.state) setState(el, 'idle');
    return el;
  }

  function create(options = {}, doc = document) {
    return mount(doc.createElement('span'), options);
  }

  // Small still Neo for the side of an assistant message.
  function avatar(doc = document) {
    const el = create({still: true}, doc);
    el.classList.add('neo-avatar');
    return el;
  }

  function setState(el, state) {
    if (!el) return;
    if (!STATES.includes(state)) state = 'idle';
    if (el._neoTimer) clearTimeout(el._neoTimer);
    el._neoTimer = null;
    STATES.forEach(name => el.classList.remove('neo--' + name));
    el.classList.add('neo--' + state);
    if (el.dataset) el.dataset.state = state;
    if (RETURN_MS[state]) el._neoTimer = setTimeout(() => setState(el, 'idle'), RETURN_MS[state]);
  }

  window.UNPNeo = {STATES, mount, create, avatar, setState};
})();
