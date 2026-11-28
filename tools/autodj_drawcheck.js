// AUTO-MODE: are the transition notes and automation drawn where the engine plays them? autodj.html's own functions
// (pulled out of the page and autodj_shared.js) on real plans: the volume lines and stem lanes drawn vs the level the
// moves it sends give each stem (B's on its locked beats), sweeps' and echoes' places. Usage: node tools/autodj_drawcheck.js autodj.html plans.json
// (plans: tools/autodj_plans.py). The audio side (playheads, a cut and a stem in, against the sound): mixcheck --visual.
const fs = require("fs"), path = require("path");
const html = fs.readFileSync(process.argv[2], "utf8");
const src = "\n" + fs.readFileSync(path.join(path.dirname(process.argv[2]), "autodj_shared.js"), "utf8") + "\n" +
  html.match(/<script>([\s\S]*?)<\/script>/g).map(s => s.slice(8, -9)).sort((a, b) => b.length - a.length)[0];
function grab(name) {   // a top-level function or const, whole
  let i = src.search(new RegExp(`\\n(function ${name}\\(|const ${name} = )`));
  if (i < 0) throw new Error("not found " + name); i++;
  let d = 0, q = null, j = i;
  for (; j < src.length; j++) {
    const c = src[j];
    if (q) { if (c === "\\") j++; else if (c === q) q = null; continue; }
    if (c === "/" && src[j + 1] === "/") { const e = src.indexOf("\n", j); if (d === 0 && !src.startsWith("function", i)) { j = e + 1; break; } j = e - 1; continue; }
    if (c === "/" && src[j + 1] === "*") { j = src.indexOf("*/", j) + 1; continue; }
    if (c === '"' || c === "'" || c === "`") { q = c; continue; }
    if ("([{".includes(c)) d++; else if (")]}".includes(c)) { d--; if (d === 0 && src.startsWith("function", i) && c === "}") { j++; break; } }
    else if ((c === ";" || c === "\n") && d === 0 && !src.startsWith("function", i)) { j++; break; }
  }
  return src.slice(i, j);
}
const names = ["beatIndexAt", "timeAtBeat", "barBeat", "frameOfBar", "mulOf", "qOf", "SWEEP", "FADING", "clamp01", "gainMoves", "buildMoves", "fxFrom", "gainAt", "filterAt", "planFor", "masterBarAt", "moveBeat", "levelsPlanned"];
const code = names.map(grab).join("\n");
const SR = 44100, D = [{}, {}], S = { master: 0, plan: null, prev: null }, ovr = () => null;
eval(code.replace(/^const /gm, "var ") + "\nglobalThis.F = { " + names.join(", ") + " };");
const plans = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const R = { gain: [], gainLv: [], sweepA: [], sweepB: [], echo: [], plans: 0, bad: [] };
for (const { O, I, pl } of plans) {
  D[0] = { info: O, rate: 1, uuid: pl.out }; D[1] = { info: I, rate: 1, playing: false, uuid: pl.in }; S.master = 0; S.plan = pl;   // (planFor: the incoming deck holds the plan's song)
  const moves = F.buildMoves(0, 1, pl), mul = F.mulOf(pl), s0 = F.barBeat(O, pl.startOBar), e0 = F.barBeat(I, pl.lock.iBar);
  // the engine: B's beat at A's beat (the cue's lock), B's frames at A's frames
  const bBeat = ab => e0 + (ab - s0) * mul, aBeatAtF = f => F.beatIndexAt(O, f / SR);
  const toDeckFrame = (tgt, af) => tgt === 0 ? af : F.timeAtBeat(I, bBeat(aBeatAtF(af))) * SR;
  R.plans++;
  for (const tgt of [0, 1]) for (const g of ["V", "D", "B"]) {
    const role = tgt === 0 ? "out" : "in", steps = pl.steps.filter(x => x.kind === "gain" && x.deck === role && x.group === g);
    if (!steps.length) continue;
    const mv = moves.filter(x => x.target === tgt && x.group === g && (x.kind === "gain" || x.kind === "echoOut")).map(x => x.kind === "echoOut" ? { at: toDeckFrame(tgt, x.frame + 64), v: 0, n: 1 } : { at: toDeckFrame(tgt, x.frame), v: x.value, n: x.rampFrames }).sort((a, b) => a.at - b.at);
    const engine = df => { let v = role === "out" ? 1 : 0; for (const m of mv) { if (df < m.at) break; const p = Math.min(1, (df - m.at) / m.n); v = v + (m.v - v) * p; if (p < 1) { /* ramp from the previous level */ } } return v; };
    // drawn vs engine, in master bars across the transition (steps of 1/32 bar), away from each move's own short ramp
    const startBar = Math.min(...steps.map(x => x.oBar - (x.fxBars || 1))) - 1, endBar = Math.max(...steps.map(x => x.oBar)) + 2;
    let worst = 0, at = null, worstLv = 0;
    for (let ob = startBar; ob <= endBar; ob += 1 / 32) {
      const ab = F.barBeat(O, ob), af = F.timeAtBeat(O, ab) * SR, df = toDeckFrame(tgt, af);
      if (mv.some(m => m.n < 2000 && df > m.at - 300 && df < m.at + m.n + 300)) continue;   // (a cut's 5 ms ramp)
      const drawn = F.gainAt(steps, role, ob, pl), e = engine(df), d = Math.abs(drawn - e);
      if (d > worst) { worst = d; at = { ob: +ob.toFixed(3), drawn: +drawn.toFixed(3), engine: +e.toFixed(3), fx: steps.map(x => x.fx + "@" + x.oBar) }; }
      // the stem lanes' tint (levelsPlanned), cuts and fades only
      if (steps.every(x => !["hpf", "lpf", "echo"].includes(x.fx))) { const b = tgt === 0 ? ab : bBeat(ab); const lv = F.levelsPlanned(tgt, b)[g]; worstLv = Math.max(worstLv, Math.abs(lv - e)); if (Math.abs(lv - e) > 0.05 && R.bad.length < 6) R.bad.push({ lane: true, title: I.title, g, role, ob: +ob.toFixed(2), lv: +lv.toFixed(3), engine: +e.toFixed(3), steps: steps.map(x => `${x.fx}@${x.oBar}/${x.fxBars || 1}`), cue: pl.cue }); }
    }
    R.gain.push(worst); R.gainLv.push(worstLv);
    if (worst > 0.05 && R.bad.length < 6) R.bad.push({ title: `${O.title} → ${I.title}`, g, role, ...at });
    // sweeps: drawn span [a, L] vs the move's frames
    for (const st of steps.filter(x => x.fx === "hpf" || x.fx === "lpf")) {
      const sw = moves.find(x => x.target === tgt && x.group === g && x.kind === "sweep" && (st.value > 0) === (x.to > x.from) === (x.highPass ? st.value === 0 : st.value > 0) || (x.target === tgt && x.group === g && x.kind === "sweep"));
      if (!sw) continue;
      const a = F.fxFrom(st, pl), drawnStart = F.barBeat(O, a), moveStart = aBeatAtF(sw.frame);
      const endDeckF = toDeckFrame(tgt, sw.frame) + sw.frames, moveEnd = tgt === 0 ? F.beatIndexAt(O, endDeckF / SR) : s0 + (F.beatIndexAt(I, endDeckF / SR) - e0) / mul;
      R.sweepA.push(Math.abs(drawnStart - moveStart)); R.sweepB.push(Math.abs(F.barBeat(O, st.oBar) - moveEnd));
    }
    for (const st of steps.filter(x => x.fx === "echo")) { const m = moves.find(x => x.target === tgt && x.group === g && x.kind === "echoOut"); if (m) R.echo.push(Math.abs(aBeatAtF(m.frame + 64) - F.barBeat(O, st.oBar))); }
  }
}
const q = a => { const s = [...a].sort((x, y) => x - y); return s.length ? `n ${s.length}, median ${s[s.length >> 1].toFixed(4)}, worst ${s[s.length - 1].toFixed(4)}` : "none"; };
console.log(`${R.plans} plans`);
console.log("volume line drawn vs the engine's level (0..1), worst per lane:", q(R.gain));
console.log("stem lanes' tint (levelsPlanned) vs the engine (cuts, fades):", q(R.gainLv));
console.log("sweep start drawn vs sent (beats):", q(R.sweepA), "· sweep end:", q(R.sweepB));
console.log("echo drawn vs sent (beats):", q(R.echo));
console.log(JSON.stringify(R.bad, null, 0));
