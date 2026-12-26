import Accelerate
import CShm
import Foundation

/// Real-time stems: a song without a STEM file separated while it's on a deck, a little ahead of where it plays.
///
/// A song's audio lives in one POSIX shared-memory segment: its mix (decoded into it) and its four stems, each
/// interleaved stereo as the decks read them. stems/live.py (one helper process for the app, `LiveSeparator`) reads
/// the mix and writes the stems; the decks play the stems where they're ready (`isReady`, a flag per 4096-frame block)
/// and the mix elsewhere. OTHER is the mix less the other three, so stems and mix sound the same with every stem up.
/// stems/LIVE.md: the engines, what they cost and how they sound.
public final class LiveStems: @unchecked Sendable {
    public static let shift = 12, block = 1 << 12              // frames a ready flag covers (~93 ms)
    public let frames: Int, blocks: Int
    /// stemgen (StemgenRT), roformer (BS-RoFormer) or scnet (SCNet small): which engine separates it (stems/live.py's names).
    public let engine: String
    let base: UnsafeMutablePointer<Float>                      // 5 tracks of 2 * frames floats: mix, drums, bass, other, vocals
    private let bytes: Int
    let shmName: String
    /// One flag a block, set once its stems are written (the audio thread reads it: no locks).
    let ready: UnsafeMutablePointer<Atomic<UInt8>>
    let readyCount = Atomic<Int>(0)
    public internal(set) var id = 0                            // (the separator's)
    private weak var mixTrack: PCM?

    // what the separator says of it (any thread)
    private let lock = NSLock()
    private var readers: [Weak] = []
    private var _state = "waiting", _failure: String?
    /// The envelopes (stem lanes) as they come: 200 a second, max and RMS per stem, 0-255 against the mix's peak.
    public static let envHop = 220
    private var env: [[UInt8]]                                 // drums max, rms, bass max, rms, other…, vocals…
    private var envDirty: Range<Int>?
    var mixPeak: Float = 0                                     // (the separator's thread)
    var envPending: [Range<Int>] = []                          // (the separator's: frames done before the mix's peak was known)

    private struct Weak { weak var p: (any LivePlayhead)? }
    private static let names = Atomic<Int>(0)

    /// Room for a song of `frames`: its shared memory made (zeros, not yet touched). Throws if the system refuses it.
    public init(frames: Int, engine: String) throws {
        self.frames = frames; self.engine = engine
        blocks = (frames + LiveStems.block - 1) >> LiveStems.shift
        bytes = 5 * frames * 2 * MemoryLayout<Float>.size
        shmName = "/pdj-\(getpid())-\(LiveStems.names.add(1, ordering: .relaxed).newValue)"
        let fd = cshm_open(shmName, O_RDWR | O_CREAT | O_EXCL, 0o600)
        guard fd >= 0 else { throw LiveError.memory("shm_open: \(String(cString: strerror(errno)))") }
        defer { close(fd) }
        guard ftruncate(fd, off_t(bytes)) == 0, let p = mmap(nil, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0), p != MAP_FAILED else {
            let e = String(cString: strerror(errno)); shm_unlink(shmName)
            throw LiveError.memory("\(bytes / 1_000_000) MB of shared memory: \(e)")
        }
        base = p.bindMemory(to: Float.self, capacity: 5 * frames * 2)
        ready = .allocate(capacity: blocks)
        for i in 0..<blocks { (ready + i).initialize(to: Atomic<UInt8>(0)) }
        env = Array(repeating: [UInt8](repeating: 0, count: frames / LiveStems.envHop + 1), count: 8)
    }

    deinit {
        LiveSeparator.shared.forget(id: id)
        shm_unlink(shmName)   // (usually done already, once the helper had it open)
        munmap(base, bytes)
        ready.deinitialize(count: blocks); ready.deallocate()
    }

