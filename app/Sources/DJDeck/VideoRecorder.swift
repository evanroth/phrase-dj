// VIDEO ▸ Record: the VIDEO output saved to a file as it plays, an .mp4 (H.264 picture, AAC sound) in
// ~/Movies/Phrase DJ Video Recordings ("VIDEO 2026-11-12 14.30.08.mp4"; plays in QuickTime, VLC, and imports anywhere).
//   - The picture is the VIDEO output window as it is on screen (ScreenCaptureKit, as Broadcast's "VIDEO output" picture
//     does; it needs the Screen Recording permission), at most 1920 px on its long side, up to 30 frames a second.
//   - The sound is what Broadcast sends: the app's mix as it goes to the speakers (CastHub's AAC packets, written as they
//     are, not encoded twice). With the RANE ONE MK2 mixing the decks in its own hardware, the app's output isn't the mix.
//   - The two share the hub's clock, so picture and sound stay together. The file is written in 10 s pieces, so one that's
//     cut short (a crash, a power cut) still plays up to the last piece.
// Page → app: video.rec {on}, video.recReveal {path}. App → page: "rec" {on, path, since, seconds, saved?, error?}.
import AppKit
import AVFoundation
import CoreMedia
import ScreenCaptureKit

final class VideoRecorder: NSObject, CastSink, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    static var folder: URL { FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Movies/Phrase DJ Video Recordings") }

    let url: URL
    let started = Date()
    private let hub: CastHub
    private let wq = DispatchQueue(label: "djdeck.videorec")           // every write to the file, in order
    private let capQ = DispatchQueue(label: "djdeck.videorec.capture")
    private let writer: AVAssetWriter
    private let vIn: AVAssetWriterInput
    private let aIn: AVAssetWriterInput
    private let adaptor: AVAssetWriterInputPixelBufferAdaptor
    private let size: (w: Int, h: Int)
    private let crop: CGRect
    private var stream: SCStream?
    private var repeatTimer: DispatchSourceTimer?
    private var startHub = 0.0                                          // hub time the file's time 0 is: the first picture
    private var began = false                                           // (wq) the file's session has started
    private var lastFrameAt = 0.0                                       // (capQ) hub time of the last picture given to write
    private var lastV = -1.0, lastA = -1.0                              // last picture / sound time written (they only go up)
    private var lastFrame: CVPixelBuffer?
    private var frames = 0, packets = 0, droppedV = 0, droppedA = 0
    private var finished = false, broken = false
    /// Called once on the main thread if the recording stops by itself (the window closed, the disk filled…): why.
    var ended: ((String) -> Void)?

    var seconds: Double { -started.timeIntervalSinceNow }

