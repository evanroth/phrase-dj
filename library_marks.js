// Library marks, shared by every mode's library (served as /library-marks.js):
//   ⊘ excluded: AUTO-MODE and MASHUP never pick the song by themselves (one you pick still plays). Kept in the data folder by
//     the server (/api/excluded), the same in every mode and every playlist.
//   ✓ played this session: since the app opened (the web view's session storage: every mode shares it, quitting the
//     app ends it). A song counts once it has sounded for 15 s on any deck, in any mode.
// A page puts LibMarks.bar() above its list and LibMarks.cell(uuid) in each row (its rows carry data-u / data-uuid,
// inside an element with data-libmarks), filters with LibMarks.hidden(uuid), and re-renders on LibMarks.onChange.
// ⌘- or shift-click on rows selects several (shift: a range); the bar then excludes or includes them all; "All"
// selects the whole list shown.
(() => {
  if (window.LibMarks) return;
  // (what: "played" when the only change is a song's ✓: a page whose list doesn't hide played songs can draw that in
  // place, LibMarks.showPlayed, rather than redraw the whole list)
  const listeners = new Set(), fire = what => listeners.forEach(f => { try { f(what); } catch (_) {} });
  const store = { get: (k, d) => { try { const v = sessionStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (_) { return d; } },
                  set: (k, v) => { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch (_) {} } };
  const NO_ICON = '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6.4"/><path d="M3.5 12.5l9-9"/></svg>';
  const M = {
    excluded: new Set(), played: new Set(store.get("djay.played", [])), heardFor: {}, sel: new Set(), last: null,
    onChange(cb) { listeners.add(cb); },
    isExcluded: u => M.excluded.has(u),
    isPlayed: u => M.played.has(u),
    get hidePlayed() { try { return localStorage.getItem("djay.hidePlayed") === "1"; } catch (_) { return false; } },
    set hidePlayed(on) { try { localStorage.setItem("djay.hidePlayed", on ? "1" : "0"); } catch (_) {} fire(); },
    hidden: u => M.played.has(u) && M.hidePlayed,   // (the setting read only for a played song: called for every row of the list)
    async load() {
      try { const j = await (await fetch("/api/excluded", { cache: "no-store" })).json(); if (Array.isArray(j.uuids)) M.excluded = new Set(j.uuids); } catch (_) {}
      fire();
    },
    async setExcluded(uuids, on) {
      uuids = [...uuids].filter(Boolean); if (!uuids.length) return;
      uuids.forEach(u => on ? M.excluded.add(u) : M.excluded.delete(u)); fire();   // (shown at once; the server confirms)
      try {
        const r = await fetch("/api/excluded", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ uuids, excluded: on }) });
        const j = await r.json(); if (j.error) throw new Error(j.error);
        M.excluded = new Set(j.uuids || []); fire();
      } catch (e) { M.toast(`Couldn't save: ${e.message}`); await M.load(); }
    },
    // a deck's song sounding: each page calls this with the seconds since it last did, for every deck that plays
    heard(u, secs) {
      if (!u || M.played.has(u)) return;
      M.heardFor[u] = (M.heardFor[u] || 0) + secs;
      if (M.heardFor[u] >= 15) {
        M.played = new Set(store.get("djay.played", [])); M.played.add(u); store.set("djay.played", [...M.played]); fire("played");
        // your play history (play_history.py: sets, for "Hide songs in…"); the server keeps the deck modes' plays only
        fetch("/api/history/played", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ uuid: u, page: location.pathname }) }).catch(() => {});
      }
    },
    clearPlayed() { M.played = new Set(); M.heardFor = {}; store.set("djay.played", []); fire(); },
    // a row's marks: the ⊘ toggle and the ✓. (⊘ drawn, not the character: some fonts lack it, and the two states need
    // to read apart at a glance: off, a faint outline; on, a solid red disc with a white bar)
    cell(u, it) {
      const x = M.excluded.has(u), p = M.played.has(u), e = !!(it && it.edited);
      return `<span class="lm"><button type="button" class="lm-x" data-lm-x="${u}" aria-pressed="${x}" title="${x ? "Excluded from AUTO-MODE and MASHUP: click to include it again" : "Exclude from AUTO-MODE and MASHUP"}" aria-label="Excluded from AUTO-MODE and MASHUP">${NO_ICON}</button>` +
             `<span class="lm-p${p ? " on" : ""}" title="${p ? "Played this session" : ""}" aria-label="${p ? "Played this session" : ""}">${p ? "✓" : ""}</span>` +
             `<span class="lm-e" title="${e ? "Its phrases were edited by hand (PHRASE EDITOR)" : ""}" aria-label="${e ? "Phrases edited by hand" : ""}">${e ? "✎" : ""}</span></span>`;
    },
    // a table's header cell for the marks column (its ⊘, with what the marks mean)
    head: () => `<th class="lm-h" title="⊘ excluded from AUTO-MODE and MASHUP (click a row's to change it) · ✓ played this session · ✎ phrases edited by hand"><span class="lm-hi" aria-label="Excluded">${NO_ICON}</span></th>`,
    // the bar above a list: Hide played, and with songs selected: exclude / include them
    bar() {
      const n = M.sel.size;
      return `<div class="lm-bar"><label><input type="checkbox" class="lm-hide"${M.hidePlayed ? " checked" : ""}> Hide played</label>` +
        (M.played.size ? `<button type="button" class="lm-clear" title="Start the session's ✓ marks over">Clear ✓ (${M.played.size})</button>` : "") +
        `<span class="lm-sp"></span>` +
        (n ? `<span class="lm-n">${n} selected</span><button type="button" class="lm-ex">⊘ Exclude</button><button type="button" class="lm-in">Include</button><button type="button" class="lm-none" aria-label="Clear the selection">✕</button>`
           : `<button type="button" class="lm-all" title="Select every song shown (then exclude or include them all); ⌘- or shift-click picks songs">Select all</button>`) + `</div>`;
    },
    toast(t) { if (window.__settingsToast) window.__settingsToast(t); else console.log(t); },
  };
  const rowsOf = box => [...box.querySelectorAll("[data-u], [data-uuid]")].filter(r => !r.closest(".lm"));
  const uOf = r => r.dataset.u || r.dataset.uuid;
  let cursorRow = null;
  // clicks (capture: before the page's own row clicks)
  document.addEventListener("click", e => {
    const box = e.target.closest && e.target.closest("[data-libmarks]"); if (!box) return;
    const x = e.target.closest(".lm-x");
    if (x) { e.preventDefault(); e.stopImmediatePropagation(); const u = x.dataset.lmX, many = M.sel.has(u) && M.sel.size > 1 ? [...M.sel] : [u]; M.setExcluded(many, !M.excluded.has(u)); return; }
    if (e.target.closest(".lm-ex")) { M.setExcluded(M.sel, true); M.sel.clear(); fire(); return; }
    if (e.target.closest(".lm-in")) { M.setExcluded(M.sel, false); M.sel.clear(); fire(); return; }
    if (e.target.closest(".lm-none")) { M.sel.clear(); selChanged(); return; }
    if (e.target.closest(".lm-all")) { rowsOf(box).forEach(r => M.sel.add(uOf(r))); selChanged(); return; }
    if (e.target.closest(".lm-clear")) { M.clearPlayed(); return; }
    const row = e.target.closest("[data-u], [data-uuid]");
    // (a list marked data-libmarks="select": a plain click on a row picks it alone, as in Finder, so shift-click has
    // somewhere to start; not on its buttons)
    if (row && box.dataset.libmarks === "select" && !(e.metaKey || e.ctrlKey || e.shiftKey) && !e.target.closest("button, input, a")) {
      cursorRow = row; M.sel.clear(); M.sel.add(uOf(row)); M.last = uOf(row); selChanged(); return;
    }
    if (row && (e.metaKey || e.ctrlKey || e.shiftKey)) {   // select instead of the row's own action
      e.preventDefault(); e.stopImmediatePropagation();
      const u = uOf(row), rows = rowsOf(box).map(uOf);
      if (e.shiftKey && !(M.last && rows.includes(M.last))) M.last = rows.find(v => M.sel.has(v)) || null;   // (from the first picked)
      if (e.shiftKey && M.last && rows.includes(M.last)) { const [a, b] = [rows.indexOf(M.last), rows.indexOf(u)].sort((p, q) => p - q); rows.slice(a, b + 1).forEach(v => M.sel.add(v)); }
      else if (M.sel.has(u)) M.sel.delete(u); else M.sel.add(u);
      cursorRow = row; M.last = u; selChanged();
    }
  }, true);
  // ⌘A / Ctrl+A: every song shown in the list (not while typing in a field, or with the list out of sight). The app's
  // Edit ▸ Select All asks the page first (window.__libSelectAll); false: it selects text as usual
  function selectAllSongs(t) {
    if (t && t.closest && t.closest("input, textarea, select, [contenteditable]")) return false;
    const box = [...document.querySelectorAll("[data-libmarks]")].find(b => b.getClientRects().length && rowsOf(b).length); if (!box) return false;
    rowsOf(box).forEach(r => M.sel.add(uOf(r))); selChanged(); return true;
  }
  window.__libSelectAll = () => selectAllSongs(document.activeElement);
  addEventListener("keydown", e => {
    if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== "a") return;
    if (selectAllSongs(e.target)) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  // Up / Down picks a song without loading it. Fields, sidebar navigation and deck controls keep their own keys.
  addEventListener("keydown", e => {
    if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
    const t = e.target;
    if (t.closest && t.closest("input, textarea, select, [contenteditable], button, a, [tabindex], #side, .lm-menu")) return;
    const box = t.closest && t.closest('[data-libmarks="select"]') ||
      (t === document.body || t === document.documentElement ? [...document.querySelectorAll('[data-libmarks="select"]')].find(b => b.getClientRects().length) : null);
    if (!box || !box.getClientRects().length) return;
    const rows = rowsOf(box).filter(r => r.getClientRects().length); if (!rows.length) return;
    let i = cursorRow && M.sel.has(uOf(cursorRow)) ? rows.indexOf(cursorRow) : -1;
    if (i < 0) i = rows.findIndex(r => uOf(r) === M.last && M.sel.has(uOf(r)));
    if (i < 0) i = rows.findIndex(r => M.sel.has(uOf(r)));
    const step = e.key === "ArrowDown" ? 1 : -1;
    i = i < 0 ? (step > 0 ? 0 : rows.length - 1) : Math.max(0, Math.min(rows.length - 1, i + step));
    cursorRow = rows[i]; M.sel.clear(); M.sel.add(uOf(cursorRow)); M.last = uOf(cursorRow); selChanged();
    cursorRow.scrollIntoView({ block: "nearest" });
    const th = cursorRow.closest("table")?.querySelector("th");
    const under = th ? th.getBoundingClientRect().bottom - cursorRow.getBoundingClientRect().top : 0;
    if (under > 0) for (let el = cursorRow.parentElement; el; el = el.parentElement) {
      if (el.scrollHeight > el.clientHeight && /auto|scroll/.test(getComputedStyle(el).overflowY)) { el.scrollTop -= under; break; }
    }
    e.preventDefault(); e.stopImmediatePropagation();
  }, true);
  document.addEventListener("change", e => { if (e.target.classList && e.target.classList.contains("lm-hide")) M.hidePlayed = e.target.checked; }, true);
  // another mode's page (or a test copy) changed the session's ✓ marks: the storage is shared within the app
  addEventListener("pageshow", () => { M.played = new Set(store.get("djay.played", [])); fire(); });
  const st = document.createElement("style");
  st.textContent = `.lm { display: inline-flex; align-items: center; gap: 2px; white-space: nowrap; }
.lm-x { all: unset; cursor: pointer; width: 20px; height: 20px; display: inline-flex; align-items: center; justify-content: center; border-radius: 50%; color: var(--muted); }
/* (the pages' own button styles (pressed: a filled background; padding, borders) never reach it: just the icon) */
[data-libmarks] .lm-x, [data-libmarks] .lm-x[aria-pressed], [data-libmarks] .lm-x:hover, [data-libmarks] .lm-x:active {
  background: transparent !important; border: 0 !important; box-shadow: none !important; padding: 0 !important; margin: 0 !important; min-width: 0 !important; min-height: 0 !important; overflow: visible; }
/* (the marks' cell as wide as its marks: a page's td { max-width: 0 } squeezed it, cutting the icons off) */
[data-libmarks] td.lmc { width: 1%; max-width: none !important; padding-left: 6px !important; padding-right: 4px !important; overflow: visible; }
.lm-x svg, .lm-hi svg { overflow: visible; flex: none; }
.lm-x svg, .lm-hi svg { width: 15px; height: 15px; display: block; fill: none; stroke: currentColor; stroke-width: 1.3; }
.lm-x[aria-pressed="false"] svg { opacity: 0.4; }
.lm-x[aria-pressed="false"]:hover svg { opacity: 1; }
.lm-x:focus-visible { outline: 2px solid var(--seq); }
/* on: a solid red disc, its bar white: nothing like the faint outline of off */
.lm-x[aria-pressed="true"] svg { width: 16px; height: 16px; opacity: 1; }
.lm-x[aria-pressed="true"] circle { fill: #d93a3a; stroke: #d93a3a; }
.lm-x[aria-pressed="true"] path { stroke: #fff; stroke-width: 2.2; }
.lm-h { width: 1%; text-align: left !important; color: var(--muted); padding: 0 0 0 8px !important; vertical-align: middle; }
.lm-hi { display: inline-flex; padding: 0; }   /* (over the rows' ⊘: their cell's 6px, then the icon's centre in its 20px) */
.lm-p { width: 14px; text-align: center; font-size: 12px; color: var(--ink); font-weight: 700; }
.lm-e { width: 14px; text-align: center; font-size: 12px; color: var(--ink-2); }
.lm-bar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; color: var(--ink-2); padding: 4px 2px; }
.lm-bar label { display: inline-flex; align-items: center; gap: 4px; cursor: pointer; }
.lm-bar button { font: 500 12px inherit; padding: 2px 8px; }
.lm-bar .lm-sp { flex: 1; } .lm-bar .lm-n { font-weight: 600; color: var(--ink); }
[data-libmarks] .lm-sel, [data-libmarks] .lm-sel > * { background: var(--select, rgba(57,135,229,0.15)) !important; }
[data-libmarks] .lm-off { opacity: 0.55; }
.lm-menu { position: fixed; z-index: 1000; min-width: 190px; max-width: 360px; max-height: 70vh; overflow: auto; padding: 4px; background: var(--panel, #fff); color: var(--ink, #111); border: 1px solid var(--line, #ccc); border-radius: 8px; box-shadow: 0 6px 24px rgba(0, 0, 0, 0.2); font: 13px var(--body, -apple-system, sans-serif); }
.lm-menu button { all: unset; display: flex; align-items: center; gap: 8px; box-sizing: border-box; width: 100%; padding: 6px 10px; border-radius: 5px; cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lm-menu button:hover, .lm-menu button:focus-visible { background: var(--select, rgba(57,135,229,0.15)); }
.lm-menu button[aria-disabled="true"] { color: var(--muted, #888); cursor: default; background: none; }
.lm-menu .lm-sub { margin-left: auto; color: var(--muted, #888); }
.lm-menu hr { border: 0; border-top: 1px solid var(--line, #ccc); margin: 4px 2px; }`;
  (document.head || document.documentElement).appendChild(st);
  // selected rows: marked after every render (the page's renderers needn't know)
  const mark = () => document.querySelectorAll("[data-libmarks]").forEach(box => rowsOf(box).forEach(r => r.classList.toggle("lm-sel", M.sel.has(uOf(r)))));
  M.mark = mark;   // (the page calls it after it renders its list)
  // the selection changed: only the bars and the rows' highlight (the lists stay as they are)
  function selChanged() { document.querySelectorAll("[data-libmarks] .lm-bar").forEach(b => { b.outerHTML = M.bar(); }); mark(); }
  M.onChange(() => requestAnimationFrame(mark));
  // the rows' ✓ and the bars' count drawn as they are now, in place (no list redraw)
  M.showPlayed = () => document.querySelectorAll("[data-libmarks]").forEach(box => {
    box.querySelectorAll(".lm-bar").forEach(b => { b.outerHTML = M.bar(); });
    rowsOf(box).forEach(r => { const s = r.querySelector(".lm-p"); if (!s) return; const p = M.played.has(uOf(r));
      if (s.classList.contains("on") === p) return;
      s.classList.toggle("on", p); s.textContent = p ? "✓" : ""; s.title = p ? "Played this session" : ""; s.setAttribute("aria-label", s.title); });
  });
  // ---- a song's menu (right-click a row, in any mode's library): Add to Playlist ▸ our playlists (djay's are read
  // only), or a new one. The songs: the row, or every picked one if it's picked. A page can add its own items (extra:
  // [label, fn] or "-") and hears of a change with LibMarks.onPlaylists(fn)
  const plListeners = new Set();
  M.onPlaylists = cb => plListeners.add(cb);
  const sideApi = body => fetch("/api/sidebar", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .then(r => r.json().then(j => { if (!r.ok) throw new Error(j.error || r.status); return j; }));
  const ourPlaylists = () => fetch("/api/sidebar").then(r => r.json()).then(j => {
    const out = [], walk = (ns, path) => ns.forEach(n => { if (n.kind === "playlist" && n.own) out.push({ id: n.id, name: n.name, path, count: n.count }); if (n.children) walk(n.children, [...path, n.name]); });
    walk(j.tree || [], []); return out;
  });
  const escH = t => String(t ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  let menuEl = null, subEl = null;
  const closeMenu = () => { [menuEl, subEl].forEach(el => el && el.remove()); menuEl = subEl = null; removeEventListener("pointerdown", away, true); removeEventListener("keydown", menuKey, true); };
  const away = e => { if (!(menuEl && menuEl.contains(e.target)) && !(subEl && subEl.contains(e.target))) closeMenu(); };
  const menuKey = e => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMenu(); } };
  const panel = (items, x, y) => {
    const el = document.createElement("div"); el.className = "lm-menu"; el.setAttribute("role", "menu");
    el.innerHTML = items.map((it, i) => it === "-" ? "<hr>" : `<button type="button" role="menuitem" data-i="${i}"${it[1] ? "" : ' aria-disabled="true"'}${it[2] ? ' aria-haspopup="menu"' : ""}>${escH(it[0])}${it[2] ? '<span class="lm-sub">▸</span>' : ""}</button>`).join("");
    document.body.appendChild(el);
    const w = el.offsetWidth, h = el.offsetHeight;
    el.style.left = `${Math.max(6, Math.min(x, innerWidth - w - 6))}px`; el.style.top = `${Math.max(6, Math.min(y, innerHeight - h - 6))}px`;
    el.querySelectorAll("button").forEach(b => { const it = items[+b.dataset.i]; b.onclick = () => { if (it[1]) it[1](b); }; if (it[2]) b.onmouseenter = () => it[1](b); else b.onmouseenter = () => { if (subEl && el === menuEl) { subEl.remove(); subEl = null; } }; });
    return el;
  };
  function addTo(uuids, pl) {
    return sideApi({ op: "add-tracks", id: pl.id, tracks: uuids }).then(j => {
      M.toast(`Added ${uuids.length === 1 ? "the song" : `${uuids.length} songs`} to “${pl.name}”${j.count != null ? ` (${j.count} songs)` : ""}`);
      plListeners.forEach(f => { try { f(pl.id); } catch (_) {} });
    }).catch(e => M.toast(`Couldn't add to “${pl.name}”: ${e.message}`));
  }
  function newWith(uuids) {
    const name = (prompt(`New playlist with ${uuids.length === 1 ? "this song" : `these ${uuids.length} songs`}:`, "New Playlist") || "").trim();
    if (!name) return;
    sideApi({ op: "new-playlist", name, tracks: uuids, index: 0 }).then(j => {
      M.toast(`Made “${name}” with ${uuids.length === 1 ? "the song" : `${uuids.length} songs`}`);
      plListeners.forEach(f => { try { f(j.id); } catch (_) {} });
    }).catch(e => M.toast(`Couldn't make the playlist: ${e.message}`));
  }
  M.fileOf = () => null;   // (each page sets this: a song's file by uuid)
  M.hasStems = () => false;   // (and this: whether a song has saved stems)
  M.songMenu = (u, x, y, extra = []) => {
    closeMenu();
    const uuids = M.sel.has(u) && M.sel.size > 1 ? [...M.sel] : [u];
    const open = btn => {
      if (subEl) { subEl.remove(); subEl = null; }
      const r = btn.getBoundingClientRect(), at = [r.right - 2, r.top - 4];
      subEl = panel([["Loading…", null]], ...at);
      ourPlaylists().then(pls => {
        if (!subEl) return;
        subEl.remove();
        const its = pls.map(p => [`${p.path.length ? `${p.path.join(" / ")} / ` : ""}${p.name}`, () => { closeMenu(); addTo(uuids, p); }]);
        subEl = panel([...(its.length ? its : [["No playlists of yours yet", null]]), "-", ["New Playlist…", () => { closeMenu(); newWith(uuids); }]], ...at);
        if (r.right + subEl.offsetWidth > innerWidth - 6) subEl.style.left = `${Math.max(6, r.left - subEl.offsetWidth + 2)}px`;
      }).catch(() => { if (subEl) subEl.innerHTML = '<button type="button" aria-disabled="true">Couldn\'t read the playlists</button>'; });
    };
    // Show in Finder (the app only; one song; greyed when its file is missing or its drive is away)
    const eng = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.engine;
    const file = uuids.length === 1 && eng ? M.fileOf(u) : undefined;
    const finder = uuids.length === 1 && eng ? ["Show in Finder", file ? () => { closeMenu(); eng.postMessage({ cmd: "app.reveal", path: file }); } : null] : null;
    // stems: separated for the songs without them, separated again for those that have them
    const having = uuids.filter(v => M.hasStems(v)), fresh = uuids.filter(v => !having.includes(v)), of = l => l.length > 1 ? ` of ${l.length} Songs` : "";
    menuEl = panel([[`Add ${uuids.length > 1 ? `${uuids.length} Songs ` : ""}to Playlist`, open, true],
      ...(fresh.length ? [[`Separate Stems${of(fresh)}`, () => { closeMenu(); M.separateStems(fresh); }]] : []),
      ...(having.length ? [[`Separate Stems Again${of(having)}`, () => { closeMenu(); M.separateAgain(having); }]] : []),
      [`Analyse${uuids.length > 1 ? ` ${uuids.length} Songs` : ""}`, () => { closeMenu(); M.analyse(uuids); }],
      ...(finder ? [finder] : []), ...(extra.length ? ["-", ...extra.map(it => it === "-" || !it[1] ? it : [it[0], () => { closeMenu(); it[1](); }])] : [])], x, y);
    addEventListener("pointerdown", away, true); addEventListener("keydown", menuKey, true);
    const first = menuEl.querySelector("button"); if (first) first.focus();
  };
  // a menu of the page's own ([label, fn] or "-"), looking and closing as the song menu does (a waveform's right-click)
  M.menu = (items, x, y) => {
    closeMenu();
    menuEl = panel(items.map(it => it === "-" || !it[1] ? it : [it[0], () => { closeMenu(); it[1](); }]), x, y);
    addEventListener("pointerdown", away, true); addEventListener("keydown", menuKey, true);
    const first = menuEl.querySelector("button"); if (first) first.focus();
  };
  // ---- Analyse (a song's menu): the songs djay hasn't analysed get Phrase's beat grid and key, worked out from the
  // audio (the estimate PHRASE EDITOR's button makes; djay's takes over if djay analyses the song later), one at a time
  // in the background, waiting while music plays. Songs with djay's analysis keep it. The page hears
  // "phrasedj:analysing" (a library shows a bar, then the new tempos and keys)
  M.analyse = (uuids, say = M.toast) => fetch("/api/analyse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ uuids }) })
    .then(r => r.json().then(j => { if (!r.ok) throw new Error(j.error || r.status); return j; }))
    .then(r => {
      const n = x => `${x} song${x === 1 ? "" : "s"}`, one = uuids.length === 1, also = [];
      if (r.hasGrid) also.push(one ? "djay has analysed this song already" : `${n(r.hasGrid)} already analysed by djay`);
      if (r.estimated) also.push(one ? "Phrase has analysed this song already" : `${n(r.estimated)} analysed by Phrase before`);
      if (r.noFile) also.push(one ? "its file isn't on this Mac (is its drive connected?)" : `${n(r.noFile)} with no file on this Mac`);
      const lead = r.queued ? `Analysing ${one ? "this song" : n(r.queued)} (a few seconds each)` : "Nothing to analyse";
      say([lead + (also.length ? `: ${also.join(", ")}` : ""), r.queued && r.paused ? "It starts once nothing has played for 3 minutes" : ""].filter(Boolean).join(". "));
      if (r.queued) dispatchEvent(new Event("phrasedj:analysing"));   // (a library shows them analysing: library_panel.js)
    })
    .catch(e => say(`Couldn't analyse: ${e.message}`));
  // ---- Separate Stems (a song's menu, a playlist's, a waveform's): the songs go into the stem queue (the chip at the
  // top shows it). One that has stems, is already waiting, or whose file needs a place chosen for its stems is said, not
  // queued. what: {items} or {playlist: id}, and again: the songs that have stems, separated again with the kind chosen
  // in Settings ▸ Stems. `say`: the page's own toast, if it has one. The page hears "phrasedj:stemsqueued"
  const songs = n => `${n} song${n === 1 ? "" : "s"}`;
  const stemsBatch = body => fetch("/api/stems/batch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .then(r => r.json().then(j => { if (!r.ok) throw new Error(j.error || r.status); return j; }));
  const stemsSaid = (what, j) => {
    const res = j.results || [], n = k => res.filter(x => x.result === k).length, paused = j.paused ? " (paused: Resume it in the stem queue)" : "";
    if (res.length === 1 && !what.playlist) {
      const x = res[0], it = (j.items || []).find(i => i.uuid === x.uuid), name = it && it.title ? `“${it.title}”` : "The song";
      return x.result === "queued" ? `${name} is in the stem queue${what.again ? ` again, for ${j.qualityName}` : ""}${paused}`
        : x.result === "has-stems" ? "It already has stems"
        : x.result === "same" ? `Its stems were already made with ${j.qualityName}. Choose another kind in Settings ▸ Stems first`
        : x.result === "no-stems" ? "It has no saved stems yet"
        : x.result === "waiting" ? "It's in the stem queue already"
        : x.result === "needs-dest" ? "Its file isn't in your music folder: open it in PHRASE EDITOR to choose where its stems go"
        : `Couldn't separate it: ${x.error || "unknown error"}`;
    }
    const q = n("queued"), h = n("has-stems"), s = n("same"), w = n("waiting"), d = n("needs-dest"), e = n("error");
    return [q && `${songs(q)} in the stem queue${paused}`, h && `${h} already ha${h === 1 ? "s" : "ve"} stems`, s && `${s} already made with ${j.qualityName}`,
            w && `${w} already waiting`, d && `${d} need${d === 1 ? "s" : ""} a place for their stems (PHRASE EDITOR)`, e && `${e} couldn't be separated`].filter(Boolean).join(" · ") || "Nothing to separate";
  };
  const stemsQueue = (what, say) => stemsBatch(what).then(j => {
    say(stemsSaid(what, j));
    if (window.Activity) window.Activity.refresh();
    if (!what.again) dispatchEvent(new CustomEvent("phrasedj:stemsqueued", { detail: j.results.filter(x => x.result === "queued").map(x => x.uuid) }));
    return j;
  });
  const about = s => s >= 5400 ? `about ${Math.round(s / 3600)} hours` : `about ${Math.max(1, Math.round(s / 60))} min`;
  // many songs (a playlist, or a selection separated again): how many and how long, asked first
  const stemsAsk = (what, name, say) => stemsBatch({ ...what, dry: true }).then(j => {
    const q = j.results.filter(x => x.result === "queued").length;
    if (!q) { say(stemsSaid(what, j)); return j; }
    const rest = stemsSaid(what, { ...j, paused: false, results: j.results.filter(x => x.result !== "queued") });
    if (!confirm(`Separate ${songs(q)}${name ? ` of “${name}”` : ""}${what.again ? " again" : ""} with ${j.qualityName}?\n\nIt takes ${about(j.seconds)}, one song at a time.`
      + (what.again ? " Each song's stems stay until its new ones are ready, and are replaced then." : "") + (rest !== "Nothing to separate" ? `\n\nLeft as they are: ${rest}.` : ""))) return null;
    return stemsQueue(what, say);
  });
  const failed = say => e => say(`Couldn't separate stems: ${e.message}`);
  M.separateStems = (uuids, say = M.toast) => stemsQueue({ items: uuids.map(uuid => ({ uuid })) }, say).catch(failed(say));
  M.separateAgain = (uuids, say = M.toast) => {
    const what = { items: uuids.map(uuid => ({ uuid })), again: true };
    return (uuids.length > 1 ? stemsAsk(what, "", say) : stemsQueue(what, say)).catch(failed(say));
  };
  M.separatePlaylist = (id, name, again, say = M.toast) => stemsAsk({ playlist: id, again }, name, say).catch(failed(say));
  // (rows of a library whose page has no menu of its own)
  document.addEventListener("contextmenu", e => {
    if (e.defaultPrevented) return;
    const box = e.target.closest && e.target.closest("[data-libmarks]"); if (!box || e.target.closest(".lm")) return;
    const row = e.target.closest("[data-u], [data-uuid]") || (e.target.closest("li") || { querySelector: () => null }).querySelector("[data-u], [data-uuid]");   // (AUTO / MASHUP: a row's song button inside its li)
    if (!row) return;
    e.preventDefault(); M.songMenu(uOf(row), e.clientX, e.clientY);
  });
  window.LibMarks = M;
  M.load();
  // ?lmmenu=<seconds> (testing, with --auto-confirm): right-click the first song: the menu, its playlists, then New
  // Playlist… with it (made, checked, deleted)
  const lmm = new URLSearchParams(location.search).get("lmmenu");
  if (lmm && window.webkit && window.webkit.messageHandlers.engine) setTimeout(async () => {
    const log = m => window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `lmmenu ${location.pathname}: ${m}` }), wait = ms => new Promise(r => setTimeout(r, ms));
    const row = rowsOf(document.querySelector("[data-libmarks]") || document.body)[0];
    if (!row) { log("no rows"); return; }
    row.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 300, clientY: 300 }));
    await wait(300);
    const items = menuEl ? [...menuEl.querySelectorAll("button")].map(b => b.textContent) : [];
    if (menuEl) menuEl.querySelector("button").click();
    await wait(1500);
    const subs = subEl ? [...subEl.querySelectorAll("button")].map(b => b.textContent) : [];
    log(`menu ${JSON.stringify(items)} · submenu ${JSON.stringify(subs)}`);
    const before = new Set((await ourPlaylists()).map(p => p.id));
    const nb = subEl && [...subEl.querySelectorAll("button")].find(b => b.textContent.startsWith("New Playlist"));
    if (nb) nb.click();
    await wait(2000);
    const made = (await ourPlaylists()).filter(p => !before.has(p.id));
    const songs = made[0] ? (await (await fetch(`/api/playlists/${made[0].id}`)).json()).items.map(i => i.uuid) : [];
    log(`New Playlist…: made ${made.length} (“${made[0] && made[0].name}”), holds the song ${songs.length === 1 && songs[0] === uOf(row)}`);
    for (const p of made) await sideApi({ op: "delete", id: p.id });
    log(`cleaned up ${(await ourPlaylists()).every(p => before.has(p.id))}`);
  }, +lmm * 1000);
  // ?lmcheck=<seconds>: how many libraries, rows and ⊘ toggles this page shows (testing)
  const lc = new URLSearchParams(location.search).get("lmcheck");
  if (lc && window.webkit && window.webkit.messageHandlers.engine) setTimeout(() => {
    const boxes = [...document.querySelectorAll("[data-libmarks]")];
    window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `lmcheck ${location.pathname}: ${boxes.length} libraries · rows ${boxes.map(b => rowsOf(b).length).join("/")} · ⊘ ${document.querySelectorAll(".lm-x").length} · bars ${document.querySelectorAll(".lm-bar").length}` });
  }, +lc * 1000);
})();