    /// The mix, to decode into (decodeTracksProgressive's `make`). Once.
    public func makeMix() -> PCM {
        let m = PCM(view: base, frames: frames, live: self, complete: false)
        mixTrack = m
        return m
    }
    /// A finished mix copied in (a song decoded the ordinary way).
    public func makeMix(copying src: PCM) -> PCM {
        let m = makeMix()
        memcpy(base, src.data, min(frames, src.frames) * 2 * MemoryLayout<Float>.size)
        m.advance(to: frames); m.finish()
        return m
    }
    /// The four stems, in `stemNames` order (drums, bass, other, vocals).
    public func makeStems() -> [PCM] {
        (1...4).map { PCM(view: base + 2 * frames * $0, frames: frames, live: self, complete: true) }
    }
    /// How much of the mix is decoded (all of it once the decode is done; 0 if the deck's let go of it).
    var decodedFrames: Int { mixTrack.map { $0.isComplete ? frames : $0.decodedFrames } ?? 0 }
    var mixComplete: Bool { mixTrack?.isComplete ?? false }
    func track(_ k: Int) -> UnsafeMutablePointer<Float> { base + 2 * frames * k }

    // MARK: readiness (any thread)

    @inline(__always) public func isReady(block b: Int) -> Bool { ready[b].load(ordering: .acquiring) != 0 }
    @inline(__always) public func isReady(frame f: Int) -> Bool { f >= 0 && f < frames && isReady(block: f >> LiveStems.shift) }
    func setReady(_ r: Range<Int>) {
        for b in r where ready[b].exchange(1, ordering: .releasing) == 0 { readyCount.add(1, ordering: .relaxed) }
    }
    /// The share of the song separated, 0...1.
    public var done: Double { Double(readyCount.load(ordering: .relaxed)) / Double(max(1, blocks)) }
    /// Seconds of stems ready from `frame` on (up to `limit` s; 0 if not at `frame` itself).
    public func secondsReady(from frame: Int, limit: Double = 30) -> Double {
        var b = max(0, frame) >> LiveStems.shift
        let last = min(blocks, b + Int(limit * sampleRate) / LiveStems.block + 1)
        let b0 = b
        while b < last && isReady(block: b) { b += 1 }
        return b == b0 ? 0 : min(limit, Double(b * LiveStems.block - max(0, frame)) / sampleRate)
    }
    /// The separated parts, as [start, end) in seconds (for the page to draw).
    public func readyRanges() -> [[Double]] {
        var out: [[Double]] = [], b = 0
        while b < blocks {
            while b < blocks && !isReady(block: b) { b += 1 }
            let s = b
            while b < blocks && isReady(block: b) { b += 1 }
            if b > s { out.append([Double(s * LiveStems.block) / sampleRate, Double(min(frames, b * LiveStems.block)) / sampleRate]) }
        }
        return out
    }

    // MARK: who plays it

    /// A deck playing it: the separator works ahead of where it is. Held weakly.
    public func attach(_ p: any LivePlayhead) { lock.lock(); readers.removeAll { $0.p == nil || $0.p === p }; readers.append(Weak(p: p)); lock.unlock(); LiveSeparator.shared.wake() }
    public func detach(_ p: any LivePlayhead) { lock.lock(); readers.removeAll { $0.p == nil || $0.p === p }; lock.unlock() }
    var playheads: [any LivePlayhead] { lock.lock(); defer { lock.unlock() }; return readers.compactMap(\.p) }

    // MARK: status

    /// What's happening to it: waiting, loading, separating, done, failed.
    public var state: String { lock.lock(); defer { lock.unlock() }; return _state }
    public var failure: String? { lock.lock(); defer { lock.unlock() }; return _failure }
    func set(state: String, failure: String? = nil) { lock.lock(); _state = state; if let failure { _failure = failure }; lock.unlock() }

