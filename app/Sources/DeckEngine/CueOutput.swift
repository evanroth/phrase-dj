import AVFoundation
import Synchronization

/// The headphone mix on its way from the main output's render (the writer) to the headphone device's render (the
/// reader): a single-producer / single-consumer stereo ring, no locks, no allocation on either audio thread.
/// The two devices run on their own clocks, so the reader resamples by a hair (within ±0.5%), steering the ring's
/// fill to a target a couple of blocks deep: never empty (a dropout), never growing (a delay that creeps up).
public final class CueRing: @unchecked Sendable {
    public let capacity: Int                       // frames
    let buf: UnsafeMutablePointer<Float>           // interleaved L R
    let written = Atomic<Int>(0)                   // frames written, ever (the writer's position)
    let readAt = Atomic<Int>(0)                    // whole frames the reader has finished with
    public let underruns = Atomic<Int>(0), overflows = Atomic<Int>(0)
    let ratioBits = Atomic<UInt64>(1.0.bitPattern), fillBits = Atomic<UInt64>(0.0.bitPattern), targetFrames = Atomic<Int>(0)

    // reader-only state
    var pos = 0.0                                  // read position (absolute frames, fractional)
    var priming = true                             // waiting for the ring to reach its target before playing
    var avgFill = 0.0, integ = 0.0, maxBlock = 0
    var quitGain: Float = 1                        // (QuitFade)

    public init(seconds: Double = 1) {
        capacity = Int(seconds * sampleRate)
        buf = .allocate(capacity: 2 * capacity); buf.initialize(repeating: 0, count: 2 * capacity)
    }
    deinit { buf.deallocate() }

    /// Writer: append `n` frames. If the reader has fallen a whole ring behind (stopped), the oldest are overwritten
    /// and the reader catches up on its next block.
    public func write(_ l: UnsafePointer<Float>, _ r: UnsafePointer<Float>, _ n: Int) {
        let w = written.load(ordering: .relaxed)
        if w + n - readAt.load(ordering: .acquiring) > capacity { overflows.add(1, ordering: .relaxed) }
        for i in 0..<n { let k = 2 * ((w + i) % capacity); buf[k] = l[i]; buf[k + 1] = r[i] }
        written.store(w + n, ordering: .releasing)
    }

    /// Reader: `n` frames into l / r, resampled to keep the ring near its target. Silence while priming or empty.
    public func read(_ l: UnsafeMutablePointer<Float>, _ r: UnsafeMutablePointer<Float>, _ n: Int) {
        let w = written.load(ordering: .acquiring)
        if n > maxBlock { maxBlock = n }
        // the target: the reader's block twice over, plus a writer's block and a little more (both may be up to
        // 512 frames; a Bluetooth device asks for bigger blocks, and the target grows with it)
        let target = Double(768 + 2 * maxBlock)
        targetFrames.store(Int(target), ordering: .relaxed)
        var fill = Double(w) - pos
        if fill > Double(capacity) - Double(n) || fill > target * 4 {   // far behind (the reader was stopped): skip ahead
            pos = Double(w) - target; fill = target; avgFill = target; integ = 0
        }
        if priming {
            if fill < target { l.update(repeating: 0, count: n); r.update(repeating: 0, count: n); readAt.store(Int(pos), ordering: .releasing); return }
            priming = false; avgFill = fill; integ = 0
        }
        // steer: proportional on the fill (smoothed over ~50 blocks) plus an integral for the clocks' steady drift
        avgFill += (fill - avgFill) * 0.02
        let err = max(-1, min(1, (avgFill - target) / target))
        integ = max(-0.005, min(0.005, integ + err * 0.00002))
        let ratio = 1 + max(-0.005, min(0.005, err * 0.01 + integ))
        ratioBits.store(ratio.bitPattern, ordering: .relaxed); fillBits.store(avgFill.bitPattern, ordering: .relaxed)
        // enough for this block (linear interpolation needs the frame after the last one read)?
        if Double(w) - pos < Double(n) * ratio + 2 {
            underruns.add(1, ordering: .relaxed); priming = true
            l.update(repeating: 0, count: n); r.update(repeating: 0, count: n); return
        }
        for i in 0..<n {
            let f = Int(pos), t = Float(pos - Double(f))
            let a = 2 * (f % capacity), b = 2 * ((f + 1) % capacity)
            l[i] = buf[a] + (buf[b] - buf[a]) * t; r[i] = buf[a + 1] + (buf[b + 1] - buf[a + 1]) * t
            pos += ratio
        }
        readAt.store(Int(pos), ordering: .releasing)
    }

