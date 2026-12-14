// AUTO-MODE (autodj.html) and MASHUP (mashup.html): the code both pages share, word for word (served at
// /autodj-shared.js, loaded before each page's own script). Functions here use the page's own globals (D, S, X, …):
// each page defines them. Only functions and constants that do nothing when defined live here.

const $ = id => document.getElementById(id);
const SR = 44100;

const setting = (k, d) => +(q.get(k) ?? SAVED[k] ?? d);

const SECTION_TYPES = ["Verse", "Chorus", "Bridge", "Break", "Instrumental", "Intro", "Outro"];
// (a colour theme may bring its own defaults: --sec-1 … --sec-7, "r, g, b", in SECTION_TYPES order; a song's own picks still win)
// (read again when the theme deals new ones: Color Fills, the "djay-sections" event)
const readSectionColors = () => [[30, 144, 255], [255, 140, 0], [0, 100, 0], [186, 85, 211], [184, 134, 11], [106, 90, 205], [107, 142, 35]].map((c, i) => {
  const m = getComputedStyle(document.documentElement).getPropertyValue(`--sec-${i + 1}`).match(/(\d+)\D+(\d+)\D+(\d+)/);
  return m ? [+m[1], +m[2], +m[3]] : c; });

// (the Gradient theme: each section's second colour, --sec2-1 … --sec2-7; its waveform goes from the one to the other)
const readSectionColors2 = () => [1, 2, 3, 4, 5, 6, 7].map(i => { const m = getComputedStyle(document.documentElement).getPropertyValue(`--sec2-${i}`).match(/(\d+)\D+(\d+)\D+(\d+)/); return m ? [+m[1], +m[2], +m[3]] : null; });

const zf = (z, t) => Math.max(0, Math.min(1, (t - z.start) / Math.max(1e-6, z.end - z.start)));   // (how far into its section)
const mixRGB = (c, c2, f) => { const q = Math.round(f * 48) / 48; return c.map((v, j) => Math.round(v + (c2[j] - v) * q)); };

