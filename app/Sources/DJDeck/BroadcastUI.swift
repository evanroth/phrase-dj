// BROADCAST: the window (broadcast.html, from the project folder like VIDEO's page) and its commands. The BROADCAST
// button in every page's top bar (put there by the app: `castButtonScript`) opens it; it shows ● LIVE while on.
// Page → app ("engine" handler, cmd "cast.*"):
//   cast.open / cast.status                 open the window / (a page) ask whether it's live
//   cast.info {name, location, genre, website, notes, showPlaying}   the show (kept for next time)
//   cast.friends {on, port?, max?}          the private stream: this Mac serves it; the router's port opened (UPnP / NAT-PMP)
//   cast.newLink                            a new private key (old links stop working)
//   cast.twitch {on, picture: app|video|card, quality: 720p|1080p, test}
//   cast.twitchKey {key}                    the stream key, into the Keychain ("" removes it); an rtmp(s):// URL works too
//   cast.record {on}                        save what goes out (~/Music/Phrase DJ Broadcasts)
//   cast.radio {on?, server?: {host, port, mount, user, tls}}   a radio station's DJ input (RadioCast.swift); the server is kept
//   cast.radioPassword {password}           its password, into the Keychain ("" removes it)
//   cast.copy {text} / cast.openURL {url} / cast.reveal
// Events (window.__castEvent): "state" {…} (every second while the window's open or anything's on)
import AppKit
import DeckEngine
import Security
import WebKit

final class CastState {
    var hub: CastHub?
    var friends: FriendsServer?, mapping: PortMapping?, mapping2: String?, mapBusy = false, lan: String?, publicIP: String?
    var twitch: TwitchCast?
    var radio: RadioCast?, radioError: String?
    var recorder: CastRecorder?
    var videoRec: VideoRecorder?          // VIDEO ▸ Record (VideoRecorder.swift)
    var window: NSWindow?, web: WKWebView?
    var timer: Timer?, renew: Timer?
    var lastLive: Bool?
    var friendsSince: Date?
    var info = ShowInfo()
    var showPlaying = true
    var friendsError: String?
}

extension AppDelegate {
    var castHub: CastHub {
        if let h = cast.hub { return h }
        let h = CastHub(mixer: mixer, single: deck); cast.hub = h; return h
    }
    private var ud: UserDefaults { .standard }
    var castKey: String {
        if let k = ud.string(forKey: "castKey"), k.count >= 12 { return k }
        return newCastKey()
    }
    @discardableResult func newCastKey() -> String {
        let a = Array("abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789")
        let k = String((0..<16).map { _ in a[Int.random(in: 0..<a.count)] })
        ud.set(k, forKey: "castKey"); return k
    }
    var castPort: UInt16 { UInt16(clamping: ud.integer(forKey: "castPort") == 0 ? 8790 : ud.integer(forKey: "castPort")) }
    var castLive: Bool { cast.friends != nil || cast.twitch != nil || cast.radio != nil }

