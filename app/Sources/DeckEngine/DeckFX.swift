import Foundation
import Synchronization

/// A deck's effects (TWO / FOUR DECK): three slots in series, after the channel's EQ and filter knob and before its
/// fader. Each slot: an effect, two parameters (0…1, what they mean depends on the effect) and dry / wet (0…1). The
/// set is Mixxx's deck effects' (written here from the usual designs, not Mixxx's code): echo, reverb, flanger,
/// phaser, filter, bitcrusher, tremolo, autopan, distortion; bounce (a roll: djay's bounce loop) and vinyl stop. Tempo-based ones lock to the deck's beat grid. The
/// audio thread doesn't lock or allocate: every buffer is made up front.
public enum FXType: Int, CaseIterable, Sendable {
    case none = 0, echo, reverb, flanger, phaser, filter, bitcrusher, tremolo, autopan, distortion, bounce, vinylStop
}

public final class FXSlot: @unchecked Sendable {
    // ---- set from the main thread
    let typeBits = Atomic<Int>(0)
    let p1Bits = Atomic<UInt32>(Float(0.5).bitPattern), p2Bits = Atomic<UInt32>(Float(0.5).bitPattern), mixBits = Atomic<UInt32>(Float(0).bitPattern)
    let maskBits = Atomic<Int>(15)                         // the stems it's on: 1 drums, 2 bass, 4 other, 8 vocals
    public func set(type: FXType, p1: Float, p2: Float, mix: Float) {
        p1Bits.store(max(0, min(1, p1)).bitPattern, ordering: .relaxed); p2Bits.store(max(0, min(1, p2)).bitPattern, ordering: .relaxed)
        mixBits.store(max(0, min(1, mix)).bitPattern, ordering: .relaxed); typeBits.store(type.rawValue, ordering: .releasing)
    }
    /// Off, as the page turns it off (dry / wet to 0: it glides there; its type and settings stay).
    public func off() { mixBits.store(0, ordering: .releasing) }
    /// The stems it's on (bits: 1 drums, 2 bass, 4 other, 8 vocals; 15 all, the default). A song without stems: all.
    public func setStems(_ mask: Int) { maskBits.store(mask & 15, ordering: .releasing) }
    var mask: Int { maskBits.load(ordering: .acquiring) }
    /// (another instance of the same slot, for stems routed apart: its own state, the slot's settings)
    let paramsFrom: FXSlot?
    var usedTick = -10                                     // (audio thread: the deck's block it last ran in)

    // ---- audio thread
    /// Echo runs post-fader (after the channel fader and crossfader): pulling the fader down leaves its repeats ringing out
    var postFader: Bool { (paramsFrom ?? self).typeBits.load(ordering: .relaxed) == FXType.echo.rawValue }
    /// For the effects that add to the dry (echo, reverb): the dry's level at dry / wet `m`: whole up to half way, then
    /// down to none at full wet (only the effect)
    @inline(__always) static func dryOf(_ m: Float) -> Float { min(1, 2 * (1 - m)) }
    /// Back to silence (an instance taken up again after a while: no stale tail)
    func reset() { clear(); mixNow = 0 }
    var type = FXType.none, mixNow: Float = 0
    let sr: Float
    // echo / flanger / bounce / vinyl stop: a stereo delay line (6 s)
    let dCap: Int, dl: UnsafeMutablePointer<Float>, dr: UnsafeMutablePointer<Float>
    var dw = 0, delayNow: Float = 0
    // reverb (Freeverb: 8 combs and 4 allpasses a side)
    static let combT = [1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617], apT = [556, 441, 341, 225]
    var combs: [UnsafeMutablePointer<Float>] = [], combLen: [Int] = [], combIdx: [Int] = [], combStore: [Float] = []
    var aps: [UnsafeMutablePointer<Float>] = [], apLen: [Int] = [], apIdx: [Int] = []
    // phaser: 6 allpass stages a side; filter: a state-variable filter a side; tone: one-pole
    var phx = [Float](repeating: 0, count: 12), phy = [Float](repeating: 0, count: 12), phFb: (Float, Float) = (0, 0)
    var sv: (Float, Float, Float, Float) = (0, 0, 0, 0)   // (lowL, bandL, lowR, bandR)
    var tone: (Float, Float) = (0, 0)
    var hold: (Float, Float) = (0, 0), holdN = 0
    var phase = 0.0                                        // LFOs: 0…1 over their period, locked to the beat
    var bActive = false, bStart = 0, bPos = 0, bFull = false // bounce: on, where its loop starts in the delay line, how far in, a turn recorded
    var bWait = 0                                          // bounce: frames still to wait for the next beat (snapped forward)
    var vsActive = false, vsPos = 0.0, vsSpeed = 1.0         // vinyl stop: on, where it reads in the delay line, its speed
    var vsWritten = 0                                        // vinyl stop: frames recorded since it came on
    // echo's level cap: how loud the track is going in, before the fader (power over ~0.3 s; `capHeld` that, held, for
    // a deck that stops), the fader held (`capFader`: up with it, down over ~2 s), how loud what the echo puts out is
    // (the same ~0.3 s, before the cap), and the gain that keeps the one under the other
    var capIn: Float = 0, capHeld: Float = 0, capFader: Float = 0, capOut: Float = 0, capGain: Float = 1
    var capRef: Float { (capIn > capHeld * 1e-4 ? capIn : capHeld) * capFader * capFader }

