// VIDEO: video clips on a second screen (the extended desktop) that change at phrase changes. The page (video.html,
// /video) keeps the clip list and turns the output on; the output keeps running through the music modes, and every
// time a deck that's playing (and up on the mixer) crosses one of its song's phrase lines, the picture crossfades to
// another clip from the list (at random), from a random moment in it. A clip that ends before the next change loops.
// Page → app ("engine" handler, cmd "video.*"):
//   video.state                    → event "state" (below)
//   video.add                      a file / folder picker; folders add every video in them (and their folders)
//   video.addPaths {paths}         the same, without the picker (files / folders by path)
//   video.remove {path} / video.clear
//   video.output {on, screen}      on / off; `screen`: a display's name (full screen there) or "" (a window)
//   video.fade {s}                 the crossfade, seconds
//   video.fill {on}                fill the screen (crop) / fit the whole picture (black bars)
//   video.cut                      change now
// Events (window.__videoEvent): "state" {clips: [{path, name, duration, thumb, ok}], screens: [{name}], screen, on,
//   fade, fill, showing, next, cuts, last}; "cut" {showing, at, why, cuts}.
// Kept for next time (UserDefaults): the clips, the screen, crossfade, fill, and whether it was on.
import AppKit
import AVFoundation
import DeckEngine
import QuartzCore
import ScreenCaptureKit
import UniformTypeIdentifiers

/// Keep observer tokens and remove them when their video layer goes away.
final class VideoObservers {
    var tokens: [NSObjectProtocol] = []
    deinit { tokens.forEach { NotificationCenter.default.removeObserver($0) } }
}

/// The picture: two players on top of each other, one on screen, the other waiting at its clip's random moment.
@MainActor
final class VideoOutput: NSObject, NSWindowDelegate {
    /// Phrase changes and song changes heard so far (the random colours' "every phrase" / "every song")
    var phraseCount = 0, songCount = 0, songU: String?
    struct Clip { let path: String; var duration = 0.0; var thumb: String?; var ok = true; var checked = false }
    static let kinds: Set<String> = ["mp4", "m4v", "mov", "qt"]
    private let ud = UserDefaults.standard
    private(set) var clips: [Clip] = []
    var screenName: String { didSet { ud.set(screenName, forKey: "videoScreen") } }
    var fade: Double { didSet { ud.set(fade, forKey: "videoFade") } }
    var fill: Bool { didSet { ud.set(fill, forKey: "videoFill"); layers.forEach { $0.videoGravity = fill ? .resizeAspectFill : .resizeAspect } } }
    private(set) var on = false
    private(set) var cuts = 0
    private(set) var last = ""                       // why the picture last changed
    private(set) var showing: String?, nextUp: String?
    private(set) var lastCut = Date.distantPast
    weak var appWindow: NSWindow?                    // the app's own window (its screen gets a window, not full screen)
    var changed: (() -> Void)?                       // the clip list / settings / output changed (the page shows it)
    var didCut: ((String) -> Void)?
    var willStop: (() -> Void)?                      // the output is about to go off (a recording of it ends first)

    private var window: NSWindow?
    private let stage = NSView()
    private let clipsView = LayerHostView(CALayer())   // the playlist's two players: one layer of the stack (VideoLayers.swift)
    private(set) lazy var stack = VideoLayerStack(stage: stage, clips: clipsView)
    private let players = [AVPlayer(), AVPlayer()]
    private var layers: [AVPlayerLayer] = []
    private var front = 0                            // the player on screen
    private var backReady = false, cutWhenReady = false, fading = false
    private var prepSeq = 0
    private var bag: [String] = []                   // the clips not shown yet this round (each before any again)
    private let observers = VideoObservers()

