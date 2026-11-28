// VIDEO's 3D layer (videowave.html?kind=3d): the decks' waveforms, drawn as the waveform layer draws them (drawLane:
// the same stems, colours and random colours), wrapped as a texture on Screen Sampler's 3D models. ?models=<one id>:
// both decks on one model, deck 1 on the top half of its texture and deck 2 on the bottom; ?models=<id>,<id>: deck 1's
// on the first, deck 2's on the second, side by side. Model ids: shape:<name> (the built-in shapes, as Screen
// Sampler's), library:<file> (Screen Sampler's model library), custom:<file> (models you added).
// ?secs=3|6|12|24: how much of the song the texture holds (default 12);
// ?surface=clear|white|black|color|gradient (&scolor=#rrggbb, &scolor2 the gradient's bottom; &salpha its opacity):
// what's between the waveform's peaks; ?scale: the models' size;
// ?grid=1 (&gridop): the models' mesh in thin lines; ?beats=1 (&beatsop): the beat grid under the waveform; ?turn: how fast they turn; ?pulse=1: they swell on each beat, more on the bar's 1; ?rmodel=1&mevery=N: a new
// shape every N beats on the bar's 1 (-1 every phrase, -2 every song).
import * as THREE from "three";
import { OBJLoader } from "three/addons/loaders/OBJLoader.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

const P = new URLSearchParams(location.search);
const SHAPE_DEFAULT = "shape:torusKnot";
const GRIDS = new WeakMap();   // geometry → its grid lines
const FILES_GEOMS = new WeakSet();   // geometries from files (shared, never disposed)
const IDS = (P.get("models") || `${SHAPE_DEFAULT},${SHAPE_DEFAULT}`).split(",").filter(Boolean).slice(0, 2);
const TWO = IDS.length === 2;
const SURFACE = ["clear", "white", "black", "color", "gradient"].includes(P.get("surface")) ? P.get("surface") : "gradient";
const hex = (v, d) => /^#[0-9a-fA-F]{6}$/.test(v || "") ? v : d;
const SCOLOR = hex(P.get("scolor"), "#d6d6d6"), SCOLOR2 = hex(P.get("scolor2"), "#ffffff");   // (a gradient: top to bottom)
const SALPHA = Math.max(0, Math.min(1, +(P.get("salpha") ?? 0.05)));   // the surface's opacity (the waveform stays solid)
const SIZE = Math.max(0.2, Math.min(2, +(P.get("scale") || 1.05)));
const TURN = Math.max(0, Math.min(3, +(P.get("turn") ?? 1)));
const PULSE = P.get("pulse") === "1", RMODEL = P.get("rmodel") === "1", GRID = P.get("grid") === "1";
const op = (k, d) => Math.max(0, Math.min(1, +(P.get(k) ?? d)));
const GRID_OP = op("gridop", 0.3), BEATS = P.get("beats") === "1", BEATS_OP = op("beatsop", 1);
const MEVERY = [1, 4, 8, 16, 32, -1, -2].includes(+P.get("mevery")) ? +P.get("mevery") : 16;
const TEX_SECS = [3, 6, 12, 24].includes(+P.get("secs")) ? +P.get("secs") : 12, TEX_W = 2048, TEX_H = 1024;   // (?secs: the window's length)

