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
import os
import ScreenCaptureKit

final class VideoRecorder: NSObject, CastSink, SCStreamOutput, SCStreamDelegate, Sendable {
    static var folder: URL { FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Movies/Phrase DJ Video Recordings") }

    let url: URL
    let started = Date()
    private let hub: CastHub
    private let wq = DispatchQueue(label: "phrasedj.videorec")           // every write to the file, in order
    private let capQ = DispatchQueue(label: "phrasedj.videorec.capture")
    private let size: (w: Int, h: Int)
    private let crop: CGRect
    private let capture = Capture()

    // The writer and inputs stay together under one lock, including startup and the finish callback.
    // Only the background queues touch the lock. The hub just submits its packets to wq.
    private struct Movie {
        let writer: AVAssetWriter
        let vIn: AVAssetWriterInput
        let aIn: AVAssetWriterInput
        let adaptor: AVAssetWriterInputPixelBufferAdaptor
        var startHub = 0.0                      // file time 0: the first picture
        var began = false
        var lastV = -1.0, lastA = -1.0
        var frames = 0, packets = 0, droppedV = 0, droppedA = 0
        var finished = false, broken = false
    }
    private let movie: OSAllocatedUnfairLock<Movie>

    // Retain the original pixels for wq and any repeats. Never copy a frame or hold up capture
    // while the writer is appending an earlier picture.
    private struct Picture: Sendable {
        let pixels: OSAllocatedUnfairLock<CVPixelBuffer>
        let at: Double
    }
    private let lastFrame = OSAllocatedUnfairLock<Picture?>(initialState: nil)

    /// Called once on the main thread if the recording stops by itself (the window closed, the disk filled…): why.
    @MainActor var ended: ((String) -> Void)?

    var seconds: Double { -started.timeIntervalSinceNow }

    /// `window`: the VIDEO output window (its size sets the picture's).
    @MainActor init(hub: CastHub, window: NSWindow) throws {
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

        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        writer.movieFragmentInterval = CMTime(seconds: 10, preferredTimescale: 600)
        let vIn = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: size.w, AVVideoHeightKey: size.h,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: Int(Double(size.w * size.h) * 30 * 0.1),
                AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
                AVVideoMaxKeyFrameIntervalDurationKey: 2, AVVideoAllowFrameReorderingKey: false,
            ] as [String: Any]])
        vIn.expectsMediaDataInRealTime = true
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: vIn, sourcePixelBufferAttributes: nil)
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
        let aIn = AVAssetWriterInput(mediaType: .audio, outputSettings: nil, sourceFormatHint: fd)
        aIn.expectsMediaDataInRealTime = true
        guard writer.canAdd(vIn), writer.canAdd(aIn) else { throw NSError(domain: "videorec", code: 1, userInfo: [NSLocalizedDescriptionKey: "the file couldn't be set up"]) }
        writer.add(vIn); writer.add(aIn)
        movie = OSAllocatedUnfairLock(uncheckedState: Movie(writer: writer, vIn: vIn, aIn: aIn, adaptor: adaptor))
        super.init()
    }

    // MARK: start / stop

    /// `windowID`: the VIDEO output window's number (read on the main thread by the caller).
    func start(windowID: CGWindowID) async throws {
        try await capture.start(self, windowID: windowID)
    }

    // Stop can arrive while ScreenCaptureKit is still finding the window or starting the stream.
    private actor Capture {
        private var stream: SCStream?
        private var repeatTimer: DispatchSourceTimer?
        private var stopped = false

        func start(_ recorder: VideoRecorder, windowID: CGWindowID) async throws {
            guard !stopped else { return }
            try recorder.movie.withLock { m in
                guard m.writer.startWriting() else { throw m.writer.error ?? NSError(domain: "videorec", code: 2, userInfo: [NSLocalizedDescriptionKey: "the file couldn't be opened"]) }
            }
            recorder.hub.add(recorder)
            await withCheckedContinuation { ready in recorder.hub.queue.async { ready.resume() } }
            guard !stopped else { return }
            do {
                let s = try await makeStream(recorder, windowID: windowID)
                guard !stopped else { return }
                try await s.startCapture()
                guard !stopped else { try? await s.stopCapture(); return }
                stream = s
            } catch {
                guard !stopped else { return }
                recorder.hub.remove(recorder)
                recorder.movie.withLock { m in m.finished = true; m.writer.cancelWriting() }
                try? FileManager.default.removeItem(at: recorder.url)
                throw error
            }
            // A static picture sends no new frames. Repeat it to keep up with the sound.
            let t = DispatchSource.makeTimerSource(queue: recorder.capQ)
            t.schedule(deadline: .now() + 0.25, repeating: 0.2)
            t.setEventHandler { [weak recorder] in
                guard let recorder, let frame = recorder.lastFrame.withLock({ $0 }) else { return }
                let now = recorder.hub.now
                if now - frame.at > 0.3 { recorder.write(frame, at: now) }
            }
            t.resume(); repeatTimer = t
            djLog("video record: %@ (%dx%d)", recorder.url.lastPathComponent, recorder.size.w, recorder.size.h)
        }

        func stop(_ recorder: VideoRecorder) async {
            stopped = true
            repeatTimer?.cancel(); repeatTimer = nil
            recorder.hub.remove(recorder)
            if let stream { try? await stream.stopCapture() }
            stream = nil
        }

        private func makeStream(_ recorder: VideoRecorder, windowID: CGWindowID) async throws -> SCStream {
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
            cfg.width = recorder.size.w; cfg.height = recorder.size.h
            cfg.sourceRect = recorder.crop
            cfg.minimumFrameInterval = CMTime(value: 1, timescale: 30)
            cfg.pixelFormat = kCVPixelFormatType_32BGRA
            cfg.showsCursor = false; cfg.queueDepth = 6
            cfg.scalesToFit = true; cfg.preservesAspectRatio = true
            cfg.backgroundColor = .black
            let s = SCStream(filter: SCContentFilter(desktopIndependentWindow: w), configuration: cfg, delegate: recorder)
            try s.addStreamOutput(recorder, type: .screen, sampleHandlerQueue: recorder.capQ)
            return s
        }
    }

    /// Finish the file. `done` gets the file and its length in seconds, or the error, on a background queue.
    func stop(_ done: @escaping @Sendable (Result<(URL, Double), Error>) -> Void) {
        Task {
            await capture.stop(self)
            capQ.async {
                self.wq.async { self.finish(done) }
            }
        }
    }

    private func finish(_ done: @escaping @Sendable (Result<(URL, Double), Error>) -> Void) {
        let writing = movie.withLock { m in
            guard !m.finished else { return false }
            m.finished = true
            guard m.began else {
                m.writer.cancelWriting()
                try? FileManager.default.removeItem(at: self.url)
                return false
            }
            let end = max(m.lastV, m.lastA, self.hub.now - m.startHub)
            m.vIn.markAsFinished(); m.aIn.markAsFinished()
            m.writer.endSession(atSourceTime: CMTime(seconds: end, preferredTimescale: 90000))
            m.writer.finishWriting {
                self.wq.async { done(self.result(duration: end)) }
            }
            return true
        }
        if !writing {
            done(.failure(NSError(domain: "videorec", code: 6, userInfo: [NSLocalizedDescriptionKey: "no picture came from the VIDEO window"])))
        }
    }

    private func result(duration: Double) -> Result<(URL, Double), Error> {
        movie.withLock { m in
            guard m.writer.status == .completed else {
                return .failure(m.writer.error ?? NSError(domain: "videorec", code: 5, userInfo: [NSLocalizedDescriptionKey: "the file couldn't be finished"]))
            }
            djLog("video record: saved %@ (%.0f s, %d pictures, %d dropped; %d sound packets, %d dropped)", self.url.lastPathComponent, duration, m.frames, m.droppedV, m.packets, m.droppedA)
            return .success((self.url, duration))
        }
    }

    // MARK: the picture

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sb.isValid,
              let att = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = att.first?[.status] as? Int, SCFrameStatus(rawValue: raw) == .complete, let pb = sb.imageBuffer else { return }
        let frame = Picture(pixels: OSAllocatedUnfairLock(uncheckedState: pb), at: hub.now)
        lastFrame.withLock { $0 = frame }
        write(frame, at: frame.at)   // (timed by when it arrives, on the hub's clock: the capture's own timestamps aren't)
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        djLog("video record: capture stopped %@", "\(error)")
        wq.async {
            guard !self.movie.withLock({ $0.finished }) else { return }
            DispatchQueue.main.async { self.ended?("The VIDEO window stopped being captured (\(error.localizedDescription)).") }
        }
    }

    private func write(_ frame: Picture, at hubTime: Double) {
        wq.async {
            self.movie.withLock { m in
                guard !m.finished, !m.broken, m.writer.status == .writing else { return }
                if !m.began { m.began = true; m.startHub = hubTime; m.writer.startSession(atSourceTime: .zero) }
                let t = hubTime - m.startHub
                guard t > m.lastV + 0.008 || m.lastV < 0 else { return }   // (times only go up; two within 8 ms are one)
                guard m.vIn.isReadyForMoreMediaData else { m.droppedV += 1; return }
                let appended = frame.pixels.withLockUnchecked { m.adaptor.append($0, withPresentationTime: CMTime(seconds: t, preferredTimescale: 90000)) }
                if appended { m.lastV = t; m.frames += 1 }
                else { self.failed(&m) }
            }
        }
    }

    // MARK: the sound (hub queue)

    func audio(_ p: AACPacket) {
        wq.async {
            self.movie.withLock { m in
                guard !m.finished, !m.broken, m.began, m.writer.status == .writing else { return }
                let t = p.pts - m.startHub
                guard t >= 0, t > m.lastA else { return }
                guard m.aIn.isReadyForMoreMediaData else { m.droppedA += 1; return }
                guard let sb = self.sampleBuffer(p, at: t, input: m.aIn) else { return }
                if m.aIn.append(sb) { m.lastA = t; m.packets += 1 } else { self.failed(&m) }
            }
        }
    }

    /// One AAC packet as a sample buffer (1024 frames at 44.1 kHz) starting at `t` seconds.
    private func sampleBuffer(_ p: AACPacket, at t: Double, input: AVAssetWriterInput) -> CMSampleBuffer? {
        var block: CMBlockBuffer?
        let n = p.data.count
        guard CMBlockBufferCreateWithMemoryBlock(allocator: nil, memoryBlock: nil, blockLength: n, blockAllocator: nil, customBlockSource: nil,
                                                 offsetToData: 0, dataLength: n, flags: 0, blockBufferOut: &block) == noErr, let block,
              CMBlockBufferAssureBlockMemory(block) == noErr,
              p.data.withUnsafeBytes({ CMBlockBufferReplaceDataBytes(with: $0.baseAddress!, blockBuffer: block, offsetIntoDestination: 0, dataLength: n) }) == noErr,
              let fd = input.sourceFormatHint else { return nil }
        var desc = AudioStreamPacketDescription(mStartOffset: 0, mVariableFramesInPacket: 0, mDataByteSize: UInt32(n))
        var sb: CMSampleBuffer?
        guard CMAudioSampleBufferCreateReadyWithPacketDescriptions(allocator: nil, dataBuffer: block, formatDescription: fd, sampleCount: 1,
                                                                   presentationTimeStamp: CMTime(seconds: t, preferredTimescale: 44100),
                                                                   packetDescriptions: &desc, sampleBufferOut: &sb) == noErr else { return nil }
        return sb
    }

    /// (wq) The file can't be written to any more (a full disk, a drive taken away): the recording ends, and what's written stays.
    private func failed(_ m: inout Movie) {
        m.broken = true
        let why = m.writer.error?.localizedDescription ?? "the file can't be written to"
        djLog("video record: write failed (%@)", why)
        DispatchQueue.main.async { self.ended?("The recording stopped: \(why).") }
    }
}