    /// The stem lanes' envelopes changed since last asked: (from index, rate, [stem: (max, rms)]) for the page.
    public func takeEnvelopes() -> (from: Int, rate: Double, stems: [String: ([UInt8], [UInt8])])? {
        lock.lock(); defer { lock.unlock() }
        guard let r = envDirty else { return nil }
        envDirty = nil
        var s: [String: ([UInt8], [UInt8])] = [:]
        for (k, name) in stemNames.enumerated() { s[name] = (Array(env[2 * k][r]), Array(env[2 * k + 1][r])) }
        return (r.lowerBound, sampleRate / Double(LiveStems.envHop), s)
    }
    /// The envelopes of frames `r` (all of them, every stem: lets the page draw what's there before it asks again).
    public func envelopes() -> (rate: Double, stems: [String: ([UInt8], [UInt8])]) {
        lock.lock(); defer { lock.unlock() }
        var s: [String: ([UInt8], [UInt8])] = [:]
        for (k, name) in stemNames.enumerated() { s[name] = (env[2 * k], env[2 * k + 1]) }
        return (sampleRate / Double(LiveStems.envHop), s)
    }
    /// (the separator's thread, after a job) the envelopes of frames `r`, scaled by the mix's peak.
    func measure(_ r: Range<Int>) {
        let h = LiveStems.envHop, i0 = r.lowerBound / h, i1 = min(frames / h, (r.upperBound + h - 1) / h)
        guard i1 > i0, mixPeak > 0 else { return }
        var out = [[UInt8]](repeating: [UInt8](repeating: 0, count: i1 - i0), count: 8)
        let g = 255 / mixPeak
        for k in 0..<4 {
            let s = track(k + 1)
            for i in i0..<i1 {
                var mx: Float = 0, sq: Float = 0
                for f in (i * h)..<min(frames, (i + 1) * h) { let v = 0.5 * (s[2 * f] + s[2 * f + 1]); mx = max(mx, abs(v)); sq += v * v }
                out[2 * k][i - i0] = UInt8(min(255, (mx * g).rounded())); out[2 * k + 1][i - i0] = UInt8(min(255, ((sq / Float(h)).squareRoot() * g).rounded()))
            }
        }
        lock.lock()
        for j in 0..<8 { env[j].replaceSubrange(i0..<i1, with: out[j]) }
        envDirty = envDirty.map { min($0.lowerBound, i0)..<max($0.upperBound, i1) } ?? (i0..<i1)
        lock.unlock()
    }
}

public enum LiveError: Error, CustomStringConvertible {
    case memory(String)
    public var description: String { switch self { case .memory(let s): return "no room for the live stems (\(s))" } }
}

/// A deck, as the separator sees it: where it plays and whether it's playing (read from the separator's thread).
public protocol LivePlayhead: AnyObject {
    var liveFrame: Int { get }
    var livePlaying: Bool { get }
}

/// The helper that separates (stems/live.py), and what it works on next: the stems a playing deck will reach soonest,
/// then the rest of each song on a deck. One job at a time, on its own thread (never the main one).
public final class LiveSeparator: @unchecked Sendable {
    public static let shared = LiveSeparator()

    /// How to start the helper (the app sets these before the first song): its command line and environment.
    public var command: [String] = []
    public var environment: [String: String]?
    /// Logs one line per event (the app's log): helper started, engine loaded, a job slow or failed.
    public var log: (String) -> Void = { _ in }
    /// For the checks (livecheck): each job as it's done: the song, its frames [a, b), when it began, seconds it took.
    public var onJob: ((Int, Int, Int, Date, Double) -> Void)?
    /// Where the helper's own log (its stderr) goes, appended (nil: this process's stderr).
    public var logFile: URL?
    /// An engine's model loaded and timed on this Mac: the engine, how many times faster than the music it separates
    /// (in its longest pieces), and what it runs on ("gpu" or "cpu"). The app tells the server (Settings shows it).
    public var onMeasured: ((String, Double, String) -> Void)?
    /// With nothing to separate for this long (every song on a deck done, or none), the helper is stopped and its memory
    /// goes back: the model and the GPU's cache (M2 Pro, 2026-11-27: 5.6 GB after Settings switched engines, 4.3 GB of
    /// it the GPU's, kept for good till then). The next song without stems starts it again as it decodes (prepare:
    /// SCNet ~4 s, BS-RoFormer longer). 0: never.
    public var idleStop: TimeInterval = 300
    private var idleSince: Date?
    private let memoryPressure = Atomic<Bool>(false)