// ---- the shapes (as Screen Sampler's VisualizerCanvas3D / customGeometries) ----
function parametric(fn, slices, stacks) {
  const pos = [], uv = [], idx = [], p = new THREE.Vector3();
  for (let i = 0; i <= stacks; i++) for (let j = 0; j <= slices; j++) { fn(j / slices, i / stacks, p); pos.push(p.x, p.y, p.z); uv.push(j / slices, i / stacks); }
  for (let i = 0; i < stacks; i++) for (let j = 0; j < slices; j++) { const a = i * (slices + 1) + j, b = a + slices + 1; idx.push(a, b, a + 1, a + 1, b, b + 1); }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  g.setIndex(idx); g.computeVertexNormals(); return g;
}
const pushed = (g, f) => { const a = g.attributes.position; for (let i = 0; i < a.count; i++) { const k = f(i); a.setXYZ(i, a.getX(i) * k, a.getY(i) * k, a.getZ(i) * k); } g.computeVertexNormals(); return g; };
function tetrakis(r = 1.5) {
  const h = r * 0.4, c = r * 0.7, pos = [], uv = [];
  const cv = [[-c, -c, -c], [c, -c, -c], [c, c, -c], [-c, c, -c], [-c, -c, c], [c, -c, c], [c, c, c], [-c, c, c]];
  [[[0, 0, -c - h], [0, 1, 2, 3]], [[0, 0, c + h], [4, 5, 6, 7]], [[-c - h, 0, 0], [0, 3, 7, 4]], [[c + h, 0, 0], [1, 2, 6, 5]], [[0, -c - h, 0], [0, 1, 5, 4]], [[0, c + h, 0], [2, 3, 7, 6]]]
    .forEach(([apex, v], f) => { for (let i = 0; i < 4; i++) { pos.push(...apex, ...cv[v[i]], ...cv[v[(i + 1) % 4]]); const u0 = (f * 4 + i) / 24; uv.push(u0 + 1 / 48, 1, u0, 0, u0 + 1 / 24, 0); } });
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); g.computeVertexNormals(); return g;
}
const TAU = Math.PI * 2;
const SHAPES = {
  sphere: () => new THREE.SphereGeometry(1.5, 32, 32),
  cube: () => new THREE.BoxGeometry(2, 2, 2),
  cylinder: () => new THREE.CylinderGeometry(1.2, 1.2, 2, 32),
  torus: () => new THREE.TorusGeometry(1.5, 0.5, 16, 48),
  pyramid: () => new THREE.ConeGeometry(1.5, 2.5, 4),
  cone: () => new THREE.ConeGeometry(1.5, 2.5, 32),
  dodecahedron: () => new THREE.DodecahedronGeometry(1.5, 0),
  icosahedron: () => new THREE.IcosahedronGeometry(1.5, 0),
  octahedron: () => new THREE.OctahedronGeometry(1.5, 0),
  tetrahedron: () => new THREE.TetrahedronGeometry(1.5, 0),
  torusKnot: () => new THREE.TorusKnotGeometry(1, 0.4, 100, 16),
  trefoil: () => new THREE.TorusKnotGeometry(1, 0.35, 100, 16, 2, 3),
  cinquefoil: () => new THREE.TorusKnotGeometry(1, 0.3, 100, 16, 2, 5),
  septafoil: () => new THREE.TorusKnotGeometry(1, 0.25, 128, 16, 2, 7),
  figure8: () => new THREE.TorusKnotGeometry(1.1, 0.35, 100, 16, 2, 3),
  granny: () => new THREE.TorusKnotGeometry(1, 0.3, 128, 16, 3, 2),
  lissajous: () => new THREE.TorusKnotGeometry(1.1, 0.28, 128, 16, 3, 4),
  capsule: () => new THREE.CapsuleGeometry(0.8, 2, 16, 32),
  ring: () => new THREE.TorusGeometry(1.5, 0.15, 8, 48),
  mobius: () => new THREE.TorusKnotGeometry(1.2, 0.25, 100, 16, 2, 1),
  tetrakisHexahedron: () => tetrakis(1.5),
  greatDodecahedron: () => pushed(new THREE.IcosahedronGeometry(1.8, 0), i => 1 + 0.3 * Math.sin(i * 1.5)),
  greatIcosahedron: () => pushed(new THREE.IcosahedronGeometry(1.5, 1), i => 1 + 0.4 * Math.cos(i * 0.8)),
  smallStellatedDodecahedron: () => pushed(new THREE.DodecahedronGeometry(1.5, 0), () => 1.4),
  greatStellatedDodecahedron: () => pushed(new THREE.DodecahedronGeometry(1.5, 1), i => 1 + 0.5 * Math.sin(i * 2.3)),
  tripleTwistMobius: () => parametric((u, v, p) => { const t = u * TAU, s = (v - 0.5) * 0.5, r = 1.2 + s * Math.cos(3 * t / 2); p.set(r * Math.cos(t), r * Math.sin(t), s * Math.sin(3 * t / 2)); }, 64, 16),
  verrill: () => parametric((u, v, p) => { const th = u * TAU, ph = v * TAU, r = 1.2 * (1 + 0.5 * Math.sin(3 * th) * Math.sin(2 * ph)); p.set(r * Math.cos(th) * Math.sin(ph), r * Math.sin(th) * Math.sin(ph), r * Math.cos(ph)); }, 48, 48),
  doubleTrefoil: () => new THREE.TorusKnotGeometry(1, 0.25, 128, 16, 4, 3),
  schwarzP: () => parametric((u, v, p) => { const x = (u - 0.5) * TAU, y = (v - 0.5) * TAU; p.set(x * 0.48, y * 0.48, 0.6 * (Math.cos(x) + Math.cos(y) + Math.cos(x) * Math.cos(y) * 0.5)); }, 48, 48),
  enneper: () => parametric((u, v, p) => { const a = (u - 0.5) * 3, b = (v - 0.5) * 3; p.set(0.8 * (a - a * a * a / 3 + a * b * b), 0.8 * (b - b * b * b / 3 + b * a * a), 0.8 * (a * a - b * b)); }, 48, 48),
  boysSurface: () => parametric((u, v, p) => { const th = u * Math.PI, ph = v * TAU, q = Math.SQRT2;
    p.set(Math.cos(th) * Math.sin(ph) + q * Math.cos(2 * ph) * Math.sin(th) / 2, Math.sin(th) * Math.sin(ph) - q * Math.cos(2 * ph) * Math.cos(th) / 2, (Math.cos(ph) + q * Math.sin(2 * ph) / 2) * 0.8); }, 48, 48),
  cliffordTorus: () => parametric((u, v, p) => { const th = u * TAU, ph = v * TAU; p.set(1.2 * Math.cos(th) * (1 + 0.5 * Math.cos(ph)), 1.2 * Math.sin(th) * (1 + 0.5 * Math.cos(ph)), 0.6 * Math.sin(ph)); }, 48, 48),
  hyperbolicParaboloid: () => parametric((u, v, p) => { const x = (u - 0.5) * 2.4, y = (v - 0.5) * 2.4; p.set(x, y, (x * x - y * y) * 0.3); }, 32, 32),
  hyperboloidOneSheet: () => parametric((u, v, p) => { const th = u * TAU, t = (v - 0.5) * 3, r = 0.8 * Math.sqrt(1 + t * t); p.set(r * Math.cos(th), r * Math.sin(th), 0.5 * t); }, 48, 32),
  steiner: () => parametric((u, v, p) => { const th = u * Math.PI, ph = v * TAU; p.set(1.2 * Math.sin(2 * th) * Math.cos(ph) ** 2, 1.2 * Math.sin(2 * th) * Math.sin(ph) * Math.cos(ph), 1.2 * Math.cos(th) * Math.sin(2 * ph) / 2); }, 48, 48),
  helicoid: () => parametric((u, v, p) => { const th = u * Math.PI * 4, r = (v - 0.5) * 2; p.set(r * Math.cos(th), r * Math.sin(th), th * 0.15); }, 64, 24),
};

