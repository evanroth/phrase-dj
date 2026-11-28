// A MIDI controller's mapping as data (controllers/<device>.json, with your changes over it): each message from the
// controller → its control (a button, knob, fader, 14-bit fader, endless knob) → what it's bound to, sent to the page
// as the same `midi` event as before ({a, deck, v, shift}).
//   • a profile lists the device's controls: id, label, section, its message (msg: note / cc / cc14 / pb: pitch bend,
//     14 bits, many controllers' tempo faders; num 0), ch 1-16, num,
//     lsb for cc14), kind, value (unit 0-1 / signed: an endless knob's clicks, 1 on, 127 back / offset: the same as
//     65 on, 63 back / raw: the number sent), deck (1-4), and
//     its default `bind`. A control marked `fixed` stays with the app's own code (the platters, Shift, …);
//   • a binding: action ("" nothing), deck (1-4: else the control's), mode (press: on its press / hold: its press and
//     release / toggle: each press on, off in turn / value: a knob's or fader's value), v (sent on the press), off
//     (sent on the release, hold and toggle), invert (a knob or fader turned around);
//   • lights: the page says the state of each action it shows ([action, deck, v, value]: value as djay's for the
//     Rane: 127 lit, 1 dim, 0 off, a pad colour); a button's light shows the state of what it's bound to (a pad
//     bound to SYNC lights with SYNC); `light: false` a control with no light of its own (a second note of a button);
//   • overrides: {"controls": {"<id>": binding, "<id>@shift": binding}, "added": [control …] (messages the profile
//     doesn't know that you added: "Added by you"), "padColors": [8 colours]}: a control's own binding in place of its
//     default; "@shift" the one while Shift is held (else the same as without, the page told it's shifted);
//   • hot cue colours: the profile's "hotCueColors" (the device's colour numbers for hot cues 1-8, as the pages send
//     them) and yours ("padColors", picked to look like the screen's): a pad lit as hot cue n shows yours;
//   • any other MIDI device (`generic`: an empty profile, its controls all learnt: learn) lights on / off: a control's
//     lightOn (127) when what it's bound to is lit, lightOff (0) when not, as a note or a CC as it sends.
// Not thread-safe: one thread uses it (the app's main thread).
import Foundation

public final class MappingEngine {
    public struct Event: Equatable, CustomStringConvertible {
        public let a: String, deck: Int, v: Double
        public init(a: String, deck: Int, v: Double) { self.a = a; self.deck = deck; self.v = v }
        public var description: String { "\(a)(\(deck), \(v))" }
    }
    public enum Outcome: Equatable {
        case unknown              // no control sends this
        case fixed(String)        // a fixed control's (the app's own code handles it): its id
        case events([Event])      // what it does (none: a release where only the press counts, …)
    }
    public struct Binding: Equatable {
        public var action: String, deck: Int?, mode: String?, v: Double?, off: Double?, invert: Bool
        init(_ d: [String: Any]) {
            action = d["action"] as? String ?? ""; deck = d["deck"] as? Int; mode = d["mode"] as? String
            v = (d["v"] as? NSNumber)?.doubleValue; off = (d["off"] as? NSNumber)?.doubleValue; invert = d["invert"] as? Bool ?? false
        }
    }
    public struct Control {
        public let id: String, label: String, section: String, msg: String, ch: Int, num: Int, lsb: Int?
        public let kind: String, value: String, deck: Int, fixed: String?, releaseAlone: Bool, light: Bool
        public let bind: Binding?
        public var shiftBind: Binding? = nil                                // (its default with Shift held, if not the same)
        public var val: Int? = nil                                          // (matched by its value too)
        public var lightOn: Int? = nil, lightOff: Int? = nil                // (a generic device's light values)
        public var isButton: Bool { msg == "note" || kind == "button" || kind == "trigger" }   // (a button sending a CC: 127 pressed, 0 let go)
    }
    public enum LoadError: Error, CustomStringConvertible {
        case bad(String)
        public var description: String { if case .bad(let s) = self { return s }; return "" }
    }

