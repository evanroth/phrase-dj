// The library, shared by PHRASE EDITOR, TWO DECK and FOUR DECK (served as /library-panel.js; its look: /library-panel.css):
// the sidebar (Music, All Stems, folders and playlists), search, Hide songs in…, and the song list. A page gives it what
// differs (below) and uses what create() returns. It needs these in the page: #side #lt #lname #q #smenu #hpick #toast.
//   refBpm():        the tempo the list's % column compares with, or null
//   isCurrent(uuid): is this song the one(s) loaded?
//   lastHead, lastCell(item): a column of the page's own, at the end ("": none)
//   wireRow(tr):     what a row does when used (the song's id is tr.dataset.u)
//   rendered():      after each draw
window.LibPanel = { create(h) {
const $ = id => document.getElementById(id);
const { esc, keyOf } = h;
const post = h.post || (m => { const e = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.engine; if (e) e.postMessage(m); });
let toastT = 0;
const toast = h.toast || (t => { $("toast").textContent = t; $("toast").hidden = false; clearTimeout(toastT); toastT = setTimeout(() => { $("toast").hidden = true; }, 3200); });
const api = h.api || ((u, body) => fetch(u, { ...(body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}) })
  .then(r => r.json().then(j => { if (!r.ok) throw new Error(j.error || r.status); return j; })));
const LIB = { playlists: [], pl: "", items: null, filter: "", sort: { by: "title", dir: 1 } };
try { const sv = JSON.parse(localStorage.getItem("djay.ddLib") || "null"); if (sv) { LIB.pl = sv.pl || ""; if (sv.sort) LIB.sort = sv.sort; } } catch (_) {}
const saveLib = () => { try { localStorage.setItem("djay.ddLib", JSON.stringify({ pl: LIB.pl, sort: LIB.sort })); } catch (_) {} };
// ---- the sources, as tabs above the whole library (its header and sidebar both change with them): Library (djay's and
// Phrase DJ's: everything below) and the streaming services (Spotify; Tidal or SoundCloud would be one more entry). A
// source other than Library draws the sidebar, the header and the list itself: side() #side, list(quiet) reads what it
// shows, render() #lname, its tools and #lt, show() when its tab is picked. renderSide, loadList and renderLib go to it
// while its tab is up. Spotify only where the server has it (window.FEATURES, its skeleton(): the installer leaves it out)
const SP_HERE = !(window.FEATURES && window.FEATURES.spotify === false);
const SOURCES = [{ id: "library", name: "Library" }, ...(SP_HERE ? [{ id: "spotify", name: "Spotify", side: spSide, list: spList, render: spRender, show: spShow }] : [])];
const SRC = { tab: "library", on: null, q: {} };   // (on: the source shown, null for Library; q: each tab's search)
try { const t = localStorage.getItem("djay.libSource"); if (SOURCES.some(s => s.id === t)) { SRC.tab = t; SRC.on = SOURCES.find(s => s.id === t && s.side) || null; } } catch (_) {}
const TABS = document.createElement("div");   // (the bar of tabs: put above the library's header, .lh, in the page)
TABS.className = "stabs"; TABS.setAttribute("role", "tablist"); TABS.setAttribute("aria-label", "Sources");
TABS.hidden = SOURCES.length < 2;   // (Library alone: no tabs)
$("lname").closest(".lh").before(TABS);
function renderTabs() {
  TABS.innerHTML = SOURCES.map(s => `<button type="button" role="tab" class="stab" data-src="${s.id}" aria-selected="${s.id === SRC.tab}" tabindex="${s.id === SRC.tab ? 0 : -1}">${esc(s.name)}</button>`).join("");
  const tabs = [...TABS.querySelectorAll(".stab")];
  tabs.forEach((b, i) => {
    b.onclick = () => pickSource(b.dataset.src);
    b.onkeydown = e => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault(); e.stopPropagation();
      const to = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length].dataset.src;
      pickSource(to); const nb = TABS.querySelector(`.stab[data-src="${to}"]`); if (nb) nb.focus();
    };
  });
}
renderTabs();
function pickSource(id) {
  if (id === SRC.tab || !SOURCES.some(s => s.id === id)) return;
  SRC.q[SRC.tab] = LIB.filter; LIB.filter = SRC.q[id] || ""; $("q").value = LIB.filter;   // (each tab its own search)
  SRC.tab = id; SRC.on = SOURCES.find(s => s.id === id && s.side) || null; renderTabs();
  try { localStorage.setItem("djay.libSource", id); } catch (_) {}
  if (SRC.on) { SRC.on.show(); return; }
  // back to the library, as it was (its list drawn at once, then read again)
  if (!SIDE.by.size) { loadPlaylists(); return; }
  renderSide(); if (LIB.items) renderLib(); loadList(!!LIB.items);
}
const camRank = i => { const c = keyOf(i); return c ? parseInt(c.camelot, 10) * 2 + (c.camelot.endsWith("B") ? 1 : 0) : null; };
const COLL = new Intl.Collator(undefined, { numeric: true });   // (the list's text order: localeCompare with options built one per comparison)
const CHECK = "00000000-0000-0000-0000-000000000004";   // (Grids to check: in its own order, least reliable first, until you sort it)
const ART_NONE = new Set();   // songs whose album art came back 404 (renderLib rebuilds the rows often: not asked again)
const artCell = u => ART_NONE.has(u) ? '<span class="art" aria-hidden="true"></span>' : `<img class="art" src="/api/art/${esc(u)}" loading="lazy" alt="" aria-hidden="true">`;
const COLS = [["n", "#"], ["title", "Title"], ["artist", "Artist"], ["bpm", "BPM"], ["key", "Key"], ["rating", "Rating"]];   // (Rating: highest first on its first click)   // (#: djay's playlist order)
// ---- the sidebar (as djay's): Music and All Stems, then the folders and playlists. New playlists and folders, and the
// order (drag them: between two, or onto a folder to go in it), are Phrase DJ's own (sidebar.py): djay's library is
// never written, so djay's playlists can be moved here but not renamed, deleted or added to. Songs dragged from the
// list onto one of our playlists go in it
const SIDE = { top: [], tree: [], by: new Map(), open: new Set(), rename: null, sel: new Set(), anchor: null };   // (sel: rows picked together: shift / ⌘-click, to move them at once)
try { SIDE.open = new Set(JSON.parse(localStorage.getItem("djay.sideOpen") || "[]")); } catch (_) {}
const saveOpen = () => { try { localStorage.setItem("djay.sideOpen", JSON.stringify([...SIDE.open])); } catch (_) {} };
const SVG = {
  music: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="8" cy="8" r="6.5"/><path d="M7 10.5V5l3-.8" stroke-linecap="round"/><circle cx="6" cy="10.5" r="1.3" fill="currentColor" stroke="none"/></svg>',
  stems: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M2 4h12M2 8h12M2 12h12" stroke-linecap="round"/></svg>',
  pl: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M2 3.5h7M2 7h7M2 10.5h4" stroke-linecap="round"/><path d="M12 2.5v8" stroke-linecap="round"/><circle cx="10.6" cy="11.2" r="1.6" fill="currentColor" stroke="none"/></svg>',
  folder: '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M1.5 3.5A1 1 0 0 1 2.5 2.5h3.6l1.6 1.6h5.8a1 1 0 0 1 1 1v7.4a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1z"/></svg>',
  check: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M2.5 8.5 6.2 12 13.5 4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  chev: '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M4.5 2.5 8 6l-3.5 3.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
};
const pickedName = () => { const n = SIDE.by.get(LIB.pl); return n ? n.name : ""; };
function loadPlaylists() {
  return api("/api/sidebar").then(j => {
    SIDE.top = j.top || []; SIDE.tree = j.tree || []; SIDE.by = new Map();
    const walk = (ns, parent, lv) => ns.forEach((n, i) => { SIDE.by.set(n.id, Object.assign(n, { parent, index: i, lv })); if (n.children) walk(n.children, n.id, lv + 1); });
    SIDE.top.forEach(n => SIDE.by.set(n.id, Object.assign(n, { parent: null, lv: 0, fixed: true })));
    walk(SIDE.tree, null, 0);
    if (!SIDE.by.has(LIB.pl)) LIB.pl = (SIDE.top[1] || SIDE.top[0] || {}).id || "";   // (none yet, or it went: All Stems)
    for (let p = SIDE.by.get(LIB.pl); p && p.parent; p = SIDE.by.get(p.parent)) SIDE.open.add(p.parent);   // (the one picked: its folders open)
    renderSide();
    if (LIB.loaded !== LIB.pl) loadList();
  }).catch(() => { $("lt").innerHTML = '<p class="empty">Couldn\'t read the playlists</p>'; });
}
function sideRow(n) {
  const folder = n.kind === "folder", open = folder && SIDE.open.has(n.id);
  const icon = n.fixed ? (n.id.endsWith("0") ? SVG.stems : n.id === CHECK ? SVG.check : SVG.music) : folder ? SVG.folder : SVG.pl;
  const nm = SIDE.rename === n.id ? `<input type="text" value="${esc(n.name)}" aria-label="Name">` : `<span class="nm">${esc(n.name)}</span>`;
  return `<div class="srow${SIDE.sel.size > 1 && SIDE.sel.has(n.id) ? " msel" : ""}${h.sideCursor && h.sideCursor() === n.id ? " kcur" : ""}" role="treeitem" tabindex="${n.id === LIB.pl ? 0 : -1}" data-id="${esc(n.id)}" style="--lv:${n.lv}" aria-level="${n.lv + 1}" aria-selected="${n.id === LIB.pl}"${folder ? ` aria-expanded="${open}"` : ""}${n.fixed ? "" : ' draggable="true"'}
    title="${esc(n.name)}: ${n.count} song${n.count === 1 ? "" : "s"}, ${n.stems} with stems${n.own || n.fixed ? "" : " (djay's: read only)"}"><span class="chev${folder ? "" : " none"}">${SVG.chev}</span>${icon}${nm}<span class="cnt">${n.count}</span></div>`;
}
function renderSide() {
  if (SRC.on) return SRC.on.side();
  const rows = [], add = ns => ns.forEach(n => { rows.push(sideRow(n)); if (n.children && SIDE.open.has(n.id)) add(n.children); });
  add(SIDE.tree);
  $("side").innerHTML = `<div role="tree" aria-label="Playlists">${SIDE.top.map(sideRow).join("")}<div class="gap"></div>
    <div class="sh"><span>Playlists</span><span class="sbtns"><button type="button" id="srefresh" aria-label="Refresh library" title="Refresh library: read djay's playlists and songs again">&#8635;</button><button type="button" id="sadd" aria-haspopup="menu" aria-label="New playlist or folder" title="New playlist or folder">+</button></span></div>${rows.join("")}</div>`;
  const nm = SIDE.by.get(LIB.pl);
  $("lname").innerHTML = nm ? `${esc(nm.name)}<span class="c">${nm.count} song${nm.count === 1 ? "" : "s"}</span>` : "";
  $("srefresh").onclick = e => { const b = e.currentTarget; b.disabled = true; HIDE.hist = null;
    api("/api/library/refresh", {}).then(j => loadPlaylists().then(() => loadList(true)).then(() => toast(`Library refreshed: ${j.tracks} songs, ${j.playlists} playlists`)))
      .catch(err => toast(`Couldn't refresh: ${err.message}`)).finally(() => { b.disabled = false; }); };
  $("sadd").onclick = e => { const r = e.currentTarget.getBoundingClientRect(); sideMenu(r.left, r.bottom + 4, [["New Playlist", () => newItem(false, null)], ["New Folder", () => newItem(true, null)]]); };
  const inp = $("side").querySelector(".srow input");
  if (inp) {
    inp.focus(); inp.select();
    let done = false;
    const finish = save => { if (done) return; done = true; const id = SIDE.rename; SIDE.rename = null;
      if (save && inp.value.trim() && inp.value.trim() !== (SIDE.by.get(id) || {}).name) sideChange({ op: "rename", id, name: inp.value.trim() }); else renderSide(); };
    inp.onkeydown = e => { e.stopPropagation(); if (e.key === "Enter") finish(true); else if (e.key === "Escape") finish(false); };
    inp.onblur = () => finish(true);
    inp.onclick = inp.ondblclick = e => e.stopPropagation();
  }
}
function pickSide(id) {
  if (!SIDE.by.has(id) || LIB.pl === id) return;
  LIB.pl = id; saveLib(); renderSide(); loadList();
  const r = $("side").querySelector(`.srow[data-id="${CSS.escape(id)}"]`); if (r) r.focus({ preventScroll: true });
}
function toggleOpen(id, on) {
  if (on ?? !SIDE.open.has(id)) SIDE.open.add(id); else SIDE.open.delete(id);
  saveOpen(); renderSide();
  const r = $("side").querySelector(`.srow[data-id="${CSS.escape(id)}"]`); if (r) r.focus({ preventScroll: true });
}
function sideChange(body, then) {
  return api("/api/sidebar", body).then(j => loadPlaylists().then(() => { if (then) then(j); return j; }))
    .catch(e => { toast(`Couldn't change the playlists: ${e.message}`); loadPlaylists(); });
}
function newItem(folder, parent, tracks, name) {
  if (parent) SIDE.open.add(parent), saveOpen();
  sideChange({ op: folder ? "new-folder" : "new-playlist", parent, index: 0, ...(tracks ? { tracks } : {}), ...(name ? { name } : {}) }, j => {
    if (!folder) { LIB.pl = j.id; saveLib(); loadList(); }
    SIDE.rename = j.id; renderSide();
  });
}
function deleteItem(n) {
  const what = n.kind === "folder" ? `the folder “${n.name}”${n.children && n.children.length ? " (what's in it stays, where the folder was)" : ""}` : `the playlist “${n.name}”${n.count ? ` (${n.count} song${n.count === 1 ? "" : "s"}: the songs stay in your library)` : ""}`;
  if (!confirm(`Delete ${what}?`)) return;
  if (LIB.pl === n.id) { LIB.pl = n.parent || (SIDE.top[1] || {}).id || ""; saveLib(); }
  sideChange({ op: "delete", id: n.id }, () => loadList());
}
// a playlist's own order (its #) by BPM, lowest at the top; songs without a BPM at the end, as they were. Phrase DJ's
// own playlists are re-ordered (after two confirmations: the old order is gone); djay's are read only, so they're copied
function bpmReorder(n) {
  api(`/api/playlists/${encodeURIComponent(n.id)}`).then(j => {
    const items = j.items || [];
    if (items.length < 2) { toast("Nothing to re-order"); return; }
    const sorted = items.map((it, i) => ({ u: it.uuid, b: it.bpm ? +it.bpm : null, i }))
      .sort((a, b) => (a.b == null) - (b.b == null) || (a.b ?? 0) - (b.b ?? 0) || a.i - b.i).map(x => x.u);
    const none = items.filter(it => !it.bpm).length, noneTxt = none ? ` ${none} song${none === 1 ? "" : "s"} without a BPM go${none === 1 ? "es" : ""} to the end.` : "";
    if (!n.own) {
      newItem(false, n.parent || null, sorted, `${n.name} (by BPM)`);
      toast(`djay's playlists are read only: made “${n.name} (by BPM)”, its songs lowest BPM first`);
      return;
    }
    if (sorted.every((u, i) => u === items[i].uuid)) { toast(`“${n.name}” is already in BPM order`); return; }
    if (!confirm(`Re-order “${n.name}” by BPM?\n\nIts ${items.length} songs get new numbers (#), lowest BPM at the top, highest at the bottom.${noneTxt}`)) return;
    if (!confirm(`Are you sure? “${n.name}”'s current order will be replaced and can't be brought back.`)) return;
    sideChange({ op: "reorder", id: n.id, tracks: sorted }, () => {
      if (LIB.pl === n.id) { if (LIB.sort.by !== "n" || LIB.sort.dir < 0) { LIB.sort = { by: "n", dir: 1 }; saveLib(); } loadList(true); }
      toast(`“${n.name}” re-ordered by BPM`);
    });
  }).catch(e => toast(`Couldn't read the playlist: ${e.message}`));
}
function sideMenu(x, y, items) {
  const m = $("smenu");
  m.innerHTML = items.map((it, i) => it === "-" ? "<hr>" : `<button type="button" role="menuitem" data-i="${i}"${it[1] ? "" : ' aria-disabled="true"'}>${esc(it[0])}</button>`).join("");
  m.hidden = false;
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = `${Math.min(x, innerWidth - w - 6)}px`; m.style.top = `${Math.min(y, innerHeight - h - 6)}px`;
  const close = () => { m.hidden = true; removeEventListener("pointerdown", away, true); removeEventListener("keydown", key, true); };
  const away = e => { if (!m.contains(e.target)) close(); };
  const key = e => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); } };
  addEventListener("pointerdown", away, true); addEventListener("keydown", key, true);
  m.querySelectorAll("button").forEach(b => b.onclick = () => { const f = items[+b.dataset.i][1]; if (!f) return; close(); f(); });
  const first = m.querySelector("button:not([aria-disabled])"); if (first) first.focus();
}
function rowMenu(n, x, y) {
  if (n.fixed) return;
  const its = [];
  if (n.kind === "folder") its.push(["New Playlist in Folder", () => newItem(false, n.id)], ["New Folder in Folder", () => newItem(true, n.id)], "-");
  if (n.own) its.push(["Rename", () => { SIDE.rename = n.id; renderSide(); }], ["Delete…", () => deleteItem(n)]);
  else its.push([`djay's ${n.kind}: read only (it can be moved)`, null]);
  if (n.kind === "playlist") its.push("-", n.own ? ["Re-order by BPM (Lowest First)…", () => bpmReorder(n)] : ["Copy as a New Playlist in BPM Order", () => bpmReorder(n)]);
  const LM = window.LibMarks;
  if (LM) its.push("-", ["Separate Stems of Its Songs…", () => LM.separatePlaylist(n.id, n.name, false, toast)], ["Separate Stems Again…", () => LM.separatePlaylist(n.id, n.name, true, toast)]);
  its.push("-", ["Export for djay…", () => exportM3U({ id: n.id }, n.name)]);
  its.push("-", ["Export DJSON for Its Songs", () => djsonBulk({ playlist: n.id })], ["Export DJSON: Only Songs You've Fixed", () => djsonBulk({ playlist: n.id, only: "edited" })]);
  sideMenu(x, y, its);
}
// ---- DJSON for many songs (Settings ▸ Metadata): exported in the background, beside each song; the result as a toast
let djsonPoll = 0;
function djsonBulk(body) {
  api("/api/djson/bulk", body).then(j => {
    toast(j.total ? `Exporting DJSON for ${j.total} song${j.total === 1 ? "" : "s"} from ${j.name}: progress in Settings ▸ Metadata` : body.only === "edited" ? "None of these songs has fixes of yours" : "No songs to export");
    if (j.total) djsonWatch();
  }).catch(e => toast(`Couldn't export DJSON: ${e.message}`));
}
function djsonWatch() {
  clearTimeout(djsonPoll);
  djsonPoll = setTimeout(() => api("/api/djson/bulk").then(j => {
    if (j.state === "running") return djsonWatch();
    const n = j.written + j.unchanged, other = (j.other || []).length, bad = (j.errors || []).length;
    toast(`DJSON ${j.state === "done" ? "exported" : "stopped"}: ${n} of ${j.total} song${j.total === 1 ? "" : "s"}${j.unchanged ? ` (${j.unchanged} already up to date)` : ""}`
      + `${other ? ` · ${other} left alone: another app's DJSON file is there` : ""}${bad ? ` · ${bad} failed` : ""}`);
  }).catch(() => {}), 1500);
}
// dragging: a playlist or folder to another place (before / after a row, or into a folder: its middle), or songs
// from the list into one of our playlists
const DRAG = { id: null };
const SONGS = "text/x-djay-uuid", MANY = "text/x-pdj-uuids";   // (MANY: the selection, when the dragged row is in it)
// the songs this page is dragging: its own drops read them here. (A drag that also carries the songs' files, for djay,
// is a file drag to WebKit: the page's own types are hidden from its drop targets then)
let SONG_DRAG = null;
const dragSongs = e => {
  const u = e.dataTransfer.getData(SONGS);
  if (u) return (e.dataTransfer.getData(MANY) || u).split(",");
  return SONG_DRAG && SONG_DRAG.us;
};
const hasSongs = e => e.dataTransfer.types.includes(SONGS) || !!SONG_DRAG;
// (gone once the drag ends anywhere; the next press, in case its row was redrawn and never heard the end)
// (a song let go where nothing takes it: the app refuses to open its file in place of the page, main.swift)
// (the drag's end can come before its drop, as WebKit runs a drag that carries files: kept a moment longer then)
for (const ev of ["drop", "mousedown"]) addEventListener(ev, () => { SONG_DRAG = null; });
const songDragEnd = () => { const d = SONG_DRAG; setTimeout(() => { if (SONG_DRAG === d) SONG_DRAG = null; }, 5000); };
addEventListener("dragend", songDragEnd);
function dropAt(row, e) {
  const n = SIDE.by.get(row.dataset.id); if (!n) return null;
  const songs = !DRAG.id && hasSongs(e);
  if (songs) return n.own && n.kind === "playlist" ? { into: n } : null;
  const ids = DRAG.ids || [DRAG.id];
  if (!DRAG.id || n.fixed || ids.includes(n.id)) return null;
  for (let p = n; p; p = SIDE.by.get(p.parent)) if (ids.includes(p.id)) return null;   // (not into itself)
  const r = row.getBoundingClientRect(), f = (e.clientY - r.top) / r.height;
  if (n.kind === "folder" && f > 0.25 && f < 0.75) return { into: n };
  return { before: f < 0.5, n };
}
function clearDrop() { $("side").querySelectorAll(".d-before, .d-after, .d-into").forEach(r => r.classList.remove("d-before", "d-after", "d-into")); }
function sideWire() {
  const side = $("side");
  side.onclick = e => {
    const row = e.target.closest(".srow"); if (!row || SIDE.rename) return;
    if (e.target.closest(".chev")) { toggleOpen(row.dataset.id); return; }
    const id = row.dataset.id, n = SIDE.by.get(id);
    if (n && !n.fixed && (e.shiftKey || e.metaKey || e.ctrlKey)) {   // several rows picked (to drag them together)
      const rows = [...$("side").querySelectorAll(".srow")].map(r => r.dataset.id).filter(i => !SIDE.by.get(i).fixed);
      if (!SIDE.sel.size && SIDE.by.has(LIB.pl) && !SIDE.by.get(LIB.pl).fixed) SIDE.sel.add(LIB.pl), SIDE.anchor = LIB.pl;
      if (e.shiftKey && rows.includes(SIDE.anchor)) {
        const [a, b] = [rows.indexOf(SIDE.anchor), rows.indexOf(id)].sort((x, y) => x - y);
        if (!(e.metaKey || e.ctrlKey)) SIDE.sel.clear();
        rows.slice(a, b + 1).forEach(i => SIDE.sel.add(i));
      } else { if (SIDE.sel.has(id)) SIDE.sel.delete(id); else SIDE.sel.add(id); SIDE.anchor = id; }
      renderSide(); return;
    }
    SIDE.sel = new Set(n && !n.fixed ? [id] : []); SIDE.anchor = id;
    if (LIB.pl === id) renderSide(); else pickSide(id);
  };
  side.ondblclick = e => {
    const row = e.target.closest(".srow"), n = row && SIDE.by.get(row.dataset.id); if (!n || e.target.closest(".chev")) return;
    if (n.own) { SIDE.rename = n.id; renderSide(); } else if (n.kind === "folder") toggleOpen(n.id);
  };
  side.oncontextmenu = e => { const row = e.target.closest(".srow"), n = row && SIDE.by.get(row.dataset.id); if (!n || n.fixed) return; e.preventDefault(); rowMenu(n, e.clientX, e.clientY); };
  side.onkeydown = e => {
    const row = e.target.closest(".srow"); if (!row || e.target.tagName === "INPUT") return;
    const rows = [...side.querySelectorAll(".srow")], i = rows.indexOf(row), n = SIDE.by.get(row.dataset.id);
    const go = j => { const r = rows[Math.max(0, Math.min(rows.length - 1, j))]; if (r) { rows.forEach(x => x.tabIndex = -1); r.tabIndex = 0; r.focus(); } };
    let done = true;
    if (e.key === "ArrowDown") go(i + 1);
    else if (e.key === "ArrowUp") go(i - 1);
    else if (e.key === "ArrowRight" && n.kind === "folder") { if (!SIDE.open.has(n.id)) toggleOpen(n.id, true); else go(i + 1); }
    else if (e.key === "ArrowLeft") { if (n.kind === "folder" && SIDE.open.has(n.id)) toggleOpen(n.id, false); else if (n.parent) { const p = side.querySelector(`.srow[data-id="${CSS.escape(n.parent)}"]`); if (p) p.focus(); } }
    else if (e.key === "Enter" || e.key === " ") pickSide(n.id);
    else if (e.key === "F2" && n.own) { SIDE.rename = n.id; renderSide(); }
    else if ((e.key === "Delete" || e.key === "Backspace") && n.own) deleteItem(n);
    else if (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) { const r = row.getBoundingClientRect(); rowMenu(n, r.left + 20, r.bottom); }
    else done = false;
    if (done) { e.preventDefault(); e.stopPropagation(); }
  };
  side.ondragstart = e => {
    const row = e.target.closest(".srow"); if (!row || !row.draggable) return;
    DRAG.id = row.dataset.id;
    // (a picked row: every picked one goes, in the sidebar's order; one inside a picked folder goes with its folder)
    const picked = SIDE.sel.size > 1 && SIDE.sel.has(DRAG.id) ? [...side.querySelectorAll(".srow")].map(r => r.dataset.id).filter(i => SIDE.sel.has(i)) : [DRAG.id];
    const inPicked = i => { for (let p = SIDE.by.get(SIDE.by.get(i).parent); p; p = SIDE.by.get(p.parent)) if (picked.includes(p.id)) return true; return false; };
    DRAG.ids = picked.filter(i => !inPicked(i));
    DRAG.ids.forEach(i => { const r = side.querySelector(`.srow[data-id="${CSS.escape(i)}"]`); if (r) r.classList.add("dragging"); });
    e.dataTransfer.setData("text/x-pdj-side", DRAG.id); e.dataTransfer.effectAllowed = "move";
  };
  side.ondragend = () => { DRAG.id = null; DRAG.ids = null; clearDrop(); side.querySelectorAll(".dragging").forEach(r => r.classList.remove("dragging")); };
  side.ondragover = e => {
    const row = e.target.closest(".srow"); clearDrop();
    const at = row && dropAt(row, e); if (!at) return;
    e.preventDefault(); e.dataTransfer.dropEffect = DRAG.id ? "move" : "copy";
    row.classList.add(at.into ? "d-into" : at.before ? "d-before" : "d-after");
    // (a closed folder held over for a moment opens)
    if (at.into && at.into.kind === "folder" && !SIDE.open.has(at.into.id)) {
      if (DRAG.hover !== at.into.id) { DRAG.hover = at.into.id; DRAG.since = performance.now(); }
      else if (performance.now() - DRAG.since > 700) { SIDE.open.add(at.into.id); saveOpen(); renderSide(); }
    } else DRAG.hover = null;
  };
  side.ondragleave = e => { if (!side.contains(e.relatedTarget)) clearDrop(); };
  side.ondrop = e => {
    const row = e.target.closest(".srow"), at = row && dropAt(row, e); clearDrop();
    if (!at) return;
    e.preventDefault();
    if (!DRAG.id) {   // songs into one of our playlists
      const us = dragSongs(e); SONG_DRAG = null; if (!us) return;
      sideChange({ op: "add-tracks", id: at.into.id, tracks: us }, j => { toast(`Added ${us.length > 1 ? `${us.length} songs ` : ""}to “${at.into.name}”`); if (showsChange(at.into.id)) loadList(true); });
      return;
    }
    const ids = DRAG.ids || [DRAG.id];
    DRAG.id = null; DRAG.ids = null;
    if (at.into) { SIDE.open.add(at.into.id); saveOpen(); }
    // one move each, in order: into a folder, each at its end; before / after a row, the first there and each next
    // just after the one before it (the sidebar read again between moves, for the places)
    (async () => {
      let prev = null;
      for (const id of ids) {
        const src = SIDE.by.get(id); if (!src) continue;
        let parent, index;
        if (at.into) parent = at.into.id;
        else {
          const ref = prev ? SIDE.by.get(prev) : SIDE.by.get(at.n.id);
          if (!ref) break;
          parent = ref.parent; index = ref.index + (prev || !at.before ? 1 : 0);
          if (src.parent === parent && src.index < index) index--;   // (its own place, gone first)
        }
        if (!(await sideChange({ op: "move", id, parent: parent || null, ...(index != null ? { index } : {}) }))) break;
        prev = id;
      }
      if (ids.length > 1) toast(`Moved ${ids.length} ${at.into ? `into “${at.into.name}”` : "playlists"}`);
    })();
  };
}
sideWire();
// a song's menu (right-click in the list): into one of our playlists (or a new one), out of the one shown if it's ours
// ---- your own title, artist and rating (song_edits.py: kept in Phrase DJ only, djay's library never changes). A
// field of yours is marked (dotted underline; its tooltip says djay's); empty puts djay's back.
const mine = (it, f) => !!(it.mine && it.mine.includes(f));
const mineTip = (it, f, v) => mine(it, f) ? `Yours (Phrase DJ only). djay's: ${f === "rating" ? ((it.djayInfo || {}).rating ? `${it.djayInfo.rating} stars` : "not rated") : ((it.djayInfo || {})[f] || "–")}` : v || "";
const mineCell = (it, f, v) => mine(it, f) ? `<span class="mine">${esc(v)}</span>` : esc(v);
// the stars: click one for that many (the same again: none)
const starsCell = it => `<span class="rate" role="group" aria-label="Rating: ${it.rating ? `${it.rating} of 5 stars` : "not rated"}">${[1, 2, 3, 4, 5].map(n =>
  `<button type="button" data-r="${n}" aria-label="${n} star${n > 1 ? "s" : ""}" aria-pressed="${(it.rating || 0) >= n}">${(it.rating || 0) >= n ? "★" : "☆"}</button>`).join("")}</span>`;
function editSong(u, field, value) {
  return api("/api/song-edit", { uuid: u, field, value }).then(j => {
    for (const it of LIB.items || []) if (it.uuid === u) { it.title = j.title; it.artist = j.artist; it.rating = j.rating; it.mine = j.mine; it.djayInfo = j.djayInfo; if ("key" in j) { it.key = j.key; it.keyEstimated = j.keyEstimated; } }
    renderLib(); if (h.songEdited) h.songEdited(j);
    return j;
  }).catch(e => { toast(`Couldn't save: ${e.message}`); renderLib(); });
}
// title and artist edited in their row: Enter (or clicking away) keeps them, Esc leaves them; Tab goes between them
function editInfo(u) {
  const tr = $("lt").querySelector(`tr.row[data-u="${CSS.escape(u)}"]`), it = (LIB.items || []).find(i => i.uuid === u);
  if (!tr || !it) return;
  const tds = tr.querySelectorAll("td"), ti = tds[2], ar = tds[3];   // (the marks, #, title, artist …)
  tr.draggable = false; tr.classList.add("editing");
  const box = (td, f, v) => { td.innerHTML = `<input type="text" class="lt-edit" data-f="${f}" aria-label="${f === "title" ? "Title" : "Artist"} (empty: djay's)" placeholder="${esc((it.djayInfo || {})[f] || it[f] || "")}">`; const i = td.firstChild; i.value = v || ""; return i; };
  const a = box(ti, "title", it.title), b = box(ar, "artist", it.artist);
  let done = false;
  const finish = keep => {
    if (done) return; done = true;
    tr.classList.remove("editing");   // (renderLib waits while a row has it)
    const jobs = keep ? [[a, "title"], [b, "artist"]].filter(([i, f]) => i.value.trim() !== (it[f] || "").trim()).map(([i, f]) => () => editSong(u, f, i.value.trim() || null)) : [];
    if (!jobs.length) { renderLib(); return; }
    jobs.reduce((p, j) => p.then(j), Promise.resolve()).then(() => toast("Saved in Phrase DJ (djay's library is unchanged)"));
  };
  [a, b].forEach(i => {
    i.onclick = i.ondblclick = i.onpointerdown = i.ondragstart = e => e.stopPropagation();
    i.onkeydown = e => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); finish(true); } else if (e.key === "Escape") { e.preventDefault(); finish(false); } };
    i.onblur = () => setTimeout(() => { if (!tr.contains(document.activeElement)) finish(true); }, 0);
  });
  a.focus(); a.select();
}
function songMenu(u, x, y) {
  const cur = SIDE.by.get(LIB.pl), LM = window.LibMarks, uuids = LM && LM.sel.has(u) && LM.sel.size > 1 ? [...LM.sel] : [u];
  const extra = cur && cur.own && cur.kind === "playlist" ? [[`Remove ${uuids.length > 1 ? `${uuids.length} Songs ` : ""}from “${cur.name}”`, () => sideChange({ op: "remove-tracks", id: cur.id, tracks: uuids }, () => loadList(true))]] : [];
  // (a song dropped into the app, not djay's: it can leave. The file stays where it is)
  const own = new Set((LIB.items || []).filter(i => i.own).map(i => i.uuid));
  if (uuids.every(i => own.has(i))) extra.push([`Remove ${uuids.length > 1 ? `${uuids.length} Songs ` : ""}from Phrase DJ`, () => api("/api/songs/remove", { uuids }).then(() => { if (LM) LM.sel.clear(); toast(uuids.length > 1 ? `Removed ${uuids.length} songs: their files are still where they were` : "Removed: the file is still where it was"); loadPlaylists().then(() => loadList(true)); }).catch(e => toast(e.message))]);
  if (cur && cur.kind === "playlist") extra.push(["Add Divider Before", () => addDivider(u, "before")], ["Add Divider After", () => addDivider(u, "after")]);
  // (a silent track used as a divider in djay, which has none: shown as a divider wherever it is)
  extra.push([uuids.length > 1 ? `Treat ${uuids.length} Songs as Dividers` : "Treat as Divider", () => songDivider(uuids, true).then(() => {
    if (LM) LM.sel.clear();
    toast(`${uuids.length > 1 ? "They show" : "It shows"} as a divider in every playlist (sorted by #). Right-click one to show it as a song again`); })], "-");
  extra.push([`Export DJSON${uuids.length > 1 ? ` for ${uuids.length} Songs` : ""}`, () => djsonBulk({ uuids, name: uuids.length > 1 ? `${uuids.length} songs` : "the song" })]);
  // a grid learned from djay Pro 6's screen: learned again in the next run of a playlist it's in (Settings ▸ Library)
  const seen = uuids.filter(v => ((LIB.items || []).find(i => i.uuid === v) || {}).grid6 === "seen");
  if (seen.length) extra.push([`Learn djay 6 Grid Again${seen.length > 1 ? ` for ${seen.length} Songs` : ""}`, () => api("/api/djay-learn/again", { uuids: seen })
    .then(() => toast(`${seen.length > 1 ? "They're" : "It's"} learned again the next time you learn ${seen.length > 1 ? "their playlist" : "its playlist"} from djay (Settings ▸ Library). Until then the grid stays as it is`))
    .catch(e => toast(e.message))]);
  const it = (LIB.items || []).find(i => i.uuid === u);
  if (it && uuids.length === 1) {
    extra.push("-", ["Edit Title and Artist…", () => editInfo(u)]);
    const info = (it.mine || []).filter(f => f !== "key");   // (a key set by hand goes back in PHRASE EDITOR's key picker)
    if (info.length) extra.push(["Use djay's Title, Artist and Rating", () => info.reduce((p, f) => p.then(() => editSong(u, f, null)), Promise.resolve()).then(() => toast("djay's info again"))]);
  }
  if (LM) LM.songMenu(u, x, y, extra);
}
// ---- dividers in a playlist (sidebar.py: kept with Phrase DJ's playlists, djay's playlists too): a line, with a note
// if you like, before or after a song, to group the playlist's songs. Not songs: nothing selects, loads or plays them
// (the knob, the arrow keys and shift-click skip them). Shown in the playlist's own order (sorted by #).
const DIV_STYLES = [["line", "Thin Line"], ["thick", "Thick Line"], ["dashed", "Dashed Line"], ["band", "Band"], ["stars", "Stars"], ["heading", "Heading"],
  "-", ["palestine", "🇵🇸 Palestine"],
  "-", ["g-blocks", "Glitch: Blocks"], ["g-braille", "Glitch: Braille"], ["g-runes", "Glitch: Runes"], ["g-wires", "Glitch: Wires"], ["g-shapes", "Glitch: Shapes"],
  ["g-errors", "Glitch: Error Symbols"], ["g-flags", "Glitch: Flags That Don't Exist"], ["g-dizzy", "Glitch: Dizzy"], ["g-binary", "Glitch: Binary"]];