// ---- models from files (Screen Sampler's library, or ones you added): every mesh merged, centred, scaled to fit a
// 3-unit box, with spherical UVs (as Screen Sampler's useRemoteModels) ----
function extractGeometry(obj) {
  const parts = [];
  obj.updateMatrixWorld(true);
  obj.traverse(c => {
    if (!c.isMesh || !c.geometry) return;
    let g = c.geometry.clone(); g.applyMatrix4(c.matrixWorld); if (g.index) g = g.toNonIndexed();
    const only = new THREE.BufferGeometry(); only.setAttribute("position", g.attributes.position);   // (just positions, so they merge)
    parts.push(only);
  });
  if (!parts.length) return null;
  const g = parts.length === 1 ? parts[0] : mergeGeometries(parts, false) || parts[0];
  g.computeBoundingBox();
  const c = new THREE.Vector3(), sz = new THREE.Vector3(); g.boundingBox.getCenter(c); g.boundingBox.getSize(sz);
  g.translate(-c.x, -c.y, -c.z); const m = Math.max(sz.x, sz.y, sz.z); if (m > 0) g.scale(3 / m, 3 / m, 3 / m);
  g.computeVertexNormals();
  const a = g.attributes.position, uv = new Float32Array(a.count * 2), v = new THREE.Vector3();
  for (let i = 0; i < a.count; i++) {
    v.fromBufferAttribute(a, i).normalize();
    uv[i * 2] = 0.5 + Math.atan2(v.z, v.x) / TAU; uv[i * 2 + 1] = 0.5 - Math.asin(Math.max(-1, Math.min(1, v.y))) / Math.PI;
  }
  g.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  return g;
}
const FILES = new Map();   // id → Promise<geometry | null>
function fileGeometry(id) {
  if (FILES.has(id)) return FILES.get(id);
  const [kind, name] = [id.slice(0, id.indexOf(":")), id.slice(id.indexOf(":") + 1)], url = `/video-models/${kind}/${encodeURIComponent(name)}`;
  const p = (/\.obj$/i.test(name) ? fetch(url).then(r => r.ok ? r.text() : Promise.reject(r.status)).then(t => new OBJLoader().parse(t))
                                  : fetch(url).then(r => r.ok ? r.arrayBuffer() : Promise.reject(r.status)).then(b => new GLTFLoader().parseAsync(b, "")).then(g => g.scene))
    .then(extractGeometry).catch(e => { console.error("3D model", id, e); return null; });
  FILES.set(id, p); return p;
}
const shapeOf = id => { const f = SHAPES[id.startsWith("shape:") ? id.slice(6) : ""]; return f ? f() : null; };

