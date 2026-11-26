// Music files dropped on the app's window (served as /song-drop.js). The window catches the drop, since a page never
// sees a dropped file's path, and calls window.__filesDropped(paths): they become songs in the library, and each gets an
// estimated beat grid. Listens to nothing itself: libraries refresh on the "phrase:songs" event.
(() => {
  let box, hideT, watching = false;
  const say = (msg, stay) => {
    if (!box) {
      box = document.createElement("div");
      box.setAttribute("role", "status");
      box.style.cssText = "position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:10000;max-width:min(560px,90vw);padding:9px 14px;border-radius:8px;" +
        "background:var(--ink,#12161d);color:var(--bg,#fff);font:600 14px/1.4 var(--body,sans-serif);box-shadow:0 6px 24px rgba(0,0,0,.25)";
      document.body.appendChild(box);
    }
    box.textContent = msg; box.hidden = false;
    clearTimeout(hideT);
    if (!stay) hideT = setTimeout(() => { box.hidden = true; }, 6000);
  };
  const songs = n => `${n} song${n === 1 ? "" : "s"}`;
  const tell = detail => dispatchEvent(new CustomEvent("phrase:songs", { detail }));
  const watch = async () => {
    if (watching) return;
    watching = true;
    let done = -1;
    try {
      for (;;) {
        await new Promise(r => setTimeout(r, 3000));
        const s = await (await fetch("/api/estimate", { cache: "no-store" })).json();
        if (s.done !== done) { done = s.done; tell({}); }
        if (!s.running) {
          say(s.failed ? `Grids estimated, except ${songs(s.failed)}: open a song to see why` : "Grids estimated: most land on the beat. Check the downbeats of the ones under Grids to check, in the library");
          return;
        }
        say(s.held || `Estimating grids: ${s.done} of ${s.total} done`, true);
      }
    } catch (_) { /* the server restarted: the list catches up the next time it's read */ } finally { watching = false; }
  };
  window.__filesDropped = async paths => {
    say("Adding…", true);
    try {
      const r = await fetch("/api/songs/add", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ paths }) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.status);
      const a = j.added.length, e = j.existing.length, k = j.skipped.length, parts = [];
      if (a) parts.push(`Added ${a === 1 ? `“${j.added[0].title}”` : songs(a)}`);
      if (e) parts.push(`${a ? `${songs(e)} ` : e === 1 ? `“${j.existing[0].title}” ` : `${songs(e)} `}already in your library`);
      if (k) parts.push(`${k} skipped${k === 1 ? `: ${j.skipped[0].why}` : ""}`);
      if (j.note) parts.push(`no grid yet: ${j.note}`);
      say(parts.join(" · ") || "Nothing to add there");
      tell(j);
      if (j.estimating) watch();
      return j;
    } catch (e) { say(`Couldn't add that: ${e.message}`); }
  };
})();