// the fill of a patterned divider, as the glitch spinners (../glitch-spinners) make their noise, but only the kinds
// that stay on the line (no stacked marks): each divider its own, from its id; hovered, it scrambles
const range = (a, b) => Array.from({ length: b - a + 1 }, (_, i) => String.fromCodePoint(a + i));
const RI = range(0x1F1E6, 0x1F1FF);
const DIV_FILL = {
  palestine: () => "🇵🇸",
  "g-blocks": [..."▘▙▖▀▟█░▒▓▌▐▄▚▞▛▜▝▗"],
  "g-braille": range(0x2801, 0x28FF),
  "g-runes": range(0x16A0, 0x16EA),
  "g-wires": [..."╳╮═╯└─├╲╚╰╩╱│╦╝╗╣┼╠╬┐┬┴┘╔╭┤┌"],
  "g-shapes": [..."◮◙◣◖◨◎◘◞◥◉◌◚◠◓◈●◝◒◢◔○◯◗◪◧◑◕◇◐◩◤◬◭◆◊◛◜◟◡◫"],
  "g-errors": [..."⌘¶⎔␀ʘ⌁⌂¡⍾†※⏛¤§‽⌇ǁǂ⍰␡⏚‡⁂¿�␛"],
  "g-flags": r => r() < 0.45 ? RI[Math.floor(r() * 26)] + RI[Math.floor(r() * 26)] : String.fromCodePoint(0xFF66 + Math.floor(r() * 56)),
  "g-dizzy": r => r() < 0.3 ? ["🫨", "🥴", "😵", "🤖", "🤯", "👾", "😵‍💫"][Math.floor(r() * 7)] : r() < 0.4 ? "01"[Math.floor(r() * 2)] : "┐├║╝┤┬┴┘╠╭╬╲┌│╮╰╣"[Math.floor(r() * 17)],
  "g-binary": [..."01"],
};
function divNoise(style, seed, n) {
  let h = 2166136261; for (const c of String(seed)) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  const r = () => ((h = Math.imul(h ^ (h >>> 15), 2246822507) ^ Math.imul(h ^ (h >>> 13), 3266489909)) >>> 0) / 4294967296;
  const f = DIV_FILL[style], one = typeof f === "function" ? f : () => f[Math.floor(r() * f.length)];
  let out = ""; for (let i = 0; i < n; i++) out += one(r); return out;
}
const divFill = (style, seed) => DIV_FILL[style] ? `<i class="fill" aria-hidden="true"><b>${esc(divNoise(style, seed, style === "palestine" ? 80 : 300))}</b></i>` : "";
// where each divider goes among the songs shown: before shown song i (the song shown: the playlist's own index past
// where the divider is; one beside a song hidden by a filter goes to the next song shown)
function dividersAt(items, shown, so) {
  const at = new Map();
  const cur = SIDE.by.get(LIB.pl);
  if (!LIB.divs || !LIB.divs.length || !cur || cur.kind !== "playlist" || so.by !== "n" || so.dir < 0) return at;
  const idx = new Map(); items.forEach((it, i) => { if (!idx.has(it.uuid)) idx.set(it.uuid, i); });
  const shownIdx = shown.map(it => idx.get(it.uuid));
  for (const dv of LIB.divs) {
    const i = idx.get(dv.at); if (i == null) continue;
    const pos = dv.side === "before" ? i : i + 1;
    let si = shownIdx.findIndex(x => x >= pos); if (si < 0) si = shown.length;
    if (!at.has(si)) at.set(si, []);
    at.get(si).push(dv);
  }
  return at;
}
function divRow(dv) {
  const t = dv.text ? `<span class="dvt">${esc(dv.text)}</span>` : "";
  const st = dv.style || "line", fill = DIV_FILL[st], side = fill ? divFill(st, dv.id) : st === "stars" ? '<i aria-hidden="true">✦ ✦ ✦</i>' : "";
  return `<tr class="divrow" data-div="${esc(dv.id)}"><td colspan="99"><div class="dv dv-${esc(st)}${fill ? " dv-fill" : ""}${st.startsWith("g-") ? " dv-glitch" : ""}${dv.text ? " has-t" : ""}" title="${esc(dv.text ? `${dv.text} (right-click: style, note)` : "A divider: right-click for its style or a note")}">${side}${t}${dv.text || !fill ? side : ""}</div></td></tr>`;
}
// a song treated as a divider (Treat as Divider): drawn as a divider in its playlist's order, in every playlist; not a
// song row, so nothing selects, loads or plays it, and the knob and the arrow keys pass it by
function sdivRow(it) {
  const st = (LIB.sdivs || {})[it.uuid] || "line", fill = DIV_FILL[st], side = fill ? divFill(st, `s${it.uuid}`) : st === "stars" ? '<i aria-hidden="true">✦ ✦ ✦</i>' : "";
  return `<tr class="divrow sdivrow" data-sdiv="${esc(it.uuid)}"><td colspan="99"><div class="dv dv-${esc(st)}${fill ? " dv-fill" : ""}${st.startsWith("g-") ? " dv-glitch" : ""}" title="${esc(`“${it.title || "A song"}” shown as a divider: right-click for its style, or to show it as a song again`)}">${side}${fill ? "" : side}</div></td></tr>`;
}
function songDivider(uuids, on, style) {
  return sideChange({ op: "song-divider", uuids, on, ...(style ? { style } : {}) }, () => loadList(true));
}
function wireSongDividers(lt) {
  lt.querySelectorAll("tr.sdivrow").forEach(tr => {
    const u = tr.dataset.sdiv;
    tr.oncontextmenu = e => {
      e.preventDefault(); e.stopPropagation();
      const LM = window.LibMarks; if (!LM || !LM.menu) return;
      const cur = (LIB.sdivs || {})[u];
      LM.menu([...DIV_STYLES.map(x => x === "-" ? x : [`${cur === x[0] ? "✓ " : "    "}${x[1]}`, () => { if (cur !== x[0]) songDivider([u], true, x[0]); }]), "-",
        ["Show as a Song Again", () => songDivider([u], false)]], e.clientX, e.clientY);
    };
  });
}
function divChange(body) {
  return sideChange({ ...body, id: LIB.pl }).then(() => loadList(true));
}
function addDivider(u, side) {
  if (LIB.pl !== CHECK && (LIB.sort.by !== "n" || LIB.sort.dir < 0)) { LIB.sort = { by: "n", dir: 1 }; saveLib(); toast("Sorted by # (the playlist's own order): dividers show there"); }
  divChange({ op: "divider-add", at: u, side });
}
function divEdit(tr, dv) {
  const box = tr.querySelector(".dv"); if (!box) return;
  box.innerHTML = `<input type="text" class="dvin" value="${esc(dv.text || "")}" placeholder="A note for this divider" aria-label="Divider note" maxlength="300">`;
  const inp = box.querySelector("input"); inp.focus(); inp.select();
  let done = false;
  const finish = save => { if (done) return; done = true; if (save && inp.value.trim() !== (dv.text || "")) divChange({ op: "divider-set", div: dv.id, text: inp.value }); else renderLib(); };
  inp.onkeydown = e => { e.stopPropagation(); if (e.key === "Enter") finish(true); else if (e.key === "Escape") finish(false); };
  inp.onblur = () => finish(true);
  inp.onclick = inp.ondblclick = inp.onpointerdown = e => e.stopPropagation();
}
// dragging a divider to another place: before or after the song it's dropped on (its upper / lower half), a line
// showing where; dropped on another divider, beside that one
const DIV_DRAG = "application/x-phrase-divider";
let divDragging = null;
function divDropAt(tr, e) {
  if (tr.classList.contains("divrow")) { const o = (LIB.divs || []).find(x => x.id === tr.dataset.div); return o ? { tr, at: o.at, side: o.side, below: o.side === "after" } : null; }
  const r = tr.getBoundingClientRect(), below = e.clientY > r.top + r.height / 2;
  return { tr, at: tr.dataset.u, side: below ? "after" : "before", below };
}
function divDropClear(lt) { lt.querySelectorAll(".dropbefore, .dropafter").forEach(x => x.classList.remove("dropbefore", "dropafter")); }
function wireDividers(lt) {
  const tb = lt.querySelector("tbody");
  if (tb && LIB.divs && LIB.divs.length) {
    tb.addEventListener("dragover", e => {
      if (!divDragging) return;
      const tr = e.target.closest("tr.row, tr.divrow"); if (!tr || tr.dataset.div === divDragging) return;
      e.preventDefault(); e.dataTransfer.dropEffect = "move";
      const p = divDropAt(tr, e); divDropClear(lt); if (p) tr.classList.add(p.below ? "dropafter" : "dropbefore");
    });
    tb.addEventListener("dragleave", e => { if (divDragging && !tb.contains(e.relatedTarget)) divDropClear(lt); });
    tb.addEventListener("drop", e => {
      if (!divDragging) return;
      e.preventDefault();
      const tr = e.target.closest("tr.row, tr.divrow"), id = divDragging; divDropClear(lt); divDragging = null;
      const p = tr && tr.dataset.div !== id && divDropAt(tr, e); if (!p) return;
      divChange({ op: "divider-move", div: id, at: p.at, side: p.side });
    });
  }
  lt.querySelectorAll("tr.divrow").forEach(tr => {
    const dv = (LIB.divs || []).find(x => x.id === tr.dataset.div); if (!dv) return;
    tr.draggable = true;
    const box = tr.querySelector(".dv-glitch");
    if (box) {
      let timer = 0, k = 0;
      // (the list drawn again under the pointer: no mouseleave comes, so the scramble stops itself once its row has gone)
      box.onmouseenter = () => { clearInterval(timer); timer = setInterval(() => { if (!box.isConnected) { clearInterval(timer); return; } box.querySelectorAll("i.fill b").forEach((f, j) => { f.textContent = divNoise(dv.style, `${dv.id}/${++k}/${j}`, 300); }); }, 90); };
      box.onmouseleave = () => { clearInterval(timer); box.querySelectorAll("i.fill b").forEach(f => { f.textContent = divNoise(dv.style, dv.id, 300); }); };
    }
    tr.ondragstart = e => { e.stopPropagation(); divDragging = dv.id; e.dataTransfer.setData(DIV_DRAG, dv.id); e.dataTransfer.effectAllowed = "move"; tr.classList.add("dragging"); };
    tr.ondragend = () => { divDragging = null; tr.classList.remove("dragging"); divDropClear(lt); };
    tr.ondblclick = () => divEdit(tr, dv);
    tr.oncontextmenu = e => {
      e.preventDefault(); e.stopPropagation();
      const LM = window.LibMarks; if (!LM || !LM.menu) return;
      LM.menu([...DIV_STYLES.map(x => x === "-" ? x : [`${dv.style === x[0] ? "✓ " : "    "}${x[1]}`, () => { if (dv.style !== x[0]) divChange({ op: "divider-set", div: dv.id, style: x[0] }); }]), "-",
        [dv.text ? "Edit Text…" : "Add Text…", () => setTimeout(() => divEdit(tr, dv), 0)],
        ...(dv.text ? [["Remove Text", () => divChange({ op: "divider-set", div: dv.id, text: "" })]] : []),
        "-", ["Delete Divider", () => divChange({ op: "divider-delete", div: dv.id })]], e.clientX, e.clientY);
    };
  });
}
// music files dropped on the app (song_drop.js): the list of what was added, or the counts and BPMs as estimates finish
addEventListener("phrase:songs", e => {
  const d = e.detail || {};
  if (d.added && d.added.length) { LIB.pl = "00000000-0000-0000-0000-000000000003"; saveLib(); }
  loadPlaylists().then(() => loadList(true));
});
// a song added to one of our playlists from a menu: the sidebar's counts (and the list, if it's that one)
// songs added to a playlist: the list again if it's the one shown, or one being hidden (they leave the list)
const showsChange = id => { if (LIB.pl === id) return true; const h = hideIds(); for (let n = SIDE.by.get(id); n; n = SIDE.by.get(n.parent)) if (h.includes(n.id)) return true; return false; };
if (window.LibMarks) {
  LibMarks.toast = toast;   // (what a song's menu did, said on the page)
  LibMarks.fileOf = u => ((LIB.items || []).find(i => i.uuid === u) || {}).file || null;
  LibMarks.hasStems = u => ((LIB.items || []).find(i => i.uuid === u) || {}).stem === "done";
}
if (window.LibMarks) LibMarks.onPlaylists(id => loadPlaylists().then(() => { if (showsChange(id)) loadList(true); }));
// ---- songs being analysed (Analyse in a song's menu, or a song djay hasn't analysed loaded on a deck): a bar where
// the BPM is, filling by the time it should take; "waiting" for the ones behind it. The list again when the queue is
// done: the new tempos and keys
const AN = { q: new Map(), frac: 0, timer: 0 };   // q: uuid -> "running" | "waiting"
function anCells(u) {
  const st = AN.q.get(u); if (!st) return "";
  return st === "running"
    ? `<td class="n anc"><span class="lanbar" role="progressbar" aria-label="Analysing" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(AN.frac * 100)}"><b style="width:${Math.round(AN.frac * 100)}%"></b></span></td><td class="n anc"><span class="lanw">analysing</span></td>`
    : `<td class="n anc"><span class="lanw">waiting</span></td><td class="n anc"></td>`;
}
function anPoll() {
  clearTimeout(AN.timer);
  api("/api/estimate?queue=1").then(s => {
    const q = new Map((s.queue || []).map((u, i) => [u, i === 0 && s.current === u ? "running" : "waiting"]));
    AN.frac = s.current && s.expected ? Math.min(0.95, (s.elapsed || 0) / s.expected) : 0;
    const had = AN.q.size, same = q.size === AN.q.size && [...q].every(([u, v]) => AN.q.get(u) === v);
    AN.q = q;
    if (!same) { if (had && !q.size) loadList(true); else renderLib(); }   // (done: the list again, with the new tempos)
    else document.querySelectorAll("#lt .lanbar").forEach(b => { b.firstElementChild.style.width = `${Math.round(AN.frac * 100)}%`; b.setAttribute("aria-valuenow", String(Math.round(AN.frac * 100))); });
    if (q.size) AN.timer = setTimeout(anPoll, 400);
  }).catch(() => { AN.timer = setTimeout(anPoll, 3000); });
}
addEventListener("phrasedj:analysing", () => setTimeout(anPoll, 150));
setTimeout(anPoll, 1000);   // (analysing already: from another page, or before this one opened)
function loadList(quiet) {
  if (SRC.on) return SRC.on.list(quiet);
  const id = LIB.pl; if (!id) return;
  LIB.loaded = id;
  if (!quiet) { LIB.items = null; renderLib(); }
  const w = hideIds(), key = w.join(","), n = LIB.seq = (LIB.seq || 0) + 1;   // (only the latest read is shown: an older one answering after it was)
  LIB.hideKey = key;
  api(`/api/playlists/${encodeURIComponent(id)}${w.length ? `?without=${w.join(",")}` : ""}`).then(j => {
    if (LIB.seq === n && LIB.pl === id && LIB.hideKey === key) {
      // (the same as what's shown: not drawn again. The page asks every minute while you play, and a redraw of the
      // whole library stalled the waveforms)
      const sig = JSON.stringify([id, key, j.items, j.hidden, j.driveReady, j.dividers, j.dividerStyle, j.songDividers]);
      if (quiet && LIB.items && sig === LIB.sig) { refreshTempo(); return; }
      LIB.sig = sig;
      LIB.items = j.items || []; LIB.hiddenN = j.hidden || 0; LIB.drive = j.driveReady; LIB.divs = j.dividers || []; LIB.divStyle = j.dividerStyle || "line"; LIB.sdivs = j.songDividers || {}; renderLib();
    }
  }).catch(() => {});
}
// ---- Hide songs in…: songs in any of the chosen playlists, folders or djay History sessions (or played this session,
// ✓) are left out of the list, whatever it shows (Music: the whole library). The result can be kept as one of our
// playlists, or exported for djay (an XML: djay ▸ External Apps ▸ RB Collection); rows dragged out of the app carry their files
const HIDE = { ids: new Set(), hist: null, histAll: false, q: "" };
try { HIDE.ids = new Set(JSON.parse(localStorage.getItem("djay.hideIn") || "[]")); } catch (_) {}
const saveHide = () => { try { localStorage.setItem("djay.hideIn", JSON.stringify([...HIDE.ids])); } catch (_) {} };
const hideIds = () => [...HIDE.ids].filter(i => i !== "played" && i !== LIB.pl);   // (not the one shown: it would hide it all)
const hideName = i => i === "played" ? "Played this session" : (SIDE.by.get(i) || {}).name || ((HIDE.hist || []).find(h => h.id === i) || {}).name || null;
function hideBar() {
  if (!HIDE.hist && !HIDE.loading && [...HIDE.ids].some(i => i !== "played" && !SIDE.by.has(i))) {   // (a History session's name)
    HIDE.loading = true; api("/api/history").then(j => { HIDE.hist = j.sessions || []; renderLib(); }).catch(() => {});
  }
  const n = HIDE.ids.size, names = [...HIDE.ids].map(hideName).filter(Boolean);
  const hid = (LIB.hiddenN || 0) + (LIB.playedN || 0);
  return `<div class="hb"><button type="button" class="hb-pick" aria-haspopup="dialog" title="Leave out every song that's in the playlists you choose (djay's, ours, folders, djay's History sessions)">Hide songs in…</button>` +
    (n ? `<span class="hb-on" title="${esc(names.join(" · "))}">Hiding songs in ${n === 1 ? `“${esc(names[0] || "1 playlist")}”` : `${n} playlists`} (${hid} hidden)</span><button type="button" class="hb-off" aria-label="Stop hiding songs">✕</button>` +
      `<button type="button" class="hb-save" title="Keep the songs shown as a new playlist of ours">Save as playlist</button>` : "") +
    `<span class="hb-sp"></span><button type="button" class="hb-exp" title="Save the songs shown as a playlist file for djay (in djay: External Apps ▸ RB Collection ▸ Select File)">Export for djay…</button></div>`;
}
function wireHideBar() {
  const b = ($("lbar") || $("lt")).querySelector(".hb"); if (!b) return;
  b.querySelector(".hb-pick").onclick = e => hidePicker(e.currentTarget);
  const off = b.querySelector(".hb-off"); if (off) off.onclick = () => { HIDE.ids.clear(); saveHide(); loadList(true); };
  const sv = b.querySelector(".hb-save"); if (sv) sv.onclick = () => {
    if (!LIB.shown || !LIB.shown.length) { toast("No songs shown to save"); return; }
    const names = [...HIDE.ids].map(hideName).filter(Boolean);
    newItem(false, null, LIB.shown, `${pickedName() || "Songs"} – not in ${names.length > 2 ? `${names.length} playlists` : names.join(", ")}`.slice(0, 200));
  };
  b.querySelector(".hb-exp").onclick = () => exportM3U({ id: LIB.pl, without: hideIds(), only: LIB.shown || [] }, pickedName() + (HIDE.ids.size ? " (filtered)" : ""));
}
function hidePicker(anchor) {
  const m = $("hpick");
  const list = () => {
    const q = HIDE.q.trim().toLowerCase(), ok = nm => !q || nm.toLowerCase().includes(q);
    const row = (id, nm, cnt, lv) => `<label class="hp-row" style="--lv:${lv || 0}"><input type="checkbox" data-id="${esc(id)}"${HIDE.ids.has(id) ? " checked" : ""}${id === LIB.pl ? " disabled" : ""}><span class="nm">${esc(nm)}</span>${cnt != null ? `<span class="cnt">${cnt}</span>` : ""}</label>`;
    const out = [];
    if (ok("Played this session ✓")) out.push(row("played", "Played this session (✓)", window.LibMarks ? LibMarks.played.size : null));
    const walk = ns => ns.forEach(n => { if (ok(n.name)) out.push(row(n.id, n.name, n.count, n.lv)); if (n.children) walk(n.children); });
    out.push('<div class="hp-h">Playlists</div>'); walk(SIDE.tree);
    // your sets in Phrase DJ (play_history.py), then djay's History sessions (only when there are some)
    const group = (title, list, none) => {
      out.push(`<div class="hp-h">${title}</div>`);
      if (!HIDE.hist) { out.push('<p class="hp-note">Loading…</p>'); return; }
      const hs = list.filter(h => ok(h.name)), cut = HIDE.histAll || q ? hs : hs.slice(0, 20);
      cut.forEach(h => out.push(row(h.id, h.name.replace(/^(History|Set) · /, "") + (h.modes ? ` · ${h.modes.join(", ")}` : ""), h.count)));
      if (cut.length < hs.length) out.push(`<button type="button" class="hp-more">${hs.length - cut.length} more…</button>`);
      if (!hs.length) out.push(`<p class="hp-note">${none}</p>`);
    };
    const hist = HIDE.hist || [], djayHist = hist.filter(h => h.source !== "phrase");
    group("Your sets", hist.filter(h => h.source === "phrase"), "None yet: songs you play on the decks are kept here, a set per night");
    if (!HIDE.hist || djayHist.length) group("djay History", djayHist, "None");
    return out.join("");
  };
  m.innerHTML = `<input type="search" class="hp-q" placeholder="Find a playlist or a date" aria-label="Find a playlist or a date" value="${esc(HIDE.q)}"><div class="hp-list">${list()}</div>
    <div class="hp-foot"><span class="hp-n"></span><button type="button" class="hp-clear">Clear</button><button type="button" class="hp-done">Done</button></div>`;
  const body = m.querySelector(".hp-list"), count = () => { m.querySelector(".hp-n").textContent = HIDE.ids.size ? `${HIDE.ids.size} chosen` : "None chosen"; };
  const redraw = () => { const t = body.scrollTop; body.innerHTML = list(); body.scrollTop = t; count(); };
  count();
  m.hidden = false;
  const r = anchor.getBoundingClientRect(), w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = `${Math.max(6, Math.min(r.left, innerWidth - w - 6))}px`; m.style.top = `${r.bottom + h + 10 < innerHeight ? r.bottom + 4 : Math.max(6, r.top - h - 4)}px`;
  let changed = false;
  const close = () => { m.hidden = true; removeEventListener("pointerdown", away, true); removeEventListener("keydown", key, true); if (changed) { saveHide(); loadList(true); } };
  const away = e => { if (!m.contains(e.target) && e.target !== anchor) close(); };
  const key = e => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); } };
  addEventListener("pointerdown", away, true); addEventListener("keydown", key, true);
  body.onchange = e => { const c = e.target.closest("input[data-id]"); if (!c) return; if (c.checked) HIDE.ids.add(c.dataset.id); else HIDE.ids.delete(c.dataset.id); changed = true; count(); };
  body.onclick = e => { if (e.target.closest(".hp-more")) { HIDE.histAll = true; redraw(); } };
  const qi = m.querySelector(".hp-q"); qi.oninput = () => { HIDE.q = qi.value; redraw(); }; qi.onkeydown = e => e.stopPropagation(); qi.focus();
  m.querySelector(".hp-clear").onclick = () => { HIDE.ids.clear(); changed = true; redraw(); };
  m.querySelector(".hp-done").onclick = close;
  api("/api/history").then(j => { HIDE.hist = j.sessions || []; if (!m.hidden) redraw(); }).catch(() => { HIDE.hist = HIDE.hist || []; if (!m.hidden) redraw(); });   // (each time: tonight's set grows)
}
// a playlist file for djay (Rekordbox-style XML, which djay imports; it has no .m3u import): the server writes the text (songs with a file on this Mac; streaming ones left out), the app asks
// where to save it
const SAVED = {};
window.__savedFile = (id, r) => { const f = SAVED[id]; delete SAVED[id]; if (f) f(r || {}); };
function exportM3U(body, name) {
  api("/api/djay-xml", body).then(j => {
    if (!j.songs) { toast(j.skipped ? `None of these ${j.skipped} songs has a file on this Mac (streaming): nothing to export` : "No songs to export"); return; }
    const id = String(Math.random()).slice(2);
    SAVED[id] = r => { if (r.ok) toast(`Saved ${j.songs} song${j.songs === 1 ? "" : "s"}${j.skipped ? ` (${j.skipped} streaming left out)` : ""}: in djay, External Apps ▸ RB Collection ▸ Select File (Configure, to switch files)`); else if (r.error) toast(`Couldn't save: ${r.error}`); };
    post({ cmd: "saveFile", id, name: `${(name || j.name || "Playlist").replace(/[\/:]/g, "-")} (for djay).xml`, text: j.text });
  }).catch(e => toast(`Couldn't export: ${e.message}`));
}
let qTimer = 0;   // (the list drawn once typing pauses, not at every key: ~140 ms each with the whole library showing)
$("q").oninput = () => { LIB.filter = $("q").value; clearTimeout(qTimer); qTimer = setTimeout(renderLib, 150); };
// Only the tempo differences depend on the playing deck. Keep the rows, selection and edits in place.
let shownTempo = null;
function tempoDiff(bpm, ref) {
  if (!ref) return "";
  const d = (bpm / ref - 1) * 100;
  return `${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}%`;
}
function refreshTempo() {
  const ref = h.refBpm();
  if (SRC.on || ref === shownTempo) return;
  shownTempo = ref;
  $("lt").querySelectorAll(".tag[data-bpm]").forEach(el => {
    const text = tempoDiff(+el.dataset.bpm, ref);
    if (el.textContent !== text) el.textContent = text;
  });
}
function renderLib() {
  if (SRC.on) return SRC.on.render();
  // a title / artist being typed in its row: not now (the redraw replaced the row under the typing, losing the edit or
  // saving it half typed). Finishing the edit draws the list, with whatever changed meanwhile
  if ($("lt").querySelector("tr.editing")) return;
  const lt = $("lt"), items = LIB.items, f = LIB.filter.trim().toLowerCase(), so = LIB.pl === CHECK ? LIB.checkSort || { by: "n", dir: 1 } : LIB.sort;
  if (!items) { lt.innerHTML = '<p class="empty">Loading…</p>'; return; }
  const val = (it, by) => by === "title" || by === "artist" ? (it[by] || "").toLowerCase() : by === "bpm" ? (it.bpm ? +it.bpm : null) : by === "key" ? camRank(it.key) : by === "rating" ? it.rating || 0 : it.n;
  const LM = window.LibMarks;
  const hp = HIDE.ids.has("played") && LM ? LM.played : null;
  LIB.playedN = hp ? items.filter(it => hp.has(it.uuid)).length : 0;
  // songs treated as dividers: drawn as one in the playlist's own order; left out when it's sorted or searched
  const sdiv = u => !!(LIB.sdivs && LIB.sdivs[u]), inOrder = so.by === "n" && so.dir > 0 && !f;
  // (each song's sort key worked out once, not at every comparison)
  const shown = items.filter(it => (!f || `${it.title} ${it.artist}`.toLowerCase().includes(f)) && !(LM && LM.hidden(it.uuid)) && !(hp && hp.has(it.uuid)) && (inOrder || !sdiv(it.uuid)))
    .map(it => [it, val(it, so.by)]).sort(([a, x], [b, y]) => {
      if (x == null || y == null) return (x == null) - (y == null) || a.n - b.n;
      return so.dir * (typeof x === "string" ? COLL.compare(x, y) : x - y) || a.n - b.n;
    }).map(p => p[0]);
  shownTempo = h.refBpm();
  LIB.shown = shown.filter(it => !sdiv(it.uuid)).map(it => it.uuid);
  const divAt = dividersAt(items, shown, so);
  // the list's tools: in the header between Search and Open (#lbar: TWO / FOUR DECK), else above the list
  const bars = (LM ? LM.bar() : "") + hideBar(), slot = $("lbar");
  if (slot) slot.innerHTML = `<span class="lsep s1"></span>${bars}<span class="lsep s2"></span><span class="lsep s3"></span>`;
  lt.innerHTML = (slot ? "" : bars) + `<table><thead><tr>${LM ? LM.head() : "<th></th>"}${COLS.map(([by, l]) => `<th${so.by === by ? ` aria-sort="${so.dir > 0 ? "ascending" : "descending"}"` : ""}><button type="button" data-by="${by}">${l}${so.by === by ? (so.dir > 0 ? " ▲" : " ▼") : ""}</button></th>`).join("")}
    ${LIB.pl === CHECK ? '<th><span class="th">Beat grid</span></th>' : ""}<th><span style="display:block;padding:6px 8px">Data</span></th>${h.lastHead}</tr></thead><tbody>${
    shown.length ? shown.map((it, si) => (divAt.get(si) || []).map(divRow).join("") + (sdiv(it.uuid) ? sdivRow(it) : (() => {
      const k = keyOf(it.key), cur = h.isCurrent(it.uuid);
      return `<tr class="row${cur ? " cur" : ""}" draggable="true" data-u="${esc(it.uuid)}"><td class="lmc">${LM ? LM.cell(it.uuid, it) : ""}</td><td class="n num">${it.n ?? ""}</td><td title="${esc(mineTip(it, "title", it.title))}">${artCell(it.uuid)}${mineCell(it, "title", it.title || "–")}</td><td title="${esc(mineTip(it, "artist", it.artist))}">${mineCell(it, "artist", it.artist || "")}</td>
        ${anCells(it.uuid) || `<td class="n"${it.estimated ? ' title="Phrase DJ\'s own grid, worked out from the audio"' : ""}>${bpmCell(it)}${it.bpm ? ` <span class="tag" data-bpm="${+it.bpm}">${tempoDiff(it.bpm, shownTempo)}</span>` : ""}</td><td class="n"${mine(it, "key") ? ' title="Yours: set by hand in PHRASE EDITOR (Phrase DJ only)"' : it.keyEstimated ? ' title="Phrase\'s estimate: djay hasn\'t analysed this song"' : ""}>${k ? `${mine(it, "key") ? `<span class="mine">${esc(k.name)}</span>` : esc(k.name)} <span class="tag">${k.camelot}</span>` : "–"}</td>`}
        <td class="stars${mine(it, "rating") ? " mine" : ""}"${mine(it, "rating") ? ` title="${esc(mineTip(it, "rating"))}"` : ""}>${starsCell(it)}</td>
        ${LIB.pl === CHECK ? `<td class="grid-review" title="${esc(it.check?.why || "")}">${esc(it.check?.label || "–")}</td>` : ""}
        <td class="datac">${dataIcons(it)}</td>
        ${h.lastCell(it)}</tr>`;
    })())).join("") + (divAt.get(shown.length) || []).map(divRow).join("") : `<tr><td colspan="99" class="empty">${f ? "No match" : HIDE.ids.size && items.length ? "Every song here is in the playlists you're hiding" : "This playlist is empty"}</td></tr>`}</tbody></table>`;
  wireHideBar(); wireStems();
  if (!lt.dataset.artWired) {   // no album art: a blank square in its place, so the titles stay lined up
    lt.dataset.artWired = "1";
    lt.addEventListener("error", e => {
      const im = e.target;
      if (!(im instanceof HTMLImageElement) || !im.classList.contains("art")) return;
      const tr = im.closest("tr.row"); if (tr) ART_NONE.add(tr.dataset.u);
      const b = document.createElement("span"); b.className = "art"; b.setAttribute("aria-hidden", "true"); im.replaceWith(b);
    }, true);
  }
  lt.querySelectorAll("th button").forEach(b => b.onclick = () => { const to = so.by === b.dataset.by ? { by: so.by, dir: -so.dir } : { by: b.dataset.by, dir: b.dataset.by === "rating" ? -1 : 1 }; if (LIB.pl === CHECK) LIB.checkSort = to; else { LIB.sort = to; saveLib(); } renderLib(); });
  lt.querySelectorAll("tr.row").forEach(tr => {
    tr.ondragstart = e => {
      const u = tr.dataset.u, sel = LM && LM.sel.has(u) && LM.sel.size > 1 ? (LIB.shown || []).filter(v => LM.sel.has(v)) : [u];
      e.dataTransfer.setData(SONGS, u); if (sel.length > 1) e.dataTransfer.setData(MANY, sel.join(","));
      e.dataTransfer.effectAllowed = "copy"; SONG_DRAG = { us: sel };
      // (the songs' files, so a drop outside the app — djay's playlist, Finder — gets them: the app adds them to the drag)
      const by = new Map(items.map(it => [it.uuid, it])), paths = sel.map(v => (by.get(v) || {}).file).filter(Boolean);
      if (paths.length && window.__NATIVE_ENGINE) post({ cmd: "dragFiles", paths });
    };
    tr.ondragend = songDragEnd;
    h.wireRow(tr);
    tr.oncontextmenu = e => { e.preventDefault(); songMenu(tr.dataset.u, e.clientX, e.clientY); };
    tr.querySelectorAll(".rate button").forEach(b => {
      b.onclick = e => { e.stopPropagation(); const it = (LIB.items || []).find(i => i.uuid === tr.dataset.u), n = +b.dataset.r; if (it) editSong(it.uuid, "rating", (it.rating || 0) === n ? 0 : n); };
      b.ondblclick = b.onpointerdown = e => e.stopPropagation();
    });
  });
  wireDividers(lt); wireSongDividers(lt);
  if (LM) LM.mark();
  h.rendered();
}
// ---- Spotify (spotify_sync.py; set up in Settings ▸ Library ▸ Spotify): the account's Liked Songs and playlists in
// the sidebar, one's tracks in the list. Songs already here load as in the library; the others are got from YouTube
// (Get: one; Sync playlist: every one, and its Phrase DJ playlist, in the sidebar's Spotify folder, made or updated)
const SP = { st: null, err: null, busy: false, t: 0, lists: null, listsErr: null, pl: "", name: "", mine: false, sync: "", f: "", tracks: null, tid: null, sig: "", tErr: null, asked: new Set() };
const SP_SYNC = { "": "All sync states", full: "Fully synced", partial: "Partially synced", none: "Not synced", unknown: "Sync status unavailable" };
try { const sv = JSON.parse(localStorage.getItem("djay.spotify") || "null"); if (sv) { SP.pl = sv.pl || ""; SP.name = sv.name || ""; SP.mine = !!sv.mine; SP.sync = Object.hasOwn(SP_SYNC, sv.sync) ? sv.sync : ""; } } catch (_) {}
const spSave = () => { try { localStorage.setItem("djay.spotify", JSON.stringify({ pl: SP.pl, name: SP.name, mine: SP.mine, sync: SP.sync })); } catch (_) {} };
const spOn = () => !!SRC.on && SRC.on.id === "spotify";
const spJob = () => (SP.st && SP.st.job) || {};
const spPicked = () => SP.pl ? (SP.lists || []).find(p => p.id === SP.pl) || { id: SP.pl, name: SP.name || "Playlist" } : null;
const mss = s => { s = Math.round(s || 0); return s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : ""; };
// how sure a song's data is, as two small icons: its stems (a saved STEM file, being made, or none: real-time only) and
// djay Pro's analysis (its BPM, grid and key; without it, Phrase DJ's own estimate). Faint: not there
const STEMS_ICON = '<svg viewBox="0 0 12 12" aria-hidden="true"><rect x="1" y="1.5" width="10" height="1.6" rx=".8"/><rect x="1" y="4.1" width="10" height="1.6" rx=".8"/><rect x="1" y="6.7" width="10" height="1.6" rx=".8"/><rect x="1" y="9.3" width="10" height="1.6" rx=".8"/></svg>';
function dataIcons(it) {
  const s = it.stem, st = s === "done" ? ["on", "Stems saved (a STEM file)"] : s === "running" ? ["run", `Stems being made${it.pct != null ? ` (${Math.round(it.pct)}%)` : ""}`]
    : s === "queued" ? ["run", "Stems queued"] : s === "error" ? ["bad", "Stems failed: click to try again"] : ["off", "No saved stems (real-time while it plays): click to separate and save them"];
  const dj = it.grid6 === "seen" ? ["on", `djay Pro 6's beat grid, as djay draws it (learned by watching djay): ${it.grid6About}`]
    : it.grid6 === "rebuilt" || it.grid6 === "pinned" ? ["on", `djay Pro 6's beat grid, worked out from what djay 6 keeps readable: ${it.grid6About}`]
    : it.djay ? ["on", "djay Pro has analysed it: its BPM, beat grid and key"]
    : it.grid6 ? ["off", `Phrase DJ's own estimate, with djay Pro 6's help: ${it.grid6About}`]
    : it.djay6 ? ["off", `djay Pro 6 has analysed it: its BPM and key are here, but djay 6 keeps its beat grid in a form other apps can't read, so ${it.estimated ? "the grid is Phrase DJ's own estimate" : "it has no grid until Phrase DJ works one out"}`]
    : ["off", !it.bpm ? "Not analysed yet" : it.estimated ? "Not analysed by djay Pro: Phrase DJ's own estimate" : "Not analysed by djay Pro: its grid came from another DJ app or the file"];
  // (no saved stems, or they failed: the icon is a button that queues them)
  const stem = st[0] === "off" || st[0] === "bad" ? `<button type="button" class="di-s ${st[0]}" data-stem="${esc(it.uuid)}" title="${st[1]}" aria-label="${st[1]}">${STEMS_ICON}</button>`
    : `<span class="di-s ${st[0]}" title="${st[1]}" aria-label="${st[1]}">${STEMS_ICON}</span>`;
  return `<span class="di">${stem}<span class="di-d ${dj[0]}" title="${esc(dj[1])}" aria-label="${esc(dj[1])}">djay</span></span>`;
}
// saved stems for these songs, queued as a song's menu queues them (LibMarks.separateStems: it says what
// happened, the activity menu follows them); the rows show them queued at once, from whichever menu they were
const stemRows = () => { if (spOn()) spRender(); else renderLib(); };
function separateStems(uuids) {
  const LM = window.LibMarks; if (!LM) return Promise.resolve();
  return LM.separateStems(uuids, toast).then(j => { if (!j) stemRows(); });   // (failed: the row's button again)
}
addEventListener("phrasedj:stemsqueued", e => {
  const q = new Set(e.detail);
  for (const it of [...(LIB.items || []), ...(SP.tracks || [])]) if (q.has(it.uuid)) it.stem = "queued";
  stemRows();
});
// (once, on the list: its rows are drawn again and again; a click on the button never selects or loads its row)
function wireStems() {
  const lt = $("lt"); if (!lt || lt.dataset.stemWired) return;
  lt.dataset.stemWired = "1";
  const btn = e => e.target.closest && e.target.closest("[data-stem]");
  lt.addEventListener("click", e => { const b = btn(e); if (!b) return; e.stopPropagation(); b.disabled = true; separateStems([b.dataset.stem]); }, true);
  for (const t of ["dblclick", "pointerdown"]) lt.addEventListener(t, e => { if (btn(e)) e.stopPropagation(); }, true);
}
const bpmCell = it => it.bpm ? Math.round(it.bpm) : "–";
const HEART = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M8 13.5S2 10 2 6.2A3 3 0 0 1 8 4.6a3 3 0 0 1 6 1.6C14 10 8 13.5 8 13.5z" stroke-linejoin="round"/></svg>';
// the login and the sync: read now, then again while something's happening (a login in the browser: every 1.5 s; a
// sync: every 2 s; not logged in with the tab up: every 4 s, for a set up or login done in Settings)
function spState() {
  if (SP.busy) return Promise.resolve(); SP.busy = true;
  return api("/api/spotify").then(j => { SP.err = null; spSet(j); })
    .catch(e => { SP.err = e.message; if (spOn() && !SP.st) { spSide(); spRender(); } })
    .finally(() => { SP.busy = false; spTick(); });
}
function spTick() {
  clearTimeout(SP.t); SP.t = 0;
  const s = SP.st, j = spJob();
  const ms = s && s.waiting ? 1500 : j.running || (j.queued || []).length ? 2000 : spOn() && !(s && s.linked) ? 4000 : 0;
  if (ms) SP.t = setTimeout(spState, ms);
}
const spJobSet = j => { spSet({ ...(SP.st || {}), job: j }); spTick(); };
// what changed since the last read: the account (the sidebar, its playlists), the sync (its tools; a song got, or the
// sync over: the list read again, and the Library tab's playlists, for the new songs)
function spSet(b) {
  const a = SP.st; SP.st = b;
  const who = s => s ? JSON.stringify([s.clientId, s.linked, s.user && s.user.id, s.accounts, s.waiting, s.loginError]) : "";
  if (who(a) !== who(b)) {
    if (((a && a.user) || {}).id !== (b.user || {}).id) { SP.lists = null; SP.tracks = null; SP.tid = null; }   // (another account: its own playlists)
    if (spOn()) { spSide(); if (b.linked && !SP.lists) spLists(); spList(true); }
  }
  const ja = (a && a.job) || {}, jb = b.job || {};
  const ended = !!ja.running && !jb.running, moved = jb.done !== ja.done || jb.currentId !== ja.currentId || jb.id !== ja.id;
  if (!jb.running && !(jb.queued || []).length) SP.asked.clear();
  if (ended || (jb.running && jb.id !== ja.id)) { if (SP.lists) spLists(); if (ended) loadPlaylists(); }
  if (spOn() && (ended || (jb.running && moved))) spList(true);
  if (spOn() && JSON.stringify(ja) !== JSON.stringify(jb)) { spBarUpdate(); spMarks(); }
}
function spLists(fresh) {
  return api(`/api/spotify/playlists${fresh ? "?fresh=1" : ""}`).then(j => {
    SP.lists = j.playlists || []; SP.listsErr = null;
    const p = SP.lists.find(x => x.id === SP.pl); if (p && p.name !== SP.name) { SP.name = p.name; spSave(); }
    if (spOn()) { spRowsUpdate(); spHead(); }
  }).catch(e => { SP.listsErr = e.message; if (spOn()) spRowsUpdate(); });
}
// the picked playlist's tracks (quiet: drawn again only if they changed; the server keeps them, so it's cheap)
function spList(quiet, fresh) {
  const id = SP.pl;
  if (!SP.st || !SP.st.linked || !id) { if (spOn()) spRender(); return Promise.resolve(); }
  if (!quiet || SP.tid !== id) { SP.tid = id; SP.tracks = null; SP.tErr = null; spRender(); }
  return api(`/api/spotify/tracks?id=${encodeURIComponent(id)}${fresh ? "&fresh=1" : ""}`).then(j => {
    if (SP.pl !== id) return;
    const ts = j.tracks || [], sig = JSON.stringify(ts);
    if (SP.tracks && sig === SP.sig) return;
    SP.sig = sig; SP.tracks = ts; SP.tErr = null;
    if (SP.lists) spLists();
    if (spOn()) spRender();
  }).catch(e => { if (SP.pl !== id) return; SP.tErr = e.message; if (!SP.tracks && spOn()) spRender(); });
}
function spShow() {
  spSide(); spRender(); spState();
  if (SP.st && SP.st.linked) { if (!SP.lists) spLists(); spList(true); }
}
function spPick(id) {
  if (SP.pl === id) return;
  const p = (SP.lists || []).find(x => x.id === id); SP.pl = id; SP.name = p ? p.name : ""; spSave();
  $("side").querySelectorAll(".sprow").forEach(r => { const on = r.dataset.sp === id; r.setAttribute("aria-selected", on); r.tabIndex = on ? 0 : -1; });
  spList();
}
function spLogin() {
  api("/api/spotify/login", {}).catch(e => toast(`Couldn't start the login: ${e.message}`)).finally(spState);
}
function spSync(body) {
  return api("/api/spotify/sync", body).then(spJobSet).catch(e => {
    (body.tracks || []).forEach(i => SP.asked.delete(i)); spMarks();
    toast(`Couldn't get ${body.tracks ? "it" : "the playlist"}: ${e.message}`);
  });
}
// songs got one at a time (Get, or the failures again): into the playlist they're from
function spGet(ids, p = spPicked()) {
  const j = spJob();
  ids = ids.filter(i => !SP.asked.has(i) && !(j.running && j.currentId === i));
  if (!p || !ids.length) return;
  ids.forEach(i => SP.asked.add(i)); spMarks();
  spSync({ id: p.id, name: p.name, tracks: ids });
}
// ---- its sidebar: set up (Settings), log in, or the account and its playlists (Liked Songs first)
function spRows() {
  if (!SP.lists) return `<p class="sp-note">${SP.listsErr ? `<span class="sp-err">Couldn't read your playlists: ${esc(SP.listsErr)}</span>` : "Loading your playlists…"}</p>`;
  const f = SP.f.trim().toLowerCase(), ok = p => (!SP.mine || p.mine) && (!SP.sync || p.syncStatus === SP.sync) && (!f || `${p.name} ${p.owner || ""}`.toLowerCase().includes(f));
  const row = p => `<div class="sprow" role="option" tabindex="${p.id === SP.pl ? 0 : -1}" data-sp="${esc(p.id)}" aria-selected="${p.id === SP.pl}"
    title="${esc(`${p.name}${p.owner && !p.mine ? ` (${p.owner}'s)` : ""}: ${p.count ?? "Unknown number of"} track${p.count === 1 ? "" : "s"} · ${SP_SYNC[p.syncStatus] || SP_SYNC.unknown}`)}">${p.id === "liked" ? HEART : SVG.pl}<span class="nm">${esc(p.name)}</span>${p.syncStatus === "full" || p.syncStatus === "partial" ? `<span class="sp-syn" aria-label="${SP_SYNC[p.syncStatus]}">${p.synced ? "✓" : "◐"}</span>` : ""}<span class="cnt">${p.count ?? "?"}</span></div>`;
  const liked = SP.lists.filter(p => p.id === "liked" && ok(p)), rest = SP.lists.filter(p => p.id !== "liked" && ok(p));
  return liked.map(row).join("") + '<div class="gap"></div><div class="sh"><span>Playlists</span></div>'
    + (rest.length ? rest.map(row).join("") : `<p class="sp-note">${f || SP.mine || SP.sync ? "None match" : "No playlists"}</p>`);
}
function spRowsUpdate() {
  const box = $("side").querySelector(".sp-list"); if (!box) return;
  box.innerHTML = spRows();
  if (!box.querySelector('.sprow[tabindex="0"]')) { const r = box.querySelector(".sprow"); if (r) r.tabIndex = 0; }
}
function spSide() {
  if (!spOn()) return;
  const side = $("side"), s = SP.st, act = document.activeElement;
  const keep = act && side.contains(act) && act.classList.contains("sp-f") ? [act.selectionStart, act.selectionEnd] : null, top = side.scrollTop;   // (typing in the filter: kept)
  let body;
  if (!s) { body = `<p class="sp-note">${SP.err ? `<span class="sp-err">Couldn't reach Spotify here: ${esc(SP.err)}</span>` : "Loading…"}</p>`; if (!SP.busy) spState(); }
  else if (!s.clientId) body = '<p class="sp-note"><b>Experimental:</b> songs come from YouTube, matched to your Spotify playlists, so you need both accounts, and now and then a match is another version.</p><p class="sp-note">Spotify needs setting up first: your own Spotify app\'s Client ID, in Settings ▸ Library ▸ Spotify.</p><button type="button" class="sp-go sp-setup">Set Up in Settings…</button>';
  else if (!s.linked) body = `<p class="sp-note"><b>Experimental:</b> songs come from YouTube, matched to your Spotify playlists, so you need both accounts, and now and then a match is another version.</p><p class="sp-note">Log in to see your Liked Songs and playlists, and get their songs into your library.</p>
    <button type="button" class="sp-go sp-login"${s.waiting ? " disabled" : ""}>Log in to Spotify…</button>${s.waiting ? '<p class="sp-note">Waiting for you to log in, in your browser…</p>' : ""}${s.loginError ? `<p class="sp-note sp-err">${esc(s.loginError)}</p>` : ""}`;
  else {
    const accts = s.accounts || [], me = s.user || {};
    body = `<div class="sp-acct">${accts.length > 1 ? `<select aria-label="Spotify account">${accts.map(a => `<option value="${esc(a.id)}"${a.id === me.id ? " selected" : ""}>${esc(a.name || a.id)}</option>`).join("")}</select>`
      : `<span class="who" title="Logged in to Spotify as ${esc(me.name || me.id || "")}">${esc(me.name || me.id || "")}</span>`}<button type="button" class="sp-more" aria-haspopup="menu" aria-label="Spotify account: add one, or log out" title="Add an account, or log out">⋯</button></div>
      ${s.waiting ? '<p class="sp-note">Log in with the other account in your browser…</p>' : ""}${s.loginError ? `<p class="sp-note sp-err">${esc(s.loginError)}</p>` : ""}
      <div class="sp-tools"><input type="search" class="sp-f" placeholder="Filter playlists" aria-label="Filter playlists" value="${esc(SP.f)}"><button type="button" class="sp-refresh" aria-label="Refresh playlists" title="Read your playlists from Spotify again">&#8635;</button></div>
      <label class="sp-mine"><input type="checkbox"${SP.mine ? " checked" : ""}> Only mine</label>
      <label class="sp-sync" title="Based on each playlist's last-read tracks. Open a playlist to update its status.">Sync status <select aria-label="Filter playlists by sync status">${Object.entries(SP_SYNC).map(([v, label]) => `<option value="${v}"${SP.sync === v ? " selected" : ""}>${label}</option>`).join("")}</select></label>
      <div class="sp-list" role="listbox" aria-label="Spotify playlists"></div>`;
  }
  side.innerHTML = body;
  spRowsUpdate(); side.scrollTop = top;
  const q = c => side.querySelector(c);
  if (q(".sp-setup")) q(".sp-setup").onclick = () => { if (window.__openSettings) window.__openSettings("#row=Spotify"); else location.href = "/settings#row=Spotify"; };
  if (q(".sp-login")) q(".sp-login").onclick = spLogin;
  const sel = q(".sp-acct select");
  if (sel) sel.onchange = () => api("/api/spotify/switch", { user: sel.value }).then(spSet).catch(e => { toast(`Couldn't switch: ${e.message}`); spSide(); }).finally(spTick);
  if (q(".sp-more")) q(".sp-more").onclick = e => {
    const r = e.currentTarget.getBoundingClientRect(), me = s.user || {};
    sideMenu(r.left, r.bottom + 4, [["Add Account…", spLogin], "-", [`Log Out of “${me.name || me.id}”…`, () => {
      if (confirm(`Log out of the Spotify account “${me.name || me.id}”? Songs already got stay in your library.`))
        api("/api/spotify/logout", { user: me.id }).then(spSet).catch(err => toast(`Couldn't log out: ${err.message}`)).finally(spTick);
    }]]);
  };
  const fi = q(".sp-f");
  if (fi) {
    fi.oninput = () => { SP.f = fi.value; spRowsUpdate(); };
    fi.onkeydown = e => { e.stopPropagation(); if (e.key === "ArrowDown") { const r = side.querySelector(".sprow"); if (r) { e.preventDefault(); r.focus(); } } };
    if (keep) { fi.focus(); fi.setSelectionRange(keep[0], keep[1]); }
  }
  const mi = q(".sp-mine input"); if (mi) mi.onchange = () => { SP.mine = mi.checked; spSave(); spRowsUpdate(); };
  const sy = q(".sp-sync select"); if (sy) sy.onchange = () => { SP.sync = sy.value; spSave(); spRowsUpdate(); };
  if (q(".sp-refresh")) q(".sp-refresh").onclick = e => {
    const b = e.currentTarget; b.disabled = true;
    Promise.all([spLists(true), SP.pl ? spList(true, true) : null]).finally(() => { b.disabled = false; });
  };
  const list = q(".sp-list");
  if (list) {
    list.onclick = e => { const r = e.target.closest(".sprow"); if (r) spPick(r.dataset.sp); };
    list.onkeydown = e => {
      const r = e.target.closest(".sprow"); if (!r) return;
      const rows = [...list.querySelectorAll(".sprow")], i = rows.indexOf(r);
      const go = j => { const x = rows[Math.max(0, Math.min(rows.length - 1, j))]; if (x) { rows.forEach(y => y.tabIndex = -1); x.tabIndex = 0; x.focus(); } };
      if (e.key === "ArrowDown") go(i + 1); else if (e.key === "ArrowUp") go(i - 1); else if (e.key === "Enter" || e.key === " ") spPick(r.dataset.sp); else return;
      e.preventDefault(); e.stopPropagation();
    };
  }
  spHead();
}
// ---- its list: the header, the tools (Sync playlist, the sync running, Stop, what failed), the tracks
function spHead() {
  if (!spOn()) return;
  const p = spPicked(), ts = SP.tid === SP.pl ? SP.tracks : null, here = ts ? ts.filter(t => t.uuid).length : 0;
  $("lname").innerHTML = p && SP.st && SP.st.linked ? `${esc(p.name)}${ts ? `<span class="c">${ts.length} track${ts.length === 1 ? "" : "s"}, ${here} here</span>` : ""}` : "Spotify";
}
function spBarHtml() {
  const s = SP.st, j = spJob(), p = spPicked(), out = [];
  if (s && s.linked && p) out.push(`<button type="button" class="sp-sync" title="Get every song of “${esc(p.name)}” that isn't here (from YouTube) into your library, and make or update its playlist in the Library's Spotify folder">Sync playlist</button>`);
  if (j.running) {
    const n = j.total ? ` ${Math.min(j.done + 1, j.total)} of ${j.total}` : "", q = (j.queued || []).length;
    const t = `${j.song ? `${j.song} (from ${j.playlist})` : j.playlist || "Spotify"}: ${j.phase || "syncing"}${j.song ? "" : n}${j.current && !j.song ? `: ${j.current}` : ""}…${q ? ` (then ${q} queued)` : ""}`;
    out.push(`<span class="sp-job" title="${esc(t)}">${esc(t)}</span><button type="button" class="sp-stop" title="Stop this sync, and drop those queued">Stop</button>`);
  } else if (j.error) out.push(`<span class="sp-job sp-err" title="${esc(j.error)}">${esc(`${j.playlist ? `${j.playlist}: ` : ""}${j.error}`)}</span>`);
  else if (j.result) { const r = j.result; out.push(`<span class="sp-job">${esc(`Last sync, ${j.playlist || "Spotify"}: ${r.downloaded} got, ${r.already} already here${r.failed ? `, ${r.failed} failed` : ""}`)}</span>`); }
  const fl = j.failed || [];
  if (fl.length) out.push(`<button type="button" class="sp-failed" aria-haspopup="menu" title="The songs that couldn't be got, and why">${fl.length} failed…</button>`);
  return `<div class="sp-bar" role="group" aria-label="Spotify sync">${out.join("")}</div>`;
}
function spBarUpdate() {
  const slot = $("lbar"), b = (slot || $("lt")).querySelector(".sp-bar");
  if (b) b.outerHTML = spBarHtml(); else if (slot) slot.innerHTML = spBarHtml(); else return;
  spWireBar();
}
function spWireBar() {
  const b = ($("lbar") || $("lt")).querySelector(".sp-bar"); if (!b) return;
  const q = c => b.querySelector(c);
  if (q(".sp-sync")) q(".sp-sync").onclick = () => {
    const p = spPicked(), ts = SP.tid === SP.pl ? SP.tracks : null, n = ts ? ts.filter(t => !t.uuid).length : null;
    if (!p) return;
    if (n != null && n > 20 && !confirm(`Get the ${n} songs of “${p.name}” that aren't here? They come from YouTube one at a time, so it takes a while.`)) return;
    spSync({ id: p.id, name: p.name });
  };
  if (q(".sp-stop")) q(".sp-stop").onclick = () => api("/api/spotify/stop", {}).then(spJobSet).catch(e => toast(`Couldn't stop: ${e.message}`));
  if (q(".sp-failed")) q(".sp-failed").onclick = e => {
    const r = e.currentTarget.getBoundingClientRect(), j = spJob(), fl = j.failed || [], cut = s => s.length > 90 ? `${s.slice(0, 89)}…` : s;
    sideMenu(r.left, r.bottom + 4, [...fl.slice(0, 25).map(f => [cut(`${f.artist ? `${f.artist} - ` : ""}${f.title}: ${f.why}`), null]),
      ...(fl.length > 25 ? [[`and ${fl.length - 25} more`, null]] : []), "-", ["Try Them Again", j.id ? () => spGet(fl.map(f => f.id), { id: j.id, name: j.playlist }) : null]]);
  };
}
// a track's first cell: ✓ here, Getting… (the one the sync is on), Queued (asked for), else Get
function spSt(t) {
  const j = spJob();
  if (t.uuid) return '<span class="sp-ok" title="In your library">✓</span>';
  if (j.running && j.currentId === t.id) return '<span class="tag">Getting…</span>';
  if (SP.asked.has(t.id)) return '<span class="tag">Queued</span>';
  const f = (j.failed || []).find(x => x.id === t.id);
  return `<button type="button" class="sp-get${f ? " sp-bad" : ""}" title="${esc(f ? `Couldn't get it last time (${f.why}): try again` : "Get this song (from YouTube) into your library")}">Get</button>`;
}
function spMarks() {   // (the sync moved on: only the first cells of the songs not here, not the whole list)
  const by = new Map((SP.tracks || []).map(t => [t.id, t]));
  $("lt").querySelectorAll("tr.sp-off").forEach(tr => { const t = by.get(tr.dataset.sp), td = tr.firstElementChild, v = t && spSt(t); if (v && td.dataset.v !== v) { td.innerHTML = v; td.dataset.v = v; } });
}
function spRender() {
  if (!spOn()) return;   // (Library's tab is up: its list stays)
  const lt = $("lt"), s = SP.st, slot = $("lbar"), p = spPicked(), ts = SP.tid === SP.pl ? SP.tracks : null;
  spHead();
  const bar = spBarHtml();
  if (slot) slot.innerHTML = bar;
  let body;
  if (!s) body = `<p class="empty">${SP.err ? `Couldn't reach Spotify here: ${esc(SP.err)}` : "Loading…"}</p>`;
  else if (!s.clientId) body = '<p class="empty">Spotify isn\'t set up yet: see the sidebar</p>';
  else if (!s.linked) body = '<p class="empty">Log in to Spotify (in the sidebar) to see your playlists here</p>';
  else if (!p) body = '<p class="empty">Pick Liked Songs or a playlist in the sidebar</p>';
  else if (!ts) body = `<p class="empty">${SP.tErr ? `Couldn't read the playlist: ${esc(SP.tErr)}` : "Loading…"}</p>`;
  else {
    const f = LIB.filter.trim().toLowerCase(), last = h.lastHead ? "<td></td>" : "", th = l => `<th><span class="th">${l}</span></th>`;
    const shown = ts.map((t, i) => [t, i]).filter(([t]) => !f || `${t.title} ${t.artist} ${t.album}`.toLowerCase().includes(f));
    // (BPM and Data: for the songs here, what the library knows of them)
    const cells = (t, i) => `<td class="n num">${i + 1}</td><td title="${esc(t.title)}">${esc(t.title || "–")}</td><td title="${esc(t.artist)}">${esc(t.artist || "")}</td><td title="${esc(t.album)}">${esc(t.album || "")}</td><td class="n num">${mss(t.duration)}</td>` +
      `<td class="n num"${t.estimated ? ' title="Phrase DJ\'s own grid, worked out from the audio"' : ""}>${t.uuid ? bpmCell(t) : ""}</td><td class="datac">${t.uuid ? dataIcons(t) : ""}</td>`;
    body = `<table class="sp-t"><thead><tr><th><span class="th vh">Here</span></th>${["#", "Title", "Artist", "Album", "Time", "BPM", "Data"].map(th).join("")}${h.lastHead}</tr></thead><tbody>${
      shown.length ? shown.map(([t, i]) => t.uuid
        ? `<tr class="row sp-have${h.isCurrent(t.uuid) ? " cur" : ""}" draggable="true" data-u="${esc(t.uuid)}" data-sp="${esc(t.id)}"><td class="sp-st">${spSt(t)}</td>${cells(t, i)}${h.lastCell(t)}</tr>`
        : `<tr class="sp-off" data-sp="${esc(t.id)}" title="Not in your library: Get it, or double-click"><td class="sp-st">${spSt(t)}</td>${cells(t, i)}${last}</tr>`).join("")
      : `<tr><td colspan="9" class="empty">${f ? "No match" : "This playlist is empty"}</td></tr>`}</tbody></table>`;
  }
  lt.innerHTML = (slot ? "" : bar) + body;
  spWireBar(); wireStems();
  // the songs here: as in the library (the page's double-click, Load buttons, click to open; dragged onto a deck)
  lt.querySelectorAll("tr.row").forEach(tr => {
    tr.ondragstart = e => { e.dataTransfer.setData(SONGS, tr.dataset.u); e.dataTransfer.effectAllowed = "copy"; SONG_DRAG = { us: [tr.dataset.u] }; };
    tr.ondragend = songDragEnd;
    h.wireRow(tr);
  });
  const tb = lt.querySelector("tbody");
  if (tb) {
    tb.onclick = e => { const b = e.target.closest(".sp-get"); if (b) spGet([b.closest("tr").dataset.sp]); };
    tb.ondblclick = e => { const tr = e.target.closest("tr.sp-off"); if (tr && !e.target.closest("button")) spGet([tr.dataset.sp]); };
  }
  if (window.LibMarks) LibMarks.mark();
  h.rendered();
}
if (SP_HERE) spState();   // (a sync left running: followed, so the Library tab gets its songs when it ends)
return { LIB, SIDE, HIDE, DRAG, saveHide, loadList, loadPlaylists, renderLib, refreshTempo, renderSide, sideChange, saveLib, pickSide, toggleOpen, deleteItem, hasSongs, dragSongs,
         clearSongDrag: () => { SONG_DRAG = null; }, songDrag: () => SONG_DRAG, source: () => SRC.tab, pickSource };
} };