// ---- the scene ----
const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
renderer.setPixelRatio(devicePixelRatio || 1); renderer.setClearColor(0x000000, 0);
renderer.domElement.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;display:block";
document.body.appendChild(renderer.domElement);
const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
// each model is three things on one shape, drawn in this order: its surface (its own texture, painted once), the
// waveform (a texture with nothing but the waveform, the beat grid and the playhead, pulled a little toward the
// camera; where it has paint it marks the depth), then the grid lines, which so show only between its peaks
const lum = c => { const n = parseInt(c.slice(1), 16); return 0.299 * (n >> 16) + 0.587 * (n >> 8 & 255) + 0.114 * (n & 255); };
const light = SALPHA > 0.4 && (SURFACE === "white" || (SURFACE === "color" && lum(SCOLOR) > 150) || (SURFACE === "gradient" && (lum(SCOLOR) + lum(SCOLOR2)) / 2 > 150));
const INK = light ? "#000000" : "#ffffff";   // (lines and the playhead: dark on a light surface)
const canvasTexture = () => {
  const cv = document.createElement("canvas"); cv.width = TEX_W; cv.height = TEX_H;
  const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace; tex.wrapS = THREE.RepeatWrapping; tex.anisotropy = 4;
  return { cv, ctx: cv.getContext("2d"), tex };
};
// the surface: the same for every model, so painted once
const SURF = SURFACE !== "clear" && SALPHA > 0 ? (() => {
  const t = canvasTexture();
  let fill = SURFACE === "white" ? "#ffffff" : SURFACE === "black" ? "#000000" : SCOLOR;
  if (SURFACE === "gradient") { fill = t.ctx.createLinearGradient(0, 0, 0, TEX_H); fill.addColorStop(0, SCOLOR); fill.addColorStop(1, SCOLOR2); }
  t.ctx.fillStyle = fill; t.ctx.fillRect(0, 0, TEX_W, TEX_H);
  return t;
})() : null;
const models = (TWO ? [0, 1] : [0]).map(k => {
  const root = new THREE.Group(); scene.add(root);
  const surf = SURF && new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshBasicMaterial({ map: SURF.tex, transparent: true, opacity: SALPHA, side: THREE.DoubleSide,
    depthWrite: SALPHA > 0.95, polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 2 }));
  const w = canvasTexture();
  const wave = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshBasicMaterial({ map: w.tex, transparent: true, opacity: 0.95, side: THREE.DoubleSide,
    alphaTest: 0.04, depthWrite: true, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }));
  if (surf) { surf.renderOrder = 0; root.add(surf); }
  wave.renderOrder = 1; root.add(wave);
  const m = { k, root, surf, wave, ...w, id: null, angle: k * 1.3, swap: null };
  setModel(m, IDS[k] || IDS[0]);
  return m;
});
function useGeometry(m, g) {
  m.wave.geometry = g; if (m.surf) m.surf.geometry = g;
  setGrid(m);
}
function setModel(m, id) {
  m.id = id;
  const g = shapeOf(id);
  if (g) {
    const old = m.wave.geometry; useGeometry(m, g);
    if (!FILES_GEOMS.has(old)) { old.dispose(); const lg = GRIDS.get(old); if (lg) { lg.dispose(); GRIDS.delete(old); } }   // (its grid lines too: the renderer keeps both until then)
    return;
  }
  fileGeometry(id).then(fg => { if (fg && m.id === id) { FILES_GEOMS.add(fg); useGeometry(m, fg); } });   // (shared, so never disposed)
}
// grid lines: the mesh's edges, less each quad's diagonal (an edge two triangles share that's the longest side of
// both), so a shape made of rows and columns reads as a grid, not triangles. Vertices are matched by position (models
// from files repeat them). Worked out once per geometry.
function gridOf(g) {
  if (GRIDS.has(g)) return GRIDS.get(g);
  const a = g.attributes.position, n = g.index ? g.index.count : a.count, at = i => (g.index ? g.index.getX(i) : i);
  const ids = new Map(), key = v => { const k = `${a.getX(v).toFixed(4)},${a.getY(v).toFixed(4)},${a.getZ(v).toFixed(4)}`; if (!ids.has(k)) ids.set(k, ids.size); return ids.get(k); };
  const edges = new Map(), d2 = (p, q) => (a.getX(p) - a.getX(q)) ** 2 + (a.getY(p) - a.getY(q)) ** 2 + (a.getZ(p) - a.getZ(q)) ** 2;
  for (let t = 0; t + 2 < n; t += 3) {
    const v = [at(t), at(t + 1), at(t + 2)], sides = [[v[0], v[1]], [v[1], v[2]], [v[2], v[0]]];
    const longest = sides.reduce((b, s, i) => d2(...s) > d2(...sides[b]) ? i : b, 0);
    sides.forEach(([p, q], i) => {
      const kp = key(p), kq = key(q); if (kp === kq) return;
      const k = kp < kq ? `${kp}:${kq}` : `${kq}:${kp}`, e = edges.get(k) || { p, q, n: 0, diag: 0 };
      e.n++; if (i === longest) e.diag++; edges.set(k, e);
    });
  }
  const pos = [];
  for (const e of edges.values()) if (!(e.n === 2 && e.diag === 2)) pos.push(a.getX(e.p), a.getY(e.p), a.getZ(e.p), a.getX(e.q), a.getY(e.q), a.getZ(e.q));
  const lg = new THREE.BufferGeometry(); lg.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  GRIDS.set(g, lg); return lg;
}
function setGrid(m) {
  if (!GRID) return;
  if (!m.grid) {
    m.grid = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: INK, transparent: true, opacity: GRID_OP, depthWrite: false }));
    m.grid.renderOrder = 2; m.root.add(m.grid);
  }
  m.grid.geometry = gridOf(m.wave.geometry);
}