    public func setMemoryPressure(_ high: Bool) {
        memoryPressure.store(high, ordering: .relaxed)
        if high { wake() }
    }

    private let cond = NSCondition()
    private var songs: [Int: WeakSong] = [:]
    private var toClose: [Int] = []
    private var nextID = 0
    private var thread: Thread?
    // the helper (the separator's thread only)
    private var proc: Process?, toHelper: FileHandle?, fromHelper: UnsafeMutablePointer<FILE>?
    private var opened: Set<Int> = []
    private var engines: [String: String?] = [:]               // loaded: nil; failed: why
    private var restarts: [Date] = []
    private let statsLock = NSLock()
    private var _stats: [String: Any] = [:]

    private struct WeakSong { weak var s: LiveStems? }

    /// Separate this song (from now on, while a deck has it).
    public func add(_ s: LiveStems) {
        if !loaded(s.engine) { s.set(state: "loading") }   // (its model still to load: "starting", not falling behind)
        songsLock.lock()
        nextID += 1; s.id = nextID; songs[nextID] = WeakSong(s: s)
        startThread()
        songsLock.unlock()
        wake()
    }
    /// Get an engine going (the helper started, its model loaded) before a song needs it: as a song starts loading.
    public func prepare(_ engine: String) { songsLock.lock(); preload.insert(engine); startThread(); songsLock.unlock(); wake() }
    private var preload: Set<String> = []
    private func startThread() {   // (under songsLock)
        guard thread == nil else { return }
        let t = Thread { [unowned self] in self.run() }
        t.name = "live stems"; t.qualityOfService = .userInitiated; thread = t; t.start()
    }
    /// (a song's deinit, on any thread, the separator's too: never under `cond`, which its loop holds only while waiting)
    func forget(id: Int) { songsLock.lock(); if songs.removeValue(forKey: id) != nil { toClose.append(id) }; songsLock.unlock(); wake() }
    public func wake() { cond.lock(); woken = true; cond.signal(); cond.unlock() }
    private let songsLock = NSLock()
    private var woken = false

    /// For the log and the checks: jobs done, frames separated, seconds spent, per engine; the helper's state.
    public var stats: [String: Any] { statsLock.lock(); defer { statsLock.unlock() }; return _stats }
    /// Whether an engine's model is loaded and ready (prepare starts it).
    public func loaded(_ engine: String) -> Bool { statsLock.lock(); defer { statsLock.unlock() }; return loadedEngines.contains(engine) }
    private var loadedEngines: Set<String> = []
    private func count(_ engine: String, frames: Int, seconds: Double) {
        statsLock.lock()
        var e = _stats[engine] as? [String: Double] ?? [:]
        e["jobs", default: 0] += 1; e["frames", default: 0] += Double(frames); e["seconds", default: 0] += seconds
        e["xRealtime"] = e["frames"]! / sampleRate / max(1e-6, e["seconds"]!)
        _stats[engine] = e
        statsLock.unlock()
    }

    // MARK: the separator's thread

    private struct Job { let song: LiveStems; let start: Int; let end: Int; let fadeIn: Bool; let fadeOut: Bool }

