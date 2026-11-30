// AUTO-MODE: local downloads can be picked, and live waveforms do not turn unseparated audio into silence.
// node tools/check_autodj_library.js
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const html = fs.readFileSync(require('node:path').join(__dirname, '../autodj.html'), 'utf8');
function between(start, end) { return html.slice(html.indexOf(start), html.indexOf(end, html.indexOf(start))); }
const context = vm.createContext({
  Uint8Array, Math, Number, Set, Map,
  D: [{ uuid: 'download', live: 'test', playing: true, info: {}, t: 0, rate: 1, gains: [1, 1, 1], peaks: { rate: 1 } }, {}],
  SD: { k: 2, uuid: 'scratch', live: 'test' }, GI: { V: 0, D: 1, B: 2 },
  b64: s => new Uint8Array(Buffer.from(s, 'base64')),
  envAt: e => [0, e.rms ? Math.max(...e.rms) / 255 : 0.6],
});
vm.runInContext(between('function livePeaks(', 'async function prepareDeck(') + between('function soundOf(', '// a gap coming'), context);
const pack = xs => Buffer.from(xs).toString('base64');
const chunk = (from, xs, extra = {}) => ({ deck: 0, uuid: 'download', rate: 1, from, length: 4,
  stems: Object.fromEntries(['vocals', 'drums', 'other', 'bass'].map(k => [k, { max: pack(xs), rms: pack(xs) }])), ranges: [[0, 1]], ...extra });
context.livePeaks(chunk(0, [80, 100]));
context.livePeaks(chunk(2, [120, 140]));
assert.deepEqual([...context.D[0].stems.V.max], [80, 100, 120, 140]);
assert.deepEqual([...context.D[0].stems.B.max], [80, 100, 120, 140]);
assert.equal(context.D[0].stems.B.rms[0], Math.floor(Math.hypot(80, 80)));
context.livePeaks(chunk(0, [0], { uuid: 'old-song' }));
assert.equal(context.D[0].stems.V.max[0], 80);
assert.equal(context.soundOf(0, 3), 0.6, 'unseparated lookahead uses the mix');
assert.ok(context.soundOf(0, 0.5) > 0.6, 'separated audio uses its stem levels');
context.livePeaks(chunk(0, [50], { deck: 2, uuid: 'scratch' }));
assert.equal(context.SD.stems.V.max[0], 50);

const items = [
  { uuid: 'missing', title: 'A missing file', playable: false },
  { uuid: 'download', title: 'B downloaded song', playable: true, bpm: 120 },
  { uuid: 'saved', title: 'C saved stems', playable: true, stem: 'done', bpm: 120 },
];
let buttons = [], picked = null;
const ul = {
  innerHTML: '', querySelector: () => null,
  querySelectorAll(selector) {
    if (selector !== 'button[data-u]') return [];
    buttons = [...this.innerHTML.matchAll(/<button type="button" data-u="([^"]+)"([^>]*)>/g)].map(m => ({ dataset: { u: m[1] }, attrs: m[2] }));
    return buttons;
  },
};
const up = {}, tabs = { querySelectorAll: () => [] }, el = { querySelector: s => ({ '.up': up, '.sort': tabs, ul })[s] };
Object.assign(context, {
  LIB: { items: [items], filter: [''], sort: [{ by: 'title', dir: 1 }], seen: ['||3'] },
  S: { master: 0 }, SORTS: [], LMV: 0, PARAMS: { bpmRange: 0.05 }, window: {},
  $: () => ({ querySelector: () => el }), esc: s => String(s), keyOf: () => null,
  libCompare: () => (a, b) => a.title.localeCompare(b.title), pickNext: (k, it) => { picked = it.uuid; },
});
context.D[0] = {};
vm.runInContext(between('function renderLib(k)', 'function pickNext('), context);
context.renderLib(0);
assert.deepEqual(buttons.map(b => b.dataset.u), ['download', 'saved', 'missing']);
assert.equal(buttons[0].attrs, '', 'downloaded song is enabled without saved stems');
buttons[0].onclick(); assert.equal(picked, 'download');
assert.match(buttons[2].attrs, /aria-disabled="true"/);
picked = null; buttons[2].onclick(); assert.equal(picked, null);
const shared = fs.readFileSync(require('node:path').join(__dirname, '../autodj_shared.js'), 'utf8');
let rejected = 0, released = 0, failure = '';
Object.assign(context, { X: { begun: { rej: () => rejected++ }, wait: () => released++ },
  D: [{ loaded: { rej: () => rejected++ } }, {}], say: () => {}, fail: m => { failure = m; }, stage: () => {} });
vm.runInContext(shared.slice(shared.indexOf('function exportFailed('), shared.indexOf('function startDialog(')), context);
context.exportFailed('Separation failed');
assert.equal(context.X.cancelled, true);
assert.equal(rejected, 2);
assert.equal(released, 1);
assert.equal(context.X.begun, null);
assert.equal(context.X.wait, null);
assert.equal(context.D[0].loaded, null);
assert.equal(failure, 'Separation failed');
console.log('PASS: downloaded-song selection, missing audio, live peak chunks, scratch peaks and silence detection');
