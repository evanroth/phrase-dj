// The controller's lights by action (controller_lights.js, milestone 2) against the Rane note numbers the pages worked
// out before (git HEAD~N's raneLights): for many random deck states, what reaches the Rane (each control lit by what
// it's bound to, as MappingEngine.lights, with controllers/rane_one_mk2.json's defaults) and what the S3 reads must be
// the same. Nothing is played or sent.
//   node tools/check_lights.js [old git revision, default HEAD]
const fs = require("fs"), path = require("path"), { execSync } = require("child_process");
const ROOT = path.join(__dirname, ".."), REV = process.argv[2] || "HEAD";
const profile = JSON.parse(fs.readFileSync(path.join(ROOT, "controllers/rane_one_mk2.json"), "utf8"));
const lightKey = (a, d, v) => `${a}/${d}/${Number.isInteger(v) ? v : v}`;
// MappingEngine.lights with the default bindings: [ch, note] → its state's key
const raneLit = profile.controls.filter(c => c.msg === "note" && c.light !== false && !c.fixed && c.bind && c.bind.action)
  .map(c => ({ ch: c.ch - 1, note: c.num, key: lightKey(c.bind.action, (c.bind.deck || c.deck || 1) - 1, c.bind.v ?? 1) }));

function fnText(src, name) {
  const i = src.indexOf(`function ${name}(`); if (i < 0) throw new Error(`no ${name}`);
  let d = 0, j = src.indexOf("{", i);
  for (; j < src.length; j++) { if (src[j] === "{") d++; else if (src[j] === "}" && --d === 0) break; }
  return src.slice(i, j + 1);
}
let seed = 1;
const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
const pick = a => a[Math.floor(rnd() * a.length)], bool = () => rnd() < 0.5;
// (functions the page calls: an answer fixed by the state and the arguments, whatever order they're asked in)
const hash = s => { let h = 2166136261; for (const c of s) h = Math.imul(h ^ c.charCodeAt(0), 16777619); return h >>> 0; };
let salt = 0;
const memo = f => { const id = Math.floor(rnd() * 1e9); return (...a) => f(hash(`${salt}/${id}/${JSON.stringify(a)}`)); };
const yes = h => h % 2 === 0, bits = h => new Set([1, 2, 3, 4, 5, 6, 7, 8].filter(i => (h >> i) & 1));
const CtlLights = new Function(fs.readFileSync(path.join(ROOT, "controller_lights.js"), "utf8").replace("window.CtlLights =", "return"))();

