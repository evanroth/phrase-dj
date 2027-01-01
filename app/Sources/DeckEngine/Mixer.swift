import AVFoundation
import QuartzCore
import CStretch

/// Stem groups for transitions: vocals, drums, and other + bass (they move together).
public enum Group: Int, CaseIterable, Sendable { case vocals = 0, drums = 1, otherBass = 2 }

/// One beat-timed step for a deck, at a frame of that deck's own audio (so it lands on its own grid).
public enum Action: Sendable {
    case gain(Group, Float, rampFrames: Int)      // ramp a group's level (≤ 441 frames = 10 ms for a swap)
    /// Continue at another frame (e.g. the start of a verse). `fadeIn` > 0: what it lands on comes in over that many
    /// frames (an S-curve from silence), and what it left fades out over ~3 ms, so a jump back isn't a hard cut.
    case jump(to: Int, fadeIn: Int = 0)
    case loop(start: Int, end: Int)               // loop while playing (crossing the end goes back to the start)
    case loopOff
    case echoOut(Group, delayFrames: Int, feedback: Float, repeats: Int = 8)  // the group cuts here; its last `delayFrames` repeat and fade, gone after `repeats`
    /// The 4-stem view: bass (0) or other (1) alone cuts here and echoes out (inside the other + bass group).
    case partEcho(Int, delayFrames: Int, feedback: Float, repeats: Int = 8)
    /// The 4-stem view: bass's (0) or other's (1) own level from here (as `setParts`; it glides over 10 ms).
    case part(Int, Float)
    /// A filter sweep on a group (12 dB/oct, exponential in frequency over `frames`). `bypassAtEnd`: the filter
    /// switches off when the sweep is done (a sweep in, ending open); otherwise it holds there (a sweep out).
    case sweep(Group, highPass: Bool, from: Float, to: Float, frames: Int, bypassAtEnd: Bool)
    /// Change key by `semitones` from the track's own (tempo and grid untouched), from this frame on.
    case key(KeyPart, Float)
    case stop
    /// A hot cue pressed near a grid line (Beat lock, a playing deck): heard from `to` at once, moved by how far what's
    /// heard is from the nearest line of the grid (every `every` beats from beat `base`), so `to`'s beat falls where
    /// that line does: pressed a moment late, it comes in on the beat less those few ms of the cue; a moment early, with
    /// that much of what's before it. (`Deck.inPhase`; sent with `now`. Scheduled, it lands there without the priming)
    case jumpInPhase(to: Int, every: Int, base: Int)
}

/// What a key change applies to: the music (drums + other + bass), the vocals, or both.
public enum KeyPart: Sendable { case music, vocals, all }

/// A stereo biquad (RBJ high- / low-pass) whose cutoff sweeps; audio thread only.
struct Sweep {
    var mode = 0                      // 0 off, 1 high-pass, 2 low-pass
    var f0: Float = 1000, f1: Float = 1000, len = 1, pos = 0, bypassAtEnd = false
    var b0: Float = 1, b1: Float = 0, b2: Float = 0, a1: Float = 0, a2: Float = 0
    var xl1: Float = 0, xl2: Float = 0, yl1: Float = 0, yl2: Float = 0, xr1: Float = 0, xr2: Float = 0, yr1: Float = 0, yr2: Float = 0

    mutating func start(highPass: Bool, from: Float, to: Float, frames: Int, bypassAtEnd b: Bool) {
        if mode == 0 { xl1 = 0; xl2 = 0; yl1 = 0; yl2 = 0; xr1 = 0; xr2 = 0; yr1 = 0; yr2 = 0 }
        mode = highPass ? 1 : 2; f0 = max(20, from); f1 = max(20, to); len = max(1, frames); pos = 0; bypassAtEnd = b
    }
    mutating func coefs(_ f: Float) {
        let w = 2 * Float.pi * min(max(f, 20), Float(sampleRate) * 0.45) / Float(sampleRate)
        let c = cosf(w), alpha = sinf(w) / (2 * 0.8), a0 = 1 + alpha
        if mode == 1 { b0 = (1 + c) / 2; b1 = -(1 + c); b2 = (1 + c) / 2 } else { b0 = (1 - c) / 2; b1 = 1 - c; b2 = (1 - c) / 2 }
        b0 /= a0; b1 /= a0; b2 /= a0; a1 = -2 * c / a0; a2 = (1 - alpha) / a0
    }
    @inline(__always) mutating func process(_ l: inout Float, _ r: inout Float) {
        if mode == 0 { return }
        if pos <= len && pos & 31 == 0 { coefs(f0 * powf(f1 / f0, Float(pos) / Float(len))) }
        pos += 1
        if pos > len && bypassAtEnd { mode = 0; return }
        let yl = b0 * l + b1 * xl1 + b2 * xl2 - a1 * yl1 - a2 * yl2; xl2 = xl1; xl1 = l; yl2 = yl1; yl1 = yl; l = yl
        let yr = b0 * r + b1 * xr1 + b2 * xr2 - a1 * yr1 - a2 * yr2; xr2 = xr1; xr1 = r; yr2 = yr1; yr1 = yr; r = yr
    }
}

/// A group's transition effects: its echo (a ring of its recent audio, replayed with feedback) and its filter.
struct GroupFX {
    var echoActive = false, echoDelay = 0, echoFeedback: Float = 0, echoLevel: Float = 0, echoFade: Float = 1
    var filter = Sweep()
}

/// A stereo biquad with fixed or occasionally recomputed coefficients (RBJ); audio thread only.
struct Biquad {
    var b0: Float = 1, b1: Float = 0, b2: Float = 0, a1: Float = 0, a2: Float = 0
    var xl1: Float = 0, xl2: Float = 0, yl1: Float = 0, yl2: Float = 0, xr1: Float = 0, xr2: Float = 0, yr1: Float = 0, yr2: Float = 0
    mutating func set(highPass: Bool, f: Float, q: Float) {
        let w = 2 * Float.pi * min(max(f, 20), Float(sampleRate) * 0.45) / Float(sampleRate)
        let c = cosf(w), alpha = sinf(w) / (2 * q), a0 = 1 + alpha
        if highPass { b0 = (1 + c) / 2; b1 = -(1 + c); b2 = (1 + c) / 2 } else { b0 = (1 - c) / 2; b1 = 1 - c; b2 = (1 - c) / 2 }
        b0 /= a0; b1 /= a0; b2 /= a0; a1 = -2 * c / a0; a2 = (1 - alpha) / a0
    }
    mutating func clear() { xl1 = 0; xl2 = 0; yl1 = 0; yl2 = 0; xr1 = 0; xr2 = 0; yr1 = 0; yr2 = 0 }
    @inline(__always) mutating func process(_ l: Float, _ r: Float) -> (Float, Float) {
        let yl = b0 * l + b1 * xl1 + b2 * xl2 - a1 * yl1 - a2 * yl2; xl2 = xl1; xl1 = l; yl2 = yl1; yl1 = yl
        let yr = b0 * r + b1 * xr1 + b2 * xr2 - a1 * yr1 - a2 * yr2; xr2 = xr1; xr1 = r; yr2 = yr1; yr1 = yr
        return (yl, yr)
    }
}

/// A deck's channel strip for live mixing (two-deck mode), after the stretchers: a DJ-style 3-band EQ, a one-knob
/// filter (left: low-pass, right: high-pass, centre: off) and the channel level. At its defaults it changes nothing.
/// The EQ is a 3-way Linkwitz-Riley (24 dB/oct) split at 250 Hz and 2.5 kHz, the low band through the 2.5 kHz
/// crossover's all-pass so the three add back up flat. That all-pass shifts the phase a little, so the EQ crossfades
/// in only while a band is off 1, and out again once all three are back (the Auto-DJ never hears it).
struct Strip {
    var lp1 = Biquad(), lp2 = Biquad(), hp1 = Biquad(), hp2 = Biquad()          // 250 Hz: low | the rest
    var mlp1 = Biquad(), mlp2 = Biquad(), mhp1 = Biquad(), mhp2 = Biquad()      // 2.5 kHz on the rest: mid | high
    var alp1 = Biquad(), alp2 = Biquad(), ahp1 = Biquad(), ahp2 = Biquad()      // 2.5 kHz on the low band: all-pass
    var knob = Biquad()
    var knob2 = Biquad()                     // (the filter knob's second stage: 24 dB/oct)
    var knobFade: Float = 1                   // (its level: down to 0 at either end)
    var eq: (Float, Float, Float) = (1, 1, 1), eqMix: Float = 0, vol: Float = 1, cut: Float = 1, knobNow: Float = 0, knobOn = false
    init() {
        lp1.set(highPass: false, f: 250, q: 0.7071); lp2 = lp1; hp1.set(highPass: true, f: 250, q: 0.7071); hp2 = hp1
        mlp1.set(highPass: false, f: 2500, q: 0.7071); mlp2 = mlp1; mhp1.set(highPass: true, f: 2500, q: 0.7071); mhp2 = mhp1
        alp1 = mlp1; alp2 = mlp1; ahp1 = mhp1; ahp2 = mhp1
    }
    /// One stereo frame through the crossovers: (low, mid, high), each pair L / R.
    @inline(__always) mutating func split(_ x: Float, _ y: Float) -> (Float, Float, Float, Float, Float, Float) {
        let (a, b) = lp1.process(x, y), (lo0l, lo0r) = lp2.process(a, b)
        let (c, d) = hp1.process(x, y), (rl, rr) = hp2.process(c, d)
        let (e, f) = mlp1.process(rl, rr), (ml, mr) = mlp2.process(e, f)
        let (g, h) = mhp1.process(rl, rr), (hl, hr) = mhp2.process(g, h)
        let (i, j) = alp1.process(lo0l, lo0r), (k1, k2) = alp2.process(i, j)
        let (m, n) = ahp1.process(lo0l, lo0r), (o1, o2) = ahp2.process(m, n)
        return (k1 + o1, k2 + o2, ml, mr, hl, hr)
    }
}

/// A deck: decoded stems, a playhead, group levels, loops, jumps, a vocal echo, and a time-stretcher
/// (Signalsmith, keylock) so it can play at any rate. The render path doesn't lock or allocate.
/// A flag the audio thread raises for the length of a callback (see Deck.mixerBusy)
final class RenderFlag: Sendable { let on = Atomic<Bool>(false) }

public final class Deck: @unchecked Sendable, LivePlayhead {
    // ---- set up off the audio thread (load), read by the audio thread afterwards
    public private(set) var frames = 0
    public private(set) var beatFrames: [Double] = []   // this deck's grid, in frames
    /// Its bars (two-deck mode's bar sync): the index of a downbeat and the beats in a bar (0: unknown). Main thread.
    public var downbeat = 0, beatsPerBar = 0
    var stem: (UnsafeMutablePointer<Float>?, UnsafeMutablePointer<Float>?, UnsafeMutablePointer<Float>?, UnsafeMutablePointer<Float>?) = (nil, nil, nil, nil)
    var mix: UnsafeMutablePointer<Float>?
    var stemEnd = 0, mixEnd = 0, hasStems = false
    /// Live stems (LiveStems.swift): ready a block at a time. Where a block isn't, the mix plays (on the other lane, as a
    /// song without stems), cross-faded in ~5 ms either way (`liveBlend`, audio thread). nil: a STEM file's, all ready.
    var liveReady: UnsafeMutablePointer<Atomic<UInt8>>?
    var liveBlend: Float = 0, liveNext = Int.min                 // (and the frame it expects next: another means a jump)
    /// The song's live stems, if that's what it has (main thread).
    public private(set) var live: LiveStems?
    private var keep: [PCM] = []
    /// The track's audio as loaded (shared with another deck or the single player when a song moves between modes).
    public private(set) var audio: (mix: PCM?, stems: [PCM]?) = (nil, nil)
    /// Its grid, in seconds.
    public var beats: [Double] { beatFrames.map { $0 / sampleRate } }
    // each stem its own stretcher ("lanes": 0 drums, 1 bass, 2 other, and a song without stems; 3 the vocals, so they can
    // keep their key), so the effects can be on some stems and not others (FXSlot.setStems)
    let stretches: [OpaquePointer]
    var stretch: OpaquePointer { stretches[0] }              // (any one: they all have the same latency)
    public let inputLatency: Int, outputLatency: Int

    // ---- shared with the main thread
    let ready = Atomic<Bool>(false)
    let inRender = Atomic<Bool>(false)                       // the audio thread in this deck's render (load waits it out)
    /// The mixer's "in its callback" flag (nil: a deck on its own). The mixer reads every deck's grid through its
    /// callback, outside `inRender`: a load waits this out too, and the grid helpers pass a deck by that isn't `ready`
    var mixerBusy: RenderFlag?
    let keyMusic = Atomic<UInt32>(Float(0).bitPattern), keyVocals = Atomic<UInt32>(Float(0).bitPattern)   // semitones
    let playing = Atomic<Bool>(false)
    let pos = Atomic<Int>(0)                 // next source frame to feed the stretcher
    let primeOnPlay = Atomic<Bool>(false)    // the stretcher is empty or holds audio from elsewhere (reset, or moved while stopped)
    let primeScratch = Atomic<Bool>(false)   // … because the record was let go (every deck primes then: no gap after a scratch)
    /// Stopped, where its position stands against what's heard when it plays: on (put there: a seek, a load, the record
    /// let go or come to rest) `inputLatency` ahead, the stretcher primed from there on play; off (paused while playing:
    /// the stretcher still holds what comes next) `heardLag` ahead. One way to say a stopped deck's place (`heardFrame`),
    /// so the page draws it, the hand takes hold of it and it plays on from exactly there (scratched, let go, PLAY: it
    /// was drawn and heard a stretcher's delay apart, and jumped)
    let restPrimed = Atomic<Bool>(true)
    let target0 = Atomic<UInt32>(Float(1).bitPattern), target1 = Atomic<UInt32>(Float(1).bitPattern), target2 = Atomic<UInt32>(Float(1).bitPattern)
    let ramp0 = Atomic<Int>(441), ramp1 = Atomic<Int>(441), ramp2 = Atomic<Int>(441)
    let trimTarget = Atomic<UInt32>(Float(1).bitPattern)   // the track's level trim (auto gain), on everything it plays
    /// Scratching: while on, the deck plays wherever your hand holds the record (`scratchTarget`, frames), at the speed
    /// it moves there, forwards or backwards, its pitch with it (as vinyl does; no time-stretch), stopped or not.
    public let scratching = Atomic<Bool>(false)
    /// Let go with a throw (asked as scratching turns off): 0 no, 1 coast to a stop, 2 coast back into playing.
    let coastReq = Atomic<Int>(0)
    /// A vinyl stop (1: the record slows to a halt over `vinylSecs`) or start (2: from a halt up to speed), asked of
    /// the audio thread.
    let vinylReq = Atomic<Int>(0), vinylSecs = Atomic<UInt64>(0.5.bitPattern)
    /// The scratch's feel: how softly the record follows the hand (s; tight 0.005 … loose 0.06; Settings).
    public let scratchSoft = Atomic<UInt64>(0.03.bitPattern)
    /// The 4-stem view (Settings): bass and other each have their own level by hand, inside the other + bass group
    /// (whose level the Auto-DJ / MASHUP moves). 1 and 1 in the 3-stem view.
    let bassTarget = Atomic<UInt32>(Float(1).bitPattern), otherTarget = Atomic<UInt32>(Float(1).bitPattern)
    // live mixing (two-deck mode): channel level, EQ low / mid / high (linear gains), filter knob (-1 … 1)
    let volTarget = Atomic<UInt32>(Float(1).bitPattern)
    /// The crossfader's share of the level when a controller's crossfader works it directly (the Kontrol S3:
    /// KontrolS3.swift), × the level; it moves in 1 ms (the level's 20 ms glide is too slow to cut a scratch)
    let cutTarget = Atomic<UInt32>(Float(1).bitPattern)
    let eqLo = Atomic<UInt32>(Float(1).bitPattern), eqMid = Atomic<UInt32>(Float(1).bitPattern), eqHi = Atomic<UInt32>(Float(1).bitPattern)
    let knobTarget = Atomic<UInt32>(Float(0).bitPattern)
    /// The loudest sample since the meter was last read (after EQ and filter, before the channel level).
    public let meterPeak = Atomic<UInt32>(0)
    /// Its average level since last read (the mean of |sample|, both sides), for a VU meter's bar (as Mixxx's).
    public let meterAvg = AvgMeter()
    /// Headphone cue: this deck goes to the headphones, as it sounds before its fader (EQ, filter and stems apply).
    public let cueOn = Atomic<Bool>(false)
    // the mixer's per-deck speeds (set by the mixer, read anywhere): the speed set by hand (two- / four-deck modes) and
    // the speed it played its last block at; sync (those modes): it follows the master, `syncMul` of its beats per master beat
    let keyLock = Atomic<Bool>(true)   // off: the key moves with the speed, as on a record
    let pitchBits = Atomic<UInt64>(1.0.bitPattern), rateBits = Atomic<UInt64>(1.0.bitPattern)
    let syncOn = Atomic<Bool>(false), syncMulBits = Atomic<UInt64>(1.0.bitPattern)
    /// Plays on its own (the AUTO-MODE scratch deck): its own speed, never following the Auto-DJ's tempo, never stopped by it.
    public let independent = Atomic<Bool>(false)
    /// Half / double tempo: where its beats fall against the master's (follower beat − mul × master beat, less whole
    /// beats). 0 at one-to-one; at half tempo a follower may sit on the master's odd beats (½), and the lock keeps it there
    public let followFracBits = Atomic<UInt64>(0.0.bitPattern)
    // actions to apply at the start of the next block, whatever is queued for later (a loop set while a jump waits)
    private var nowAction = [Action](repeating: .stop, count: 32)
    let nowHead = Atomic<Int>(0), nowTail = Atomic<Int>(0)
    // scheduled actions: a single-producer / single-consumer ring of (frame, action)
    static let ringSize = 256
    private var ringFrame = [Int](repeating: 0, count: ringSize)
    private var ringAction = [Action](repeating: .stop, count: ringSize)
    let ringHead = Atomic<Int>(0), ringTail = Atomic<Int>(0)   // producer writes at head, consumer reads at tail
    public let actionsFired = Atomic<Int>(0)
    public let lastActionFrame = Atomic<Int>(-1)