    init(sampleRate: Double, paramsFrom: FXSlot? = nil) {
        self.paramsFrom = paramsFrom
        sr = Float(sampleRate)
        dCap = Int(sampleRate * 6)   // (6 s: a vinyl stop of 16 beats at 80 BPM falls 6 s behind)
        dl = .allocate(capacity: dCap); dl.initialize(repeating: 0, count: dCap)
        dr = .allocate(capacity: dCap); dr.initialize(repeating: 0, count: dCap)
        let k = sampleRate / 44100
        for side in 0..<2 {   // the right side a little longer (Freeverb's stereo spread)
            for t in FXSlot.combT { let n = Int(Double(t + 23 * side) * k); combs.append(.allocate(capacity: n)); combs.last!.initialize(repeating: 0, count: n); combLen.append(n); combIdx.append(0); combStore.append(0) }
            for t in FXSlot.apT { let n = Int(Double(t + 23 * side) * k); aps.append(.allocate(capacity: n)); aps.last!.initialize(repeating: 0, count: n); apLen.append(n); apIdx.append(0) }
        }
    }
    deinit { dl.deallocate(); dr.deallocate(); combs.forEach { $0.deallocate() }; aps.forEach { $0.deallocate() } }

    /// Clear the effect's memory (a new effect chosen: no tail of the last one).
    func clear() {
        dl.update(repeating: 0, count: dCap); dr.update(repeating: 0, count: dCap); dw = 0; delayNow = 0
        for (i, c) in combs.enumerated() { c.update(repeating: 0, count: combLen[i]); combStore[i] = 0 }
        for (i, a) in aps.enumerated() { a.update(repeating: 0, count: apLen[i]) }
        for i in 0..<12 { phx[i] = 0; phy[i] = 0 }; phFb = (0, 0); sv = (0, 0, 0, 0); tone = (0, 0); hold = (0, 0); holdN = 0
        bActive = false; bPos = 0; bFull = false; bWait = 0; vsActive = false; vsSpeed = 1
        capIn = 0; capHeld = 0; capFader = 0; capOut = 0; capGain = 1
    }
    /// Echo: the level going in (what it's kept under), followed while it's on and off alike. `v`: the fader's level
    /// on this sample (`x`, `y` are after it). The track's own loudness before the fader, followed as it goes (a
    /// quieter passage: the echo kept under it there too); the fader's held ~2 s, so pulled down (the echo is after
    /// it), the repeats ring out as before; the track stopping (its loudness gone at once): what it was, held
    @inline(__always) private func capTrack(_ x: Float, _ y: Float, _ v: Float) {
        let d = 1 - 1 / (2 * sr)
        if v > 1e-3 { capIn += (0.5 * (x * x + y * y) / (v * v) - capIn) * (1 / (0.3 * sr)) }   // (fader shut: as it was)
        capHeld = max(capIn, capHeld * d); capFader = max(v, capFader * d)
    }
    /// Echo: `x`, `y` (what it would put out) kept no louder than the track going in: loudness against loudness, both
    /// over ~0.3 s. Its repeats add to the dry (or at full wet stand in for it), and replay what had played: switched
    /// on, the deck got louder (the Rane: +2-3 dB as it came on; a song offline, +1.2 dB at half wet once settled,
    /// bursts of +7 dB at half wet and +12 at full where they fell in a quieter moment). The dry alone measures the
    /// same as what goes in, so it's never touched. Pulled down by the fader (it's after it), or the deck stopped, the
    /// repeats ring out as before (capTrack)
    @inline(__always) private func capped(_ x: Float, _ y: Float) -> (Float, Float) {
        capOut += (0.5 * (x * x + y * y) - capOut) * (1 / (0.3 * sr))
        let want: Float = capOut > capRef && capOut > 1e-10 ? sqrtf(capRef / capOut) : 1
        capGain += (want - capGain) * (want < capGain ? 1 / (0.01 * sr) : 1 / (0.3 * sr))
        return (x * capGain, y * capGain)
    }

