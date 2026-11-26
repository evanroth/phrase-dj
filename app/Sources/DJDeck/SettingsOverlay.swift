// Settings opens over the page instead of replacing it, so whatever plays carries on untouched: the page (and the
// engine behind it) never notices. The gear button (and window.__openSettings(hash)) shows /settings?overlay=1 in a
// full-window frame; the app's events for Settings (audio devices) are passed on to it; closing it (✕, Escape) tells
// the page which settings changed: window.__settingsChanged(keys) if the page has one, else the theme is applied and,
// for a change the page only reads when it opens (the stem count), a note says when it applies.
extension AppDelegate {
    static let settingsOverlayScript = """
    (() => {
      if (window.top !== window || location.pathname.startsWith("/settings")) return;
      let frame = null, before = null, orig = null;
      const snap = () => { const o = {}; try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k && k.startsWith("djay.")) o[k] = localStorage.getItem(k); } } catch (_) {} return o; };
      function open(hash) {
        if (frame) { if (hash) try { frame.contentWindow.location.hash = hash; } catch (_) {} return; }   // (open: to that place in it)
        before = snap();
        frame = document.createElement("iframe");
        frame.src = "/settings?overlay=1" + (hash || "");
        frame.title = "Settings";
        frame.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;border:0;z-index:2147483000;background:var(--bg,#fff)";
        document.body.appendChild(frame);
        // the app's events reach the top page only: Settings gets the ones it listens for too
        orig = window.__adjEvent;
        window.__adjEvent = function (name, d) {
          if (frame && (name === "devices" || name === "outputError" || name === "mapping" || name === "ctlMsg" || name === "mapAdded")) { try { frame.contentWindow.__adjEvent && frame.contentWindow.__adjEvent(name, d); } catch (_) {} }
          if (frame && (name === "ctlMsg" || name === "mapAdded")) return;   // (the editor's monitor: Settings' alone)
          return orig ? orig.apply(this, arguments) : undefined;
        };
        frame.addEventListener("load", () => { try { frame.contentWindow.focus(); } catch (_) {} });
      }
      // (Settings asks by message, and the rest waits for this page's own next task: work started from inside the
      // frame being removed would be cut off, and a navigation it starts (a rebuild) refused, the music then stopping)
      function close() {
        if (!frame) return;
        frame.remove(); frame = null;
        window.__adjEvent = orig;
        try { window.webkit.messageHandlers.engine.postMessage({ cmd: "dd.mapWatch", on: false }); } catch (_) {}   // (the controller acts again)
        setTimeout(applyChanges, 0);
      }
      function applyChanges() {
        const now = snap(), keys = [...new Set([...Object.keys(before || {}), ...Object.keys(now)])].filter(k => before[k] !== now[k]);
        if (!keys.length) return;
        if (!window.__djayInvert) try { const th = localStorage.getItem("djay.theme"); if (th === "light" || th === "dark") document.documentElement.dataset.theme = th; else delete document.documentElement.dataset.theme; } catch (_) {}
        if (window.__applyHighlight) window.__applyHighlight();
        if (typeof window.__settingsChanged === "function") { try { window.__settingsChanged(keys); return; } catch (_) {} }
        if (keys.includes("djay.stems")) toast("The stem count changes the next time this mode opens");
      }
      function toast(t) {
        const el = document.createElement("div"); el.textContent = t; el.setAttribute("role", "status");
        el.style.cssText = "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:2147483001;padding:8px 14px;border-radius:6px;background:var(--ink,#222);color:var(--bg,#fff);font:13px -apple-system,sans-serif";
        document.body.appendChild(el); setTimeout(() => el.remove(), 4500);
      }
      window.__openSettings = open; window.__closeSettings = () => setTimeout(close, 0); window.__settingsToast = toast;
      addEventListener("message", e => { if (e.origin === location.origin && e.data && e.data.djaySettings === "close") close(); });
      // VIDEO opens over the page too (the app turns a navigation to /video into this), so the music plays on; the
      // app's VIDEO events are passed into it; its mode menu: this page's mode closes it, another goes there
      let vframe = null;
      window.__openVideo = () => {
        if (vframe) return;
        vframe = document.createElement("iframe");
        vframe.src = "/video?overlay=1"; vframe.title = "VIDEO";
        vframe.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;border:0;z-index:2147482999;background:var(--bg,#fff)";
        document.body.appendChild(vframe);
        window.__videoEvent = (n, d) => { try { vframe && vframe.contentWindow.__videoEvent && vframe.contentWindow.__videoEvent(n, d); } catch (_) {} };
        vframe.addEventListener("load", () => { try { vframe.contentWindow.focus(); } catch (_) {} });
      };
      const closeVideo = () => { if (!vframe) return; vframe.remove(); vframe = null; window.__videoEvent = undefined; };
      addEventListener("message", e => {
        if (e.origin !== location.origin || !e.data || !e.data.djayVideo) return;
        const to = e.data.to || "";
        if (!to || to.split("?")[0] === location.pathname) setTimeout(closeVideo, 0);   // (this page's own mode: back to it)
        else setTimeout(() => { location.href = to; }, 0);                               // (another mode: as the mode menu goes there)
      });
      // the gear: open over the page (before the button's own handler, which would leave the page)
      document.addEventListener("click", e => {
        const g = e.target.closest && e.target.closest("button.gear, a[href^='/settings']");
        if (!g) return;
        e.preventDefault(); e.stopImmediatePropagation(); open(g.getAttribute("href") && g.getAttribute("href").includes("#") ? g.getAttribute("href").slice(g.getAttribute("href").indexOf("#")) : "");
      }, true);
    })();
    """
}