const KEY_MAJ = ["C", "D♭", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
const KEY_MIN = ["Am", "B♭m", "Bm", "Cm", "C♯m", "Dm", "E♭m", "Em", "Fm", "F♯m", "Gm", "G♯m"];
const CAM = [8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1];
const keyOf = i => (i == null || i < 0 || i > 23) ? null : { name: i & 1 ? KEY_MIN[i >> 1] : KEY_MAJ[i >> 1], camelot: `${CAM[i >> 1]}${i & 1 ? "A" : "B"}` };

const semis = n => `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n)}`;

const GROUP_NAME = { V: "vocals", D: "drums", B: "instrumental", OT: "other", BA: "bass" };
const PARTS = new Set(["OT", "BA"]);

const partOf = (k, g) => { const p = PART[k]; return p && p.uuid === D[k].uuid ? p[g] : 1; };
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const mmss = (t, d = 1) => { const s = Math.round(Math.max(0, t) * 10 ** d) / 10 ** d; const m = Math.floor(s / 60); return `${m}:${(s - m * 60).toFixed(d).padStart(d ? 3 + d : 2, "0")}`; };
// theme colours, read once and kept (reading them each frame made the browser recompute the page's styles); forgotten
// when the theme, the highlight colour or the system's dark mode changes
const CSSC = new Map();
const css = n => { let v = CSSC.get(n); if (v === undefined) { v = getComputedStyle(document.documentElement).getPropertyValue(n).trim(); CSSC.set(n, v); } return v; };

const post = m => window.webkit.messageHandlers.engine.postMessage(m);

const say = h => { $("status").innerHTML = h; };

const fail = t => { $("msg").textContent = t; $("msg").classList.remove("info"); };

const timeAtBeat = (info, x) => {
  const b = info.beats, i = Math.floor(x);
  if (i < 0) return b[0] + x * (b[1] - b[0]);
  if (i >= b.length - 1) return b[b.length - 1] + (x - (b.length - 1)) * (b[b.length - 1] - b[b.length - 2]);
  return b[i] + (x - i) * (b[i + 1] - b[i]);
};

const frameOfBar = (info, bar, beatOff = 0) => Math.round(timeAtBeat(info, barBeat(info, bar) + beatOff) * SR);
const barAt = (info, t) => Math.floor((beatIndexAt(info, t) - info.firstDownBeatIndex) / info.beatsPerBar);

// a filter sweep's cutoffs (Hz), from and to: going out and coming in
const SWEEP = { hpf: { out: [40, 6000], in: [6000, 30] }, lpf: { out: [18000, 150], in: [150, 18000] } };

// an edited plan (an effect dragged longer or changed): the moves from this far ahead (s) are dropped and sent again
const EDIT_LEAD = 1.0;

const OVR = new Map();   // "deck group" → {value, beat (where you set it, on the deck's beats), uuid}
const ovr = (k, g) => { const o = OVR.get(`${k}${g}`); return o && o.uuid === D[k].uuid ? o : null; };

const FADING = new Set(["fade", "hpf", "lpf"]);

const tShow = k => { const dk = D[k]; return dk.playing ? Math.max(0, dk.t - LAG * (dk.rate || 1)) : dk.t; };

const SIL = { floor: 0.03, since: 0, lastFix: 0 }, GI = { V: 0, D: 1, B: 2 };

// where a deck's song goes quiet for good (its mix envelope), in its seconds
function audibleEnd(k) {
  const dk = D[k], p = dk.peaks; if (!dk.info) return 0;
  if (!p || !p.rms) return dk.info.duration;
  if (p.endFor !== dk.uuid) { let i = p.rms.length - 1; while (i > 0 && p.rms[i] / 255 < SIL.floor) i--; p.end = (i + 1) / p.rate; p.endFor = dk.uuid; }
  return p.end;
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

const renderChunk = sec => new Promise(res => { X.wait = res; X.chunk = sec * SR; post({ cmd: "adj.export.render", seconds: sec }); });

function finishExport() {   // (no tracklist sent: the app writes no .txt)
  X.tracklist = exportTracklist();
  const head = `${X.name}\n${"=".repeat(X.name.length)}\n\n`;
  post({ cmd: "adj.export.finish", ...(X.tracklist ? { tracklist: head + X.list.join("\n") + "\n" } : {}) });
}

// the library's sort tabs: playlist order, name, tempo, key (Camelot: 1A 1B 2A …); the active tab again flips it
const SORTS = [["n", "#", "Playlist order"], ["title", "Name", "Name"], ["bpm", "BPM", "Tempo"], ["key", "Key", "Key (Camelot wheel)"]];
const camRank = i => { const c = keyOf(i); return c ? parseInt(c.camelot, 10) * 2 + (c.camelot.endsWith("B") ? 1 : 0) : null; };
const sortVal = (it, by) => by === "title" ? (it.title || "").toLowerCase() : by === "bpm" ? (it.bpm ? +it.bpm : null) : by === "key" ? camRank(it.key) : it.n;

// a folder of playlists heads its own group: "All of <folder>" plays every song of every playlist in it
const plGroup = p => (p.folder ? [...p.path, p.name] : p.path).join(" › ");
const plName = p => (p.folder ? `All of ${p.name} (${p.playlists} playlist${p.playlists === 1 ? "" : "s"})` : p.name);

let AUTOGAIN = true;

function phraseLines(info) { return [...new Set([...(info.lines || []), ...(info.phrases || [])])].sort((a, b) => a - b); }

const cueColor = n => css(`--cue-${((n - 1) % 8) + 1}`);

// a tempo readout that doesn't flicker: smoothed (slowly through small wobbles, fast through a real move), and the shown
// number only moves once the smoothed tempo is 3/4 of a step (0.075 BPM) away from it; a big change (a new song, a
// tempo fader pulled) shows at once
function steadyBpm(dk, v, id) {
  let s = dk.bpmShown;
  if (!s || s.id !== id || Math.abs(v - s.avg) > 1.5) s = dk.bpmShown = { id, avg: v, shown: Math.round(v * 10) / 10 };
  s.avg += (v - s.avg) * (Math.abs(v - s.avg) > 0.25 ? 0.25 : 0.05);   // a real move follows fast; a wobble doesn't
  if (Math.abs(s.avg - s.shown) >= 0.075) s.shown = Math.round(s.avg * 10) / 10;
  return s.shown;
}

// how far from its own tempo a deck plays now (the speed the engine plays it at): "+2.4%"; nothing at its own speed
const speedChip = dk => {
  if (!dk.info || !dk.playing || Math.abs(dk.rate - 1) < 0.0005) return "";
  const pc = (dk.rate - 1) * 100;
  return `<small class="dv" title="Playing ${pc > 0 ? "faster" : "slower"} than its own ${dk.info.bpm.toFixed(1)} BPM">${pc > 0 ? "+" : "−"}${Math.abs(pc).toFixed(1)}%</small>`;
};

// the playhead: a thin red line over the waveform (y … y + h) with a red arrow on its top; when it pulses its top (and
// arrow) goes `ext` px higher, its bottom stays put
function playheadLine(ctx, px, y, h, ext, color) {
  ctx.fillStyle = color; ctx.fillRect(px - 0.5, y - ext, 1, h + ext);
  // two arrows: one stays at the waveform's top (y), one rides the line's top as it pulses (y - ext)
  for (const ty of ext > 0.05 ? [y, y - ext] : [y]) { ctx.beginPath(); ctx.moveTo(px - 5, ty - 6); ctx.lineTo(px + 5, ty - 6); ctx.lineTo(px, ty); ctx.fill(); }
}
const pulseOf = (b, fd, bpb) => {
  if (!PULSE || !(b >= 0)) return 0;
  const n = bpb || 4, i = Math.floor(b), one = (((i - (fd || 0)) % n) + n) % n === 0;
  return (one ? 1 : 0.45) * Math.exp(-5 * (b - i));
};

const fill = (ctx, c) => { ctx.fillStyle = c.name; ctx.globalAlpha = c.a; };

const clamp01 = v => Math.max(0, Math.min(1, v));

// how much of a group a filter lets through, 0..1 (its cutoff on a log scale, 20 Hz–20 kHz): every sweep in rises
// and every sweep out falls, like a fade (a high-pass sweeping out raises its cutoff: less and less gets through)
const passes = f => { const x = clamp01(Math.log(f.f / 20) / Math.log(1000)); return f.hp ? 1 - x : x; };

const FX_TAG = { out: { echo: "ECHO OUT", hpf: "HPF OUT", lpf: "LPF OUT", fade: "FADE OUT", cut: "OUT" }, in: { fade: "FADE IN", hpf: "HPF IN", lpf: "LPF IN", cut: "IN" } };

function envAt(env, rate, t0, t1) {
  let m = 0, r = 0;
  for (let i = Math.max(0, Math.floor(t0 * rate)), e = Math.min(env.max.length - 1, Math.ceil(t1 * rate)); i <= e; i++) { if (env.max[i] > m) m = env.max[i]; if (env.rms && env.rms[i] > r) r = env.rms[i]; }
  return [m / 255, (env.rms ? r : m * 0.6) / 255];
}

const stemAt = (k, x, y) => (STEMHIT[k] || []).find(r => x >= r.x0 && x <= r.x1 && y >= r.y0 && y <= r.y1);
let DRAG = null;

function hitFx(k, x, y) {
  const hs = FXHIT[k] || [], inn = h => x >= h.x0 && x <= h.x1 && y >= h.y0 && y <= h.y1;
  return hs.find(h => h.kind === "edge" && inn(h)) || hs.find(h => h.kind === "tag" && inn(h)) || null;
}
const flagAt = (k, x, y) => GEO[k] && y <= GEO[k].FL + 1 ? (FLAGS[k] || []).find(f => x >= f.x0 && x <= f.x1) : null;

function cvCancel() { if (DRAG && DRAG.type === "fx") Object.assign(DRAG.st, DRAG.orig); DRAG = null; }

const lenText = (beats, bpb) => beats % bpb === 0 ? `${beats / bpb} bar${beats === bpb ? "" : "s"}` : `${+beats.toFixed(2)} beat${beats === 1 ? "" : "s"}`;

const FX_OPTS = { out: [["echo", "Echo out"], ["hpf", "High-pass sweep out"], ["lpf", "Low-pass sweep out"], ["fade", "Fade out"], ["cut", "Cut out (instant)"]],
                  in: [["fade", "Fade in"], ["hpf", "High-pass sweep in"], ["lpf", "Low-pass sweep in"], ["cut", "Straight in (no fade)"]] };

function openMenu(st, x, y) {
  const mn = $("fxmenu"), role = st.value > 0 ? "in" : "out", cur = st.fx || "cut";
  mn.innerHTML = `<div class="hd">${role === "in" ? "Bring in" : "Take out"} · ${esc(GROUP_NAME[st.group])}</div>` +
    FX_OPTS[role].map(([v, t]) => `<button type="button" role="menuitemradio" aria-checked="${v === cur}" data-fx="${v}">${t}</button>`).join("") +
    `<div class="ft">Drag the handle at an effect's end to change its length</div>`;
  mn.hidden = false;
  mn.style.left = `${Math.max(4, Math.min(x, innerWidth - mn.offsetWidth - 8))}px`; mn.style.top = `${Math.max(4, Math.min(y, innerHeight - mn.offsetHeight - 8))}px`;
  mn.querySelectorAll("button").forEach(b => { b.onclick = () => { closeMenu(); changeFx(st, b.dataset.fx); }; });
  const bs = [...mn.querySelectorAll("button")];
  mn.onkeydown = ev => { const i = bs.indexOf(document.activeElement);
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); bs[(i + (ev.key === "ArrowDown" ? 1 : bs.length - 1)) % bs.length].focus(); } };
  (mn.querySelector('[aria-checked="true"]') || bs[0]).focus();
}
function closeMenu() { $("fxmenu").hidden = true; }

