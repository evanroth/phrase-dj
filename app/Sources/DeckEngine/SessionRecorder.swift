// RECORD: the recording itself (the app's side, the button: DJDeck/SessionRecorder.swift). Checked by reccheck.
import AVFoundation
import Synchronization

// Built not to put the app at risk however long the set or whatever goes wrong:
//   - memory stays fixed: the audio waits in a ring of ~8 s (the mixer's recRing, or the input's own), read by a
//     thread of its own into one buffer allocated once. If the encoder falls behind by more than the ring, the oldest
//     audio is dropped (counted and logged), never queued up;
//   - nothing waits on the encoder but that thread: the page's clock, the checks and the main thread read counters;
//   - the encoder's own messages go to a file (a pipe nobody read could fill and stall it);
//   - each MP3 frame goes to the disk as it's made: whatever happens, the file holds the set up to then;
//   - stopping never waits forever: an encoder that doesn't finish is stopped (the MP3 up to there is kept);
//   - it stops by itself, keeping what was recorded, when the disk gets low (under 200 MB free; it won't start under
//     500 MB), the encoder fails, or the Rane's input stops (unplugged) — the page is told why;
//   - writing to an encoder that has gone is an error, not a crash (its pipe never raises SIGPIPE).
public final class SessionRecorder: @unchecked Sendable {
    public static let folder = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Music/Phrase DJ Recordings")
    static let raneRecordChannel = 4   // (0-based: inputs 5-6)
    nonisolated(unsafe) public static var minFreeToStart: Int64 = 500 << 20, minFree: Int64 = 200 << 20   // (settable: reccheck)

    public let url: URL, source: String, started = Date(), fromRane: Bool
    private let proc = Process(), input = Pipe()
    private let errURL: URL, dir: URL
    /// (for checks: the encoder's process id)
    public var encoderPID: Int32 { proc.processIdentifier }
    private var inEngine: AVAudioEngine?
    private let ring: CastRing
    private weak var mixer: Mixer?
    private let rate: Double
    private let frameCount = Atomic<Int>(0), stopFlag = Atomic<Bool>(false), writerDone = DispatchSemaphore(value: 0)
    private let failLock = NSLock()
    private var failMsg: String?
    private var lastSkipped = 0
    private var configObserver: NSObjectProtocol?
    private let inputChanged = Atomic<Bool>(false)

    public var failed: String? { failLock.lock(); defer { failLock.unlock() }; return failMsg }
    private func fail(_ s: String) { failLock.lock(); if failMsg == nil { failMsg = s }; failLock.unlock() }
    public var frames: Int { frameCount.load(ordering: .relaxed) }
    /// The length so far, in seconds (never waits).
    public var seconds: Double { Double(frames) / rate }

    static func freeSpace(_ folder: URL = SessionRecorder.folder) -> Int64? {
        let v = try? folder.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        return v?.volumeAvailableCapacityForImportantUsage
    }

    /// `raneDevice`: the Rane's audio device (its master from inputs 5-6); nil: the mixer's own output.
    /// The ffmpeg to run: `preferred` if given, else the app's own (Resources/bin, the LGPL build tools/build_ffmpeg.sh
    /// makes), else Homebrew's (a development build run from app/build).
    public static func findFFmpeg(_ preferred: String? = nil) -> String? {
        [preferred, Bundle.main.resourceURL?.appendingPathComponent("bin/ffmpeg").path, "/usr/local/bin/ffmpeg", "/opt/homebrew/bin/ffmpeg"]
            .compactMap { $0 }.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    public init(mixer: Mixer, raneDevice: AudioDeviceID?, folder: URL = SessionRecorder.folder, ffmpeg: String? = nil) throws {
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        dir = folder
        if let free = Self.freeSpace(folder), free < Self.minFreeToStart {
            throw Self.err("there's only \(free >> 20) MB free on the disk (it needs at least 500 MB)")
        }
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd HH.mm"
        var u = folder.appendingPathComponent("Session \(f.string(from: Date())).mp3"), n = 2
        while fm.fileExists(atPath: u.path) { u = folder.appendingPathComponent("Session \(f.string(from: Date())) (\(n)).mp3"); n += 1 }
        url = u
        errURL = fm.temporaryDirectory.appendingPathComponent("phrasedj-record-\(UUID().uuidString).log")
        var eng: AVAudioEngine? = nil, r = sampleRate
        if let dev = raneDevice {
            let e = AVAudioEngine()
            guard let au = e.inputNode.audioUnit else { throw Self.err("the Rane's input couldn't be opened") }
            var id = dev
            guard AudioUnitSetProperty(au, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &id, UInt32(MemoryLayout<AudioDeviceID>.size)) == noErr
            else { throw Self.err("the Rane's input couldn't be opened") }
            let fmt = e.inputNode.outputFormat(forBus: 0)
            guard fmt.channelCount > UInt32(Self.raneRecordChannel + 1), fmt.sampleRate > 0
            else { throw Self.err("the Rane shows \(fmt.channelCount) inputs, not its master on 5-6") }
            r = fmt.sampleRate; eng = e
        }
        rate = r; fromRane = raneDevice != nil
        source = fromRane ? "the Rane's master" : "the app's mix"
        ring = fromRane ? CastRing(seconds: 8 * r / sampleRate) : mixer.recRing
        let ffmpeg = Self.findFFmpeg(ffmpeg)
        guard let ffmpeg else { throw Self.err("ffmpeg wasn't found") }
        let df = DateFormatter(); df.dateStyle = .long; df.timeStyle = .short
        proc.executableURL = URL(fileURLWithPath: ffmpeg)
        proc.arguments = ["-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", "\(Int(r))", "-ac", "2", "-i", "pipe:0",
                          "-c:a", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3", "-flush_packets", "1",
                          "-metadata", "title=DJ session, \(df.string(from: Date()))", "-metadata", "artist=Phrase DJ", url.path]
        fm.createFile(atPath: errURL.path, contents: nil)
        // (the encoder gone: writing to it is an error here, never a SIGPIPE, whatever the process does about signals)
        _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        proc.standardInput = input; proc.standardOutput = FileHandle.nullDevice
        proc.standardError = (try? FileHandle(forWritingTo: errURL)) ?? FileHandle.nullDevice
        try proc.run()
        if let e = eng {
            let ch = Self.raneRecordChannel, ring = ring
            // (the tap's thread: straight into the ring, nothing allocated)
            e.inputNode.installTap(onBus: 0, bufferSize: 4096, format: nil) { buf, _ in
                guard let d = buf.floatChannelData, Int(buf.format.channelCount) > ch + 1 else { return }
                ring.write(d[ch], d[ch + 1], Int(buf.frameLength))
            }
            do { e.prepare(); try e.start() } catch {
                e.inputNode.removeTap(onBus: 0)
                input.fileHandleForWriting.closeFile(); proc.terminate()
                try? fm.removeItem(at: url); try? fm.removeItem(at: errURL)
                throw Self.err("the Rane's input didn't start (\(error.localizedDescription))")
            }
            inEngine = e
            configObserver = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: e, queue: nil) { [weak self] _ in self?.inputChanged.store(true, ordering: .relaxed) }
        } else {
            self.mixer = mixer
            ring.reset(); mixer.recSend.store(true, ordering: .releasing)
        }
        let t = Thread { [self] in writer() }
        t.name = "djdeck.record"; t.qualityOfService = .userInitiated
        t.start()
    }
    private static func err(_ s: String) -> NSError { NSError(domain: "record", code: 1, userInfo: [NSLocalizedDescriptionKey: s]) }