    private func run() {
        while true {
            songsLock.lock(); let closing = toClose, pre = preload; toClose = []; preload = []; let all = songs.values.compactMap(\.s); songsLock.unlock()
            for id in closing where opened.contains(id) { opened.remove(id); send(["op": "close", "id": id]) }
            for e in pre where engines[e] == nil { load(e) }
            if let job = pick(all) { work(job); idleSince = nil; continue }
            // (nothing to do, and nothing left to do: a song still being separated keeps the helper, which has its
            // shared memory, and can't open it again)
            if proc != nil, idleStop > 0, pre.isEmpty, all.allSatisfy({ $0.failure != nil || $0.readyCount.load(ordering: .relaxed) >= $0.blocks }) {
                if let t = idleSince {
                    // Keep a brief grace period for a song decoding between prepare and add.
                    let limit = memoryPressure.load(ordering: .relaxed) ? min(10, idleStop) : idleStop
                    if -t.timeIntervalSinceNow >= limit { stopIdle(after: -t.timeIntervalSinceNow); idleSince = nil }
                } else { idleSince = Date() }
            } else { idleSince = nil }
            cond.lock()
            if !woken { cond.wait(until: Date().addingTimeInterval(0.1)) }   // (or a deck moving on reaches the end of what's ready)
            woken = false
            cond.unlock()
        }
    }

