import AVFoundation

public let sampleRate = 44100.0

/// Decoded audio: interleaved stereo Float32 at 44.1 kHz in memory the audio thread can read
/// without retain/release or locks. Freed when the last reference goes away. Zeroed when made (calloc: pages the
/// system zeroes as they're first touched, so free to make), so a song still decoding (`decodedFrames` so far) reads
/// as silence past that, wherever it's played.
public final class PCM: @unchecked Sendable {
    public let frames: Int
    public let data: UnsafeMutablePointer<Float>  // 2 * frames samples, L R L R ...
    private let decoded = Atomic<Int>(0), done = Atomic<Bool>(false)
    /// Frames decoded so far (all of them once it's done).
    public var decodedFrames: Int { decoded.load(ordering: .acquiring) }
    public var isComplete: Bool { done.load(ordering: .acquiring) }

    public init(_ samples: [Float]) {
        live = nil
        frames = samples.count / 2
        data = PCM.zeroed(frames)
        samples.withUnsafeBufferPointer { data.update(from: $0.baseAddress!, count: frames * 2) }
        decoded.store(frames, ordering: .releasing); done.store(true, ordering: .releasing)
    }
    /// Room for `frames`, silent, to decode into (`advance`, then `finish`).
    init(capacity frames: Int) { self.frames = frames; data = PCM.zeroed(frames); live = nil }
    /// A track inside a song's live stems (their shared memory, which `live` keeps mapped). A stem counts as decoded
    /// from the start: how much of it is separated yet is the live stems' ready map (`LiveStems.isReady`).
    init(view: UnsafeMutablePointer<Float>, frames: Int, live: LiveStems, complete: Bool) {
        self.frames = frames; data = view; self.live = live
        if complete { decoded.store(frames, ordering: .releasing); done.store(true, ordering: .releasing) }
    }
    /// The live stems this track is part of (nil: decoded on its own, or a STEM file's).
    public let live: LiveStems?
    private static func zeroed(_ frames: Int) -> UnsafeMutablePointer<Float> {
        calloc(max(2, frames * 2), MemoryLayout<Float>.size)!.bindMemory(to: Float.self, capacity: max(2, frames * 2))
    }
    func advance(to f: Int) { decoded.store(min(frames, f), ordering: .releasing) }
    func finish() { done.store(true, ordering: .releasing); if wires.load(ordering: .acquiring) > 0 { lockNow() } }
    deinit { if locked.load(ordering: .acquiring) && munlock(data, bytes) == 0 { PCM.wiredBytes.subtract(bytes, ordering: .relaxed) }; if live == nil { free(data) } }

    /// Kept in RAM while a deck has it (wired: never compressed or swapped out, so the audio thread never waits on the
    /// disk for it however short of memory the Mac gets). Counted: the same song can be on two decks. A song still
    /// decoding is wired once it's done (wiring touches all of it: at load, that was time spent before it could play).
    private let wires = Atomic<Int>(0), locked = Atomic<Bool>(false)
    public static let wiredBytes = Atomic<Int>(0), wireFailures = Atomic<Int>(0)   // (all songs': for the state log)
    public func wire() {
        guard wires.add(1, ordering: .acquiringAndReleasing).oldValue == 0, isComplete else { return }
        lockNow()
    }
    private func lockNow() {
        guard !locked.exchange(true, ordering: .acquiringAndReleasing) else { return }
        if mlock(data, bytes) == 0 { PCM.wiredBytes.add(bytes, ordering: .relaxed) } else { locked.store(false, ordering: .releasing); PCM.wireFailures.add(1, ordering: .relaxed) }
    }
    public func unwire() {
        if wires.subtract(1, ordering: .acquiringAndReleasing).newValue == 0 && locked.exchange(false, ordering: .acquiringAndReleasing) && munlock(data, bytes) == 0 {
            PCM.wiredBytes.subtract(bytes, ordering: .relaxed)
        }
    }

