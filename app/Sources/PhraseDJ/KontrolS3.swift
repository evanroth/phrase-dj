// The Traktor Kontrol S3, over USB HID (as Traktor and Mixxx drive it: no MIDI mode, nothing to hold while plugging it
// in). Its reports, from Mixxx's mapping (res/controllers/Traktor-Kontrol-S3-hid-scripts.js) and checked against this
// unit (a capture of every control): byte offsets count the report id as byte 0.
//   • report 1 (22 bytes): the buttons (a bit each), the browse / loop / beatjump encoders (4-bit counters), the jog
//     wheels (0x0E left, 0x12 right: a tick counter, 8 bits, then a 24-bit timer at 400 kHz; 768 ticks a turn) and
//     their touch (0x0A: 0x10 left, 0x20 right);
//   • report 2: every knob and fader, 12 bits each (0 … 4095, little-endian 16-bit words): tempo faders 0x01 / 0x0D
//     (0 at the bottom), channel faders, gain, EQ, the channels' filter knobs, the crossfader (0 left), the
//     headphone mix and level. (The master knob is the hardware's own: it sends nothing.)
//   • output report 0x80: a byte a light (the pads, the deck's buttons and its jog ring, the mixer's buttons); the
//     coloured ones a palette colour + brightness 0 … 3, the plain ones 0 … 0x7F. 0x81: the level meters.
// The S3 has no mixer of its own: its faders, EQ, filter and crossfader work the app's mixer, and its sound card plays
// the mix on outputs 1-2 and the headphones on 3-4 (Mixer.setCuePair). Its presses go to the page as the Rane's do
// (the event "midi" {a, deck, v, shift}); its jog wheels move the engine here, on the HID thread, as they come: touched
// on top, the deck follows the wheel (a scratch); turned by its edge, the deck is nudged faster / slower. The
// crossfader cuts here too (Deck.setCut, 1 ms): the page's level glides over 20 ms, too slow for a scratch.
// Each side plays deck A / B (FOUR DECK: A or C on the left, B or D on the right, its deck buttons); AUTO-MODE's
// scratch deck on a side while it's on there (assign).
import AppKit
import DeckEngine
import IOKit.hid
import os

/// The HID thread needs these controls immediately, even when the page is busy.
private struct S3Controls: Sendable {
    var active = [0, 1]                      // each side's deck (A / C, B / D)
    var assigned: [Int?] = [nil, nil]        // AUTO-MODE: the engine deck a side plays instead (its scratch deck), Controllers.noDeck: none
    var jogOn = [true, true]                 // the JOG button: touching the wheel scratches (off: it only nudges)
    var xfSides: [Int] = [0, 1, -1, -1]      // each engine deck's crossfader side (0 left, 1 right, -1 not on it)
    var xfCurve: Float = 0
    var xf: Float = 0.5
    var shift = [false, false]
    var shifted: Bool { shift[0] || shift[1] }

    // Apply each change under the same lock so an older cut can't overwrite a newer one.
    func applyCuts(_ mixer: Mixer) {
        for (i, dk) in mixer.decks.enumerated() {
            let side = i < xfSides.count ? xfSides[i] : -1
            dk.setCut(side < 0 ? 1 : Mixer.scratchCurve(xf, side: side, curve: xfCurve))
        }
    }
}

/// The manager, device, report buffers and jog history never leave this thread. The main actor
/// posts commands to its run loop, not to a queue that could run alongside a report callback.
private final class S3HID: NSObject {
    static let vendor = 0x17cc, product = 0x1900
    private weak var owner: KontrolS3?
    private let mixer: Mixer
    private let controls: OSAllocatedUnfairLock<S3Controls>
    private var manager: IOHIDManager?
    private var device: IOHIDDevice?
    private let inBuf = UnsafeMutablePointer<UInt8>.allocate(capacity: 256)
    private var r1 = [UInt8](repeating: 0, count: 22), have1 = false
    private var r2 = [Int](repeating: -1, count: 64), sent2 = [Int](repeating: -1, count: 64)   // (by offset: up to 0x3D)
    struct Jog {
        var tick = 0, timer = 0, have = false
        var touched = false, hand = false, deck = -1, loads = 0
        var anchor = 0.0, ticks = 0
        var lastMove = 0.0, bend = 0.0, bendSentAt = 0.0
    }
    private var jog = [Jog(), Jog()]
    static let ticksPerTurn = 768.0, secondsPerTurn = 1.8   // (a turn: 1.8 s of the song, a record at 33⅓)

    init(owner: KontrolS3, mixer: Mixer, controls: OSAllocatedUnfairLock<S3Controls>) {
        self.owner = owner; self.mixer = mixer; self.controls = controls
    }
    deinit { inBuf.deallocate() }