    /// What to separate next: the first block not yet ready from where each deck plays, soonest reached first (a
    /// playing deck before a stopped one); then, with every deck covered, the rest of their songs, start to end. A
    /// playing deck that would reach that block before the job could be done gets its job further on, where it will
    /// be in time (what it skips plays as the mix either way; it's filled in later).
    private func pick(_ all: [LiveStems]) -> Job? {
        var best: (score: Double, song: LiveStems, block: Int)? = nil
        for s in all {
            guard s.failure == nil else { continue }
            let avail = available(s)
            guard avail > 0 else { continue }
            let heads = s.playheads
            if heads.isEmpty { continue }   // (not on a deck: nothing to do for it)
            for h in heads {
                let f = max(0, h.liveFrame)
                var b = f >> LiveStems.shift
                while b < avail && s.isReady(block: b) { b += 1 }
                guard b < avail else { continue }
                let lead = Double(max(0, b * LiveStems.block - f)) / sampleRate
                if h.livePlaying, case let need = estimate(s.engine, cold: true) * 1.1 + 0.02, lead < need {
                    var b2 = (f + Int(need * sampleRate)) >> LiveStems.shift
                    while b2 < avail && s.isReady(block: b2) { b2 += 1 }
                    if b2 < avail { b = b2 }
                }
                let score = h.livePlaying ? lead : 600 + lead
                if best == nil || score < best!.score { best = (score, s, b) }
            }
            if best == nil || best!.score > 1200 {
                var b = 0
                while b < avail && s.isReady(block: b) { b += 1 }
                if b < avail { let score = 1200 + Double(b) / Double(s.blocks); if best == nil || score < best!.score { best = (score, s, b) } }
            }
        }
        guard let (score, s, b) = best else { return nil }
        let cold = b == 0 || !s.isReady(block: b - 1)
        let len = jobBlocks(s.engine, cold: cold, ahead: score), avail = available(s)
        var e = b + 1
        while e < min(avail, b + len) && !s.isReady(block: e) { e += 1 }
        return Job(song: s, start: b, end: e, fadeIn: !cold, fadeOut: e < s.blocks && s.isReady(block: e))
    }
    /// Blocks whose mix is decoded, with 1 s more after them (the models' context).
    private func available(_ s: LiveStems) -> Int { s.mixComplete ? s.blocks : max(0, s.decodedFrames - Int(sampleRate)) >> LiveStems.shift }
    /// A job's length: StemgenRT ~1 s after a jump (and its 1 s run-up), ~2 s carrying on. SCNet small (with 1 s of
    /// context either side): ~2 s after a jump, ~4 s catching up, ~3 s ahead; it's 6-8x quicker than BS-RoFormer (M2 Pro:
    /// 4 s in ~0.3 s), so a job under way never holds a jump up long. Not longer: its GPU memory grows with a job's length
    /// (M2 Pro: ~2 GB for 4 s with its context, ~3 GB for 6 s, ~5 GB for 11 s, over the helper's cap with the cache).
    /// BS-RoFormer's follows how fast this Mac runs it (`perFrame`):
    /// - after a jump: what runs in ~0.7 s, from 1 s to 2 s (first stems soonest), but long enough that the next piece
    ///   can be done before these stems run out and be longer still: a slow Mac needs a longer first piece, or it never
    ///   gets ahead of the playhead
    /// - while a playing deck has under 20 s ahead (`ahead`: pick's score): the longest piece done before the deck gets
    ///   to it, up to `longBlocks`, to catch up fastest
    /// - once every deck is that far ahead: what runs in ~1.3 s, from 3 s to 5 s
    /// A job can't be stopped once it starts, so a jump waits for the one under way: short ones keep that wait short,
    /// but cost more per second of music (each runs over 1 s of context either side) and sound worse (2 s pieces are
    /// 1-4 dB further from Best than 9 s ones; stems/LIVE.md).
    private func jobBlocks(_ engine: String, cold: Bool, ahead: Double = 0) -> Int {
        if engine == "scnet" { return cold ? 22 : ahead < 20 ? 43 : 32 }
        guard engine == "roformer" else { return cold ? 11 : 22 }
        let p = perFrame[engine]! * sampleRate   // seconds it takes a second of music
        let fits = { (s: Double) in Int((s / p - 2) * sampleRate) >> LiveStems.shift }   // blocks run in s seconds
        if cold {
            let gains = p < 0.8 ? Int(2.3 / (0.9 / p - 1) * sampleRate) >> LiveStems.shift : longBlocks
            return min(longBlocks, max(11, gains, min(22, fits(0.7))))
        }
        return ahead < 20 ? min(longBlocks, max(11, fits(0.9 * ahead))) : min(54, max(32, fits(1.3)))
    }
    /// BS-RoFormer's longest piece: ~9 s (11 s with its context, the length it was trained on), which takes 4 GB of the
    /// GPU's memory; with under 24 GB in the Mac, ~5 s (3 GB, and 5 % slower per second of music; stems/LIVE.md).
    private let longBlocks = ProcessInfo.processInfo.physicalMemory >= 24 << 30 ? 97 : 54
    /// How many times faster than the music an engine separates on this Mac, in its longest pieces.
    private func xRealtime(_ engine: String) -> Double {
        let pf = perFrame[engine, default: 1 / sampleRate], n = (engine == "roformer" ? longBlocks : engine == "scnet" ? 43 : 22) * LiveStems.block
        return Double(n) / (ranOver(engine, frames: n, cold: false) * pf * sampleRate)
    }
    /// How long a job takes, from the ones so far: seconds per frame of audio it runs over (a moving average), and what
    /// each costs anyway. BS-RoFormer and SCNet run over 1 s of context either side; StemgenRT runs its 1 s run-up
    /// after a jump. (SCNet's start: M2 Pro, 6 s of audio for a 4 s piece in ~0.32 s.)
    private var perFrame: [String: Double] = ["roformer": 0.17 / sampleRate, "scnet": 0.055 / sampleRate, "stemgen": 1 / (4.5 * sampleRate)]
    private func ranOver(_ engine: String, frames: Int, cold: Bool) -> Double {
        Double(frames) + (engine == "stemgen" ? (cold ? sampleRate : 0) : 2 * sampleRate)
    }
    private func fixed(_ engine: String) -> Double { 0.02 }
    private func estimate(_ engine: String, cold: Bool) -> Double {
        fixed(engine) + ranOver(engine, frames: jobBlocks(engine, cold: cold) * LiveStems.block, cold: cold) * perFrame[engine, default: 1 / sampleRate]
    }

