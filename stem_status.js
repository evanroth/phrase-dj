// Stem queue indicator, shared by the track page and the Auto-DJ screen (served at /stem-status.js).
// A chip that always says whether stems are being separated, which track, how far along, how many are waiting and
// roughly how long it'll take (or that the queue is paused). Click it for the whole queue: pause / resume, move a
// track to the front, cancel one, clear the finished ones.
//   StemStatus.mount(containerElement)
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
.ss-pop .ss-note { padding: 8px 12px; margin: 6px 12px 0; border-radius: 6px; background: var(--select, rgba(18, 22, 29, 0.05)); color: var(--ink-2, #4a5261); font-size: 12.5px; }`;
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const dur = s => { s = Math.max(0, Math.round(s)); if (s < 60) return `${s} s`; const m = Math.round(s / 60); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };
  const post = path => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then(r => r.json()).catch(() => null);

  let Q = null, chip = null, pop = null, timer = 0;

  function mount(container) {
    if (!container || chip) return;
    const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);
    chip = document.createElement("button");
    chip.type = "button"; chip.className = "ss-chip"; chip.setAttribute("aria-haspopup", "dialog"); chip.setAttribute("aria-expanded", "false");
    chip.innerHTML = `<span class="ss-dot" aria-hidden="true"></span><span class="ss-t">Stems…</span>`;
    container.appendChild(chip);
    pop = document.createElement("div");
    pop.className = "ss-pop"; pop.hidden = true; pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Stem queue");
    document.body.appendChild(pop);
    chip.onclick = () => (pop.hidden ? open() : close());
    addEventListener("keydown", e => { if (e.key === "Escape" && !pop.hidden) { close(); chip.focus(); } });
    addEventListener("pointerdown", e => { if (!pop.hidden && !pop.contains(e.target) && !chip.contains(e.target)) close(); }, true);
    addEventListener("resize", () => { if (!pop.hidden) place(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
    poll();
  }
  function open() { pop.hidden = false; chip.setAttribute("aria-expanded", "true"); place(); renderPop(); poll(); }
  function close() { pop.hidden = true; chip.setAttribute("aria-expanded", "false"); }
  function place() {
    const r = chip.getBoundingClientRect(), w = pop.offsetWidth;
    pop.style.top = `${Math.round(r.bottom + 6)}px`;
    pop.style.left = `${Math.round(Math.max(12, Math.min(innerWidth - w - 12, r.right - w)))}px`;
  }
  function poll() {
    clearTimeout(timer);
    fetch("/api/stems/queue").then(r => (r.ok ? r.json() : null)).then(q => { if (q) { Q = q; renderChip(); if (!pop.hidden) renderPop(); } })
      .catch(() => {}).finally(() => {
        const busy = Q && Q.items.some(j => j.state === "running" || j.state === "queued");
        timer = setTimeout(poll, document.hidden ? 30000 : !pop.hidden || (busy && !Q.paused) ? 2000 : 10000);
      });
  }
  const lists = () => {
    const it = (Q && Q.items) || [];
    const by = (a, b) => (a.queuedAt || 0) - (b.queuedAt || 0);
    return { run: it.filter(j => j.state === "running"), wait: it.filter(j => j.state === "queued").sort(by),
             done: it.filter(j => ["done", "error", "cancelled"].includes(j.state)).sort((a, b) => (b.finishedAt || 0) - (a.finishedAt || 0)) };
  };
  function renderChip() {
    const { run, wait, done } = lists(), failed = done.filter(j => j.state === "error").length;
    let cls = "", text, bar = null;
    if (Q && Q.driveReady === false && (run.length || wait.length)) { cls = "paused"; text = `Stems waiting: __DRIVE__ isn't connected (${wait.length})`; }
    else if (run.length) {
      const j = run[0]; cls = Q.paused ? "paused" : "run"; bar = j.pct || 0;
      text = `Stems: ${j.title || "a track"} ${Math.round(j.pct || 0)}%${wait.length ? ` · ${wait.length} waiting` : ""} · ~${dur(Q.secondsLeft)}${Q.paused ? " · then paused" : ""}`;
    } else if (wait.length) { cls = Q.paused ? "paused" : "run"; text = Q.paused ? `Stems paused · ${wait.length} waiting` : `Stems: starting · ${wait.length} waiting`; }
    else { cls = failed ? "err" : ""; text = failed ? `Stems idle · ${failed} failed` : "Stems idle"; }
    chip.className = `ss-chip ${cls}`;
    chip.innerHTML = `<span class="ss-dot" aria-hidden="true"></span>${bar != null ? `<span class="ss-bar" aria-hidden="true"><i style="width:${Math.max(3, bar).toFixed(0)}%"></i></span>` : ""}<span class="ss-t">${esc(text)}</span>`;
    chip.title = `${text} · click for the stem queue`;
  }
  function renderPop() {
    if (!Q) { pop.innerHTML = `<div class="ss-empty">Loading…</div>`; return; }
    const { run, wait, done } = lists(), busy = run.length || wait.length;
    const row = (j, body, buttons = "") => `<div class="ss-row" data-u="${esc(j.uuid)}"><span class="n">${esc(j.title || "?")}<small>${esc(j.artist || "")}</small></span>${buttons ? `<span class="b">${buttons}</span>` : ""}${body}</div>`;
    let h = `<header><h3>Stem queue</h3><span class="ss-left">${busy ? `~${dur(Q.secondsLeft)} left` : ""}</span>` +
      (busy || Q.paused ? `<button type="button" data-a="${Q.paused ? "resume" : "pause"}" title="${Q.paused ? "Start the waiting tracks" : "Finish the track separating now, then wait"}">${Q.paused ? "Resume" : "Pause"}</button>` : "") + `</header><div class="ss-body">`;
    if (Q.driveReady === false) h += `<div class="ss-note">__DRIVE__ isn't connected: stems are saved there, so nothing can run until it is.</div>`;
    if (Q.paused) h += `<div class="ss-note">Paused: ${run.length ? "the track separating now finishes, then " : ""}the waiting tracks start when you press Resume.</div>`;
    h += `<h4>Separating now</h4>` + (run.length ? run.map(j => row(j, `<span class="s">${esc(j.msg || "Working")}</span><span class="ss-prog"><i style="width:${Math.max(2, j.pct || 0)}%"></i></span>`,
      `<button type="button" data-a="cancel" aria-label="Cancel ${esc(j.title)}">Cancel</button>`)).join("") : `<div class="ss-empty">Nothing</div>`);
    h += `<h4>Waiting${wait.length ? ` · ${wait.length}` : ""}</h4>` + (wait.length ? wait.map((j, i) => row(j, `<span class="s">${i ? `#${i + 1} · ` : "next · "}about ${dur(j.est || 100)}</span>`,
      (i ? `<button type="button" data-a="front" title="Separate this one next" aria-label="Move ${esc(j.title)} to the front">↑ Front</button>` : "") +
      `<button type="button" data-a="cancel" aria-label="Remove ${esc(j.title)} from the queue">✕</button>`)).join("") : `<div class="ss-empty">Nothing waiting</div>`);
    if (done.length) {
      h += `<h4>Finished <button type="button" data-a="clear" style="float:right;margin-top:-3px">Clear</button></h4>` + done.slice(0, 12).map(j => row(j,
        j.state === "error" ? `<span class="s bad">Failed: ${esc(j.error || "")}</span>` : `<span class="s">${j.state === "done" ? "✓ STEM file saved" : "Cancelled"}</span>`)).join("");
    }
    pop.innerHTML = h + `</div>`;
    pop.querySelectorAll("button[data-a]").forEach(b => b.onclick = e => {
      e.stopPropagation();
      const a = b.dataset.a, u = b.closest("[data-u]") && b.closest("[data-u]").dataset.u;
      const path = a === "pause" || a === "resume" ? `/api/stems/queue/${a}` : a === "clear" ? "/api/stems/queue/clear" : `/api/stems/${u}/${a}`;
      b.disabled = true;
      post(path).then(q => { if (q && q.items) { Q = q; renderChip(); renderPop(); } else poll(); });
    });
  }
  window.StemStatus = { mount, refresh: poll };
})();