    /// The writer thread: what's in the ring into the encoder, every 50 ms, through one buffer.
    private func writer() {
        let maxN = 16384
        let buf = UnsafeMutablePointer<Float>.allocate(capacity: 2 * maxN)
        defer { buf.deallocate(); writerDone.signal() }
        let out = input.fileHandleForWriting
        var last = false
        while true {
            last = stopFlag.load(ordering: .acquiring)
            while failed == nil {
                let n = min(maxN, ring.available)
                if n <= 0 { break }
                buf.update(repeating: 0, count: 2 * n)
                ring.read(into: buf, n)
                do { try out.write(contentsOf: Data(bytesNoCopy: buf, count: 8 * n, deallocator: .none)) }
                catch { fail("the MP3 encoder stopped"); break }
                frameCount.add(n, ordering: .relaxed)
            }
            if last || failed != nil { return }
            Thread.sleep(forTimeInterval: 0.05)
        }
    }

    /// Something that means the recording should stop now (keeping what it has), or nil. Main thread, every second.
    public func problem() -> String? {
        if let f = failed { return f }
        if !proc.isRunning { return "the MP3 encoder stopped" }
        if let free = Self.freeSpace(dir), free < Self.minFree { return "the disk is nearly full (\(free >> 20) MB free)" }
        if fromRane, inputChanged.load(ordering: .relaxed) || inEngine?.isRunning == false { return "the Rane's audio input stopped (unplugged?)" }
        return nil
    }
    /// Audio dropped because the encoder fell behind (seconds, since last asked): logged.
    public func dropped() -> Double {
        let s = ring.skipped, d = s - lastSkipped; lastSkipped = s
        return Double(d) / rate
    }

    /// Stop and close the MP3. Never waits for long: an encoder that's stuck is stopped. Returns an error message, or nil.
    public func finish() -> String? {
        if let o = configObserver { NotificationCenter.default.removeObserver(o) }
        inEngine?.inputNode.removeTap(onBus: 0); inEngine?.stop()
        mixer?.recSend.store(false, ordering: .releasing)
        stopFlag.store(true, ordering: .releasing)
        if writerDone.wait(timeout: .now() + 3) == .timedOut {   // (stuck writing: the encoder isn't taking any, so it goes)
            fail("the MP3 encoder stopped responding")
            if proc.isRunning { kill(proc.processIdentifier, SIGKILL) }
            _ = writerDone.wait(timeout: .now() + 3)
        }
        input.fileHandleForWriting.closeFile()
        // (the encoder finishes the file: a moment; one that doesn't in 8 s is stopped, the MP3 up to there kept)
        let until = Date().addingTimeInterval(8)
        while proc.isRunning && Date() < until { Thread.sleep(forTimeInterval: 0.05) }
        if proc.isRunning { kill(proc.processIdentifier, SIGKILL); Thread.sleep(forTimeInterval: 0.2) }
        let errText = ((try? String(contentsOf: errURL, encoding: .utf8)) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        try? FileManager.default.removeItem(at: errURL)
        if frames == 0 { try? FileManager.default.removeItem(at: url); return failed ?? "nothing was recorded" }
        if let f = failed { return f }
        return proc.isRunning || proc.terminationStatus == 0 ? nil : (errText.isEmpty ? "ffmpeg exited with status \(proc.terminationStatus)" : String(errText.prefix(300)))
    }
}

