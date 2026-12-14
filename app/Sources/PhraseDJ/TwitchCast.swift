// BROADCAST (Twitch): the mix plus a picture, live to Twitch (or any RTMP server). The picture is a window captured
// as it is on screen (Phrase DJ's own, or the VIDEO output; ScreenCaptureKit, which needs the Screen Recording
// permission), or a card drawn here (the show's name and what's playing; no permission). It's encoded on the Mac's
// video encoder (H.264, VideoToolbox) and put, with the broadcast's AAC, into an FLV stream that ffmpeg sends on
// (RTMPS) without touching it (-c copy). If the connection drops, it reconnects (a new ffmpeg) every 5 s.
import AppKit
import AVFoundation
import CoreMedia
import DeckEngine
import ScreenCaptureKit
import VideoToolbox
import os

final class TwitchCast: NSObject, CastSink, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    enum Picture: String { case app, video, card }
    struct Quality { let w: Int, h: Int, kbps: Int }
    static let qualities = ["720p": Quality(w: 1280, h: 720, kbps: 3000), "1080p": Quality(w: 1920, h: 1080, kbps: 5500)]

    let url: String, q: Quality
    private var relay: RTMPSRelay?                                   // RTMPS: ffmpeg → this (plain, on 127.0.0.1) → TLS → the server
    private var sendURL = ""                                         // where ffmpeg sends
    @MainActor private(set) var picture: Picture
    private let hub: CastHub
    private let wq = DispatchQueue(label: "phrasedj.twitch")          // ffmpeg lifecycle and FLV writing
    private let capQ = DispatchQueue(label: "phrasedj.twitch.capture")
    private var vt: VTCompressionSession?
    private var proc: Process?, pipe: Pipe?
    private var startHub = 0.0                                       // hub time the stream's timestamps start at
    private var sentAVC = false, needKey = true, wantKey = true
    private var avcC: Data?
    private var lastVTS = -1, lastATS = -1
    private var pending = 0                                          // bytes queued for ffmpeg, not written yet
    private var lastFrame: CVPixelBuffer?, lastEncodeAt = -1.0
    @MainActor private var repeatTimer: DispatchSourceTimer?
    @MainActor private var stream: SCStream?
    private let stopped = OSAllocatedUnfairLock(initialState: false)
    private var stopping: Bool { stopped.withLock { $0 } }
    @MainActor private(set) var status = "Connecting…", error: String?, warning: String?
    let startedAt = Date()
    struct Stats {
        var dropped = 0, reconnects = 0, kbps = 0
        var captured = 0, encoded = 0, errors = 0
    }
    private let counters = OSAllocatedUnfairLock(initialState: Stats())
    var stats: Stats { counters.withLock { $0 } }
    private var bytesOut = 0, vOut = 0, vSkip = 0, lastVLog = Date()
    private var connectedAt: Date?
    private var rate: [(Date, Int)] = []
    private var errText = ""
    @MainActor var info = ShowInfo() { didSet { if repeatTimer != nil, picture == .card { startCard() } } }
    @MainActor var changed: (() -> Void)?

    @MainActor init(url: String, quality: Quality, picture: Picture, hub: CastHub) {
        self.url = url; q = quality; self.picture = picture; self.hub = hub
    }

    /// kbps sent over the last ~5 s (worked out on wq; read from anywhere).
    private func updateRate() {
        let now = Date()
        rate.removeAll { now.timeIntervalSince($0.0) > 5 }
        let bytes = rate.reduce(0) { $0 + $1.1 }
        let seconds = max(1, now.timeIntervalSince(rate.first?.0 ?? now))
        let kbps = Int(Double(bytes) * 8 / 1000 / seconds)
        counters.withLock { $0.kbps = kbps }
    }

    // MARK: start / stop

    @MainActor func start(windowID: CGWindowID?) {
        hub.add(self)
        // Wait for the hub clock in queue order, without blocking the UI on it or the TLS relay.
        hub.queue.async {
            let start = self.hub.now
            self.wq.async {
                guard !self.stopping else { return }
                self.startHub = start
                self.launch()
                DispatchQueue.main.async { self.startPicture(windowID) }
            }
        }
    }

    @MainActor private func startPicture(_ windowID: CGWindowID?) {
        guard !stopping else { return }
        capQ.async { self.setUpEncoder() }
        if picture == .card { startCard() }
        else if let windowID { Task { await self.startCapture(windowID) } }
        else { warning = "That window isn't open: showing the card instead"; picture = .card; startCard() }
        let t = DispatchSource.makeTimerSource(queue: capQ)    // a still picture still needs frames: repeat the last
        t.schedule(deadline: .now() + 0.1, repeating: 1.0 / 15)
        t.setEventHandler { [weak self] in
            guard let self, let f = self.lastFrame else { return }
            let now = self.hub.now
            if now - self.lastEncodeAt > 0.06 { self.encode(f, at: now) }
        }
        t.resume(); repeatTimer = t
    }

    @MainActor func stop() {
        stopped.withLock { $0 = true }
        hub.remove(self)
        repeatTimer?.cancel(); repeatTimer = nil
        if let s = stream { stream = nil; Task { try? await s.stopCapture() } }
        capQ.async { if let vt = self.vt { VTCompressionSessionCompleteFrames(vt, untilPresentationTimeStamp: .invalid); VTCompressionSessionInvalidate(vt) }; self.vt = nil }
        wq.async {
            try? self.pipe?.fileHandleForWriting.close()
            let p = self.proc, r = self.relay
            DispatchQueue.global().asyncAfter(deadline: .now() + 3) { if p?.isRunning == true { p?.terminate() } }
            DispatchQueue.global().asyncAfter(deadline: .now() + 4) { r?.stop() }   // after ffmpeg has closed
            let stats = self.stats
            djLog("twitch: stopped (%d s, %d KB, %d reconnects, %d dropped)", Int(-self.startedAt.timeIntervalSinceNow), self.bytesOut / 1024, stats.reconnects, stats.dropped)
        }
    }

    // MARK: ffmpeg (the RTMP connection)

    private func launch() {
        let ffmpeg = SessionRecorder.findFFmpeg()
        guard let ffmpeg else { fail("ffmpeg isn't installed (it sends the stream)"); return }
        if sendURL.isEmpty {
            sendURL = url
            if url.hasPrefix("rtmps://"), let u = URLComponents(string: url), let host = u.host {
                let r = RTMPSRelay(host: host, port: UInt16(u.port ?? 443))
                do {
                    let lp = try r.start()
                    relay = r
                    sendURL = "rtmp://127.0.0.1:\(lp)" + u.percentEncodedPath + (u.percentEncodedQuery.map { "?\($0)" } ?? "")
                } catch { fail("the secure connection couldn't start (\(error.localizedDescription))"); return }
            }
        }
        guard !stopping else { return }
        let p = Process(), inp = Pipe(), err = Pipe()
        p.executableURL = URL(fileURLWithPath: ffmpeg)
        p.arguments = ["-hide_banner", "-loglevel", "info", "-fflags", "nobuffer", "-probesize", "65536", "-analyzeduration", "1500000",
                       "-f", "flv", "-i", "pipe:0", "-c", "copy", "-f", "flv", "-flvflags", "no_duration_filesize", sendURL]
        p.standardInput = inp; p.standardOutput = FileHandle.nullDevice; p.standardError = err
        errText = ""
        err.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty, let s = String(data: d, encoding: .utf8) else { return }
            self?.wq.async { [weak self] in
                guard let self else { return }
                self.errText = String((self.errText + s).suffix(4000))
            }
        }
        p.terminationHandler = { [weak self] pr in
            err.fileHandleForReading.readabilityHandler = nil
            self?.wq.async { [weak self] in self?.ended(pr.terminationStatus) }
        }
        do { try p.run() } catch { fail("couldn't start ffmpeg: \(error.localizedDescription)"); return }
        proc = p; pipe = inp
        // a new FLV stream: header, then the decoder setups again, then video from a keyframe
        sentAVC = false; needKey = true; lastVTS = -1; lastATS = -1
        capQ.async { self.wantKey = true }
        write(Data([0x46, 0x4C, 0x56, 0x01, 0x05, 0, 0, 0, 9, 0, 0, 0, 0]), force: true)
        write(tag(8, 0, Data([0xAF, 0x00, 0x12, 0x10])), force: true)   // AAC-LC, 44.1 kHz, stereo
        connectedAt = nil
        set(stats.reconnects > 0 ? "Reconnecting…" : "Connecting…", nil)
        djLog("twitch: ffmpeg started (%@)", redacted)
        wq.asyncAfter(deadline: .now() + 4) { [weak self] in
            guard let self, self.proc === p, p.isRunning, !self.stopping else { return }
            self.connectedAt = Date()
            self.set("Live", nil)
        }
    }

    /// The URL with the stream key hidden (for the log).
    private var redacted: String { url.replacingOccurrences(of: #"/[^/]+$"#, with: "/••••", options: .regularExpression) + (relay != nil ? " (TLS by Phrase DJ)" : "") }

    private func ended(_ code: Int32) {
        proc = nil; pipe = nil
        guard !stopping else { return }
        let lines = errText.replacingOccurrences(of: sendURL, with: redacted).replacingOccurrences(of: url, with: redacted).split(separator: "\n").map(String.init)
        let why = lines.last ?? "exit \(code)"
        // what the server said (RTMP status messages), if anything
        let server = lines.last { $0.contains("Server error") || $0.contains("NetStream") || $0.contains("NetConnection") || $0.lowercased().contains("auth") }
        djLog("twitch: connection ended (%@)%@ · ffmpeg said: %@", why, server.map { " · server: \($0)" } ?? "",
              lines.suffix(8).joined(separator: " | "))
        let msg: String
        if let server, server.contains("BadName") || server.lowercased().contains("auth") || server.contains("Publish.Denied") {
            msg = "Twitch refused the stream key (\(server.trimmingCharacters(in: .whitespaces)))"
        } else if let server {
            msg = "Twitch said: \(server.trimmingCharacters(in: .whitespaces))"
        } else if errText.contains("resolve") || errText.contains("Network is unreachable") {
            msg = "Can't reach Twitch: no internet?"
        } else if errText.contains("End of file") && lines.contains(where: { $0.contains("Lsize=") && $0.contains(" 0KiB") }) {
            msg = "Twitch took the connection but nothing went through"
        } else { msg = "Connection lost (\(why))" }
        counters.withLock { $0.reconnects += 1 }
        set("Reconnecting in 5 s…", msg)
        wq.asyncAfter(deadline: .now() + 5) { [weak self] in
            guard let self, !self.stopping else { return }
            self.launch()
        }
    }

    private func fail(_ m: String) { djLog("twitch: %@", m); set("Stopped", m) }

    private func set(_ s: String, _ e: String?) {
        DispatchQueue.main.async { self.status = s; self.error = e; self.changed?() }
    }

    // MARK: FLV

    private func tag(_ type: UInt8, _ ts: Int, _ body: Data) -> Data {
        let n = body.count
        var d = Data([type, UInt8((n >> 16) & 0xFF), UInt8((n >> 8) & 0xFF), UInt8(n & 0xFF),
                      UInt8((ts >> 16) & 0xFF), UInt8((ts >> 8) & 0xFF), UInt8(ts & 0xFF), UInt8((ts >> 24) & 0xFF), 0, 0, 0])
        d.append(body)
        let t = 11 + n
        d.append(contentsOf: [UInt8((t >> 24) & 0xFF), UInt8((t >> 16) & 0xFF), UInt8((t >> 8) & 0xFF), UInt8(t & 0xFF)])
        return d
    }

    /// (on wq) Into ffmpeg. If ffmpeg can't keep up (the connection is too slow), packets are dropped rather than
    /// queued without end (video then waits for its next keyframe).
    private func write(_ d: Data, force: Bool = false) {
        guard let fh = pipe?.fileHandleForWriting else { return }
        if !force && pending > 4_000_000 { counters.withLock { $0.dropped += 1 }; needKey = true; return }
        pending += d.count
        let cnt = d.count
        writer.async { [weak self] in   // (blocking writes, in order, off wq)
            do { try fh.write(contentsOf: d) } catch {}
            self?.wq.async { [weak self] in
                guard let self else { return }
                self.pending -= cnt; self.bytesOut += cnt; self.rate.append((Date(), cnt))
                if self.rate.count % 50 == 0 || self.rate.count > 2000 { self.updateRate() }
            }
        }
    }
    private let writer = DispatchQueue(label: "phrasedj.twitch.write")

    // MARK: audio (hub queue)

    func audio(_ p: AACPacket) {
        wq.async {
            let ts = Int(((p.pts - self.startHub) * 1000).rounded())
            guard ts >= 0, self.pipe != nil, ts >= self.lastATS else { return }
            self.lastATS = ts
            var b = Data([0xAF, 0x01]); b.append(p.data)
            self.write(self.tag(8, ts, b))
        }
    }

    // MARK: video

    private func setUpEncoder() {
        var s: VTCompressionSession?
        let spec = [kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder: true] as CFDictionary
        VTCompressionSessionCreate(allocator: nil, width: Int32(q.w), height: Int32(q.h), codecType: kCMVideoCodecType_H264, encoderSpecification: spec,
                                   imageBufferAttributes: nil, compressedDataAllocator: nil, outputCallback: nil, refcon: nil, compressionSessionOut: &s)
        guard let s else { fail("the video encoder couldn't start"); return }
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_RealTime, value: kCFBooleanTrue)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ProfileLevel, value: kVTProfileLevel_H264_Main_AutoLevel)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AllowFrameReordering, value: kCFBooleanFalse)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AverageBitRate, value: (q.kbps * 1000) as CFNumber)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_DataRateLimits, value: [q.kbps * 1000 * 3 / 2 / 8, 1] as CFArray)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_MaxKeyFrameIntervalDuration, value: 2 as CFNumber)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ExpectedFrameRate, value: 30 as CFNumber)
        VTCompressionSessionPrepareToEncodeFrames(s)
        vt = s
    }

    /// (capQ) One picture at `at` (hub seconds).
    private func encode(_ pb: CVPixelBuffer, at: Double) {
        guard let vt, !stopping, at > lastEncodeAt + 0.001 else { return }   // (the encoder needs times that only go up)
        lastEncodeAt = at
        let key = wantKey
        wantKey = false
        let props = key ? [kVTEncodeFrameOptionKey_ForceKeyFrame: true] as CFDictionary : nil
        VTCompressionSessionEncodeFrame(vt, imageBuffer: pb, presentationTimeStamp: CMTime(seconds: at, preferredTimescale: 1000), duration: .invalid,
                                        frameProperties: props, infoFlagsOut: nil) { [weak self] st, _, sb in
            guard let self else { return }
            guard st == noErr, let sb else {
                let errors = self.counters.withLock { $0.errors += 1; return $0.errors }
                if errors < 4 { djLog("twitch: video encode error %d", Int(st)) }
                return
            }
            self.counters.withLock { $0.encoded += 1 }
            self.encoded(sb)
        }
    }

    private func encoded(_ sb: CMSampleBuffer) {
        let att = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[CFString: Any]]
        let isKey = !((att?.first?[kCMSampleAttachmentKey_NotSync] as? Bool) ?? false)
        var conf: Data?
        if isKey, let fd = CMSampleBufferGetFormatDescription(sb),
           let atoms = CMFormatDescriptionGetExtension(fd, extensionKey: kCMFormatDescriptionExtension_SampleDescriptionExtensionAtoms) as? [String: Any] {
            conf = atoms["avcC"] as? Data
        }
        guard let bb = CMSampleBufferGetDataBuffer(sb) else { return }
        let len = CMBlockBufferGetDataLength(bb)
        var nal = Data(count: len)
        nal.withUnsafeMutableBytes { _ = CMBlockBufferCopyDataBytes(bb, atOffset: 0, dataLength: len, destination: $0.baseAddress!) }
        let pts = CMSampleBufferGetPresentationTimeStamp(sb).seconds
        wq.async { [conf, nal] in
            guard self.pipe != nil else { return }
            if let conf, conf != self.avcC || !self.sentAVC {
                self.avcC = conf; self.sentAVC = true
                var b = Data([0x17, 0, 0, 0, 0]); b.append(conf)
                self.write(self.tag(9, max(0, self.lastVTS), b), force: true)
            }
            if self.needKey { if !isKey || !self.sentAVC { self.capQ.async { self.wantKey = true }; return }; self.needKey = false }
            let ts = Int(((pts - self.startHub) * 1000).rounded())
            guard ts >= 0, ts > self.lastVTS else { self.vSkip += 1; return }
            self.lastVTS = ts
            self.vOut += 1
            if -self.lastVLog.timeIntervalSinceNow > 10 {
                self.lastVLog = Date()
                let stats = self.stats
                djLog("twitch: video %d captured, %d encoded, %d errors, %d sent, %d skipped; last at %.2f s (audio %.2f s)", stats.captured, stats.encoded, stats.errors, self.vOut, self.vSkip, Double(ts) / 1000, Double(self.lastATS) / 1000)
            }
            var b = Data([isKey ? 0x17 : 0x27, 1, 0, 0, 0]); b.append(nal)
            self.write(self.tag(9, ts, b))
        }
    }

    // MARK: the picture: a window (ScreenCaptureKit)

    @MainActor private func startCapture(_ windowID: CGWindowID) async {
        do {
            // (asking for the windows is the real test: the permission check alone can be out of date)
            let content: SCShareableContent
            do { content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false) }
            catch {
                djLog("twitch: no screen capture (%@; permission check says %@)", "\(error)", "\(CGPreflightScreenCaptureAccess())")
                _ = CGRequestScreenCaptureAccess()
                warning = "Phrase DJ can't capture its window: macOS hasn't given it the Screen Recording permission. In System Settings ▸ Privacy & Security ▸ Screen & System Audio Recording, if PhraseDJ or Phrase DJ is listed, select it and remove it (−), then quit and reopen Phrase DJ and allow it when asked. Showing the card for now."
                picture = .card; startCard(); set(status, self.error); return
            }
            guard !stopping else { return }
            guard let w = content.windows.first(where: { $0.windowID == windowID }) else { throw NSError(domain: "cast", code: 1, userInfo: [NSLocalizedDescriptionKey: "window not found"]) }
            let cfg = SCStreamConfiguration()
            cfg.width = q.w; cfg.height = q.h
            cfg.minimumFrameInterval = CMTime(value: 1, timescale: 30)
            cfg.pixelFormat = kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
            cfg.showsCursor = false; cfg.queueDepth = 6
            cfg.scalesToFit = true; cfg.preservesAspectRatio = true
            cfg.backgroundColor = .black
            let s = SCStream(filter: SCContentFilter(desktopIndependentWindow: w), configuration: cfg, delegate: self)
            try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: capQ)
            try await s.startCapture()
            guard !stopping else { try? await s.stopCapture(); return }
            stream = s
            djLog("twitch: capturing window %d (%@)", Int(w.windowID), picture.rawValue)
        } catch {
            djLog("twitch: capture failed %@", "\(error)")
            warning = "Couldn't capture the window (\(error.localizedDescription)): showing the card instead"
            picture = .card; startCard(); set(status, self.error)
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sb.isValid,
              let att = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = att.first?[.status] as? Int, SCFrameStatus(rawValue: raw) == .complete, let pb = sb.imageBuffer else { return }
        // timed by when it arrives, on the hub's clock (the capture's own timestamps aren't on the same clock)
        let at = hub.now
        let first = counters.withLock { $0.captured += 1; return $0.captured == 1 }
        if first { djLog("twitch: first window frame %dx%d (capture time %.3f s, hub %.3f s)", CVPixelBufferGetWidth(pb), CVPixelBufferGetHeight(pb), CMSampleBufferGetPresentationTimeStamp(sb).seconds - hub.t0, at) }
        lastFrame = pb
        if at > lastEncodeAt { encode(pb, at: at) }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        djLog("twitch: capture stopped %@", "\(error)")
        DispatchQueue.main.async {
            guard !self.stopping else { return }
            self.warning = "The window capture stopped (\(error.localizedDescription)): showing the card instead"
            self.picture = .card; self.startCard(); self.changed?()
        }
    }

    // MARK: the picture: a card (the show's name, what's playing)

    @MainActor private func startCard() { capQ.async { [info] in self.drawCard(info) } }

    /// (capQ) Draw and publish the card on the repeat timer's queue. The encoder may still have the last one.
    private func drawCard(_ info: ShowInfo) {
        var cardBuf: CVPixelBuffer?
        let attrs = [kCVPixelBufferIOSurfacePropertiesKey: [:], kCVPixelBufferCGImageCompatibilityKey: true, kCVPixelBufferCGBitmapContextCompatibilityKey: true] as CFDictionary
        CVPixelBufferCreate(nil, q.w, q.h, kCVPixelFormatType_32BGRA, attrs, &cardBuf)
        guard let pb = cardBuf else { return }
        CVPixelBufferLockBaseAddress(pb, [])
        defer { CVPixelBufferUnlockBaseAddress(pb, []) }
        guard let ctx = CGContext(data: CVPixelBufferGetBaseAddress(pb), width: q.w, height: q.h, bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(pb),
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue) else { return }
        let W = CGFloat(q.w), H = CGFloat(q.h), u = H / 720
        let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: [CGColor(red: 0.06, green: 0.07, blue: 0.09, alpha: 1), CGColor(red: 0.13, green: 0.08, blue: 0.14, alpha: 1)] as CFArray, locations: [0, 1])!
        ctx.drawLinearGradient(grad, start: .zero, end: CGPoint(x: W, y: H), options: [])
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
        func text(_ s: String, _ size: CGFloat, _ weight: NSFont.Weight, _ color: NSColor, _ y: CGFloat, mono: Bool = false) {
            let f = mono ? NSFont.monospacedSystemFont(ofSize: size * u, weight: weight) : NSFont.systemFont(ofSize: size * u, weight: weight)
            let p = NSMutableParagraphStyle(); p.lineBreakMode = .byTruncatingTail
            NSAttributedString(string: s, attributes: [.font: f, .foregroundColor: color, .paragraphStyle: p, .kern: mono ? 2 * u : 0])
                .draw(with: NSRect(x: 80 * u, y: y * u, width: W - 160 * u, height: size * 1.4 * u), options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine])
        }
        let red = NSColor(red: 0.9, green: 0.4, blue: 0.4, alpha: 1), dim = NSColor(white: 0.62, alpha: 1)
        text("● LIVE", 22, .semibold, red, 560, mono: true)
        text(info.name.isEmpty ? "Phrase DJ" : info.name, 64, .bold, .white, 470)
        text([info.genre, info.location].filter { !$0.isEmpty }.joined(separator: " · "), 28, .regular, dim, 420)
        if !info.nowPlaying.isEmpty {
            text("NOW PLAYING", 18, .semibold, dim, 250, mono: true)
            text(info.nowPlaying, 38, .medium, .white, 196)
        }
        if !info.website.isEmpty { text(info.website, 22, .regular, dim, 80) }
        NSGraphicsContext.restoreGraphicsState()
        lastFrame = pb
    }
}