function changeFx(st, fx) {
  if (!canEdit(st)) { note("Too late: that effect starts within the next second"); return; }
  const was = { fx: st.fx, fxBars: st.fxBars, echoBeats: st.echoBeats };
  st.fx = fx;
  if (FADING.has(fx) && !st.fxBars) st.fxBars = 1;
  if (fx === "echo" && !st.echoBeats) st.echoBeats = 8;
  if (!canEdit(st)) { Object.assign(st, was); note("Too late for that one: it would start within the next second"); return; }
  requeue();
  note(`${GROUP_NAME[st.group]}: ${FX_OPTS[st.value > 0 ? "in" : "out"].find(o => o[0] === fx)[1].toLowerCase()}`);
}

const s3Line = v => v <= 0.005 ? 0 : 10 ** ((v < 0.5 ? (v - 0.5) * 60 : (v - 0.5) * 12) / 20);   // (TWO DECK's LEVEL knob)
const s3EQ = v => v >= 0.5 ? 10 ** ((v - 0.5) / 0.5 * 6 / 20) : (v / 0.5) ** 2;

const PAD_COLORS = [48, 52, 7, 60, 12, 50, 13, 19];   // (the hot cue pads' colours, as TWO DECK's)

// stem button / pad n: 1-4 on / off (vocals, other, bass, drums), 5-8 that one alone
function raneStem(k, n) {
  if (!D[k].info || n < 1 || n > 8) return;
  const g = PAD_STEMS[(n - 1) % 4];
  if (n <= 4) setStemTo(k, g, !stemIsOn(k, g)); else for (const x of SOLO_STEMS) setStemTo(k, x, x === g);
}
const raneSolo = (k, on) => SOLO_STEMS.every(x => on(x) === (x === "V"));
const raneInst = (k, on) => SOLO_STEMS.every(x => on(x) === (x !== "V"));

