// The deck pages (TWO / FOUR DECK, AUTO-MODE, MASHUP) with no songs: none added to Phrase DJ, and no djay Pro library
// (turned off, or not found where it was; /api/setup). The page says how to add music over itself (drag it onto the
// window: the window takes the drop even with this card up), with djay Pro as the other way, instead of waiting on an
// empty library. Closing it leaves the page as it is. window.__libraryCheck: a promise of whether
// there's a library (AUTO-MODE and MASHUP don't start choosing songs without one).
(() => {
  window.__libraryCheck = fetch("/api/setup", { cache: "no-store" }).then(r => r.json()).then(s => {
    const ok = !!(s.djay && s.djay.enabled && s.djay.libraryFound) || s.ownSongs > 0;   // (songs dropped into the app are a library too)
    if (!ok) show(s.djay && s.djay.enabled ? "Phrase DJ can't find your djay Pro library where it was, and no songs have been added to Phrase DJ itself." : "");
    return ok;
  }).catch(() => true);   // (an older server without /api/setup: as before)
  function show(why) {
    const go = () => {
      const d = document.createElement("div");
      d.id = "nolib";
      d.setAttribute("role", "alertdialog"); d.setAttribute("aria-labelledby", "nolib-h");
      d.innerHTML = `<div class="nolib-card"><h2 id="nolib-h">No songs yet</h2>
        ${why ? `<p>${why}</p>` : ""}
        <p><b>Drag music files or folders onto this window</b> to add them, or choose a music folder for Phrase DJ to watch in Settings ▸ Library. Phrase DJ finds each song's beat grid, tempo and key; the ones worth a look are listed under Grids to check.</p>
        <p>If you use djay Pro, Phrase DJ can read its library instead (read only): connect it in Settings ▸ Library.</p>
        <div class="nolib-row"><button type="button" id="nolib-settings">Settings ▸ Library</button><button type="button" class="primary" id="nolib-close">OK</button></div></div>`;
      const st = document.createElement("style");
      st.textContent = `#nolib { position: fixed; inset: 0; z-index: 9999; display: grid; place-items: center; background: color-mix(in srgb, var(--bg, #f4f6f9) 82%, transparent); backdrop-filter: blur(3px); }
        #nolib .nolib-card { width: min(520px, 92vw); background: var(--panel, #fff); color: var(--ink, #12161d); border: 1px solid var(--line, #dfe3ea); border-radius: 12px; padding: 22px 26px; font: 15px/1.5 var(--body, sans-serif); box-shadow: 0 10px 40px rgba(0,0,0,.18); }
        #nolib h2 { margin: 0 0 8px; font: 700 20px var(--display, sans-serif); } #nolib p { margin: 0 0 10px; color: var(--ink-2, #4a5261); }
        #nolib .nolib-row { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }
        #nolib button { font: 600 14px var(--body, sans-serif); padding: 8px 14px; border-radius: 7px; border: 1px solid var(--line, #dfe3ea); background: var(--panel, #fff); color: var(--ink, #12161d); cursor: pointer; }
        #nolib button.primary { background: var(--seq, #2a78d6); border-color: var(--seq, #2a78d6); color: #fff; }`;
      document.head.appendChild(st); document.body.appendChild(d);
      d.querySelector("#nolib-settings").onclick = () => { location.href = "/settings#library"; };
      d.querySelector("#nolib-close").onclick = () => d.remove();
      addEventListener("keydown", function esc(e) { if (e.key === "Escape" && d.isConnected) { d.remove(); removeEventListener("keydown", esc); } });
      d.querySelector("#nolib-close").focus();
      // songs dragged in (song_drop.js): the card's done; AUTO-MODE and MASHUP start again, now with songs to choose from
      addEventListener("phrase:songs", e => {
        if (!(e.detail && e.detail.added && e.detail.added.length)) return;
        d.remove();
        if (["/autodj", "/mashup"].includes(location.pathname)) setTimeout(() => location.reload(), 1500);
      });
    };
    if (document.body) go(); else addEventListener("DOMContentLoaded", go);
  }
})();
