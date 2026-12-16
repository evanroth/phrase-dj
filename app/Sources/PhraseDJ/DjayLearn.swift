// Settings ▸ Library ▸ Learn grids from djay: djay Pro 6's beat grids, learned by watching djay. djay 6 keeps its
// analysis in a form other apps can't read, but it draws its grid on screen. Phrase DJ drives djay through a MIDI
// mapping you open in djay once ("Phrase DJ Remote": a virtual MIDI device made here). For each song of the playlist
// selected in djay it loads the song, seeks it while paused (no sound), and captures djay's window. DjayReader reads
// the beat and bar lines; the server (djay_seen.py) works the grid out and keeps it.
//
// Nothing is written into djay's library or folders: the mapping file is saved where you choose, and djay imports it
// when you open it. The mapping can load songs and seek, nothing else: it can't play.
import AppKit
import CoreMIDI
import DjayReader
import ScreenCaptureKit
import Vision
import os

@MainActor final class DjayLearn {
    nonisolated static let device = "Phrase DJ Remote"
    static let mappingUUID = "6F2B3C1E-8A4D-4E57-9C2A-0B7D5E3F1A96"
    nonisolated static let djayBundle = "com.algoriddim.djay"   // (prefix: the Mac App Store's djay Pro is com.algoriddim.djay-iphone-free)
    // the mapping: notes on channel 1 work djay, CC 20 seeks; djay answers on channel 16
    enum Note: UInt8 { case next = 60, previous = 61, load = 62 }
    static let seekCC: UInt8 = 20
    static let madeKey = "djayLearnMapping"   // (UserDefaults: the mapping was saved once, so the device is made at launch)

    struct Heard { var loads = 0; var playing = false; var lastAt: Date? }
    private let heard = OSAllocatedUnfairLock(initialState: Heard())
    private var client = MIDIClientRef(), source = MIDIEndpointRef(), dest = MIDIEndpointRef()
    private unowned let app: AppDelegate
    private var task: Task<Void, Never>?
    private var stopAsked = false
    private(set) var status: [String: Any] = ["state": "idle"]

    init(app: AppDelegate) {
        self.app = app
        if UserDefaults.standard.bool(forKey: Self.madeKey) { _ = makeDevice() }
    }

    // ---- the MIDI device djay sees

    private func makeDevice() -> Bool {
        if source != 0 { return true }
        let heard = heard
        guard MIDIClientCreateWithBlock(Self.device as CFString, &client, { @Sendable _ in }) == noErr,
              MIDISourceCreateWithProtocol(client, Self.device as CFString, ._1_0, &source) == noErr,
              MIDIDestinationCreateWithProtocol(client, Self.device as CFString, ._1_0, &dest, { @Sendable list, _ in
                  for p in list.unsafeSequence() {
                      let count = Int(p.pointee.wordCount)
                      let words = UnsafeRawPointer(p) + MemoryLayout<MIDIEventPacket>.offset(of: \.words)!
                      var i = 0
                      while i < count {
                          let w = words.load(fromByteOffset: 4 * i, as: UInt32.self), type = Int(w >> 28)
                          i += Controllers.umpWords[type]
                          guard type == 2 else { continue }
                          let st = UInt8((w >> 16) & 0xFF), d1 = UInt8((w >> 8) & 0x7F), d2 = UInt8(w & 0x7F)
                          guard st == 0x9F || st == 0x8F else { continue }   // (djay's answers: notes on channel 16)
                          heard.withLock { h in
                              h.lastAt = Date()
                              if d1 <= 1 && st == 0x9F && d2 > 0 { h.loads += 1 }   // (loadingSuccess: the song is in)
                              if d1 == 2 { h.playing = st == 0x9F && d2 > 0 }    // (isPlaying)
                          }
                      }
                  }
              }) == noErr else {
            djLog("djay learn: the MIDI device couldn't be made")
            return false
        }
        djLog("djay learn: \"%@\" is ready for djay", Self.device)
        return true
    }