    public let name: String
    public let match: [String]
    public let hotCueColors: [Int]                  // (the profile's: what the pages send for hot cues 1-8)
    public let generic: Bool                        // (any MIDI device: no profile of its own, lights on / off)
    public let audioDevice: String?                 // (a MIDI controller's own sound card, by name: the mix on its
                                                    // outputs 1-2, the headphones on 3-4, when it's the chosen output)
    public let initMessages: [[UInt8]]              // (sent when it connects: "init", hex; a sysex or a short message)
    public let keepAlive: (msg: [UInt8], every: Double)?   // (sent every `every` s while it's connected, or it drops
                                                           // into its demo: the DDJ-FLX4's)
    public private(set) var padColors: [Int]?       // (yours: nil, the profile's)
    public private(set) var controls: [Control] = []
    private var byMsg: [Int: (Int, Bool)] = [:]   // msg key → (control index, is the 14-bit's LSB)
    private var overrides: [String: Binding] = [:]
    private var overrideRaw: [String: [String: Any]] = [:]   // (as written: saved back as they were)
    // the controls' state: buttons down, toggles on, 14-bit faders' positions
    private var down: [Int: Bool] = [:], toggled: [String: Bool] = [:], pos14: [Int: Int] = [:], lastRaw: [Int: Int] = [:]
    /// A jog wheel's turn actions ("jog", "jogScratch", "jogNudge", "jogSearch"): their v is how far it turned, in
    /// turns (the binding's v: its steps a turn, 720 if not set); the touch ("jogTouch") is a button's.
    public static let jogTurns: Set<String> = ["jog", "jogScratch", "jogNudge", "jogSearch"]

    private static func key(_ msg: String, _ ch: Int, _ num: Int, val: Int? = nil) -> Int {
        (msg == "note" ? 0 : msg == "pb" ? 2 : 1) << 16 | ch << 8 | num | (val.map { 1 << 20 | $0 << 21 } ?? 0)
    }
    /// The control a message is from: one matched by its value too (a button that sends a value of its own: the
    /// Rane's Shift + PITCH BEND −, CC 69 at 0, and +, CC 69 at 1), else by its message.
    private func find(_ msg: String, _ ch: Int, _ num: Int, _ val: Int) -> (Int, Bool)? {
        byMsg[Self.key(msg, ch, num, val: val)] ?? byMsg[Self.key(msg, ch, num)]
    }

    /// Any MIDI device's: no controls until you touch them in the editor (learn).
    public convenience init(generic device: String, overrides ov: Data? = nil) throws {
        let p = try JSONSerialization.data(withJSONObject: ["name": device, "generic": true, "controls": [] as [Any]])
        try self.init(profile: p, overrides: ov)
    }

    public init(profile: Data, overrides ov: Data? = nil) throws {
        guard let root = try JSONSerialization.jsonObject(with: profile) as? [String: Any], let list = root["controls"] as? [[String: Any]]
        else { throw LoadError.bad("not a controller profile") }
        name = root["name"] as? String ?? "?"
        match = root["match"] as? [String] ?? [name]
        hotCueColors = root["hotCueColors"] as? [Int] ?? []
        generic = root["generic"] as? Bool ?? false
        audioDevice = root["audioDevice"] as? String
        initMessages = (root["init"] as? [String] ?? []).compactMap(Self.bytes)
        if let k = root["keepAlive"] as? [String: Any], let m = (k["msg"] as? String).flatMap(Self.bytes),
           let e = (k["every"] as? NSNumber)?.doubleValue, e >= 0.05 { keepAlive = (m, e) } else { keepAlive = nil }
        for d in list { try addControl(d) }
        baseCount = controls.count
        try setOverrides(ov)
    }