    public var seconds: Double { Double(frames) / sampleRate }
    public var bytes: Int { frames * 2 * MemoryLayout<Float>.size }
}

public enum DecodeError: Error, CustomStringConvertible {
    case noAudio(URL), reader(URL, String)
    public var description: String {
        switch self {
        case .noAudio(let u): return "no audio tracks in \(u.lastPathComponent)"
        case .reader(let u, let m): return "couldn't decode \(u.lastPathComponent): \(m)"
        }
    }
}

/// Decoding blocks a thread for the whole track (AVAssetReader), so it runs on its own queue, never on Swift's small
/// cooperative pool. And one song decodes at a time (its tracks in parallel): switching modes quickly used to start
/// twenty-odd decodes at once, and with every thread blocked in a reader, CoreMedia's own file reads (which the readers
/// wait on) never got a thread: every load hung for good. A load that's been replaced is cancelled (`DecodeCancel`):
/// it doesn't start, or stops at its next buffer.
private actor DecodeQueue {
    private nonisolated let queue = DispatchSerialQueue(label: "deckengine.decode", qos: .userInitiated)
    nonisolated var unownedExecutor: UnownedSerialExecutor { queue.asUnownedSerialExecutor() }

    // Only IDs travel with the task group. Hand each loaded track to one queue for the duration of its read.
    nonisolated func read<T: Sendable>(_ asset: AVURLAsset, id: CMPersistentTrackID,
                                       _ work: @Sendable (AVAssetTrack) throws -> T) async throws -> T {
        guard let track = try await asset.loadTrack(withTrackID: id) else { throw DecodeError.noAudio(asset.url) }
        return try await run(track, work)
    }

    private func run<T: Sendable>(_ track: sending AVAssetTrack, _ work: @Sendable (AVAssetTrack) throws -> T) rethrows -> T {
        try work(track)
    }
}
private let decodeQueues = [DecodeQueue(), DecodeQueue()]

/// One song decoding at a time, first come first served.
actor DecodeGate {
    private var busy = false
    private var waiting: [CheckedContinuation<Void, Never>] = []
    func acquire() async { if !busy { busy = true; return }; await withCheckedContinuation { waiting.append($0) } }
    func release() { if waiting.isEmpty { busy = false } else { waiting.removeFirst().resume() } }
}
private let decodeGate = DecodeGate()

/// Cancels a decode (a load that a newer one replaced). Thread-safe.
public final class DecodeCancel: Sendable {
    private let flag = Atomic<Bool>(false)
    public init() {}
    public func cancel() { flag.store(true, ordering: .relaxed) }
    public var isCancelled: Bool { flag.load(ordering: .relaxed) }
}

/// Decode the audio tracks of a file (all of them, or just `only`) to 44.1 kHz stereo float.
/// A .stem.mp4 has 5: mix, drums, bass, other, vocals. Tracks decode in parallel (on the decode queue), one song at a
/// time. Throws CancellationError if `cancel` fires first.
public func decodeTracks(_ url: URL, only: [Int]? = nil, cancel: DecodeCancel? = nil) async throws -> [Int: PCM] {
    await decodeGate.acquire()
    do { let out = try await decodeNow(url, only: only, cancel: cancel); await decodeGate.release(); return out }
    catch { await decodeGate.release(); throw error }
}