    private func send(_ status: UInt8, _ d1: UInt8, _ d2: UInt8) {
        var list = MIDIEventList()
        let pk = MIDIEventListInit(&list, ._1_0)
        var w: UInt32 = 0x2000_0000 | UInt32(status) << 16 | UInt32(d1) << 8 | UInt32(d2)
        _ = MIDIEventListAdd(&list, MemoryLayout<MIDIEventList>.size, pk, 0, 1, &w)
        MIDIReceivedEventList(source, &list)
    }

    private func press(_ n: Note) async {
        send(0x90, n.rawValue, 127)
        try? await Task.sleep(for: .milliseconds(60))
        send(0x90, n.rawValue, 0)
    }

    private func seek(_ v: Int) { send(0xB0, Self.seekCC, UInt8(max(0, min(127, v)))) }

    /// Wait for djay's "loaded" after a load asked for (true), or up to `timeout` s (false)
    private func waitLoaded(after loads: Int, timeout: Double = 8) async -> Bool {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end && !stopAsked {
            if heard.withLock({ $0.loads }) > loads { return true }
            try? await Task.sleep(for: .milliseconds(50))
        }
        return false
    }

    // ---- the mapping file

    static func mapping() -> Data {
        func note(_ kp: String, _ n: Note) -> [String: Any] { ["keyPath": kp, "midiChannel": 0, "midiData": Int(n.rawValue), "midiMessageType": 1] }
        func out(_ kp: String, _ d: Int) -> [String: Any] { ["keyPath": kp, "midiChannel": 15, "midiData": d, "midiMessageType": 1] }
        let plist: [String: Any] = [
            "endpointName": device, "uuid": mappingUUID, "version": 1,
            "controls": [note("turntable1.loadNextTrack", .next), note("turntable1.loadPreviousTrack", .previous),
                         note("musicLibrary.load1", .load),
                         ["keyPath": "turntable1.scrubbing", "controlType": "control", "midiChannel": 0, "midiData": Int(seekCC), "midiMessageType": 3]],
            "outputs": [out("turntable1.loadingSuccess", 0), out("turntable1.song.loadingSuccess", 1), out("turntable1.isPlaying", 2)],
        ]
        return (try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)) ?? Data()
    }

    /// Save the mapping where you choose, then open it in djay (djay imports it)
    func saveMapping(in window: NSWindow) {
        let p = NSSavePanel()
        p.nameFieldStringValue = "\(Self.device).djayMidiMapping"
        p.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        p.message = "Save the mapping, then djay opens it: in djay, choose it for \(Self.device) (Settings ▸ MIDI Devices ▸ Configure)."
        p.beginSheetModal(for: window) { [weak self] r in
            guard let self, r == .OK, let url = p.url else { return }
            do { try Self.mapping().write(to: url) } catch {
                self.update(["state": "error", "msg": "Couldn't save the mapping: \(error.localizedDescription)"]); return
            }
            UserDefaults.standard.set(true, forKey: Self.madeKey)
            _ = self.makeDevice()
            let djay = NSWorkspace.shared.runningApplications.first { ($0.bundleIdentifier ?? "").hasPrefix(Self.djayBundle) }?.bundleURL
                ?? ["com.algoriddim.djay-iphone-free", "com.algoriddim.djay-pro-mac"].lazy.compactMap { NSWorkspace.shared.urlForApplication(withBundleIdentifier: $0) }.first
            if let djay {
                NSWorkspace.shared.open([url], withApplicationAt: djay, configuration: NSWorkspace.OpenConfiguration())
                self.update(["state": "idle", "msg": "Opened in djay. In djay: Settings ▸ MIDI Devices ▸ \(Self.device) ▸ Configure, and choose this mapping."])
            } else {
                NSWorkspace.shared.activateFileViewerSelecting([url])
                self.update(["state": "idle", "msg": "Saved. Open it in djay Pro (double-click it), then choose it for \(Self.device) in djay's MIDI settings."])
            }
            djLog("djay learn: mapping saved: %@", url.path)
        }
    }

    // ---- the page

    private func update(_ s: [String: Any]) {
        status = s.merging(["mapping": UserDefaults.standard.bool(forKey: Self.madeKey)]) { a, _ in a }
        app.emitADJ("djayLearn", status)
        if s["state"] as? String != "idle" {   // (the pages' activity indicator shows it: /api/activity)
            let body = status
            Task { _ = await self.post("status", body) }
        }
    }

    func handle(_ cmd: String, _ m: [String: Any]) {
        switch cmd {
        case "djayLearn.mapping": saveMapping(in: app.window)
        case "djayLearn.start":
            guard let pl = m["playlist"] as? String else { return }
            start(playlist: pl, songs: (m["songs"] as? NSNumber)?.intValue ?? 500, again: m["again"] as? Bool == true)
        case "djayLearn.stop": stopAsked = true
        default: update(status)   // (djayLearn.state)
        }
    }

    // ---- a run

    /// again: songs learned before too; yardstick (testing): songs with djay 5's grid too, to score against it
    func start(playlist: String, songs: Int, again: Bool = false, yardstick: Bool = false) {
        guard task == nil else { update(status); return }
        guard makeDevice() else { update(["state": "error", "msg": "The MIDI device couldn't be made."]); return }
        stopAsked = false
        task = Task { [weak self] in
            await self?.run(playlist: playlist, songs: songs, again: again, yardstick: yardstick)
            self?.task = nil
        }
    }

    private var musicPlaying: Bool { app.deck.isPlaying || app.mixer.decks.contains { $0.isPlayingOrCoasting } }

    private func run(playlist: String, songs: Int, again: Bool, yardstick: Bool) async {
        let session = "\(Int(Date().timeIntervalSince1970))"
        var n = [String: Int](), last: [String: Any] = [:], prev: String?, same = 0, sessions = Set<String>()
        var visited = Set<String>(), back = false   // (to the list's end, then back from the start to its top)
        func show(_ state: String, _ msg: String) {
            update(["state": state, "msg": msg, "playlist": playlist, "learned": n["learned", default: 0], "sections": n["sections", default: 0], "skipped": n["skipped", default: 0],
                    "missed": n["missed", default: 0], "step": n["step", default: 0], "songs": songs, "last": last])
        }
        djLog("djay learn: started (playlist %@, %d songs%@)", playlist, songs, again ? ", again" : yardstick ? ", yardstick" : "")
        // (without Screen Recording, captures fail with an error that says nothing useful: ask, and say where it's set)
        if !CGPreflightScreenCaptureAccess() {
            _ = CGRequestScreenCaptureAccess()
            djLog("djay learn: no Screen Recording permission")
            show("error", "Phrase DJ needs Screen Recording to see djay's window: turn it on for Phrase DJ in System Settings ▸ Privacy & Security ▸ Screen & System Audio Recording, quit and reopen Phrase DJ, then start again.")
            return
        }
        show("running", "Loading the song selected in djay…")
        var loads = heard.withLock { $0.loads }
        await press(.load)
        if !(await waitLoaded(after: loads)) && !stopAsked {
            show("error", "djay didn't load a song. Is \(Self.device) chosen in djay (Settings ▸ MIDI Devices), and a song of the playlist selected?")
            return
        }
        var step = 0
        while !stopAsked && visited.count < songs && step < 3 * songs + 6 {   // (songs: as many different songs)
            step += 1; n["step"] = step
            if step > 1 {
                if back { seek(0); try? await Task.sleep(for: .milliseconds(300)) }   // (previous, from a song's start: the song before)
                loads = heard.withLock { $0.loads }
                await press(back ? .previous : .next)
                _ = await waitLoaded(after: loads)
            }
            var waited = 0
            while (musicPlaying || heard.withLock({ $0.playing })) && !stopAsked {   // (not while music plays, here or in djay)
                if waited % 150 == 0 {
                    djLog("djay learn: waiting: music is playing (%@)", musicPlaying ? "here" : "in djay, as djay says")
                }
                waited += 1
                show("paused", "Waiting: music is playing.")
                try? await Task.sleep(for: .seconds(2))
            }
            try? await Task.sleep(for: .milliseconds(700))   // (djay draws the new song)
            guard !stopAsked else { break }
            var first: Look
            do {
                first = try await Self.look(sections: true)
                for _ in 0..<4 where first.shot?.dimmed == true {   // (djay dims its window a moment as a song loads)
                    try? await Task.sleep(for: .milliseconds(500))
                    first = try await Self.look(sections: true)
                }
            } catch {
                show("error", "\(error)"); djLog("djay learn: %@", "\(error)"); return
            }
            if let e = first.error {
                show("error", "djay's waveform isn't in view (\(e)). Show one deck with its scrolling waveform, then start again.")
                return
            }
            guard let id = await post("identify", ["playlist": playlist, "title": first.title, "artist": first.artist, "force": again, "yardstick": yardstick]),
                  let uuid = id["uuid"] as? String else {
                n["missed", default: 0] += 1
                djLog("djay learn: #%d \"%@\" isn't a song of the playlist (as read)", step, first.title)
                continue
            }
            if uuid == prev {   // (djay stays on the last song at the list's end, and on the first at its top)
                same += 1
                if same >= 2 { if back { break }; back = true; same = 0; djLog("djay learn: the list's end; back to its top") }
                continue
            }
            prev = uuid; same = 0
            if !visited.insert(uuid).inserted { continue }   // (seen on the way: done)
            // djay 6's sections, off this first look (not under djay's dimming: section names go by colour)
            var bar: [String: Any]?
            if id["sections"] as? Bool == true, let sb = first.shot?.sections, first.shot?.dimmed == false {
                bar = sb.json.merging(["texts": first.sectionTexts.map { [$0.x, $0.s] }]) { a, _ in a }
            }
            guard id["learn"] as? Bool == true else {
                if let bar, let res = await post("sections", ["uuid": uuid, "bar": bar]) {
                    n["sections", default: 0] += 1
                    djLog("djay learn: %@: %@", res["title"] as? String ?? uuid, res["about"] as? String ?? "")
                } else {
                    n["skipped", default: 0] += 1
                }
                continue
            }
            show("running", "Learning \(id["title"] as? String ?? first.title)…")
            guard var r = await learnSong(uuid: uuid, session: session, bpm: first.bpm) else {
                if stopAsked { break }
                n["missed", default: 0] += 1; djLog("djay learn: #%d couldn't be read (djay's clock or waveform)", step); continue
            }
            if let s = r["session"] as? String { sessions.insert(s) }
            if let bar { r["sectionBar"] = bar }
            if let res = await post("song", r) {
                n["learned", default: 0] += 1
                last = ["title": res["title"] ?? "", "about": res["about"] ?? ""]
                djLog("djay learn: %@: %@", res["title"] as? String ?? uuid, res["about"] as? String ?? "")
            }
        }
        for s in sessions { _ = await post("finish", ["session": s]) }   // (each window size its own zoom)
        let msg = stopAsked ? "Stopped." : "Done."
        show(stopAsked ? "stopped" : "done", msg + " \(n["learned", default: 0]) learned"
             + (n["sections", default: 0] > 0 ? ", \(n["sections", default: 0]) more with djay's sections only (djay 5's grid)" : "")
             + ", \(n["skipped", default: 0]) skipped (learned before)"
             + (n["missed", default: 0] > 0 ? ", \(n["missed", default: 0]) not recognised" : "") + ".")
        djLog("djay learn: %@ %d learned, %d sections only, %d skipped, %d not recognised", msg, n["learned", default: 0],
              n["sections", default: 0], n["skipped", default: 0], n["missed", default: 0])
    }

    /// One song: seek 0 and 1 (their views overlap: djay's zoom), then shots tiling the song
    private func learnSong(uuid: String, session: String, bpm: Double?) async -> [String: Any]? {
        var shots: [[String: Any]] = [], clock0: Double?, w = 0
        // a shot that can't be read is tried again, seeking afresh and waiting longer: a lost shot leaves a hole in the
        // song that its grid can only guess across (it put beats half a beat off for tens of seconds)
        func shoot(_ v: Int) async -> Look? {
            var why = ""
            for attempt in 0..<3 {
                if stopAsked { return nil }
                if attempt > 0 { seek(v == 0 ? 1 : 0); try? await Task.sleep(for: .milliseconds(300)) }
                seek(v)
                try? await Task.sleep(for: .milliseconds(900 + 600 * attempt))
                do {
                    let l = try await Self.look()
                    if let s = l.shot, l.error == nil {
                        w = s.width
                        shots.append(["v": v, "clock": l.clock ?? NSNull(), "playhead": s.playhead, "width": s.width,
                                      "songStart": s.songStart ?? NSNull(), "songEnd": s.songEnd ?? NSNull(), "lines": s.songLines])
                        return l
                    }
                    why = l.error ?? "no waveform"
                } catch { why = "\(error)" }
            }
            djLog("djay learn: seek %d of the song couldn't be read: %@", v, why)
            return nil
        }
        guard let a = await shoot(0), let b = await shoot(1), let D = a.clock, D > 1 else { return nil }
        clock0 = D
        // djay's zoom from the song's start edge moving (D/127 s); else ~6 ms per pixel at 2x
        let dx = (a.shot?.songStart ?? 0) - (b.shot?.songStart ?? 0)
        let zoom = dx > 20 ? D / 127 / dx : 0.006
        let span = Double(w) * zoom, step = 0.85 * span
        var v = Set<Int>()
        var t = step
        while t < D + step { v.insert(min(126, Int((127 * t / D).rounded()))); t += step }
        for x in v.sorted() where x > 1 {
            if stopAsked { return nil }
            _ = await shoot(x)
        }
        return ["uuid": uuid, "session": "\(session)-\(w)", "djayBPM": bpm ?? NSNull(), "clock0": clock0 ?? D, "shots": shots]
    }

    private func post(_ what: String, _ body: [String: Any]) async -> [String: Any]? {
        var req = URLRequest(url: URL(string: "\(server)/api/djay-learn/\(what)")!)
        req.httpMethod = "POST"; req.timeoutInterval = 20
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        guard let (data, resp) = try? await URLSession.shared.data(for: req) else { return nil }
        let j = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        if (resp as? HTTPURLResponse)?.statusCode != 200 { djLog("djay learn: %@: %@", what, j?["error"] as? String ?? "failed"); return nil }
        return j
    }

    // ---- looking at djay (off the main thread)

    struct Look: Sendable {
        var shot: DjayShot?, error: String?, title = "", artist = "", clock: Double?, bpm: Double?
        var sectionTexts: [(x: Double, s: String)] = []   // (the section bar's labels: x of their centre, in pixels)
    }

    enum LookError: Error, CustomStringConvertible {
        case noWindow, capture(String)
        var description: String {
            switch self {
            case .noWindow: return "djay Pro's window isn't open (or Phrase DJ can't see it: System Settings ▸ Privacy & Security ▸ Screen Recording)."
            case .capture(let s): return "djay's window couldn't be captured: \(s)"
            }
        }
    }

    /// djay's window, captured at 2x, read (DjayReader) and its header read (title, artist, clock, BPM); sections: the
    /// section bar's labels too
    nonisolated static func look(sections: Bool = false) async throws -> Look {
        let content: SCShareableContent
        do { content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false) } catch { throw LookError.capture("\(error)") }
        guard let win = content.windows.filter({ ($0.owningApplication?.bundleIdentifier ?? "").hasPrefix(djayBundle) && $0.windowLayer == 0 && $0.frame.width > 400 })
            .max(by: { $0.frame.width * $0.frame.height < $1.frame.width * $1.frame.height }) else { throw LookError.noWindow }
        let cfg = SCStreamConfiguration()
        cfg.width = Int(win.frame.width * 2); cfg.height = Int(win.frame.height * 2)
        cfg.showsCursor = false; cfg.ignoreShadowsSingleWindow = true
        var img: CGImage?
        for attempt in 0..<4 {   // (a capture can fail while a popup is up)
            do { img = try await capture(SCContentFilter(desktopIndependentWindow: win), cfg, timeout: 10); break }
            catch { djLog("djay learn: capture: %@", "\(error)"); if attempt == 3 { throw LookError.capture("\(error)") }; try? await Task.sleep(for: .seconds(1)) }
        }
        guard let img, let px = DjayPixels(img) else { throw LookError.capture("no image") }
        var l = Look()
        do { l.shot = try DjayReader.read(px) } catch { l.error = "\(error)" }
        if sections, let bar = l.shot?.sections {
            l.sectionTexts = text(img, in: CGRect(x: 0, y: bar.rows.0, width: img.width, height: bar.rows.1 - bar.rows.0), scale: 3)
                .map { ($0.x + $0.w / 2, $0.s) }
        }
        let texts = text(img, rows: min(img.height, 720))
        let names = texts.filter { $0.x > 100 && $0.x < 160 && $0.y < 190 }.sorted { $0.y < $1.y }
        l.title = names.first?.s ?? ""; l.artist = names.dropFirst().first?.s ?? ""
        // djay's clock counts down: -m:ss.cc (Vision reads some dots as commas)
        let clock = try? Regex(#"-(\d+)[:.](\d\d)[.,](\d\d)"#), bpm = try? Regex(#"(\d{2,3}(?:\.\d)?) BPM"#)
        for t in texts where t.y < 200 {
            if let clock, let m = try? clock.firstMatch(in: t.s), let a = m[1].substring, let b = m[2].substring, let c = m[3].substring {
                l.clock = Double((Int(a) ?? 0) * 60 + (Int(b) ?? 0)) + Double(Int(c) ?? 0) / 100; break
            }
        }
        l.bpm = texts.lazy.compactMap { t -> Double? in
            guard let bpm, let m = try? bpm.wholeMatch(in: t.s.trimmingCharacters(in: .whitespaces)), let v = m[1].substring else { return nil }
            return Double(v)
        }.first
        return l
    }

    /// One capture, or an error after timeout seconds (ScreenCaptureKit has been seen never to answer, which stalled a run)
    nonisolated static func capture(_ filter: SCContentFilter, _ cfg: SCStreamConfiguration, timeout: Double) async throws -> CGImage {
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<CGImage, Error>) in
            let done = OSAllocatedUnfairLock(initialState: false)
            let finish: @Sendable (Result<CGImage, Error>) -> Void = { r in
                if done.withLock({ was in defer { was = true }; return !was }) { c.resume(with: r) }
            }
            SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg) { img, err in
                finish(img.map { .success($0) } ?? .failure(err ?? LookError.capture("no image")))
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + timeout) { finish(.failure(LookError.capture("no answer in \(Int(timeout)) s"))) }
        }
    }

    /// The text in part of an image enlarged (djay's section labels are small): (x of its box, its width, in the
    /// image's pixels; the text)
    nonisolated static func text(_ img: CGImage, in r: CGRect, scale: Int) -> [(x: Double, w: Double, s: String)] {
        guard let part = img.cropping(to: r) else { return [] }
        let w = part.width * scale, h = part.height * scale
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return [] }
        ctx.interpolationQuality = .high
        ctx.draw(part, in: CGRect(x: 0, y: 0, width: w, height: h))
        guard let big = ctx.makeImage() else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate; req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: big).perform([req])
        let W = Double(part.width)
        return (req.results ?? []).compactMap { o in
            guard let s = o.topCandidates(1).first?.string else { return nil }
            return (r.minX + o.boundingBox.minX * W, o.boundingBox.width * W, s)
        }
    }

    /// The text in the top rows of an image: (x, y of its box's top left, in pixels; the text)
    nonisolated static func text(_ img: CGImage, rows: Int) -> [(x: Double, y: Double, s: String)] {
        guard let top = img.cropping(to: CGRect(x: 0, y: 0, width: img.width, height: rows)) else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate; req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: top).perform([req])
        let W = Double(top.width), H = Double(top.height)
        return (req.results ?? []).compactMap { o in
            guard let s = o.topCandidates(1).first?.string else { return nil }
            return (o.boundingBox.minX * W, (1 - o.boundingBox.maxY) * H, s)
        }
    }
}