    /// The effect over n frames of l / r in place. `beatFrames`: a beat, in output frames (at the deck's speed now);
    /// `beat`: where the deck is in beats at the block's start (the LFOs lock to it).
    /// `recL` / `recR`: what Bounce records (nil: what comes in; on a mixer's FX return, the deck's own output: the
    /// Rane may send nothing while its paddle is off, and Bounce plays what came before it was on).
    /// `fader`: the channel level on each frame, for an effect after it (Echo's level cap); nil: 1.
    func process(_ l: UnsafeMutablePointer<Float>, _ r: UnsafeMutablePointer<Float>, _ n: Int, beatFrames: Double, beat: Double,
                 recL: UnsafeMutablePointer<Float>? = nil, recR: UnsafeMutablePointer<Float>? = nil, fader: UnsafePointer<Float>? = nil) {
        let rl = recL ?? l, rr = recR ?? r
        let P = paramsFrom ?? self
        let t = FXType(rawValue: P.typeBits.load(ordering: .acquiring)) ?? .none
        if t != type { type = t; clear() }
        let p1 = Float(bitPattern: P.p1Bits.load(ordering: .relaxed)), p2 = Float(bitPattern: P.p2Bits.load(ordering: .relaxed))
        let mixTo = t == .none ? 0 : Float(bitPattern: P.mixBits.load(ordering: .relaxed))
        if mixNow == 0 && mixTo == 0 {
            if t == .bounce {   // (off, it still records: switched on, it starts from the grid line before)
                bActive = false
                for i in 0..<n { dl[dw] = rl[i]; dr[dw] = rr[i]; dw += 1; if dw >= dCap { dw = 0 } }
            } else if t == .echo {   // (off, it still records what plays: switched on at full wet, it echoes that out)
                for i in 0..<n { dl[dw] = l[i]; dr[dw] = r[i]; dw += 1; if dw >= dCap { dw = 0 }; capTrack(l[i], r[i], fader?[i] ?? 1) }
            }
            return
        }
        let glide: Float = 1 / (0.02 * sr)
        let bf = max(64, beatFrames)
        // musical lengths in beats, for the tempo-based effects (parameter 1 steps through them)
        let beatsOf = { (p: Float, steps: [Double]) -> Double in steps[min(steps.count - 1, Int(p * Float(steps.count)))] }
        switch t {
        case .none: for i in 0..<n { mixNow += (mixTo - mixNow) * glide; _ = i }   // (fading out what was there)
        case .echo:
            // delay: 1/8 … 2 beats; feedback up to 0.9; wet added to the dry, the dry and the input fading out over the
            // top half of dry / wet (full wet: an echo-out)
            let want = Float(min(Double(dCap - 2), beatsOf(p1, [0.125, 0.25, 0.375, 0.5, 0.75, 1, 1.5, 2]) * bf)), fb = p2 * 0.9
            if delayNow == 0 { delayNow = want }
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide; delayNow += (want - delayNow) * 0.0005
                let (el, er) = readDelay(delayNow)
                // over the top half of dry / wet the dry fades out and so does what goes in: full wet is an echo-out
                // (only the repeats of what had played, fading; it's after the fader, so they ring on with it down)
                let dry = FXSlot.dryOf(mixNow)
                capTrack(l[i], r[i], fader?[i] ?? 1)
                dl[dw] = l[i] * dry + er * fb; dr[dw] = r[i] * dry + el * fb   // (ping-pong: each side feeds the other)
                dw += 1; if dw >= dCap { dw = 0 }
                let (ol, or_) = capped(l[i] * dry + el * mixNow, r[i] * dry + er * mixNow)
                l[i] = soft(ol); r[i] = soft(or_)
            }
        case .reverb:
            // Freeverb: room 0.7 … 0.98, damping 0 … 0.4; wet added to the dry, the dry fading out over the top half of
            // dry / wet (full wet: the reverb alone)
            let room = 0.7 + 0.28 * p1, damp = p2 * 0.4
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                let inp = (l[i] + r[i]) * 0.015
                var ol: Float = 0, or_: Float = 0
                for c in 0..<16 {
                    let buf = combs[c], j = combIdx[c], y = buf[j]
                    combStore[c] = y * (1 - damp) + combStore[c] * damp
                    buf[j] = inp + combStore[c] * room
                    combIdx[c] = j + 1 == combLen[c] ? 0 : j + 1
                    if c < 8 { ol += y } else { or_ += y }
                }
                for a in 0..<8 {
                    let buf = aps[a], j = apIdx[a], b = buf[j], x = a < 4 ? ol : or_
                    let y = b - x; buf[j] = x + b * 0.5
                    apIdx[a] = j + 1 == apLen[a] ? 0 : j + 1
                    if a < 4 { ol = y } else { or_ = y }
                }
                let dry = FXSlot.dryOf(mixNow)
                l[i] = soft(l[i] * dry + ol * 1.2 * mixNow); r[i] = soft(r[i] * dry + or_ * 1.2 * mixNow)
            }
        case .flanger:
            // a 0.5 … 5.5 ms delay swept by a beat-locked LFO (¼ … 8 beats), depth (and feedback) with p2
            let period = beatsOf(p1, [0.25, 0.5, 1, 2, 4, 8]) * Double(bf), depth = p2
            phase = (beat / (period / Double(bf))).truncatingRemainder(dividingBy: 1)
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                phase += 1 / period; if phase >= 1 { phase -= 1 }
                let d = (0.0005 + 0.005 * Float(0.5 + 0.5 * sin(2 * .pi * phase)) * depth) * sr
                let (el, er) = readDelay(d)
                dl[dw] = l[i] + el * 0.6 * depth; dr[dw] = r[i] + er * 0.6 * depth
                dw += 1; if dw >= dCap { dw = 0 }
                let wl = 0.5 * (l[i] + el), wr = 0.5 * (r[i] + er)
                l[i] += (wl - l[i]) * mixNow; r[i] += (wr - r[i]) * mixNow
            }
        case .phaser:
            // 6 allpass stages swept 200 Hz … 3 kHz by a beat-locked LFO (¼ … 8 beats); depth: the sweep and feedback
            let period = beatsOf(p1, [0.25, 0.5, 1, 2, 4, 8]) * Double(bf), depth = p2
            phase = (beat / (period / Double(bf))).truncatingRemainder(dividingBy: 1)
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                phase += 1 / period; if phase >= 1 { phase -= 1 }
                let f = 200 * powf(15, Float(0.5 + 0.5 * sin(2 * .pi * phase)) * (0.3 + 0.7 * depth))
                let w = tanf(.pi * f / sr), a = (w - 1) / (w + 1)
                var xl = l[i] + phFb.0 * 0.6 * depth, xr = r[i] + phFb.1 * 0.6 * depth
                for s in 0..<6 {
                    let yl = a * xl + phx[s] - a * phy[s]; phx[s] = xl; phy[s] = yl; xl = yl
                    let yr = a * xr + phx[6 + s] - a * phy[6 + s]; phx[6 + s] = xr; phy[6 + s] = yr; xr = yr
                }
                phFb = (xl, xr)
                let wl = 0.5 * (l[i] + xl), wr = 0.5 * (r[i] + xr)
                l[i] += (wl - l[i]) * mixNow; r[i] += (wr - r[i]) * mixNow
            }
        case .filter:
            // p1: low-pass (below the middle) … high-pass (above), as the channel's filter knob; p2: resonance
            let k = p1 * 2 - 1, hp = k > 0, a = abs(k)
            let fc = hp ? 20 * powf(1000, a) : 20000 * powf(0.001, a)
            // (q held under the filter's limit of stability, 2/f - f/2: past it, with no resonance and the cutoff high,
            // it grew without bound within ~140 samples)
            let f = 2 * sinf(.pi * min(fc, sr * 0.2) / sr), q = min(1 / (0.6 + max(0, p2) * 6), 0.95 * (2 / f - f / 2))
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                // Chamberlin state-variable filter, a side
                var low = sv.0 + f * sv.1, high = l[i] - low - q * sv.1, band = f * high + sv.1
                sv.0 = low; sv.1 = band
                let yl = a < 0.02 ? l[i] : hp ? high : low
                low = sv.2 + f * sv.3; high = r[i] - low - q * sv.3; band = f * high + sv.3
                sv.2 = low; sv.3 = band
                let yr = a < 0.02 ? r[i] : hp ? high : low
                l[i] += (yl - l[i]) * mixNow; r[i] += (yr - r[i]) * mixNow
            }
        case .bitcrusher:
            // p1: bits 16 … 2; p2: hold each sample 1 … 32 frames (a lower sample rate)
            let steps = powf(2, 16 - p1 * 14), every = 1 + Int(p2 * 31)
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                if holdN <= 0 { hold = ((l[i] * steps).rounded() / steps, (r[i] * steps).rounded() / steps); holdN = every }
                holdN -= 1
                l[i] += (hold.0 - l[i]) * mixNow; r[i] += (hold.1 - r[i]) * mixNow
            }
        case .tremolo, .autopan:
            // the level (tremolo) or the side (autopan) swung by a beat-locked LFO (1/8 … 2 beats); p2: how far
            let period = beatsOf(p1, [0.125, 0.25, 0.5, 1, 2]) * Double(bf), depth = p2
            phase = (beat / (period / Double(bf))).truncatingRemainder(dividingBy: 1)
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                phase += 1 / period; if phase >= 1 { phase -= 1 }
                let s = Float(sin(2 * .pi * phase))
                var gl: Float, gr: Float
                if t == .tremolo { gl = 1 - depth * (0.5 - 0.5 * s); gr = gl }
                else { let pan = s * depth; gl = min(1, 1 - pan); gr = min(1, 1 + pan) }
                l[i] += (l[i] * gl - l[i]) * mixNow; r[i] += (r[i] * gr - r[i]) * mixNow
            }
        case .bounce:
            // a roll: 1/16 … 2 beats (p1) of what came in, round and round while it's on (the first turn recorded as it
            // plays, then held); a new length: the loop from the same start. Where it starts (p2, the page's Beat
            // Lock): on, the nearest beat (in the first half of a beat, that beat, just heard: from what it recorded
            // while off; in the second half, dry till the next beat, then from it); off, the moment it comes on. Off,
            // it's dry again (the 20 ms glide covers the jumps)
            let lenB = beatsOf(p1, [0.0625, 0.125, 0.25, 0.5, 1, 2]), len = max(32, min(dCap / 2, Int(lenB * Double(bf))))
            if !bActive && mixTo > 0 {
                bPos = 0; bFull = false; bActive = true; bWait = 0; bStart = dw
                if p2 >= 0.5 {
                    let frac = beat - beat.rounded(.down)
                    if frac < 0.5 { bStart = (dw - min(dCap / 2, Int(frac * Double(bf))) + dCap) % dCap }
                    else { bWait = max(1, Int((1 - frac) * Double(bf))) }
                }
            }
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                if bActive && bWait > 0 {   // (snapped to the next beat: dry till then, recording)
                    bWait -= 1; if bWait == 0 { bStart = dw }
                    if bWait > 0 { dl[dw] = rl[i]; dr[dw] = rr[i]; dw += 1; if dw >= dCap { dw = 0 }; continue }
                }
                if !bActive || !bFull { dl[dw] = rl[i]; dr[dw] = rr[i]; dw += 1; if dw >= dCap { dw = 0 } }
                guard bActive else { continue }
                if bPos >= len { bPos = 0; bFull = true }
                let j = (bStart + bPos) % dCap; bPos += 1
                l[i] += (dl[j] - l[i]) * mixNow; r[i] += (dr[j] - r[i]) * mixNow
            }
            if mixTo == 0 && mixNow < 1e-4 { mixNow = 0; bActive = false; bWait = 0 }
        case .vinylStop:
            // a record braked to a halt: what comes in, read back slowing steadily from its own speed to none over
            // 1/4 … 16 beats (p1), its pitch falling with it, then silence till it's off. The deck plays on under it
            // (off, it's where it would have been). Read from the delay line, never ahead of what's written; it reads
            // half a stop's length of audio in all, so it records that much and no more (nothing it still needs is
            // written over), and a stop is at most twice what the line holds (16 beats: down to 80 BPM)
            let beatsLen = beatsOf(p1, [0.25, 0.5, 1, 2, 4, 8, 16])
            let frames = min(beatsLen * Double(bf), 2 * Double(dCap - 2048)), dec = 1 / max(64, frames)
            if !vsActive && mixTo > 0 { vsActive = true; vsPos = Double(dw); vsSpeed = 1; vsWritten = 0 }
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                if !vsActive || vsWritten < dCap - 1024 { dl[dw] = l[i]; dr[dw] = r[i]; dw += 1; if dw >= dCap { dw = 0 }; if vsActive { vsWritten += 1 } }
                guard vsActive else { continue }
                var wl: Float = 0, wr: Float = 0
                if vsSpeed > 0 {
                    let i0 = Int(vsPos), f = Float(vsPos - Double(i0)), i1 = i0 + 1 == dCap ? 0 : i0 + 1
                    wl = dl[i0] + (dl[i1] - dl[i0]) * f; wr = dr[i0] + (dr[i1] - dr[i0]) * f
                    vsPos += vsSpeed; if vsPos >= Double(dCap) { vsPos -= Double(dCap) }
                    vsSpeed = max(0, vsSpeed - dec)
                }
                l[i] += (wl - l[i]) * mixNow; r[i] += (wr - r[i]) * mixNow
            }
            if mixTo == 0 && mixNow < 1e-4 { mixNow = 0; vsActive = false }
        case .distortion:
            // p1: drive (1 … 20×, soft clipped, level kept); p2: tone (dark … bright)
            let drive = 1 + p1 * 19, norm = 1 / tanhf(drive), c = 0.05 + 0.95 * p2 * p2
            for i in 0..<n {
                mixNow += (mixTo - mixNow) * glide
                let xl = tanhf(l[i] * drive) * norm * 0.7, xr = tanhf(r[i] * drive) * norm * 0.7
                tone.0 += (xl - tone.0) * c; tone.1 += (xr - tone.1) * c
                l[i] += (tone.0 - l[i]) * mixNow; r[i] += (tone.1 - r[i]) * mixNow
            }
        }
    }

    /// The delay line `d` frames back (between frames).
    @inline(__always) private func readDelay(_ d: Float) -> (Float, Float) {
        var p = Float(dw) - max(1, d); if p < 0 { p += Float(dCap) }
        if !(p < Float(dCap)) { p = 0 }   // (rounding can land it on the line's length: one past its end)
        let i = max(0, Int(p)), f = p - Float(i), j = i + 1 >= dCap ? 0 : i + 1
        return (dl[i] + (dl[j] - dl[i]) * f, dr[i] + (dr[j] - dr[i]) * f)
    }

    /// Echo and reverb add to the dry, so their build-up can pass full scale: above 0.8 it bends smoothly toward 1
    @inline(__always) private func soft(_ x: Float) -> Float {
        let a = abs(x); if a <= 0.8 { return x }
        return (x < 0 ? -1 : 1) * (0.8 + 0.2 * tanhf((a - 0.8) / 0.2))
    }
}