    // ---- audio-thread-only
    var gainNow: (Float, Float, Float) = (1, 1, 1)
    var gainStep: (Float, Float, Float) = (0, 0, 0)
    var gainLast: (Float, Float, Float) = (1, 1, 1)          // the target each step was worked out for
    var trimNow: Float = 1                                   // glides to trimTarget (~50 ms), so a change never clicks
    var bassNow: Float = 1, otherNow: Float = 1              // the 4-stem view's parts (glide ~10 ms to their targets)
    // scratching (audio thread): where the record is under your hand and how fast it's moving (frames per output frame)
    var scratchPos = 0.0, scratchVel = 0.0, wasScratching = false, scratchWrote = -1
    var coasting = false, coastPlay = false                  // let go with a throw: the record coasting (audio thread)
    let coastingOn = Atomic<Bool>(false)                     // coasting on into play (reported as playing)
    let transportReq = Atomic<Int>(0)                        // play (2) / pause (1) pressed: taken over by a coast under way
    let primeReq = Atomic<Bool>(false)                       // play(primed:): the stretcher filled from where it stands, first
    let primeJump = Atomic<Bool>(false)                      // jumpNow: the stretcher filled from where it lands
    let seekReq = Atomic<Int>(Int.min)                       // a stopped deck put here: ends a coast to a halt (audio thread; Int.min: none, as places before the song's start are negative)
    /// Read directly (scratched, thrown, a vinyl stop or start): its speed now (source frames per output frame); NaN
    /// while it plays through the stretcher or rests. The pages carry the waveform on between reports at it.
    let directSpeed = Atomic<UInt64>(Double.nan.bitPattern)
    public var direct: Double? { let v = Double(bitPattern: directSpeed.load(ordering: .relaxed)); return v.isNaN ? nil : v }
    /// AUTO-MODE's scratch deck: at the set's tempo (its own beat length against the master's tempo now, the nearest of
    /// half / same / double), never pulled into phase: where its beats fall is the DJ's
    public let matchTempo = Atomic<Bool>(false)
    var coastStep = 0.0                                      // > 0: a vinyl stop / start: the speed changes by this much a frame (linear)
    /// The stretcher's whole delay (in + out): what's heard is this far behind where it reads. Scratching, coasting,
    /// a vinyl stop or start read the audio directly, so they start from (and report) what's heard.
    var heardLag: Int { inputLatency + outputLatency }
    // following the hand: the speed now, the hand's last position and speed, frames since they came, which one it was
    var scRate = 0.0, scClock = 0.0, scStart = 0.0
    /// A hot cue (a seek, a beat jump) while the hand holds the record: the record is put there under the hand, which
    /// carries on scratching from there (`moveRecord`; heard frames, Int.min: none). Before, the scratch read only the
    /// hand's path: a seek was written over the next block and a jump waited, played when the record was let go.
    let moveReq = Atomic<Int>(Int.min)
    var handShift = 0.0                                      // (audio thread: added to the hand's path since then)
    /// Where a scratch begins, set by `hold(at:)` (heard frames; NaN: where the deck is, as the audio thread works it out)
    let scratchFrom = Atomic<UInt64>(Double.nan.bitPattern)
    /// PLAY or SYNC with a hand on the record (`Mixer.alignOnLetGo`): the deck is lined up with its partner's beat only
    /// once the record is let go, so the record stays under the hand meanwhile (1: the nearest beat, 2: the same beat
    /// of the bar too; 0: none). Taken at the let-go; a load clears it.
    let alignLetGo = Atomic<Int>(0)
    /// (the Mixer's, at that let-go, on the audio thread: where the record let go plays on from (heard frames), nil
    /// to play on from where the hand left it)
    var letGoTarget: ((Double, Bool) -> Double?)?
    /// (the log: each such let-go, and how far it moved the record, beats: 0 if it was close enough for the lock to ease in)
    /// A hot cue / CUE preview playing on a synced deck (or on the master of one): its tempo follows, its beat doesn't
    /// (it plays from the cue as it stands), until the cue's let go and it's lined up (`Mixer.setPhaseFree`). Decks
    /// following it hold their tempo meanwhile too, rather than chase its beat.
    public let phaseFree = Atomic<Bool>(false)
    public let letGoAligns = Atomic<Int>(0), letGoMoved = Atomic<UInt64>(0.0.bitPattern)
    /// (the log: the last .jumpInPhase's distance from its grid line, beats: + after the line, − before it)
    public let inPhaseOff = Atomic<UInt64>(0.0.bitPattern), inPhaseJumps = Atomic<Int>(0)
    /// The hand's path while scratching: (host time s, frame) of each move, a ring one thread writes (the main thread,
    /// or the controller's MIDI thread) and the audio thread reads (no locks). Big enough for `scratchDelay` of a
    /// platter's moves (the Rane sends ~2000 a second turning at speed, more scratching: 64 held under 30 ms of them,
    /// and the record followed where the path was 30 ms ago, not 50, in jumps).
    static let handCap = 2048
    let handT = UnsafeMutablePointer<Double>.allocate(capacity: Deck.handCap), handF = UnsafeMutablePointer<Double>.allocate(capacity: Deck.handCap)
    let handW = Atomic<Int>(0)
    /// This scratch is a controller's platter (`scratch(_:from:platter:)`): its moves come steadily and timed by the
    /// MIDI driver, so a short jitter buffer (`platterDelay`) and a tight feel (at most `platterSoft`) are enough;
    /// the page's 50 ms and the Settings feel (~30 ms) put ~100 ms between the hand and the sound.
    let platter = Atomic<Bool>(false)
    public static let platterDelay = 0.012, platterSoft = 0.004
    /// How far before the song's start the record goes (frames): pulled back past it by hand (a jog wheel, a dragged
    /// waveform), it's silent there, and played from there the song comes in on its own grid (a record cued back
    /// before its first beat). Positions, reported ones too, go down to -preroll; frames before 0 read as silence.
    public static let preroll = Int(30 * sampleRate)
    /// Songs loaded so far (a controller holding the record across a load starts over with the new song).
    public let loads = Atomic<Int>(0)
    /// How far behind the hand the record plays: the moves arrive in bursts (the page draws between them), so the
    /// record follows the path they trace, this long after (a jitter buffer), rather than each one as it comes.
    public static let scratchDelay = 0.05
    /// The last scratch's speed, block by block (for the log): blocks, sum, sum of squares, the biggest change between blocks.
    public let scStats = Atomic<UInt64>(0.0.bitPattern), scStatsSum = Atomic<UInt64>(0.0.bitPattern),
               scStatsSq = Atomic<UInt64>(0.0.bitPattern), scStatsJump = Atomic<UInt64>(0.0.bitPattern)
    var strip = Strip()
    let chL: UnsafeMutablePointer<Float>, chR: UnsafeMutablePointer<Float>   // this deck's block, before it joins the mix
    let preL: UnsafeMutablePointer<Float>, preR: UnsafeMutablePointer<Float> // the same before its level (for the headphones)
    var loopStart = -1, loopEnd = -1
    // a jump's fade-in (audio thread): frames into it and its length (0: none); each lane's last sample before the jump,
    // decaying (what was playing, gone in ~3 ms: no click where it was cut)
    var jfPos = 0, jfLen = 0
    let jfTail: UnsafeMutablePointer<Float> = { let b = UnsafeMutablePointer<Float>.allocate(capacity: 8); b.initialize(repeating: 0, count: 8); return b }()
    let jfLast: UnsafeMutablePointer<Float> = { let b = UnsafeMutablePointer<Float>.allocate(capacity: 8); b.initialize(repeating: 0, count: 8); return b }()
    // while the stretchers are primed (a jump, a loop roll, play): which lanes have sound of their own there, not counting
    // the jump's tail (outputSeek primes only those: a stem not separated yet, or turned off, is silence)
    var primingLanes = false
    let laneSound: UnsafeMutablePointer<Bool> = { let b = UnsafeMutablePointer<Bool>.allocate(capacity: 4); b.initialize(repeating: false, count: 4); return b }()
    var echoBuf: UnsafeMutablePointer<Float>                 // per group (vocals, drums, other+bass): a stereo ring of its recent audio
    let echoCap = 2 * Int(sampleRate) * 2                    // floats per group: 2 s, stereo
    var echoWrite = 0
    let fx: UnsafeMutablePointer<GroupFX>                    // per group: echo and filter state
    let fxReset = Atomic<Bool>(false)                        // set by load: the audio thread clears the effects
    let srcs: [UnsafeMutablePointer<Float>]                  // source frames for this block, a lane a pair (L 2l, R 2l + 1)
    let lane: [UnsafeMutablePointer<Float>]                  // the lanes stretched this block, then through the strip
    let groupL, groupR: UnsafeMutablePointer<Float>          // scratch for each additional effects group
    let volBuf: UnsafeMutablePointer<Float>, sig: UnsafeMutablePointer<Int>
    let retL: UnsafeMutablePointer<Float>, retR: UnsafeMutablePointer<Float>   // the FX return made here (stems routed apart)
    var retValid = false                                     // (audio thread: retL / R hold this block's)
    var keyNowM: Float = 0, keyNowV: Float = 0               // what the stretchers are set to (audio thread)
    let laneStrip: UnsafeMutablePointer<Strip> = { let b = UnsafeMutablePointer<Strip>.allocate(capacity: 4); b.initialize(repeating: Strip(), count: 4); return b }()   // each lane's EQ and filter knob state
    // actions the mixer places inside the next block, at source-frame offsets from its start (audio thread only)
    static let pendCap = 32
    var pendOff = [Int](repeating: 0, count: pendCap), pendAct = [Action](repeating: .stop, count: pendCap), pendN = 0
    func addPending(offset: Int, _ a: Action) { if pendN < Deck.pendCap { pendOff[pendN] = offset; pendAct[pendN] = a; pendN += 1 } }
    /// Source frames the next block of `n` output frames will consume at `rate` (what render will use).
    func blockInput(n: Int, rate: Double) -> Int { max(1, min(srcCap, Int(Double(n) * rate + inFrac))) }
    let srcCap = 16384
    var inFrac = 0.0
    public let id: Int

    public init(id: Int) {
        self.id = id
        stretches = (0..<4).map { _ in cstretch_create(2, Float(sampleRate)) }
        inputLatency = Int(cstretch_input_latency(stretches[0])); outputLatency = Int(cstretch_output_latency(stretches[0]))
        // each group's echo and filter (vocals, drums, other + bass), then bass's and other's own echoes (4 stems)
        echoBuf = .allocate(capacity: 5 * echoCap); echoBuf.initialize(repeating: 0, count: 5 * echoCap)
        fx = .allocate(capacity: 5); fx.initialize(repeating: GroupFX(), count: 5)
        let buf = { () -> UnsafeMutablePointer<Float> in let b = UnsafeMutablePointer<Float>.allocate(capacity: 16384); b.initialize(repeating: 0, count: 16384); return b }
        srcs = (0..<8).map { _ in buf() }; lane = (0..<8).map { _ in buf() }
        groupL = buf(); groupR = buf()
        volBuf = buf(); sig = .allocate(capacity: 4); sig.initialize(repeating: 0, count: 4); retL = buf(); retR = buf()
        let e = (0..<3).map { _ in FXSlot(sampleRate: sampleRate) }
        effects = e; fxInst = e.map { p in [p] + (1..<4).map { _ in FXSlot(sampleRate: sampleRate, paramsFrom: p) } }
        chL = .allocate(capacity: srcCap); chR = .allocate(capacity: srcCap)
        preL = .allocate(capacity: srcCap); preR = .allocate(capacity: srcCap)
        preL.initialize(repeating: 0, count: srcCap); preR.initialize(repeating: 0, count: srcCap)
        chL.initialize(repeating: 0, count: srcCap); chR.initialize(repeating: 0, count: srcCap)
        // each stretcher run once here, on silence: their first run touches their buffers (page faults), which on the
        // audio thread made the first play's first render take ~7 ms of its 5.8 (livecheck)
        let warm = min(16384, Int(cstretch_output_seek_length(stretches[0], 1)))
        withUnsafeTemporaryAllocation(of: UnsafeMutablePointer<Float>?.self, capacity: 2) { ins in
            ins[0] = srcs[0]; ins[1] = srcs[1]
            for st in stretches { cstretch_output_seek(st, ins.baseAddress!, Int32(warm)); cstretch_reset(st) }
        }
    }
    deinit { handT.deallocate(); handF.deallocate(); stretches.forEach { cstretch_destroy($0) }; echoBuf.deallocate(); fx.deallocate()
             (srcs + lane).forEach { $0.deallocate() }; groupL.deallocate(); groupR.deallocate()
             volBuf.deallocate(); sig.deallocate(); retL.deallocate(); retR.deallocate()
             chL.deallocate(); chR.deallocate(); preL.deallocate(); preR.deallocate(); jfTail.deallocate(); jfLast.deallocate(); laneSound.deallocate(); laneStrip.deallocate() }

    // MARK: main thread

    /// Swap in a track: its 4 stems (drums, bass, other, vocals) or a mix, and its beat grid (seconds).
    /// Call only while the deck is stopped (the mixer parks it first).
    public func load(mix m: PCM?, stems s: [PCM]?, beats: [Double], trim: Float = 1) {
        playing.store(false, ordering: .sequentiallyConsistent)
        ready.store(false, ordering: .sequentiallyConsistent)
        // the audio thread out of this deck before anything of its song changes under it (it checks `ready` as it comes
        // in: a block already under way finished first). A load mid-block reset the stretchers while they ran, and
        // swapped the stems as they were read: a loud buzz from a hot cue just after loading, there after
        waitOutOfRender()
        // a scratch under way ends: its path is in the old song (followed in the new one, the deck raced to where the
        // hand was in the old one: "fast forward after loading")
        coastReq.store(0, ordering: .releasing); alignLetGo.store(0, ordering: .releasing); phaseFree.store(false, ordering: .releasing); scratching.store(false, ordering: .sequentiallyConsistent)
        loads.add(1, ordering: .releasing)
        let st = s ?? []
        hasStems = st.count == 4
        stem = hasStems ? (st[0].data, st[1].data, st[2].data, st[3].data) : (nil, nil, nil, nil)
        stemEnd = hasStems ? st.map(\.frames).min()! : 0
        mix = m?.data; mixEnd = m?.frames ?? 0
        frames = max(stemEnd, mixEnd)
        live?.detach(self)
        live = hasStems ? st[0].live : nil
        liveReady = live?.ready; liveBlend = 0
        live?.attach(self)
        let was = keep
        keep = [m].compactMap { $0 } + st; audio = (m, s)
        keep.forEach { $0.wire() }; was.forEach { $0.unwire() }
        // the grid: finite and rising only. Two beats at one time made a beat of no length: a division by zero, and
        // the NaN that followed ended the app at the first Int() of it
        var grid: [Double] = []; grid.reserveCapacity(beats.count)
        for b in beats where b.isFinite { let f = b * sampleRate; if grid.isEmpty || f - grid[grid.count - 1] >= 1 { grid.append(f) } }
        beatFrames = grid
        // no loop or "apply now" action of the last song's carried into this one (the audio thread is out: above)
        loopStart = -1; loopEnd = -1
        nowTail.store(nowHead.load(ordering: .relaxed), ordering: .sequentiallyConsistent)
        downbeat = 0; beatsPerBar = 0
        pos.store(0, ordering: .sequentiallyConsistent)
        ringTail.store(ringHead.load(ordering: .relaxed), ordering: .sequentiallyConsistent)  // drop pending actions
        resetStretchers(); primeOnPlay.store(true, ordering: .releasing); primeScratch.store(false, ordering: .releasing); restPrimed.store(true, ordering: .releasing)
        setKey(.all, 0)
        trimTarget.store(trim.bitPattern, ordering: .relaxed)
        setParts(bass: 1, other: 1)   // (a new song: bass and other both up)
        fxReset.store(true, ordering: .sequentiallyConsistent)
        ready.store(true, ordering: .sequentiallyConsistent)
    }

    /// Eject: no song, as a deck is before its first load (not ready: the audio thread passes it by, silent; a jog
    /// touched or a play asked for do nothing). Main thread.
    public func unload() {
        load(mix: nil, stems: nil, beats: [])
        ready.store(false, ordering: .sequentiallyConsistent)
        waitOutOfRender()
    }

    /// (main thread) Until the audio thread is out of this deck's render (at most a block: ~6 ms)
    /// and out of the mixer's callback, which reads this deck's grid whether the deck plays or not: with `ready` off
    /// first, the callbacks that follow pass the grid by (beatAt, frameAt)
    func waitOutOfRender() {
        var spins = 0
        while (inRender.load(ordering: .sequentiallyConsistent) || mixerBusy?.on.load(ordering: .sequentiallyConsistent) == true) && spins < 2000 { usleep(50); spins += 1 }
    }
    /// The song's audio decoded so far, in frames (all of it, but for a song still decoding in the background).
    public var decodedFrames: Int { keep.map(\.decodedFrames).min() ?? 0 }
    public var decodeComplete: Bool { keep.allSatisfy(\.isComplete) }

    /// Queue an action at a frame of this deck's audio. Actions must be queued in frame order.
    @discardableResult
    public func schedule(_ a: Action, atFrame f: Int) -> Bool {
        let h = ringHead.load(ordering: .relaxed), t = ringTail.load(ordering: .acquiring)
        if h - t >= Deck.ringSize { return false }
        ringFrame[h % Deck.ringSize] = f; ringAction[h % Deck.ringSize] = a
        ringHead.store(h + 1, ordering: .releasing)
        return true
    }
    // ---- live mixing (two-deck mode); each glides to its new value, so moving a control never clicks
    /// Channel level (fader × crossfader), linear.
    public func setVolume(_ v: Float) { volTarget.store(max(0, v).bitPattern, ordering: .releasing) }
    public var volume: Float { Float(bitPattern: volTarget.load(ordering: .relaxed)) }
    /// The crossfader's cut (0 … 1, linear; see cutTarget).
    public func setCut(_ v: Float) { cutTarget.store(max(0, min(1, v)).bitPattern, ordering: .releasing) }
    public var eqTargets: [Float] { [Float(bitPattern: eqLo.load(ordering: .relaxed)), Float(bitPattern: eqMid.load(ordering: .relaxed)), Float(bitPattern: eqHi.load(ordering: .relaxed))] }
    public var filterTarget: Float { Float(bitPattern: knobTarget.load(ordering: .relaxed)) }
    /// EQ gains, linear (0 kills the band, 1 is flat).
    public func setEQ(low: Float, mid: Float, high: Float) {
        eqLo.store(max(0, low).bitPattern, ordering: .relaxed); eqMid.store(max(0, mid).bitPattern, ordering: .relaxed)
        eqHi.store(max(0, high).bitPattern, ordering: .releasing)
    }
    /// The filter knob: -1 (low-pass, closed) … 0 (off) … 1 (high-pass, closed).
    public func setFilter(_ v: Float) { knobTarget.store(max(-1, min(1, v)).bitPattern, ordering: .releasing) }
    /// Back to a flat channel: level 1, EQ flat, filter off, every stem group up, the track's own key.
    public func resetStrip() {
        setVolume(1); setEQ(low: 1, mid: 1, high: 1); setFilter(0)
        setGain(.vocals, 1); setGain(.drums, 1); setGain(.otherBass, 1); setKey(.all, 0); setParts(bass: 1, other: 1)
        keyLock.store(true, ordering: .releasing)   // (a page that starts draws its padlock locked)
    }
    /// Scratching on (from `frame`: where the record is now) / off (the deck carries on from where your hand left it,
    /// playing or not as it is). A jog wheel or a dragged waveform sends `scratch(to:)` as the hand moves.
    /// `coast` (letting go with a throw): the record carries on at the speed the hand let it go, easing to the deck's
    /// own speed (`play`: playing on; else to a stop), as Mixxx's and djay's platters do.
    public func scratch(_ on: Bool, from frame: Double? = nil, coast: Bool = false, play: Bool = false, platter: Bool = false) {
        if on { handW.store(0, ordering: .releasing); moveReq.store(Int.min, ordering: .releasing); scratchFrom.store(Double.nan.bitPattern, ordering: .releasing); self.platter.store(platter, ordering: .releasing) }   // (a new path; the record starts where it is)
        else { coastReq.store(coast ? (play ? 2 : 1) : 0, ordering: .releasing) }
        scratching.store(on, ordering: .sequentiallyConsistent)
    }
    /// A stopped deck's record held by a platter from exactly `heard` (its `heardFrame`), before PLAY: it then plays
    /// only as the record turns (the motor taking it up to speed, or a hand), until let go. Its place reads as a held
    /// record's at once, before the audio thread takes it up: so PLAY right after, lining a synced deck up with
    /// another (`align`), moves it from exactly there. (Main thread, the deck stopped and not coasting.)
    public func hold(at heard: Double) {
        handW.store(0, ordering: .releasing); moveReq.store(Int.min, ordering: .releasing); platter.store(true, ordering: .releasing)
        scratchFrom.store(heard.bitPattern, ordering: .releasing)
        pos.store(min(frames - 1, Int(heard.rounded(.down)) + heardLag), ordering: .sequentiallyConsistent)   // (as the scratch reports it)
        scratching.store(true, ordering: .sequentiallyConsistent)
    }
    /// The hand holds the record at `frame` (what's heard there: from `heardFrame` when it took hold) at host time `at` (CACurrentMediaTime seconds; when the move happened, not
    /// when it got here). Main thread.
    /// Scratching: the record to `heard` (what's heard there) at once, the hand still on it (a hot cue pressed mid-scratch).
    public func moveRecord(to heard: Int) { moveReq.store(max(-Deck.preroll, min(frames - 2, heard)), ordering: .releasing) }
    public func scratch(to frame: Double, at time: Double) {
        let i = handW.load(ordering: .relaxed)
        handT[i % Deck.handCap] = time; handF[i % Deck.handCap] = max(Double(-Deck.preroll), min(Double(frames - 2), frame))   // (heard frames: heardFrame's)
        handW.store(i + 1, ordering: .releasing)
    }

