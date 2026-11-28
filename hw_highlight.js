// Hardware highlight, shared by the pages a controller works (TWO / FOUR DECK, AUTO-MODE, MASHUP; served at
// /hw-highlight.js). When a button is pressed or a knob or fader moved on the controller, the control it works here is
// highlighted: a ring in the highlight colour that pulses out once from its border, held while the control keeps moving
// and gone just after. With "Magnify active" on, the value it changes is also shown enlarged over it while in use (the
// pitch fader: the BPM; loop ×2: the loop length), then shrinks back.
// Settings ▸ Controllers: localStorage "djay.hwHighlight" ("0": off; on unless turned off) and "djay.hwMagnify" ("1": on;
// off unless turned on). The page says what each action works:
//   HWHighlight.touch(elements, magnify)   elements: an element, a list, or a selector; magnify: the same, or nothing
(() => {
  const HOLD = 700;        // ms the highlight stays after the last event (a fader moved keeps it on)
  const MAG_HOLD = 650;    // ms the magnified value stays after the last event
  const css = `
.hwh-hot { outline: 2px solid var(--seq, #2a78d6) !important; outline-offset: 2px !important; animation: hwh-ring 0.75s ease-out; }
.hwh-hot.hwh-out { outline-color: transparent !important; transition: outline-color 0.25s ease-out; }
@keyframes hwh-ring {
  0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--seq, #2a78d6) 75%, transparent); }
  100% { box-shadow: 0 0 0 12px color-mix(in srgb, var(--seq, #2a78d6) 0%, transparent); } }
.hwh-mag { position: fixed; z-index: 1000; pointer-events: none; transform: translate(-50%, -50%) scale(0.4); opacity: 0;
  transition: transform 0.14s cubic-bezier(.2, .8, .3, 1.2), opacity 0.12s ease-out; white-space: nowrap;
  font: 700 30px var(--mono, ui-monospace, monospace); color: var(--ink, #12161d); background: var(--panel, #fff);
  border: 2px solid var(--seq, #2a78d6); border-radius: 10px; padding: 6px 14px; box-shadow: 0 10px 30px rgba(0, 0, 0, 0.25); }
.hwh-mag.on { transform: translate(-50%, -50%) scale(1); opacity: 1; }
.hwh-mag small { display: block; font: 600 11px var(--body, system-ui); letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted, #6b7382); }
@media (prefers-reduced-motion: reduce) { .hwh-hot { animation: none; } .hwh-mag { transition: opacity 0.1s; transform: translate(-50%, -50%); } }`;
  const st = document.createElement("style"); st.textContent = css; (document.head || document.documentElement).appendChild(st);

  const S = { hl: true, mag: false };
  const read = () => { try { S.hl = localStorage.getItem("djay.hwHighlight") !== "0"; S.mag = localStorage.getItem("djay.hwMagnify") === "1"; } catch (_) {} };
  read();
  addEventListener("storage", e => { if (e.key === "djay.hwHighlight" || e.key === "djay.hwMagnify") read(); });   // (changed in Settings meanwhile)

  const list = x => !x ? [] : typeof x === "string" ? [...document.querySelectorAll(x)] : x instanceof Element ? [x] : [...x].filter(Boolean);
  const shown = el => el.isConnected && el.getClientRects().length > 0;
  const timers = new WeakMap();
  function hot(el) {
    clearTimeout(timers.get(el));
    if (!el.classList.contains("hwh-hot") || el.classList.contains("hwh-out")) {   // (a new touch: the ring pulses out; held, it doesn't restart)
      el.classList.remove("hwh-hot", "hwh-out"); void el.offsetWidth; el.classList.add("hwh-hot");
    }
    timers.set(el, setTimeout(() => {
      el.classList.add("hwh-out");
      timers.set(el, setTimeout(() => el.classList.remove("hwh-hot", "hwh-out"), 260));
    }, HOLD));
  }

  // the magnifier: one at a time, over the value it shows, its text read again every frame while it's up
  let mag = null, magOf = null, magUntil = 0, raf = 0, magHtml = "";
  const textOf = el => {
    const v = el.getAttribute("aria-valuetext"), name = el.getAttribute("aria-label");
    if (v) return { v, l: name ? name.replace(/^Deck \d+ /, "") : "" };   // (a knob: its value, and what it is)
    if (el.tagName === "SELECT") return { v: el.selectedOptions[0] ? el.selectedOptions[0].textContent : el.value, l: el.dataset.hwhLabel || (name || "").replace(/,.*$/, "") };
    if (el.matches("input[type=range]")) return { v: `${Math.round(+el.value * 100)}%`, l: (name || "").replace(/^Deck \d+ /, "") };
    const cap = el.parentElement && el.parentElement.querySelector(":scope > .l");   // (a readout's caption: BPM, Tempo, Remaining)
    return { v: el.textContent.trim(), l: el.dataset.hwhLabel || (cap && cap !== el ? cap.textContent.trim() : "") };
  };
  function frame() {
    raf = 0;
    if (!mag || !magOf) return;
    if (performance.now() > magUntil || !shown(magOf)) { mag.classList.remove("on"); magOf = null; return; }
    const r = magOf.getBoundingClientRect(), t = textOf(magOf);
    const html = `${t.l ? `<small>${esc(t.l)}</small>` : ""}${esc(t.v || "–")}`;
    if (magHtml !== html) { magHtml = html; mag.innerHTML = html; }   // (kept: reading innerHTML back serialised it every frame)
    const w = mag.offsetWidth / 2 + 8, h = mag.offsetHeight / 2 + 8;
    mag.style.left = `${Math.max(w, Math.min(innerWidth - w, r.left + r.width / 2))}px`;
    mag.style.top = `${Math.max(h, Math.min(innerHeight - h, r.top + r.height / 2))}px`;
    raf = requestAnimationFrame(frame);
  }
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function magnify(el) {
    if (!mag) { mag = document.createElement("div"); mag.className = "hwh-mag"; mag.setAttribute("aria-hidden", "true"); document.body.appendChild(mag); }
    magOf = el; magUntil = performance.now() + MAG_HOLD;
    if (!raf) raf = requestAnimationFrame(frame);
    requestAnimationFrame(() => mag && magOf && mag.classList.add("on"));
  }

  window.HWHighlight = {
    touch(els, mag) {
      if (document.hidden) return;
      try {
        if (S.hl) list(els).filter(shown).forEach(hot);
        if (S.mag) { const m = list(mag).find(shown); if (m) magnify(m); }
      } catch (_) {}   // (a highlight never gets in the way of what the controller does)
    },
    get settings() { return { ...S }; },
  };
})();