    private func work(_ j: Job) {
        let s = j.song
        do {
            try ensureHelper()
            if !opened.contains(s.id) {
                try ask(["op": "open", "id": s.id, "shm": s.shmName, "frames": s.frames], want: "opened")
                opened.insert(s.id)
                shm_unlink(s.shmName)   // (both have it mapped: gone from the system when both let go, even after a crash)
            }
            if engines[s.engine] == nil { s.set(state: "loading"); load(s.engine); return }   // (then what to do is worked out again)
            if let why = engines[s.engine] ?? nil { s.set(state: "failed", failure: why); return }
            s.set(state: "separating")
            let a = j.start * LiveStems.block, b = min(s.frames, j.end * LiveStems.block)
            let t0 = Date()
            let r = try ask(["op": "sep", "id": s.id, "start": a, "end": b, "engine": s.engine, "fadeIn": j.fadeIn, "fadeOut": j.fadeOut], want: "done")
            s.setReady(j.start..<j.end)
            onJob?(s.id, a, b, t0, -t0.timeIntervalSinceNow)
            let took = (r["seconds"] as? Double) ?? -t0.timeIntervalSinceNow
            count(s.engine, frames: b - a, seconds: took)
            let pf = max(0, took - fixed(s.engine)) / ranOver(s.engine, frames: b - a, cold: !j.fadeIn)
            perFrame[s.engine] = 0.7 * perFrame[s.engine, default: pf] + 0.3 * pf
            if s.mixPeak == 0 && s.mixComplete { s.mixPeak = peak(s); for p in s.envPending { s.measure(p) }; s.envPending = [] }
            let fr = max(0, a - 512)..<min(s.frames, b + 512)   // (the fades either side changed too)
            if s.mixPeak > 0 { s.measure(fr) } else { s.envPending.append(fr) }
            s.set(state: s.readyCount.load(ordering: .relaxed) >= s.blocks ? "done" : "separating")
        } catch let e as HelperError {
            switch e {
            case .job(let msg): s.set(state: "failed", failure: msg); log("live stems: song \(s.id) failed: \(msg)")
            case .gone(let msg): helperGone(msg)
            }
        } catch { helperGone("\(error)") }
    }

    /// The helper's engine made (its model loaded), or why it can't be.
    private func load(_ engine: String) {
        do {
            try ensureHelper()
            let t0 = Date()
            let r = try ask(["op": "load", "engine": engine], want: "loaded")
            let why = (r["ok"] as? Bool) == true ? nil : (r["message"] as? String) ?? "it didn't load"
            engines[engine] = .some(why)
            if why == nil { statsLock.lock(); loadedEngines.insert(engine); statsLock.unlock() }
            if why == nil, let per = r["perSecond"] as? Double, per > 0 {   // (timed as it loaded: what its jobs are planned by)
                perFrame[engine] = per / sampleRate
                let x = xRealtime(engine), on = (r["device"] as? String) ?? "?"
                log(String(format: "live stems: %@ loaded in %.1f s: %.1f× real time on the %@", engine, -t0.timeIntervalSinceNow, x, on == "gpu" ? "GPU" : "CPU"))
                onMeasured?(engine, x, on)
            } else {
                log(String(format: "live stems: %@ %@ in %.1f s", engine, why.map { "failed: \($0)" } ?? "loaded", -t0.timeIntervalSinceNow))
            }
        } catch HelperError.gone(let msg) { helperGone(msg) } catch { helperGone("\(error)") }
    }

    private func peak(_ s: LiveStems) -> Float {
        var p: Float = 0
        vDSP_maxmgv(s.track(0), 1, &p, vDSP_Length(2 * s.frames))
        return max(p, 1e-4)
    }

    private enum HelperError: Error { case job(String), gone(String) }