function rfxLoad() {
  try { const a = JSON.parse(localStorage.getItem("djay.ddFX") || "null"); if (Array.isArray(a) && a.length >= 2) RFX.fx = a.slice(0, 2).map(d => d.map(f => ({ ...f, on: false }))); } catch (_) {}
  if (!RFX.fx) RFX.fx = [0, 1].map(() => [1, 3, 2].map(type => ({ type, on: false, p1: 0.5, mix: 0.5, st: 15 })));
}

const rfxName = (k, i) => `Deck ${k + 1} ${(RFX_DEF[RFX.fx[k][i].type] || RFX_DEF[0]).name}`;

// Settings ▸ Controllers: what a controller's press or turn works here, highlighted (and its value magnified)
// (hw_highlight.js). This screen shows fewer controls than TWO DECK: the rest light the deck's waveform
function hwShow(d) {
  const H = window.HWHighlight, k = d.deck, a = d.a, v = d.v;
  if (!H || k == null || k > 1) return;
  if ((a === "pad" && v < 0) || (["cue", "bend", "fxPaddle", "stemButton"].includes(a) && v === 0)) return;   // (a release)
  const dq = sel => $(`deck${k}`) && $(`deck${k}`).querySelector(sel);
  const wave = dq(".wv canvas"), time = dq(".tp-time .v"), loopSel = dq(".tp-loop select");
  const fx = kk => $(`fxd${kk}`), filt = $(`fflt${k}`);
  const P = {
    play: [[$("pause")]], loop: [[dq(".tp-loop button")], loopSel], loopHalf: [[loopSel], loopSel], loopDouble: [[loopSel], loopSel], loopTurn: [[loopSel], loopSel],
    lastCue: [[wave], time], acapella: [[wave]], instrumental: [[wave]], stemButton: [[wave]], pad: [[wave], time],
    filter: [[filt], filt && filt.querySelector("[aria-valuetext]")],
    fxArm: [[fx(v < 3 ? 0 : 1)]], fxParam: [[fx(k)]], fxDepth: [[fx(0), fx(1)]], fxBeats: [[fx(k)]], fxPaddle: [[fx(k)]], fxOn: [[fx(k)]], fxSlot: [[fx(k)]],
  }[a];
  if (P) H.touch(P[0], P[1] || null);
}