    override init() {
        clips = (ud.stringArray(forKey: "videoClips") ?? []).map { Clip(path: $0) }
        screenName = ud.string(forKey: "videoScreen") ?? ""
        fade = ud.object(forKey: "videoFade") as? Double ?? 0.6
        fill = ud.object(forKey: "videoFill") as? Bool ?? true
        super.init()
        stage.wantsLayer = true
        stage.layer = CALayer()
        stage.layer!.backgroundColor = NSColor.black.cgColor
        for p in players {
            p.isMuted = true
            p.actionAtItemEnd = .none
            p.preventsDisplaySleepDuringVideoPlayback = true
            let l = AVPlayerLayer(player: p)
            l.videoGravity = fill ? .resizeAspectFill : .resizeAspect
            l.backgroundColor = NSColor.clear.cgColor
            l.opacity = 0
            l.frame = clipsView.bounds
            l.autoresizingMask = [.layerWidthSizable, .layerHeightSizable]
            clipsView.layer!.addSublayer(l)
            layers.append(l)
        }
        // a clip that ends before the next change: from its start again
        for p in players {
            observers.tokens.append(NotificationCenter.default.addObserver(forName: AVPlayerItem.didPlayToEndTimeNotification, object: nil, queue: .main) { n in
                guard let item = n.object as? AVPlayerItem, p.currentItem === item else { return }
                p.seek(to: .zero) { _ in }
            })
        }
        observers.tokens.append(NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                if self.on { self.place() }
                self.changed?()
            }
        })
        checkClips()
        if ud.bool(forKey: "videoOn") { DispatchQueue.main.async { self.start() } }
    }

    // MARK: the clip list

    private func saveClips() { ud.set(clips.map(\.path), forKey: "videoClips") }

    /// Files and folders (every video in them, and in their folders); returns how many came in and how many were skipped.
    func add(_ urls: [URL]) -> (added: Int, skipped: Int) {
        var have = Set(clips.map(\.path)), added = 0, skipped = 0
        func one(_ u: URL) {
            guard VideoOutput.kinds.contains(u.pathExtension.lowercased()) else { skipped += 1; return }
            guard !have.contains(u.path) else { return }
            have.insert(u.path); clips.append(Clip(path: u.path)); added += 1
        }
        for u in urls {
            var dir: ObjCBool = false
            guard FileManager.default.fileExists(atPath: u.path, isDirectory: &dir) else { continue }
            if dir.boolValue {
                let e = FileManager.default.enumerator(at: u, includingPropertiesForKeys: [.isRegularFileKey], options: [.skipsHiddenFiles, .skipsPackageDescendants])
                var found: [URL] = []
                while let f = e?.nextObject() as? URL { if (try? f.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true { found.append(f) } }
                for f in found.sorted(by: { $0.path.localizedStandardCompare($1.path) == .orderedAscending }) {
                    if VideoOutput.kinds.contains(f.pathExtension.lowercased()) { one(f) }
                    else if UTType(filenameExtension: f.pathExtension)?.conforms(to: .movie) == true { skipped += 1 }
                }
            } else { one(u) }
        }
        saveClips(); bag = []; checkClips(); changed?()
        if on && !backReady { prepareBack() }
        return (added, skipped)
    }

    func remove(_ path: String) {
        clips.removeAll { $0.path == path }; bag.removeAll { $0 == path }
        saveClips()
        if nextUp == path { prepareBack() }   // the one waiting was this: another waits instead
        changed?()
    }

    func clear() {
        clips = []; bag = []; saveClips()
        if on { stop() }
        changed?()
    }

    var playable: [String] { clips.filter { $0.ok && FileManager.default.fileExists(atPath: $0.path) }.map(\.path) }

    /// Each clip's length, whether it plays, and a small picture of it (once per clip; the page shows them as they come).
    private func checkClips() {
        for c in clips where !c.checked {
            let path = c.path
            Task { @MainActor in
                let asset = AVURLAsset(url: URL(fileURLWithPath: path))
                var clip = Clip(path: path, checked: true)
                do {
                    let (dur, ok) = try await asset.load(.duration, .isPlayable)
                    let tracks = try await asset.loadTracks(withMediaType: .video)
                    clip.duration = dur.seconds.isFinite ? dur.seconds : 0
                    clip.ok = ok && !tracks.isEmpty && clip.duration > 0
                    if clip.ok {
                        let g = AVAssetImageGenerator(asset: asset)
                        g.appliesPreferredTrackTransform = true
                        g.maximumSize = CGSize(width: 240, height: 136)
                        if let (img, _) = try? await g.image(at: CMTime(seconds: min(clip.duration * 0.25, 20), preferredTimescale: 600)) {
                            let rep = NSBitmapImageRep(cgImage: img)
                            if let jpg = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.7]) {
                                clip.thumb = "data:image/jpeg;base64," + jpg.base64EncodedString()
                            }
                        }
                    }
                } catch { clip.ok = false }
                guard let i = self.clips.firstIndex(where: { $0.path == path }) else { return }
                self.clips[i] = clip
                if !clip.ok { self.bag.removeAll { $0 == path } }
                self.changed?()
                if self.on && !self.backReady && clip.ok && self.nextUp == nil { self.prepareBack() }
            }
        }
    }

    // MARK: the output

    /// The screens it can fill: every display but the one this app's window is on (that one gets a window instead).
    func screens(besides main: NSScreen?) -> [NSScreen] { NSScreen.screens.filter { $0 != main } }

    func start() {
        on = true; ud.set(true, forKey: "videoOn")
        place()
        stack.appWindow = appWindow; stack.apply()
        cutWhenReady = true; last = "start"
        if backReady { cut("start", force: true) } else { prepareBack() }
        changed?()
    }

    func stop() {
        willStop?()
        on = false; ud.set(false, forKey: "videoOn")
        prepSeq += 1; backReady = false; cutWhenReady = false; fading = false
        players.forEach { $0.pause(); $0.replaceCurrentItem(with: nil) }
        layers.forEach { $0.opacity = 0 }
        showing = nil; nextUp = nil
        stack.halt()
        if let w = window { w.delegate = nil; w.orderOut(nil); window = nil }
        changed?()
    }

    /// Full screen on the chosen display (by name) if it's there and isn't the app's own; else a window.
    func place() {
        let target = screens(besides: appWindow?.screen).first { $0.localizedName == screenName }
        let w: NSWindow
        if let s = target {
            if let old = window, old.styleMask.contains(.titled) { old.delegate = nil; old.orderOut(nil); window = nil }
            w = window ?? NSWindow(contentRect: s.frame, styleMask: [.borderless], backing: .buffered, defer: false)
            w.level = .statusBar   // over the menu bar of that display
            w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            w.ignoresMouseEvents = true
            w.hasShadow = false
            w.setFrame(s.frame, display: true)
        } else {
            if let old = window, !old.styleMask.contains(.titled) { old.orderOut(nil); window = nil }
            if let old = window { w = old } else {
                w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 640, height: 360), styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
                w.title = "Phrase DJ — VIDEO"
                w.contentAspectRatio = NSSize(width: 16, height: 9)
                w.setFrameAutosaveName("DJDeckVideo")
            }
            w.level = .normal
        }
        w.backgroundColor = .black
        w.isReleasedWhenClosed = false
        w.delegate = self
        if w.contentView !== stage { w.contentView = stage }
        w.orderFront(nil)
        window = w
    }

    func windowWillClose(_ notification: Notification) {   // the preview window closed: the output is off
        if on { window = nil; stop() }
    }

    /// The next clip: each one in the list once, in a random order, before any comes again (never the one on screen,
    /// if there's another).
    private func nextPath() -> String? {
        let ok = playable
        guard !ok.isEmpty else { return nil }
        bag.removeAll { !ok.contains($0) }
        if bag.isEmpty { bag = ok.shuffled() }
        guard ok.count > 1 else { return bag.removeFirst() }
        if let i = bag.firstIndex(where: { $0 != showing }) { return bag.remove(at: i) }
        bag = ok.filter { $0 != showing }.shuffled()   // (only the one on screen was left this round)
        return bag.removeFirst()
    }

    /// The player off screen: the next clip, paused at a random moment in it (so a change shows it at once).
    private func prepareBack() {
        guard !fading else { return }   // (the player off screen is still fading out; it's prepared once it's done)
        backReady = false
        prepSeq += 1
        let seq = prepSeq
        guard on, let path = nextPath() else { nextUp = nil; return }
        nextUp = path
        let p = players[1 - front]
        let asset = AVURLAsset(url: URL(fileURLWithPath: path))
        Task { @MainActor in
            let dur = (try? await asset.load(.duration))?.seconds ?? 0
            guard seq == self.prepSeq else { return }
            let item = AVPlayerItem(asset: asset)
            item.preferredForwardBufferDuration = 2
            p.replaceCurrentItem(with: item)
            // a random moment, leaving a little of the clip after it (a short clip: anywhere; it loops)
            let at = dur > 6 ? Double.random(in: 0 ..< (dur - 3)) : Double.random(in: 0 ..< max(0.01, dur * 0.5))
            let tol = CMTime(seconds: 0.25, preferredTimescale: 600)
            let done = await p.seek(to: CMTime(seconds: at, preferredTimescale: 600), toleranceBefore: tol, toleranceAfter: tol)
            guard seq == self.prepSeq, done || p.currentItem === item else { return }
            // until it can show its first frame (at most a second)
            for _ in 0..<50 where item.status != .readyToPlay || !self.layers[1 - self.front].isReadyForDisplay {
                try? await Task.sleep(nanoseconds: 20_000_000)
                guard seq == self.prepSeq else { return }
            }
            if item.status == .failed {
                djLog("video: %@ won't play (%@)", (path as NSString).lastPathComponent, "\(item.error.map { "\($0)" } ?? "?")")
                if let i = self.clips.firstIndex(where: { $0.path == path }) { self.clips[i].ok = false }
                self.changed?()
                self.prepareBack()
                return
            }
            self.backReady = true
            self.changed?()
            if self.cutWhenReady { self.cut(self.last, force: true) }
        }
    }

    /// Crossfade to the clip waiting off screen. Not while one is fading; within 1.5 s of the last change, not again
    /// (decks in sync reach their phrase lines together). `force` (starting, by hand): if the next clip isn't ready
    /// yet, as soon as it is (a phrase change that finds it not ready is skipped: late, it would be off the phrase).
    func cut(_ why: String, force: Bool = false) {
        guard on else { return }
        guard backReady, !fading else { if force && !fading { cutWhenReady = true; last = why }; return }
        if !force, -lastCut.timeIntervalSinceNow < 1.5 { return }
        cutWhenReady = false
        let b = 1 - front, a = front
        fading = true; backReady = false
        players[b].play()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        layers[b].zPosition = 1; layers[a].zPosition = 0
        layers[b].opacity = 0
        CATransaction.commit()
        let f = CABasicAnimation(keyPath: "opacity")
        f.fromValue = 0; f.toValue = 1; f.duration = max(0.05, fade)
        f.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        CATransaction.begin()
        CATransaction.setCompletionBlock { [weak self] in
            guard let self, self.on else { return }
            CATransaction.begin(); CATransaction.setDisableActions(true)
            self.layers[a].opacity = 0
            CATransaction.commit()
            self.players[a].pause()
            self.fading = false
            self.prepareBack()
        }
        layers[b].add(f, forKey: "fade")
        layers[b].opacity = 1
        CATransaction.commit()
        front = b
        showing = nextUp; nextUp = nil
        cuts += 1; lastCut = Date(); last = why
        djLog("video: %@ → %@", why, ((showing ?? "-") as NSString).lastPathComponent)
        didCut?(why)
        changed?()
    }

    var outputWindow: NSWindow? { on ? window : nil }

    /// Where the clip on screen is, seconds.
    var showingAt: Double { players[front].currentTime().seconds.isFinite ? players[front].currentTime().seconds : 0 }
}