private func decodeNow(_ url: URL, only: [Int]?, cancel: DecodeCancel?) async throws -> [Int: PCM] {
    if cancel?.isCancelled == true { throw CancellationError() }
    let asset = AVURLAsset(url: url)
    let ids = try await asset.loadTracks(withMediaType: .audio).map(\.trackID)
    if ids.isEmpty { throw DecodeError.noAudio(url) }
    let want = only ?? Array(ids.indices)
    let duration = try await asset.load(.duration).seconds
    // two tracks at a time, not all four: with four readers at once, Apple's offline audio mixer (AVAssetReader's
    // converter) has crashed the app now and then (AQServer / audioqueue.source threads), always while songs loaded fast
    var out: [Int: PCM] = [:]
    let todo = want.filter { ids.indices.contains($0) }
    for start in stride(from: 0, to: todo.count, by: decodeQueues.count) {
        try await withThrowingTaskGroup(of: (Int, PCM).self) { group in
            for (queue, i) in zip(decodeQueues, todo[start...]) {
                group.addTask {
                    (i, try await queue.read(asset, id: ids[i]) { track in
                        try decodeTrack(asset: asset, track: track, url: url, duration: duration, cancel: cancel)
                    })
                }
            }
            for try await (i, pcm) in group { out[i] = pcm }
        }
    }
    return out
}

/// A song decoding in two goes: `tracks` hold its first seconds already (playable now), the rest coming in the
/// background (`finished`; each PCM's decodedFrames as it goes, isComplete at the end). Cancel: it stops.
public struct ProgressiveDecode: Sendable {
    public let tracks: [Int: PCM]
    public let finished: Task<Void, Error>
}

/// Decode the tracks of a file (`only`), their first `head` seconds before returning, the rest in the background,
/// straight into their PCMs (no copy). Two tracks at a time (as decodeTracks: four readers at once have crashed the
/// system's converter); one song at a time (the gate is held till the background part is done). The second go starts
/// at the frame the first ended on (each reader trims to its time range, sample-accurately: `mixcheck --decode`).
/// `make`: where a track decodes to, given its length in frames (default: a PCM of its own; live stems: their mix).
public func decodeTracksProgressive(_ url: URL, only: [Int], head: Double = 12, cancel: DecodeCancel? = nil,
                                    make: ((Int) throws -> PCM)? = nil) async throws -> ProgressiveDecode {
    await decodeGate.acquire()
    do {
        if cancel?.isCancelled == true { throw CancellationError() }
        let asset = AVURLAsset(url: url)
        let ids = try await asset.loadTracks(withMediaType: .audio).map(\.trackID)
        if ids.isEmpty { throw DecodeError.noAudio(url) }
        let duration = try await asset.load(.duration).seconds
        let todo = only.filter { ids.indices.contains($0) }
        guard duration.isFinite, duration > 0, !todo.isEmpty else { throw DecodeError.noAudio(url) }
        let cap = Int((duration * sampleRate).rounded(.up)) + 4096
        var pcms: [Int: PCM] = [:]
        for i in todo { pcms[i] = try make?(cap) ?? PCM(capacity: cap) }
        let pairs = stride(from: 0, to: todo.count, by: decodeQueues.count)
        let headEnd = CMTime(value: CMTimeValue((head * sampleRate).rounded()), timescale: CMTimeScale(sampleRate))
        var headFrames: [Int: Int] = [:]
        for start in pairs {
            try await withThrowingTaskGroup(of: (Int, Int).self) { group in
                for (queue, i) in zip(decodeQueues, todo[start...]) {
                    let pcm = pcms[i]!
                    group.addTask {
                        (i, try await queue.read(asset, id: ids[i]) { track in
                            try decodeInto(asset: asset, track: track, url: url, pcm: pcm, at: 0,
                                           range: CMTimeRange(start: .zero, end: headEnd), cancel: cancel)
                        })
                    }
                }
                for try await (i, n) in group { headFrames[i] = n }
            }
        }
        let made = pcms, firsts = headFrames
        let rest = Task.detached(priority: .userInitiated) {
            defer { Task { await decodeGate.release() } }
            for start in pairs {
                try await withThrowingTaskGroup(of: Void.self) { group in
                    for (queue, i) in zip(decodeQueues, todo[start...]) {
                        let pcm = made[i]!, from = firsts[i] ?? 0
                        guard Double(from) < duration * sampleRate - 1 else { continue }   // (a short file: all in the first go)
                        group.addTask {
                            _ = try await queue.read(asset, id: ids[i]) { track in
                                let time = CMTime(value: CMTimeValue(from), timescale: CMTimeScale(sampleRate))
                                return try decodeInto(asset: asset, track: track, url: url, pcm: pcm, at: from,
                                                      range: CMTimeRange(start: time, duration: .positiveInfinity), cancel: cancel)
                            }
                        }
                    }
                    try await group.waitForAll()
                }
            }
            for p in made.values { p.finish() }
        }
        return ProgressiveDecode(tracks: pcms, finished: rest)
    } catch { await decodeGate.release(); throw error }
}