    /// Pause as a turntable does when its motor stops: the record slows to a halt over `seconds` (its pitch with it).
    public func brake(_ seconds: Double) {
        vinylSecs.store(max(0.02, seconds).bitPattern, ordering: .releasing); vinylReq.store(1, ordering: .releasing)
    }
    /// Play as a turntable starts: from a halt up to speed over `seconds`, then on as usual.
    public func spinUp(_ seconds: Double) {
        guard ready.load(ordering: .acquiring), frames > 0 else { return }
        vinylSecs.store(max(0.02, seconds).bitPattern, ordering: .releasing); vinylReq.store(2, ordering: .releasing)
    }
    /// Moved by hand (a seek) while stopped: what's heard from there (the stretcher's delay counted) when it plays.
    public var heardPosition: Int { max(-Deck.preroll, position - heardLag) }
    /// What's heard now (playing, scratched, coasting), or first when it plays (stopped): the place to draw a stopped
    /// deck at, and where a hand takes hold of the record.
    public var heardFrame: Int {
        let still = !isPlaying && !scratching.load(ordering: .relaxed) && direct == nil
        return max(-Deck.preroll, position - (still && restPrimed.load(ordering: .acquiring) ? inputLatency : heardLag))
    }
    /// The place the pages are told (their "t"): playing or read directly, where it reads less the stretcher's input
    /// delay (they draw it less the rest of the delay, LAG); stopped, `heardFrame` (they draw it as it is)
    public var reportFrame: Int {
        isPlayingOrCoasting || direct != nil || scratching.load(ordering: .relaxed) ? max(-Deck.preroll, position - inputLatency) : heardFrame
    }

    /// The deck's effects (DeckFX.swift): three slots in series, after the EQ and filter knob, before the fader; or,
    /// `effectsOnReturn`, on a mixer's FX return instead (the Rane: they're heard while its paddle is on, Mixer.fxReturn).
    public let effects: [FXSlot]                             // (made with the deck: never on the audio thread)
    let fxInst: [[FXSlot]]                                   // each slot's instances: [0] the slot; 1-3 for stems routed apart
    var fxTick = 0                                           // (audio thread: blocks run, for the instances' idle check)
    public let effectsOnReturn = Atomic<Bool>(false)
    var fxBeatFrames = 22050.0, fxBeatNow = 0.0              // (audio thread: the beat the effects last ran at, for the return)
    /// The deck's effects over its FX return (audio thread, after the deck's block: its beat); `ownL` / `ownR`, the
    /// deck's own output this block (what Bounce records).
    public func processReturn(_ l: UnsafeMutablePointer<Float>, _ r: UnsafeMutablePointer<Float>, _ n: Int,
                       ownL: UnsafeMutablePointer<Float>, ownR: UnsafeMutablePointer<Float>) {
        if retValid { l.update(from: retL, count: n); r.update(from: retR, count: n); return }   // (stems routed apart: made in the strip)
        for i in 0..<3 { instance(i, 0).process(l, r, n, beatFrames: fxBeatFrames, beat: fxBeatNow, recL: ownL, recR: ownR) }
    }   // (made with the deck: never on the audio thread)
    var fxRate = 1.0                                         // the deck's speed for the effects' beat (audio thread)

    /// The 4-stem view: bass's and other's own levels (inside the other + bass group). nil: as it is.
    public func setParts(bass: Float? = nil, other: Float? = nil) {
        if let bass { bassTarget.store(max(0, bass).bitPattern, ordering: .releasing) }
        if let other { otherTarget.store(max(0, other).bitPattern, ordering: .releasing) }
    }
    public var parts: (bass: Float, other: Float) {
        (Float(bitPattern: bassTarget.load(ordering: .relaxed)), Float(bitPattern: otherTarget.load(ordering: .relaxed)))
    }
    /// Read and clear the meter (the loudest sample since the last read).
    public func takePeak() -> Float { Float(bitPattern: meterPeak.exchange(0, ordering: .relaxed)) }
    public func takeAverage() -> Float { meterAvg.take() }
    /// A playing deck to `to`, heard from there at once (a hot cue pressed while another plays from a stop): a
    /// .jump is heard once the stretcher has played what it had read, ~0.12 s on
    public func jumpNow(to f: Int) { primeJump.store(true, ordering: .releasing); now(.jump(to: f)) }
    /// Apply an action at the start of the next block played (ahead of anything scheduled for later).
    public func now(_ a: Action) {
        let h = nowHead.load(ordering: .relaxed), t = nowTail.load(ordering: .acquiring)
        if h - t >= nowAction.count { return }
        nowAction[h % nowAction.count] = a
        nowHead.store(h + 1, ordering: .releasing)
    }
    /// Drop the actions scheduled for later (e.g. a jump waiting for its grid line that a new one replaces).
    public func clearScheduled() { ringTail.store(ringHead.load(ordering: .relaxed), ordering: .sequentiallyConsistent) }

    /// The track's level trim (a linear factor; auto gain sets it from the song's loudness). Glides there.
    public func setTrim(_ v: Float) { trimTarget.store(v.bitPattern, ordering: .releasing) }
    public var trim: Float { Float(bitPattern: trimTarget.load(ordering: .relaxed)) }
    /// Each group's level as last set (vocals, drums, other + bass).
    public var gains: (vocals: Float, drums: Float, otherBass: Float) {
        (Float(bitPattern: target0.load(ordering: .relaxed)), Float(bitPattern: target1.load(ordering: .relaxed)), Float(bitPattern: target2.load(ordering: .relaxed)))
    }

    public func setGain(_ g: Group, _ v: Float, rampFrames: Int = 441) {
        let bits = v.bitPattern
        switch g {
        case .vocals: ramp0.store(rampFrames, ordering: .relaxed); target0.store(bits, ordering: .releasing)
        case .drums: ramp1.store(rampFrames, ordering: .relaxed); target1.store(bits, ordering: .releasing)
        case .otherBass: ramp2.store(rampFrames, ordering: .relaxed); target2.store(bits, ordering: .releasing)
        }
    }
    /// Change key (semitones from the track's own; tempo and grid untouched). Takes effect from the next block.
    public func setKey(_ part: KeyPart, _ semitones: Float) {
        if part != .vocals { keyMusic.store(semitones.bitPattern, ordering: .releasing) }
        if part != .music { keyVocals.store(semitones.bitPattern, ordering: .releasing) }
    }
    public var key: (music: Float, vocals: Float) {
        (Float(bitPattern: keyMusic.load(ordering: .relaxed)), Float(bitPattern: keyVocals.load(ordering: .relaxed)))
    }
    /// `primed`: started from a stop where it stands (a hot cue, CUE held): heard at once, from exactly there (the
    /// stretcher filled first; otherwise it starts empty, ~its latency of silence, and a quick tap was mostly that).
    public func play(primed: Bool = false) {
        guard ready.load(ordering: .relaxed) && frames > 0 else { return }
        if primed && !isPlaying { primeReq.store(true, ordering: .releasing) }
        playing.store(true, ordering: .sequentiallyConsistent); transportReq.store(2, ordering: .releasing)
    }
    public func stop() {
        if isPlaying && direct == nil { restPrimed.store(false, ordering: .releasing) }   // (paused: the stretcher holds what comes next)
        playing.store(false, ordering: .sequentiallyConsistent); transportReq.store(1, ordering: .releasing)
    }
    /// Move the playhead while stopped (while playing, schedule a .jump so it lands on a beat).
    public func seek(frame f: Int) {
        pos.store(max(-Deck.preroll, min(frames - 1, f)), ordering: .sequentiallyConsistent); inFrac = 0
        if !isPlaying { restPrimed.store(true, ordering: .releasing) }
        if !isPlaying { primeOnPlay.store(true, ordering: .releasing); seekReq.store(max(-Deck.preroll, min(frames - 1, f)), ordering: .releasing) }
    }
    public var position: Int { pos.load(ordering: .relaxed) }
    let shownPos = Atomic<Int>(0)   // (its place after the last whole block: Mixer.drawnFrame)
    public var isPlaying: Bool { playing.load(ordering: .relaxed) }
    /// A song is loaded and not being swapped.
    public var isLoaded: Bool { ready.load(ordering: .acquiring) && frames > 0 }
    /// Playing, or coasting on into play after a throw (what the page shows)
    public var isPlayingOrCoasting: Bool { playing.load(ordering: .relaxed) || coastingOn.load(ordering: .relaxed) }
    public var isReady: Bool { ready.load(ordering: .relaxed) }
    // (the live separator's view of it: LiveStems.swift)
    public var liveFrame: Int { pos.load(ordering: .relaxed) }
    public var livePlaying: Bool { isPlayingOrCoasting }
    /// Live stems: seconds of stems ready from where it plays (nil: not live stems).
    public var liveAhead: Double? { live.map { $0.secondsReady(from: position) } }

    // MARK: grid helpers (pure)

    /// Fractional beat index at a source frame (extrapolated past the grid's ends).
    public func beatAt(frame f: Double) -> Double {
        guard ready.load(ordering: .sequentiallyConsistent) else { return 0 }   // (a load under way: its grid is being swapped)
        let b = beatFrames
        guard b.count > 1 else { return 0 }
        if f <= b[0] { return (f - b[0]) / (b[1] - b[0]) }
        if f >= b[b.count - 1] { return Double(b.count - 1) + (f - b[b.count - 1]) / (b[b.count - 1] - b[b.count - 2]) }
        var lo = 0, hi = b.count - 1
        while hi - lo > 1 { let m = (lo + hi) / 2; if b[m] <= f { lo = m } else { hi = m } }
        return Double(lo) + (f - b[lo]) / (b[hi] - b[lo])
    }
    /// Source frame of a fractional beat index (inverse of beatAt).
    public func frameAt(beat x: Double) -> Double {
        guard ready.load(ordering: .sequentiallyConsistent) else { return 0 }
        let b = beatFrames
        guard b.count > 1, x.isFinite else { return 0 }   // (Int() of a NaN or an infinity traps)
        if x <= 0 { return b[0] + x * (b[1] - b[0]) }
        let i = x < Double(b.count - 1) ? Int(x) : b.count - 1
        if i >= b.count - 1 { return b[b.count - 1] + (x - Double(b.count - 1)) * (b[b.count - 1] - b[b.count - 2]) }
        return b[i] + (x - Double(i)) * (b[i + 1] - b[i])
    }
    /// Where `to` goes for a jump made while frame `heard` is heard to keep the deck's place on its grid (lines every
    /// `n` beats from beat `base`): moved by how far `heard` is from the nearest line (within half a grid either way),
    /// `off` (beats; + past the line). `.jumpInPhase` uses it.
    public func inPhase(_ to: Int, every n: Int, base: Int, heard: Double) -> (frame: Int, off: Double) {
        let g = Double(max(1, n)), x = beatAt(frame: heard) - Double(base)
        let off = x - (x / g).rounded() * g
        return (Int(frameAt(beat: beatAt(frame: Double(to)) + off).rounded()), off)
    }
    /// Frames per beat around a source frame (local tempo).
    public func beatLength(atFrame f: Double) -> Double {
        let x = beatAt(frame: f)
        return frameAt(beat: floor(x) + 1) - frameAt(beat: floor(x))
    }

    // MARK: audio thread

    /// Produce `n` output frames at `rate` (source frames per output frame) into l/r (added to what's there). Not while
    /// a song loads (`ready` off: load waits for a block under way to finish, then changes the deck; this one silent).
    func render(n: Int, rate: Double, l: UnsafeMutablePointer<Float>, r: UnsafeMutablePointer<Float>) {
        inRender.store(true, ordering: .sequentiallyConsistent)
        defer { inRender.store(false, ordering: .sequentiallyConsistent) }
        // (the FX return this deck makes: only this block's, made below if it plays. It stayed set when the deck
        // stopped, and the Mixer sent its last block back again and again: a loud buzz, paddle up or down)
        retValid = false
        guard ready.load(ordering: .sequentiallyConsistent) else {
            coasting = false; wasScratching = false; pendN = 0
            preL.update(repeating: 0, count: min(n, srcCap)); preR.update(repeating: 0, count: min(n, srcCap)); return
        }
        renderLoaded(n: n, rate: rate, l: l, r: r)
    }
    private func renderLoaded(n: Int, rate: Double, l: UnsafeMutablePointer<Float>, r: UnsafeMutablePointer<Float>) {
        let sc = scratching.load(ordering: .acquiring) && ready.load(ordering: .acquiring)
        let vr = vinylReq.exchange(0, ordering: .acquiring), vs = Double(bitPattern: vinylSecs.load(ordering: .acquiring))
        // (the hand holds the record: a vinyl stop or start asked meanwhile, a STOP or PLAY pressed under the hand, is a
        // plain stop or play: the record moves only as the hand moves it, and let go it carries on from there, stopped
        // or playing. Was: dropped, so STOP under the hand left the deck playing on once let go, and PLAY with a vinyl
        // start never started it)
        if sc && vr != 0 { playing.store(vr == 2, ordering: .releasing) }
        if vr == 1 && !sc && !coasting && playing.load(ordering: .acquiring) {   // vinyl stop: from what's heard, slowing to a halt
            playing.store(false, ordering: .releasing)
            scratchPos = Double(max(-Deck.preroll, pos.load(ordering: .acquiring) - heardLag)); scratchVel = rate
            coasting = true; coastPlay = false; coastStep = max(0.01, rate) / (vs * sampleRate)
        } else if vr == 2 && !sc && !coasting && !playing.load(ordering: .acquiring) && ready.load(ordering: .acquiring) {   // vinyl start
            scratchPos = Double(max(-Deck.preroll, pos.load(ordering: .acquiring) - (restPrimed.load(ordering: .acquiring) ? inputLatency : heardLag))); scratchVel = 0
            coasting = true; coastPlay = true; coastStep = max(0.01, rate) / (vs * sampleRate)
        } else if vr == 1 && coasting && coastPlay {   // paused while still starting up: it slows down again from here
            // (and is stopped: PLAY during a vinyl stop had set it playing, and STOP again only slowed it, so it played
            // on by itself once at a halt, the Rane's motor stopped)
            coastPlay = false; coastStep = max(0.01, abs(scratchVel)) / (vs * sampleRate); playing.store(false, ordering: .releasing)
        }
        if !sc && wasScratching {   // let go: the deck goes on from where the hand left the record
            wasScratching = false
            let req = coastReq.exchange(0, ordering: .acquiring)
            // (a hot cue pressed as the record was let go, not yet taken: from there)
            let mv = moveReq.exchange(Int.min, ordering: .acquiring), al = alignLetGo.exchange(0, ordering: .acquiring)
            if mv != Int.min { scratchPos = Double(mv); scratchWrote = pos.load(ordering: .acquiring) }
            // (PLAY / SYNC under the hand, still playing, let go without a throw: onto the other deck's beat now, from
            // the let-go on, as PLAY puts a synced deck; the record stayed under the hand until then)
            else if al != 0 && req == 0 && playing.load(ordering: .acquiring), let to = letGoTarget?(scratchPos, al == 2) {
                scratchPos = to; scratchWrote = pos.load(ordering: .acquiring)
            }
            if req != 0 { coasting = true; coastPlay = req == 2; coastStep = 0 }   // (thrown: it coasts on from here, below)
            else {
                // (unless the page has put it somewhere since, e.g. on the nearest beat: then from there)
                if pos.load(ordering: .acquiring) == scratchWrote { pos.store(max(-Deck.preroll, min(frames - 1, Int(scratchPos.rounded()) + inputLatency)), ordering: .releasing) }
                resetStretchers(); inFrac = 0; primeOnPlay.store(true, ordering: .releasing); primeScratch.store(true, ordering: .releasing); restPrimed.store(true, ordering: .releasing)
            }
        }
        // play / pause pressed while the record coasts: it eases on to speed / to a halt from where it is (else the
        // press waited for the coast to end)
        let tq = transportReq.exchange(0, ordering: .acquiring)
        if coasting && tq != 0 { coastPlay = tq == 2; coastStep = 0; if tq == 1 { playing.store(false, ordering: .releasing) } }
        // a stopped deck put somewhere while it slows to a halt (a vinyl stop, then CUE: back to the cue point): it's
        // there at once (the coast wrote over the move, ran on, and came to rest where it would have)
        let sk = seekReq.exchange(Int.min, ordering: .acquiring)
        if sk != Int.min && coasting && !coastPlay {
            coasting = false; coastStep = 0
            resetStretchers(); inFrac = 0
            pos.store(sk, ordering: .releasing); primeOnPlay.store(true, ordering: .releasing); primeScratch.store(false, ordering: .releasing)
        }
        coastingOn.store(coasting && coastPlay && !sc, ordering: .relaxed)
        if sc { coasting = false; coastingOn.store(false, ordering: .relaxed); renderScratch(n, l, r); directSpeed.store(scratchVel.bitPattern, ordering: .relaxed); return }   // (caught again while coasting: from where it is)
        if coasting { renderCoast(n, rate, l, r); directSpeed.store((coasting ? scratchVel : .nan).bitPattern, ordering: .relaxed); return }
        directSpeed.store(Double.nan.bitPattern, ordering: .relaxed)
        guard ready.load(ordering: .acquiring), playing.load(ordering: .acquiring) else {
            pendN = 0; preL.update(repeating: 0, count: min(n, srcCap)); preR.update(repeating: 0, count: min(n, srcCap)); return
        }
        // started where the stretcher is empty (after a scratch, a load) or holds audio from before a seek: primed, so
        // it's heard at once (an empty stretcher is ~0.1 s of silence). The scratch deck from where it shows (a cue
        // starts exactly there); the other decks only after a scratch, and on their timeline as it was (from what's
        // heard now: their synced / scheduled starts stay where they were lined up)
        let pr = primeOnPlay.exchange(false, ordering: .acquiring), ps = primeScratch.exchange(false, ordering: .acquiring)
        // (from heardFrame: where it was put, or where it was paused: heard at once, from exactly there)
        if primeReq.exchange(false, ordering: .acquiring) || ps || (pr && independent.load(ordering: .relaxed)) {
            primeStretcher(rate, lead: restPrimed.load(ordering: .acquiring) ? inputLatency : heardLag)
        }
        fxRate = rate
        // how many source frames this block consumes
        let want = Double(n) * rate + inFrac
        var inN = Int(want); inFrac = want - Double(inN)
        inN = max(1, min(srcCap, inN))
        produceSource(inN)   // its actions (a key change among them) apply to this whole block
        var km = Float(bitPattern: keyMusic.load(ordering: .acquiring)), kv = Float(bitPattern: keyVocals.load(ordering: .acquiring))
        if !keyLock.load(ordering: .relaxed) { let st = Float(12 * log2(max(0.05, rate))); km += st; kv += st }   // (key lock off: the key follows the speed)
        if km != keyNowM { for l in 0..<3 { cstretch_set_transpose(stretches[l], km, 0) }; keyNowM = km }
        if kv != keyNowV { cstretch_set_transpose(stretches[3], kv, 1); keyNowV = kv }
        // stretch each lane (same speed, same latency) into its own buffer: the strip and the effects take it from there
        withUnsafeTemporaryAllocation(of: UnsafeMutablePointer<Float>?.self, capacity: 2) { ins in
            withUnsafeTemporaryAllocation(of: UnsafeMutablePointer<Float>?.self, capacity: 2) { outs in   // (no allocation)
                for l in 0..<4 {
                    ins[0] = srcs[2 * l]; ins[1] = srcs[2 * l + 1]; outs[0] = lane[2 * l]; outs[1] = lane[2 * l + 1]
                    cstretch_process(stretches[l], ins.baseAddress!, Int32(inN), outs.baseAddress!, Int32(n))
                }
            }
        }
        channelStrip(n)
        for i in 0..<n { l[i] += chL[i]; r[i] += chR[i] }
    }

