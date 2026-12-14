// BROADCAST: what Phrase DJ plays, sent out live. One encoder (AAC, 192 kbps) feeds every destination at once:
//   - Friends (FriendsServer.swift): a private link; your Mac serves the stream itself, friends listen in a browser
//   - Twitch (TwitchCast.swift): public, with a picture (the Phrase DJ window, the VIDEO output, or a card)
//   - Internet radio (RadioCast.swift): a station's DJ input (Icecast), e.g. Stuy Radio
//   - a recording of what went out (~/Music/Phrase DJ Broadcasts)
// The audio comes from the two outputs' taps (the mixer's master and the single player's: Mixer / DeckEngine
// castRing), summed, as it goes to the speakers. The broadcast window (BroadcastUI.swift) controls it all.
import AVFoundation
import DeckEngine
import QuartzCore
import os

/// One AAC packet (1024 frames) and when it plays, in seconds on the hub's clock (host time since the hub started).
struct AACPacket { let data: Data; let pts: Double }

/// A destination for the audio. Called on the hub's queue.
protocol CastSink: AnyObject, Sendable { func audio(_ p: AACPacket) }

final class CastHub: @unchecked Sendable {
    let queue = DispatchQueue(label: "phrasedj.cast", qos: .userInitiated)
    private let mixer: Mixer, single: DeckEngine
    private var sinks: [ObjectIdentifier: CastSink] = [:]
    private var timer: DispatchSourceTimer?
    private(set) var t0 = 0.0                          // host time (CACurrentMediaTime) the hub's clock starts at
    private var fed = 0                                // frames given to the encoder since the start
    private var packets = 0                            // packets out since the start
    private var lastW = [0, 0], lastMove = [0.0, 0.0]  // each ring: last count seen, when it last moved
    private var live = [false, false]
    private var conv: AVAudioConverter?
    // The synchronous converter can ask for input repeatedly while draining one batch.
    private var pendingPCM: AVAudioPCMBuffer?
    private let pcmFmt = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: sampleRate, channels: 2, interleaved: true)!
    private var aacFmt: AVAudioFormat
    private var scratch = UnsafeMutablePointer<Float>.allocate(capacity: 2 * 32768)
    static let priming = 2112.0                        // the AAC encoder's delay, frames
    var running: Bool { timer != nil }
    /// Seconds on the hub's clock, now.
    var now: Double { CACurrentMediaTime() - t0 }

    init(mixer: Mixer, single: DeckEngine) {
        self.mixer = mixer; self.single = single
        var asbd = AudioStreamBasicDescription(mSampleRate: sampleRate, mFormatID: kAudioFormatMPEG4AAC, mFormatFlags: 0, mBytesPerPacket: 0,
                                               mFramesPerPacket: 1024, mBytesPerFrame: 0, mChannelsPerFrame: 2, mBitsPerChannel: 0, mReserved: 0)
        aacFmt = AVAudioFormat(streamDescription: &asbd)!
    }

    /// Add / remove a destination; the encoder runs while there's one.
    func add(_ s: CastSink) { queue.async { self.sinks[ObjectIdentifier(s)] = s; if self.timer == nil { self.start() } } }
    func remove(_ s: CastSink) { queue.async { self.sinks[ObjectIdentifier(s)] = nil; if self.sinks.isEmpty { self.stop() } } }

    private func start() {
        let c = AVAudioConverter(from: pcmFmt, to: aacFmt)!
        c.bitRate = 192_000
        conv = c
        mixer.castRing.reset(); single.castRing.reset()
        mixer.castSend.store(true, ordering: .releasing); single.castSend.store(true, ordering: .releasing)
        t0 = CACurrentMediaTime(); fed = 0; packets = 0; live = [false, false]; lastMove = [0, 0]
        lastW = [mixer.castRing.total, single.castRing.total]
        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now() + 0.02, repeating: 0.02, leeway: .milliseconds(5))
        t.setEventHandler { [weak self] in self?.pump() }
        t.resume(); timer = t
        djLog("broadcast: encoder on")
    }

    private func stop() {
        timer?.cancel(); timer = nil; conv = nil
        mixer.castSend.store(false, ordering: .releasing); single.castSend.store(false, ordering: .releasing)
        djLog("broadcast: encoder off (%d s)", Int(now))
    }

    /// Every 20 ms: what the outputs played since, summed, into the encoder. An output that isn't playing anything
    /// (stopped: its ring doesn't move) is left out; with neither, silence keeps the stream going in real time.
    private func pump() {
        let rings = [mixer.castRing, single.castRing], t = now
        var avail = [0, 0]
        for i in 0..<2 {
            let w = rings[i].total, moved = w != lastW[i]
            lastW[i] = w
            if moved { lastMove[i] = t }
            if !live[i] && moved { rings[i].reset(); live[i] = true }   // (coming back: from now on)
            else if live[i] && t - lastMove[i] > 0.25 { live[i] = false }
            avail[i] = live[i] ? rings[i].available : 0
        }
        let on = (0..<2).filter { live[$0] }
        var n = on.isEmpty ? 0 : on.map { avail[$0] }.min()!
        let behind = Int(t * sampleRate) - fed - n
        var silence = 0
        if behind > Int(0.25 * sampleRate) { silence = behind - Int(0.05 * sampleRate) }   // nothing playing: keep time
        n = min(n, 16384); silence = min(silence, 32768 - n)
        let total = n + silence
        guard total > 0 else { return }
        scratch.update(repeating: 0, count: 2 * total)
        for i in on { rings[i].read(into: scratch, n) }
        encode(total)
        fed += total
    }

    private func encode(_ frames: Int) {
        guard let conv, let pcm = AVAudioPCMBuffer(pcmFormat: pcmFmt, frameCapacity: AVAudioFrameCount(frames)) else { return }
        pcm.frameLength = AVAudioFrameCount(frames)
        pcm.floatChannelData![0].update(from: scratch, count: 2 * frames)   // (interleaved: one buffer)
        pendingPCM = pcm
        defer { pendingPCM = nil }
        while true {
            let out = AVAudioCompressedBuffer(format: aacFmt, packetCapacity: 32, maximumPacketSize: max(1, conv.maximumOutputPacketSize))
            var err: NSError?
            let st = conv.convert(to: out, error: &err) { _, status in
                guard let input = self.pendingPCM else { status.pointee = .noDataNow; return nil }
                self.pendingPCM = nil
                status.pointee = .haveData
                return input
            }
            if st == .error { djLog("broadcast: encoder error %@", "\(err.map { "\($0)" } ?? "?")"); return }
            guard out.packetCount > 0, let pd = out.packetDescriptions else { return }
            for i in 0..<Int(out.packetCount) {
                let d = pd[i]
                let data = Data(bytes: out.data.advanced(by: Int(d.mStartOffset)), count: Int(d.mDataByteSize))
                let p = AACPacket(data: data, pts: (Double(packets) * 1024 - CastHub.priming) / sampleRate)
                packets += 1
                for s in sinks.values { s.audio(p) }
            }
            if out.packetCount < out.packetCapacity { return }
        }
    }
}