    /// A message written as hex bytes ("F0 7E 00 06 01 F7"): its bytes, or nil if it isn't one.
    public static func bytes(_ hex: String) -> [UInt8]? {
        let b = hex.split(whereSeparator: { $0 == " " || $0 == "," }).map { UInt8($0, radix: 16) }
        guard !b.isEmpty, !b.contains(nil), b[0]! & 0x80 != 0 else { return nil }
        return b.map { $0! }
    }

    private var baseCount = 0                       // the profile's own controls (after them: the ones you added)
    private var added: [[String: Any]] = []         // (as written: saved back)
    private func addControl(_ d: [String: Any]) throws {
        guard let id = d["id"] as? String, let msg = d["msg"] as? String, let ch = d["ch"] as? Int, let num = d["num"] as? Int,
              ["note", "cc", "cc14", "pb"].contains(msg), (1...16).contains(ch), (0...127).contains(num)
        else { throw LoadError.bad("\(name): a control isn't right: \(d)") }
        var c = Control(id: id, label: d["label"] as? String ?? id, section: d["section"] as? String ?? "", msg: msg, ch: ch - 1, num: num,
                        lsb: d["lsb"] as? Int, kind: d["kind"] as? String ?? (msg == "note" ? "button" : "knob"),
                        value: d["value"] as? String ?? "unit", deck: d["deck"] as? Int ?? 1, fixed: d["fixed"] as? String,
                        releaseAlone: d["releaseAlone"] as? Bool ?? false, light: d["light"] as? Bool ?? (msg == "note"), bind: (d["bind"] as? [String: Any]).map(Binding.init))
        c.val = d["val"] as? Int
        c.lightOn = d["lightOn"] as? Int; c.lightOff = d["lightOff"] as? Int
        c.shiftBind = (d["shiftBind"] as? [String: Any]).map(Binding.init)
        let i = controls.count
        let keys = [(Self.key(msg == "note" ? "note" : msg == "pb" ? "pb" : "cc", c.ch, msg == "pb" ? 0 : num, val: c.val), false)] + (msg == "cc14" ? [(Self.key("cc", c.ch, c.lsb ?? num + 32), true)] : [])
        for (k, _) in keys where byMsg[k] != nil { throw LoadError.bad("\(name): two controls send the same message (\(id))") }
        for (k, lsb) in keys { byMsg[k] = (i, lsb) }
        if msg == "cc14" { pos14[i] = 64 << 7 }
        controls.append(c)
    }
    /// The controls you added (messages the profile doesn't know): back to the profile's own, then these.
    private func setAdded(_ list: [[String: Any]]) {
        if controls.count > baseCount {
            byMsg = byMsg.filter { $0.value.0 < baseCount }
            for i in baseCount..<controls.count { down[i] = nil; pos14[i] = nil; lastRaw[i] = nil }   // (no state left for the next one there)
            controls.removeLast(controls.count - baseCount)
        }
        added = []
        for d in list where (try? addControl(d)) != nil { added.append(d) }
    }
    /// A message the profile doesn't know, added as a control of its own ("Added by you"), to be bound like the rest.
    @discardableResult public func addCustom(msg: String, ch: Int, num: Int, button: Bool = false) -> String? {
        guard ["note", "cc"].contains(msg), (1...16).contains(ch), (0...127).contains(num), byMsg[Self.key(msg, ch - 1, num)] == nil else { return nil }
        let id = "added.\(msg)\(ch).\(num)"
        let d: [String: Any] = ["id": id, "label": "\(msg == "note" ? "Note" : "CC") \(num) on channel \(ch)", "section": "Added by you",
                                "msg": msg, "ch": ch, "num": num, "kind": msg == "note" || button ? "button" : "knob", "bind": ["action": ""]]
        setAdded(added + [d])
        return id
    }
    /// A control touched on a device (learn: the editor works out what it is from what it sends): msg note / cc / cc14
    /// (lsb its second CC), kind button / knob / encoder, value unit / signed / offset. Its id, or nil (known already).
    @discardableResult public func learn(msg: String, ch: Int, num: Int, lsb: Int? = nil, kind: String, value: String = "unit") -> String? {
        guard ["note", "cc", "cc14", "pb"].contains(msg), (1...16).contains(ch), (0...127).contains(num),
              byMsg[Self.key(msg == "note" ? "note" : msg == "pb" ? "pb" : "cc", ch - 1, msg == "pb" ? 0 : num)] == nil, lsb.map({ byMsg[Self.key("cc", ch - 1, $0)] == nil }) ?? true
        else { return nil }
        let id = "added.\(msg)\(ch).\(num)"
        let what = msg == "pb" ? "Pitch bend fader" : msg == "note" ? "Note" : msg == "cc14" ? "Fader (CC \(num) + \(lsb ?? num + 32))" : kind == "button" ? "Button (CC \(num))" : kind == "encoder" ? "Endless knob (CC \(num))" : "Knob or fader (CC \(num))"
        var d: [String: Any] = ["id": id, "label": msg == "note" ? "Note \(num), channel \(ch)" : "\(what), channel \(ch)", "section": generic ? "Your controls" : "Added by you",
                                "msg": msg, "ch": ch, "num": num, "kind": msg == "note" ? "button" : kind, "value": value, "bind": ["action": ""]]
        if let lsb { d["lsb"] = lsb }
        if generic && (msg == "note" || kind == "button") { d["light"] = true }
        setAdded(added + [d])
        return id
    }
    /// What a CC's values (one touch of the control) say it is: (kind, value) for learn. 0 / 127 alone (a few): a
    /// button; small steps by 1 / 127: an endless knob (signed); by 63 / 65: the other kind (offset); else a knob or fader.
    public static func classify(_ vals: [Int]) -> (String, String) {
        let set = Set(vals)
        let lit = set.subtracting([0])   // (a button: one value when pressed, 0 let go; the same one again and again: turning)
        if lit.count <= 1, vals.count <= 4, (lit.first ?? 127) >= 64, vals.count == 1 || set.contains(0) { return ("button", "unit") }
        if set.count <= 3, vals.allSatisfy({ (1...10).contains($0) || (118...127).contains($0) }) { return ("encoder", "signed") }
        if set.count <= 3, vals.allSatisfy({ (54...74).contains($0) && $0 != 64 }) { return ("encoder", "offset") }
        return ("knob", "unit")
    }
    /// A control you added: its name, its light (lightOn / lightOff 0-127, light on / off), as the editor sets them.
    public func setAdded(_ id: String, label: String? = nil, light: Bool? = nil, lightOn: Int? = nil, lightOff: Int? = nil) {
        setAdded(added.map { d in
            guard d["id"] as? String == id else { return d }
            var d = d
            if let label { let t = label.trimmingCharacters(in: .whitespaces); if !t.isEmpty { d["label"] = String(t.prefix(60)) } }
            if let light { d["light"] = light }
            if let lightOn { d["lightOn"] = max(0, min(127, lightOn)) }
            if let lightOff { d["lightOff"] = max(0, min(127, lightOff)) }
            return d
        })
    }