    /// Scratching: the record follows the hand's path smoothly. The moves come in bursts (0 to ~100 ms apart: the page
    /// draws between them), so the record doesn't chase each one as it lands (that starts and stops it: a rough,
    /// buzzing sound); it follows the path they trace, `scratchDelay` behind, filled in between moves (a jitter
    /// buffer). Past the hand's last move, the record stays there (the delay covers moves that come late). The record
    /// follows that path as a platter with some weight: a critically damped spring (`scratchSoft`, the feel: tight …
    /// loose), so it eases into motion, through a turn and to a stop, never overshooting; at most 8× either way. What's
    /// under the needle plays (the stems through their levels, read between frames), its pitch with the speed, then
    /// the channel strip as usual.
    private func renderScratch(_ n: Int, _ l: UnsafeMutablePointer<Float>, _ r: UnsafeMutablePointer<Float>) {
        let n = min(n, srcCap)
        if !wasScratching {
            wasScratching = true; pendN = 0
            // from what's heard now: the stretcher's output is `inputLatency` behind where it reads (the page's frames, the
            // hand's path, are what's heard too); reading directly, the record is heard where it reads
            let still = !playing.load(ordering: .acquiring) && restPrimed.load(ordering: .acquiring)   // (stopped: where heardFrame says)
            // (held from a given place, `hold(at:)`: from exactly there; PLAY may already have set it playing, so where it
            // stood can't be told from the play state)
            let from = Double(bitPattern: scratchFrom.exchange(Double.nan.bitPattern, ordering: .acquiring))
            scratchPos = !from.isNaN ? from : coasting ? scratchPos : Double(max(-Deck.preroll, pos.load(ordering: .acquiring) - (still ? inputLatency : heardLag))); scStart = scratchPos
            scRate = 0; scratchVel = 0; scClock = CACurrentMediaTime(); handShift = 0
            scStats.store(0.0.bitPattern, ordering: .relaxed); scStatsSum.store(0.0.bitPattern, ordering: .relaxed)
            scStatsSq.store(0.0.bitPattern, ordering: .relaxed); scStatsJump.store(0.0.bitPattern, ordering: .relaxed)
        }
        // where the hand's path is at host time t (its moves, filled in between)
        let mv = moveReq.exchange(Int.min, ordering: .acquiring)
        if mv != Int.min { handShift += Double(mv) - scratchPos; scratchPos = Double(mv) }   // (moving as it was: the hand's speed kept)
        let w = handW.load(ordering: .acquiring), first = max(0, w - Deck.handCap), cap = Deck.handCap
        func hand(_ t: Double) -> Double { handPath(t) + handShift }
        func handPath(_ t: Double) -> Double {
            if w == 0 { return scStart }
            var j = w - 1
            while j > first && handT[j % cap] > t { j -= 1 }
            let t0 = handT[j % cap], f0 = handF[j % cap]
            if t < t0 { return f0 }                                              // before the first move
            if j + 1 < w { let t1 = handT[(j + 1) % cap], f1 = handF[(j + 1) % cap]; return t1 > t0 ? f0 + (f1 - f0) * (t - t0) / (t1 - t0) : f1 }
            return f0   // past the last move: the hand is there (the delay covers a late move; guessing on overshoots a stop)
        }
        let plat = platter.load(ordering: .relaxed), delay = plat ? Deck.platterDelay : Deck.scratchDelay
        let t0 = scClock - delay
        scClock += Double(n) / sampleRate
        let g0 = hand(t0), goal = hand(scClock - delay)
        let from = scRate
        // the record follows the hand's path as a platter with some weight would: a critically damped spring toward it
        // (eases into motion, through a turn and to a stop; never overshoots, so it stops where the hand stops).
        // `scratchSoft`: its time constant, the feel (Settings: tight … loose)
        let soft = Double(bitPattern: scratchSoft.load(ordering: .relaxed))
        let k1 = 1 / (max(0.002, plat ? min(soft, Deck.platterSoft) : soft) * sampleRate), k2 = k1 * k1
        let last = Double(max(2, frames) - 2), lv = levelTargets()
        var v = scratchVel
        for i in 0..<n {
            let gi = g0 + (goal - g0) * Double(i + 1) / Double(n)               // the path, sample by sample
            v = max(-8, min(8, v + k2 * (gi - scratchPos) - 2 * k1 * v))
            scratchPos = max(Double(-Deck.preroll), min(last, scratchPos + v))
            let f = Int(scratchPos.rounded(.down)), t = Float(scratchPos - Double(f))
            glideLevels(lv); laneFrame(i, f, t, gainNow.0, gainNow.1, gainNow.2, trimNow)
        }
        let want = v
        scRate = v
        if abs(want) > 0.05 {   // (under way: the speed's steadiness, for the log)
            let c = Double(bitPattern: scStats.load(ordering: .relaxed))
            scStats.store((c + 1).bitPattern, ordering: .relaxed)
            scStatsSum.store((Double(bitPattern: scStatsSum.load(ordering: .relaxed)) + want).bitPattern, ordering: .relaxed)
            scStatsSq.store((Double(bitPattern: scStatsSq.load(ordering: .relaxed)) + want * want).bitPattern, ordering: .relaxed)
            if c > 12 { scStatsJump.store(max(Double(bitPattern: scStatsJump.load(ordering: .relaxed)), abs(want - from)).bitPattern, ordering: .relaxed) }   // (once under way)
        }
        scratchVel = v; fxRate = v
        scratchWrote = min(frames - 1, Int(scratchPos.rounded(.down)) + heardLag); pos.store(scratchWrote, ordering: .releasing)   // (reported as the stretcher's place would be)
        channelStrip(n)
        for i in 0..<n { l[i] += chL[i]; r[i] += chR[i] }
    }

    /// The stems' levels, trim and bass / other parts as set now (read once a block), and a sample's glide towards them,
    /// as mixChunk's: read directly (scratching, coasting) the levels moved too (they stayed as they were, so stems
    /// changed while scratching weren't heard: the vocals alone sounded like what was on before)
    private func levelTargets() -> (v: Float, d: Float, o: Float, trim: Float, bass: Float, other: Float) {
        pickUpTargets()   // (each group's ramp towards a newly set level)
        return (Float(bitPattern: target0.load(ordering: .relaxed)), Float(bitPattern: target1.load(ordering: .relaxed)), Float(bitPattern: target2.load(ordering: .relaxed)),
         Float(bitPattern: trimTarget.load(ordering: .relaxed)), Float(bitPattern: bassTarget.load(ordering: .relaxed)), Float(bitPattern: otherTarget.load(ordering: .relaxed)))
    }
    @inline(__always) private func glideLevels(_ t: (v: Float, d: Float, o: Float, trim: Float, bass: Float, other: Float)) {
        approach(&gainNow.0, gainStep.0, t.v); approach(&gainNow.1, gainStep.1, t.d); approach(&gainNow.2, gainStep.2, t.o)
        let glide: Float = 1 / (0.05 * Float(sampleRate)), pglide: Float = 1 / (0.01 * Float(sampleRate))
        trimNow += (t.trim - trimNow) * glide; bassNow += (t.bass - bassNow) * pglide; otherNow += (t.other - otherNow) * pglide
    }
    /// What's under the needle at `f` + `t` (between frames), into the lanes at `i`: the stems through their levels
    /// (scratching, coasting: read directly, not stretched)
    @inline(__always) private func laneFrame(_ i: Int, _ f: Int, _ t: Float, _ gV: Float, _ gD: Float, _ gO: Float, _ tr: Float) {
        @inline(__always) func put(_ l: Int, _ a: Float, _ b: Float, _ c: Float, _ d: Float) {   // (L at f, f+1; R at f, f+1)
            lane[2 * l][i] = (a + (b - a) * t) * tr; lane[2 * l + 1][i] = (c + (d - c) * t) * tr
        }
        // (before the song's start: silence; live stems not separated there yet: the mix, below)
        if hasStems && f >= 0 && f + 1 < stemEnd && (liveReady.map { $0[(f + 1) >> LiveStems.shift].load(ordering: .acquiring) != 0 && $0[f >> LiveStems.shift].load(ordering: .acquiring) != 0 } ?? true) {
            let k = 2 * f, s0 = stem.0!, s1 = stem.1!, s2 = stem.2!, s3 = stem.3!
            put(0, s0[k] * gD, s0[k + 2] * gD, s0[k + 1] * gD, s0[k + 3] * gD)
            put(1, s1[k] * bassNow * gO, s1[k + 2] * bassNow * gO, s1[k + 1] * bassNow * gO, s1[k + 3] * bassNow * gO)
            put(2, s2[k] * otherNow * gO, s2[k + 2] * otherNow * gO, s2[k + 1] * otherNow * gO, s2[k + 3] * otherNow * gO)
            put(3, s3[k] * gV, s3[k + 2] * gV, s3[k + 1] * gV, s3[k + 3] * gV)
            return
        }
        for l in 0..<4 { lane[2 * l][i] = 0; lane[2 * l + 1][i] = 0 }
        if let m = mix, f >= 0, f + 1 < mixEnd { put(2, m[2 * f] * gO, m[2 * f + 2] * gO, m[2 * f + 1] * gO, m[2 * f + 3] * gO) }
    }

    /// Let go with a throw: the record coasts on from the speed the hand left it at, easing to the deck's own speed
    /// (`rate` while it plays on; else 0) the way Mixxx eases a throw (an exponential, ~0.22 s playing, ~0.15 s to a
    /// stop; Mixxx's PositionScratchController inertia). A backward throw slows, stops and turns into play, like a
    /// platter's motor taking over. There: playing on, the stretcher starts exactly where the record is (outputSeek:
    /// no skip, no gap); or it rests there. The deck's place is reported all the while (the waveform follows it).
    private func renderCoast(_ n: Int, _ rate: Double, _ l: UnsafeMutablePointer<Float>, _ r: UnsafeMutablePointer<Float>) {
        let n = min(n, srcCap)
        let target = coastPlay ? rate : 0, d = exp(-1 / ((coastPlay ? 0.22 : 0.15) * sampleRate)), lin = coastStep
        let last = Double(max(2, frames) - 2), lv = levelTargets()
        var v = scratchVel
        for i in 0..<n {
            if lin > 0 { v = v < target ? min(target, v + lin) : max(target, v - lin) }   // (a vinyl stop / start: steadily)
            else { v = target + (v - target) * d }                                          // (a throw: eased)
            scratchPos = max(Double(-Deck.preroll), min(last, scratchPos + v))
            let f = Int(scratchPos.rounded(.down)), t = Float(scratchPos - Double(f))
            glideLevels(lv); laneFrame(i, f, t, gainNow.0, gainNow.1, gainNow.2, trimNow)
        }
        scratchVel = v
        scratchWrote = min(frames - 1, Int(scratchPos.rounded(.down)) + heardLag); pos.store(scratchWrote, ordering: .releasing)
        channelStrip(n)
        for i in 0..<n { l[i] += chL[i]; r[i] += chR[i] }
        let atEdge = scratchPos <= Double(-Deck.preroll) || scratchPos >= last
        guard abs(v - target) < (lin > 0 ? 1e-9 : 0.01) || atEdge else { return }
        coasting = false; coastStep = 0
        resetStretchers(); inFrac = 0
        let p = Int(scratchPos.rounded(.down)), len = Int(cstretch_output_seek_length(stretch, rate))
        if coastPlay && !atEdge && len > 0 && len <= srcCap && p + len < frames {
            // playing on: the stretcher primed with the audio from here, so its next output starts exactly here
            beginPriming(); mixChunk(from: p, count: len, into: 0)
            outputSeek(len)
            pos.store(p + len, ordering: .releasing); primeOnPlay.store(false, ordering: .releasing); primeScratch.store(false, ordering: .releasing)
            playing.store(true, ordering: .releasing)
        } else {
            pos.store(min(frames - 1, p + inputLatency), ordering: .releasing); primeOnPlay.store(true, ordering: .releasing); primeScratch.store(true, ordering: .releasing); restPrimed.store(true, ordering: .releasing)
        }
    }

    private func resetStretchers() { for st in stretches { cstretch_reset(st) } }
    private func beginPriming() { primingLanes = true; laneSound.update(repeating: false, count: 4) }
    /// Each lane's stretcher primed with `len` source frames (srcs, from 0): its next output starts there. A lane with no
    /// sound of its own (live stems not ready there yet: three of the four lanes, after a jump) is only reset, as one
    /// that's been silent for a while: priming a lane is ~0.5 ms of the audio thread's 5.8, more with the GPU busy
    /// separating (a jump went over: stembench/report.html). The jump's tail on it goes to the other lane instead.
    private func outputSeek(_ len: Int) {
        withUnsafeTemporaryAllocation(of: UnsafeMutablePointer<Float>?.self, capacity: 2) { ins in
            for l in 0..<4 {
                ins[0] = srcs[2 * l]; ins[1] = srcs[2 * l + 1]
                if primingLanes && l != 2 && !laneSound[l] {
                    for c in 0..<2 { let s = srcs[2 * l + c], o = srcs[4 + c]; for i in 0..<len { o[i] += s[i]; s[i] = 0 } }
                    cstretch_output_seek_silent(stretches[l], ins.baseAddress!, Int32(len))
                } else {
                    cstretch_output_seek(stretches[l], ins.baseAddress!, Int32(len))
                }
            }
        }
        primingLanes = false
    }

    /// Fill the stretchers with the audio from position - `lead` on, so the next output starts there (lead inputLatency:
    /// what the page shows; heardLag: what a playing deck would be heard at, its position after unchanged).
    private func primeStretcher(_ rate: Double, lead: Int) {
        let h = max(-Deck.preroll, pos.load(ordering: .acquiring) - lead), len = Int(cstretch_output_seek_length(stretch, max(0.05, rate)))
        guard len > 0, len <= srcCap, h + len < frames else { return }
        resetStretchers(); inFrac = 0
        beginPriming(); mixChunk(from: h, count: len, into: 0)
        outputSeek(len)
        pos.store(h + len, ordering: .releasing)
    }

    /// The stretchers filled again so what's heard next is from `h` on (round a loop, if there's one), at once; `p`,
    /// where it reads, after what that took
    private func primeFrom(_ from: Int, _ p: inout Int) {
        let len = Int(cstretch_output_seek_length(stretch, max(0.05, fxRate)))
        guard len > 0, len <= srcCap else { return }
        var h = max(-Deck.preroll, from), done = 0   // (before the song's start: silence, then the song)
        let looped = loopEnd > loopStart && loopStart >= 0 && h < loopEnd
        while done < len {
            let c = min(len - done, looped ? loopEnd - h : len, frames - h)
            guard c > 0 else { return }
            if done == 0 { beginPriming() }
            mixChunk(from: h, count: c, into: done)
            h += c; done += c
            if looped && h == loopEnd { h = loopStart }
        }
        resetStretchers(); inFrac = 0
        outputSeek(len)
        p = h
    }

    /// The channel strip over this block, from the lanes (each stem stretched) into chL / chR: EQ and filter knob (on
    /// each lane, the same settings), the effects, meter, level. Controls glide (~20 ms). The effects: the stems going
    /// through the same ones (FXSlot.setStems) are summed and go through them together, each such group its own
    /// instance of an effect (all stems through all of them, the default: one group, the slots themselves). Echo after
    /// the level (so its repeats ring on when the fader comes down), the rest before it. With the effects on a mixer's
    /// FX return (effectsOnReturn): chL dry; where some stems are routed apart, the return is made here too (retL / R:
    /// the mixer's send is all the stems in one), else the Mixer runs them over the send.
    private func channelStrip(_ n: Int) {
        let glide: Float = 1 / (0.02 * Float(sampleRate))
        let tLo = Float(bitPattern: eqLo.load(ordering: .relaxed)), tMid = Float(bitPattern: eqMid.load(ordering: .relaxed)),
            tHi = Float(bitPattern: eqHi.load(ordering: .relaxed)), tVol = Float(bitPattern: volTarget.load(ordering: .relaxed))
        // the filter knob moves once per block (its coefficients with it), a small dead zone around the centre
        let tk = Float(bitPattern: knobTarget.load(ordering: .acquiring))
        strip.knobNow += (tk - strip.knobNow) * min(1, Float(n) * glide)
        if abs(tk - strip.knobNow) < 0.001 { strip.knobNow = tk }
        let k = strip.knobNow, on = abs(k) > 0.02
        if on {
            if !strip.knobOn { for l in 0..<4 { laneStrip[l].knob.clear(); laneStrip[l].knob2.clear() } }
            // low-pass: 20 kHz down to 20 Hz; high-pass: 20 Hz up to 20 kHz (exponential, so the knob feels even); two
            // stages (24 dB/oct). Over the last 15% of the turn the level fades too, so either end is silence.
            let f = k < 0 ? 20000 * powf(20 / 20000, -k) : 20 * powf(20000 / 20, k)
            for l in 0..<4 { laneStrip[l].knob.set(highPass: k > 0, f: f, q: 0.707); laneStrip[l].knob2.set(highPass: k > 0, f: f, q: 0.707) }
        }
        strip.knobOn = on
        let a = abs(k), fadeTo: Float = a <= 0.85 ? 1 : 0.5 + 0.5 * cosf(Float.pi * min(1, (a - 0.85) / 0.15))
        let fadeFrom = strip.knobFade, fadeStep = (fadeTo - fadeFrom) / Float(max(1, n))
        strip.knobFade = fadeTo
        let flat = tLo == 1 && tMid == 1 && tHi == 1 && abs(strip.eq.0 - 1) < 1e-4 && abs(strip.eq.1 - 1) < 1e-4 && abs(strip.eq.2 - 1) < 1e-4
        let tMix: Float = flat ? 0 : 1
        var eqEnd = strip.eq, mixEnd = strip.eqMix
        for l in 0..<4 {   // (each lane from the same glide start: they move together)
            var eq = strip.eq, mix = strip.eqMix
            let L = lane[2 * l], R = lane[2 * l + 1]
            for i in 0..<n {
                eq.0 += (tLo - eq.0) * glide; eq.1 += (tMid - eq.1) * glide; eq.2 += (tHi - eq.2) * glide
                mix += (tMix - mix) * glide; if mix < 1e-4 && flat { mix = 0 }
                var x = L[i], y = R[i]
                let (ll, lr, ml, mr, hl, hr) = laneStrip[l].split(x, y)   // always run, so the filters are warm when the EQ comes in
                if mix > 0 {
                    x += mix * (eq.0 * ll + eq.1 * ml + eq.2 * hl - x)
                    y += mix * (eq.0 * lr + eq.1 * mr + eq.2 * hr - y)
                }
                if on {
                    (x, y) = laneStrip[l].knob.process(x, y); (x, y) = laneStrip[l].knob2.process(x, y)
                    let fd = fadeFrom + fadeStep * Float(i + 1); x *= fd; y *= fd   // (gliding through the block: no zipper)
                }
                L[i] = x; R[i] = y
            }
            eqEnd = eq; mixEnd = mix
        }
        strip.eq = eqEnd; strip.eqMix = mixEnd
        var vol = strip.vol, cut = strip.cut
        let tCut = Float(bitPattern: cutTarget.load(ordering: .acquiring)), cutStep: Float = 1 / (0.001 * Float(sampleRate))
        for i in 0..<n {
            vol += (tVol - vol) * glide; cut = tCut > cut ? min(tCut, cut + cutStep) : max(tCut, cut - cutStep)
            volBuf[i] = vol * cut
        }
        strip.vol = vol; strip.cut = cut
        // (the beat of the audio here, out of the stretcher: where it reads less its whole latency, the output side's at
        // the deck's speed; it was where it reads less the input side's only, ~60 ms ahead: Bounce's beat snapping and the
        // LFOs' beat lock were that early)
        let fp = Double(position), bfr = beatLength(atFrame: fp) / max(0.25, abs(fxRate))
        let bnow = beatAt(frame: fp - Double(inputLatency) - Double(outputLatency) * abs(fxRate))
        let onReturn = effectsOnReturn.load(ordering: .relaxed); fxBeatFrames = bfr; fxBeatNow = bnow
        fxTick += 1
        // which slots each lane goes through (a song without stems: all of them, whatever they're set to)
        for l in 0..<4 { var g = 0; for i in 0..<3 where !hasStems || effects[i].mask & (1 << l) != 0 { g |= 1 << i }; sig[l] = g }
        let split = sig[0] != sig[1] || sig[0] != sig[2] || sig[0] != sig[3]
        // the groups through their effects (`fx` false: dry), level and meter, summed into oL / oR
        var peak: Float = 0, absSum: Float = 0
        func run(fx: Bool, meter: Bool, _ oL: UnsafeMutablePointer<Float>, _ oR: UnsafeMutablePointer<Float>) {
            // The first group owns the output. Only split routing needs a temporary stereo pair.
            for l in 0..<4 {
                var leader = true; for m in 0..<l where sig[m] == sig[l] { leader = false }
                guard leader else { continue }
                let gL = l == 0 ? oL : groupL, gR = l == 0 ? oR : groupR
                gL.update(from: lane[2 * l], count: n); gR.update(from: lane[2 * l + 1], count: n)
                for m in (l + 1)..<4 where sig[m] == sig[l] { let mL = lane[2 * m], mR = lane[2 * m + 1]; for i in 0..<n { gL[i] += mL[i]; gR[i] += mR[i] } }
                if fx { for i in 0..<3 where sig[l] & (1 << i) != 0 && !effects[i].postFader { instance(i, l).process(gL, gR, n, beatFrames: bfr, beat: bnow) } }
                if meter {
                    if l == 0 { preL.update(from: gL, count: n); preR.update(from: gR, count: n) }
                    else { for i in 0..<n { preL[i] += gL[i]; preR[i] += gR[i] } }
                }
                for i in 0..<n { gL[i] *= volBuf[i]; gR[i] *= volBuf[i] }
                if fx { for i in 0..<3 where sig[l] & (1 << i) != 0 && effects[i].postFader { instance(i, l).process(gL, gR, n, beatFrames: bfr, beat: bnow, fader: volBuf) } }
                if l != 0 { for i in 0..<n { oL[i] += gL[i]; oR[i] += gR[i] } }
            }
            if meter { for i in 0..<n { let x = preL[i], y = preR[i]; peak = max(peak, max(abs(x), abs(y))); absSum += abs(x) + abs(y) } }
        }
        if !onReturn { run(fx: true, meter: true, chL, chR); retValid = false }
        else {
            run(fx: false, meter: true, chL, chR)
            if split { run(fx: true, meter: false, retL, retR) }
            retValid = split
        }
        if peak > Float(bitPattern: meterPeak.load(ordering: .relaxed)) { meterPeak.store(peak.bitPattern, ordering: .relaxed) }
        meterAvg.add(absSum * 0.5, frames: n)
    }
    /// Slot `i`'s instance for the group led by lane `l` (the slot itself for lane 0's); one idle since before the last
    /// block starts from silence (no stale tail from when it last ran)
    @inline(__always) private func instance(_ i: Int, _ l: Int) -> FXSlot {
        let s = fxInst[i][l]
        if s.usedTick < fxTick - 1 { s.reset() }
        s.usedTick = fxTick
        return s
    }

