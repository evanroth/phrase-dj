// The Rane ONE MKII's mapping as data (controllers/rane_one_mk2.json + MappingEngine) against the code it replaced
// (Controllers.receive's switch until 2026-11-08, copied below as `Legacy`): every message, and long random runs of
// them, must give the page exactly the same actions. Nothing is played or sent.
//   mapcheck [profile.json] [recording.txt]   (recording: lines of three numbers, status d1 d2, from the app's log)
import DeckEngine
import Foundation

setbuf(stdout, nil)
typealias Ev = MappingEngine.Event
let args = CommandLine.arguments
let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let profileURL = args.count > 1 ? URL(fileURLWithPath: args[1]) : here.appendingPathComponent("../../../controllers/rane_one_mk2.json").standardized

/// The old switch: what reached the page (fixed controls are what the app still handles itself: returns nil).
struct Legacy {
    var shift = false, fader = [64 << 7, 64 << 7], playDown = [false, false]
    mutating func receive(_ st: UInt8, _ d1: UInt8, _ d2: UInt8) -> [Ev]? {
        let kind = st & 0xF0, ch = Int(st & 0x0F)
        let on = kind == 0x90 && d2 > 0, off = kind == 0x80 || (kind == 0x90 && d2 == 0)
        if ch == 15 && d1 == 50 && (on || off) { shift = on; return nil }
        if ch == 15 && kind == 0xB0 && d1 == 8 { return nil }
        if ch < 2 && kind == 0xB0 && d1 == 6 { return nil }   // (the platters: taken on the MIDI thread, before receive)
        var out: [Ev] = []
        func page(_ a: String, _ deck: Int, _ v: Double = 1) { out.append(Ev(a: a, deck: deck, v: v)) }
        if ch < 2 {
            let k = ch
            if kind == 0xB0 {
                switch d1 {
                case 0: page("browse", k, Double(d2 < 64 ? Int(d2) : Int(d2) - 128))
                case 9: fader[k] = Int(d2) << 7 | (fader[k] & 0x7F); page("pitch", k, Double(fader[k]) / 16383)
                case 41: fader[k] = (fader[k] & ~0x7F) | Int(d2); page("pitch", k, Double(fader[k]) / 16383)
                case 26: page("filter", k, Double(d2) / 127)
                case 28: return nil
                default: break
                }
                return out
            }
            guard on || off else { return out }
            let held: Double = on ? 1 : 0
            switch d1 {
            case 0:
                let press = on || !playDown[k]
                playDown[k] = on
                if press { page("play", k, -1) }
            case 1: page("cue", k, held)
            case 2: if on { page("sync", k) }
            case 3: if on { page("syncOff", k) }
            case 5: if on { page("start", k) }
            case 6: if on { page("load", k) }
            case 7: if on { page("back", k) }
            case 11: page("bend", k, on ? 1 : 0)
            case 12: page("bend", k, on ? -1 : 0)
            case 13: if on { page("key", k) }
            case 16: if on { page("libToggle", k) }
            case 43: if on { page("range", k) }
            case 49: if on { page("lastCue", k) }
            case 70, 71: if on { page("acapella", k) }
            case 72, 73: if on { page("instrumental", k) }
            default: break
            }
            return out
        }
        if ch == 4 || ch == 5 {
            let k = ch - 4
            guard on || off else { return out }
            switch d1 {
            case 20...27: page("pad", k, on ? Double(d1 - 19) : -Double(d1 - 19))
            case 28...35: page("pad", k, on ? Double(d1 - 27) : -Double(d1 - 27))
            case 0: if on { page("padMode", k, 0) }
            case 7: if on { page("padMode", k, 1) }
            case 11: if on { page("padMode", k, 2) }
            case 12: if on { page("padMode", k, 3) }
            case 13: if on { page("padMode", k, 4) }
            case 9: if on { page("slip", k) }
            case 100...103: if on { page("stemButton", k, Double(d1 - 99)) }
            // (with Shift: that stem alone until 2026-12-14; now its on / off on the next phrase change)
            case 104...107: if on { page("preStem", k, Double(d1 - 103)) }
            case 108: break
            case 40: if on { page("paramDown", k) }
            case 41: if on { page("paramUp", k) }
            case 36: return nil
            case 52: if on { page("loopHalf", k) }
            case 53: if on { page("loopDouble", k) }
            case 54: if on { page("loopIn", k) }
            case 55: if on { page("loopOut", k) }
            case 63: if on { page("loop", k) }
            case 65: if on { page("reloop", k) }
            default: break
            }
            return out
        }
        if ch == 8 || ch == 9 || (ch == 15 && ((kind == 0xB0 && [3, 4, 7].contains(d1)) || ((on || off) && [4, 41].contains(d1)))) {
            if ch == 15 {
                switch (kind, d1) {
                case (0xB0, 3): page("fxParam", 0, Double(d2 < 64 ? Int(d2) : Int(d2) - 128))
                case (0xB0, 4): page("fxDepth", 0, Double(d2) / 127)
                case (0xB0, 7): page("fxBeats", 0, Double(d2))
                default: break
                }
                return out
            }
            if on && (0...5).contains(d1) { page("fxArm", ch - 8, Double(d1)) }
            if d1 == 16 && (on || off) { return nil }
            return out
        }
        return out
    }
}