    /// One you added, gone (with its binding).
    public func removeCustom(_ id: String) {
        setAdded(added.filter { $0["id"] as? String != id })
        setOverride(id, nil); setOverride(id + "@shift", nil)
    }
    /// What a control you added is: button, knob (a knob or fader), encoder (an endless knob). Its binding goes.
    public func setAddedKind(_ id: String, _ kind: String) {
        guard ["button", "knob", "encoder", "encoder64"].contains(kind) else { return }
        setAdded(added.map { d in
            guard d["id"] as? String == id, d["msg"] as? String != "note" else { return d }
            var d = d; d["kind"] = kind == "encoder64" ? "encoder" : kind; d["value"] = kind == "encoder" ? "signed" : kind == "encoder64" ? "offset" : "unit"
            if d["msg"] as? String == "cc14" && kind != "knob" { d["msg"] = "cc"; d["lsb"] = nil }   // (a 14-bit fader taken for one CC)
            if generic { d["light"] = kind == "button" }
            return d
        })
        setOverride(id, nil); setOverride(id + "@shift", nil)
    }
    public func isAdded(_ id: String) -> Bool { added.contains { $0["id"] as? String == id } }

    /// Your changes (the overrides file's contents; nil: none, all as the profile has them).
    public func setOverrides(_ data: Data?) throws {
        var o: [String: Binding] = [:], raw: [String: [String: Any]] = [:]
        if let data, !data.isEmpty {
            guard let root = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw LoadError.bad("\(name): the mapping file isn't right") }
            for (id, b) in root["controls"] as? [String: Any] ?? [:] {
                guard let b = b as? [String: Any] else { continue }
                o[id] = Binding(b); raw[id] = b
            }
            setAdded(root["added"] as? [[String: Any]] ?? [])
            setPadColors(root["padColors"] as? [Int])
        } else { setAdded([]); padColors = nil }
        overrides = o; overrideRaw = raw; toggled = [:]
    }
    public var overrideCount: Int { overrides.count + added.count + (padColors == nil ? 0 : 1) }
    /// Your hot cue colours (8 of the device's colour numbers, 1-63; nil or the profile's own: back to them).
    public func setPadColors(_ c: [Int]?) {
        guard let c, c.count == hotCueColors.count, c.allSatisfy({ (1...63).contains($0) }), c != hotCueColors else { padColors = nil; return }
        padColors = c
    }
    /// One control's binding changed ("<id>" or "<id>@shift"; nil: back to its default).
    public func setOverride(_ id: String, _ b: [String: Any]?) {
        if let b { overrides[id] = Binding(b); overrideRaw[id] = b } else { overrides[id] = nil; overrideRaw[id] = nil }
        toggled[id] = nil
    }
    /// Your changes as the mapping file holds them (nil: none).
    public func overridesData() -> Data? {
        guard !overrideRaw.isEmpty || !added.isEmpty || padColors != nil else { return nil }
        var root: [String: Any] = ["device": name, "controls": overrideRaw]
        if !added.isEmpty { root["added"] = added }
        if let padColors { root["padColors"] = padColors }
        return try? JSONSerialization.data(withJSONObject: root, options: [.prettyPrinted, .sortedKeys])
    }
    /// A control by its id.
    public func control(id: String) -> Control? { controls.first { $0.id == id } }
    /// The control that sends this message, if any (fixed ones too): Learn.
    public func control(_ st: UInt8, _ d1: UInt8, _ d2: UInt8 = 0) -> Control? {
        let kind = st & 0xF0, ch = Int(st & 0x0F)
        let msg = kind == 0x90 || kind == 0x80 ? "note" : kind == 0xB0 ? "cc" : kind == 0xE0 ? "pb" : ""
        guard !msg.isEmpty, let (i, _) = kind == 0xE0 ? find("pb", ch, 0, -1) : find(msg, ch, Int(d1), Int(d2)) else { return nil }
        return controls[i]
    }

    /// A control's binding now: yours, else its default. With Shift: your "@shift" one, else its default Shift one,
    /// else the same as without ("@shift" with action "=": the same as without, over a default Shift one).
    public func binding(_ c: Control, shift: Bool) -> Binding? {
        if shift {
            if let b = overrides[c.id + "@shift"] { if b.action != "=" { return b } }
            else if let b = c.shiftBind { return b }
        }
        return overrides[c.id] ?? c.bind
    }

    /// The mixer's actions: a controller bound to one of these works the app's mixer (its name shows over it).
    public static let mixerActions: Set<String> = ["fader", "xf", "eqHi", "eqMid", "eqLo", "trim", "pfl", "hpMix", "hpLevel"]
    /// Whether any control, with Shift or without, works the mixer (`mixerActions`).
    public var mixes: Bool {
        controls.contains { c in [false, true].contains { binding(c, shift: $0).map { Self.mixerActions.contains($0.action) } ?? false } }
    }

    /// A message from the controller (status, data 1, data 2) → what it does.
    public func handle(_ st: UInt8, _ d1: UInt8, _ d2: UInt8, shift: Bool) -> Outcome {
        let kind = st & 0xF0, ch = Int(st & 0x0F)
        var on = kind == 0x90 && d2 > 0, off = kind == 0x80 || (kind == 0x90 && d2 == 0)
        let msg: String
        if on || off { msg = "note" } else if kind == 0xB0 { msg = "cc" } else if kind == 0xE0 { msg = "pb" } else { return .unknown }
        guard let (i, isLSB) = msg == "pb" ? find("pb", ch, 0, -1) : find(msg, ch, Int(d1), Int(d2)) else { return .unknown }
        let c = controls[i]
        if c.fixed != nil { return .fixed(c.id) }
        if c.kind == "trigger" { on = true; off = false; down[i] = false }   // (a value of its own: each one a press, no release)
        else if c.isButton && c.msg == "cc" {   // (a CC button: pressed from 64 up; the same again changes nothing)
            on = d2 >= 64; off = !on
            if on == (down[i] ?? false) { return .events([]) }
        }
        guard let b = binding(c, shift: shift), !b.action.isEmpty else {
            if c.isButton { _ = pressOf(i, c, on) }   // (still followed: a release alone)
            return .events([])
        }
        let deck = (b.deck ?? c.deck) - 1
        func ev(_ v: Double) -> Outcome { .events([Event(a: b.action, deck: deck, v: v)]) }
        if c.isButton {
            let press = pressOf(i, c, on)
            switch b.mode ?? "press" {
            case "hold": return on ? ev(b.v ?? 1) : off ? ev(b.off ?? 0) : .events([])
            case "toggle":
                guard press else { return .events([]) }
                let t = !(toggled[c.id] ?? false); toggled[c.id] = t
                return ev(t ? b.v ?? 1 : b.off ?? 0)
            case "value": return ev(on ? 1 : 0)
            default: return press ? ev(b.v ?? 1) : .events([])
            }
        }
        // a jog wheel: how far it turned (an endless knob's steps; an absolute one's change, round the 128), in turns
        if Self.jogTurns.contains(b.action) {
            var d: Int
            switch c.value {
            case "signed": d = d2 < 64 ? Int(d2) : Int(d2) - 128
            case "offset": d = Int(d2) - 64
            default:
                let was = lastRaw[i]; lastRaw[i] = Int(d2)
                guard let was else { return .events([]) }
                d = ((Int(d2) - was + 192) & 127) - 64
            }
            guard d != 0 else { return .events([]) }
            if b.invert { d = -d }
            return ev(Double(d) / max(1, b.v ?? 720))
        }
        // a knob, fader, endless knob
        var v: Double
        if c.msg == "pb" {   // (pitch bend: d1 the low 7 bits, d2 the high)
            v = Double(Int(d2) << 7 | Int(d1)) / 16383
            if b.invert { v = 1 - v }
        } else if c.msg == "cc14" {
            let p = pos14[i] ?? 0
            pos14[i] = isLSB ? (p & ~0x7F) | Int(d2) : Int(d2) << 7 | (p & 0x7F)
            v = Double(pos14[i]!) / 16383
            if b.invert { v = 1 - v }
        } else {
            switch c.value {
            case "signed": v = Double(d2 < 64 ? Int(d2) : Int(d2) - 128) * (b.v ?? 1); if b.invert { v = -v }   // (v: a click's worth)
            case "offset": v = Double(Int(d2) - 64) * (b.v ?? 1); if b.invert { v = -v }
            case "raw": v = Double(d2); if b.invert { v = 127 - v }
            default: v = Double(d2) / 127; if b.invert { v = 1 - v }
            }
        }
        if (b.mode ?? "value") == "press" {   // (a knob bound to a button's action: when it's turned past the middle)
            let was = down[i] ?? false, now = d2 >= 64; down[i] = now
            return now && !was ? ev(b.v ?? 1) : .events([])
        }
        return ev(v)
    }

    /// An action's light state's key (its action, deck 0-3, and the value it's sent with).
    public static func lightKey(_ a: String, _ deck: Int, _ v: Double) -> String {
        "\(a)/\(deck)/" + (v == v.rounded() && abs(v) < 1e6 ? String(Int(v)) : String(v))
    }
    /// The controls' lights from the page's states (lightKey → value): each lit control with what it's bound to has
    /// (channel 0-15, note, its value, or nil: what it's bound to has no light now, or it's bound to nothing).
    /// A generic device's: on / off (lightOn when lit: the page's value 2 and up, a colour or 127; else lightOff), a CC
    /// button's light a CC.
    public func lights(_ states: [String: Int]) -> [(ch: Int, note: Int, value: Int?, cc: Bool)] {
        controls.compactMap { c in
            guard c.light, c.fixed == nil, c.msg == "note" || (generic && c.isButton && c.msg == "cc"), let b = binding(c, shift: false) else { return nil }
            let deck = (b.deck ?? c.deck) - 1
            var value = b.action.isEmpty ? nil : states[Self.lightKey(b.action, deck, b.v ?? 1)]
            if generic {
                guard !b.action.isEmpty else { return (c.ch, c.num, nil, c.msg == "cc") }
                return (c.ch, c.num, (value ?? 0) >= 2 ? c.lightOn ?? 127 : c.lightOff ?? 0, c.msg == "cc")
            }
            // a pad lit as a hot cue (its deck in hot cue mode): your colour for that hot cue
            if b.action == "pad", let pc = padColors, let v = value, v > 0, let n = b.v.map({ Int($0) }), (1...pc.count).contains(n),
               (states[Self.lightKey("padMode", deck, 0)] ?? 0) >= 64 { value = v >= 64 ? pc[n - 1] + 64 : pc[n - 1] }
            return (c.ch, c.num, value, false)
        }
    }

    /// A button's press (its release alone too, if it counts as one: the Rane's PLAY while its record winds down).
    private func pressOf(_ i: Int, _ c: Control, _ on: Bool) -> Bool {
        let was = down[i] ?? false
        down[i] = on
        return on || (c.releaseAlone && !was)
    }

    /// The controls as a list for the settings page (JSON-able): each with its default and your binding.
    public func describe() -> [[String: Any]] {
        func bd(_ b: Binding?) -> Any {
            guard let b else { return NSNull() }
            var d: [String: Any] = ["action": b.action]
            if let x = b.deck { d["deck"] = x }; if let x = b.mode { d["mode"] = x }; if let x = b.v { d["v"] = x }
            if let x = b.off { d["off"] = x }; if b.invert { d["invert"] = true }
            return d
        }
        return controls.map { c in
            var d: [String: Any] = ["id": c.id, "label": c.label, "section": c.section, "msg": c.msg, "ch": c.ch + 1, "num": c.num,
                                    "kind": c.kind, "value": c.value, "deck": c.deck, "default": bd(c.bind)]
            if let f = c.fixed { d["fixed"] = f }
            if isAdded(c.id) { d["added"] = true }
            if c.isButton { d["button"] = true }
            if let v = c.val { d["val"] = v }
            if let l = c.lsb { d["lsb"] = l }
            if generic { d["light"] = c.light; d["lightOn"] = c.lightOn ?? 127; d["lightOff"] = c.lightOff ?? 0 }
            if let b = overrides[c.id] { d["bind"] = bd(b) }
            if let b = overrides[c.id + "@shift"] { d["shiftBind"] = bd(b) }
            if let b = c.shiftBind { d["shiftDefault"] = bd(b) }
            return d
        }
    }
}