    /// Fill the lanes (srcs) with the next `count` source frames: stems through group gains, actions on their exact
    /// frame, loops, and the vocal echo.
    private func produceSource(_ count: Int) {
        var p = pos.load(ordering: .acquiring)
        var done = 0, pi = 0
        if fxReset.exchange(false, ordering: .acquiringAndReleasing) {   // a new track: no echo tail or filter carried over
            for g in 0..<5 { fx[g] = GroupFX() }
            echoBuf.update(repeating: 0, count: 5 * echoCap); echoWrite = 0
            trimNow = Float(bitPattern: trimTarget.load(ordering: .acquiring))   // a new track starts at its own level
        }
        pickUpTargets()
        do {   // actions sent to apply now
            var t = nowTail.load(ordering: .relaxed); let h = nowHead.load(ordering: .acquiring)
            while t < h {
                let a = nowAction[t % nowAction.count]; t += 1
                // a loop set where the deck is heard (a roll) whose end the read position has passed: the stretcher holds
                // ~0.12 s read past it (1/16 of a beat is ~30 ms), all heard before the loop came round (a 1/16 roll's
                // first turn was as long as a 1/4's). It's filled again from what's heard next, through the loop
                if case let .loop(s, e) = a, e > s, p > e, p - heardLag - e < Int(0.25 * sampleRate) {
                    loopStart = s; loopEnd = e
                    let len = Int(cstretch_output_seek_length(stretch, max(0.05, fxRate)))
                    var h = max(0, p - len); if h >= e { h = s + (h - s) % (e - s) }
                    primeFrom(h, &p); continue
                }
                // (a hot cue near a grid line: against what's heard as this block begins, heard from there at once)
                if case let .jumpInPhase(to, n, base) = a {
                    let (f, off) = inPhase(to, every: n, base: base, heard: Double(p - heardLag))
                    inPhaseOff.store(off.bitPattern, ordering: .relaxed); inPhaseJumps.add(1, ordering: .releasing)
                    primeFrom(min(frames - 1, f), &p); continue
                }
                apply(a, at: p, p: &p)
                if case .jump = a, primeJump.exchange(false, ordering: .acquiring) { primeFrom(p, &p) }
            }
            nowTail.store(t, ordering: .releasing)
        }
        while done < count {
            var chunk = count - done
            // actions the mixer placed in this block (in offset order)
            if pi < pendN {
                if pendOff[pi] <= done { apply(pendAct[pi], at: p, p: &p); pi += 1; actionsFired.add(1, ordering: .relaxed)
                    lastActionFrame.store(p, ordering: .relaxed); continue }
                if pendOff[pi] < done + chunk { chunk = pendOff[pi] - done }
            }
            // next scheduled action
            let t = ringTail.load(ordering: .relaxed), h = ringHead.load(ordering: .acquiring)
            if t < h {
                let af = ringFrame[t % Deck.ringSize]
                if af <= p {
                    // taken only if the tail is still where it was read: clearScheduled moved it meanwhile (the main
                    // thread), and a plain store here put it back: the cancelled jump fired, and those after it
                    guard ringTail.compareExchange(expected: t, desired: t + 1, ordering: .acquiringAndReleasing).exchanged else { continue }
                    apply(ringAction[t % Deck.ringSize], at: af, p: &p)
                    actionsFired.add(1, ordering: .relaxed); lastActionFrame.store(p, ordering: .relaxed); continue }
                if af < p + chunk { chunk = af - p }
            }
            if loopEnd > 0 && p < loopEnd && loopEnd < p + chunk { chunk = loopEnd - p }
            mixChunk(from: p, count: chunk, into: done)
            p += chunk; done += chunk
            if loopEnd > 0 && p == loopEnd && loopStart >= 0 && loopStart < loopEnd { p = loopStart }
            if p >= frames { // end of track: silence for the rest
                for b in srcs { for i in done..<count { b[i] = 0 } }
                playing.store(false, ordering: .releasing); break
            }
        }
        while pi < pendN { apply(pendAct[pi], at: p, p: &p); pi += 1 }   // anything left (e.g. the track ended)
        pendN = 0
        pos.store(p, ordering: .releasing)
    }

    /// A new target starts a linear ramp from where the level is, over its ramp length (a fade can last a bar:
    /// the step is worked out once per new target, not again every block).
    private func pickUpTargets() {
        func pick(_ target: Float, _ last: inout Float, _ now: Float, _ ramp: Int, _ step: inout Float) {
            if target != last { last = target; step = target == now ? 0 : (target - now) / Float(max(1, ramp)) }
        }
        pick(Float(bitPattern: target0.load(ordering: .acquiring)), &gainLast.0, gainNow.0, ramp0.load(ordering: .relaxed), &gainStep.0)
        pick(Float(bitPattern: target1.load(ordering: .acquiring)), &gainLast.1, gainNow.1, ramp1.load(ordering: .relaxed), &gainStep.1)
        pick(Float(bitPattern: target2.load(ordering: .acquiring)), &gainLast.2, gainNow.2, ramp2.load(ordering: .relaxed), &gainStep.2)
    }

    private func apply(_ a: Action, at frame: Int, p: inout Int) {
        switch a {
        case let .gain(g, v, ramp): setGain(g, v, rampFrames: ramp); pickUpTargets()
        case let .jump(to, fade):
            p = max(-Deck.preroll, min(frames - 1, to + (p - frame)))  // carry any overshoot
            if fade > 0 { jfLen = fade; jfPos = 0; for l in 0..<8 { jfTail[l] = jfLast[l] } }
        case let .loop(s, e):
            loopStart = s; loopEnd = e
            // a loop the read position has just gone past (under 0.25 s: the stretcher reads ~60 ms ahead of what's
            // heard, so a 1/8 or 1/16 beat roll set where you hear it was already behind it, and never came round):
            // entered at the same point of its turn, as if it had been looping
            if e > s && p >= e && p - e < Int(0.25 * sampleRate) { p = s + (p - s) % (e - s) }
        case .loopOff: loopStart = -1; loopEnd = -1
        case let .echoOut(g, d, fb, reps):
            let e = fx + g.rawValue
            e.pointee.echoDelay = max(1, min(echoCap / 2 - 1, d)); e.pointee.echoFeedback = fb; e.pointee.echoActive = true; e.pointee.echoLevel = 1
            e.pointee.echoFade = Float(pow(0.01, 1.0 / Double(max(1, reps) * e.pointee.echoDelay)))   // gone after `reps` repeats (8: 2 bars at a 1-beat echo)
            echoLoudestBeat(g.rawValue, e.pointee.echoDelay)
            setGain(g, 0, rampFrames: 64); pickUpTargets()
        case let .partEcho(part, d, fb, reps):
            let e = fx + 3 + max(0, min(1, part))
            e.pointee.echoDelay = max(1, min(echoCap / 2 - 1, d)); e.pointee.echoFeedback = fb; e.pointee.echoActive = true; e.pointee.echoLevel = 1
            e.pointee.echoFade = Float(pow(0.01, 1.0 / Double(max(1, reps) * e.pointee.echoDelay)))
            echoLoudestBeat(3 + max(0, min(1, part)), e.pointee.echoDelay)
            if part == 0 { setParts(bass: 0) } else { setParts(other: 0) }
        case let .part(part, v): if part == 0 { setParts(bass: v) } else { setParts(other: v) }
        case let .key(part, st): setKey(part, st)
        case let .sweep(g, hp, from, to, frames, bypass):
            fx[g.rawValue].filter.start(highPass: hp, from: from, to: to, frames: frames, bypassAtEnd: bypass)
        case .stop: restPrimed.store(false, ordering: .releasing); playing.store(false, ordering: .releasing)
        case let .jumpInPhase(to, n, base):
            p = max(-Deck.preroll, min(frames - 1, inPhase(to, every: n, base: base, heard: Double(frame - heardLag)).frame + (p - frame)))
        }
    }

    /// An echo-out repeats the stem's last beat. A sparse stem (a pad, a fill) can be all but silent in that beat, and
    /// the echo then too: if one of the few beats before it (as many as the 2 s ring holds, up to 3) is much louder
    /// (4× its energy), that beat is copied in as the one that repeats. Audio thread, once per echo-out.
    private func echoLoudestBeat(_ g: Int, _ delay: Int) {
        let half = echoCap / 2, buf = echoBuf + g * echoCap
        let beats = min(4, half / max(1, delay)); guard beats >= 2 else { return }
        @inline(__always) func at(_ back: Int) -> Int { var i = echoWrite - back; while i < 0 { i += half }; return i }
        var best = 0, bestE: Float = 0, lastE: Float = 0
        for k in 0..<beats {   // beat k back: frames [write - (k+1)·delay, write - k·delay)
            var e: Float = 0
            for j in stride(from: 0, to: delay, by: 4) { let i = at((k + 1) * delay - j); e += buf[2 * i] * buf[2 * i] + buf[2 * i + 1] * buf[2 * i + 1] }
            if k == 0 { lastE = e }
            if e > bestE { bestE = e; best = k }
        }
        guard best > 0, bestE > 4 * lastE else { return }
        for j in 0..<delay {
            let d = at(delay - j), sIdx = at((best + 1) * delay - j)
            buf[2 * d] = buf[2 * sIdx]; buf[2 * d + 1] = buf[2 * sIdx + 1]
        }
    }

    /// One frame of a group's effects. The echo ring always records the group's own audio (whatever its level);
    /// after an echo-out it plays back what it holds, fed back on itself, fading over a couple of bars. Then the
    /// filter. Returns the echo, to add after the group's level.
    @inline(__always) private func groupFX(_ g: Int, _ l: inout Float, _ r: inout Float, _ w: Int) -> (Float, Float) {
        let e = fx + g, buf = echoBuf + g * echoCap
        var oL: Float = 0, oR: Float = 0
        if e.pointee.echoActive {
            var rd = echoWrite - e.pointee.echoDelay; if rd < 0 { rd += echoCap / 2 }
            let el = buf[2 * rd], er = buf[2 * rd + 1], lv = e.pointee.echoLevel, fb = e.pointee.echoFeedback
            oL = el * lv; oR = er * lv
            buf[w] = el * fb; buf[w + 1] = er * fb                 // each repeat: × feedback
            e.pointee.echoLevel = lv * e.pointee.echoFade          // and the whole tail fades out
            if e.pointee.echoLevel < 0.01 { e.pointee.echoActive = false }
        } else {
            buf[w] = l; buf[w + 1] = r
        }
        e.pointee.filter.process(&l, &r)
        return (oL, oR)
    }

    @inline(__always) private func approach(_ now: inout Float, _ step: Float, _ target: Float) {
        if step == 0 { return }
        now += step
        if (step > 0 && now > target) || (step < 0 && now < target) { now = target }
    }

    private func mixChunk(from p: Int, count: Int, into off: Int) {
        let tv = Float(bitPattern: target0.load(ordering: .relaxed)), td = Float(bitPattern: target1.load(ordering: .relaxed)),
            to = Float(bitPattern: target2.load(ordering: .relaxed))
        let tt = Float(bitPattern: trimTarget.load(ordering: .relaxed)), glide: Float = 1 / (0.05 * Float(sampleRate))
        let tb = Float(bitPattern: bassTarget.load(ordering: .relaxed)), tO = Float(bitPattern: otherTarget.load(ordering: .relaxed)),
            pglide: Float = 1 / (0.01 * Float(sampleRate))
        for i in 0..<count {
            let f = p + i
            var vl: Float = 0, vr: Float = 0, dl: Float = 0, dr: Float = 0, ol: Float = 0, or_: Float = 0
            var pbl: Float = 0, pbr: Float = 0, ptl: Float = 0, ptr: Float = 0   // bass's and other's own echoes (4 stems)
            var bsl: Float = 0, bsr: Float = 0, otl: Float = 0, otr: Float = 0   // bass and other at their levels (their lanes)
            var useStems = hasStems && f >= 0 && f < stemEnd   // (before the song's start: silence)
            var lb: Float = 1                                   // live stems: their share against the mix (5 ms either way)
            if useStems, let r = liveReady {
                // the fade's 5 ms ahead ready too: going on into a part not separated yet, the fade to the mix is over
                // before it (the stems there are still silence); after a jump (or a seek) it's straight to what's there,
                // the deck's own fade covers it
                let n = Int(0.005 * sampleRate), want = r[f >> LiveStems.shift].load(ordering: .acquiring) != 0 &&
                    (f + n >= stemEnd || r[(f + n) >> LiveStems.shift].load(ordering: .acquiring) != 0)
                if f != liveNext { liveBlend = want ? 1 : 0 }
                else { let step = 1 / Float(n); liveBlend = want ? min(1, liveBlend + step) : max(0, liveBlend - step) }
                liveNext = f + 1
                lb = liveBlend; useStems = lb > 0
            }
            if useStems {
                let k = 2 * f
                dl = stem.0![k]; dr = stem.0![k + 1]
                bassNow += (tb - bassNow) * pglide; otherNow += (tO - otherNow) * pglide
                // bass and other each through their own echo (recorded before their level, played after), then together
                var bl = stem.1![k], br = stem.1![k + 1], tl = stem.2![k], tr2 = stem.2![k + 1]
                vl = stem.3![k]; vr = stem.3![k + 1]
                if lb < 1, let m = mix {   // (fading between the mix, on other's lane, and the stems: the sum stays the song)
                    dl *= lb; dr *= lb; bl *= lb; br *= lb; vl *= lb; vr *= lb
                    tl = tl * lb + m[k] * (1 - lb); tr2 = tr2 * lb + m[k + 1] * (1 - lb)
                }
                let w2 = 2 * echoWrite
                (pbl, pbr) = groupFX(3, &bl, &br, w2); (ptl, ptr) = groupFX(4, &tl, &tr2, w2)
                bsl = bl * bassNow; bsr = br * bassNow; otl = tl * otherNow; otr = tr2 * otherNow
                ol = bsl + otl; or_ = bsr + otr
            } else if let m = mix, f >= 0, f < mixEnd {
                ol = m[2 * f]; or_ = m[2 * f + 1]; otl = ol; otr = or_  // no stems: the whole mix rides on other+bass (the other lane)
            }
            let ol0 = ol, or0 = or_   // (other + bass's filter, below, works on the two together: what it changes goes in other's lane)
            // each group's echo (recorded before its level, played after) and filter
            let w = 2 * echoWrite
            let (evl, evr) = groupFX(0, &vl, &vr, w), (edl, edr) = groupFX(1, &dl, &dr, w), (eol, eor) = groupFX(2, &ol, &or_, w)
            echoWrite += 1; if echoWrite >= echoCap / 2 { echoWrite = 0 }
            approach(&gainNow.0, gainStep.0, tv); approach(&gainNow.1, gainStep.1, td); approach(&gainNow.2, gainStep.2, to)
            trimNow += (tt - trimNow) * glide
            let tr = trimNow
            // the lanes: drums, bass, other, vocals (together, what the music and vocals were)
            srcs[0][off + i] = (dl * gainNow.1 + edl) * tr; srcs[1][off + i] = (dr * gainNow.1 + edr) * tr
            srcs[2][off + i] = (bsl * gainNow.2 + pbl) * tr; srcs[3][off + i] = (bsr * gainNow.2 + pbr) * tr
            srcs[4][off + i] = ((otl + ol - ol0) * gainNow.2 + eol + ptl) * tr; srcs[5][off + i] = ((otr + or_ - or0) * gainNow.2 + eor + ptr) * tr
            srcs[6][off + i] = (vl * gainNow.0 + evl) * tr; srcs[7][off + i] = (vr * gainNow.0 + evr) * tr
            if primingLanes { for l in 0..<4 where srcs[2 * l][off + i] != 0 || srcs[2 * l + 1][off + i] != 0 { laneSound[l] = true } }
            if jfLen > 0 {   // a jump's fade-in, and the tail of what it cut decaying under it
                let x = Float(jfPos) / Float(jfLen), e = 0.5 - 0.5 * cos(Float.pi * x)
                for l in 0..<8 { srcs[l][off + i] = srcs[l][off + i] * e + jfTail[l]; jfTail[l] *= 0.985 }
                jfPos += 1; if jfPos >= jfLen { jfLen = 0 }
            }
        }
        // A jump can only cut between chunks. Keep the last sample, including any fade.
        if count > 0 { for l in 0..<8 { jfLast[l] = srcs[l][off + count - 1] } }
    }
}

/// A timed move for the mixer: a deck action, or a mixer-level change.
public enum MixAction: Sendable {
    case deck(Action)
    /// Start the target deck in sync, playing silently (all groups at 0): its beat `beat` lines up with the clock
    /// deck's beat `atClockBeat` (whole beats; later jumps and loops keep the phase).
    case cue(beat: Double, atClockBeat: Double, mul: Double = 1)   // mul: the target's beats per clock beat (½, 1, 2)
    /// The target (in sync) now counts `mul` of its beats per master beat (the master just changed: half / double
    /// against the new one), its beats staying where they are
    case syncMul(Double)
    case tempoRamp(fromBeat: Double, toBeat: Double, bpm0: Double, bpm1: Double)  // on the master's beats
    case setMaster(bpm: Double)          // the target deck becomes master, playing at bpm (0 = its own tempo)
    case unlock
}