// a random state for the page's globals (the same for old and new)
function world(page, s3, four) {
  const G = ["V", "B", "D", "OT", "BA"], fx = () => [0, 1, 2].map(() => ({ on: bool(), type: bool() ? "echo" : "" }));
  const info = () => bool() ? { bpm: 120, cues: [1, 2, 3, 4, 5, 6, 7, 8].filter(bool).map(h => ({ hotcue: h })) } : null;
  const deck = () => ({ stemOn: Object.fromEntries(G.map(g => [g, bool()])), playing: bool(), info: info(), sync: bool(), ksync: bool(),
    loop: bool(), loopInAt: bool() ? 1 : null, loopN: pick([1 / 16, 1 / 8, 1 / 4, 1 / 2, 1, 2, 4, 8, 16, 32]), fx: fx() });
  const w = { D: [deck(), deck(), deck(), deck()], PAD_STEMS: ["V", "B", "B", "D"], SOLO_STEMS: ["V", "B", "D"], STEM4: false,
    ROLL_BEATS: [1 / 16, 1 / 8, 1 / 4, 1 / 2, 1, 2, 4, 8], LOOP_BEATS: [1 / 4, 1 / 2, 1, 2, 4, 8, 16, 32] };
  if (bool()) { w.STEM4 = true; w.PAD_STEMS = ["V", "OT", "BA", "D"]; w.SOLO_STEMS = w.PAD_STEMS; }
  if (page === "twodeck") Object.assign(w, {
    CUEHOLD: [0, 1, 2, 3].map(bool), BEND: [0, 1, 2, 3].map(() => pick([null, 0.9, 1.1])), PM: [0, 1, 2, 3].map(() => pick([0, 1, 2, 3, 4])),
    ROLL: [0, 1, 2, 3].map(() => bool() ? {} : null), stemsAre: memo(yes), cuesOf: memo(bits), LIGHTS_SENT: "", LIGHTS_AT: 0,
    CTRL: { name: "x", kind: s3 ? "s3" : "rane" }, DECKS: four ? [0, 1, 2, 3] : [0, 1], fxLive: memo(yes), HP: { pfl: [0, 1, 2, 3].map(bool) }, hpReady: memo(yes) });
  else Object.assign(w, {
    RANE: { name: "x", kind: s3 ? "s3" : "rane", pm: [0, 1].map(() => pick([0, 1, 2, 3, 4])) }, X: { on: false },
    RFX: { fx: [fx(), fx()], paddle: [bool(), bool()] }, rfxLoad() {}, stemIsOn: memo(yes), raneSolo: memo(yes), raneInst: memo(yes),
    SD: { on: bool(), rane: pick([0, 1]), info: info(), cueHeld: bool(), playing: bool(), pfl: bool(), st: Object.fromEntries(G.map(g => [g, bool()])) },
    rfxLive: memo(yes), S3MX: [0, 1, 2, 3].map(() => ({ pfl: bool() })) });
  return w;
}
// run the page's light code in `w`: what it posted
function run(code, entry, w) {
  let got = null;
  const names = Object.keys(w), post = m => { got = m; };
  CtlLights.sent = "";
  new Function(...names, "post", "CtlLights", "performance", "window", `${code}\n${entry}`)(...names.map(n => w[n]), post, CtlLights, { now: () => 0 }, { CtlLights });
  return got;
}
const pages = {
  twodeck: { fns: ["raneLights", "sendLights"], entry: "sendLights(5000);", consts: /^const PAD_COLORS = .*$/m },
  autodj: { fns: ["raneLights"], entry: "raneLights(true);", consts: /^const PAD_COLORS = .*$/m },
  mashup: { fns: ["raneLights"], entry: "raneLights(true);", consts: /^const PAD_COLORS = .*$/m },
};
let bad = 0, n = 0;
for (const [page, P] of Object.entries(pages)) {
  const oldSrc = execSync(`git show ${REV}:${page}.html`, { cwd: ROOT, encoding: "utf8", maxBuffer: 1 << 26 });
  const newSrc = fs.readFileSync(path.join(ROOT, `${page}.html`), "utf8");
  const code = src => src.match(P.consts)[0] + "\n" + P.fns.map(f => fnText(src, f)).join("\n");
  const oldCode = code(oldSrc), newCode = code(newSrc);
  if (!/"dd\.lights", l:/.test(oldCode)) { console.log(`${page}: ${REV} already has lights by action: give an older revision`); process.exit(2); }
  for (let t = 0; t < 4000; t++) {
    const s3 = t % 2 === 1, four = page === "twodeck" && t % 4 >= 2, sd = seed; salt = t;
    const o = run(oldCode, P.entry, world(page, s3, four)); seed = sd;
    const nw = run(newCode, P.entry, world(page, s3, four));
    n++;
    const old = new Map((o ? o.l : []).map(([c, x, v]) => [`${c}/${x}`, v]));
    const st = new Map((nw ? nw.s : []).map(([a, d, v, val]) => [lightKey(a, d, v), val]));
    const diffs = [];
    // the Rane: each lit control of decks 1-2 (FOUR DECK with the S3 also sends decks 3-4: not Rane controls)
    for (const c of raneLit) {
      const want = old.get(`${c.ch}/${c.note}`), got = st.get(c.key);
      if (want !== got) diffs.push(`Rane ch ${c.ch + 1} note ${c.note}: was ${want}, now ${got} (${c.key})`);
    }
    // the S3 (KontrolS3.showLights): what it reads, by the old numbers and the new keys
    if (s3) for (const L of four ? [0, 1, 2, 3] : [0, 1]) {
      const reads = [[`${L}/2`, `sync/${L}/1`], [`${L}/13`, `key/${L}/1`], [`${L}/1`, `cue/${L}/1`],
        ...[0, 7, 11, 12, 13].map((x, i) => [`${4 + L}/${x}`, `padMode/${L}/${i}`]), ...[0, 1, 2, 3, 4, 5, 6, 7].map(i => [`${4 + L}/${20 + i}`, `pad/${L}/${i + 1}`]),
        [`${12 + L}/0`, `fxOn/${L}/1`], [`${12 + L}/1`, `pfl/${L}/1`], ...[0, 1, 2].map(i => [`${8 + L}/${3 * L + i}`, `fxArm/${L}/${3 * L + i}`])];
      for (const [ok, nk] of reads) if ((old.get(ok) ?? 0) !== (st.get(nk) ?? 0)) diffs.push(`S3 deck ${L + 1} ${nk}: was ${old.get(ok)}, now ${st.get(nk)}`);
    }
    if (diffs.length) { bad++; if (bad <= 10) console.log(`${page} #${t}${s3 ? " S3" : ""}${four ? " four" : ""}:\n  ${diffs.slice(0, 6).join("\n  ")}`); }
  }
  console.log(`${page}: checked`);
}
console.log(`${n} states, ${raneLit.length} Rane lights: ${bad ? bad + " DIFFERENT" : "SAME: every light as before"}`);
process.exit(bad ? 1 : 0);
