// Phrase DJ (test build): one deck on the native engine, with today's track page in a web view.
// The page sends commands (load, play, pause, seek, quantized jump, stem levels) through the "engine"
// message handler; the app sends back events and the playhead ~60 times a second.
// The Python server (phrasedj_server.py on 127.0.0.1:8777) still provides the page, library, analysis and stems.
import AppKit
import DeckEngine
import WebKit

// Each account on the Mac has its own port, as 127.0.0.1's ports are shared by them all: the first account (uid 501) keeps
// 8777, the next 8778, and so on, so one user's app never finds another's server (or their library).
let userPort = 8777 + (Int(getuid()) - 501 >= 0 ? (Int(getuid()) - 501) % 200 : 0)
let server = ProcessInfo.processInfo.environment["PHRASEDJ_SERVER"] ?? "http://127.0.0.1:\(userPort)"   // (PHRASEDJ_SERVER: a test copy on its own server)
let serverPort = URL(string: server)?.port ?? 8777   // (its port: this account's, or PHRASEDJ_SERVER's)

/// `v` as JSON text for a page's script (a string, an array or a dictionary); nil if it isn't JSON (a NaN, say: the
/// encoder would raise, not throw).
func jsonText(_ v: Any) -> String? {
    guard v is String || JSONSerialization.isValidJSONObject(v),
          let d = try? JSONSerialization.data(withJSONObject: v, options: .fragmentsAllowed) else { return nil }
    return String(decoding: d, as: UTF8.self)
}

