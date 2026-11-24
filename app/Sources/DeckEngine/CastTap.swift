import Synchronization

/// BROADCAST: a copy of what an output plays (the mixer's master, or the single player's), on its way from the audio
/// thread (the writer) to the broadcast encoder (the reader, a background thread every ~20 ms). Single producer /
/// single consumer, stereo, no locks or allocation on the audio thread. The reader takes what's there; if it stalls
/// for longer than the ring (4 s), the oldest audio is overwritten and it skips ahead.
public final class CastRing: @unchecked Sendable {
    public let capacity: Int
    let buf: UnsafeMutablePointer<Float>              // interleaved L R
    let written = Atomic<Int>(0)                      // frames written, ever
    var readPos = 0                                   // reader only
    public private(set) var skipped = 0               // reader only: frames lost to a stalled reader

    public init(seconds: Double = 4) {
        capacity = Int(seconds * sampleRate)
        buf = .allocate(capacity: 2 * capacity); buf.initialize(repeating: 0, count: 2 * capacity)
    }
    deinit { buf.deallocate() }

    public func write(_ l: UnsafePointer<Float>, _ r: UnsafePointer<Float>, _ n: Int) {
        let w = written.load(ordering: .relaxed)
        for i in 0..<n { let k = 2 * ((w + i) % capacity); buf[k] = l[i]; buf[k + 1] = r[i] }
        written.store(w + n, ordering: .releasing)
    }

    /// Frames written, ever (it stops moving when the output stops).
    public var total: Int { written.load(ordering: .acquiring) }

    /// Frames waiting for the reader (after skipping what was overwritten).
    public var available: Int {
        let w = written.load(ordering: .acquiring)
        if w - readPos > capacity - 4096 { skipped += w - readPos - (capacity / 2); readPos = w - capacity / 2 }
        return w - readPos
    }

    /// Reader: add `n` frames (n ≤ available) into interleaved `out` (summed: two outputs can share one buffer).
    public func read(into out: UnsafeMutablePointer<Float>, _ n: Int) {
        for i in 0..<n { let k = 2 * ((readPos + i) % capacity); out[2 * i] += buf[k]; out[2 * i + 1] += buf[k + 1] }
        readPos += n
    }

    /// Reader: drop everything waiting (starting fresh).
    public func reset() { readPos = written.load(ordering: .acquiring) }
}