/// Two decks (or four, for four-deck mode), in sync. The master deck plays at the target tempo; a following deck's
/// speed is set every block so its beat phase (on its own grid) matches the master's, after the stretchers' latency.
/// The Auto-DJ's follower is the master's partner (deck 0 ↔ 1) while `lock()` is on; in two- / four-deck mode any
/// number of decks follow the master, each with its own beat multiple (`setSync`).
public final class Mixer: @unchecked Sendable {
    public let decks: [Deck]
    let master = Atomic<Int>(0)
    let targetBPMBits = Atomic<UInt64>(0)          // 0 = master plays at its own tempo (× masterFixedRate)
    /// With no target tempo: the master plays at this speed (1: its own tempo; a song carried in from another mode
    /// keeps the speed it had there).
    public let masterFixedRate = Atomic<UInt64>(1.0.bitPattern)
    /// The target tempo (BPM; 0: none) now: during a tempo ramp, where the ramp is at the master's beat.
    public var tempoTarget: Double {
        let rb1 = Double(bitPattern: rampB1.load(ordering: .acquiring))
        guard rb1 > 0 else { return Double(bitPattern: targetBPMBits.load(ordering: .acquiring)) }
        let rb0 = Double(bitPattern: rampB0.load(ordering: .relaxed)), dm = decks[masterIndex]
        let k = max(0, min(1, (dm.beatAt(frame: Double(dm.position)) - rb0) / max(1e-9, rb1 - rb0)))
        return Double(bitPattern: rampBPM0.load(ordering: .relaxed)) * (1 - k) + Double(bitPattern: rampBPM1.load(ordering: .relaxed)) * k
    }
    let follow = Atomic<Bool>(false)              // lock the other deck to the master
    /// Half / double sync: the follower plays this many of its beats per master beat (½, 1 or 2), so a 70 BPM song
    /// syncs to a 140 BPM one at its own speed instead of twice it.
    let beatMulBits = Atomic<UInt64>(1.0.bitPattern)
    // tempo ramp on the master's beats: from bpm0 at beat b0 to bpm1 at beat b1
    let rampB0 = Atomic<UInt64>(0), rampB1 = Atomic<UInt64>(0), rampBPM0 = Atomic<UInt64>(0), rampBPM1 = Atomic<UInt64>(0)
    private func storeRate(_ i: Int, _ r: Double) { decks[i].rateBits.store(r.bitPattern, ordering: .relaxed) }
    // timed moves: (clock deck, frame on its audio, target deck, move), in time order
    static let ringSize = 512
    private var rClock = [Int](repeating: 0, count: ringSize), rFrame = [Int](repeating: 0, count: ringSize)
    private var rTarget = [Int](repeating: 0, count: ringSize), rAct = [MixAction](repeating: .unlock, count: ringSize)
    /// A queued move already done (the audio thread's; cleared as one is queued): moves are kept in the order sent,
    /// but one not due yet doesn't hold up those behind it (on another deck's clock, or sent later for sooner).
    /// The tail steps over the done ones. (Was: the first not due held the queue; a fill timed on a deck that then
    /// jumped back a minute held a whole transition: the next song never started.)
    private let rDone: UnsafeMutablePointer<Bool> = { let b = UnsafeMutablePointer<Bool>.allocate(capacity: ringSize); b.initialize(repeating: false, count: ringSize); return b }()
    let rHead = Atomic<Int>(0), rTail = Atomic<Int>(0)
    public let movesDone = Atomic<Int>(0)
    /// With an external mixer: the output pair (0 deck 1's, 1 deck 2's) independent decks play on; -1 the other
    /// decks' (whichever isn't the master's)
    public let indepPair = Atomic<Int>(-1)
    /// Master headroom and peak limiter (stems add up a little hotter than the original master, and blends, echo
    /// tails and key changes add more): `headroom` × the mix, then never above `ceiling` (instant attack, ~120 ms release).
    public var headroom: Float = 0.75, ceiling: Float = 0.891   // -2.5 dB, -1 dBFS
    public let limiterOn = Atomic<Bool>(true)
    /// Two-deck mode: each deck plays at its own speed (`setPitch`), and a deck in sync follows the master's beat
    /// only while the master plays. Off (the Auto-DJ): the master plays at the target tempo.
    public let manual = Atomic<Bool>(false)
    /// The loudest sample of the mix since it was last read (after the limiter), and before it (over 1: the limiter
    /// kept a sample from clipping); its average level (after the limiter, a VU meter's bar)
    public let masterPeak = Atomic<UInt32>(0), masterPrePeak = Atomic<UInt32>(0)
    public let masterAvg = AvgMeter(), hpAvg = AvgMeter()
    /// Headphones (two-deck mode): while `cueSend` is on, each block's headphone mix goes into `cueRing` for the
    /// headphone device to play. It is the cued decks before their faders (with the main mix's headroom) blended with
    /// the main mix by `cueMix` (0 cue only … 1 main only), × `hpGain`, never above 0.98.
    public let cueRing = CueRing()
    public let cueSend = Atomic<Bool>(false)
    /// BROADCAST: while `castSend` is on, what this output plays also goes into `castRing` (Broadcast.swift reads it).
    public let castRing = CastRing()
    public let castSend = Atomic<Bool>(false)
    /// RECORD (TWO / FOUR DECK's record button, SessionRecorder.swift): the same, for the recording (its own reader).
    public let recRing = CastRing(seconds: 8)
    public let recSend = Atomic<Bool>(false)
    let cueMixBits = Atomic<UInt32>(Float(0.5).bitPattern), hpGainBits = Atomic<UInt32>(Float(1).bitPattern)
    /// The loudest headphone sample since it was last read.
    public let hpPeak = Atomic<UInt32>(0)
    private let hpL = UnsafeMutablePointer<Float>.allocate(capacity: 16384), hpR = UnsafeMutablePointer<Float>.allocate(capacity: 16384)
    private var limGain: Float = 1
    private let limRelease: Float = 1 - expf(-1 / (0.12 * Float(sampleRate)))
    /// While set, nothing plays and no move fires; positions, gains and queued moves wait as they are.
    public let paused = Atomic<Bool>(false)
    public let engine = AVAudioEngine()
    private var node: AVAudioSourceNode?
    private var deviceWatch: NSObjectProtocol?
    /// The chosen output device (nil: the system default); kept across device changes while it's connected.
    public var outputUID: String?
    public let callbacks = Atomic<Int>(0), lateCallbacks = Atomic<Int>(0), maxRenderNanos = Atomic<Int>(0)
    /// The worst render since the app's telemetry last took it (it sets this back to 0: SetLog.swift).
    public let windowMaxRenderNanos = Atomic<Int>(0)
    private var lastTicks: UInt64 = 0
    // where each deck stood after the last block, and when that block was asked for, published together (shownSeq is odd
    // while they're written): a deck's place moves a block at a time, so read by itself it's up to a block old (drawnFrame)
    private let shownSeq = Atomic<UInt64>(0), shownTicks = Atomic<UInt64>(0)
    private func publishShown(_ ticks: UInt64) {
        shownSeq.add(1, ordering: .sequentiallyConsistent)
        for d in decks { d.shownPos.store(d.position, ordering: .relaxed) }
        shownTicks.store(ticks, ordering: .relaxed)
        shownSeq.add(1, ordering: .sequentiallyConsistent)
    }
    /// A playing deck's place (as `reportFrame`) at `ticks` (mach time), carried on from its last block at its speed: it
    /// moves evenly, for drawing. Nil where that can't be told: not playing, held or coasting, or just jumped.
    public func drawnFrame(_ i: Int, at ticks: UInt64) -> Double? {
        let d = decks[i]
        guard d.isPlaying, d.direct == nil, !d.scratching.load(ordering: .relaxed), !paused.load(ordering: .relaxed) else { return nil }
        for _ in 0..<4 {
            let s = shownSeq.load(ordering: .sequentiallyConsistent)
            guard s & 1 == 0 else { continue }
            let p = d.shownPos.load(ordering: .relaxed), t = shownTicks.load(ordering: .relaxed)
            guard shownSeq.load(ordering: .sequentiallyConsistent) == s else { continue }
            guard t != 0, ticks >= t else { return nil }
            let age = Double((ticks - t) * UInt64(timebase.numer) / UInt64(timebase.denom)) / 1e9
            let f = Double(p - d.inputLatency) + age * sampleRate * rate(of: i)
            return age < 0.1 && abs(f - Double(d.reportFrame)) < 0.03 * sampleRate ? max(Double(-Deck.preroll), f) : nil
        }
        return nil
    }
    private let timebase: mach_timebase_info_data_t = { var t = mach_timebase_info_data_t(); mach_timebase_info(&t); return t }()

    public init(deckCount: Int = 2) {
        decks = (0..<max(2, deckCount)).map { Deck(id: $0) }; decks.forEach { $0.mixerBusy = busy }
        blockPos = [Int](repeating: 0, count: decks.count)
        for (i, d) in decks.enumerated() { d.letGoTarget = { [unowned self] heard, bars in self.letGoTarget(i, heard: heard, bars: bars) } }
    }
    deinit { rDone.deallocate(); hpL.deallocate(); hpR.deallocate(); exL.forEach { $0.deallocate() }; exLim.deallocate(); diag.deallocate() }   // (an export's mixer goes)
    /// (audio thread) each deck's place as this block began, before any of them played it: a deck let go mid-block
    /// is lined up against its partner's place then, as the lock does, whichever plays first
    private var blockPos: [Int] = []
    private let busy = RenderFlag()   // up through each callback: a deck's load waits it out (Deck.mixerBusy)

    public func setMaster(_ i: Int) { master.store(i, ordering: .sequentiallyConsistent) }
    /// Send a deck to the headphones (or not).
    public func setCue(_ i: Int, _ on: Bool) { decks[i].cueOn.store(on, ordering: .releasing) }
    /// The headphones' blend: 0 the cued decks only … 1 the main mix only.
    public func setCueMix(_ v: Float) { cueMixBits.store(max(0, min(1, v)).bitPattern, ordering: .releasing) }
    /// The headphone level, linear.
    public func setHeadphoneGain(_ v: Float) { hpGainBits.store(max(0, min(4, v)).bitPattern, ordering: .releasing) }
    public func takeHeadphonePeak() -> Float { Float(bitPattern: hpPeak.exchange(0, ordering: .relaxed)) }

    /// Queue a move at `frame` of deck `clock`'s audio, for deck `target`. Queue moves in time order.
    @discardableResult
    public func schedule(clock: Int, frame: Int, target: Int, _ a: MixAction) -> Bool {
        let h = rHead.load(ordering: .relaxed), t = rTail.load(ordering: .acquiring)
        if h - t >= Mixer.ringSize { return false }
        let k = h % Mixer.ringSize
        rClock[k] = clock; rFrame[k] = frame; rTarget[k] = target; rAct[k] = a; rDone[k] = false
        rHead.store(h + 1, ordering: .releasing)
        return true
    }
    /// Drop every queued move (e.g. Auto-DJ stopped). Call while the clock deck isn't consuming them, or accept
    /// that one may still fire this block.
    public func clearMoves() { rTail.store(rHead.load(ordering: .relaxed), ordering: .sequentiallyConsistent) }
    /// Drop the queued moves due at or after `frame` (on their clock deck), keeping the earlier ones, so a plan can
    /// be edited and its later moves sent again. The queue is in time order, so they are the newest ones: the head
    /// steps back to the first of them. `frame` must be ahead of what the clock deck has been fed (the page leaves
    /// a second), or a move being read now could be overwritten.
    public func clearMoves(from frame: Int) {
        let t = rTail.load(ordering: .acquiring), h = rHead.load(ordering: .relaxed)
        var i = t
        while i < h && rFrame[i % Mixer.ringSize] < frame { i += 1 }
        rHead.store(i, ordering: .sequentiallyConsistent)
    }
    public var masterIndex: Int { master.load(ordering: .relaxed) }
    /// Lock deck `1 - master` to the master's beat phase (the whole-beat offset is whatever it currently is, so
    /// the follower may jump or loop on its beats and stay in sync). `offsetBeats` is ignored (kept for callers).
    public func lock(offsetBeats: Int = 0) { follow.store(true, ordering: .releasing) }
    /// Nothing follows any more (the Auto-DJ's lock, and every deck's sync).
    public func unlock() { follow.store(false, ordering: .releasing); decks.forEach { $0.syncOn.store(false, ordering: .releasing) } }
    /// The Auto-DJ's partner lock off (decks with sync on keep following: MASHUP's acapellas).
    public func releaseFollow() { follow.store(false, ordering: .releasing) }
    public var isLocked: Bool { follow.load(ordering: .acquiring) || decks.contains { $0.syncOn.load(ordering: .acquiring) } }
    /// Two- / four-deck mode: deck `i` follows the master (`mul` of its beats per master beat: ½, 1 or 2), or plays free.
    public func setSync(_ i: Int, _ on: Bool, mul: Double = 1) {
        decks[i].syncMulBits.store((mul > 0 ? mul : 1).bitPattern, ordering: .releasing)
        decks[i].followFracBits.store(0.0.bitPattern, ordering: .releasing)
        decks[i].syncOn.store(on, ordering: .releasing)
    }
    public func isSynced(_ i: Int) -> Bool { decks[i].syncOn.load(ordering: .acquiring) }
    public func syncMul(_ i: Int) -> Double { Double(bitPattern: decks[i].syncMulBits.load(ordering: .acquiring)) }
    /// The follower's beats per master beat (½, 1 or 2).
    public func setBeatMul(_ m: Double) { beatMulBits.store((m > 0 ? m : 1).bitPattern, ordering: .releasing) }
    public var beatMul: Double { Double(bitPattern: beatMulBits.load(ordering: .acquiring)) }
    /// Two-deck mode: put deck `i` on the master's beat phase now (to its nearest beat), so a synced deck starts (or
    /// syncs) already locked instead of the lock pulling it in over a couple of seconds.
    public func align(_ i: Int) { align(i, to: masterIndex, ratio: beatMul, bars: false) }
    /// Put deck `i` on deck `j`'s beat phase now, moving only deck `i`. `ratio`: deck i's beats per deck j beat (the
    /// beat multiple, or its inverse when `i` is the master). `bars`: also on the same beat of the bar (both decks'
    /// bars known), at most half a bar away; otherwise the nearest beat. Positions are compared as heard (less each
    /// stretcher's input latency), the way the lock compares them. Deck `i`'s record held (a platter, a scratch): it's
    /// put there under the hand (`moveRecord`), `lead` frames on (a held start: the ground the platter's spin-up
    /// loses against an instant start), as a seek or a jump would be written over or wait for the record's let-go.
    /// `within` (beats): nearer than that, it's left where it is (the lock eases it in, no step). Returns how far it
    /// moved, beats (0: not).
    @discardableResult
    public func align(_ i: Int, to j: Int, ratio: Double = 1, bars: Bool = false, lead: Int = 0, within: Double = 0) -> Double {
        guard i != j else { return 0 }
        let dj = decks[j], di = decks[i], fj = Double(dj.position - dj.inputLatency)
        let (at, d) = lineUp(di, at: Double(di.position - di.inputLatency), with: dj, at: fj, ratio: ratio, bars: bars)
        if isSynced(i) && j == masterIndex { keepFrac(di, at: at, partner: dj, at: fj, ratio: ratio) }
        if abs(d) < within { return 0 }
        let to = at + di.inputLatency
        // (held: its place reads as the scratch's, the heard frame `heardLag` behind, as `hold(at:)` sets it at once)
        if di.scratching.load(ordering: .acquiring) { di.moveRecord(to: to - di.heardLag + lead) }
        else if di.isPlaying { di.now(.jump(to: to)) } else { di.seek(frame: to) }
        return d
    }
    /// Where deck `di`, at `fi` (its fed place less its stretcher's input delay), goes to be on the beat phase of deck
    /// `dj` at `fj` (the same), and how far that is (in di's beats): the nearest beat, or with `bars` the same beat of
    /// the bar, at most half a bar away (see align). Not before the song's start: then a beat (a bar) on.
    func lineUp(_ di: Deck, at fi: Double, with dj: Deck, at fj: Double, ratio: Double, bars: Bool) -> (at: Int, beats: Double) {
        let bj = dj.beatAt(frame: fj), bi = di.beatAt(frame: fi)
        let target = ratio * bj
        var d = target - bi; d -= d.rounded()
        var step = 1.0
        if bars && di.beatsPerBar > 0 && dj.beatsPerBar > 0 {
            // where deck j is in its bar, in deck i's beats; deck i goes to the same place in its own bar
            let pb = Double(di.beatsPerBar), mod = { (x: Double, n: Double) in x - (x / n).rounded(.down) * n }
            let want = mod(ratio * mod(bj - Double(dj.downbeat), Double(dj.beatsPerBar)), pb)
            var e = want - mod(bi - Double(di.downbeat), pb)
            e = mod(e + pb / 2, pb) - pb / 2   // the nearer way round: within half a bar
            d = e; step = pb
        }
        // that position, unless it's before the song's start (a deck cued at 0:00): then a beat (a bar) on
        var to = Int(di.frameAt(beat: bi + d).rounded())
        while to + di.inputLatency < 0 { d += step; to = Int(di.frameAt(beat: bi + d).rounded()) }
        return (to, d)
    }
    /// The lock holds a synced deck where a line-up put it against the master: with bars at a beat multiple under 1, that
    /// can be the master's odd beat (½), not a whole beat (the lock pulled it half a beat away again, at its 10% limit)
    private func keepFrac(_ di: Deck, at f: Int, partner dj: Deck, at fj: Double, ratio: Double) {
        let x = di.beatAt(frame: Double(f)) - ratio * dj.beatAt(frame: fj)
        di.followFracBits.store((x - x.rounded()).bitPattern, ordering: .releasing)
    }
    /// Deck `i`, synced, follows a new master (the crown handed over as they play): it stays where it is, no move, the
    /// lock holding the whole beat it's on (at a multiple under 1, the master's odd beat too: see keepFrac).
    public func keepPhase(_ i: Int) {
        let ms = masterIndex; guard i != ms else { return }
        let di = decks[i], dj = decks[ms], mul = syncMul(i), step = min(1, mul)
        let x = di.beatAt(frame: Double(di.position - di.inputLatency)) - mul * dj.beatAt(frame: Double(dj.position - dj.inputLatency))
        let on = (x / step).rounded() * step
        guard on.isFinite else { return }
        di.followFracBits.store((on - on.rounded()).bitPattern, ordering: .releasing)
    }
    /// The deck deck `i` lines up with as it starts (or is let go): the master, if `i` is synced and the master plays;
    /// `i` being the master, the first other playing deck with sync on (`ratio`: i's beats per its beat). nil: none.
    public func alignPartner(_ i: Int) -> (j: Int, ratio: Double)? {
        let ms = masterIndex
        if isSynced(i) && ms != i { return ms < decks.count && decks[ms].isPlaying ? (ms, syncMul(i)) : nil }
        if ms == i { for f in decks.indices where f != i && decks[f].isPlaying && isSynced(f) { return (f, 1 / syncMul(f)) } }
        return nil
    }
    /// PLAY or SYNC on deck `i` while a hand holds its record (a platter, a jog wheel, the waveform): it isn't lined up
    /// with its partner's beat now (that moved the record out from under the hand: the waveform and the sound jumped
    /// at PLAY), but at the moment it's let go, from there on (`bars`: the same beat of the bar too), if it still plays
    /// then and still has a partner. Was: `align` at once, the record moved under the hand.
    public func alignOnLetGo(_ i: Int, bars: Bool) { decks[i].alignLetGo.store(bars ? 2 : 1, ordering: .releasing) }
    /// A hot cue / CUE preview on deck `i` with sync: on, it plays from the cue at the synced tempo, its beat left as it
    /// is (the lock pulled it to the master's beat, and the decks synced to it to its own); off, the lock again.
    public func setPhaseFree(_ i: Int, _ on: Bool) { decks[i].phaseFree.store(on, ordering: .releasing) }
    /// (audio thread, deck `i`'s record let go at heard frame `h` with alignOnLetGo asked: where it plays on from.
    /// Against the partner's place as this block began, as the lock judges them. Off by under 1/16 of a beat: left
    /// where it is, the lock eases it in (the cueing move, let go on the beat: no step in the sound); else it's put on
    /// the beat, a clean move at the let-go)
    private func letGoTarget(_ i: Int, heard h: Double, bars: Bool) -> Double? {
        guard let p = alignPartner(i), p.j < blockPos.count else { return nil }
        let di = decks[i], dj = decks[p.j]
        // (playing on once let go, its place reads its output delay ahead of what's heard, as the partner's does)
        let fj = Double(blockPos[p.j] - dj.inputLatency)
        let (to, d) = lineUp(di, at: h + Double(di.outputLatency), with: dj, at: fj, ratio: p.ratio, bars: bars)
        let move = abs(d) < 1.0 / 16 ? 0 : d
        if move != 0 && isSynced(i) && p.j == masterIndex { keepFrac(di, at: to, partner: dj, at: fj, ratio: p.ratio) }
        di.letGoMoved.store(move.bitPattern, ordering: .relaxed); di.letGoAligns.add(1, ordering: .releasing)
        return move == 0 ? nil : Double(to - di.outputLatency)
    }
    /// Play the master at `bpm` (0: its own tempo).
    public func setTempo(bpm: Double) { rampB1.store(0, ordering: .relaxed); targetBPMBits.store(bpm.bitPattern, ordering: .releasing) }
    /// Glide the master's tempo from bpm0 to bpm1 between two of its beats.
    public func tempoRamp(fromBeat b0: Double, toBeat b1: Double, bpm0: Double, bpm1: Double) {
        rampB0.store(b0.bitPattern, ordering: .relaxed); rampBPM0.store(bpm0.bitPattern, ordering: .relaxed)
        rampBPM1.store(bpm1.bitPattern, ordering: .relaxed); rampB1.store(b1.bitPattern, ordering: .releasing)
    }
    /// Two-deck mode: a deck's speed (1 = its own tempo; the stretchers keep its key).
    public func setPitch(_ i: Int, _ r: Double) { decks[i].pitchBits.store(max(0.5, min(2, r)).bitPattern, ordering: .releasing) }
    public func setKeyLock(_ i: Int, _ on: Bool) { decks[i].keyLock.store(on, ordering: .releasing) }
    func pitch(_ i: Int) -> Double { Double(bitPattern: decks[i].pitchBits.load(ordering: .acquiring)) }
    public func takeMasterPeak() -> Float { Float(bitPattern: masterPeak.exchange(0, ordering: .relaxed)) }
    public func takeMasterPrePeak() -> Float { Float(bitPattern: masterPrePeak.exchange(0, ordering: .relaxed)) }
    public func rate(of i: Int) -> Double { Double(bitPattern: decks[i].rateBits.load(ordering: .relaxed)) }