/// The script calling a page's event hook with `data` as JSON, if the page has one: `window.<hook>("name", data)`.
func hookScript(_ hook: String, _ name: String, _ data: Any) -> String? {
    jsonText(data).map { "window.\(hook) && window.\(hook)(\"\(name)\", \($0))" }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate {
    var window: NSWindow!
    var web: WKWebView!
    let deck = DeckEngine()
    // the Auto-DJ's and two- / four-deck mode's mixer: four decks (the Auto-DJ and two-deck mode use 0 and 1; see AutoDJ.swift)
    let mixer = Mixer(deckCount: 4)
    // updates (Sparkle): no update window while music plays or an export renders (Updates.swift)
    lazy var updates = Updates { [unowned self] in deck.isPlaying || mixer.decks.contains { $0.isPlayingOrCoasting } || exporter != nil }
    lazy var stemPause = StemPause()   // (stem separation waits while music plays: StemPause.swift)
    var mixerOn = false, adjLoadSeq = [0, 0, 0, 0]
    var controllers: Controllers?   // DJ controllers over MIDI (Controllers.swift)
    var recorder: SessionRecorder?   // TWO / FOUR DECK's record button (SessionRecorder.swift)
    var adjUUID: [String?] = [nil, nil, nil, nil]
    lazy var adjTickAt = Array(repeating: Int.min, count: mixer.decks.count)
    var adjIdleTicks = 0
    var autoGain = true, adjLevel: [(lufs: Double, peak: Double)?] = [nil, nil, nil, nil]   // auto gain: each deck's song loudness
    // measured songs, by uuid (kept between launches: a song's level is measured once, from all of it, which a load
    // no longer waits for; see AutoDJ.swift adj.load)
    var adjLevels: [String: (lufs: Double, peak: Double)] = AppDelegate.savedLevels() {
        didSet { UserDefaults.standard.set(adjLevels.mapValues { [$0.lufs, $0.peak] }, forKey: "songLevels") }
    }
    static func savedLevels() -> [String: (lufs: Double, peak: Double)] {
        ((UserDefaults.standard.dictionary(forKey: "songLevels") as? [String: [Double]]) ?? [:])
            .compactMapValues { $0.count == 2 ? (lufs: $0[0], peak: $0[1]) : nil }
    }
    var singleLevel: (lufs: Double, peak: Double)?
    var adjCancel: [DecodeCancel?] = [nil, nil, nil, nil]   // each deck's load in progress (a newer load cancels it)
    var letGoAligns = [0, 0, 0, 0]   // (the log: each deck's line-ups at a let-go seen, Deck.letGoAligns)
    /// A hot cue / CUE preview on a synced deck (or its master): lined up with the other deck's beat only once the cue's
    /// let go with the deck playing on (dd.cueUp; the value: BAR on). Meanwhile it plays from the cue (Mixer.setPhaseFree)
    var cueAlign: [Int: Bool] = [:]
    var singleCancel: DecodeCancel?                 // the single player's load in progress
    var singleUUID: String?                         // the single player's song
    var handoff: PendingHandoff?                    // music carrying on through a mode switch (Handoff.swift)
    var fadingOut = Set<Int>()                      // mixer decks fading out after their song moved to another
    var exporter: MixExport?   // an Auto-DJ export in progress (Export.swift)
    lazy var cueOutput = CueOutput(ring: mixer.cueRing)   // the headphones in two-deck mode (TwoDeck.swift)
    var cueLogAt = Date.distantPast
    lazy var djayLearn = DjayLearn(app: self)   // djay Pro 6's grids, learned by watching djay (DjayLearn.swift)
    lazy var video = VideoOutput()                  // VIDEO: clips on a second screen, changing at phrase changes (Video.swift)
    let phraseWatch = PhraseWatch()
    var videoStatePending = false
    var wavesTick = 0                                // (the VIDEO waveform layer's feed: every other tick)
    let cast = CastState()                          // BROADCAST (Broadcast.swift, BroadcastUI.swift)
    var scratchClockOffset = Double.infinity         // the page's clock → this one, while scratching (TwoDeck.swift)
    var scratchArrivals: [CFTimeInterval] = []     // when the last scratch's moves arrived (TwoDeck.swift, for the log)
    var timer: Timer?
    var pageWatch: PageWatch?   // (the page answering: Diagnostics.swift)
    var lagAsked = 0.0, lagCached = 0.0   // the single player's output latency, as last asked (emit)
    var beats: [Double] = [], fd = 0
    var lastFired = 0, wasPlaying = false, loadSeq = 0
    let firstTrack: String?

    init(track: String?) { firstTrack = track }

    func applicationDidFinishLaunching(_ note: Notification) {
        Diag.start()   // (the log's header, hang and crash watch: Diagnostics.swift)
        SetLog.shared.start(self)   // (the set's telemetry: SetLog.swift)
        buildMenu()
        setUpLiveStems()
        if UserDefaults.standard.bool(forKey: DjayLearn.madeKey) { _ = djayLearn }   // (djay finds Phrase DJ Remote at launch)
        // the same I/O size as the mixer: two outputs on one device asking for different sizes left this one stalled
        // (running, but never called) once the mixer started
        do { try deck.startOutput(bufferFrames: 256, volume: AppDelegate.outputVolume, deviceUID: mainOutputUID) } catch { djLog("audio output failed: %@", "\(error)") }
        watchOutputDevices { [weak self] in MainActor.assumeIsolated { self?.outputsChanged() } }
        // (--no-controllers: a test copy run beside the app leaves the controller to it)
        controllers = CommandLine.arguments.contains("--no-controllers") ? nil : Controllers(app: self)
        // (--log-main-stalls, a test: the main thread's hold-ups over 60 ms, to set against the page's: Diagnostics.swift)
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "engine")
        cfg.userContentController.addUserScript(WKUserScript(source: "window.__NATIVE_ENGINE = true;", injectionTime: .atDocumentStart, forMainFrameOnly: false))
        // (this launch, for AUTO-MODE: each time the app opens, a new round, every song new again: autodj/choose.py)
        let launch = "\(Int(Date().timeIntervalSince1970))-\(getpid())"
        cfg.userContentController.addUserScript(WKUserScript(source: "window.__LAUNCH = \"\(launch)\";", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        cfg.userContentController.addUserScript(WKUserScript(source: AppDelegate.highlightScript, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        cfg.userContentController.addUserScript(WKUserScript(source: AppDelegate.settingsOverlayScript, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        cfg.userContentController.addUserScript(WKUserScript(source: AppDelegate.castButtonScript, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        cfg.userContentController.addUserScript(WKUserScript(source: AppDelegate.brandScript, injectionTime: .atDocumentEnd, forMainFrameOnly: true))   // (the logo, top bar's left: Brand.swift)
        cfg.userContentController.addUserScript(WKUserScript(source: PageWatch.stallScript, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        cfg.mediaTypesRequiringUserActionForPlayback = []
        web = DragWebView(frame: .zero, configuration: cfg)
        web.isInspectable = true  // Safari ▸ Develop ▸ Phrase DJ, for debugging the page
        if CommandLine.arguments.contains("--always-draw") { alwaysDraw() }
        web.navigationDelegate = self
        web.uiDelegate = self   // (the pages' alert / confirm / prompt: JSDialogs.swift)
        pageWatch = PageWatch(web)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1440, height: 960),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = Diag.devMode ? "Phrase DJ (dev)" : "Phrase DJ"
        window.isReleasedWhenClosed = false   // (closing it quits; if that's cancelled, it opens again)
        window.contentView = web
        // --window <w>x<h> (testing): the window at that size (a small screen's), not kept as the window's place
        if let i = CommandLine.arguments.firstIndex(of: "--window"), i + 1 < CommandLine.arguments.count {
            let wh = CommandLine.arguments[i + 1].split(separator: "x").compactMap { Double($0) }
            if wh.count == 2 { window.setContentSize(NSSize(width: wh[0], height: wh[1])) }
            window.center()
        } else { window.center(); window.setFrameAutosaveName("DJDeckMain") }
        window.makeKeyAndOrderFront(nil)
        setUpVideo()
        setUpCast()
        // --page <path>: open another page of the server (e.g. an Auto-DJ export) instead of the track
        let args = CommandLine.arguments, page = args.firstIndex(of: "--page").flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil }
        // a song id on the command line: SINGLE with it; otherwise /start: the onboarding until it's done (first launch),
        // then TWO DECK (the default mode)
        let start = page ?? firstTrack.map { "/track/\($0)" } ?? "/start"
        loadWhenServerUp(URL(string: "\(server)\(start.hasPrefix("/") ? "" : "/")\(start)")!)   // (starting the server if it isn't running: ServerLaunch.swift)
        // --shot <file.png> [--shot-after <seconds>] (testing): the page as it looks, to a PNG, after that long (6 s)
        if let i = args.firstIndex(of: "--shot"), i + 1 < args.count {
            let path = args[i + 1], after = args.firstIndex(of: "--shot-after").flatMap { $0 + 1 < args.count ? Double(args[$0 + 1]) : nil } ?? 6
            DispatchQueue.main.asyncAfter(deadline: .now() + after) { [weak self] in
                self?.web.takeSnapshot(with: nil) { img, err in
                    guard let img, let tiff = img.tiffRepresentation, let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) else { djLog("shot failed: %@", "\(String(describing: err))"); return }
                    do { try png.write(to: URL(fileURLWithPath: path)); djLog("shot: %@", path) } catch { djLog("shot failed: %@", "\(error)") }
                }
            }
        }
        // --quit-after <seconds> (testing): quits then, as Phrase DJ ▸ Quit does (the outputs fade, no question asked); and
        // if it hasn't gone 5 s later (a quit can wait on a recording, or be held up), it exits. (A timer, not a main-queue
        // block: terminating inside one held the main queue, so the quit's own fade-then-reply block never ran)
        if let i = args.firstIndex(of: "--quit-after"), i + 1 < args.count, let s = Double(args[i + 1]) {
            let t = Timer(timeInterval: s, repeats: false) { _ in MainActor.assumeIsolated { djLog("quit: --quit-after %.0f s", s); AppDelegate.quitAsked = true; NSApp.terminate(nil) } }
            RunLoop.main.add(t, forMode: .common)
            DispatchQueue.global().asyncAfter(deadline: .now() + s + 5) { djLog("quit: --quit-after: still here 5 s on, exiting"); exit(0) }
        }
        // --djay-learn <playlist id> <songs> [again|yardstick|yardstick+again] (testing): Learn grids from djay on that
        // many songs from the one selected in djay, 5 s after launch (the mapping must be open in djay); progress in
        // PhraseDJ.log as "djay learn:" lines. again: songs learned before too; yardstick: songs with djay 5's grid too
        // (to score against it: gridbench/seen_check.py)
        if let i = args.firstIndex(of: "--djay-learn"), i + 2 < args.count, let n = Int(args[i + 2]) {
            let pl = args[i + 1], mode = i + 3 < args.count ? args[i + 3] : ""
            UserDefaults.standard.set(true, forKey: DjayLearn.madeKey)
            DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in self?.djayLearn.start(playlist: pl, songs: n, again: mode.contains("again"), yardstick: mode.contains("yardstick")) }
        }
        let t = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.tick() } }
        RunLoop.main.add(t, forMode: .common)
        timer = t
        NSApp.activate()
        reloadPagesOnChange()   // (a development server with --reload: DevReload.swift)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    // Quitting: with music playing, ask first; then every output fades to silence before its engine stops and the app
    // goes (it ended on a cut, sometimes a glitch)
    private var quitting = false
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting { return .terminateLater }
        if !AppDelegate.quitAsked && (deck.isPlaying || mixer.decks.contains(where: { $0.isPlayingOrCoasting })) {
            let a = NSAlert()
            a.messageText = "Music is playing. Quit Phrase DJ?"
            a.informativeText = "The music stops when Phrase DJ quits."
            a.addButton(withTitle: "Quit"); a.addButton(withTitle: "Cancel")
            if a.runModal() != .alertFirstButtonReturn {
                if !window.isVisible { window.makeKeyAndOrderFront(nil) }   // (the window was closed: back, the music still playing)
                return .terminateCancel
            }
        }
        quitting = true
        QuitFade.begin()
        DispatchQueue.main.asyncAfter(deadline: .now() + QuitFade.seconds + 0.06) { [self] in   // (the fade, and a block or two of silence)
            // (a recording: its MP3 closed properly, the fade in it, before the engines stop)
            stopSessionRecording { [self] in
                cueOutput.stop()
                mixer.engine.stop(); deck.engine.stop()
                NSApp.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }

    func applicationWillTerminate(_ note: Notification) {
        // BROADCAST: close the router's port (it would run out in an hour anyway) and end the Twitch stream cleanly
        if let m = cast.mapping, m.error == nil { PortMapper.remove(m, port: castPort) }
        cast.twitch?.stop()
        if let r = cast.videoRec {   // (a recording of VIDEO is finished: a file left open is missing its end)
            let done = DispatchSemaphore(value: 0)
            cast.videoRec = nil; r.stop { _ in done.signal() }
            _ = done.wait(timeout: .now() + 4)
        }
        stemPause.quitting()
        stopOwnServer()   // (the server the app started goes with it)
        SetLog.shared.finish("quit")
        Diag.quitting()
    }

    // VIDEO's page (video.html): the app serves it from the project folder, beside the server's pages, so it opens
    // without restarting the server (which may be separating stems); it talks to the server as the other pages do
    var videoPageLoading = false
    /// Edit ▸ Select All (⌘A): the page selects every song in the library list when it's showing one; otherwise the usual text select
    @objc func selectAllMenu() {
        web.evaluateJavaScript("window.__libSelectAll ? window.__libSelectAll() : false") { r, _ in
            if (r as? Bool) != true { NSApp.sendAction(#selector(NSText.selectAll(_:)), to: nil, from: nil) }
        }
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        // a file dropped where the page takes none (a song dragged from the library carries its file, for djay): WebKit
        // would open it in place of the page. Pages are never files: the drop does nothing
        if action.targetFrame?.isMainFrame != false, action.request.url?.isFileURL == true {
            djLog("navigation to a file refused (a dropped file?): %@", action.request.url?.lastPathComponent ?? "")
            decisionHandler(.cancel); return
        }
        guard action.targetFrame?.isMainFrame != false, let url = action.request.url, url.path == "/video",
              url.absoluteString.hasPrefix(server) else { decisionHandler(.allow); return }
        if videoPageLoading { videoPageLoading = false; decisionHandler(.allow); return }
        // from a mode's page: VIDEO opens over it instead (the overlay script), so its music plays on
        if let cur = webView.url, cur.absoluteString.hasPrefix(server), ["/twodeck", "/fourdeck", "/autodj", "/mashup", "/single"].contains(cur.path) || cur.path.hasPrefix("/track/") {
            decisionHandler(.cancel)
            webView.evaluateJavaScript("window.__openVideo ? (window.__openVideo(), 1) : 0") { [weak self] r, _ in
                if (r as? Int) != 1, let self { self.videoPageLoading = true; webView.load(URLRequest(url: url)) }   // (no overlay script: as before)
            }
            return
        }
        guard let page = try? String(contentsOf: AppDelegate.serverHome.appendingPathComponent("video.html"), encoding: .utf8) else { decisionHandler(.allow); return }
        decisionHandler(.cancel)
        videoPageLoading = true
        webView.loadHTMLString(pageSkeleton(page), baseURL: url)
    }

    // a new track page: stop the old track
    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        // a mode switch hands its music on (Handoff.swift): that keeps playing; everything else stops
        let h = handoff.flatMap { -$0.at.timeIntervalSinceNow < 5 ? $0 : nil }
        if h == nil { handoff = nil }
        pageWatch?.reset()
        deck.setClicks(beats: nil)   // (Grid mode's click belongs to the page that set it)
        if h?.single == nil { deck.pause() }
        // the mixer stops too (the Auto-DJ or two- / four-deck mode was on the page being left); an export carries on
        if mixerOn {
            mixer.clearMoves()
            if h == nil { mixer.unlock() }
            for (i, d) in mixer.decks.enumerated() where !(h?.keep.contains(i) ?? false) && !fadingOut.contains(i) { d.stop() }
            mixer.decks.forEach { $0.independent.store(false, ordering: .releasing); $0.matchTempo.store(false, ordering: .releasing) }   // (a scratch deck is AUTO-MODE's page's own)
            // the effects and the FX paddles are TWO / FOUR DECK's (it sends them again when it opens): off, so a song
            // carried on into AUTO-MODE or MASHUP doesn't keep an echo nothing there can turn off
            mixer.decks.forEach { $0.effects.forEach { $0.off() } }
            for k in 0..<2 { mixer.setPaddle(k, false) }
            for k in 0..<2 { controllers?.assign(k, deck: nil) }; mixer.indepPair.store(-1, ordering: .releasing)   // (the scratch deck's controller deck back to its own)
            controllers?.s3?.pageLeft()   // (the S3's crossfader off the decks until the next page says which)
        }
        stopCue()   // the headphones are two-deck mode's; the page turns them back on when it opens
    }

    // MARK: page -> engine

    func userContentController(_ uc: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let m = message.body as? [String: Any], let cmd = m["cmd"] as? String else { return }
        SetLog.shared.command(cmd, m)   // (the set's log: every action, SetLog.swift)
        let num = { (k: String) in (m[k] as? NSNumber)?.doubleValue }
        switch cmd {
        case "server.stopOther":   // (the button on the "development server already running" page: ServerLaunch.swift)
            stopOtherServer()
        case "load":
            guard let uuid = m["uuid"] as? String, uuid.range(of: "^[0-9a-f]{32}$", options: .regularExpression) != nil else { return }
            beats = (m["beats"] as? [NSNumber])?.map(\.doubleValue) ?? []
            fd = (m["fd"] as? NSNumber)?.intValue ?? 0
            load(uuid)
        case "play":
            deck.play(); emit("play")
        case "pause":
            let pending = deck.pendingJump
            deck.pause(); emit("pause")
            if pending { emit("jumped", ["exact": false]) }
        case "seek":
            if let t = num("t") { deck.seek(t); emit("seeked") }
        case "qjump":
            guard let t = num("t") else { return }
            let n = (m["n"] as? NSNumber)?.intValue ?? 1
            if let line = deck.quantizedJump(to: t, beats: beats, fd: fd, every: n) { emit("pending", ["at": line, "to": t]) }
            else { emit("seeked") }
        case "loop":
            if m["off"] as? Bool == true { deck.setLoop(start: nil, end: nil) }
            else { deck.setLoop(start: num("start"), end: num("end")) }
        case "autogain":   // {on}: one switch for both pages (the Auto-DJ page sends adj.autogain)
            autoGain = (m["on"] as? Bool) ?? true
            deck.setTrim(singleTrim(singleLevel))
            for d in activeMixer.decks.indices { activeMixer.decks[d].setTrim(trim(adjLevel[d])) }
            emitGain()
        case "gridclick":   // PHRASE EDITOR's Grid mode: {beats, fd, bpb} clicks on that grid; no beats: off
            deck.setClicks(beats: (m["beats"] as? [NSNumber])?.map(\.doubleValue), fd: (m["fd"] as? NSNumber)?.intValue ?? 0,
                           beatsPerBar: (m["bpb"] as? NSNumber)?.intValue ?? 4)
        case "gains":
            if let g = m["gains"] as? [NSNumber], g.count == 4 { deck.setGains(g.map(\.floatValue)) }
        case let c where c.hasPrefix("adj.") || c.hasPrefix("mash."):
            handleAutoDJ(c, m)
        case "app.resync":   // Settings ▸ Resync with djay Pro, while the server is one without /api/resync: the Auto-DJ
            // helper (the server's child) starts over, re-reading every song's analysis on its next use
            DispatchQueue.global(qos: .utility).async {   // (off the main thread: it waits for pkill)
                _ = AppDelegate.run("/usr/bin/pkill", ["-f", "autodj/service.py"])
                djLog("resync: the Auto-DJ helper was restarted")
            }
        case "app.chooseFolder":   // {id, start, prompt}: a folder chosen (the onboarding's / Settings' data folder, djay's
            // library somewhere else); the page gets "chosenFolder" {id, path} (path: null if cancelled)
            let p = NSOpenPanel()
            p.canChooseFiles = (m["files"] as? Bool) == true; p.canChooseDirectories = true; p.canCreateDirectories = true; p.allowsMultipleSelection = false   // (files: djay's library is a package, shown as one)
            p.prompt = (m["prompt"] as? String) ?? "Choose"
            if let start = m["start"] as? String { p.directoryURL = URL(fileURLWithPath: start) }
            let id = m["id"] ?? NSNull()
            p.beginSheetModal(for: window) { [weak self] r in
                self?.emitADJ("chosenFolder", ["id": id, "path": r == .OK ? (p.url?.path ?? NSNull()) : NSNull()])
            }
        case "app.look":   // {look}: the theme and colours on screen (Highlight.swift), for the start-up page (ServerLaunch.swift)
            if let look = m["look"] as? String, look.utf8.count < 4096 { UserDefaults.standard.set(look, forKey: AppDelegate.bootLookKey) }
        case "app.reveal":   // {path}: shown in the Finder (Settings ▸ Library's "Show in Finder")
            if let path = m["path"] as? String, FileManager.default.fileExists(atPath: path) { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }
        case "app.youtubeSignIn":   // Settings ▸ Library ▸ Spotify: YouTube's sign-in, for yt-dlp (YouTubeSignIn.swift)
            YouTubeSignIn.open()
        case "app.youtubeSignOut":
            YouTubeSignIn.signOut()
        case "handoff":   // a mode switch: what's playing carries on (Handoff.swift)
            beginHandoff(m)
        case "saveFile":   // a playlist file for djay (the library's Export): asks where (LibraryDrag.swift)
            saveFile(m)
        case "dragFiles":   // a library row's drag starting: its songs' files go with it
            (web as? DragWebView)?.dragFiles((m["paths"] as? [String]) ?? [])
        case "log":   // a page's script errors (and notes), into the system log: log show --predicate 'process == "PhraseDJ"'
            djLog("page: %@", (m["msg"] as? String) ?? "")
        case let c where c.hasPrefix("dd.") || c.hasPrefix("audio."):
            handleTwoDeck(c, m)
        case let c where c.hasPrefix("video."):
            handleVideo(c, m)
        case let c where c.hasPrefix("cast."):
            handleCast(c, m)
        case let c where c.hasPrefix("djayLearn."):   // Settings ▸ Library ▸ Learn grids from djay (DjayLearn.swift)
            djayLearn.handle(c, m)
        default: break
        }
    }

    /// Decode in the background: the 4 stems from the STEM file when there is one (sample-locked),
    /// otherwise the original file. Paths come from the server's stem status for this track.
    func load(_ uuid: String) {
        if moveToSingle(uuid) { return }   // playing on a mixer deck the last page handed on: it moves here
        singleUUID = uuid
        loadSeq += 1
        let seq = loadSeq
        singleCancel?.cancel()   // the song this one replaces stops decoding
        let cancel = DecodeCancel(); singleCancel = cancel
        deck.pause()
        Task {
            do {
                let (data, _) = try await URLSession.shared.data(from: URL(string: "\(server)/api/stems/\(uuid)")!)
                let st = try JSONSerialization.jsonObject(with: data) as? [String: Any] ?? [:]
                let started = Date()
                var stems: [PCM]? = nil, mix: PCM? = nil
                if st["state"] as? String == "done", let file = st["file"] as? String {
                    let tr = try await decodeTracks(URL(fileURLWithPath: file), only: [1, 2, 3, 4], cancel: cancel)
                    if tr.count == 4 { stems = (1...4).map { tr[$0]! } }
                }
                if stems == nil {   // no STEM file: the song's own, separated as it plays (LiveStemsApp.swift)
                    guard let src = st["source"] as? String else { throw DecodeError.noAudio(URL(fileURLWithPath: "/")) }
                    let whole = try await decodeTracks(URL(fileURLWithPath: src), only: [0], cancel: cancel)[0]
                    mix = whole
                    // (the song copied into live stems' memory, off the main thread: a whole song is ~100 MB)
                    let engine = st["live"] as? String
                    if let whole, let (m, s) = await Task.detached(priority: .userInitiated, operation: { self.liveStems(for: whole, engine: engine) }).value { mix = m; stems = s }
                }
                let measured = mix.map { [$0] } ?? stems!   // (loudness: the mix, or the STEM file's stems)
                let known = await MainActor.run { self.adjLevels[uuid] }
                await MainActor.run {
                    guard seq == self.loadSeq else { return }
                    self.singleLevel = known
                    self.deck.setAudio(mix: mix, stems: stems, trim: self.singleTrim(known))
                    var info: [String: Any] = ["duration": self.deck.duration, "stems": self.deck.hasStems, "loop": true,
                                               "decodeSeconds": -started.timeIntervalSinceNow,
                                               "latencyMs": self.deck.outputLatencySeconds * 1000, "bufferFrames": Int(self.deck.bufferFrames)]
                    if let live = self.deck.live { info["live"] = live.engine }
                    self.emit("loaded", info)
                    if known != nil { self.emitGain() }
                }
                // auto gain: measure the song (a fraction of a second, once per song) while it's ready to play
                if known == nil, let level = await withCheckedContinuation({ c in DispatchQueue.global(qos: .userInitiated).async { c.resume(returning: integratedLoudness(measured)) } }) {
                    await MainActor.run {
                        self.adjLevels[uuid] = level
                        guard seq == self.loadSeq else { return }
                        self.singleLevel = level
                        self.deck.setTrim(self.singleTrim(level))   // glides there, if it's already playing
                        self.emitGain()
                    }
                }
            } catch is CancellationError {   // a newer song replaced it: nothing to say
            } catch {
                await MainActor.run { self.emit("error", ["message": "\(error)"]) }
            }
        }
    }

    // MARK: engine -> page

    func tick() {
        adjTick()
        videoTick()
        checkOutputs()   // (about once a second: an output stalled on a device that's gone, started again)
        let fired = deck.jumpsFired.load(ordering: .relaxed)
        if fired != lastFired {
            lastFired = fired
            emit("jumped", ["exact": deck.lastJumpFrom.load(ordering: .relaxed) == deck.lastJumpLine.load(ordering: .relaxed)])
        }
        if deck.didEnd && wasPlaying { emit("ended") }
        let playing = deck.isPlaying
        stemPause.update(playing: playing || mixer.decks.contains { $0.isPlaying })
        // (a playing deck whose live stems aren't all separated, and haven't failed: the GPU is theirs)
        let needs = { (l: LiveStems?) in l.map { $0.done < 1 && $0.state != "failed" } ?? false }
        stemPause.update(live: (playing && needs(deck.live)) || mixer.decks.contains { $0.isPlaying && needs($0.live) })
        if playing || playing != wasPlaying { emit("tick") }
        wasPlaying = playing
    }

    func emit(_ name: String, _ extra: [String: Any] = [:]) {
        var d = extra
        d["t"] = deck.position; d["playing"] = deck.isPlaying
        // (heard that long after `t`: the page draws the playhead that much later. Asked of CoreAudio once a second, as
        // the mixer's is: each ask is a round trip to the audio system, and a tick comes 60 times a second)
        let now = CACurrentMediaTime()
        if now - lagAsked > 1 || lagAsked == 0 { lagCached = deck.outputLatencySeconds; lagAsked = now }
        d["lag"] = lagCached
        guard let js = hookScript("__engineEvent", name, d) else { return }
        web.evaluateJavaScript(js)
    }

    func buildMenu() {
        let ix = SettingsIndex.load()
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About Phrase DJ", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(updates.menuItem())
        appMenu.addItem(.separator())
        appMenu.addItem(settingsMenuItem())
        appMenu.addItem(.separator())
        let services = NSMenuItem(title: "Services", action: nil, keyEquivalent: ""), servicesMenu = NSMenu(title: "Services")
        services.submenu = servicesMenu; NSApp.servicesMenu = servicesMenu
        appMenu.addItem(services)
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Phrase DJ", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h").keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit Phrase DJ", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")  // so ⌘C / ⌘V / ⌘A work in the page's text fields
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(selectAllMenu), keyEquivalent: "a").target = self   // (the page's song list first: its ⌘A)
        editItem.submenu = edit
        let viewItem = NSMenuItem(); main.addItem(viewItem)
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload Page", action: #selector(reloadPage), keyEquivalent: "r").target = self
        view.addItem(withTitle: "Back", action: #selector(goBack), keyEquivalent: "[").target = self
        view.addItem(withTitle: "Forward", action: #selector(goForward), keyEquivalent: "]").target = self
        view.addItem(.separator())
        view.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f").keyEquivalentModifierMask = [.command, .control]
        viewItem.submenu = view
        main.addItem(goMenuItem(ix))
        main.addItem(windowMenuItem())
        if Diag.devMode { main.addItem(debugMenuItem()) }
        main.addItem(helpMenuItem())
        NSApp.mainMenu = main
        registerSettingsSearch(ix)
    }

    @objc func reloadPage() { web.reload() }
    @objc func goBack() { if web.canGoBack { web.goBack() } }
    @objc func goForward() { if web.canGoForward { web.goForward() } }
}

let track = CommandLine.arguments.dropFirst().first { $0.range(of: "^[0-9a-f]{32}$", options: .regularExpression) != nil }
signal(SIGPIPE, SIG_IGN)   // an export's encoder may exit early: a write error, not a crash
let app = NSApplication.shared
let delegate = AppDelegate(track: track)
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
