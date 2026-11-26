// The menu bar's own ways around the app: Settings… (⌘,), the Go menu (each mode, ⌘1–⌘6, and each Settings section),
// the Window menu, and the Help menu's search, which finds Settings' rows as well as menu items (macOS lists them as
// help topics: choosing one opens Settings at that row). The sections and rows are read from settings.html, so they
// follow it.
import AppKit

/// Settings' sections (its table of contents) and rows (label, section, help text), read from settings.html.
struct SettingsIndex {
    struct Row { let section: String, sectionTitle: String, label: String, help: String }
    var sections: [(id: String, title: String)] = []
    var rows: [Row] = []

    static func load() -> SettingsIndex {
        let url = (AppDelegate.bundleResources?.appendingPathComponent("server") ?? AppDelegate.serverHome).appendingPathComponent("settings.html")
        guard let html = try? String(contentsOf: url, encoding: .utf8) else { djLog("menus: no settings.html at %@", url.path); return SettingsIndex() }
        var ix = SettingsIndex()
        let toc = matches(html, #"<nav class="toc"[^>]*>(.*?)</nav>"#).first?[1] ?? ""
        ix.sections = matches(toc, ##"<a href="#([\w-]+)">(.*?)</a>"##).map { (id: $0[1], title: text($0[2])) }
        let titles = Dictionary(ix.sections.map { ($0.id, $0.title) }, uniquingKeysWith: { a, _ in a })
        for s in matches(html, #"<section[^>]*\bid="([\w-]+)"[^>]*>(.*?)</section>"#) {
            for r in s[2].components(separatedBy: #"<div class="row"#).dropFirst() {
                // (the label's own words: a note in it, like "(optional)", left out)
                guard let lab = matches(r, #"<(?:span class="lab"|label for="[^"]*")[^>]*>([^<]*)"#).first.map({ text($0[1]) }), !lab.isEmpty else { continue }
                let help = matches(r, #"<div class="help"[^>]*>(.*)"#).first.map { text($0[1]) } ?? ""
                ix.rows.append(Row(section: s[1], sectionTitle: titles[s[1]] ?? s[1], label: lab, help: help))
            }
        }
        return ix
    }

    private static func matches(_ s: String, _ pattern: String) -> [[String]] {
        guard let re = try? NSRegularExpression(pattern: pattern, options: [.dotMatchesLineSeparators]) else { return [] }
        let ns = s as NSString
        return re.matches(in: s, range: NSRange(location: 0, length: ns.length)).map { m in
            (0..<m.numberOfRanges).map { m.range(at: $0).location == NSNotFound ? "" : ns.substring(with: m.range(at: $0)) }
        }
    }

    /// HTML as plain words: tags gone, entities read, spaces collapsed.
    private static func text(_ html: String) -> String {
        var s = html.replacingOccurrences(of: "<[^>]+>", with: " ", options: .regularExpression)
        for (e, c) in [("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", "\""), ("&#39;", "'"), ("&nbsp;", " ")] { s = s.replacingOccurrences(of: e, with: c) }
        return s.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression).trimmingCharacters(in: .whitespaces)
    }
}

/// The Help menu's search over Settings' rows. macOS asks on a background thread: the index is fixed once made.
final class SettingsSearch: NSObject, NSUserInterfaceItemSearching {
    let index: SettingsIndex
    let open: @MainActor (String) -> Void
    init(index: SettingsIndex, open: @escaping @MainActor (String) -> Void) { self.index = index; self.open = open }

    func searchForItems(withSearch search: String, resultLimit: Int, matchedItemHandler handle: @escaping ([Any]) -> Void) {
        let words = search.lowercased().split(whereSeparator: \.isWhitespace).map(String.init)
        guard !words.isEmpty else { handle([]); return }
        // the label's words count most, then the section's, then the help text's
        let scored: [(Int, Int)] = index.rows.enumerated().compactMap { i, r in
            let lab = r.label.lowercased(), sec = r.sectionTitle.lowercased(), help = r.help.lowercased()
            var score = 0
            for w in words {
                if lab.contains(w) { score += 4 } else if sec.contains(w) { score += 2 } else if help.contains(w) { score += 1 } else { return nil }
            }
            return (score, i)
        }
        handle(scored.sorted { $0.0 > $1.0 || ($0.0 == $1.0 && $0.1 < $1.1) }.prefix(resultLimit).map { index.rows[$0.1] })
    }

    func localizedTitles(forItem item: Any) -> [String] {
        guard let r = item as? SettingsIndex.Row else { return [] }
        return ["\(r.label) (Settings ▸ \(r.sectionTitle))"]
    }

    func performAction(forItem item: Any) {
        guard let r = item as? SettingsIndex.Row else { return }
        let hash = "#row=" + (r.label.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? "")
        DispatchQueue.main.async { MainActor.assumeIsolated { self.open(hash) } }
    }
}

@MainActor private var settingsSearch: SettingsSearch?

extension AppDelegate {
    static let modes: [(title: String, value: String)] = [("TWO DECK", "two"), ("FOUR DECK", "four"), ("AUTO-MODE", "auto"),
                                                          ("MASHUP", "mashup"), ("PHRASE EDITOR", "single"), ("VIDEO", "video")]

    /// The app menu's Settings… item, and the Go and Window menus; the Help menu's search learns Settings' rows.
    func settingsMenuItem() -> NSMenuItem {
        let item = NSMenuItem(title: "Settings…", action: #selector(openSettingsMenu), keyEquivalent: ",")
        item.target = self
        return item
    }

    func goMenuItem(_ ix: SettingsIndex) -> NSMenuItem {
        let item = NSMenuItem(), menu = NSMenu(title: "Go")
        menu.addItem(.sectionHeader(title: "Modes"))
        for (k, m) in AppDelegate.modes.enumerated() {
            let i = menu.addItem(withTitle: m.title, action: #selector(goMode(_:)), keyEquivalent: "\(k + 1)")
            i.target = self; i.representedObject = m.value
        }
        if !ix.sections.isEmpty {
            menu.addItem(.separator())
            menu.addItem(.sectionHeader(title: "Settings"))
            for s in ix.sections {
                let i = menu.addItem(withTitle: s.title, action: #selector(goSettingsSection(_:)), keyEquivalent: "")
                i.target = self; i.representedObject = "#" + s.id
            }
        }
        item.submenu = menu
        return item
    }

    func windowMenuItem() -> NSMenuItem {
        let item = NSMenuItem(), menu = NSMenu(title: "Window")
        menu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        menu.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Bring All to Front", action: #selector(NSApplication.arrangeInFront(_:)), keyEquivalent: "")
        item.submenu = menu
        NSApp.windowsMenu = menu
        return item
    }

    func registerSettingsSearch(_ ix: SettingsIndex) {
        let s = SettingsSearch(index: ix) { [weak self] hash in self?.openSettings(hash) }
        settingsSearch = s
        NSApp.registerUserInterfaceItemSearchHandler(s)
    }

    @objc func openSettingsMenu() { openSettings("") }
    @objc func goSettingsSection(_ item: NSMenuItem) { openSettings(item.representedObject as? String ?? "") }
    @objc func openKeyboardHelp() { openSettings("#keyboard") }
    @objc func openWebsite() { NSWorkspace.shared.open(URL(string: "https://phrasedj.evan-roth.com")!) }

    /// Settings over the page, as the gear opens it (at a section, #id, or a row, #row=<label>); on Settings' own page,
    /// that place in it.
    func openSettings(_ hash: String) {
        guard let web, let lit = jsString(hash) else { return }
        web.window?.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("""
        (() => { const h = \(lit);
          if (location.pathname.startsWith("/settings")) { if (h) location.hash = h; return; }
          if (window.__openSettings) window.__openSettings(h); else location.href = "/settings" + h; })()
        """)
    }

    /// A mode, as the page's own mode menu picks it (so a mode that hands its music on still does); Settings or VIDEO
    /// over the page closes first.
    @objc func goMode(_ item: NSMenuItem) {
        guard let web, let v = item.representedObject as? String, let lit = jsString(v) else { return }
        web.window?.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("""
        (() => { const v = \(lit), s = document.getElementById("mode-pick");
          if (window.__closeSettings) window.__closeSettings();
          setTimeout(() => {
            if (s && s.value === v && v !== "video") { window.postMessage({ djayVideo: true, to: "" }, location.origin); return; }   // (this mode: VIDEO over it closes)
            if (s && [...s.options].some(o => o.value === v)) { s.value = v; s.dispatchEvent(new Event("change")); return; }
            location.href = { two: "/twodeck", four: "/fourdeck", auto: "/autodj", mashup: "/mashup", video: "/video", single: "/single" }[v];
          }, 0); })()
        """)
    }

    private func jsString(_ s: String) -> String? {
        guard let d = try? JSONSerialization.data(withJSONObject: [s]), let a = String(data: d, encoding: .utf8) else { return nil }
        return String(a.dropFirst().dropLast())
    }
}