    /// The beat a deck will be heard at, `outputLatency` output frames from now (what has been fed, less the
    /// stretcher's input latency).
    public func heardBeat(_ i: Int) -> Double {
        let d = decks[i]
        return d.beatAt(frame: Double(d.position) - Double(d.inputLatency))
    }

    // MARK: audio thread

    public func render(frames n: Int, left: UnsafeMutablePointer<Float>, right: UnsafeMutablePointer<Float>) {
        render(frames: n, mL: left, mR: right, sL: left, sR: right)
        if cueSend.load(ordering: .acquiring) { headphones(n, left, right) }
    }

    /// This block's headphone mix (`main`: the mix as it goes out), into the ring (or `toL` / `toR`: the same
    /// device's headphone outputs, cuePair).
    func headphones(_ n: Int, _ mainL: UnsafeMutablePointer<Float>, _ mainR: UnsafeMutablePointer<Float>,
                    toL: UnsafeMutablePointer<Float>? = nil, toR: UnsafeMutablePointer<Float>? = nil) {
        let n = min(n, 16384)
        let mix = Float(bitPattern: cueMixBits.load(ordering: .acquiring)), g = Float(bitPattern: hpGainBits.load(ordering: .acquiring))
        let held = paused.load(ordering: .acquiring)   // paused: the set's decks didn't play, their pre-fader blocks are old
        let cg = (1 - mix) * headroom * g, mg = mix * g
        hpL.update(repeating: 0, count: n); hpR.update(repeating: 0, count: n)
        for d in decks where (!held || d.independent.load(ordering: .relaxed)) && d.cueOn.load(ordering: .acquiring) {   // (the scratch deck plays on)
            let pL = d.preL, pR = d.preR
            for i in 0..<n { hpL[i] += pL[i]; hpR[i] += pR[i] }
        }
        var pk: Float = 0, sum: Float = 0
        for i in 0..<n {
            var x = hpL[i] * cg + mainL[i] * mg, y = hpR[i] * cg + mainR[i] * mg
            x = max(-0.98, min(0.98, x)); y = max(-0.98, min(0.98, y))
            hpL[i] = x; hpR[i] = y; pk = max(pk, max(abs(x), abs(y))); sum += abs(x) + abs(y)
        }
        if pk > Float(bitPattern: hpPeak.load(ordering: .relaxed)) { hpPeak.store(pk.bitPattern, ordering: .relaxed) }
        hpAvg.add(sum * 0.5, frames: n)
        if let toL, let toR { toL.update(from: hpL, count: n); toR.update(from: hpR, count: n) } else { cueRing.write(hpL, hpR, n) }
    }

    /// Same, with the master and the follower in separate buffers (for measuring them apart). Buffers are cleared.
    /// `iL`, `iR`: given, the independent decks (AUTO-MODE's scratch deck) apart in them (the scratch mix), else with
    /// the others.
    public func render(frames n: Int, mL: UnsafeMutablePointer<Float>, mR: UnsafeMutablePointer<Float>,
                       sL: UnsafeMutablePointer<Float>, sR: UnsafeMutablePointer<Float>,
                       iL: UnsafeMutablePointer<Float>? = nil, iR: UnsafeMutablePointer<Float>? = nil) {
        let left = mL, right = mR
        busy.on.store(true, ordering: .sequentiallyConsistent)
        defer { busy.on.store(false, ordering: .sequentiallyConsistent) }
        let t0 = mach_absolute_time()
        if lastTicks != 0 {
            let gap = Int((t0 - lastTicks) * UInt64(timebase.numer) / UInt64(timebase.denom))
            if Double(gap) > 1.5 * Double(n) / sampleRate * 1e9 { lateCallbacks.add(1, ordering: .relaxed) }
        }
        lastTicks = t0; callbacks.add(1, ordering: .relaxed)
        defer { publishShown(t0) }
        left.update(repeating: 0, count: n); right.update(repeating: 0, count: n)
        if sL != mL { sL.update(repeating: 0, count: n); sR.update(repeating: 0, count: n) }
        if let iL, let iR { iL.update(repeating: 0, count: n); iR.update(repeating: 0, count: n) }
        if paused.load(ordering: .acquiring) {
            // the set frozen; a deck of its own (AUTO-MODE's scratch deck) plays on, at the speed it had
            let ip = indepPair.load(ordering: .relaxed), m = master.load(ordering: .acquiring)
            for s in decks.indices where s != m && decks[s].independent.load(ordering: .relaxed) {
                let r = rate(of: s) > 0 ? rate(of: s) : pitch(s)
                if let iL, let iR { decks[s].render(n: n, rate: r, l: iL, r: iR); continue }
                let mine = ip >= 0 && ip == m
                decks[s].render(n: n, rate: r, l: mine ? left : sL, r: mine ? right : sR)
            }
            return
        }
        var m = master.load(ordering: .acquiring)
        // mixer-level moves due in this block (cue / tempo / master changes), judged on their clock deck at its
        // current speed; deck moves are placed below at their exact sample
        do {
            let t0 = rTail.load(ordering: .relaxed), h = rHead.load(ordering: .acquiring)
            var t = t0
            while t < h {
                let k = t % Mixer.ringSize; t += 1
                if rDone[k] { continue }
                let c = decks[rClock[k]]
                let cRate = rate(of: rClock[k]), cIn = c.isPlaying ? c.blockInput(n: n, rate: cRate) : 0
                guard rFrame[k] < c.position + cIn || !c.isPlaying else { continue }   // (not due: the rest go on)
                if case .deck = rAct[k] { break }   // deck moves are placed after the rates are known (and what follows a due one waits for it)
                applyMix(rAct[k], target: rTarget[k], clock: rClock[k])
                rDone[k] = true; movesDone.add(1, ordering: .relaxed)
                m = master.load(ordering: .acquiring)
            }
            stepTail(t0, h)
        }
        let dm = decks[m]
        // master rate: the target tempo over the master's own local tempo
        let mPos = Double(dm.position)
        var bpm = Double(bitPattern: targetBPMBits.load(ordering: .acquiring))
        let rb1 = Double(bitPattern: rampB1.load(ordering: .acquiring))
        if rb1 > 0 {
            let rb0 = Double(bitPattern: rampB0.load(ordering: .relaxed)), x = dm.beatAt(frame: mPos)
            let k = max(0, min(1, (x - rb0) / max(1e-9, rb1 - rb0)))
            bpm = Double(bitPattern: rampBPM0.load(ordering: .relaxed)) * (1 - k) + Double(bitPattern: rampBPM1.load(ordering: .relaxed)) * k
        }
        let localM = 60 * sampleRate / max(1, dm.beatLength(atFrame: mPos))
        let manualOn = manual.load(ordering: .acquiring)
        let rm = manualOn ? pitch(m) : bpm > 0 ? bpm / localM : Double(bitPattern: masterFixedRate.load(ordering: .acquiring))
        storeRate(m, rm)
        // the other decks' rates: a follower lands its heard beat on the master's heard beat (+ offset) at the end of
        // this block. Followers: the Auto-DJ's (the master's partner, while locked) and every deck with sync on.
        let legacy = follow.load(ordering: .acquiring), partner = m ^ 1
        for s in decks.indices where s != m {
            let ds = decks[s], synced = ds.syncOn.load(ordering: .acquiring)
            var rs = 1.0
            // (not while its record is held: its place is the hand's, so the lock ran to its ±10% limit meanwhile and
            // the deck started off at that speed once let go; it's locked again from its own speed then)
            if (synced || legacy && s == partner) && ds.isPlaying && (!manualOn || dm.isPlaying) && !ds.scratching.load(ordering: .relaxed) {
                // Both stretchers delay their output by the same number of output frames, so whatever is fed at the end
                // of this block is heard at the same moment for both decks: lock the fed positions (less each one's
                // input latency) beat for beat, and what you hear is locked too, whatever the speeds do meanwhile.
                let mEndFed = mPos + Double(n) * rm
                // the whole-beat offset is whatever the follower has now (so its jumps and loops on beats keep sync);
                // half / double: the follower counts `mul` beats per master beat
                let mul = synced ? Double(bitPattern: ds.syncMulBits.load(ordering: .acquiring)) : Double(bitPattern: beatMulBits.load(ordering: .acquiring))
                let frac = Double(bitPattern: ds.followFracBits.load(ordering: .acquiring))
                let off = (ds.beatAt(frame: Double(ds.position) - Double(ds.inputLatency)) - mul * dm.beatAt(frame: mPos - Double(dm.inputLatency)) - frac).rounded() + frac
                let want = mul * dm.beatAt(frame: mEndFed - Double(dm.inputLatency)) + off
                let nominal = mul * ds.beatLength(atFrame: Double(ds.position)) / max(1, dm.beatLength(atFrame: mPos)) * rm
                let needFed = ds.frameAt(beat: want) + Double(ds.inputLatency)
                rs = (needFed - Double(ds.position)) / Double(n)
                rs = max(nominal * 0.9, min(nominal * 1.1, rs))   // never more than ±10% off the nominal speed
                // (a hot cue / CUE preview on it or on the master: the tempo only, until the cue's let go)
                if ds.phaseFree.load(ordering: .relaxed) || dm.phaseFree.load(ordering: .relaxed) { rs = nominal }
            } else if ds.independent.load(ordering: .relaxed) {
                rs = pitch(s)
                if ds.matchTempo.load(ordering: .relaxed) && dm.isPlaying {   // the set's tempo now, no phase lock
                    var r = rm * localM / max(1, 60 * sampleRate / max(1, ds.beatLength(atFrame: Double(ds.position))))
                    if r.isFinite && r > 0 {   // (0 or an infinity: the halving / doubling below never ended, on the audio thread)
                        while r > 1.42 { r /= 2 }
                        while r < 0.71 { r *= 2 }
                        rs = r
                    }
                }
            } else if manualOn {
                rs = pitch(s)
            } else if ds.isPlaying {
                rs = bpm > 0 ? bpm / (60 * sampleRate / max(1, ds.beatLength(atFrame: Double(ds.position)))) : 1.0
            }
            storeRate(s, rs)
        }
        // deck moves due in this block, placed on the exact sample of their target deck
        do {
            let t0 = rTail.load(ordering: .relaxed), h = rHead.load(ordering: .acquiring)
            var t = t0
            while t < h {
                let k = t % Mixer.ringSize; t += 1
                if rDone[k] { continue }
                let ci = rClock[k], c = decks[ci], cRate = rate(of: ci)
                // a move on a clock that has stopped (its track ended) fires now, so it can't hold up the queue;
                // deck actions for a stopped target are dropped by that deck
                let live = c.isPlaying, cIn = live ? c.blockInput(n: n, rate: cRate) : 0
                guard !live || rFrame[k] < c.position + cIn else { continue }   // (not due: the rest go on)
                let srcOff = live ? max(0, rFrame[k] - c.position) : 0
                if case let .deck(a) = rAct[k] {
                    let ti = rTarget[k], tr = decks[ti], tRate = rate(of: ti)
                    let off = ti == ci ? srcOff : Int((Double(srcOff) / max(1e-6, cRate) * tRate).rounded())
                    tr.addPending(offset: min(max(0, off), tr.blockInput(n: n, rate: tRate) - 1), a)
                } else {
                    applyMix(rAct[k], target: rTarget[k], clock: ci)
                }
                rDone[k] = true; movesDone.add(1, ordering: .relaxed)
            }
            stepTail(t0, h)
        }
        for s in decks.indices where s < blockPos.count { blockPos[s] = decks[s].position }
        dm.render(n: n, rate: rm, l: left, r: right)
        // (a deck of its own (AUTO-MODE's scratch deck) given to a controller deck: on that deck's pair, whichever the
        // master is; else with the other decks)
        let ip = indepPair.load(ordering: .relaxed)
        for s in decks.indices where s != m {
            let ind = decks[s].independent.load(ordering: .relaxed)
            if ind, let iL, let iR { decks[s].render(n: n, rate: rate(of: s), l: iL, r: iR); continue }
            let mine = ip >= 0 && ip == m && ind
            decks[s].render(n: n, rate: rate(of: s), l: mine ? left : sL, r: mine ? right : sR)
        }
        if sL == mL && limiterOn.load(ordering: .relaxed) {   // the summed mix (not when measured apart)
            let pre = limit(left, right, n, &limGain)
            if pre > Float(bitPattern: masterPrePeak.load(ordering: .relaxed)) { masterPrePeak.store(pre.bitPattern, ordering: .relaxed) }
        }
        if sL == mL {
            var pk = Float(bitPattern: masterPeak.load(ordering: .relaxed)), sum: Float = 0
            for i in 0..<n { pk = max(pk, max(abs(left[i]), abs(right[i]))); sum += abs(left[i]) + abs(right[i]) }
            if !sum.isFinite {   // a NaN or an infinity never reaches the output (or the meters: their JSON would throw)
                for i in 0..<n { if !left[i].isFinite { left[i] = 0 }; if !right[i].isFinite { right[i] = 0 } }
                sum = 0; pk = 0; limGain = 1
            }
            masterPeak.store(pk.bitPattern, ordering: .relaxed)
            masterAvg.add(sum * 0.5, frames: n)
        }
        let took = Int((mach_absolute_time() - t0) * UInt64(timebase.numer) / UInt64(timebase.denom))
        if took > maxRenderNanos.load(ordering: .relaxed) { maxRenderNanos.store(took, ordering: .relaxed) }
        if took > windowMaxRenderNanos.load(ordering: .relaxed) { windowMaxRenderNanos.store(took, ordering: .relaxed) }
    }

    /// Headroom, then a peak limiter with gain `gain` (kept between blocks): the gain drops at once to keep a sample
    /// under the ceiling and recovers smoothly. Returns the loudest sample before it.
    @discardableResult
    private func limit(_ l: UnsafeMutablePointer<Float>, _ r: UnsafeMutablePointer<Float>, _ n: Int, _ gain: inout Float) -> Float {
        var g = gain, pre: Float = 0
        for i in 0..<n {
            let a = l[i] * headroom, b = r[i] * headroom, pk = max(abs(a), abs(b))
            pre = max(pre, pk)
            g = limiterGain(g, pk, ceiling: ceiling, release: limRelease)
            l[i] = a * g; r[i] = b * g
        }
        gain = g
        return pre
    }

    /// The queue's tail past the moves done (unless it was cleared meanwhile: then as clearMoves left it)
    private func stepTail(_ t0: Int, _ h: Int) {
        var t = t0
        while t < h && rDone[t % Mixer.ringSize] { t += 1 }
        if t != t0 { _ = rTail.compareExchange(expected: t0, desired: t, ordering: .releasing) }
    }
    private func applyMix(_ a: MixAction, target: Int, clock: Int) {
        switch a {
        case .deck: break
        case let .cue(beat, atClockBeat, mul):
            let d = decks[target], c = decks[clock]
            // fed positions are locked (less each deck's input latency): place the target so that when the clock
            // deck is heard at `atClockBeat`, the target is heard at `beat` (counting `mul` of its beats per clock beat)
            let cHeard = c.beatAt(frame: Double(c.position) - Double(c.inputLatency))
            let f = d.frameAt(beat: beat - mul * (atClockBeat - cHeard)) + Double(d.inputLatency)
            d.setGain(.vocals, 0, rampFrames: 1); d.setGain(.drums, 0, rampFrames: 1); d.setGain(.otherBass, 0, rampFrames: 1)
            d.seek(frame: Int(f.rounded())); d.play()
            let x = beat - mul * atClockBeat   // where its beats fall against the clock's, less whole beats
            d.followFracBits.store((x - x.rounded()).bitPattern, ordering: .releasing)
            if d.syncOn.load(ordering: .acquiring) { d.syncMulBits.store(mul.bitPattern, ordering: .releasing) }
            else { beatMulBits.store(mul.bitPattern, ordering: .releasing) }
            follow.store(true, ordering: .releasing)
        case let .syncMul(mul):
            let d = decks[target], dm = decks[master.load(ordering: .acquiring)]
            let x = d.beatAt(frame: Double(d.position) - Double(d.inputLatency)) - mul * dm.beatAt(frame: Double(dm.position) - Double(dm.inputLatency))
            d.syncMulBits.store(mul.bitPattern, ordering: .releasing)
            d.followFracBits.store((x - x.rounded()).bitPattern, ordering: .releasing)
        case let .tempoRamp(b0, b1, bpm0, bpm1): tempoRamp(fromBeat: b0, toBeat: b1, bpm0: bpm0, bpm1: bpm1)
        case let .setMaster(bpm):
            master.store(target, ordering: .sequentiallyConsistent)
            beatMulBits.store(1.0.bitPattern, ordering: .releasing)   // (nothing follows as the partner until a cue says so)
            rampB1.store(0, ordering: .relaxed); targetBPMBits.store(bpm.bitPattern, ordering: .releasing)
        case .unlock: follow.store(false, ordering: .releasing)
        }
    }