    /// The reader's state, for logging: fill (frames, smoothed), its target, the resampling ratio.
    public var stats: (fill: Double, target: Int, ratio: Double, underruns: Int, overflows: Int) {
        (Double(bitPattern: fillBits.load(ordering: .relaxed)), targetFrames.load(ordering: .relaxed), Double(bitPattern: ratioBits.load(ordering: .relaxed)),
         underruns.load(ordering: .relaxed), overflows.load(ordering: .relaxed))
    }
    public var framesWritten: Int { written.load(ordering: .acquiring) }
    /// Start over (call while the reader isn't running): it primes again from where the writer is.
    public func resetReader() {
        pos = Double(written.load(ordering: .acquiring)); readAt.store(Int(pos), ordering: .releasing)
        priming = true; avgFill = 0; integ = 0; maxBlock = 0
    }
}

/// The headphone output: its own engine on its own device, playing the ring.
public final class CueOutput {
    public let engine = AVAudioEngine()
    public let ring: CueRing
    public private(set) var deviceUID: String?
    private var node: AVAudioSourceNode?
    private var watch: NSObjectProtocol?
    private var restartPending = false
    /// Called (main queue) when the device went away and the output stopped.
    public var lost: (() -> Void)?
    let bufferFrames: UInt32 = 256

    public init(ring: CueRing) {
        self.ring = ring
        let fmt = AVAudioFormat(standardFormatWithSampleRate: sampleRate, channels: 2)!
        unowned(unsafe) let r = ring
        let node = AVAudioSourceNode(format: fmt) { [heartbeat] _, _, frameCount, abl -> OSStatus in
            heartbeat.beat()   // (the output's alive: OutputHeartbeat)
            let bufs = UnsafeMutableAudioBufferListPointer(abl)
            guard bufs.count >= 2, let l = bufs[0].mData?.assumingMemoryBound(to: Float.self),
                  let rr = bufs[1].mData?.assumingMemoryBound(to: Float.self) else { return noErr }
            r.read(l, rr, Int(frameCount))
            QuitFade.apply(&r.quitGain, Int(frameCount), l, rr)
            return noErr
        }
        self.node = node
        engine.attach(node); engine.connect(node, to: engine.mainMixerNode, format: fmt)
    }

    public var isRunning: Bool { engine.isRunning }
    public let heartbeat = OutputHeartbeat()

    /// About once a second: an output that stalled (OutputHeartbeat) started again on its device, or stopped (and
    /// `lost` called) if that's gone. True if either.
    public func checkOutput() -> Bool {
        guard let uid = deviceUID, let ms = heartbeat.stalled(engine) else { return false }
        let devs = listOutputDevices()
        engineLog("headphone output stalled for \(ms) ms")
        if devs.contains(where: { $0.uid == uid }) && start(deviceUID: uid, in: devs) { return true }
        stop(); lost?()
        return true
    }

    /// Play the ring on the device `uid`. False if it isn't connected or won't start. `devs`: a device list already
    /// made this pass (nil: list them now).
    @discardableResult
    public func start(deviceUID uid: String, in devs: [OutputDevice]? = nil) -> Bool {
        stop()
        guard setOutputDevice(engine, uid: uid, in: devs) else { return false }
        if let au = engine.outputNode.audioUnit {
            var frames = bufferFrames
            AudioUnitSetProperty(au, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, UInt32(MemoryLayout<UInt32>.size))
        }
        ring.resetReader()
        let t0 = DispatchTime.now()
        engine.prepare()
        do { try engine.start() } catch { engineLog("headphone output start failed in \(msSince(t0)) ms: \(error)"); return false }
        deviceUID = uid
        // the device changed under it (a reconnect, a sample rate change): back on the same device, or stop if it's
        // gone. (a switch can send several back to back: once, a moment later, if it's still stopped then)
        watch = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in
            guard let self, !self.restartPending else { return }
            self.restartPending = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in
                guard let self else { return }
                self.restartPending = false
                guard let uid = self.deviceUID, !self.engine.isRunning else { return }
                let t0 = DispatchTime.now(), devs = listOutputDevices()
                if devs.contains(where: { $0.uid == uid }) && self.start(deviceUID: uid, in: devs) {
                    engineLog("headphone output restarted after a configuration change in \(msSince(t0)) ms"); return
                }
                engineLog("headphone output: its device is gone or won't start after a configuration change (\(msSince(t0)) ms)")
                self.stop(); self.lost?()
            }
        }
        return true
    }

    public func stop() {
        if let w = watch { NotificationCenter.default.removeObserver(w); watch = nil }
        if engine.isRunning { engine.stop() }
        deviceUID = nil
    }
}