/// An ADTS header for one AAC-LC packet, 44.1 kHz stereo (a stream of these plays as is: browsers, VLC, phones).
func adts(_ p: Data) -> Data {
    let len = p.count + 7
    var h = Data([0xFF, 0xF1, UInt8((1 << 6) | (4 << 2) | (2 >> 2)), UInt8(((2 & 3) << 6) | ((len >> 11) & 3)),
                  UInt8((len >> 3) & 0xFF), UInt8(((len & 7) << 5) | 0x1F), 0xFC])
    h.append(p)
    return h
}

/// The recording: what went out, as an .aac file (plays in QuickTime, Music, VLC).
final class CastRecorder: CastSink {
    let url: URL
    private let fh: FileHandle
    private let written = OSAllocatedUnfairLock(initialState: 0)
    var bytes: Int { written.withLock { $0 } }
    init() throws {
        let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Music/Phrase DJ Broadcasts")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd HH.mm"
        url = dir.appendingPathComponent("Broadcast \(f.string(from: Date())).aac")
        FileManager.default.createFile(atPath: url.path, contents: nil)
        fh = try FileHandle(forWritingTo: url)
    }
    func audio(_ p: AACPacket) {
        let d = adts(p.data)
        try? fh.write(contentsOf: d)
        written.withLock { $0 += d.count }
    }
    func close() { try? fh.close() }
}