const PICON = { play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5v15l13-7.5z"/></svg>', pause: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 4h4.5v16H6zM13.5 4H18v16h-4.5z"/></svg>' };

const currentTheme = () => document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");

const excludedNow = u => !!(u && window.LibMarks && LibMarks.isExcluded(u));

// a track list beside the MP3: on unless you turned it off (here or in Settings ▸ Auto mode & Mashup ▸ Export)
function exportTracklist() { try { return localStorage.getItem("djay.exportTracklist") !== "0"; } catch (_) { return true; } }
function exportFailed(message) {
  X.cancelled = true;
  const error = new Error(message), begun = X.begun, wait = X.wait;
  X.begun = null; X.wait = null;
  if (begun) begun.rej(error);
  for (const dk of D) { const pending = dk.loaded; dk.loaded = null; if (pending) pending.rej(error); }
  if (wait) wait();
  say("Export failed"); fail(message); stage("error", "Export failed", esc(message));
}
function startDialog(items, what) {
  return new Promise(res => {
    const d = document.createElement("dialog"); d.className = "xstart";
    const ready = [...items].sort((a, b) => (a.title || "").localeCompare(b.title || ""));
    d.innerHTML = `<h2>Start the export with</h2>
      <label><input type="radio" name="xs" value="r" checked> A random ${what}</label>
      <label><input type="radio" name="xs" value="c"> This ${what}:</label>
      <select aria-label="The first ${what}">${ready.map(it => `<option value="${esc(it.uuid)}">${esc(it.title || "–")}${it.artist ? ` – ${esc(it.artist)}` : ""}</option>`).join("")}</select>
      <label class="xlist"><input type="checkbox"${exportTracklist() ? " checked" : ""}> Include a track list (.txt with time stamps)</label>
      <div class="go"><button type="button" class="no">Cancel</button><button type="button" class="yes primary">Export</button></div>`;
    document.body.appendChild(d);
    const sel = d.querySelector("select"), done = v => { d.close(); d.remove(); res(v); };
    sel.onfocus = sel.onchange = () => { d.querySelector('input[value="c"]').checked = true; };
    d.querySelector(".no").onclick = () => done(null);
    d.querySelector(".yes").onclick = () => { try { localStorage.setItem("djay.exportTracklist", d.querySelector(".xlist input").checked ? "1" : "0"); } catch (_) {} done(d.querySelector('input[value="c"]').checked ? sel.value : ""); };
    d.addEventListener("cancel", () => done(null));
    d.showModal();
  });
}