/// Decode `track` (within `range`) into `pcm` from frame `at` on, its decodedFrames moving on with each buffer.
/// Returns the frames written.
private func decodeInto(asset: AVAsset, track: AVAssetTrack, url: URL, pcm: PCM, at: Int, range: CMTimeRange, cancel: DecodeCancel?) throws -> Int {
    let (reader, output) = try startReading(asset: asset, track: track, url: url, range: range)
    var f = at
    while let sb = output.copyNextSampleBuffer() {
        if cancel?.isCancelled == true { reader.cancelReading(); throw CancellationError() }
        guard let block = CMSampleBufferGetDataBuffer(sb) else { continue }
        let n = min(CMBlockBufferGetDataLength(block) / (2 * MemoryLayout<Float>.size), pcm.frames - f)
        guard n > 0 else { continue }
        _ = CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: n * 2 * MemoryLayout<Float>.size, destination: pcm.data + 2 * f)
        f += n; pcm.advance(to: f)
    }
    if reader.status == .failed { throw DecodeError.reader(url, reader.error.map { "\($0)" } ?? "failed") }
    return f - at
}

/// A reader of `track` (within `range`, nil: all of it) as interleaved stereo float at `sampleRate`, started.
private func startReading(asset: AVAsset, track: AVAssetTrack, url: URL, range: CMTimeRange? = nil) throws -> (AVAssetReader, AVAssetReaderTrackOutput) {
    let reader: AVAssetReader
    do { reader = try AVAssetReader(asset: asset) } catch { throw DecodeError.reader(url, "\(error)") }
    if let range { reader.timeRange = range }
    let settings: [String: Any] = [
        AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: sampleRate, AVNumberOfChannelsKey: 2,
        AVLinearPCMBitDepthKey: 32, AVLinearPCMIsFloatKey: true, AVLinearPCMIsNonInterleaved: false,
        AVLinearPCMIsBigEndianKey: false,
    ]
    let output = AVAssetReaderTrackOutput(track: track, outputSettings: settings)
    output.alwaysCopiesSampleData = false
    reader.add(output)
    guard reader.startReading() else { throw DecodeError.reader(url, reader.error.map { "\($0)" } ?? "unknown") }
    return (reader, output)
}

private func decodeTrack(asset: AVAsset, track: AVAssetTrack, url: URL, duration: Double, cancel: DecodeCancel?) throws -> PCM {
    let (reader, output) = try startReading(asset: asset, track: track, url: url)
    var samples: [Float] = []
    samples.reserveCapacity(Int((duration.isFinite ? duration : 600) * sampleRate * 2) + 8192)
    while let sb = output.copyNextSampleBuffer() {
        if cancel?.isCancelled == true { reader.cancelReading(); throw CancellationError() }
        guard let block = CMSampleBufferGetDataBuffer(sb) else { continue }
        let n = CMBlockBufferGetDataLength(block) / MemoryLayout<Float>.size
        let start = samples.count
        samples.append(contentsOf: repeatElement(0, count: n))
        samples.withUnsafeMutableBytes { raw in
            _ = CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: n * MemoryLayout<Float>.size,
                                           destination: raw.baseAddress! + start * MemoryLayout<Float>.size)
        }
    }
    if reader.status == .failed { throw DecodeError.reader(url, reader.error.map { "\($0)" } ?? "failed") }
    return PCM(samples)
}