    private func ensureHelper() throws {
        if let p = proc, p.isRunning { return }
        proc = nil; opened = []; engines = [:]; statsLock.lock(); loadedEngines = []; statsLock.unlock()
        guard !command.isEmpty else { throw HelperError.gone("no helper set up (LiveSeparator.command)") }
        restarts = restarts.filter { $0.timeIntervalSinceNow > -60 }
        if restarts.count >= 3 { throw HelperError.gone("it stopped 3 times in a minute; not starting it again for now") }
        restarts.append(Date())
        let p = Process()
        p.executableURL = URL(fileURLWithPath: command[0]); p.arguments = Array(command.dropFirst())
        if let environment { p.environment = environment }
        p.qualityOfService = .utility   // (below the decks and the window; the audio thread is real-time anyway)
        let i = Pipe(), o = Pipe()
        p.standardInput = i; p.standardOutput = o
        if let logFile, let h = try? FileHandle(forWritingTo: logFile) { h.seekToEndOfFile(); p.standardError = h }
        do { try p.run() } catch { throw HelperError.gone("couldn't start \(command[0]): \(error)") }
        proc = p; toHelper = i.fileHandleForWriting
        _ = fcntl(i.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)   // (the helper gone: a write error, not a SIGPIPE)
        fromHelper = fdopen(dup(o.fileHandleForReading.fileDescriptor), "r")
        _ = try read(until: "hello")
        log("live stems: helper started (pid \(p.processIdentifier))")
    }

    /// No song needs the helper (idleStop): stopped, not failed. Its songs are all done, so none needs it again.
    private func stopIdle(after seconds: TimeInterval) {
        guard let p = proc else { return }
        log(String(format: "live stems: helper stopped, nothing to separate for %.0f s (its memory freed)", seconds))
        p.terminate(); proc = nil; opened = []; engines = [:]; statsLock.lock(); loadedEngines = []; statsLock.unlock()
        if let f = fromHelper { fclose(f) }; fromHelper = nil
        try? toHelper?.close(); toHelper = nil
    }

    private func helperGone(_ msg: String) {
        log("live stems: the helper stopped: \(msg)")
        proc?.terminate(); proc = nil; engines = [:]; statsLock.lock(); loadedEngines = []; statsLock.unlock()
        if let f = fromHelper { fclose(f) }; fromHelper = nil
        // the songs it had open can't go on (their shared memory's name was let go once it had them: nothing left
        // behind if anything ends badly): they play as they are, stems where they're done. A song loaded after this
        // starts a new helper, unless it keeps stopping (then every song).
        let giveUp = command.isEmpty || restarts.filter({ $0.timeIntervalSinceNow > -60 }).count >= 3
        songsLock.lock(); let all = songs.values.compactMap(\.s); songsLock.unlock()
        for s in all where giveUp || opened.contains(s.id) { s.set(state: "failed", failure: "the separator stopped (\(msg))") }
        opened = []
        Thread.sleep(forTimeInterval: 0.5)
    }

    private func send(_ m: [String: Any]) {
        guard let h = toHelper, let d = try? JSONSerialization.data(withJSONObject: m) else { return }
        try? h.write(contentsOf: d + Data([0x0a]))
    }

    @discardableResult
    private func ask(_ m: [String: Any], want: String) throws -> [String: Any] {
        send(m)
        return try read(until: want, id: m["id"] as? Int)
    }

    private func read(until want: String, id: Int? = nil) throws -> [String: Any] {
        guard let f = fromHelper else { throw HelperError.gone("not running") }
        var line: UnsafeMutablePointer<CChar>? = nil, cap = 0
        defer { free(line) }
        while true {
            guard getline(&line, &cap, f) > 0, let l = line else { throw HelperError.gone("it ended") }
            guard let d = String(cString: l).data(using: .utf8), let m = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { continue }
            let op = m["op"] as? String
            if op == "error" { throw HelperError.job((m["message"] as? String) ?? "failed") }
            if op == want && (id == nil || (m["id"] as? Int) == id || want == "loaded") { return m }
        }
    }
}
