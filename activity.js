// Background-activity indicator, shared by the deck, Auto-DJ, MASHUP and editor pages (served at /activity.js; its data:
// /api/activity). A chip that always says what's working in the background: songs downloading from Spotify, stems
// being separated (which track, how far along, how many wait, roughly how long, or that the queue is paused), beat
// grids being estimated and grids being learned from djay Pro 6 (Settings ▸ Library). Click it for each one's list: stop the downloads or the estimates; pause / resume the stems,
// move a track to the front, cancel one, clear the finished ones (Clear all: every finished or failed item).
//   Activity.mount(containerElement)
(() => {
  const css = `
.ss-chip { display: inline-flex; align-items: center; gap: 7px; max-width: min(520px, 100%); box-sizing: border-box; font: 500 12.5px var(--body, system-ui); color: var(--ink-2, #4a5261);
  background: var(--panel, #fff); border: 1px solid var(--line, #dfe3ea); border-radius: 999px; padding: 4px 11px; cursor: pointer; white-space: nowrap; }
.ss-chip:hover { border-color: var(--muted, #6b7382); }
.ss-chip:focus-visible { outline: 2px solid var(--seq, #2a78d6); outline-offset: 2px; }
.ss-chip .ss-t { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.ss-chip .ss-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; background: var(--line, #dfe3ea); }
.ss-chip.run .ss-dot { background: var(--seq, #2a78d6); animation: ss-pulse 1.2s ease-in-out infinite; }
.ss-chip.paused { color: var(--ink, #12161d); border-color: var(--loop-edge, #c85f00); }
.ss-chip.paused .ss-dot { background: var(--loop-edge, #c85f00); }
.ss-chip.err .ss-dot { background: var(--play, #d03b3b); }
.ss-chip .ss-bar { width: 46px; height: 5px; border-radius: 3px; background: var(--grid, #e9ecf1); overflow: hidden; flex: none; }
.ss-chip .ss-bar i { display: block; height: 100%; background: var(--seq, #2a78d6); }
@keyframes ss-pulse { 50% { opacity: 0.35; } }
@media (prefers-reduced-motion: reduce) { .ss-chip.run .ss-dot { animation: none; } }
.ss-pop { position: fixed; z-index: 50; width: min(440px, calc(100vw - 24px)); max-height: min(70vh, 620px); display: flex; flex-direction: column;
  background: var(--panel, #fff); color: var(--ink, #12161d); border: 1px solid var(--line, #dfe3ea); border-radius: 10px;
  box-shadow: 0 12px 34px rgba(0, 0, 0, 0.2); font: 13px/1.4 var(--body, system-ui); }
.ss-pop[hidden] { display: none; }
.ss-pop header { display: flex; align-items: center; gap: 8px; padding: 10px 12px 8px; border-bottom: 1px solid var(--line, #dfe3ea); }
.ss-pop header h3 { margin: 0; font: 700 14px var(--display, inherit); flex: 1; }
.ss-pop header .ss-left { color: var(--muted, #6b7382); font: 12px var(--mono, monospace); }
.ss-pop button { font: 500 12px var(--body, system-ui); color: var(--ink, #12161d); background: var(--panel, #fff); border: 1px solid var(--line, #dfe3ea);
  border-radius: 6px; padding: 3px 9px; cursor: pointer; }
.ss-pop button:hover { border-color: var(--muted, #6b7382); }
.ss-pop button:focus-visible { outline: 2px solid var(--seq, #2a78d6); outline-offset: 1px; }
.ss-pop button:disabled { opacity: 0.45; cursor: default; border-color: var(--line, #dfe3ea); }
.ss-pop .ss-body { overflow-y: auto; padding: 4px 0 8px; }
.ss-pop h4 { margin: 8px 12px 2px; font: 600 10.5px var(--mono, monospace); letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted, #6b7382); }
.ss-pop .ss-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 8px; align-items: center; padding: 5px 12px; }
.ss-pop .ss-row:hover { background: var(--select, rgba(18, 22, 29, 0.05)); }
.ss-pop .ss-row .n { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ss-pop .ss-row .n small { color: var(--ink-2, #4a5261); margin-left: 6px; }
.ss-pop .ss-row .s { grid-column: 1; color: var(--muted, #6b7382); font-size: 12px; }
.ss-pop .ss-row .s.bad { color: var(--play, #d03b3b); }
.ss-pop .ss-row .b { grid-row: 1 / 3; grid-column: 2; display: flex; gap: 4px; }
.ss-pop .ss-prog { grid-column: 1 / 3; height: 6px; border-radius: 3px; background: var(--grid, #e9ecf1); overflow: hidden; }
.ss-pop .ss-prog i { display: block; height: 100%; background: var(--seq, #2a78d6); transition: width 0.4s; }
.ss-pop .ss-empty { padding: 10px 12px; color: var(--muted, #6b7382); }
.ss-pop .ss-note { padding: 8px 12px; margin: 6px 12px 0; border-radius: 6px; background: var(--select, rgba(18, 22, 29, 0.05)); color: var(--ink-2, #4a5261); font-size: 12.5px; }
.ss-ask { width: min(420px, calc(100vw - 48px)); padding: 20px 22px 16px; border: 1px solid var(--line, #dfe3ea); border-radius: 12px; background: var(--panel, #fff);
  color: var(--ink, #12161d); box-shadow: 0 18px 48px rgba(0, 0, 0, 0.3); font: 14px/1.45 var(--body, system-ui); }
.ss-ask::backdrop { background: rgba(0, 0, 0, 0.45); }
.ss-ask h3 { margin: 0 0 8px; font: 700 17px var(--display, inherit); }
.ss-ask p { margin: 0 0 10px; color: var(--ink-2, #4a5261); }
.ss-ask .ss-btns { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }
.ss-ask button { font: 600 13px var(--body, system-ui); border-radius: 7px; padding: 7px 14px; cursor: pointer; border: 1px solid var(--line, #dfe3ea);
  background: var(--panel, #fff); color: var(--ink, #12161d); }
.ss-ask button.primary { background: var(--seq, #2a78d6); border-color: var(--seq, #2a78d6); color: #fff; }
.ss-ask button:focus-visible { outline: 2px solid var(--seq, #2a78d6); outline-offset: 2px; }`;
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const dur = s => { s = Math.max(0, Math.round(s)); if (s < 60) return `${s} s`; const m = Math.round(s / 60); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };
  const post = path => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then(r => r.json()).catch(() => null);
  const engine = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.engine;   // (null: a browser, not the app)
  const signInYouTube = () => engine && engine.postMessage({ cmd: "app.youtubeSignIn" });   // (YouTubeSignIn.swift)

  // A sync YouTube stopped until you sign in (spotify_sync.py, needsYouTube: when): asked once, in a modal you can turn
  // down; signing in carries the sync on by itself. (localStorage: asked once per stop, whichever page saw it first)
  function askYouTube() {
    const when = String(S.needsYouTube);
    if (localStorage.getItem("phrasedj.ytAsked") === when || document.querySelector(".ss-ask")) return;
    localStorage.setItem("phrasedj.ytAsked", when);
    const d = document.createElement("dialog");
    d.className = "ss-ask"; d.setAttribute("aria-labelledby", "ss-ask-h");
    d.innerHTML = `<h3 id="ss-ask-h">Sign in to YouTube to keep downloading</h3>` +
      `<p>“${esc(S.playlist || "Your Spotify sync")}” stopped: YouTube wants you signed in before it lets Phrase DJ download songs.</p>` +
      `<p>Sign in once with a Google account (a spare one is best: YouTube can flag accounts that download). The sync then carries on where it stopped.</p>` +
      (engine ? "" : `<p>Open Phrase DJ to sign in: a browser can't.</p>`) +
      `<div class="ss-btns"><button type="button" value="no">Not now</button>${engine ? `<button type="button" class="primary" value="yes" autofocus>Sign in to YouTube…</button>` : ""}</div>`;
    d.querySelectorAll("button").forEach(b => b.onclick = () => { if (b.value === "yes") signInYouTube(); d.close(); });
    d.addEventListener("close", () => d.remove());
    document.body.appendChild(d);
    d.showModal();
  }

  // Real-time stems on a Mac that can't quite keep up (the server's live_advice, from the speed the app measured as the
  // model loaded): said once, with saved stems as the way round it, and Off offered where they can't keep up at all
  let liveAsked = false;
  function askLive(a) {
    if (liveAsked || document.querySelector(".ss-ask")) return;
    liveAsked = true;
    const set = body => fetch("/api/stems/live", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => {});
    const slow = a.verdict === "slow", d = document.createElement("dialog");
    d.className = "ss-ask"; d.setAttribute("aria-labelledby", "ss-ask-h");
    d.innerHTML = `<h3 id="ss-ask-h">${slow ? "Real-time stems can't keep up on this Mac" : "Real-time stems on this Mac"}</h3><p>${esc(a.text)}</p>` +
      `<div class="ss-btns">${slow ? `<button type="button" value="keep">Keep them on</button><button type="button" class="primary" value="off" autofocus>Turn real-time stems off</button>`
        : `<button type="button" class="primary" value="ok" autofocus>OK</button>`}</div>`;
    d.querySelectorAll("button").forEach(b => b.onclick = () => d.close(b.value));
    d.addEventListener("close", () => { set(d.returnValue === "off" ? { advised: true, engine: "off" } : { advised: true }); d.remove(); });   // (Esc too: said once)
    document.body.appendChild(d);
    d.showModal();
  }

  let Q = null, G = null, S = null, L = null, chip = null, pop = null, timer = 0, seq = 0;   // (the stem queue, the grid estimates, Spotify's downloads, Learn grids from djay)

  function mount(container) {
    if (!container || chip) return;
    const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
    chip = document.createElement("button");
    chip.type = "button"; chip.className = "ss-chip"; chip.setAttribute("aria-haspopup", "dialog"); chip.setAttribute("aria-expanded", "false");
    chip.innerHTML = `<span class="ss-dot" aria-hidden="true"></span><span class="ss-t">Activity…</span>`;
    container.appendChild(chip);
    pop = document.createElement("div");
    pop.className = "ss-pop"; pop.hidden = true; pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Background activity");
    document.body.appendChild(pop);
    chip.onclick = () => (pop.hidden ? open() : close());
    addEventListener("keydown", e => { if (e.key === "Escape" && !pop.hidden) { close(); chip.focus(); } });
    addEventListener("pointerdown", e => { if (!pop.hidden && !pop.contains(e.target) && !chip.contains(e.target)) close(); }, true);
    addEventListener("resize", () => { if (!pop.hidden) place(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
    poll();
  }
  function open() { pop.hidden = false; chip.setAttribute("aria-expanded", "true"); place(); renderPop(); poll(); }
  function close() { pop.hidden = true; pop.style.minHeight = ""; chip.setAttribute("aria-expanded", "false"); }
  function place() {
    const r = chip.getBoundingClientRect(), w = pop.offsetWidth;
    pop.style.top = `${Math.round(r.bottom + 6)}px`;
    pop.style.left = `${Math.round(Math.max(12, Math.min(innerWidth - w - 12, r.right - w)))}px`;
  }
  // (a poll while one is under way, from opening the menu or a button: the older answer is dropped, and only the
  // latest one sets the next timer, so the polls never double up)
  function poll() {
    clearTimeout(timer);
    const n = ++seq;
    fetch("/api/activity").then(r => (r.ok ? r.json() : null)).then(a => {
      if (!a || n !== seq) return;
      Q = a.stems; G = a.grids; S = a.spotify; L = a.djayLearn; renderChip(); if (!pop.hidden) renderPop();
      if (S && S.needsYouTube && !S.running) askYouTube();
      if (a.liveAdvice && a.liveAdvice.pending) askLive(a.liveAdvice);
    })
      .catch(() => {}).finally(() => {
        if (n !== seq) return;
        const busy = (Q && !Q.paused && Q.items.some(j => j.state === "running" || j.state === "queued")) || (G && G.running && !G.held) || (S && S.running) || learning();
        timer = setTimeout(poll, document.hidden ? 30000 : !pop.hidden || busy ? 2000 : 10000);
      });
  }
  // what each kind of work says in the chip, in brief (null: nothing to say)
  const dlNow = () => S && S.running ? { text: `Downloading ${S.song && S.total <= 1 ? S.song : S.total ? `${Math.min(S.done + 1, S.total)} of ${S.total}` : "…"}${(S.queued || []).length ? ` (+${S.queued.length})` : ""}`, bar: S.total ? 100 * S.done / S.total : 0 }
    : S && S.needsYouTube ? { text: "Downloads waiting: sign in to YouTube", held: true } : null;
  const gridNow = () => G && G.running ? { text: G.held ? `Beat analysis waiting · ${G.waiting + (G.current ? 1 : 0)}` : `Beat analysis ${G.done + 1} of ${G.total}`, bar: G.total ? 100 * G.done / G.total : 0, held: !!G.held } : null;
  // Learn grids from djay (DjayLearn.swift, through /api/djay-learn/status): the app drives djay a song at a time
  const learning = () => !!L && (L.state === "running" || L.state === "paused");
  const learnNow = () => learning() ? { text: L.state === "paused" ? "Learning from djay: waiting (music playing)" : `Learning from djay ${(L.learned || 0) + (L.sections || 0)} so far`,
    bar: L.songs ? Math.min(100, 100 * (L.step || 0) / L.songs) : 0, held: L.state === "paused" } : null;
  const lists = () => {
    const it = (Q && Q.items) || [];
    const by = (a, b) => (a.queuedAt || 0) - (b.queuedAt || 0);
    return { run: it.filter(j => j.state === "running"), wait: it.filter(j => j.state === "queued").sort(by),
             done: it.filter(j => ["done", "error", "cancelled"].includes(j.state)).sort((a, b) => (b.finishedAt || 0) - (a.finishedAt || 0)) };
  };
  function renderChip() {
    const { run, wait, done } = lists(), failed = done.filter(j => j.state === "error").length;
    let cls = "", stems = null;
    if (Q && Q.driveReady === false && (run.length || wait.length)) { cls = "paused"; stems = { text: `Stems waiting: __DRIVE__ isn't connected (${wait.length})` }; }
    else if (run.length) {
      const j = run[0]; cls = Q.paused ? "paused" : "run";
      stems = { text: `Stems: ${j.title || "a track"} ${Math.round(j.pct || 0)}%${wait.length ? ` · ${wait.length} waiting` : ""} · ~${dur(Q.secondsLeft)}${Q.paused ? " · then paused" : ""}`, bar: j.pct || 0 };
    } else if (wait.length) { cls = Q.paused ? "paused" : "run"; stems = { text: Q.paused ? `Stems paused · ${wait.length} waiting` : `Stems: starting · ${wait.length} waiting` }; }
    // downloads first (you started them), then stems, then grids; each with what it's at, in one line
    const parts = [dlNow(), stems, gridNow(), learnNow()].filter(Boolean), bar = (parts.find(p => p.bar != null) || {}).bar;
    const bad = failed + (G ? G.failed || 0 : 0) + (S && !S.running ? (S.failed || []).length : 0);
    if (parts.length && cls !== "paused") cls = parts.every(p => p.held) ? "paused" : "run";
    if (!parts.length) cls = bad ? "err" : "";
    const text = parts.length ? parts.map(p => p.text).join(" · ") : bad ? `Idle · ${bad} failed` : "Idle";
    chip.className = `ss-chip ${cls}`;
    chip.innerHTML = `<span class="ss-dot" aria-hidden="true"></span>${bar != null ? `<span class="ss-bar" aria-hidden="true"><i style="width:${Math.max(3, bar).toFixed(0)}%"></i></span>` : ""}<span class="ss-t">${esc(text)}</span>`;
    chip.title = `${text} · click for what's working in the background`;
  }
  function renderPop() {
    if (!Q) { pop.innerHTML = `<div class="ss-empty">Loading…</div>`; return; }
    const { run, wait, done } = lists(), busy = run.length || wait.length;
    const row = (j, body, buttons = "") => `<div class="ss-row" data-u="${esc(j.uuid)}"><span class="n">${esc(j.title || "?")}<small>${esc(j.artist || "")}</small></span>${buttons ? `<span class="b">${buttons}</span>` : ""}${body}</div>`;
    const plain = (title, sub, body, buttons = "") => `<div class="ss-row"><span class="n">${esc(title)}<small>${esc(sub || "")}</small></span>${buttons ? `<span class="b">${buttons}</span>` : ""}${body}</div>`;
    const finished = done.length || (S && !S.running && (S.result || S.error || (S.failed || []).length)) || (G && !G.running && (G.done || G.failed)) || (L && !learning());
    // (Clear all always there, greyed when there's nothing to clear: the header never changes height)
    let h = `<header><h3>Background activity</h3><button type="button" data-a="clear-all"${finished ? "" : " disabled"} title="Forget what's finished or failed; what's running carries on">Clear all</button></header><div class="ss-body">`;
    // Spotify's downloads (spotify_sync.py): the sync running, those waiting, the last one's result and failures. A
    // song got on its own shows as itself, from its playlist; a whole playlist as the playlist
    const what = j => j.song ? [j.song, `from ${j.playlist || j.name}`] : [j.playlist || j.name || "Spotify", ""];
    if (S && (S.running || S.result || S.error || (S.failed || []).length)) {
      h += `<h4>Downloads from Spotify</h4>`;
      const [t, from] = what(S);
      if (S.running) h += plain(t, from || (S.total ? `${S.done} of ${S.total}` : ""), `<span class="s">${esc(S.current && !S.song ? `Getting ${S.current}` : S.phase || "Working")}</span><span class="ss-prog"><i style="width:${Math.max(2, S.total ? 100 * S.done / S.total : 0)}%"></i></span>`,
        `<button type="button" data-a="dl-stop" title="Stop downloading, and drop the ones waiting">Stop</button>`);
      else h += plain(t, from, `<span class="s${S.error ? " bad" : ""}">${S.error ? `${S.needsYouTube ? "Waiting" : "Stopped"}: ${esc(S.error)}` : S.result ? `${S.phase === "Stopped" ? "Stopped" : "✓ Done"}: ${S.result.downloaded} downloaded, ${S.result.already} already here${S.result.failed ? `, ${S.result.failed} not found` : ""}` : ""}</span>`,
        S.needsYouTube && engine ? `<button type="button" data-a="yt-in" title="Sign in, and the sync carries on">Sign in…</button>` : "");
      (S.queued || []).forEach((q, i) => { const [qt, qf] = what(q); h += plain(qt, qf || "whole playlist", `<span class="s">${i ? `#${i + 1}` : "next"} · waiting</span>`); });
      (S.failed || []).slice(-8).forEach(f => { h += plain(f.title, f.artist, `<span class="s bad">Not found: ${esc(f.why)}</span>`); });
    }
    // Phrase's grid estimates (phrasedj_server estimate_*): the song now, how many wait, what failed
    if (G && (G.running || G.done || G.failed)) {
      h += `<h4>Beat analysis${G.running ? ` · ${G.waiting + (G.current ? 1 : 0)} to go` : ""}</h4>`;
      if (G.held) h += `<div class="ss-note">${esc(G.held)}</div>`;
      if (G.running) h += plain(G.song ? G.song.title || "A song" : "Starting", G.song ? G.song.artist : "", `<span class="s">${G.done} of ${G.total} done</span><span class="ss-prog"><i style="width:${Math.max(2, G.total ? 100 * G.done / G.total : 0)}%"></i></span>`,
        `<button type="button" data-a="grid-stop" title="Stop estimating (the songs left wait for the next time)">Stop</button>`);
      else h += `<div class="ss-empty">✓ ${G.done - (G.failed || 0)} estimated</div>`;
      (G.failedItems || []).forEach(f => { h += plain(f.title || "A song", f.artist, `<span class="s bad">No grid: ${esc(f.error)}</span>`); });
    }
    if (L) {   // (a run of Learn grids from djay; its end stays a few minutes)
      h += `<h4>Grids learned from djay</h4>`;
      const last = L.last && L.last.title ? `last: ${L.last.title}` : "";
      h += learning() ? plain(L.state === "paused" ? "Waiting" : "Learning", last, `<span class="s">${esc(L.msg || "")}</span><span class="ss-prog"><i style="width:${Math.max(2, learnNow().bar)}%"></i></span>`,
        engine ? `<button type="button" data-a="learn-stop" title="Stop after this song (the rest wait for the next run)">Stop</button>` : "")
        : `<div class="ss-empty">${esc(L.msg || "")}</div>`;
    }
    h += `<h4 style="display:flex;align-items:center;gap:8px">Stems<span class="ss-left" style="flex:1">${busy ? `~${dur(Q.secondsLeft)} left` : ""}</span>` +
      (busy || Q.paused ? `<button type="button" data-a="${Q.paused ? "resume" : "pause"}" title="${Q.paused ? "Start the waiting tracks" : "Finish the track separating now, then wait"}">${Q.paused ? "Resume" : "Pause"}</button>` : "") + `</h4>`;
    if (Q.driveReady === false) h += `<div class="ss-note">__DRIVE__ isn't connected: stems are saved there, so nothing can run until it is.</div>`;
    if (Q.paused) h += `<div class="ss-note">Paused: ${run.length ? "the track separating now finishes, then " : ""}the waiting tracks start when you press Resume.</div>`;
    if (!busy) h += `<div class="ss-empty">Nothing being separated</div>`;
    if (run.length) h += `<h4>Separating now</h4>` + run.map(j => row(j, `<span class="s">${esc(j.msg || "Working")}</span><span class="ss-prog"><i style="width:${Math.max(2, j.pct || 0)}%"></i></span>`,
      `<button type="button" data-a="cancel" aria-label="Cancel ${esc(j.title)}">Cancel</button>`)).join("");
    if (wait.length) h += `<h4>Waiting · ${wait.length}</h4>` + wait.map((j, i) => row(j, `<span class="s">${i ? `#${i + 1} · ` : "next · "}about ${dur(j.est || 100)}</span>`,
      (i ? `<button type="button" data-a="front" title="Separate this one next" aria-label="Move ${esc(j.title)} to the front">↑ Front</button>` : "") +
      `<button type="button" data-a="cancel" aria-label="Remove ${esc(j.title)} from the queue">✕</button>`)).join("");
    if (done.length) {
      h += `<h4>Finished <button type="button" data-a="clear" style="float:right;margin-top:-3px">Clear</button></h4>` + done.slice(0, 12).map(j => row(j,
        j.state === "error" ? `<span class="s bad">Failed: ${esc(j.error || "")}</span>` : `<span class="s">${j.state === "done" ? "✓ STEM file saved" : "Cancelled"}</span>`)).join("");
    }
    pop.innerHTML = h + `</div>`;
    pop.querySelectorAll("button[data-a]").forEach(b => b.onclick = e => {
      e.stopPropagation();
      const a = b.dataset.a, u = b.closest("[data-u]") && b.closest("[data-u]").dataset.u;
      b.disabled = true;
      if (a === "learn-stop") { if (engine) engine.postMessage({ cmd: "djayLearn.stop" }); return; }
      if (a === "dl-stop" || a === "grid-stop") { post(a === "dl-stop" ? "/api/spotify/stop" : "/api/estimate/stop").then(poll); return; }
      // (the menu keeps its height until it closes: the rows going don't pull it up under the pointer)
      if (a === "clear-all") { pop.style.minHeight = `${pop.offsetHeight}px`; Promise.all(["/api/stems/queue/clear", "/api/spotify/clear", "/api/estimate/clear", "/api/djay-learn/clear"].map(post)).then(poll); return; }
      if (a === "yt-in") { signInYouTube(); close(); return; }
      const path = a === "pause" || a === "resume" ? `/api/stems/queue/${a}` : a === "clear" ? "/api/stems/queue/clear" : `/api/stems/${u}/${a}`;
      post(path).then(q => { if (q && q.items) { Q = q; renderChip(); renderPop(); } else poll(); });
    });
  }
  window.Activity = { mount, refresh: poll };
})();