/// Each deck's song's phrase lines (seconds), from the server's analysis (the same lines the pages draw).
@MainActor
final class PhraseWatch {
    var times: [String: [Double]] = [:]
    var names: [String: String] = [:]                  // "Artist – Title" (BROADCAST's now playing)
    var asked: [String: Date] = [:]
    var last: [Int: (uuid: String, t: Double)] = [:]   // each deck's playhead at the last tick (the single player: 10)

    func lines(_ uuid: String) -> [Double]? {
        if let t = times[uuid] { return t }
        if let a = asked[uuid], -a.timeIntervalSinceNow < 30 { return nil }   // asked (or failed lately)
        asked[uuid] = Date()
        Task.detached {
            guard let (data, r) = try? await URLSession.shared.data(from: URL(string: "\(server)/api/autodj/track/\(uuid)")!),
                  (r as? HTTPURLResponse)?.statusCode == 200,
                  let d = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let beats = (d["beats"] as? [NSNumber])?.map(\.doubleValue), !beats.isEmpty else {
                djLog("video: no phrase lines for %@ yet", uuid); return
            }
            let title = d["title"] as? String ?? "", artist = d["artist"] as? String ?? ""
            let name = [artist, title].filter { !$0.isEmpty }.joined(separator: " – ")
            let fd = (d["firstDownBeatIndex"] as? NSNumber)?.intValue ?? 0
            let bpb = max(1, (d["beatsPerBar"] as? NSNumber)?.intValue ?? 4)
            var bars = ((d["phrases"] ?? d["lines"]) as? [NSNumber])?.map(\.intValue) ?? []
            if bars.isEmpty { bars = Array(stride(from: 0, to: (beats.count - fd) / bpb, by: 8)) }   // no phrases: every 8 bars
            let t = bars.compactMap { b -> Double? in let i = fd + b * bpb; return i >= 0 && i < beats.count ? beats[i] : nil }.sorted()
            await MainActor.run {
                self.names[uuid] = name
                self.times[uuid] = t
            }
        }
        return nil
    }
}