    func handleCast(_ cmd: String, _ m: [String: Any]) {
        switch cmd {
        case "cast.open": openCastWindow(query: m["query"] as? String ?? "")
        case "cast.status": cast.lastLive = nil; castLiveChanged()
        case "cast.state": emitCastState()
        case "cast.info":
            var i = cast.info
            for (k, kp) in [("name", \ShowInfo.name), ("location", \ShowInfo.location), ("genre", \ShowInfo.genre), ("website", \ShowInfo.website), ("notes", \ShowInfo.notes)] as [(String, WritableKeyPath<ShowInfo, String>)] {
                if let v = m[k] as? String { i[keyPath: kp] = String(v.prefix(k == "notes" ? 600 : 120)) }
            }
            if let s = m["showPlaying"] as? Bool { cast.showPlaying = s; ud.set(s, forKey: "castShowPlaying") }
            cast.info = i
            if let d = try? JSONEncoder().encode(i) { ud.set(d, forKey: "castInfo") }
            pushCastInfo()
        case "cast.friends":
            if let p = (m["port"] as? NSNumber)?.intValue, (1024...65535).contains(p), cast.friends == nil { ud.set(p, forKey: "castPort") }
            if let mx = (m["max"] as? NSNumber)?.intValue { ud.set(mx, forKey: "castMax"); cast.hub?.queue.async { self.cast.friends?.maxListeners = mx } }
            if let on = m["on"] as? Bool { on ? startFriends() : stopFriends() }
        case "cast.newLink":
            guard cast.friends == nil else { return }
            newCastKey()
        case "cast.twitch":
            if let on = m["on"] as? Bool {
                if on { startTwitch(picture: TwitchCast.Picture(rawValue: m["picture"] as? String ?? "") ?? .app, quality: m["quality"] as? String ?? "720p", test: m["test"] as? Bool ?? false,
                                    url: (m["testURL"] as? String).flatMap { $0.hasPrefix("rtmp://127.0.0.1") || ProcessInfo.processInfo.environment["DJDECK_TESTURLS"] == "1" ? $0 : nil }) }
                else { stopTwitch() }
            }
        case "cast.twitchKey":
            let k = ((m["key"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            keychain(set: k.isEmpty ? nil : k)
        case "cast.record":
            if m["on"] as? Bool == true { startRecording() } else { stopRecording() }
        case "cast.radio":
            if let s = m["server"] as? [String: Any], cast.radio == nil {
                var r = radioServer
                if let v = s["host"] as? String { r.host = String(v.trimmingCharacters(in: .whitespacesAndNewlines).prefix(200)) }
                if let v = (s["port"] as? NSNumber)?.intValue, (1...65535).contains(v) { r.port = v }
                if let v = s["mount"] as? String { r.mount = String(v.trimmingCharacters(in: .whitespacesAndNewlines).prefix(100)) }
                if let v = s["user"] as? String { r.user = String(v.trimmingCharacters(in: .whitespacesAndNewlines).prefix(100)) }
                if let v = s["tls"] as? Bool { r.tls = v }
                if let d = try? JSONEncoder().encode(r) { ud.set(d, forKey: "castRadio") }
            }
            if let on = m["on"] as? Bool {
                if on {
                    // (selftests: a local server and password, nothing saved)
                    let test = (m["test"] as? [String: Any]).flatMap { t -> (RadioCast.Server, String)? in
                        guard let h = t["host"] as? String, h == "127.0.0.1" || ProcessInfo.processInfo.environment["DJDECK_TESTURLS"] == "1" else { return nil }
                        return (RadioCast.Server(host: h, port: (t["port"] as? NSNumber)?.intValue ?? 8000, mount: t["mount"] as? String ?? "/live",
                                                 user: t["user"] as? String ?? "source", tls: t["tls"] as? Bool ?? false), t["password"] as? String ?? "")
                    }
                    startRadio(test)
                } else { stopRadio() }
            }
        case "cast.radioPassword":
            let p = ((m["password"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            keychain(set: p.isEmpty ? nil : p, account: "radioPassword")
        case "cast.copy":
            if let t = m["text"] as? String { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(t, forType: .string) }
        case "cast.openURL":
            if let s = m["url"] as? String, let u = URL(string: s), ["http", "https"].contains(u.scheme ?? "") { NSWorkspace.shared.open(u) }
        case "cast.reveal":
            let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Music/Phrase DJ Broadcasts")
            if let u = cast.recorder?.url ?? (FileManager.default.fileExists(atPath: dir.path) ? dir : nil) { NSWorkspace.shared.activateFileViewerSelecting([u]) }
        default: break
        }
        emitCastState()
    }

    func setUpCast() {
        if let d = ud.data(forKey: "castInfo"), let i = try? JSONDecoder().decode(ShowInfo.self, from: d) { cast.info = i }
        cast.showPlaying = ud.object(forKey: "castShowPlaying") as? Bool ?? true
        let t = Timer(timeInterval: 1, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.castSecond() } }
        RunLoop.main.add(t, forMode: .common); cast.timer = t
    }

    /// Once a second: what's playing (to listeners), the window's state, the pages' ● LIVE.
    func castSecond() {
        guard castLive || cast.window?.isVisible == true else { return }
        pushCastInfo()
        emitCastState()
    }

    // MARK: the window

    func openCastWindow(query: String = "") {
        if let w = cast.window { w.makeKeyAndOrderFront(nil); emitCastState(); return }
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "engine")
        cfg.mediaTypesRequiringUserActionForPlayback = []
        let web = WKWebView(frame: .zero, configuration: cfg)
        web.isInspectable = true
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 900, height: 820), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        w.title = "Phrase DJ — Broadcast"
        w.minSize = NSSize(width: 560, height: 480)
        w.contentView = web
        w.isReleasedWhenClosed = false
        w.center(); w.setFrameAutosaveName("DJDeckBroadcast")
        cast.window = w; cast.web = web
        if let page = try? String(contentsOf: projectHome.appendingPathComponent("broadcast.html"), encoding: .utf8) {
            web.loadHTMLString(pageSkeleton(page), baseURL: URL(string: "\(server)/broadcast\(query.hasPrefix("?") ? query : "")")!)
        } else { web.loadHTMLString("<p style='font:14px sans-serif;padding:20px'>broadcast.html is missing.</p>", baseURL: nil) }
        w.makeKeyAndOrderFront(nil)
    }

    var projectHome: URL {
        ProcessInfo.processInfo.environment["DJAY_HOME"].map { URL(fileURLWithPath: $0) }
            ?? Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    }

    func pageSkeleton(_ body: String) -> String {
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">"
            + "<style>body{margin:0;font-size:14px}[hidden]{display:none!important}</style></head><body>" + body + "</body></html>"
    }

    func emitCast(_ name: String, _ d: [String: Any]) {
        guard let web = cast.web, let json = try? JSONSerialization.data(withJSONObject: d), let s = String(data: json, encoding: .utf8) else { return }
        web.evaluateJavaScript("window.__castEvent && window.__castEvent(\"\(name)\", \(s))")
    }

    func emitCastState() {
        castLiveChanged()
        guard cast.web != nil else { return }
        let c = cast, port = c.friends?.port ?? castPort, key = c.friends?.key ?? castKey
        var fr: [String: Any] = ["on": c.friends != nil, "port": Int(port), "max": ud.object(forKey: "castMax") as? Int ?? 20, "busy": c.mapBusy]
        if let f = c.friends {
            fr["listeners"] = f.listeners; fr["peak"] = f.peak
            fr["seconds"] = c.friendsSince.map { Int(-$0.timeIntervalSinceNow) } ?? 0
        }
        if let lan = c.lan { fr["lanLink"] = "http://\(lan):\(port)/listen/\(key)" }
        let ext = c.mapping?.externalIP.flatMap { PortMapper.isPrivate($0) ? nil : $0 } ?? c.publicIP
        if let ext { fr["link"] = "http://\(ext):\(port)/listen/\(key)" }
        if let m = c.mapping {
            fr["method"] = m.method
            if let e = m.error { fr["routerError"] = e }
            if let x = m.externalIP, PortMapper.isPrivate(x) { fr["cgnat"] = x }
        }
        if let e = c.friendsError { fr["error"] = e }
        var tw: [String: Any] = ["on": c.twitch != nil, "keySaved": keychainKey() != nil, "keyHint": keychainKey().map { $0.hasPrefix("rtmp") ? "custom server" : "••••" + String($0.suffix(4)) } ?? ""]
        if let t = c.twitch {
            tw["status"] = t.status; tw["error"] = t.error ?? ""; tw["warning"] = t.warning ?? ""; tw["kbps"] = t.kbps
            tw["seconds"] = Int(-t.startedAt.timeIntervalSinceNow); tw["picture"] = t.picture.rawValue; tw["reconnects"] = t.reconnects; tw["dropped"] = t.dropped
        }
        var rec: [String: Any] = ["on": c.recorder != nil]
        if let r = c.recorder { rec["path"] = r.url.path; rec["bytes"] = r.bytes }
        let rs = c.radio?.server ?? radioServer
        var ra: [String: Any] = ["on": c.radio != nil, "passwordSaved": keychain(account: "radioPassword") != nil,
                                 "server": ["host": rs.host, "port": rs.port, "mount": rs.mount, "user": rs.user, "tls": rs.tls]]
        if let r = c.radio { ra["status"] = r.status; ra["seconds"] = Int(-r.startedAt.timeIntervalSinceNow); ra["kbps"] = r.kbps; ra["reconnects"] = r.reconnects }
        if let e = c.radio?.error ?? c.radioError { ra["error"] = e }
        let i = c.info
        emitCast("state", ["friends": fr, "twitch": tw, "record": rec, "radio": ra, "nowPlaying": currentTrackName() ?? "",
                           "info": ["name": i.name, "location": i.location, "genre": i.genre, "website": i.website, "notes": i.notes, "showPlaying": c.showPlaying],
                           "videoOn": video.on])
    }

    /// The pages' BROADCAST button: ● LIVE while anything's on.
    func castLiveChanged() {
        let on = castLive
        guard on != cast.lastLive else { return }
        cast.lastLive = on
        web.evaluateJavaScript("window.__castLive && window.__castLive(\(on))")
    }

    // MARK: what's playing

    /// The song you hear most: the loudest deck that's playing (and up on the mixer), else the single player's.
    func currentTrackName() -> String? {
        var best: (String, Float)?
        if mixerOn, exporter == nil {
            for (i, d) in mixer.decks.enumerated() where d.isPlaying {
                let g = d.gains, lvl = d.volume * max(g.vocals, g.drums, g.otherBass)
                if let u = adjUUID[i], lvl > (best?.1 ?? 0.05) { best = (u, lvl) }
            }
        }
        if best == nil, deck.isPlaying, let u = singleUUID { best = (u, 1) }
        guard let u = best?.0 else { return nil }
        return phraseWatch.name(u)
    }

    func pushCastInfo() {
        var i = cast.info
        i.nowPlaying = cast.showPlaying ? (currentTrackName() ?? "") : ""
        if let f = cast.friends { cast.hub?.queue.async { f.info = i } }
        if let t = cast.twitch, t.info.nowPlaying != i.nowPlaying || t.info.name != i.name || t.info.genre != i.genre || t.info.location != i.location || t.info.website != i.website { t.info = i }
        cast.radio?.setInfo(i)
    }

    // MARK: friends

    func startFriends() {
        guard cast.friends == nil else { return }
        let f = FriendsServer(port: castPort, key: castKey, queue: castHub.queue)
        f.maxListeners = ud.object(forKey: "castMax") as? Int ?? 20
        f.failed = { [weak self] e in self?.cast.friendsError = "The stream couldn't start on port \(self?.castPort ?? 0) (\(e)): try another port"; self?.stopFriends(keepError: true) }
        do { try f.start() } catch { cast.friendsError = "The stream couldn't start (\(error.localizedDescription))"; emitCastState(); return }
        cast.friendsError = nil
        cast.friends = f; cast.friendsSince = Date()
        castHub.add(f)
        pushCastInfo()
        djLog("broadcast friends: on, port %d", Int(castPort))
        mapPort()
        let r = Timer(timeInterval: 1800, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.mapPort() } }   // (the lease is an hour)
        RunLoop.main.add(r, forMode: .common); cast.renew = r
    }

    /// The router's port, and where friends reach this Mac (in the background: discovery takes a few seconds).
    func mapPort() {
        let port = castPort
        cast.mapBusy = true; emitCastState()
        DispatchQueue.global(qos: .userInitiated).async {
            let lan = PortMapper.lanAddress()
            let m = PortMapper.open(port: port)
            // no router help: this Mac's internet address from a lookup service (for a port forwarded by hand). Only
            // then; broadcast.html says so under the link. ipify sees the address and nothing else (a plain GET).
            var pub: String?
            if m.error != nil || m.externalIP == nil || PortMapper.isPrivate(m.externalIP ?? "") {
                let sem = DispatchSemaphore(value: 0)
                nonisolated(unsafe) var got: String?
                URLSession.shared.dataTask(with: URL(string: "https://api.ipify.org")!) { d, _, _ in got = d.flatMap { String(data: $0, encoding: .utf8) }; sem.signal() }.resume()
                _ = sem.wait(timeout: .now() + 5)
                pub = got?.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            DispatchQueue.main.async {
                self.cast.lan = lan; self.cast.mapBusy = false
                guard self.cast.friends != nil else { if m.error == nil { DispatchQueue.global().async { PortMapper.remove(m, port: port) } }; return }
                self.cast.mapping = m; self.cast.publicIP = pub
                djLog("broadcast friends: router %@ %@ (outside address %@, local %@)", m.method.isEmpty ? "-" : m.method, m.error ?? "port open", m.externalIP ?? pub ?? "?", lan ?? "?")
                self.emitCastState()
            }
        }
    }

    func stopFriends(keepError: Bool = false) {
        guard let f = cast.friends else { return }
        castHub.remove(f); f.stop()
        cast.friends = nil; cast.friendsSince = nil
        cast.renew?.invalidate(); cast.renew = nil
        if let m = cast.mapping, m.error == nil { let p = castPort; DispatchQueue.global().async { PortMapper.remove(m, port: p) } }
        cast.mapping = nil; cast.publicIP = nil
        if !keepError { cast.friendsError = nil }
        djLog("broadcast friends: off (%d listeners at most, %d in all)", f.peak, f.served)
        emitCastState()
    }

    // MARK: Twitch

    func startTwitch(picture: TwitchCast.Picture, quality: String, test: Bool) {
        startTwitch(picture: picture, quality: quality, test: test, url: nil)
    }

    /// `url`: a server to send to instead of the saved key's (selftests; nothing is stored).
    func startTwitch(picture: TwitchCast.Picture, quality: String, test: Bool, url testURL: String?) {
        guard cast.twitch == nil, let key = testURL ?? keychainKey() else { return }
        var url = key.hasPrefix("rtmp://") || key.hasPrefix("rtmps://") ? key : "rtmps://live.twitch.tv:443/app/\(key)"
        if test && !key.hasPrefix("rtmp") { url += "?bandwidthtest=true" }
        let t = TwitchCast(url: url, quality: TwitchCast.qualities[quality] ?? TwitchCast.qualities["720p"]!, picture: picture, hub: castHub)
        t.changed = { [weak self] in self?.emitCastState() }
        var i = cast.info; i.nowPlaying = cast.showPlaying ? (currentTrackName() ?? "") : ""; t.info = i
        cast.twitch = t
        let win: NSWindow? = picture == .app ? window : picture == .video ? video.outputWindow : nil
        t.start(window: win)
        djLog("twitch: on (%@, %@%@)", picture.rawValue, quality, test ? ", bandwidth test" : "")
    }

    func stopTwitch() {
        guard let t = cast.twitch else { return }
        t.stop(); cast.twitch = nil
    }

    // MARK: recording

    func startRecording() {
        guard cast.recorder == nil else { return }
        do { let r = try CastRecorder(); cast.recorder = r; castHub.add(r); djLog("broadcast: recording to %@", r.url.path) }
        catch { djLog("broadcast: recording failed %@", "\(error)") }
    }

    func stopRecording() {
        guard let r = cast.recorder else { return }
        castHub.remove(r); castHub.queue.async { r.close() }
        cast.recorder = nil
    }

    // MARK: internet radio

    /// The station last used (UserDefaults); Stuy Radio's until you change it.
    var radioServer: RadioCast.Server {
        ud.data(forKey: "castRadio").flatMap { try? JSONDecoder().decode(RadioCast.Server.self, from: $0) } ?? .stuyRadio
    }

    /// `test`: a server and password to use instead of the saved ones (selftests; nothing is stored).
    func startRadio(_ test: (RadioCast.Server, String)? = nil) {
        guard cast.radio == nil else { return }
        let s = test?.0 ?? radioServer
        guard !s.host.isEmpty, let pw = test?.1 ?? keychain(account: "radioPassword") else {
            cast.radioError = "Fill in the station's address and save its password first"; emitCastState(); return
        }
        let r = RadioCast(server: s, password: pw, queue: castHub.queue)
        r.changed = { [weak self, weak r] in
            guard let self, let r, r === self.cast.radio else { return }
            if r.ended { self.cast.radioError = r.error; self.stopRadio(keepError: true) } else { self.emitCastState() }
        }
        cast.radio = r; cast.radioError = nil
        castHub.add(r)
        var i = cast.info; i.nowPlaying = cast.showPlaying ? (currentTrackName() ?? "") : ""
        r.start(i)
        djLog("radio: on (%@:%d%@)", s.host, s.port, s.path)
    }

    func stopRadio(keepError: Bool = false) {
        guard let r = cast.radio else { return }
        castHub.remove(r); r.stop()
        cast.radio = nil
        if !keepError { cast.radioError = nil }
        emitCastState()
    }

    // MARK: secrets (Keychain): the Twitch stream key, the radio station's password

    private func keychainQuery(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: account == "streamKey" ? "local.djaypro.djdeck.twitch" : "local.djaypro.djdeck.radio",
         kSecAttrAccount as String: account]
    }

    func keychain(account: String) -> String? {
        var q = keychainQuery(account); q[kSecReturnData as String] = true; q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        return SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess ? (out as? Data).flatMap { String(data: $0, encoding: .utf8) } : nil
    }

    func keychain(set value: String?, account: String) {
        SecItemDelete(keychainQuery(account) as CFDictionary)
        if let value {
            var q = keychainQuery(account); q[kSecValueData as String] = Data(value.utf8)
            let st = SecItemAdd(q as CFDictionary, nil)
            if st != errSecSuccess { djLog("broadcast: keychain save failed %d", Int(st)) }
        }
    }

    /// The Twitch stream key (read once, then cached).
    func keychainKey() -> String? {
        if let k = cachedTwitchKey { return k.isEmpty ? nil : k }
        let k = keychain(account: "streamKey")
        cachedTwitchKey = k ?? ""
        return k
    }

    func keychain(set key: String?) {
        keychain(set: key, account: "streamKey")
        cachedTwitchKey = key ?? ""
    }

    /// The broadcast button (an icon, the settings button's size), put into every page's top bar beside the mode menu: opens the window; red while live.
    static let castButtonScript = """
    (() => {
      const m = document.querySelector(".modes"); if (!m || document.getElementById("cast-btn")) return;
      const st = document.createElement("style");
      st.textContent = ".modes .castbtn{height:32px;padding:0 8px;line-height:0;border-radius:6px;display:inline-grid;place-items:center;cursor:pointer}"
        + ".modes .castbtn svg{width:18px;height:18px;display:block}"
        + ".modes .castbtn.live{background:#d03b3b;border-color:#d03b3b;color:#fff}";
      document.head.append(st);
      const b = document.createElement("button"); b.type = "button"; b.id = "cast-btn"; b.className = "castbtn";
      b.title = "Broadcast: stream live to friends, Twitch or a radio station"; b.setAttribute("aria-label", "Broadcast");
      b.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">'
        + '<circle cx="12" cy="12" r="2.1" fill="currentColor" stroke="none"/><path d="M8.6 8.6a4.8 4.8 0 0 0 0 6.8M15.4 8.6a4.8 4.8 0 0 1 0 6.8M5.7 5.7a8.9 8.9 0 0 0 0 12.6M18.3 5.7a8.9 8.9 0 0 1 0 12.6"/></svg>';
      b.onclick = () => window.webkit.messageHandlers.engine.postMessage({ cmd: "cast.open" });
      m.insertBefore(b, m.querySelector(".gear") || null);
      window.__castLive = on => { b.classList.toggle("live", on); b.title = on ? "Broadcasting live: open the broadcast window" : "Broadcast: stream live to friends, Twitch or a radio station"; b.setAttribute("aria-label", on ? "Broadcast (live)" : "Broadcast"); };
      window.webkit.messageHandlers.engine.postMessage({ cmd: "cast.status" });
    })();
    """
}
