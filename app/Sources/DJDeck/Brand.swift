// The Phrase DJ logo (logo option 03: the twelve-colour record) at the left end of every mode's top bar, before the
// stem queue's chip (#ss-slot). The app icon is the same drawing: tools/make_icon.swift → app/AppIcon.icns.
import Foundation

extension AppDelegate {
    /// The record mark as SVG (on the 1024 icon grid): yellow rounded square, black record, grooves, twelve-colour label.
    static let logoSVG: String = {
        let cols = ["#2531F5", "#EF8732", "#75FB4C", "#964B00", "#737F8F", "#FFFFFF", "#E93423", "#3A3A3A", "#FFFF55", "#8218F6", "#ED72B1", "#75FBFE"]
        let p = { (a: Double) in String(format: "%.1f %.1f", 512 + 170 * sin(a), 512 - 170 * cos(a)) }
        let wedges = cols.enumerated().map { i, c -> String in
            let a0 = Double(i) * .pi / 6
            return "<path d='M512 512 L\(p(a0)) A170 170 0 0 1 \(p(a0 + .pi / 6)) Z' fill='\(c)'/>"
        }.joined()
        let grooves = [360, 315, 270, 225].map { "<circle cx='512' cy='512' r='\($0)' fill='none' stroke='#2A2A2A' stroke-width='6'/>" }.joined()
        return "<svg viewBox='0 0 1024 1024' aria-hidden='true'><rect width='1024' height='1024' rx='230' fill='#FFFF55'/>"
            + "<circle cx='512' cy='512' r='400' fill='#000'/>\(grooves)\(wedges)<circle cx='512' cy='512' r='18' fill='#000'/></svg>"
    }()

    static var brandScript: String { """
    (() => {
      const slot = document.getElementById("ss-slot"); if (!slot || document.getElementById("brand")) return;
      const st = document.createElement("style");
      // the logo at the left edge and the stems chip an item of the bar of its own, spaced evenly with the rest
      st.textContent = "#ss-slot{display:contents!important}"
        + "#brand{flex:none;display:inline-flex;align-items:center;gap:7px;color:var(--ink)}"
        + "#brand svg{width:26px;height:26px;display:block}"
        // the wordmark (logo option T6, phrase brackets): each word under a section bracket, as the phrase editor marks them
        + "#brand .wm{display:inline-flex;align-items:flex-end;gap:5px;font:700 19px/1 'Helvetica Neue',Helvetica,Arial,sans-serif;letter-spacing:-0.03em;white-space:nowrap}"
        + "#brand .wm span{display:flex;flex-direction:column;gap:3px}"
        + "#brand .wm i{display:block;height:4px;border:1.5px solid currentColor;border-bottom:none}"
        + "#ss-slot .ss-chip{min-width:0;flex:0 1 auto}";
      document.head.appendChild(st);
      const b = document.createElement("span");
      b.id = "brand"; b.setAttribute("role", "img"); b.setAttribute("aria-label", "Phrase DJ");
      b.innerHTML = "\(logoSVG)<span class='wm' aria-hidden='true'><span><i></i>Phrase</span><span><i></i>DJ</span></span>";
      slot.prepend(b);
    })();
    """ }
}