extension PhraseWatch {
    /// The song's "Artist – Title" (nil until it's known: asks the server once).
    func name(_ uuid: String) -> String? {
        if let n = names[uuid] { return n }
        _ = lines(uuid)
        return nil
    }
}

extension AppDelegate {
    func handleVideo(_ cmd: String, _ m: [String: Any]) {
        switch cmd {
        case "video.state": emitVideoState()
        case "video.add":
            let p = NSOpenPanel()
            p.canChooseFiles = true; p.canChooseDirectories = true; p.allowsMultipleSelection = true
            p.allowedContentTypes = [.movie, .folder]
            p.prompt = "Add"; p.message = "Videos (MP4, MOV, M4V) or folders of them"
            p.beginSheetModal(for: window) { [weak self] r in
                guard let self, r == .OK else { return }
                let (added, skipped) = self.video.add(p.urls)
                self.emitVideo("added", ["added": added, "skipped": skipped])
            }
        case "video.addPaths":
            let (added, skipped) = video.add(((m["paths"] as? [String]) ?? []).map { URL(fileURLWithPath: $0) })
            emitVideo("added", ["added": added, "skipped": skipped])
        case "video.remove": if let path = m["path"] as? String { video.remove(path) }
        case "video.clear": video.clear()
        case "video.output":
            if let s = m["screen"] as? String { video.screenName = s }
            if let on = m["on"] as? Bool { if on { video.start() } else { video.stop() } }
            else if video.on { video.place(); emitVideoState() }
        case "video.fade": if let s = (m["s"] as? NSNumber)?.doubleValue { video.fade = max(0, min(5, s)); emitVideoState() }
        case "video.fill": if let on = m["on"] as? Bool { video.fill = on; emitVideoState() }
        case "video.cut": video.cut("by hand", force: true)
        case "video.rec":
            if m["on"] as? Bool == true { startVideoRecording() } else { stopVideoRecording(nil) }
        case "video.recReveal":
            let p = m["path"] as? String ?? cast.videoRec?.url.path ?? ""
            if !p.isEmpty, FileManager.default.fileExists(atPath: p) { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p)]) }
            else { try? FileManager.default.createDirectory(at: VideoRecorder.folder, withIntermediateDirectories: true); NSWorkspace.shared.open(VideoRecorder.folder) }
        case "video.snap":   // {path}: the output window as it looks, to a PNG (testing; the app's own Screen Recording permission)
            guard let path = m["path"] as? String, let w = video.outputWindow else { djLog("video.snap: no output window"); return }
            Task { @MainActor in
                do {
                    let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
                    guard let win = content.windows.first(where: { $0.windowID == CGWindowID(w.windowNumber) }) else { djLog("video.snap: window not found"); return }
                    let cfg = SCStreamConfiguration(); cfg.width = Int(w.frame.width * 2); cfg.height = Int(w.frame.height * 2)
                    let img = try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: win), configuration: cfg)
                    let rep = NSBitmapImageRep(cgImage: img)
                    try rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
                    djLog("video.snap: %@", path)
                } catch { djLog("video.snap failed: %@", "\(error)") }
            }
        case "video.layers":   // {layers: [VideoLayerSpec…]}, bottom first (VideoLayers.swift)
            if let a = m["layers"] as? [[String: Any]], let d = try? JSONSerialization.data(withJSONObject: a),
               let specs = try? JSONDecoder().decode([VideoLayerSpec].self, from: d) { video.stack.set(specs); emitVideoState() }
        default: break
        }
    }

    func setUpVideo() {
        video.appWindow = window
        video.stack.failed = { [weak self] m in self?.emitVideo("error", ["message": m]) }
        video.changed = { [weak self] in self?.videoStateSoon() }
        video.willStop = { [weak self] in self?.stopVideoRecording("The VIDEO output went off") }
        video.didCut = { [weak self] why in
            guard let self else { return }
            self.emitVideo("cut", ["showing": self.video.showing ?? "", "why": why, "cuts": self.video.cuts])
        }
    }

    /// (many changes at once — e.g. pictures of a folder of clips coming in — make one "state")
    func videoStateSoon() {
        guard !videoStatePending else { return }
        videoStatePending = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in self?.videoStatePending = false; self?.emitVideoState() }
    }

    func emitVideoState() {
        let v = video
        let appScreen = window.screen
        let clips = v.clips.map { c -> [String: Any] in
            ["path": c.path, "name": (c.path as NSString).lastPathComponent, "duration": c.duration, "thumb": c.thumb ?? "",
             "ok": c.ok && FileManager.default.fileExists(atPath: c.path), "checked": c.checked]
        }
        emitVideo("state", ["clips": clips, "screens": v.screens(besides: appScreen).map { ["name": $0.localizedName] },
                            "screen": v.screenName, "on": v.on, "fade": v.fade, "fill": v.fill, "showing": v.showing ?? "",
                            "next": v.nextUp ?? "", "cuts": v.cuts, "last": v.last,
                            "since": v.lastCut == .distantPast ? -1 : -v.lastCut.timeIntervalSinceNow,
                            "layers": v.stack.specs.map(\.dict), "rec": videoRecState()])
    }

    func emitVideo(_ name: String, _ d: [String: Any]) {
        guard let js = hookScript("__videoEvent", name, d) else { return }
        web.evaluateJavaScript(js)
    }

    // MARK: Record (VideoRecorder.swift)

    func videoRecState(_ extra: [String: Any] = [:]) -> [String: Any] {
        var d: [String: Any] = ["on": cast.videoRec != nil]
        if let r = cast.videoRec { d["path"] = r.url.path; d["seconds"] = r.seconds; d["since"] = r.started.timeIntervalSince1970 * 1000 }
        return d.merging(extra) { $1 }
    }

    func startVideoRecording() {
        guard cast.videoRec == nil else { emitVideo("rec", videoRecState()); return }
        guard let w = video.outputWindow else { emitVideo("rec", videoRecState(["error": "Start the video first: the recording is of the VIDEO output."])); return }
        do {
            let r = try VideoRecorder(hub: castHub, window: w)
            let wid = CGWindowID(w.windowNumber)
            cast.videoRec = r   // (set first: a second click while it starts does nothing)
            r.ended = { [weak self, weak r] why in if let self, let r, self.cast.videoRec === r { self.stopVideoRecording(why) } }
            Task { @MainActor in
                do { try await r.start(windowID: wid); self.emitVideo("rec", self.videoRecState()) }
                catch {
                    if self.cast.videoRec === r { self.cast.videoRec = nil }
                    djLog("video record: couldn't start (%@)", "\(error)")
                    self.emitVideo("rec", self.videoRecState(["error": "The recording couldn't start: \(error.localizedDescription)"]))
                }
            }
        } catch {
            djLog("video record: couldn't start (%@)", "\(error)")
            emitVideo("rec", videoRecState(["error": "The recording couldn't start: \(error.localizedDescription)"]))
        }
    }

    /// `why`: set when it wasn't the button (the page then says so)
    func stopVideoRecording(_ why: String?) {
        guard let r = cast.videoRec else { return }
        cast.videoRec = nil
        emitVideo("rec", videoRecState())   // (off now; "saved" follows when the file is finished)
        r.stop { [weak self] result in
            DispatchQueue.main.async { [weak self] in
                switch result {
                case .success(let (url, secs)): self?.emitVideo("rec", ["on": false, "saved": url.path, "seconds": secs, "note": why ?? ""])
                case .failure(let e): self?.emitVideo("rec", ["on": false, "error": "The recording couldn't be saved: \(e.localizedDescription)" + (FileManager.default.fileExists(atPath: r.url.path) ? " What was written is in \(r.url.lastPathComponent)." : "")])
                }
            }
        }
    }

    /// 60 times a second: a deck that's playing (and heard: up on the mixer) crossing one of its song's phrase lines
    /// changes the picture. A jump (a seek, a loop going round) doesn't.
    func videoTick() {
        guard video.on else { if !phraseWatch.last.isEmpty { phraseWatch.last = [:] }; return }
        var heads: [(key: Int, uuid: String, t: Double)] = []
        if mixerOn, exporter == nil, !mixer.paused.load(ordering: .relaxed) {
            for (i, d) in mixer.decks.enumerated() where d.isPlaying && d.volume > 0.1 {
                let g = d.gains
                guard max(g.vocals, g.drums, g.otherBass) > 0.05, let u = adjUUID[i] else { continue }
                heads.append((i, u, Double(d.position - d.inputLatency) / sampleRate))
            }
        }
        if deck.isPlaying, let u = singleUUID { heads.append((10, u, deck.position)) }
        var seen = Set<Int>()
        for h in heads {
            seen.insert(h.key)
            let prev = phraseWatch.last[h.key]
            phraseWatch.last[h.key] = (h.uuid, h.t)
            guard let lines = phraseWatch.lines(h.uuid), let p = prev, p.uuid == h.uuid, h.t > p.t, h.t - p.t < 0.5 else { continue }
            if let line = lines.first(where: { $0 > p.t && $0 <= h.t }) {
                video.cut(String(format: "phrase change, %@ %@", h.key == 10 ? "PHRASE EDITOR" : "deck \(h.key + 1)", clock(line)))
                video.phraseCount += 1
            }
        }
        for k in phraseWatch.last.keys where !seen.contains(k) { phraseWatch.last[k] = nil }
        if let u = heads.first?.uuid, u != video.songU { video.songU = u; video.songCount += 1 }   // (another song is the first heard)
        // the waveform layer: every deck heard now, 30 times a second
        // colour / gradient layers with random colours: the first deck heard's beat
        let rc = video.stack.randomColors
        if !rc.isEmpty, mixerOn, exporter == nil, let i = mixer.decks.indices.first(where: { mixer.decks[$0].isPlaying && mixer.decks[$0].volume > 0.1 }) {
            let d = mixer.decks[i], b = d.beatAt(frame: Double(d.position - d.inputLatency))
            rc.forEach { $0.tick(beat: b, downbeat: d.downbeat, phrase: video.phraseCount, song: video.songCount) }
        }
        video.stack.skyscapes.forEach { $0.tick(phrase: video.phraseCount, song: video.songCount) }
        let feeds = video.stack.feeds
        if !feeds.isEmpty {
            wavesTick &+= 1
            if wavesTick % 2 == 0 {
                var decks: [[String: Any]] = []
                if mixerOn, exporter == nil {
                    // every loaded deck; "playing": heard (playing, and up on the mixer). The 3D layer shows them all,
                    // stopped ones where they stopped; the waveform, info and spinner layers only the ones playing
                    for (i, d) in mixer.decks.enumerated() {
                        guard let u = adjUUID[i] else { continue }
                        let g = d.gains, heard = d.isPlaying && d.volume > 0.1
                        decks.append(["deck": i, "uuid": u, "t": Double(d.position - d.inputLatency) / sampleRate, "rate": d.isPlaying ? mixer.rate(of: i) : 0.0,
                                      "playing": heard, "level": Double(max(g.vocals, g.drums, g.otherBass) * d.volume),
                                      "g": [Double(g.vocals), Double(g.drums), Double(g.otherBass)],
                                      "pc": video.phraseCount, "sc": video.songCount])
                    }
                }
                if let u = singleUUID { decks.append(["deck": 10, "uuid": u, "t": deck.position, "rate": deck.isPlaying ? 1.0 : 0.0, "playing": deck.isPlaying, "level": 1.0, "pc": video.phraseCount, "sc": video.songCount]) }
                if let json = jsonText(decks) { feeds.forEach { $0.feed(json) } }   // (encoded once for every layer)
                // (songs without saved stems: their live stems' lanes, as they come in, for the stem views)
                if mixerOn, exporter == nil {
                    for (i, d) in mixer.decks.enumerated() { if let u = adjUUID[i], let l = d.live { feeds.forEach { $0.feedLive(u, l) } } }
                }
                if let u = singleUUID, let l = deck.live { feeds.forEach { $0.feedLive(u, l) } }
            }
        }
    }

    private func clock(_ t: Double) -> String { String(format: "at %d:%04.1f", Int(t) / 60, t.truncatingRemainder(dividingBy: 60)) }
}