    @MainActor private lazy var thread = Thread(target: self, selector: #selector(hidThread(_:)), object: nil)
    @MainActor func start() {
        thread.name = "Kontrol S3"; thread.qualityOfService = .userInteractive
        thread.start()
    }
    private final class Command: NSObject, Sendable {
        enum Action: Sendable { case releaseHand(Int), resendKnobs, send([UInt8]) }
        let action: Action
        init(_ action: Action) { self.action = action }
    }
    @MainActor private func post(_ action: Command.Action) {
        perform(#selector(handle(_:)), on: thread, with: Command(action), waitUntilDone: false)
    }
    @MainActor func releaseHand(_ s: Int) { post(.releaseHand(s)) }
    @MainActor func resendKnobs() { post(.resendKnobs) }
    @MainActor func send(_ report: [UInt8]) { post(.send(report)) }

    @objc private func handle(_ command: Command) {
        switch command.action {
        case .releaseHand(let s):
            if jog[s].hand { letGo(s) }
        case .resendKnobs:
            for (o, a, deck, _) in Self.knobs where a != "pitch" && sent2[o] >= 0 {
                let raw = sent2[o], v = raw == 2047 || raw == 2048 ? 0.5 : Double(raw) / 4095
                DispatchQueue.main.async { [weak owner] in owner?.queue(a, deck, v) }
            }
        case .send(let report):
            guard let device else { return }
            _ = IOHIDDeviceSetReport(device, kIOHIDReportTypeOutput, CFIndex(report[0]), report, report.count)
        }
    }

    // MARK: the HID thread
    @objc private func hidThread(_: Any?) {
        let m = IOHIDManagerCreate(kCFAllocatorDefault, IOOptionBits(kIOHIDOptionsTypeNone))
        IOHIDManagerSetDeviceMatching(m, [kIOHIDVendorIDKey: Self.vendor, kIOHIDProductIDKey: Self.product] as CFDictionary)
        let me = Unmanaged.passUnretained(self).toOpaque()
        IOHIDManagerRegisterDeviceMatchingCallback(m, { ctx, _, _, dev in
            Unmanaged<S3HID>.fromOpaque(ctx!).takeUnretainedValue().attach(dev)
        }, me)
        IOHIDManagerRegisterDeviceRemovalCallback(m, { ctx, _, _, dev in
            Unmanaged<S3HID>.fromOpaque(ctx!).takeUnretainedValue().detach(dev)
        }, me)
        IOHIDManagerScheduleWithRunLoop(m, CFRunLoopGetCurrent(), CFRunLoopMode.defaultMode.rawValue)
        let r = IOHIDManagerOpen(m, IOOptionBits(kIOHIDOptionsTypeNone))
        if r != kIOReturnSuccess { djLog("controllers: %@: the USB (HID) manager wouldn't open (%d)", KontrolS3.productName, r) }
        manager = m
        // the jog wheels' nudge ends when they stop (nothing more comes)
        let tm = CFRunLoopTimerCreateWithHandler(kCFAllocatorDefault, CFAbsoluteTimeGetCurrent() + 0.05, 0.03, 0, 0) { [weak self] _ in self?.jogWatch() }
        CFRunLoopAddTimer(CFRunLoopGetCurrent(), tm, .defaultMode)
        CFRunLoopRun()
    }
    private func attach(_ dev: IOHIDDevice) {
        guard device == nil else { return }
        let r = IOHIDDeviceOpen(dev, IOOptionBits(kIOHIDOptionsTypeNone))
        guard r == kIOReturnSuccess else { djLog("controllers: %@ found, but it wouldn't open (%d)", KontrolS3.productName, r); return }
        device = dev; have1 = false; r2 = r2.map { _ in -1 }; sent2 = sent2.map { _ in -1 }; kf = kf.map { _ in KnobFilter() }; jog = [Jog(), Jog()]
        IOHIDDeviceRegisterInputReportWithTimeStampCallback(dev, inBuf, 256, { ctx, _, _, _, id, rep, len, _ in
            Unmanaged<S3HID>.fromOpaque(ctx!).takeUnretainedValue().report(Int(id), rep, len)
        }, Unmanaged.passUnretained(self).toOpaque())
        // the knobs and faders where they are now (they only report when they move)
        var b = [UInt8](repeating: 0, count: 64); var n = CFIndex(b.count); b[0] = 2
        // (only as report 2 with its id first: a misread would set every fader wrong)
        if IOHIDDeviceGetReport(dev, kIOHIDReportTypeInput, 2, &b, &n) == kIOReturnSuccess, n >= 0x3F, b[0] == 2 { b.withUnsafeBufferPointer { report(2, UnsafeMutablePointer(mutating: $0.baseAddress!), n) } }
        djLog("controllers: %@ connected (USB HID)", KontrolS3.productName)
        DispatchQueue.main.async { [weak owner] in owner?.setConnected(true) }
    }
    private func detach(_ dev: IOHIDDevice) {
        guard dev == device else { return }
        for s in 0..<2 where jog[s].hand { letGo(s) }
        device = nil
        djLog("controllers: %@ disconnected", KontrolS3.productName)
        DispatchQueue.main.async { [weak owner] in owner?.setConnected(false) }
    }
    /// An input report (HID thread).
    private func report(_ id: Int, _ p: UnsafeMutablePointer<UInt8>, _ len: CFIndex) {
        let b = UnsafeBufferPointer(start: p, count: len)
        // (the report id first when the device numbers its reports)
        let off = b.first == UInt8(id) ? 0 : -1
        func byte(_ i: Int) -> Int { let j = i + off; return j >= 0 && j < b.count ? Int(b[j]) : 0 }
        if id == 1 { report1((0..<22).map { UInt8(byte($0)) }) }
        else if id == 2 { report2 { byte($0) | byte($0 + 1) << 8 } }
    }

    // ---- report 1: buttons, encoders, jog wheels
    enum Btn: Sendable {
        case play, cue, shift, sync, keylock, hotcues, samples, pad(Int), browsePush, preview, star, libFocus, maxLib
        case loopPush, rev, flux, grid, jogBtn, jumpPush, jogTouch
        case deck(Int), pfl(Int), fxOn(Int), fxSel(Int), ext
    }
    // (byte, bit, side (-1 the mixer), button)
    static let buttons: [(Int, UInt8, Int, Btn)] = {
        var t: [(Int, UInt8, Int, Btn)] = []
        func both(_ b: Btn, _ a: Int, _ am: UInt8, _ r: Int, _ rm: UInt8) { t.append((a, am, 0, b)); t.append((r, rm, 1, b)) }
        both(.play, 3, 0x01, 6, 0x02); both(.cue, 2, 0x80, 6, 0x01); both(.shift, 1, 0x01, 4, 0x02); both(.sync, 2, 0x08, 5, 0x10)
        both(.keylock, 2, 0x10, 5, 0x20); both(.hotcues, 2, 0x20, 5, 0x40); both(.samples, 2, 0x40, 5, 0x80)
        both(.pad(1), 3, 0x02, 6, 0x04); both(.pad(2), 3, 0x04, 6, 0x08); both(.pad(3), 3, 0x08, 6, 0x10); both(.pad(4), 3, 0x10, 6, 0x20)
        both(.pad(5), 3, 0x20, 6, 0x40); both(.pad(6), 3, 0x40, 6, 0x80); both(.pad(7), 3, 0x80, 7, 0x01); both(.pad(8), 4, 0x01, 7, 0x02)
        both(.browsePush, 9, 0x01, 9, 0x08); both(.preview, 1, 0x08, 4, 0x10); both(.star, 1, 0x10, 4, 0x20); both(.libFocus, 1, 0x20, 4, 0x40)
        both(.maxLib, 1, 0x40, 4, 0x80); both(.loopPush, 9, 0x04, 9, 0x20); both(.rev, 1, 0x04, 4, 0x08); both(.flux, 1, 0x02, 4, 0x04)
        both(.grid, 1, 0x80, 5, 0x01); both(.jogBtn, 2, 0x01, 5, 0x02); both(.jumpPush, 9, 0x02, 9, 0x10); both(.jogTouch, 10, 0x10, 10, 0x20)
        t += [(2, 0x02, 0, .deck(0)), (2, 0x04, 0, .deck(2)), (5, 0x04, 1, .deck(1)), (5, 0x08, 1, .deck(3))]
        t += [(8, 0x01, -1, .pfl(0)), (8, 0x02, -1, .pfl(1)), (7, 0x80, -1, .pfl(2)), (8, 0x04, -1, .pfl(3))]
        t += [(7, 0x10, -1, .fxOn(0)), (7, 0x20, -1, .fxOn(1)), (7, 0x08, -1, .fxOn(2)), (7, 0x40, -1, .fxOn(3))]
        t += [(8, 0x08, -1, .fxSel(1)), (8, 0x10, -1, .fxSel(2)), (8, 0x20, -1, .fxSel(3)), (8, 0x40, -1, .fxSel(4)), (8, 0x80, -1, .fxSel(0)), (7, 0x04, -1, .ext)]
        return t
    }()
    // the encoders: (byte, high nibble?, side, which: 0 browse, 1 loop, 2 beatjump)
    static let encoders: [(Int, Bool, Int, Int)] = [(11, false, 0, 0), (12, true, 1, 0), (12, false, 0, 1), (13, true, 1, 1), (11, true, 0, 2), (13, false, 1, 2)]

    private func report1(_ b: [UInt8]) {
        let now = CACurrentMediaTime()
        // the first report: the S3 sends one only when something changes, so it's usually the first press itself; the
        // buttons are taken as all up before it (it acts), the encoders and jog wheels as where they are (no turn)
        var old = r1
        if !have1 {
            have1 = true; jogInit(b)
            old = b; for (i, m, _, _) in Self.buttons { old[i] &= ~m }
        }
        r1 = b
        for (i, m, side, btn) in Self.buttons where (old[i] ^ b[i]) & m != 0 {
            let down = b[i] & m != 0
            if case .jogTouch = btn { jogTouch(side, down, now); continue }
            if case .shift = btn { controls.withLock { $0.shift[side] = down } }
            DispatchQueue.main.async { [weak owner] in owner?.pressed(btn, side: side, down: down) }
        }
        for (i, hi, side, which) in Self.encoders {
            let o = hi ? Int(old[i]) >> 4 : Int(old[i]) & 15, v = hi ? Int(b[i]) >> 4 : Int(b[i]) & 15
            guard o != v else { continue }
            let d = ((v - o + 8) & 15) - 8
            DispatchQueue.main.async { [weak owner] in owner?.turned(which, side: side, by: d) }
        }
        for s in 0..<2 { jogMoved(s, b, now) }
    }

    // ---- the jog wheels (HID thread)
    private func jogInit(_ b: [UInt8]) {
        for s in 0..<2 {
            let o = s == 0 ? 0x0E : 0x12
            jog[s].tick = Int(b[o]); jog[s].timer = Int(b[o + 1]) | Int(b[o + 2]) << 8 | Int(b[o + 3]) << 16; jog[s].have = true
            jog[s].touched = b[10] & (s == 0 ? 0x10 : 0x20) != 0
        }
    }
    /// The engine deck side `s` plays now (nil: none).
    private func engineDeck(_ s: Int) -> Int? {
        let d = controls.withLock { $0.assigned[s] ?? $0.active[s] }
        return d < mixer.decks.count ? d : nil
    }
    /// The wheel touched on top: the record held where it is (the deck stops under the hand, as a record does), and
    /// it follows the wheel from there; let go, the deck carries on as it was. (Shift, or JOG off: not held.)
    private func jogTouch(_ s: Int, _ down: Bool, _ now: Double) {
        jog[s].touched = down
        if !down { if jog[s].hand { letGo(s) }; return }
        let (on, sh) = controls.withLock { ($0.jogOn[s], $0.shifted) }
        if on && !sh, let di = engineDeck(s) { _ = hold(s, di) }
    }
    /// The hand takes the record on deck `di` (HID thread): false if it has no song.
    private func hold(_ s: Int, _ di: Int) -> Bool {
        let dk = mixer.decks[di]
        if jog[s].hand && (jog[s].deck != di || dk.loads.load(ordering: .acquiring) != jog[s].loads) { jog[s].hand = false }
        if jog[s].hand { return true }
        guard dk.isLoaded else { return false }
        jog[s].hand = true; jog[s].deck = di; jog[s].loads = dk.loads.load(ordering: .acquiring); jog[s].ticks = 0
        jog[s].anchor = Double(dk.heardFrame)   // (what's heard: the record moves from exactly there)
        dk.scratch(true, from: jog[s].anchor, platter: true)
        return true
    }
    private func jogMoved(_ s: Int, _ b: [UInt8], _ now: Double) {
        let o = s == 0 ? 0x0E : 0x12
        let tick = Int(b[o]), timer = Int(b[o + 1]) | Int(b[o + 2]) << 8 | Int(b[o + 3]) << 16
        var j = jog[s]
        defer { jog[s] = j }
        guard j.have else { j.tick = tick; j.timer = timer; j.have = true; return }
        let d = ((tick - j.tick + 128) & 255) - 128
        guard d != 0 else { return }
        let dt = Double((timer - j.timer) & 0xFFFFFF) / 400_000
        j.tick = tick; j.timer = timer
        let (on, sh) = controls.withLock { ($0.jogOn[s], $0.shifted) }
        guard let di = engineDeck(s) else { return }
        let dk = mixer.decks[di]
        if j.touched && on && !sh {
            // a hand on top: the deck follows the wheel from where it took it (a tick is 1/768 of a turn: 1.8 s / 768 of the song)
            jog[s] = j
            guard hold(s, di) else { return }
            j = jog[s]
            j.ticks += d
            dk.scratch(to: j.anchor + Double(j.ticks) * sampleRate * Self.secondsPerTurn / Self.ticksPerTurn, at: now)
            return
        }
        // turned by its edge (or with shift: a search): nudged faster / slower while it turns, by its speed (a turn a
        // second: ±8%); with shift, a search (a second of the song a tick… a jump, its speed)
        j.lastMove = now
        if sh { let v = Double(d) * 0.25; DispatchQueue.main.async { [weak owner] in owner?.page("seekBy", di, v) }; return }
        let turns = dt > 0 ? Double(d) / Self.ticksPerTurn / max(dt, 0.002) : 0
        j.bend = max(-0.3, min(0.3, turns * 0.08))
        if now - j.bendSentAt > 0.03 { j.bendSentAt = now; let v = j.bend; DispatchQueue.main.async { [weak owner] in owner?.page("jogBend", di, v) } }
    }
    /// Every 30 ms (HID thread): a wheel that stopped turning ends its nudge.
    private func jogWatch() {
        let now = CACurrentMediaTime()
        for s in 0..<2 where jog[s].bend != 0 && now - jog[s].lastMove > 0.08 {
            jog[s].bend = 0
            if let di = engineDeck(s) { DispatchQueue.main.async { [weak owner] in owner?.page("jogBend", di, 0) } }
        }
    }
    private func letGo(_ s: Int) {
        jog[s].hand = false
        if jog[s].deck >= 0 && jog[s].deck < mixer.decks.count { mixer.decks[jog[s].deck].scratch(false) }
    }

    // ---- report 2: knobs and faders (12 bits)
    // (offset, action, deck (-1: the side's deck: tempo), side)
    static let knobs: [(Int, String, Int, Int)] = [
        (0x01, "pitch", -1, 0), (0x0D, "pitch", -1, 1),
        (0x05, "fader", 0, -1), (0x07, "fader", 1, -1), (0x03, "fader", 2, -1), (0x09, "fader", 3, -1),
        (0x11, "trim", 0, -1), (0x13, "trim", 1, -1), (0x0F, "trim", 2, -1), (0x15, "trim", 3, -1),
        (0x25, "eqHi", 0, -1), (0x27, "eqMid", 0, -1), (0x29, "eqLo", 0, -1), (0x2B, "eqHi", 1, -1), (0x2D, "eqMid", 1, -1), (0x2F, "eqLo", 1, -1),
        (0x1F, "eqHi", 2, -1), (0x21, "eqMid", 2, -1), (0x23, "eqLo", 2, -1), (0x31, "eqHi", 3, -1), (0x33, "eqMid", 3, -1), (0x35, "eqLo", 3, -1),
        (0x39, "filter", 0, -1), (0x3B, "filter", 1, -1), (0x37, "filter", 2, -1), (0x3D, "filter", 3, -1),
        (0x0B, "xf", 0, -1), (0x1D, "hpMix", 0, -1), (0x1B, "hpLevel", 0, -1)]
    // The knobs' noise: some of this unit's faders wander while untouched (channel B's: ±100 of 4095, a fresh value
    // every 5 ms, and slow drifts on top), and moving one knob nudges others (the crossfader read ±40 while the
    // headphone level turned). Each control: the median of its last few readings, smoothed, then a dead band it
    // drags along (the channel faders 150, the knobs 48) (so at rest it holds still, and moved it follows, that far behind); its ends snap (fully down / up
    // and the crossfader's cut are exact, at once, from the raw reading), the centre of a knob too (EQ / filter / gain
    // flat). The crossfader lightly (scratch cuts come from its ends), the tempo faders finely (beatmatching).
    struct KnobFilter { var recent: [Int] = [], smooth = -1.0, out = -1.0, edge = 0 }
    private var kf = [KnobFilter](repeating: KnobFilter(), count: 64)
    private func filtered(_ o: Int, _ a: String, _ raw: Int) -> Int {
        var f = kf[o]; defer { kf[o] = f }
        let (n, glide, band, end): (Int, Double, Double, Int) = a == "xf" ? (3, 1, 24, 40) : a == "pitch" ? (3, 1, 6, 8) : a == "fader" ? (9, 0.15, 150, 30) : (5, 0.3, 48, 30)
        // (the ends: entered within `end` of them, left past twice that)
        if f.edge == 0 { f.edge = raw <= end ? -1 : raw >= 4095 - end ? 1 : 0 }
        else if (f.edge < 0 && raw > 2 * end) || (f.edge > 0 && raw < 4095 - 2 * end) { f.edge = 0 }
        f.recent.append(raw); if f.recent.count > n { f.recent.removeFirst() }
        let m = Double(f.recent.sorted()[f.recent.count / 2])
        f.smooth = f.smooth < 0 ? m : f.smooth + (m - f.smooth) * glide
        if f.edge != 0 { f.out = f.edge < 0 ? 0 : 4095; return 4095 * (f.edge + 1) / 2 }
        if f.out < 0 { f.out = f.smooth }
        else if f.smooth > f.out + band { f.out = f.smooth - band }
        else if f.smooth < f.out - band { f.out = f.smooth + band }
        let knob = !["xf", "pitch", "fader", "hpMix", "hpLevel"].contains(a)
        if knob && abs(f.out - 2047.5) <= 48 { return 2047 }
        return Int(f.out.rounded())
    }
    private func report2(_ word: (Int) -> Int) {
        for (o, a, deck, side) in Self.knobs {
            let raw = word(o) & 0xFFF, first = r2[o] < 0
            guard raw != r2[o] else { continue }
            r2[o] = raw
            let out = filtered(o, a, raw)
            guard out != sent2[o] else { continue }
            sent2[o] = out
            let v = out == 2047 || out == 2048 ? 0.5 : Double(out) / 4095
            if a == "xf" { controls.withLock { [mixer] in $0.xf = Float(v); $0.applyCuts(mixer) } }
            if a == "pitch" && first { continue }   // (the tempo faders: from their first move, not where they rest)
            DispatchQueue.main.async { [weak owner] in
                guard let owner else { return }
                if a == "pitch" { if let d = owner.pageDeck(side) { owner.queue(a, d, 1 - v) } }   // (0 at the top: slower, as on a turntable)
                else { owner.queue(a, deck, v) }
            }
        }
    }
}

// MARK: the main thread
@MainActor final class KontrolS3 {
    nonisolated static let productName = "Traktor Kontrol S3"
    private unowned let ctl: Controllers
    private let mixer: Mixer
    private let controls = OSAllocatedUnfairLock(initialState: S3Controls())
    private lazy var hid = S3HID(owner: self, mixer: mixer, controls: controls)
    private(set) var connected = false
    private var deckCount = 2                        // the page's decks (FOUR DECK: 4)
    private var pageLights: [String: Int] = [:]       // the page's light states (MappingEngine.lightKey → value)
    private var sentA: [UInt8] = [], sentAAt = 0.0
    private var sentMeters: [UInt8] = [], sentMetersAt = 0.0
    private var lightTimer: Timer?
    private var fxDeck = 0                            // the deck the FX select buttons arm (the last channel FX button pressed)
    private var pending: [String: (a: String, deck: Int, v: Double)] = [:], flushQueued = false

    init(ctl: Controllers, mixer: Mixer) {
        self.ctl = ctl; self.mixer = mixer
        hid.start()
    }
    fileprivate func setConnected(_ on: Bool) {
        connected = on
        sentA = []; sentMeters = []; pageLights = [:]
        if on {
            lightTimer?.invalidate()
            lightTimer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.showLights() } }
        } else {
            lightTimer?.invalidate(); lightTimer = nil
            for d in mixer.decks { d.setCut(1) }
        }
        ctl.s3Changed()
    }
    /// The page that's open: its decks (2, or FOUR DECK's 4), each engine deck's crossfader side (-1: not on it) and
    /// the curve; the faders and knobs sent again (the page takes them as they are).
    func pageOpened(decks: Int, sides: [Int]?, curve: Float?) {
        deckCount = decks
        controls.withLock { [mixer] state in
            if decks < 4 { state.active = [0, 1] }
            if let sides { state.xfSides = sides }
            if let curve { state.xfCurve = curve }
            state.applyCuts(mixer)
        }
        hid.resendKnobs()
    }
    func setCrossfader(sides: [Int]?, curve: Float?, position: Float?) {
        controls.withLock { [mixer] state in
            if let sides { state.xfSides = sides }
            if let curve { state.xfCurve = curve }
            if let position { state.xf = max(0, min(1, position)) }
            state.applyCuts(mixer)
        }
    }
    /// The page left: the crossfader off the decks.
    func pageLeft() {
        controls.withLock { [mixer] in
            $0.xfSides = [-1, -1, -1, -1]
            $0.applyCuts(mixer)
        }
    }
    func assign(_ s: Int, deck: Int?) {
        guard (0...1).contains(s) else { return }
        let was = controls.withLock { let was = $0.assigned[s]; $0.assigned[s] = deck; return was }
        if was != deck { hid.releaseHand(s) }
    }
    /// The deck index the page knows a side's presses by: FOUR DECK the side's deck; else the side (AUTO-MODE plays
    /// its scratch deck from the side it's on itself).
    fileprivate func pageDeck(_ s: Int) -> Int? {
        deckCount >= 4 ? controls.withLock { $0.active[s] } : s
    }
    fileprivate func page(_ a: String, _ deck: Int, _ v: Double = 1) {
        let sh = controls.withLock { $0.shifted }
        ctl.app.emitADJ("midi", ["a": a, "deck": deck, "v": v, "shift": sh])
    }
    /// A knob or fader to the page: at most every 10 ms each (its latest value).
    fileprivate func queue(_ a: String, _ deck: Int, _ v: Double) {
        pending["\(a).\(deck)"] = (a, deck, v)
        guard !flushQueued else { return }
        flushQueued = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.01) { [weak self] in
            guard let self else { return }
            self.flushQueued = false
            let p = self.pending; self.pending = [:]
            for (_, x) in p { self.page(x.a, x.deck, x.v) }
        }
    }
    // What the buttons and the browse / beatjump knobs do is the mapping's (controllers/kontrol_s3.json, with your
    // changes): each is given as a made-up MIDI message (channel 0 the left deck, 1 the right, 2 the mixer), so it maps
    // like any controller's. What stays the S3's own (fixed there too): Shift, JOG, the deck buttons, FX
    // select 1-3 (the last FX button's deck), the jog wheels and the knobs and faders (the app's mixer).
    private static func message(_ b: S3HID.Btn, side s: Int) -> (ch: Int, num: Int)? {
        switch b {
        case .play: return (s, 0)
        case .cue: return (s, 1)
        case .sync: return (s, 2)
        case .keylock: return (s, 3)
        case .hotcues: return (s, 4)
        case .samples: return (s, 5)
        case .pad(let n): return (s, 5 + n)
        case .browsePush: return (s, 14)
        case .preview: return (s, 15)
        case .star: return (s, 16)
        case .libFocus: return (s, 17)
        case .maxLib: return (s, 18)
        case .loopPush: return (s, 19)
        case .rev: return (s, 20)
        case .flux: return (s, 21)
        case .grid: return (s, 22)
        case .jumpPush: return (s, 23)
        case .shift: return (s, 24)
        case .jogBtn: return (s, 25)
        case .deck(let k): return (s, k < 2 ? 26 : 27)
        case .pfl(let k): return (2, k)
        case .fxOn(let k): return (2, 4 + k)
        case .fxSel(let i): return (2, 8 + i)
        case .ext: return (2, 13)
        case .jogTouch: return nil
        }
    }
    /// The mapping's answer to a message from side `s` (-1 the mixer): its events to the page. A deck's control
    /// bound without a deck of its own acts on the deck that side plays.
    private func mapped(_ st: UInt8, _ num: Int, _ d2: UInt8, side s: Int, shift sh: Bool) -> Bool {
        if ctl.watching { ctl.watched(st, UInt8(num), d2, device: "s3", shift: sh) }
        guard let m = ctl.s3Mapping else { return false }
        let c = m.control(st, UInt8(num), d2)
        if ctl.learning, c?.fixed == nil { return true }   // (Learn: a control only picks its row)
        guard case .events(let es) = m.handle(st, UInt8(num), d2, shift: sh) else { return false }
        let own = c.flatMap { m.binding($0, shift: sh) }?.deck == nil && s >= 0
        for e in es { page(e.a, own ? (pageDeck(s) ?? s) : e.deck, e.v) }
        return true
    }
    fileprivate func pressed(_ b: S3HID.Btn, side s: Int, down: Bool) {
        let sh = controls.withLock { $0.shifted }, four = deckCount >= 4
        // the S3's own, whatever the mapping
        switch b {
        case .play, .cue, .pad: if down { hid.releaseHand(s) }   // (a hand on the record lets go)
        case .jogBtn:
            if down {
                let on = controls.withLock { $0.jogOn[s].toggle(); return $0.jogOn[s] }
                djLog("controllers: S3 %@ jog wheel: %@", s == 0 ? "left" : "right", on ? "touch scratches" : "nudges only")
            }
        case .deck(let k):
            if down, four {
                let was = controls.withLock { let was = $0.active[s]; $0.active[s] = k; return was }
                if was != k { hid.releaseHand(s) }
                djLog("controllers: S3 %@ side plays deck %d", s == 0 ? "left" : "right", k + 1)
            }
        case .fxOn(let k): if down { fxDeck = k }
        case .fxSel(let i): if down && (1...3).contains(i) && !ctl.learning { page("fxSlot", fxDeck, Double(i - 1)) }
        default: break
        }
        if let (ch, num) = Self.message(b, side: s) {
            let side: Int
            switch b { case .pfl, .fxOn, .fxSel, .ext: side = -1; default: side = s }
            _ = mapped((down ? 0x90 : 0x80) | UInt8(ch), num, down ? 127 : 0, side: side, shift: sh)
        }
        showLights()
    }
    fileprivate func turned(_ which: Int, side s: Int, by n: Int) {
        let sh = controls.withLock { $0.shifted }
        // the browse / loop / beatjump knobs: CC 0 / 1 / 2 on the side's channel, a click ±1 (as an endless knob's)
        _ = mapped(0xB0 | UInt8(s), which, UInt8(n & 0x7F), side: s, shift: sh)
    }
    /// The lights again (a binding changed).
    func refreshLights() { showLights() }
    /// A deck control's light: what it's bound to, lit (on the side's deck unless bound to one of its own).
    private func boundLit(_ id: String, _ L: Int) -> Bool {
        guard let m = ctl.s3Mapping, let c = m.control(id: id), let b = m.binding(c, shift: false), !b.action.isEmpty else { return false }
        return lit(b.action, b.deck.map { $0 - 1 } ?? L, b.v ?? 1) >= 64
    }
    private func boundAction(_ id: String) -> String? {
        guard let m = ctl.s3Mapping, let c = m.control(id: id) else { return nil }
        return m.binding(c, shift: false)?.action
    }

    // ---- lights (main thread)
    /// The page's light states (controller_lights.js: MappingEngine.lightKey → value, as djay's for the Rane: 127 lit,
    /// 1 dim, a pad colour, +64 dimmed): each deck's cue / sync / key, its pad mode and pads, its effects armed, and
    /// each channel's effects heard (fxOn) and headphone button (pfl).
    func setLights(_ states: [String: Int]) {
        pageLights.merge(states) { $1 }
        showLights()
    }
    private func lit(_ a: String, _ deck: Int, _ v: Double = 1) -> Int { pageLights[MappingEngine.lightKey(a, deck, v)] ?? 0 }
    // the S3's palette: a colour + brightness (0 … 3)
    enum C: UInt8 { case red = 0x04, carrot = 0x08, orange = 0x0C, honey = 0x10, yellow = 0x14, lime = 0x18, green = 0x1C, aqua = 0x20, celeste = 0x24, sky = 0x28, blue = 0x2C, purple = 0x30, fuchsia = 0x34, magenta = 0x38, azalea = 0x3C, salmon = 0x40, white = 0x44 }
    static func col(_ c: C, _ on: Bool) -> UInt8 { c.rawValue + (on ? 3 : 1) }
    // hot cues 1-8 as the screen shows them (--cue-1 … 8: royal blue, dark orange, sea green, goldenrod, orchid, green,
    // slate blue, dark turquoise)
    static let hotColors: [C] = [.blue, .orange, .green, .honey, .fuchsia, .lime, .purple, .aqua]
    // stems as the Rane shows them (djay's 60 / 63: RGB 2 bits each, yellow and white): pads 1-4 a stem on / off,
    // 5-8 a stem alone
    static let stemColors: [C] = [.yellow, .white]
    static let deckColors: [C] = [.sky, .sky, .orange, .orange]
    private func showLights() {
        guard connected else { return }
        let four = deckCount >= 4
        let (act, jo, sh, asg) = controls.withLock { ($0.active, $0.jogOn, $0.shift, $0.assigned) }
        var a = [UInt8](repeating: 0, count: 83); a[0] = 0x80
        let plain = { (on: Bool) -> UInt8 in on ? 0x77 : 0x20 }
        for s in 0..<2 {
            let L = four ? act[s] : s                      // (the page's deck for this side's lights)
            let eng = asg[s] ?? act[s]
            let base = s == 0 ? 0 : 0x19                   // (the right deck's lights: 0x19 further on)
            let dc = Self.deckColors[min(3, act[s])]
            let playing = eng < mixer.decks.count && mixer.decks[eng].isPlayingOrCoasting && !ctl.isHeld(s)
            a[base + 0x01] = Self.col(dc, sh[s])                          // shift
            a[base + 0x02] = Self.col(dc, false)                          // flux
            a[base + 0x03] = 0x20                                         // rev
            for o in 0x04...0x07 { a[base + o] = Self.col(dc, false) }    // preview, star, library focus, maximise
            a[base + 0x08] = Self.col(dc, false)                          // grid
            a[base + 0x09] = Self.col(dc, jo[s])                          // jog
            a[base + 0x0C] = Self.col(dc, boundLit("deck\(s + 1).sync", L))       // sync (or what it's bound to)
            a[base + 0x0D] = Self.col(dc, boundLit("deck\(s + 1).keylock", L))    // keylock (key sync)
            // the pad mode (its button: hot cues / loops, stems / roll)
            let pm = (0..<5).firstIndex { lit("padMode", L, Double($0)) >= 64 } ?? 0
            a[base + 0x0E] = Self.col(dc, pm == 0 || pm == 4)
            a[base + 0x0F] = Self.col(dc, pm == 3 || pm == 1)
            a[base + 0x10] = Self.col(dc, boundLit("deck\(s + 1).cue", L))        // cue
            a[base + 0x11] = Self.col(dc, playing)                        // play
            for i in 0..<8 {
                let v = lit("pad", L, Double(i + 1)), bright = v > 0 && v < 64
                let c: C
                switch pm {
                case 0: c = Self.hotColors[i]
                case 1: c = .aqua
                case 2: c = i % 2 == 0 ? .salmon : .lime
                case 3: c = Self.stemColors[i < 4 ? 0 : 1]
                default: c = .lime
                }
                if let a2 = boundAction("deck\(s + 1).pad\(i + 1)"), a2 != "pad" {   // (a pad bound to something else: lit as that is)
                    a[base + 0x12 + i] = a2.isEmpty ? 0 : Self.col(.white, boundLit("deck\(s + 1).pad\(i + 1)", L)); continue
                }
                a[base + 0x12 + i] = v == 0 ? 0 : Self.col(c, bright)
            }
            // the jog ring: where the record is in its turn (1.8 s a turn), a segment lit, while it plays
            if eng < mixer.decks.count, mixer.decks[eng].isLoaded {
                let dk = mixer.decks[eng], t = Double(max(0, dk.position - dk.inputLatency)) / sampleRate
                let seg = Int((t / S3HID.secondsPerTurn).truncatingRemainder(dividingBy: 1) * 8) % 8
                a[(s == 0 ? 0x43 : 0x4B) + seg] = 0x7F
            }
        }
        // the deck buttons (the side's deck lit; two-deck pages: A and B)
        let dOff = [0x0A, 0x23, 0x0B, 0x24]
        for k in 0..<4 {
            let s = k % 2, here = four ? act[s] == k : k < 2
            a[dOff[k]] = four || k < 2 ? Self.col(Self.deckColors[k], here) : 0
        }
        // the mixer: each channel's headphone button and FX button (its effects heard), the FX select buttons (the FX
        // deck's effects armed)
        let pflOff = [0x39, 0x3A, 0x38, 0x3B], fxOff = [0x35, 0x36, 0x34, 0x37]
        for k in 0..<4 { a[pflOff[k]] = plain(lit("pfl", k) >= 64); a[fxOff[k]] = plain(lit("fxOn", k) >= 64) }
        let fxCol: [C] = [.red, .green, .celeste]
        for i in 0..<3 { a[0x3C + i] = Self.col(fxCol[i], lit("fxArm", fxDeck, Double(3 * fxDeck + i)) >= 64) }
        a[0x3F] = 0; a[0x40] = 0; a[0x33] = 0
        let now = CACurrentMediaTime()
        guard a != sentA || now - sentAAt > 1 else { return }
        sentA = a; sentAAt = now
        hid.send(a)
    }
    /// The level meters (from the tick: each channel's peak, linear; the master's).
    func showMeters(_ peaks: [Float], master: Float) {
        guard connected else { return }
        var b = [UInt8](repeating: 0, count: 0x4F); b[0] = 0x81
        func seg(_ v: Float, _ at: Int, _ n: Int) {
            let db = 20 * log10(max(v, 1e-6)), x = max(0, min(1, (db + 36) / 36)) * Float(n)   // (−36 … 0 dB)
            for i in 0..<n { b[at + i] = Float(i) < x - 1 ? 0x7F : Float(i) < x ? UInt8(max(0, min(127, (x - Float(i)) * 127))) : 0 }
        }
        let chOff = [0x10, 0x1F, 0x01, 0x2E], peakOff = [0x1E, 0x2D, 0x0F, 0x3C]
        for k in 0..<4 { let v = k < peaks.count ? peaks[k] : 0; seg(v, chOff[k], 14); b[peakOff[k]] = v >= 0.99 ? 0x7E : 0 }
        seg(master, 0x3D, 8); seg(master, 0x46, 8)
        b[0x45] = master >= 0.99 ? 0x7E : 0; b[0x4E] = b[0x45]
        // (the tick comes 60 times a second: a report only when the meters move, and once a second, as the lights)
        let now = CACurrentMediaTime()
        guard b != sentMeters || now - sentMetersAt > 1 else { return }
        sentMeters = b; sentMetersAt = now
        hid.send(b)
    }
}
