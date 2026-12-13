// Runs web/app.js against a minimal fake DOM and fails on any runtime error.
// Usage: node smoke.js STATE.json INFO.json   (driven by tests/test_web.py)
const fs = require('fs');
const STATE = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const INFO = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const errors = [];
function fakeEl(tag) {
  const kids = [];
  const ds = {};
  const cl = new Set();
  const attrs = {};
  const listeners = {};
  const el = {
    _attrs: attrs, _fire: (t) => (listeners[t] || []).forEach((f) => f({ target: el, preventDefault() {} })),
    tagName: tag, children: kids, dataset: ds, style: {}, _text: '', _html: '',
    get textContent() { return this._text; }, set textContent(v) { this._text = String(v); },
    get innerHTML() { return this._html; }, set innerHTML(v) { this._html = String(v); kids.length = 0; },
    get firstChild() { return kids[0] || fakeEl('x'); },
    classList: { add: (c) => cl.add(c), remove: (c) => cl.delete(c), toggle: (c, f) => (f === undefined ? (cl.has(c) ? cl.delete(c) : cl.add(c)) : f ? cl.add(c) : cl.delete(c)), contains: (c) => cl.has(c) },
    className: '', width: 0, height: 0, clientWidth: 1200, value: '', title: '', type: '', colSpan: 1, files: [],
    append: (...a) => kids.push(...a), after: () => {}, remove: () => {}, insertAdjacentHTML: () => {},
    setAttribute: (k, v) => { attrs[k] = v; }, getAttribute: (k) => attrs[k] || (k === 'height' ? '240' : null), removeAttribute: () => {},
    addEventListener: (t, f) => { (listeners[t] ||= []).push(f); }, scrollIntoView: () => {}, focus: () => {}, click: () => {}, showModal: () => {}, close: () => {},
    closest: () => null, querySelector: (s) => (s === 'canvas' ? (el._cv ||= canvas()) : s === '.sim-note' ? null : fakeEl('q')), querySelectorAll: () => [],
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 20 }),
    getContext: () => ctxProxy,
  };
  return el;
}
const ctxProxy = new Proxy({}, { get: (t, k) => (k === 'measureText' ? (s) => ({ width: String(s).length * 6 }) : k in t ? t[k] : () => {}), set: (t, k, v) => { t[k] = v; return true; } });
// Like a real <canvas>: the height property and the height attribute are the same value.
const canvases = [];
function canvas() {
  const c = fakeEl('canvas');
  c._attrs.height = '230';
  Object.defineProperty(c, 'height', { get: () => Number(c._attrs.height), set: (v) => { c._attrs.height = String(v); } });
  canvases.push(c);
  return c;
}
const els = {};
global.document = {
  getElementById: (id) => (els[id] ||= Object.assign(fakeEl('div'), { id })),
  createElement: (t) => fakeEl(t), createTextNode: (t) => ({ t }), createDocumentFragment: () => fakeEl('frag'),
  documentElement: Object.assign(fakeEl('html'), { dataset: { theme: 'dark' } }),
  addEventListener: () => {},
};
global.window = { devicePixelRatio: 2, innerWidth: 1400, innerHeight: 900, addEventListener: () => {} };
global.getComputedStyle = () => ({ getPropertyValue: (n) => '#123456' });
global.localStorage = { getItem: () => null, setItem: () => {} };
global.matchMedia = () => ({ matches: false });
global.CSS = { escape: (s) => s };
global.setTimeout = (f, ms) => 0; global.clearTimeout = () => {};
global.fetch = async (url) => ({ ok: true, json: async () => (String(url).startsWith('/api/info') ? INFO : STATE) });
process.on('unhandledRejection', (e) => { errors.push(e); });
const src = fs.readFileSync(require('path').join(__dirname, '..', '..', 'chronoscope', 'web', 'app.js'), 'utf8');
try { eval(src); } catch (e) { errors.push(e); }
setImmediate(() => setImmediate(() => {
  if (errors.length) { console.error('ERRORS', errors); process.exit(1); }
  // Render twice more (theme switch re-renders): chart heights must not grow on a HiDPI screen.
  const before = canvases.map((c) => c.style.height);
  els.themeBtn._fire('click'); els.themeBtn._fire('click');
  const after = canvases.map((c) => c.style.height);
  if (!canvases.length || JSON.stringify(before) !== JSON.stringify(after)) {
    console.error('canvas height changed between renders', before, after); process.exit(1);
  }
  const f = els.findings; const k = els.kpis;
  console.log('ok; findings cards', f ? f.children.length : '?', 'kpis', k ? k.children.length : '?', 'score', els.score && els.score.textContent, 'rows', els.thrSub && els.thrSub.textContent, 'tl', els.tlSub && els.tlSub.textContent);
}));