    /// Start output on the device `deviceUID` (nil: the system default).
    public func startOutput(bufferFrames want: UInt32 = 256, volume: Float = 1, deviceUID: String? = nil) throws {
        attachNode(channels: 0)
        engine.mainMixerNode.outputVolume = volume
        outputUID = deviceUID   // (kept when it isn't connected: the default meanwhile, and back on it when it is: followOutput)
        if deviceUID != nil { setOutputDevice(engine, uid: deviceUID) }
        if let au = engine.outputNode.audioUnit {
            var frames = want
            AudioUnitSetProperty(au, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, UInt32(MemoryLayout<UInt32>.size))
        }
        let t0 = DispatchTime.now()
        engine.prepare(); try engine.start(); rememberOutput(engine)
        engineLog("mixer output started on \(currentDevice(engine)?.name ?? "unknown device") in \(msSince(t0)) ms")
        deviceWatch = restartOnDeviceChange(engine, label: "mixer", bufferFrames: want, output: { [weak self] in
            self.map { ($0.engine, $0.outputUID) }
        })
    }

    // ---- an external mixer (a controller with a mixer of its own, as the Rane ONE): each deck unmixed on its own pair
    // of the device's outputs (the master deck's and the other's, as the split render gives them: deck 1 on 1-2, deck 2
    // on 3-4), each through its own limiter; the device's faders, EQ, crossfader and cue do the mixing
    /// The device's channel count while on (0: off, the summed mix on 1-2).
    public private(set) var externalChannels = 0
    private let exL = (0..<6).map { _ in UnsafeMutablePointer<Float>.allocate(capacity: 16384) }
    private let exLim: UnsafeMutablePointer<Float> = { let p = UnsafeMutablePointer<Float>.allocate(capacity: 3); p.initialize(repeating: 1, count: 3); return p }()   // (no allocation on the audio thread)
    /// The output node: the summed mix (`channels` 0, through the main mixer), or `channels` outputs (straight to the
    /// device), the decks on their pairs.
    private func attachNode(channels: Int, cuePair: Bool = false) {
        if let old = node { engine.detach(old); node = nil }
        var ch = channels > 0 ? max(4, channels) : 2
        // (more than two channels need a layout: each one on its own, in order; if the format can't be made, the mix)
        var made: AVAudioFormat? = nil
        if ch > 2, let lay = AVAudioChannelLayout(layoutTag: kAudioChannelLayoutTag_DiscreteInOrder | UInt32(ch)) {
            made = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: sampleRate, interleaved: false, channelLayout: lay)
        }
        if made == nil { ch = 2; made = AVAudioFormat(standardFormatWithSampleRate: sampleRate, channels: 2) }
        guard let fmt = made else { return }
        unowned(unsafe) let me = self
        let node = AVAudioSourceNode(format: fmt) { _, _, frameCount, abl -> OSStatus in
            me.heartbeat.beat()   // (the output's alive: OutputHeartbeat)
            let bufs = UnsafeMutableAudioBufferListPointer(abl), n = Int(frameCount)
            guard bufs.count >= 2, let l = bufs[0].mData?.assumingMemoryBound(to: Float.self),
                  let r = bufs[1].mData?.assumingMemoryBound(to: Float.self) else { return noErr }
            // (a controller's own sound card, no mixer of its own: the mix on 1-2, the headphones on 3-4)
            if cuePair, bufs.count >= 4, n <= 16384, let l2 = bufs[2].mData?.assumingMemoryBound(to: Float.self), let r2 = bufs[3].mData?.assumingMemoryBound(to: Float.self) {
                for b in bufs.dropFirst(4) { if let d = b.mData { memset(d, 0, Int(b.mDataByteSize)) } }
                me.render(frames: n, mL: l, mR: r, sL: l, sR: r)
                me.headphones(n, l, r, toL: l2, toR: r2)
                QuitFade.apply(&me.quitGain, n, l, r, l2, r2)
                if me.castSend.load(ordering: .acquiring) { me.castRing.write(l, r, n) }   // BROADCAST
                if me.recSend.load(ordering: .acquiring) { me.recRing.write(l, r, n) }     // RECORD
                return noErr
            }
            if bufs.count >= 4, n <= 16384, let l2 = bufs[2].mData?.assumingMemoryBound(to: Float.self), let r2 = bufs[3].mData?.assumingMemoryBound(to: Float.self) {
                for b in bufs.dropFirst(4) { if let d = b.mData { memset(d, 0, Int(b.mDataByteSize)) } }
                let sm = me.indepPair.load(ordering: .relaxed) >= 0   // (the scratch mix)
                me.render(frames: n, mL: me.exL[0], mR: me.exL[1], sL: me.exL[2], sR: me.exL[3], iL: sm ? me.exL[4] : nil, iR: sm ? me.exL[5] : nil)
                me.limit(me.exL[0], me.exL[1], n, &me.exLim[0]); me.limit(me.exL[2], me.exL[3], n, &me.exLim[1])
                if sm { me.limit(me.exL[4], me.exL[5], n, &me.exLim[2]) }
                let first = me.master.load(ordering: .relaxed) == 0   // (the master deck rendered into the first pair)
                let (aL, aR, bL, bR) = first ? (me.exL[0], me.exL[1], me.exL[2], me.exL[3]) : (me.exL[2], me.exL[3], me.exL[0], me.exL[1])
                l.update(from: aL, count: n); r.update(from: aR, count: n); l2.update(from: bL, count: n); r2.update(from: bR, count: n)
                if sm { me.renderScratchMix(n, l, r, l2, r2) }
                me.renderFXReturn(bufs, n, l, r, l2, r2)   // (by the paddles: a channel to the FX return)
                QuitFade.apply(&me.quitGain, n, l, r, l2, r2)
                // the meters and BROADCAST: the two together
                if sm { for i in 0..<n { aL[i] += me.exL[4][i]; aR[i] += me.exL[5][i] } }   // (the scratch deck in them too)
                var pk = Float(bitPattern: me.masterPeak.load(ordering: .relaxed)), sum: Float = 0
                for i in 0..<n { let x = aL[i] + bL[i], y = aR[i] + bR[i]; me.exL[0][i] = x; me.exL[1][i] = y; pk = max(pk, max(abs(x), abs(y))); sum += abs(x) + abs(y) }
                me.masterPeak.store(pk.bitPattern, ordering: .relaxed); me.masterAvg.add(sum * 0.5, frames: n)
                if me.castSend.load(ordering: .acquiring) { me.castRing.write(me.exL[0], me.exL[1], n) }
                if me.recSend.load(ordering: .acquiring) { me.recRing.write(me.exL[0], me.exL[1], n) }
                return noErr
            }
            me.render(frames: n, left: l, right: r)
            QuitFade.apply(&me.quitGain, n, l, r)
            if me.castSend.load(ordering: .acquiring) { me.castRing.write(l, r, n) }   // BROADCAST
            if me.recSend.load(ordering: .acquiring) { me.recRing.write(l, r, n) }     // RECORD
            return noErr
        }
        self.node = node
        engine.attach(node)
        if ch > 2 { engine.connect(node, to: engine.outputNode, format: fmt) } else { engine.connect(node, to: engine.mainMixerNode, format: fmt) }
    }
    // ---- the FX return (a mixer with software effects: the Rane ONE MKII)
    var quitGain: Float = 1                                  // (the output render's: QuitFade)
    private let fxRetFirst = Atomic<Int>(-1)                 // the first return channel (deck 1's pair; deck 2's after), -1: off
    // (for the log: the returns' loudest since last asked. Written by the audio thread, read and cleared by the main
    // one: a diagnostic, races don't matter)
    private let diag: UnsafeMutablePointer<Float> = { let p = UnsafeMutablePointer<Float>.allocate(capacity: 3); p.initialize(repeating: 0, count: 3); return p }()
    public func takeReturnPeaks() -> (ret1: Float, ret2: Float, master: Float) {
        let r = (diag[0], diag[1], diag[2]); diag[0] = 0; diag[1] = 0; diag[2] = 0; return r
    }
    /// The output's channel map (the engine's channels to the device's), for the log.
    public var outputChannelMap: [Int32] {
        guard let au = engine.outputNode.audioUnit else { return [] }
        var size: UInt32 = 0
        guard AudioUnitGetPropertyInfo(au, kAudioOutputUnitProperty_ChannelMap, kAudioUnitScope_Output, 0, &size, nil) == noErr, size > 0 else { return [] }
        var m = [Int32](repeating: -9, count: Int(size) / 4)
        return AudioUnitGetProperty(au, kAudioOutputUnitProperty_ChannelMap, kAudioUnitScope_Output, 0, &m, &size) == noErr ? m : []
    }
    /// The mixer's FX return (from output channel `returnFirst`, a pair a deck: decks 1 and 2), nil: none. The Rane
    /// ONE MKII mixes its FX return into its output whatever its paddle does (the log: a buzz on the return sounded with
    /// the paddle down and the fader down), and with a paddle on it cuts that channel. So a deck's effects run in the
    /// deck as without the Rane, and its paddle (`setPaddle`) moves the deck from its channel to the return: paddle
    /// off, the channel (the return silent); on, the return (the channel silent), a 10 ms crossfade. Either way it's
    /// heard once, and with its effects only while the paddle is on (the page arms them with it).
    public func setFXReturn(returnFirst: Int?) {
        fxRetFirst.store(returnFirst ?? -1, ordering: .releasing)
        for d in decks.prefix(2) { d.effectsOnReturn.store(false, ordering: .releasing) }
    }
    /// A deck's FX paddle (on: the deck to the FX return; see setFXReturn).
    public func setPaddle(_ k: Int, _ on: Bool) { if k == 0 { paddle0.store(on, ordering: .releasing) } else if k == 1 { paddle1.store(on, ordering: .releasing) } }
    private let paddle0 = Atomic<Bool>(false), paddle1 = Atomic<Bool>(false)
    private var retGain: (Float, Float) = (0, 0)              // (audio thread: each deck's share on the return, gliding)
    /// Audio thread: decks 1 and 2 between their channel (`chL`… : the outputs, already written) and the return, by
    /// their paddles. `own…`: each deck's output.
    private func renderFXReturn(_ bufs: UnsafeMutableAudioBufferListPointer, _ n: Int,
                                _ c0L: UnsafeMutablePointer<Float>, _ c0R: UnsafeMutablePointer<Float>, _ c1L: UnsafeMutablePointer<Float>, _ c1R: UnsafeMutablePointer<Float>) {   // (no allocation)
        let rf = fxRetFirst.load(ordering: .acquiring)
        guard rf >= 0, bufs.count >= rf + 4, n <= 16384 else { return }
        let step: Float = 1 / (0.01 * Float(sampleRate))
        for k in 0..<2 {
            let to: Float = (k == 0 ? paddle0.load(ordering: .acquiring) : paddle1.load(ordering: .acquiring)) ? 1 : 0
            guard let rl = bufs[rf + 2 * k].mData?.assumingMemoryBound(to: Float.self), let rr = bufs[rf + 2 * k + 1].mData?.assumingMemoryBound(to: Float.self) else { continue }
            let cl = k == 0 ? c0L : c1L, cr = k == 0 ? c0R : c1R
            var g = k == 0 ? retGain.0 : retGain.1
            var pk: Float = 0
            for i in 0..<n {
                g = to > g ? min(to, g + step) : max(to, g - step)
                rl[i] = cl[i] * g; rr[i] = cr[i] * g; cl[i] *= 1 - g; cr[i] *= 1 - g
                pk = max(pk, max(abs(rl[i]), abs(rr[i])))
            }
            if k == 0 { retGain.0 = g } else { retGain.1 = g }
            if pk > diag[k] { diag[k] = pk }
        }
    }
    // ---- the scratch mix: AUTO-MODE's scratch deck on a controller deck (indepPair). The scratch deck plays on its
    // controller deck's own channel (outputs 1-2 or 3-4), unmixed: the Rane's line fader, EQ, crossfader and CUE work
    // on it in the hardware, as on any deck. The set's two decks go out together on the other channel (the outputs
    // every other song of the set plays on anyway), under that channel's line fader, EQ and crossfader side: turning
    // the scratch deck on mid-song, the set carries on there. (Before: the set on the FX returns, which the Rane
    // didn't play with its paddles off: the music stopped when the scratch deck came on. Before that: the scratch
    // deck on outputs 5-6, the sampler input, where its CUE never reached it.)
    private let xfadeBits = Atomic<UInt32>(Float(0.5).bitPattern)
    private var smLim: Float = 1   // (audio thread: the set's two decks summed, kept under the ceiling)
    /// The crossfader (0 left … 1 right): kept for the log (the Rane's crossfader works in the hardware).
    public func setCrossfader(_ v: Float) { xfadeBits.store(max(0, min(1, v)).bitPattern, ordering: .releasing) }
    /// The scratch deck's crossfader curve (Settings: 0 smooth … 1 the sharpest cut; the sharpest unless set).
    public func setCrossfaderCurve(_ c: Float) { curveBits.store(max(0, min(1, c)).bitPattern, ordering: .releasing) }
    private let curveBits = Atomic<UInt32>(Float(1).bitPattern)
    /// A deck's level at crossfader `x` (0 left … 1 right) on side `side` (0 left, 1 right), curve `curve` (0 … 1),
    /// as Mixxx's additive crossfader (EngineXfader::getXfadeGains): 1 − d^p, d how far the fader is from the deck's
    /// side, p from 2 (smooth: a gentle fade all the way, −2.5 dB in the middle) to 1000 (full until the last step,
    /// then cut: for scratching; the Rane's crossfader sends 128 steps, so only the end one cuts). twodeck.html's xfGain
    /// is the same.
    public static func scratchCurve(_ x: Float, side: Int, curve: Float = 1) -> Float {
        let d = max(0, min(1, side == 0 ? x : 1 - x)), c = max(0, min(1, curve)), p = 2 * powf(500, c * c)   // (c²: the slider's middle still a fade)
        return max(0, min(1, 1 - powf(d, p)))
    }
    /// mixcheck --scratchchan: the scratch mix on given channels (1-2 / 3-4 holding the set's decks), the scratch
    /// deck's block `sL` / `sR`
    public func scratchMixCheck(_ n: Int, _ c0L: UnsafeMutablePointer<Float>, _ c0R: UnsafeMutablePointer<Float>, _ c1L: UnsafeMutablePointer<Float>, _ c1R: UnsafeMutablePointer<Float>,
                                _ sL: UnsafePointer<Float>, _ sR: UnsafePointer<Float>) {
        exL[4].update(from: sL, count: n); exL[5].update(from: sR, count: n)
        renderScratchMix(n, c0L, c0R, c1L, c1R)
    }
    /// Audio thread: the set's decks (the channels, written) summed onto the other channel (no louder than the
    /// ceiling), then the scratch deck (exL[4…5]) on its controller deck's channel.
    private func renderScratchMix(_ n: Int, _ c0L: UnsafeMutablePointer<Float>, _ c0R: UnsafeMutablePointer<Float>, _ c1L: UnsafeMutablePointer<Float>, _ c1R: UnsafeMutablePointer<Float>) {   // (no allocation)
        let p = indepPair.load(ordering: .relaxed) == 1 ? 1 : 0
        let (sl, sr, ol, or) = p == 0 ? (c0L, c0R, c1L, c1R) : (c1L, c1R, c0L, c0R)
        var g = smLim
        for i in 0..<n {
            let a = ol[i] + sl[i], b = or[i] + sr[i]
            g = limiterGain(g, max(abs(a), abs(b)), ceiling: ceiling, release: limRelease)
            ol[i] = a * g; or[i] = b * g
        }
        smLim = g
        sl.update(from: exL[4], count: n); sr.update(from: exL[5], count: n)
    }
    /// Each deck to its own outputs (on: the device's output channel count) or the summed mix again (0). Restarts the
    /// output for a moment.
    public func setExternalMixer(channels: Int) {
        let want = channels >= 4 ? channels : 0
        guard want != externalChannels else { return }
        engine.stop(); engine.disconnectNodeOutput(engine.mainMixerNode)
        attachNode(channels: want); externalChannels = want; cuePairOn = false
        if want > 0, let n = node, n.outputFormat(forBus: 0).channelCount < 4 { externalChannels = 0 }   // (no format for it: mixed)
        if want == 0 { engine.connect(engine.mainMixerNode, to: engine.outputNode, format: nil) }
        engine.prepare(); try? engine.start()
    }
    /// A controller with a sound card and no mixer of its own (the Kontrol S3): the mix on its outputs 1-2, the
    /// headphones on 3-4 (no ring: the same device; on with 4 outputs or more). Restarts the output for a moment.
    public private(set) var cuePairOn = false
    public func setCuePair(_ on: Bool) {
        let want = on && outputChannels >= 4
        guard want != cuePairOn else { return }
        if externalChannels > 0 { externalChannels = 0 }
        engine.stop(); engine.disconnectNodeOutput(engine.mainMixerNode)
        attachNode(channels: want ? 4 : 0, cuePair: want); cuePairOn = want
        if want, let n = node, n.outputFormat(forBus: 0).channelCount < 4 { cuePairOn = false }
        if !want { engine.connect(engine.mainMixerNode, to: engine.outputNode, format: nil) }
        engine.prepare(); try? engine.start()
    }
    /// The output device's channel count now.
    public var outputChannels: Int { Int(engine.outputNode.outputFormat(forBus: 0).channelCount) }
    /// From a block leaving the mixer to the speaker (the device's latency and its buffer).
    /// (asked of CoreAudio at most once a second: the pages' tick read it 60 times a second, each a round trip to the
    /// audio system, ~a fifth of the main thread's time, which also carries the controller's presses)
    public var outputLatencySeconds: Double {
        let now = CACurrentMediaTime()
        if now - latencyAsked > 1 || latencyAsked == 0 { latencyCached = engine.outputNode.presentationLatency + 256 / sampleRate; latencyAsked = now }
        return latencyCached
    }
    private var latencyAsked = 0.0, latencyCached = 0.0
    /// Play on another device (nil: the system default). False if it isn't connected.
    @discardableResult
    public func setOutput(uid: String?) -> Bool {
        guard moveOutput(engine, uid: uid, bufferFrames: 256, label: "mixer") else { return false }
        outputUID = uid; return true
    }

    /// After the devices change: back on its device (or the default, as it is now). See followDevice.
    @discardableResult
    public func followOutput(in devs: [OutputDevice]) -> Bool {
        followDevice(engine, uid: outputUID, in: devs, bufferFrames: 256, label: "mixer")
    }
    /// About once a second: restarted if its output stalled (OutputHeartbeat). True if it was.
    public func checkOutput() -> Bool { heartbeat.check(engine, uid: outputUID, bufferFrames: 256, label: "mixer") }
    /// The device it plays on now. `devs`: a device list already made this pass (nil: list them now).
    public func outputName(in devs: [OutputDevice]? = nil) -> String? { currentDevice(engine, in: devs)?.name }
    public let heartbeat = OutputHeartbeat()
}

/// The peak limiter's gain after a sample of peak `pk`: down at once to keep it under `ceiling`, else back up towards
/// 1 by `release` (instant attack, smooth release; the mixer's and the single player's)
@inline(__always) func limiterGain(_ g: Float, _ pk: Float, ceiling: Float, release: Float) -> Float {
    pk * g > ceiling ? ceiling / pk : g + (1 - g) * release
}

/// A level meter's running average (the mean of |sample| since last read), written from the audio thread and read
/// from the main one without locks: the sum in fixed point, and the frames counted
public final class AvgMeter: Sendable {
    private let sum = Atomic<Int>(0), frames = Atomic<Int>(0)
    private static let one: Float = 1_048_576
    public init() {}
    /// `absSum`: the block's mean of |left| and |right| summed over its `frames`
    func add(_ absSum: Float, frames n: Int) {
        guard absSum.isFinite else { return }   // (Int() of a NaN traps: one bad sample ended the app)
        sum.add(Int(max(0, min(absSum, 1e6)) * Self.one), ordering: .relaxed); frames.add(n, ordering: .relaxed)
    }
    /// The average since the last read (0 when nothing played), and start again
    public func take() -> Float {
        let s = sum.exchange(0, ordering: .relaxed), f = frames.exchange(0, ordering: .relaxed)
        return f > 0 ? Float(s) / Self.one / Float(f) : 0
    }
}