function paint(m, live, dt) {
  const { ctx } = m;
  ctx.clearRect(0, 0, TEX_W, TEX_H);
  // which decks, where: two models, each its deck's full height; one, deck 1 on the top half and deck 2 on the bottom
  // (each deck keeps its half, playing or not; a song in the PHRASE EDITOR: the top)
  const slot = d => (d.deck >= 0 && d.deck < 2 ? d.deck : 0);
  const rows = TWO ? live.filter(d => slot(d) === m.k).map(d => [d, 0, TEX_H]) : live.filter(d => slot(d) < 2).map(d => [d, slot(d) * TEX_H / 2, TEX_H / 2]);
  rows.forEach(([d, y0, lane]) => drawLane(ctx, d, dt, TEX_W, y0, lane, lane * 0.04, TEX_SECS, INK, BEATS ? BEATS_OP : 0));
  ctx.globalAlpha = 1; ctx.fillStyle = INK; ctx.fillRect(TEX_W / 2 - 1, 0, 2, TEX_H);   // the playhead
  m.tex.needsUpdate = true;
}

// the beat (for the pulse and the model changes): the first deck heard
function beatOf(live, dt) {
  const d = live[0]; if (!d) return null;
  const I = TRACKS.get(d.uuid).info, t = d.t + Math.min(0.2, dt) * (d.rate || 1), b = beatAt(I, t), i = Math.floor(b);
  const fd = I.firstDownBeatIndex || 0, bpb = I.beatsPerBar || 4;
  return { d, I, b, i, since: (t - beatTime(I, i)) / (d.rate || 1), one: ((i - fd) % bpb + bpb) % bpb === 0, fd };
}
const SHAPE_IDS = Object.keys(SHAPES);
let lastKey = null, painted = 0, prev = performance.now();
// `loaded`: every deck with a song (drawn, stopped ones where they stopped); `live`: the ones heard (the beat)
window.__frame3d = (loaded, dt, live = loaded) => {
  const now = performance.now(), step = Math.min(0.1, (now - prev) / 1000); prev = now;
  const w = innerWidth, h = innerHeight;
  if (renderer.domElement.width !== Math.round(w * renderer.getPixelRatio())) { renderer.setSize(w, h, false); }
  camera.aspect = w / h; camera.position.set(0, 0, Math.max(6, (TWO ? 9 : 5.5) / camera.aspect)); camera.updateProjectionMatrix();
  if (now - painted > 30) { painted = now; models.forEach(m => paint(m, loaded, dt)); }   // (the textures at ~30 fps)
  const B = beatOf(live, dt);
  // a new shape every MEVERY beats (on the bar's 1), every phrase or every song: shrinks away and the new one grows
  if (RMODEL && B) {
    const key = MEVERY === -1 ? B.d.pc : MEVERY === -2 ? B.d.sc : MEVERY === 1 ? B.i : Math.floor((B.i - B.fd) / MEVERY);
    if (lastKey !== null && key !== lastKey) models.forEach(m => { m.swap = { at: now, to: SHAPE_IDS.filter(s => "shape:" + s !== m.id)[Math.floor(Math.random() * (SHAPE_IDS.length - 1))] }; });
    lastKey = key;
  }
  // the pulse: a quick swell on each beat, bigger on the bar's 1 (Screen Sampler's bounce curve)
  const pulse = PULSE && B && B.since >= 0 && B.since < 0.3 ? 1 + Math.sin(B.since / 0.3 * Math.PI) * (B.one ? 0.16 : 0.07) : 1;
  models.forEach((m, j) => {
    let zoom = 1;
    if (m.swap) {
      const p = (now - m.swap.at) / 500;
      if (p >= 0.5 && m.swap.to) { setModel(m, "shape:" + m.swap.to); m.swap.to = null; }
      if (p >= 1) m.swap = null; else zoom = 0.1 + Math.abs(p - 0.5) * 2 * 0.9;
    }
    m.angle += step * 0.5 * TURN;
    m.root.rotation.set(0.35 + Math.sin(m.angle * 0.5) * 0.1, m.angle, 0);
    m.root.position.set(TWO ? (j ? 1 : -1) * 2.1 * SIZE : 0, 0, 0);
    m.root.scale.setScalar(SIZE * pulse * zoom);
  });
  renderer.render(scene, camera);
};
if (window.__say) window.__say("3d module running, models " + IDS.join(" "));