let engine: MappingEngine
do { engine = try MappingEngine(profile: try Data(contentsOf: profileURL)) } catch { print("can't load \(profileURL.path): \(error)"); exit(1) }
print("\(engine.name): \(engine.controls.count) controls (\(engine.controls.filter { $0.fixed != nil }.count) fixed) from \(profileURL.path)")

var legacy = Legacy(), checked = 0, bad = 0, acted = 0
var seenActions = Set<String>()
@MainActor
func one(_ st: UInt8, _ d1: UInt8, _ d2: UInt8) {
    let want = legacy.receive(st, d1, d2)
    let got = engine.handle(st, d1, d2, shift: legacy.shift)
    checked += 1
    let ok: Bool
    switch got {
    case .fixed: ok = want == nil
    case .unknown: ok = want == []
    case .events(let es): ok = want == es; if !es.isEmpty { acted += 1; es.forEach { seenActions.insert($0.a) } }
    }
    if !ok {
        bad += 1
        if bad <= 20 { print(String(format: "DIFFERENT: %02X %3d %3d  old %@  new %@", st, d1, d2, want.map { "\($0)" } ?? "fixed", "\(got)")) }
    }
}
// 1. every message, once each, in order (each status, number, and value 0, 1, 63, 64, 65, 127)
for st in UInt8(0x80)...UInt8(0xEF) { for d1 in UInt8(0)...127 { for d2: UInt8 in [0, 1, 63, 64, 65, 127] { one(st, d1, d2) } } }
// 2. random runs: mostly the Rane's own messages (its channels, notes on and off, Shift held at times)
var rng = SystemRandomNumberGenerator()
let chans: [UInt8] = [0, 1, 4, 5, 8, 9, 15]
for _ in 0..<500_000 {
    let ch = chans.randomElement(using: &rng)!
    let r = Int.random(in: 0..<10, using: &rng)
    let st: UInt8 = (r < 4 ? 0x90 : r < 6 ? 0x80 : r < 9 ? 0xB0 : [0xA0, 0xC0, 0xD0, 0xE0].randomElement(using: &rng)!) | ch
    let d1 = r < 9 && Bool.random(using: &rng) ? [0, 1, 3, 4, 7, 9, 26, 41, 50, 20, 28, 35, 36, 100, 104, 108, 16].randomElement(using: &rng)! : UInt8.random(in: 0...127, using: &rng)
    one(st, d1, UInt8.random(in: 0...127, using: &rng))
}
// 3. a recording from the app, if given
if args.count > 2, let text = try? String(contentsOfFile: args[2], encoding: .utf8) {
    var n = 0
    for line in text.split(separator: "\n") {
        let f = line.split(whereSeparator: { $0 == " " || $0 == "\t" }).compactMap { UInt8($0, radix: $0.count == 2 && $0.allSatisfy(\.isHexDigit) && $0.contains(where: \.isLetter) ? 16 : 10) }
        if f.count >= 3 { one(f[f.count - 3], f[f.count - 2], f[f.count - 1]); n += 1 }
    }
    print("recording: \(n) messages")
}
// 4. your changes: one control rebound, a Shift layer, a toggle, a knob turned around; the rest as they were
do {
    let m = try MappingEngine(profile: try Data(contentsOf: profileURL), overrides: Data("""
    {"controls": {"deck1.sync": {"action": "key"}, "deck1.loop@shift": {"action": "reloop"},
                  "deck2.slip": {"action": "loop", "mode": "toggle"}, "deck1.filter": {"action": "filter", "invert": true},
                  "deck1.pad1": {"action": "pad", "mode": "hold", "v": 1, "off": -1, "deck": 3}}}
    """.utf8))
    func t(_ st: UInt8, _ d1: UInt8, _ d2: UInt8, _ sh: Bool, _ want: [Ev], _ what: String) {
        let got = m.handle(st, d1, d2, shift: sh)
        if got != .events(want) { bad += 1; print("YOURS WRONG: \(what): \(got), not \(want)") }
    }
    t(0x90, 2, 127, false, [Ev(a: "key", deck: 0, v: 1)], "SYNC rebound to key lock")
    t(0x91, 2, 127, false, [Ev(a: "sync", deck: 1, v: 1)], "deck 2's SYNC as before")
    t(0x94, 63, 127, false, [Ev(a: "loop", deck: 0, v: 1)], "LOOP without Shift")
    t(0x94, 63, 127, true, [Ev(a: "reloop", deck: 0, v: 1)], "LOOP with Shift: reloop")
    t(0x95, 9, 127, false, [Ev(a: "loop", deck: 1, v: 1)], "toggle on")
    t(0x95, 9, 0, false, [], "toggle: release")
    t(0x95, 9, 127, false, [Ev(a: "loop", deck: 1, v: 0)], "toggle off")
    t(0xB0, 26, 127, false, [Ev(a: "filter", deck: 0, v: 0)], "filter turned around")
    t(0x94, 20, 127, false, [Ev(a: "pad", deck: 2, v: 1)], "pad 1 to deck 3")
    t(0x94, 20, 0, false, [Ev(a: "pad", deck: 2, v: -1)], "pad 1 let go")
    t(0x94, 42, 127, false, [], "Shift + PARAMETER ◄: nothing by default")
    m.setOverride("deck1.paramDownShift", ["action": "keyDown"])
    t(0x94, 42, 127, false, [Ev(a: "keyDown", deck: 0, v: 1)], "Shift + PARAMETER ◄ bound")
    // a control you added: a message the profile doesn't know, bound, saved, read back, removed
    if m.handle(0x90, 18, 127, shift: false) != .unknown { bad += 1; print("YOURS WRONG: note 18 known already") }
    let id = m.addCustom(msg: "note", ch: 1, num: 18)
    m.setOverride(id ?? "", ["action": "loop", "mode": "press"])
    t(0x90, 18, 127, false, [Ev(a: "loop", deck: 0, v: 1)], "an added control bound")
    let m2 = try MappingEngine(profile: try Data(contentsOf: profileURL), overrides: m.overridesData())
    if m2.handle(0x90, 18, 127, shift: false) != .events([Ev(a: "loop", deck: 0, v: 1)]) { bad += 1; print("YOURS WRONG: the added control not read back") }
    m2.removeCustom(id ?? "")
    if m2.handle(0x90, 18, 127, shift: false) != .unknown || m2.handle(0x90, 2, 127, shift: false) != .events([Ev(a: "key", deck: 0, v: 1)]) { bad += 1; print("YOURS WRONG: removing it") }
    // buttons told apart by their value (the Rane's Shift + PITCH BEND − / +: CC 69 at 0 / 1, once a press, no release)
    m.setOverride("deck2.bendDownShift", ["action": "bpmDownBig", "mode": "press"])
    m.setOverride("deck2.bendUpShift", ["action": "bpmUpBig", "mode": "press"])
    t(0xB1, 69, 0, false, [Ev(a: "bpmDownBig", deck: 1, v: 1)], "Shift + PITCH BEND −")
    t(0xB1, 69, 0, false, [Ev(a: "bpmDownBig", deck: 1, v: 1)], "Shift + PITCH BEND − again")
    t(0xB1, 69, 1, false, [Ev(a: "bpmUpBig", deck: 1, v: 1)], "Shift + PITCH BEND +")
    if m.handle(0xB1, 69, 64, shift: false) != .unknown { bad += 1; print("YOURS WRONG: CC 69 at another value isn't a control") }
    if let cc = m.addCustom(msg: "cc", ch: 3, num: 5, button: true) {
        m.setOverride(cc, ["action": "sync", "mode": "hold"])
        t(0xB2, 5, 127, false, [Ev(a: "sync", deck: 0, v: 1)], "an added CC button held"); t(0xB2, 5, 127, false, [], "… the same again"); t(0xB2, 5, 0, false, [Ev(a: "sync", deck: 0, v: 0)], "… let go")
        m.setAddedKind(cc, "knob"); m.setOverride(cc, ["action": "filter"])
        t(0xB2, 5, 127, false, [Ev(a: "filter", deck: 0, v: 1)], "… made a knob")
    } else { bad += 1; print("YOURS WRONG: a CC button not added") }
    print("your changes: \(m.overrideCount) checked")
} catch { print("overrides: \(error)"); bad += 1 }
// 5. lights: each lit control shows the state of what it's bound to (a pad bound to SYNC: SYNC's)
do {
    let states = [MappingEngine.lightKey("sync", 0, 1): 127, MappingEngine.lightKey("pad", 0, 1): 48, MappingEngine.lightKey("preStem", 1, 1): 60]   // (deck 2's Shift + vocals: its pre-trigger)
    let d = Dictionary(engine.lights(states).map { ("\($0.ch)/\($0.note)", $0.value) }, uniquingKeysWith: { a, _ in a })
    let lit = engine.lights([:]).count
    if d["0/2"] != .some(127) || d["4/20"] != .some(48) || d["5/104"] != .some(60) || d["4/28"] != nil || d["0/3"] != .some(nil) || lit != 104 {
        bad += 1; print("LIGHTS WRONG: \(lit) lit controls; sync \(String(describing: d["0/2"])), pad 1 \(String(describing: d["4/20"])), Shift + stem 1 \(String(describing: d["5/104"]))")
    }
    let m = try MappingEngine(profile: try Data(contentsOf: profileURL), overrides: Data(#"{"controls": {"deck1.pad1": {"action": "sync"}}}"#.utf8))
    let d2 = Dictionary(m.lights(states).map { ("\($0.ch)/\($0.note)", $0.value) }, uniquingKeysWith: { a, _ in a })
    if d2["4/20"] != .some(127) { bad += 1; print("LIGHTS WRONG: pad 1 bound to SYNC shows \(String(describing: d2["4/20"]))") }
    // your hot cue colours: a pad lit as hot cue 1 in hot cue mode shows yours; in another pad mode, as sent
    let m3 = try MappingEngine(profile: try Data(contentsOf: profileURL), overrides: Data(#"{"controls": {}, "padColors": [5, 9, 21, 33, 40, 44, 54, 2]}"#.utf8))
    var st3 = states; st3[MappingEngine.lightKey("padMode", 0, 0)] = 127
    let d3 = Dictionary(m3.lights(st3).map { ("\($0.ch)/\($0.note)", $0.value) }, uniquingKeysWith: { a, _ in a })
    let d4 = Dictionary(m3.lights(states).map { ("\($0.ch)/\($0.note)", $0.value) }, uniquingKeysWith: { a, _ in a })
    if d3["4/20"] != .some(5) || d4["4/20"] != .some(48) || m3.overrideCount != 1 || engine.hotCueColors != [48, 52, 7, 60, 12, 50, 13, 19] {
        bad += 1; print("LIGHTS WRONG: hot cue colour \(String(describing: d3["4/20"])), in another mode \(String(describing: d4["4/20"]))")
    }
    let saved = String(data: m3.overridesData() ?? Data(), encoding: .utf8) ?? ""
    m3.setPadColors([48, 52, 7, 60, 12, 50, 13, 19])
    if !saved.contains("padColors") || m3.padColors != nil || m3.overridesData() != nil { bad += 1; print("PAD COLOURS WRONG: saved \(saved)") }
    print("lights: \(lit) lit controls; a rebound pad lights with what it's bound to")
} catch { print("lights: \(error)"); bad += 1 }
// 6. the S3 (controllers/kontrol_s3.json): every button, pressed and let go, with and without Shift, and the
// browse / beatjump knobs, against what KontrolS3.pressed / turned did before it was data (deck: the side's, 0 / 1)
do {
    let s3url = profileURL.deletingLastPathComponent().appendingPathComponent("kontrol_s3.json")
    let s3 = try MappingEngine(profile: try Data(contentsOf: s3url))
    typealias E = MappingEngine.Event
    func old(_ num: Int, side d: Int, down: Bool, sh: Bool) -> [E]? {   // nil: fixed (the S3's own code)
        let n = num - 5
        switch num {
        case 0: return down ? [E(a: "play", deck: d, v: -1)] : []
        case 1: return [E(a: "cue", deck: d, v: down ? 1 : 0)]
        case 2: return down ? [E(a: sh ? "syncOff" : "sync", deck: d, v: 1)] : []
        case 3: return down ? [E(a: "key", deck: d, v: 1)] : []
        case 4: return down ? [E(a: "padMode", deck: d, v: sh ? 4 : 0)] : []
        case 5: return down ? [E(a: "padMode", deck: d, v: sh ? 1 : 3)] : []
        case 6...13: return [E(a: "pad", deck: d, v: Double(down ? n : -n))]
        case 14: return down ? [E(a: sh ? "back" : "load", deck: d, v: 1)] : []
        case 17: return down ? [E(a: "back", deck: d, v: 1)] : []
        case 18: return down ? [E(a: "libToggle", deck: d, v: 1)] : []
        case 19: return down ? [E(a: sh ? "reloop" : "loop", deck: d, v: 1)] : []
        case 21: return down ? [E(a: "slip", deck: d, v: 1)] : []
        case 15, 16, 20, 22, 23: return []   // (did nothing)
        default: return nil
        }
    }
    var n6 = 0
    for side in 0..<2 { for num in 0...27 { for sh in [false, true] { for down in [true, false] {
        let st: UInt8 = (down ? 0x90 : 0x80) | UInt8(side)
        let got = s3.handle(st, UInt8(num), down ? 127 : 0, shift: sh)
        let want = old(num, side: side, down: down, sh: sh)
        n6 += 1
        if let want { if got != .events(want) { bad += 1; print("S3 WRONG: side \(side) button \(num) \(down ? "down" : "up")\(sh ? " shift" : ""): \(got), was \(want)") } }
        else if case .fixed = got {} else { bad += 1; print("S3 WRONG: side \(side) button \(num) should be fixed: \(got)") }
    } } } }
    // the mixer's: headphone cue / FX of channels A-D, FX select 1-3 fixed, the rest nothing
    for k in 0..<4 { for (num, a) in [(k, "pfl"), (4 + k, "fxOn")] {
        let got = s3.handle(0x92, UInt8(num), 127, shift: false); n6 += 1
        if got != .events([E(a: a, deck: k, v: 1)]) { bad += 1; print("S3 WRONG: mixer \(a) \(k): \(got)") }
    } }
    for num in 9...11 { if case .fixed = s3.handle(0x92, UInt8(num), 127, shift: false) {} else { bad += 1; print("S3 WRONG: FX select \(num - 8) not fixed") } }
    // the knobs: browse a click each way; beatjump a beat a click, with Shift a bar; the loop knob ×2 / ½ a click (loopTurn)
    for side in 0..<2 { for c in [1, -1, 3, -2] { for sh in [false, true] {
        let st = 0xB0 | UInt8(side), d2 = UInt8(c & 0x7F); n6 += 3
        if s3.handle(st, 0, d2, shift: sh) != .events([E(a: "browse", deck: side, v: Double(c))]) { bad += 1; print("S3 WRONG: browse \(c)") }
        if s3.handle(st, 2, d2, shift: sh) != .events([E(a: "beatJump", deck: side, v: Double(c * (sh ? 4 : 1)))]) { bad += 1; print("S3 WRONG: beatjump \(c)\(sh ? " shift" : "")") }
        if s3.handle(st, 1, d2, shift: sh) != .events([E(a: "loopTurn", deck: side, v: Double(c))]) { bad += 1; print("S3 WRONG: the loop knob \(c)") }
    } } }
    // your changes: SYNC with Shift "the same" (over its default syncOff), a pad rebound
    try s3.setOverrides(Data(#"{"controls": {"deck1.sync@shift": {"action": "="}, "deck1.pad3": {"action": "keyUp"}}}"#.utf8))
    if s3.handle(0x90, 2, 127, shift: true) != .events([E(a: "sync", deck: 0, v: 1)]) { bad += 1; print("S3 WRONG: Shift the same as without") }
    if s3.handle(0x90, 8, 127, shift: false) != .events([E(a: "keyUp", deck: 0, v: 1)]) { bad += 1; print("S3 WRONG: a pad rebound") }
    print("S3: \(s3.controls.count) controls, \(n6) messages checked against the old code")
} catch { print("S3: \(error)"); bad += 1 }
// any other MIDI device: learnt controls, their kinds, bindings read back, lights on / off
do {
    typealias E = MappingEngine.Event
    var gbad = 0
    func want(_ ok: Bool, _ what: String) { if !ok { gbad += 1; print("GENERIC WRONG: \(what)") } }
    for (vals, k, v) in [([127, 0], "button", "unit"), ([127], "button", "unit"), ([1, 1, 1, 2], "encoder", "signed"), ([127, 127, 126], "encoder", "signed"),
                         ([65, 65, 66], "encoder", "offset"), ([63, 62, 63], "encoder", "offset"), ([10, 14, 20, 27, 35, 44], "knob", "unit"), ([0, 1, 2, 3, 4, 5, 6], "knob", "unit")] {
        let got = MappingEngine.classify(vals)
        want(got == (k, v), "\(vals) → \(got), not \(k) / \(v)")
    }
    let g = try MappingEngine(generic: "Test Box")
    want(g.handle(0x90, 36, 127, shift: false) == .unknown, "an empty device knows nothing")
    let pad = g.learn(msg: "note", ch: 1, num: 36, kind: "button")!, enc = g.learn(msg: "cc", ch: 1, num: 16, kind: "encoder", value: "offset")!
    let fad = g.learn(msg: "cc14", ch: 2, num: 7, lsb: 39, kind: "knob")!, btn = g.learn(msg: "cc", ch: 1, num: 64, kind: "button")!
    let sh = g.learn(msg: "note", ch: 1, num: 40, kind: "button")!
    want(g.learn(msg: "note", ch: 1, num: 36, kind: "button") == nil, "learnt twice")
    g.setOverride(pad, ["action": "play", "deck": 2, "v": -1]); g.setOverride(pad + "@shift", ["action": "cue", "deck": 2, "mode": "hold"])
    g.setOverride(enc, ["action": "browse", "deck": 1]); g.setOverride(fad, ["action": "xf"]); g.setOverride(btn, ["action": "sync", "deck": 1])
    g.setOverride(sh, ["action": "shift", "mode": "hold"])
    g.setAdded(btn, label: "  My sync  ", lightOn: 5, lightOff: 1)
    let saved = try MappingEngine(generic: "Test Box", overrides: g.overridesData())
    want(saved.handle(0x90, 36, 127, shift: false) == .events([E(a: "play", deck: 1, v: -1)]), "pad → play deck 2")
    want(saved.handle(0x90, 36, 127, shift: true) == .events([E(a: "cue", deck: 1, v: 1)]), "pad with Shift → cue")
    want(saved.handle(0xB0, 16, 66, shift: false) == .events([E(a: "browse", deck: 0, v: 2)]), "offset knob +2")
    want(saved.handle(0xB0, 16, 61, shift: false) == .events([E(a: "browse", deck: 0, v: -3)]), "offset knob −3")
    _ = saved.handle(0xB1, 7, 127, shift: false)
    want(saved.handle(0xB1, 39, 127, shift: false) == .events([E(a: "xf", deck: 0, v: 1)]), "14-bit fader to the top")
    want(saved.handle(0xB0, 64, 127, shift: false) == .events([E(a: "sync", deck: 0, v: 1)]) && saved.handle(0xB0, 64, 0, shift: false) == .events([]), "CC button")
    want(saved.handle(0x90, 40, 127, shift: false) == .events([E(a: "shift", deck: 0, v: 1)]) && saved.handle(0x80, 40, 0, shift: true) == .events([E(a: "shift", deck: 0, v: 0)]), "shift held and let go")
    want(saved.control(id: btn)?.label == "My sync", "the name kept")
    let L = Dictionary(saved.lights([MappingEngine.lightKey("sync", 0, 1): 127, MappingEngine.lightKey("play", 1, -1): 1]).map { ("\($0.cc ? "cc" : "n")\($0.ch)/\($0.note)", $0.value) }, uniquingKeysWith: { a, _ in a })
    want(L["cc0/64"] == .some(5), "the CC button lit with its own value: \(String(describing: L["cc0/64"]))")
    want(L["n0/36"] == .some(0), "the pad off (play not lit): \(String(describing: L["n0/36"]))")
    want(L["n0/40"] == .some(0) && L["cc0/16"] == nil, "shift's light, no light on a knob")
    saved.setAddedKind(fad, "encoder")
    want(saved.control(id: fad)?.msg == "cc" && saved.handle(0xB1, 7, 1, shift: false) == .events([]), "a 14-bit fader made an endless knob (its binding gone)")
    // jog wheels: their turn in turns (steps / the binding's steps a turn); an absolute one by its change, round the 128
    let jw = try MappingEngine(generic: "Jog Box")
    let jo = jw.learn(msg: "cc", ch: 1, num: 33, kind: "encoder", value: "offset")!, js = jw.learn(msg: "cc", ch: 1, num: 6, kind: "encoder", value: "signed")!
    let ja = jw.learn(msg: "cc", ch: 1, num: 9, kind: "knob")!, jt = jw.learn(msg: "note", ch: 1, num: 54, kind: "button")!
    try jw.setOverrides(JSONSerialization.data(withJSONObject: ["device": "Jog Box", "added": jw.describe().filter { $0["added"] as? Bool == true }, "controls": [
        jo: ["action": "jog", "v": 720], js: ["action": "jogScratch", "deck": 2, "v": 128, "invert": true], ja: ["action": "jogSearch"], jt: ["action": "jogTouch", "mode": "hold"]]]))
    want(jw.handle(0xB0, 33, 66, shift: false) == .events([E(a: "jog", deck: 0, v: 2.0 / 720)]), "jog: 64 + 2 is 2/720 of a turn")
    want(jw.handle(0xB0, 33, 64, shift: false) == .events([]), "jog: 64 is no turn")
    want(jw.handle(0xB0, 6, 127, shift: false) == .events([E(a: "jogScratch", deck: 1, v: 1.0 / 128)]), "jog: 127 back a step, turned around: on 1/128")
    want(jw.handle(0xB0, 9, 120, shift: false) == .events([]) && jw.handle(0xB0, 9, 2, shift: false) == .events([E(a: "jogSearch", deck: 0, v: 10.0 / 720)]), "absolute jog: 120 → 2 is on 10 steps")
    want(jw.handle(0x90, 54, 127, shift: false) == .events([E(a: "jogTouch", deck: 0, v: 1)]) && jw.handle(0x90, 54, 0, shift: false) == .events([E(a: "jogTouch", deck: 0, v: 0)]), "jog touched and let go")
    print("Generic: \(saved.controls.count) learnt controls, \(gbad == 0 ? "all right" : "\(gbad) wrong")")
    bad += gbad
} catch { print("Generic: \(error)"); bad += 1 }
// 7. the DDJ-REV1 (controllers/ddj_rev1.json, a MIDI controller the app knows): it loads, and its messages do what the
// REV1's panel says (deck: 0 / 1)
do {
    let rurl = profileURL.deletingLastPathComponent().appendingPathComponent("ddj_rev1.json")
    let r = try MappingEngine(profile: try Data(contentsOf: rurl))
    typealias E = MappingEngine.Event
    var rbad = 0
    func want(_ ok: Bool, _ what: String) { if !ok { rbad += 1; print("REV1 WRONG: \(what)") } }
    want(r.generic && r.audioDevice == "DDJ-REV1" && r.match == ["DDJ-REV1"], "a generic profile for the DDJ-REV1, its sound card named")
    for d in 0..<2 {
        let ch = UInt8(d), pads = UInt8(d == 0 ? 7 : 9)
        want(r.handle(0x90 | ch, 0x0B, 127, shift: false) == .events([E(a: "play", deck: d, v: -1)]), "deck \(d + 1) PLAY")
        want(r.handle(0x90 | ch, 0x0C, 127, shift: false) == .events([E(a: "cue", deck: d, v: 1)]) && r.handle(0x90 | ch, 0x0C, 0, shift: false) == .events([E(a: "cue", deck: d, v: 0)]), "deck \(d + 1) CUE held")
        want(r.handle(0x90 | ch, 0x58, 127, shift: false) == .events([E(a: "sync", deck: d, v: 1)]) && r.handle(0x90 | ch, 0x5C, 127, shift: false) == .events([E(a: "syncOff", deck: d, v: 1)]), "deck \(d + 1) SYNC, SHIFT + SYNC")
        want(r.handle(0x90 | pads, 0x02, 127, shift: false) == .events([E(a: "hotCue", deck: d, v: 3)]), "deck \(d + 1) hot cue 3")
        want(r.handle(0x90 | (pads + 1), 0x02, 127, shift: false) == .events([E(a: "preHotCue", deck: d, v: 3)]) && r.handle(0x90 | (pads + 1), 0x02, 0, shift: false) == .events([E(a: "preHotCue", deck: d, v: -3)]), "deck \(d + 1) SHIFT + hot cue 3: its pre-trigger, held (held long, it clears it)")
        want(r.handle(0x90 | ch, 0x47, 127, shift: false) == .events([E(a: "prePlay", deck: d, v: 1)]), "deck \(d + 1) SHIFT + PLAY: on the next phrase change")
        want(r.handle(0x90 | pads, 0x45, 127, shift: false) == .events([E(a: "beatJump", deck: d, v: 4)]), "deck \(d + 1) beat jump pad 6: 4 on")
        want(r.handle(0x90 | pads, 0x73, 127, shift: false) == .events([E(a: "stemButton", deck: d, v: 4)]), "deck \(d + 1) stems pad 4: drums")
        want(r.handle(0x90 | ch, 0x6F, 127, shift: false) == .events([E(a: "padMode", deck: d, v: 3)]), "deck \(d + 1) stems pad mode")
        // the channel fader, 14 bits: MSB then LSB, all the way up
        _ = r.handle(0xB0 | ch, 0x13, 127, shift: false)
        if case .events(let e) = r.handle(0xB0 | ch, 0x33, 127, shift: false) { want(e.count == 1 && e[0].a == "fader" && e[0].deck == d && e[0].v > 0.999, "deck \(d + 1) fader up: \(e)") } else { want(false, "deck \(d + 1) fader") }
        // the jog: touched, its top turned a step on (65) scratches; by its edge (0x21) nudges
        want(r.handle(0x90 | ch, 0x36, 127, shift: false) == .events([E(a: "jogTouch", deck: d, v: 1)]), "deck \(d + 1) jog touched")
        want(r.handle(0xB0 | ch, 0x22, 65, shift: false) == .events([E(a: "jogScratch", deck: d, v: 1.0 / 720)]), "deck \(d + 1) jog top a step on")
        want(r.handle(0xB0 | ch, 0x21, 63, shift: false) == .events([E(a: "jogNudge", deck: d, v: -1.0 / 720)]), "deck \(d + 1) jog edge a step back")
        want(r.handle(0xB0 | 6, 0x17 + ch, 0, shift: false) != .unknown, "deck \(d + 1) filter")
    }
    want(r.handle(0xB6, 0x40, 1, shift: false) == .events([E(a: "browse", deck: 0, v: 1)]) && r.handle(0xB6, 0x40, 127, shift: false) == .events([E(a: "browse", deck: 0, v: -1)]), "BROWSE: clockwise down the list")
    want(r.handle(0x96, 0x47, 127, shift: false) == .events([E(a: "load", deck: 1, v: 1)]), "LOAD 2")
    want(r.mixes, "the REV1 works the mixer (its name over it)")
    print("DDJ-REV1: \(r.controls.count) controls, \(rbad == 0 ? "all right" : "\(rbad) wrong")")
    bad += rbad
} catch { print("DDJ-REV1: \(error)"); bad += 1 }
// 8. every MIDI controller the app knows (controllers/*.json, "generic", from tools/make_controllers.py): each loads,
// plays and cues both decks and works the mixer; its start-up and keep-alive messages read; two of them message by
// message (the DDJ-FLX4, the most sold; the Mixtour Pro, its pads in the deck's pad mode)
do {
    let dir = profileURL.deletingLastPathComponent()
    typealias E = MappingEngine.Event
    var kbad = 0, n = 0
    func want(_ ok: Bool, _ what: String) { if !ok { kbad += 1; print("BUILT-IN WRONG: \(what)") } }
    for f in try FileManager.default.contentsOfDirectory(atPath: dir.path).sorted() where f.hasSuffix(".json") {
        let d = try Data(contentsOf: dir.appendingPathComponent(f))
        guard let root = try JSONSerialization.jsonObject(with: d) as? [String: Any], root["generic"] as? Bool == true else { continue }
        let m = try MappingEngine(profile: d)
        n += 1
        let acts = Set(m.controls.flatMap { c in [false, true].compactMap { m.binding(c, shift: $0) }.map { "\($0.action)/\(($0.deck ?? c.deck) - 1)" } })
        for a in ["play", "cue", "fader"] { for k in 0..<2 { want(acts.contains("\(a)/\(k)"), "\(m.name): \(a) on deck \(k + 1)") } }
        want(m.mixes && !m.match.isEmpty, "\(m.name): works the mixer, has its port's names")
        want(m.initMessages.count == (root["init"] as? [Any])?.count ?? 0, "\(m.name): its start-up messages read")
        want((m.keepAlive != nil) == (root["keepAlive"] != nil), "\(m.name): its keep-alive read")
        for msg in m.initMessages + (m.keepAlive.map { [$0.msg] } ?? []) where msg[0] == 0xF0 { want(msg.last == 0xF7 && !msg.dropFirst().dropLast().contains { $0 > 0x7F }, "\(m.name): a sysex as MIDI has them") }
    }
    let x = try MappingEngine(profile: try Data(contentsOf: dir.appendingPathComponent("ddj_flx4.json")))
    want(x.keepAlive.map { $0.every == 0.2 && $0.msg.count == 12 } == true && x.audioDevice == "DDJ-FLX4", "FLX4: keep-alive every 0.2 s, its sound card")
    for d in 0..<2 {
        let ch = UInt8(d), pads = UInt8(d == 0 ? 7 : 9)
        want(x.handle(0x90 | ch, 0x0B, 127, shift: false) == .events([E(a: "play", deck: d, v: -1)]), "FLX4 deck \(d + 1) PLAY")
        want(x.handle(0x90 | ch, 0x0C, 127, shift: false) == .events([E(a: "cue", deck: d, v: 1)]) && x.handle(0x80 | ch, 0x0C, 0, shift: false) == .events([E(a: "cue", deck: d, v: 0)]), "FLX4 deck \(d + 1) CUE held")
        want(x.handle(0x90 | ch, 0x11, 127, shift: false) == .events([E(a: "loopOut", deck: d, v: 1)]), "FLX4 deck \(d + 1) LOOP OUT")
        want(x.handle(0x90 | pads, 0x00, 127, shift: false) == .events([E(a: "hotCue", deck: d, v: 1)]) && x.handle(0x90 | pads, 0x00, 0, shift: false) == .events([E(a: "hotCue", deck: d, v: -1)]), "FLX4 deck \(d + 1) hot cue 1 held")
        want(x.handle(0x90 | (pads + 1), 0x07, 127, shift: false) == .events([E(a: "preHotCue", deck: d, v: 8)]) && x.handle(0x90 | (pads + 1), 0x07, 0, shift: false) == .events([E(a: "preHotCue", deck: d, v: -8)]), "FLX4 deck \(d + 1) SHIFT + pad 8: hot cue 8's pre-trigger, held (held long, it clears it)")
        want(x.handle(0x90 | ch, 0x0E, 127, shift: false) == .events([E(a: "prePlay", deck: d, v: 1)]), "FLX4 deck \(d + 1) SHIFT + PLAY: on the next phrase change")
        want(x.handle(0x90 | pads, 0x61, 127, shift: false) == .events([E(a: "loopSet", deck: d, v: 0.5)]), "FLX4 deck \(d + 1) beat loop pad 2: ½ beat")
        want(x.handle(0x90 | pads, 0x43, 127, shift: false) == .events([E(a: "stemButton", deck: d, v: 4)]), "FLX4 deck \(d + 1) keyboard pad 4: drums")
        want(x.handle(0x90 | ch, 0x6D, 127, shift: false) == .events([E(a: "padMode", deck: d, v: 4)]), "FLX4 deck \(d + 1) SHIFT + BEAT JUMP: beat loops")
        want(x.handle(0x90 | ch, 0x36, 127, shift: false) == .events([E(a: "jogTouch", deck: d, v: 1)]), "FLX4 deck \(d + 1) jog touched")
        want(x.handle(0xB0 | ch, 0x22, 66, shift: false) == .events([E(a: "jog", deck: d, v: 2.0 / 720)]), "FLX4 deck \(d + 1) jog top two steps on")
        want(x.handle(0xB0 | ch, 0x29, 62, shift: false) == .events([E(a: "jogSearch", deck: d, v: -2.0 / 720)]), "FLX4 deck \(d + 1) SHIFT + jog searches")
        _ = x.handle(0xB0 | ch, 0x00, 0, shift: false)
        if case .events(let e) = x.handle(0xB0 | ch, 0x20, 0, shift: false) { want(e.count == 1 && e[0].a == "pitch" && e[0].v == 0, "FLX4 deck \(d + 1) tempo at the top: \(e)") } else { want(false, "FLX4 deck \(d + 1) tempo") }
    }
    want(x.handle(0xB6, 0x40, 1, shift: false) == .events([E(a: "browse", deck: 0, v: 1)]), "FLX4 BROWSE: clockwise down the list, as the REV1's")
    want(x.handle(0x96, 0x46, 127, shift: false) == .events([E(a: "load", deck: 0, v: 1)]) && x.handle(0x96, 0x47, 127, shift: false) == .events([E(a: "load", deck: 1, v: 1)]), "FLX4 LOAD 1, 2")
    let t = try MappingEngine(profile: try Data(contentsOf: dir.appendingPathComponent("reloop_mixtour_pro.json")))
    want(t.handle(0x9F, 0x00, 127, shift: false) == .events([E(a: "shift", deck: 0, v: 1)]), "Mixtour Pro SHIFT")
    for d in 0..<2 {
        let ch = UInt8(d), pch = UInt8(4 + d)
        want(t.handle(0x90 | ch, 0x00, 127, shift: false) == .events([E(a: "play", deck: d, v: -1)]), "Mixtour Pro deck \(d + 1) PLAY")
        want(t.handle(0x90 | pch, 0x16, 127, shift: false) == .events([E(a: "pad", deck: d, v: 3)]) && t.handle(0x90 | pch, 0x16, 0, shift: false) == .events([E(a: "pad", deck: d, v: -3)]), "Mixtour Pro deck \(d + 1) pad 3, in the deck's pad mode")
        want(t.handle(0x90 | pch, 0x1E, 127, shift: true) == .events([E(a: "pad", deck: d, v: 3)]), "Mixtour Pro deck \(d + 1) SHIFT + pad 3 (the page: a hot cue cleared)")
        want(t.handle(0x90 | pch, 0x07, 127, shift: false) == .events([E(a: "padMode", deck: d, v: 3)]), "Mixtour Pro deck \(d + 1) stems pad mode")
        want(t.handle(0xB0 | ch, 0x1C, 127, shift: false) == .events([E(a: "fader", deck: d, v: 1)]), "Mixtour Pro deck \(d + 1) fader up")
    }
    want(t.handle(0xBF, 0x08, 0, shift: false) == .events([E(a: "xf", deck: 0, v: 0)]), "Mixtour Pro crossfader")
    print("Built-in controllers: \(n) profiles, \(kbad == 0 ? "all right" : "\(kbad) wrong")")
    bad += kbad
} catch { print("Built-in controllers: \(error)"); bad += 1 }
// djay mappings translated (djay_midi_import.py; MAPCHECK_IMPORTS: a folder of their JSON): each loads whole
if let dir = ProcessInfo.processInfo.environment["MAPCHECK_IMPORTS"], let files = try? FileManager.default.contentsOfDirectory(atPath: dir) {
    var n = 0, short = 0
    for f in files.sorted() where f.hasSuffix(".json") {
        guard let d = FileManager.default.contents(atPath: dir + "/" + f), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { continue }
        let want = (j["added"] as? [Any])?.count ?? 0
        do {
            let m = try MappingEngine(generic: j["device"] as? String ?? f, overrides: d)
            if m.controls.count != want { short += 1; print("IMPORT WRONG: \(f) \(j["device"] ?? ""): \(m.controls.count) of \(want) controls loaded") }
        } catch { short += 1; print("IMPORT WRONG: \(f): \(error)") }
        n += 1
    }
    print("djay imports: \(n) loaded, \(short) wrong"); bad += short
}
print("\(checked) messages, \(acted) acting, \(seenActions.count) actions: \(seenActions.sorted().joined(separator: " "))")
print(bad == 0 ? "SAME: the mapping file does exactly what the old code did" : "\(bad) DIFFERENT")
exit(bad == 0 ? 0 : 1)