    /// `window`: the VIDEO output window (its size sets the picture's).
    init(hub: CastHub, window: NSWindow) throws {
        self.hub = hub
        try FileManager.default.createDirectory(at: Self.folder, withIntermediateDirectories: true)
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd HH.mm.ss"
        url = Self.folder.appendingPathComponent("VIDEO \(f.string(from: Date())).mp4")

        // what's captured: the picture, not the window around it. A full-screen output (a borderless window on another
        // display) is all picture. The preview window has a title bar to leave out, and its rounded corners cut a few points
        // off the sides and the bottom. Points from the window's top left.
        let content = window.contentRect(forFrameRect: window.frame)
        if window.styleMask.contains(.titled) {
            let bar = window.frame.height - content.height, inset = 8.0
            crop = CGRect(x: inset, y: bar, width: content.width - 2 * inset, height: content.height - inset)
        } else { crop = CGRect(x: 0, y: 0, width: window.frame.width, height: window.frame.height) }
        // the picture's size: that, in pixels, at most 1920 on the long side, even numbers
        let scale = window.backingScaleFactor
        var w = Double(crop.width) * Double(scale), h = Double(crop.height) * Double(scale)
        if w < 2 || h < 2 { w = 1280; h = 720 }
        let k = min(1, 1920 / max(w, h))
        size = (max(2, Int((w * k / 2).rounded()) * 2), max(2, Int((h * k / 2).rounded()) * 2))

        writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        writer.movieFragmentInterval = CMTime(seconds: 10, preferredTimescale: 600)
        vIn = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: size.w, AVVideoHeightKey: size.h,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: Int(Double(size.w * size.h) * 30 * 0.1),
                AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
                AVVideoMaxKeyFrameIntervalDurationKey: 2, AVVideoAllowFrameReorderingKey: false,
            ] as [String: Any]])
        vIn.expectsMediaDataInRealTime = true
        adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: vIn, sourcePixelBufferAttributes: nil)
        // the sound goes in as it comes from the hub: AAC-LC, 44.1 kHz, stereo (its config: 12 10)
        var asbd = AudioStreamBasicDescription(mSampleRate: 44100, mFormatID: kAudioFormatMPEG4AAC, mFormatFlags: 0, mBytesPerPacket: 0,
                                               mFramesPerPacket: 1024, mBytesPerFrame: 0, mChannelsPerFrame: 2, mBitsPerChannel: 0, mReserved: 0)
        var fd: CMAudioFormatDescription?
        // Core Audio wants the whole MPEG-4 ES descriptor as the AAC cookie, not the bare 2-byte config (12 10): with only that,
        // the file's "esds" box is malformed and VLC plays it but QuickTime and iPhones don't see a sound track.
        let cookie: [UInt8] = [0x03, 0x19, 0x00, 0x00, 0x00,                                   // ES_Descriptor
                               0x04, 0x11, 0x40, 0x15, 0x00, 0x00, 0x00, 0x00, 0x02, 0xEE, 0x00, 0x00, 0x02, 0xEE, 0x00,   // DecoderConfig: AAC, audio, ~192 kbit/s
                               0x05, 0x02, 0x12, 0x10,                                         // AudioSpecificConfig: AAC-LC, 44.1 kHz, stereo
                               0x06, 0x01, 0x02]                                               // SLConfig
        let st = cookie.withUnsafeBufferPointer {
            CMAudioFormatDescriptionCreate(allocator: nil, asbd: &asbd, layoutSize: 0, layout: nil, magicCookieSize: cookie.count, magicCookie: $0.baseAddress,
                                           extensions: nil, formatDescriptionOut: &fd)
        }
        guard st == noErr, let fd else { throw NSError(domain: "videorec", code: Int(st), userInfo: [NSLocalizedDescriptionKey: "the sound format couldn't be set up"]) }
        aIn = AVAssetWriterInput(mediaType: .audio, outputSettings: nil, sourceFormatHint: fd)
        aIn.expectsMediaDataInRealTime = true
        guard writer.canAdd(vIn), writer.canAdd(aIn) else { throw NSError(domain: "videorec", code: 1, userInfo: [NSLocalizedDescriptionKey: "the file couldn't be set up"]) }
        writer.add(vIn); writer.add(aIn)
        super.init()
    }

    // MARK: start / stop

    /// `windowID`: the VIDEO output window's number (read on the main thread by the caller).
    func start(windowID: CGWindowID) async throws {
        guard writer.startWriting() else { throw writer.error ?? NSError(domain: "videorec", code: 2, userInfo: [NSLocalizedDescriptionKey: "the file couldn't be opened"]) }
        hub.add(self)
        hub.queue.sync {}                    // (the hub's clock is running)
        do {
            // (asking for the windows is the real test: the permission check alone can be out of date)
            let content: SCShareableContent
            do { content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false) }
            catch {
                _ = CGRequestScreenCaptureAccess()
                throw NSError(domain: "videorec", code: 3, userInfo: [NSLocalizedDescriptionKey:
                    "macOS hasn't given Phrase DJ the Screen Recording permission. In System Settings ▸ Privacy & Security ▸ Screen & System Audio Recording, turn it on for Phrase DJ, then open Phrase DJ again."])
            }
            guard let w = content.windows.first(where: { $0.windowID == windowID }) else {
                throw NSError(domain: "videorec", code: 4, userInfo: [NSLocalizedDescriptionKey: "the VIDEO window couldn't be found"])
            }
            let cfg = SCStreamConfiguration()
            cfg.width = size.w; cfg.height = size.h
            cfg.sourceRect = crop
            cfg.minimumFrameInterval = CMTime(value: 1, timescale: 30)
            cfg.pixelFormat = kCVPixelFormatType_32BGRA
            cfg.showsCursor = false; cfg.queueDepth = 6
            cfg.scalesToFit = true; cfg.preservesAspectRatio = true
            cfg.backgroundColor = .black
            let s = SCStream(filter: SCContentFilter(desktopIndependentWindow: w), configuration: cfg, delegate: self)
            try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: capQ)
            try await s.startCapture()
            stream = s
        } catch {
            hub.remove(self)
            wq.sync { self.finished = true }
            writer.cancelWriting()
            try? FileManager.default.removeItem(at: url)
            throw error
        }
        // a picture that doesn't change sends no frames: the last one is repeated, so the file's picture runs as long as its sound
        let t = DispatchSource.makeTimerSource(queue: capQ)
        t.schedule(deadline: .now() + 0.25, repeating: 0.2)
        t.setEventHandler { [weak self] in
            guard let self, let f = self.lastFrame else { return }
            if self.hub.now - self.lastFrameAt > 0.3 { self.write(f, at: self.hub.now) }
        }
        t.resume(); repeatTimer = t
        djLog("video record: %@ (%dx%d)", url.lastPathComponent, size.w, size.h)
    }

    /// Finish the file. `done` gets the file and its length in seconds, or the error, on a background queue.
    func stop(_ done: @escaping (Result<(URL, Double), Error>) -> Void) {
        repeatTimer?.cancel(); repeatTimer = nil
        hub.remove(self)
        let s = stream; stream = nil
        Task {
            if let s { try? await s.stopCapture() }
            self.capQ.async {
                self.wq.async {
                    guard !self.finished else { return }
                    self.finished = true
                    guard self.began else {   // (no picture ever came: there's no file to keep)
                        self.writer.cancelWriting(); try? FileManager.default.removeItem(at: self.url)
                        done(.failure(NSError(domain: "videorec", code: 6, userInfo: [NSLocalizedDescriptionKey: "no picture came from the VIDEO window"]))); return
                    }
                    let end = max(self.lastV, self.lastA, self.hub.now - self.startHub)
                    self.vIn.markAsFinished(); self.aIn.markAsFinished()
                    self.writer.endSession(atSourceTime: CMTime(seconds: end, preferredTimescale: 90000))
                    self.writer.finishWriting {
                        djLog("video record: saved %@ (%.0f s, %d pictures, %d dropped; %d sound packets, %d dropped)", self.url.lastPathComponent, end, self.frames, self.droppedV, self.packets, self.droppedA)
                        if self.writer.status == .completed { done(.success((self.url, end))) }
                        else { done(.failure(self.writer.error ?? NSError(domain: "videorec", code: 5, userInfo: [NSLocalizedDescriptionKey: "the file couldn't be finished"]))) }
                    }
                }
            }
        }
    }

    // MARK: the picture

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sb.isValid,
              let att = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = att.first?[.status] as? Int, SCFrameStatus(rawValue: raw) == .complete, let pb = sb.imageBuffer else { return }
        lastFrame = pb
        lastFrameAt = hub.now
        write(pb, at: lastFrameAt)   // (timed by when it arrives, on the hub's clock: the capture's own timestamps aren't)
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        djLog("video record: capture stopped %@", "\(error)")
        guard !finished else { return }
        DispatchQueue.main.async { self.ended?("The VIDEO window stopped being captured (\(error.localizedDescription)).") }
    }

    private func write(_ pb: CVPixelBuffer, at hubTime: Double) {
        wq.async {
            guard !self.finished, !self.broken, self.writer.status == .writing else { return }
            if !self.began { self.began = true; self.startHub = hubTime; self.writer.startSession(atSourceTime: .zero) }   // (time 0: this picture)
            let t = hubTime - self.startHub
            guard t > self.lastV + 0.008 || self.lastV < 0 else { return }   // (times only go up; two within 8 ms are one)
            guard self.vIn.isReadyForMoreMediaData else { self.droppedV += 1; return }
            if self.adaptor.append(pb, withPresentationTime: CMTime(seconds: t, preferredTimescale: 90000)) { self.lastV = t; self.frames += 1 }
            else { self.failed() }
        }
    }

    // MARK: the sound (hub queue)

    func audio(_ p: AACPacket) {
        wq.async {
            guard !self.finished, !self.broken, self.began, self.writer.status == .writing else { return }
            let t = p.pts - self.startHub
            guard t >= 0, t > self.lastA else { return }
            guard self.aIn.isReadyForMoreMediaData else { self.droppedA += 1; return }
            guard let sb = self.sampleBuffer(p, at: t) else { return }
            if self.aIn.append(sb) { self.lastA = t; self.packets += 1 } else { self.failed() }
        }
    }

    /// One AAC packet as a sample buffer (1024 frames at 44.1 kHz) starting at `t` seconds.
    private func sampleBuffer(_ p: AACPacket, at t: Double) -> CMSampleBuffer? {
        var block: CMBlockBuffer?
        let n = p.data.count
        guard CMBlockBufferCreateWithMemoryBlock(allocator: nil, memoryBlock: nil, blockLength: n, blockAllocator: nil, customBlockSource: nil,
                                                 offsetToData: 0, dataLength: n, flags: 0, blockBufferOut: &block) == noErr, let block,
              CMBlockBufferAssureBlockMemory(block) == noErr,
              p.data.withUnsafeBytes({ CMBlockBufferReplaceDataBytes(with: $0.baseAddress!, blockBuffer: block, offsetIntoDestination: 0, dataLength: n) }) == noErr,
              let fd = aIn.sourceFormatHint else { return nil }
        var desc = AudioStreamPacketDescription(mStartOffset: 0, mVariableFramesInPacket: 0, mDataByteSize: UInt32(n))
        var sb: CMSampleBuffer?
        guard CMAudioSampleBufferCreateReadyWithPacketDescriptions(allocator: nil, dataBuffer: block, formatDescription: fd, sampleCount: 1,
                                                                   presentationTimeStamp: CMTime(seconds: t, preferredTimescale: 44100),
                                                                   packetDescriptions: &desc, sampleBufferOut: &sb) == noErr else { return nil }
        return sb
    }

    /// (wq) The file can't be written to any more (a full disk, a drive taken away): the recording ends, and what's written stays.
    private func failed() {
        guard !finished, !broken else { return }
        broken = true
        let why = writer.error?.localizedDescription ?? "the file can't be written to"
        djLog("video record: write failed (%@)", why)
        DispatchQueue.main.async { self.ended?("The recording stopped: \(why).") }
    }
}
