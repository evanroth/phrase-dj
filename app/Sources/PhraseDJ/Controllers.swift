// DJ controllers over MIDI (CoreMIDI). For now the Rane ONE MKII, mapped as djay Pro has it (its mapping file in
// ~/Music/djay/MIDI Mappings, read, never changed, and a capture of what the unit sends):
//   • its mixer is the hardware's: each deck plays unmixed on its own outputs of the Rane (deck 1 on 1-2, deck 2 on
//     3-4: Mixer.setExternalMixer), and its faders, EQ, crossfader and cue do the mixing, as in djay;
//   • the platters (handled here, on the MIDI thread as the messages come: the main thread, busy with the page, held
//     them back and let them through in bunches): each sends its record's position, 3600 counts a turn
//     (CC 6 on the deck's channel, 7 bits, wrapping), 2000 counts a second at 33 1/3 with the pitch fader in the
//     middle; the motor follows the pitch fader. While the record turns steadily at the motor's speed the deck plays
//     as usual (its tempo, key lock, sync); held, scratched or spun back, the deck follows the record exactly (the
//     engine's scratch path); turning steadily at the motor's speed again, it plays on. Motor off: moving the record
//     scratches, resting it the deck is as before;
//   • the decks' play state goes back to the Rane, as djay sends it: its PLAY light (note 0 on the deck's channel: 12
//     playing, 4 stopped) and its motor (CC 67 start, CC 68 stop, value 127, on the deck's channel; 65 / 66 the same
//     at once; found in djay Pro 5.6.5: RaneOneMK2Sender platterController:setMotorRunning:instant: sends
//     sendValue:127 forChannel:deck-1 messageType:3 (a CC) data:0x41…0x44). So the platter turns as the deck plays,
//     whatever started it (the mouse too). The Rane also starts and stops its motor itself at its PLAY: the state is
//     sent again just after each press, so a press the app didn't act on (no song yet) doesn't leave them apart;
//   • everything else goes to the page as it would from its own buttons: the event "midi" {a, deck, v, shift}
//     (twodeck.html: window.__midiAction).
// Messages (channel = deck: 1, 2; the deck's pads and loops on 5, 6; Shift on 16, note 50):
//   notes, deck channel: 0 play, 1 cue, 2 sync, 3 sync (shift: off), 5 to the start, 6 load, 7 library back, 11 / 12
//   pitch bend + / −, 13 key, 16 library, 43 tempo range, 49 last cue and play, 70 / 72 acapella / instrumental;
//   CC: 0 library knob (relative), 9 + 41 pitch fader (14 bits; 0 at the top), 26 filter;
//   pad channel: notes 0 / 7 / 11 / 12 / 13 pad modes (hot cue, roll, sampler, stems, saved loop), 20-27 the pads
//   (28-35 with shift), 9 slip, 36 motor (with shift), 52 / 53 loop half / double, 54 / 55 loop in / out, 63 auto
//   loop, 65 reloop.
// Any other MIDI device (a controller, a pad box, a keyboard): every MIDI source but the Rane, the S3, the IAC bus and
// network sessions is listened to, each with a mapping of its own that starts empty (MappingEngine(generic:)); while
// Settings ▸ Controller mapping shows it, each control touched is added to it as what it sends says it is (learnFeed),
// to be bound like the Rane's. Its lights: note-ons or CCs back to it, on / off per control. Its Shift: a control bound
// to the "shift" action.
import AppKit
import AVFoundation
import CoreMIDI
import DeckEngine
import os

@MainActor final class Controllers {
    unowned let app: AppDelegate
    private var client = MIDIClientRef(), inPort = MIDIPortRef(), outPort = MIDIPortRef()
    private var raneSrc: MIDIEndpointRef = 0, raneDst: MIDIEndpointRef = 0
    private(set) var raneName: String?
    nonisolated static let umpWords = [1, 1, 1, 2, 2, 4, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4]   // (a UMP's size in words, by its type)
    private var shift = false
    private var fader = [Int](repeating: 64 << 7, count: 2)   // 14-bit pitch fader positions
    private let mixer: Mixer
    // Only the platters are shared with CoreMIDI and the watchdog. Neither waits for the page to run.
    private let platters: OSAllocatedUnfairLock<Platters>
    private var watchdog: DispatchSourceTimer?
    private var shownPlaying: [Bool?] = [nil, nil]   // (main thread) the play state last sent to the Rane, per deck
    private var held = [false, false]                // (main thread) a hot cue / CUE held: playing only while held
    private var lights: [Int: Int] = [:]             // (main thread) the button / pad lights as sent: channel << 8 | note → value
    private var wanted: [Int: Int] = [:]             // (main thread) … as the page last wants them
    private var playDown = [false, false]            // (main thread) PLAY held (its press came)
    private var healAt = [0.0, 0.0]                  // (main thread) when the motor was last put right (at most once a second)
    private var pressAt = [0.0, 0.0]   // (main thread) when PLAY / CUE was pressed on each deck: the log says how long it took
    private var lightStates: [String: Int] = [:]   // (the page's last: the Rane's lights again when a binding changes)
    private var previewing: [Int: Int] = [:]        // (Settings' pad colour picker: the pads it shows, key → value)
    private var faderSeen = Set<String>()
    private var lines: [Double?] = [nil, nil]   // the Rane's line faders (0 … 1), once each has moved: the page's master follows them
    static let raneName = "Rane ONE MKII"
    /// The Traktor Kontrol S3 (over USB HID: KontrolS3.swift)
    private(set) var s3: KontrolS3?
    /// The controller connected, for the pages ("controller" {name, externalMixer, paddle, kind}): the Rane (its own
    /// mixer mixes, its FX paddles) or the S3 (the app's mixer, its faders working it)
    var controllerName: String? { raneName ?? (s3?.connected == true ? KontrolS3.productName : generics.values.sorted { $0.id < $1.id }.first?.name) }
    /// The one named over the mixer: the Rane, the S3, or a MIDI device mapped to work the mixer (MappingEngine.mixes).
    /// Not one without: two F1s (pads and knobs, no faders) aren't the mixer's.
    var mixerName: String? { raneName ?? (s3?.connected == true ? KontrolS3.productName : generics.values.sorted { $0.id < $1.id }.first { $0.mapping?.mixes == true }?.name) }
    func emitController() {
        let rane = raneName != nil, s3on = s3?.connected == true
        app.emitADJ("controller", ["name": controllerName ?? "", "mixerName": mixerName ?? "", "externalMixer": rane, "paddle": rane,
                                   "lines": lines.map { $0.map { $0 as Any } ?? NSNull() },
                                   "kind": rane ? "rane" : s3on ? "s3" : controllerName != nil ? "midi" : ""])
    }

    init(app: AppDelegate) {
        self.app = app
        mixer = app.mixer
        platters = OSAllocatedUnfairLock(initialState: Platters(mixer: mixer))
        MIDIClientCreateWithBlock("PhraseDJ" as CFString, &client) { @Sendable [weak self] n in
            if n.pointee.messageID == .msgSetupChanged { DispatchQueue.main.async { [weak self] in self?.scan() } }
        }
        MIDIInputPortCreateWithProtocol(client, "in" as CFString, ._1_0, &inPort) { @Sendable [weak self] list, ref in
            let dev = Int(bitPattern: ref)   // (0: the Rane; else a generic device's id: MidiDevice)
            var msgs: [(UInt64, UInt8, UInt8, UInt8)] = []
            // every packet, read in place (a packet can be longer than the struct's 64 words; a copy of the list held the
            // first packet only, and read past it for the others)
            for p in list.unsafeSequence() {
                // every message in the packet: the Rane sends some together (its FX paddle: its note and FX DEPTH's
                // value in one packet; only the first was read, so the paddle's "on" never came). UMP: a MIDI 1.0
                // channel voice message is one word (type 2); other types are skipped by their size
                let count = Int(p.pointee.wordCount), ts = p.pointee.timeStamp
                let words = UnsafeRawPointer(p) + MemoryLayout<MIDIEventPacket>.offset(of: \.words)!
                var i = 0
                while i < count {
                    let w = words.load(fromByteOffset: 4 * i, as: UInt32.self), type = Int(w >> 28)
                    i += Controllers.umpWords[type]
                    guard type == 2 else { continue }
                    let st = UInt8((w >> 16) & 0xFF), d1 = UInt8((w >> 8) & 0x7F), d2 = UInt8(w & 0x7F)
                    // the platters: deck 1 and 2's CC 6, here and now (their own time stamps say when they moved)
                    if dev == 0 && st & 0xF0 == 0xB0 && d1 == 6 && st & 0x0F < 2 {
                        let t = Controllers.seconds(ts)
                        self?.platters.withLock { $0.platter(Int(st & 0x0F), Int(d2), t) }
                    } else {
                        // (what moves the motor's speed, told to the platters as it comes, before the motor has answered:
                        // the pitch fader, CC 9 + 41, and PITCH RANGE, note 43, whatever they're mapped to)
                        if dev == 0 && st & 0x0F < 2 {
                            let k = Int(st & 0x0F), t = Controllers.seconds(ts)
                            if st & 0xF0 == 0xB0 && (d1 == 9 || d1 == 41) { self?.platters.withLock { $0.fader(k, d2, fine: d1 == 41, t) } }
                            else if st & 0xF0 == 0x90 && d1 == 43 && d2 > 0 { self?.platters.withLock { $0.rangePressed(k, t) } }
                        }
                        msgs.append((ts, st, d1, d2))
                    }
                }
            }
            guard !msgs.isEmpty else { return }
            DispatchQueue.main.async { [weak self, msgs] in
                guard let self else { return }
                for (ts, st, d1, d2) in msgs {
                    if dev == 0 { self.receive(ts, st, d1, d2) }
                    else { self.receiveGeneric(dev, st, d1, d2, at: Controllers.seconds(ts)) }
                }
            }
        }
        let wd = DispatchSource.makeTimerSource(queue: DispatchQueue(label: "platters", qos: .userInteractive))
        wd.schedule(deadline: .now() + 0.1, repeating: 0.02)
        wd.setEventHandler { @Sendable [weak self] in self?.platters.withLock { $0.platterWatch() } }
        wd.resume(); watchdog = wd
        MIDIOutputPortCreate(client, "out" as CFString, &outPort)
        loadMapping()
        scan()
        s3 = KontrolS3(ctl: self, mixer: mixer)
    }
    /// The S3 connected or gone (main thread): its sound card, the page told.
    func s3Changed() {
        applyRouting()
        emitController()
        if watching { pickEditDevice(); emitMapping() }
    }

    private func name(_ o: MIDIObjectRef) -> String {
        var s: Unmanaged<CFString>?; MIDIObjectGetStringProperty(o, kMIDIPropertyDisplayName, &s); return (s?.takeRetainedValue() as String?) ?? ""
    }
    /// Look for the controller (at launch and whenever MIDI devices come and go).
    func scan() {
        var src: MIDIEndpointRef = 0, dst: MIDIEndpointRef = 0
        for i in 0..<MIDIGetNumberOfSources() where name(MIDIGetSource(i)) == Self.raneName { src = MIDIGetSource(i) }
        for i in 0..<MIDIGetNumberOfDestinations() where name(MIDIGetDestination(i)) == Self.raneName { dst = MIDIGetDestination(i) }
        if src != raneSrc {
            if raneSrc != 0 { MIDIPortDisconnectSource(inPort, raneSrc) }
            raneSrc = src; lines = [nil, nil]
            if src != 0 { MIDIPortConnectSource(inPort, src, nil) }
            raneName = src != 0 ? Self.raneName : nil
            djLog("controllers: %@", src != 0 ? "\(Self.raneName) connected" : "no controller")
            // (after launch has finished: the page's web view may not be there yet)
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.applyRouting()
                self.emitController()
                if self.watching { self.pickEditDevice(); self.emitMapping() }
            }
        }
        if dst != raneDst { shownPlaying = [nil, nil]; lights = [:]; wanted = [:] }   // (a new connection: tell it the state, the lights)
        raneDst = dst
        scanGeneric()
    }

    // ---- any other MIDI device
    @MainActor final class MidiDevice {
        let id: Int, name: String
        var src: MIDIEndpointRef = 0, dst: MIDIEndpointRef = 0
        var mapping: MappingEngine?
        var shift = false
        var lights: [Int: Int] = [:]   // (as sent: cc << 16 | channel << 8 | number → value)
        var keepAlive: DispatchSourceTimer?   // (its profile's keep-alive message, sent while it's connected)
        init(id: Int, name: String) { self.id = id; self.name = name }
        var key: String { "midi:" + name }
    }
    private(set) var generics: [Int: MidiDevice] = [:]
    private var genericIds: [String: Int] = [:]   // (a device's name → its id, kept while the app runs)
    /// Whether a source is macOS's own IAC bus or a network session (not controllers): by its driver.
    private func isBus(_ e: MIDIEndpointRef) -> Bool {
        var s: Unmanaged<CFString>?
        MIDIObjectGetStringProperty(e, kMIDIPropertyDriverOwner, &s)
        var owner = (s?.takeRetainedValue() as String?) ?? ""
        var ent = MIDIEntityRef(), dev = MIDIDeviceRef()
        if owner.isEmpty, MIDIEndpointGetEntity(e, &ent) == noErr, MIDIEntityGetDevice(ent, &dev) == noErr {
            var d: Unmanaged<CFString>?; MIDIObjectGetStringProperty(dev, kMIDIPropertyDriverOwner, &d); owner = (d?.takeRetainedValue() as String?) ?? ""
            if owner.isEmpty { owner = name(dev) }
        }
        return owner.contains("IAC") || owner.contains("AppleMIDIRTP") || owner == "Network"
    }
    /// Connect to every MIDI source that isn't the Rane, the S3, the IAC bus or a network session (two with one name:
    /// "<name> 2"); one gone, let go. Each with its mapping (your file for that name, or empty).
    private func scanGeneric() {
        var found: [String: (MIDIEndpointRef, MIDIEndpointRef)] = [:], count: [String: Int] = [:]
        var dsts: [String: [MIDIEndpointRef]] = [:]
        for i in 0..<MIDIGetNumberOfDestinations() { let e = MIDIGetDestination(i); dsts[name(e), default: []].append(e) }
        for i in 0..<MIDIGetNumberOfSources() {
            let e = MIDIGetSource(i), n = name(e)
            guard !n.isEmpty, n != Self.raneName, n != KontrolS3.productName, n != DjayLearn.device, !n.hasPrefix("IAC Driver"), !isBus(e) else { continue }
            var off: Int32 = 0; MIDIObjectGetIntegerProperty(e, kMIDIPropertyOffline, &off)
            guard off == 0 else { continue }
            let k = count[n, default: 0]; count[n] = k + 1
            let unique = k == 0 ? n : "\(n) \(k + 1)"
            found[unique] = (e, dsts[n].flatMap { $0.indices.contains(k) ? $0[k] : nil } ?? 0)
        }
        var changed = false
        for (id, d) in generics where found[d.name] == nil {
            MIDIPortDisconnectSource(inPort, d.src); generics[id] = nil; changed = true
            d.keepAlive?.cancel(); d.keepAlive = nil
            djLog("controllers: %@ gone", d.name)
            for (key, var j) in gjog where key.hasPrefix("\(id).") { if j.hand { jogLetGo(&j) }; gjog[key] = nil }   // (a hand on its wheel lets go)
        }
        for (n, (src, dst)) in found {
            if let d = generics.values.first(where: { $0.name == n }) {
                if d.src != src { MIDIPortDisconnectSource(inPort, d.src); d.src = src; MIDIPortConnectSource(inPort, src, UnsafeMutableRawPointer(bitPattern: d.id)) }
                if d.dst != dst { d.dst = dst; d.lights = [:]; greet(d) }
                continue
            }
            let id = genericIds[n] ?? (genericIds.count + 1); genericIds[n] = id
            let d = MidiDevice(id: id, name: n); d.src = src; d.dst = dst
            d.mapping = Self.loadGeneric(n)
            MIDIPortConnectSource(inPort, src, UnsafeMutableRawPointer(bitPattern: id))
            generics[id] = d; changed = true
            djLog("controllers: %@ connected (MIDI%@): %d controls mapped%@", n, dst != 0 ? ", lights" : ", no way back for lights",
                  d.mapping?.controls.count ?? 0, d.mapping?.generic == true && (d.mapping?.controls.count ?? 0) > 0 ? " (\(d.mapping!.name), built in)" : "")
            greet(d)
        }
        guard changed else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.emitController(); self.showGenericLights()
            if self.watching { self.pickEditDevice(); self.emitMapping() }
            if self.hasCuePairController || self.app.mixer.cuePairOn { self.applyRouting() }   // (its sound card: the mix follows)
        }
    }
    /// A device's profile's start-up messages (sent once it connects: the Mixtracks' demo light show off, every knob's
    /// place asked for), and its keep-alive one every so often (the DDJ-FLX4 drops into its demo without it).
    private func greet(_ d: MidiDevice) {
        d.keepAlive?.cancel(); d.keepAlive = nil
        guard d.dst != 0, let m = d.mapping else { return }
        for msg in m.initMessages { Self.sendBytes(msg, to: d.dst, port: outPort) }
        if !m.initMessages.isEmpty { djLog("controllers: %@: %d start-up messages sent", d.name, m.initMessages.count) }
        guard let (msg, every) = m.keepAlive else { return }
        let t = DispatchSource.makeTimerSource(queue: .global(qos: .utility)), dst = d.dst
        t.schedule(deadline: .now() + every, repeating: every, leeway: .milliseconds(20))
        t.setEventHandler { @Sendable [outPort] in Controllers.sendBytes(msg, to: dst, port: outPort) }
        t.resume(); d.keepAlive = t
    }
    /// Any MIDI 1.0 message (a sysex too: as MIDI 2.0's 7-bit data packets, 6 bytes each) to a device.
    private nonisolated static func sendBytes(_ b: [UInt8], to dst: MIDIEndpointRef, port: MIDIPortRef) {
        guard let st = b.first else { return }
        if st != 0xF0 {
            guard b.count == 3 || b.count == 2 else { return }
            send(st, b[1], b.count == 3 ? b[2] : 0, to: dst, port: port); return
        }
        let data = Array(b.dropFirst().prefix { $0 != 0xF7 })
        var list = MIDIEventList()
        var pk = MIDIEventListInit(&list, ._1_0)
        let chunks = stride(from: 0, to: max(data.count, 1), by: 6).map { Array(data[$0..<min($0 + 6, data.count)]) }
        for (i, c) in chunks.enumerated() {
            let status: UInt32 = chunks.count == 1 ? 0 : i == 0 ? 1 : i == chunks.count - 1 ? 3 : 2   // (complete, start, go on, end)
            var p = [UInt8](repeating: 0, count: 6); for (j, x) in c.enumerated() { p[j] = x }
            var w: [UInt32] = [0x3000_0000 | status << 20 | UInt32(c.count) << 16 | UInt32(p[0]) << 8 | UInt32(p[1]),
                               UInt32(p[2]) << 24 | UInt32(p[3]) << 16 | UInt32(p[4]) << 8 | UInt32(p[5])]
            pk = MIDIEventListAdd(&list, MemoryLayout<MIDIEventList>.size, pk, 0, 2, &w)
        }
        MIDISendEventList(port, dst, &list)
    }
    static func fileName(_ device: String) -> String { device.replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "-") }
    /// The MIDI controllers the app knows (controllers/*.json with "generic": true): each one's port names ("match")
    /// and file, read once.
    private static let builtIns: [(match: [String], file: URL)] = {
        let files = (try? FileManager.default.contentsOfDirectory(at: profileURL(""), includingPropertiesForKeys: nil)) ?? []
        return files.filter { $0.pathExtension == "json" }.sorted { $0.lastPathComponent < $1.lastPathComponent }.compactMap { f in
            guard let d = try? Data(contentsOf: f), let root = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                  root["generic"] as? Bool == true, let match = root["match"] as? [String] else { return nil }
            return (match, f)
        }
    }()
    /// A MIDI controller the app knows, by its port's name (the DDJ-REV1's, the DDJ-FLX4's …): its profile, else none
    /// (it starts empty). The name itself first, else the longest name in it ("DJControl Inpulse 200 Mk2 MIDI" is the
    /// MK2, not the first Inpulse 200).
    static func builtInProfile(_ device: String) -> Data? {
        var best: (Int, URL)? = nil
        for (match, f) in builtIns {
            for m in match {
                let score = device.caseInsensitiveCompare(m) == .orderedSame ? 1000 : device.localizedCaseInsensitiveContains(m) ? m.count : 0
                if score > (best?.0 ?? 0) { best = (score, f) }
            }
        }
        return best.flatMap { try? Data(contentsOf: $0.1) }
    }
    private static func loadGeneric(_ device: String) -> MappingEngine? {
        let mine = mappingsFolder.appendingPathComponent("\(fileName(device)).json")
        if let p = builtInProfile(device) {
            do { return try MappingEngine(profile: p, overrides: try? Data(contentsOf: mine)) }
            catch { djLog("controllers: the %@ mapping (or yours over it) can't be read (%@): starting empty", device, "\(error)") }
        }
        do { return try MappingEngine(generic: device, overrides: try? Data(contentsOf: mine)) }
        catch {
            djLog("controllers: your mapping %@ can't be read (%@): starting empty", mine.path, "\(error)")
            return try? MappingEngine(generic: device)
        }
    }
    /// A message from a generic device (main thread): what it's bound to, to the page; Shift kept here. While the editor
    /// shows the device, a control it doesn't know yet is learnt.
    private func receiveGeneric(_ id: Int, _ st: UInt8, _ d1: UInt8, _ d2: UInt8, at t: Double = CACurrentMediaTime()) {
        guard let dev = generics[id], let m = dev.mapping else { return }
        let kind = st & 0xF0
        guard kind == 0x80 || kind == 0x90 || kind == 0xB0 || kind == 0xE0 else { return }
        let known = m.control(st, d1, d2) != nil
        if watching { watched(st, d1, d2, device: dev.key, shift: dev.shift) }
        if !known {
            if watching && editDevice == dev.key { learnFeed(dev, st, d1, d2) }
            return
        }
        if learning { return }   // (Learn: a control only picks its row)
        guard case .events(let es) = m.handle(st, d1, d2, shift: dev.shift) else { return }
        if kind != 0xB0 || m.control(st, d1, d2)?.isButton == true, let e = es.first, !MappingEngine.jogTurns.contains(e.a) {   // (presses logged; knobs, faders, wheels not: too many)
            djLog("controllers: %@ %@ → %@ deck %d %g%@", dev.name, m.control(st, d1, d2)?.id ?? "?", e.a, e.deck + 1, e.v, dev.shift ? " (Shift)" : "")
        }
        for e in es {
            if e.a == "shift" { dev.shift = e.v > 0; continue }
            if e.a == "jogTouch" || MappingEngine.jogTurns.contains(e.a) { jogEvent(dev, e.a, e.deck, e.v, t); continue }
            app.emitADJ("midi", ["a": e.a, "deck": e.deck, "v": e.v, "shift": dev.shift])
        }
    }

    // ---- jog wheels on any MIDI controller (main thread; as the S3's): touched on top, the deck follows the wheel (a
    // scratch: a turn is 1.8 s of the song, a record at 33⅓); turned by its edge, nudged faster / slower while it turns;
    // with Shift, a search. "jogScratch" scratches whether touched or not (djay's scratchingMove: controllers that send
    // the turn on its own CC while touched), letting go when it stops.
    struct GenericJog {
        var touched = false, hand = false, deck = -1, loads = 0, anchor = 0.0, turns = 0.0
        var lastMove = 0.0, bend = 0.0, bendSentAt = 0.0, hist: [(t: Double, turns: Double)] = [], total = 0.0
    }
    private var gjog: [String: GenericJog] = [:]   // (device id . page deck)
    private var gjogTimer: Timer?
    static let jogSecondsPerTurn = 1.8, jogSearchSecondsPerTurn = 60.0
    /// The engine deck a controller's deck plays (decks 1 and 2: AUTO-MODE's scratch deck while it's on, as the Rane's).
    private func jogDeck(_ k: Int) -> Int? {
        let d = k < 2 ? platters.withLock { $0.target[k] } : k
        return d >= 0 && d < mixer.decks.count ? d : nil
    }
    private func jogEvent(_ dev: MidiDevice, _ a: String, _ k: Int, _ v: Double, _ t: Double) {
        let key = "\(dev.id).\(k)"
        var j = gjog[key] ?? GenericJog()
        defer { gjog[key] = j }
        if gjogTimer == nil {
            gjogTimer = Timer.scheduledTimer(withTimeInterval: 0.03, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.jogWatch() } }
        }
        guard let di = jogDeck(k) else { return }
        if a == "jogTouch" {
            j.touched = v > 0
            if j.touched && !dev.shift { _ = jogHold(&j, di) } else if !j.touched && j.hand { jogLetGo(&j) }
            return
        }
        let scratch = a == "jogScratch" || (a == "jog" && j.touched && !dev.shift)
        let search = a == "jogSearch" || (a != "jogScratch" && a != "jogNudge" && dev.shift)
        j.lastMove = t
        if scratch {
            guard jogHold(&j, di) else { return }
            j.turns += v
            mixer.decks[di].scratch(to: j.anchor + j.turns * sampleRate * Self.jogSecondsPerTurn, at: t)
            return
        }
        if search { app.emitADJ("midi", ["a": "seekBy", "deck": di, "v": v * Self.jogSearchSecondsPerTurn, "shift": dev.shift]); return }
        // a nudge: by how fast it turns (a turn a second: ±8%), over the last 50 ms
        j.hist.append((t, j.total)); j.total += v   // (each: when, and how far it had turned before)
        while let f = j.hist.first, t - f.t > 0.05 { j.hist.removeFirst() }
        let f = j.hist.first!, speed = (j.total - f.turns) / max(t - f.t, 0.02)
        if j.bend == 0 { djLog("controllers: jog wheel nudges deck %d", di + 1) }
        j.bend = max(-0.3, min(0.3, speed * 0.08))
        if t - j.bendSentAt > 0.03 { j.bendSentAt = t; app.emitADJ("midi", ["a": "jogBend", "deck": di, "v": j.bend, "shift": false]) }
    }
    /// The hand takes the record on deck `di`: false if it has no song.
    private func jogHold(_ j: inout GenericJog, _ di: Int) -> Bool {
        let dk = mixer.decks[di]
        if j.hand && (j.deck != di || dk.loads.load(ordering: .acquiring) != j.loads) { j.hand = false }
        if j.hand { return true }
        guard dk.isLoaded else { return false }
        j.hand = true; j.deck = di; j.loads = dk.loads.load(ordering: .acquiring); j.turns = 0
        j.anchor = Double(dk.heardFrame)   // (what's heard: the record moves from exactly there)
        dk.scratch(true, from: j.anchor, platter: true)
        djLog("controllers: jog wheel holds deck %d at %.2f s", di + 1, j.anchor / sampleRate)
        return true
    }
    private func jogLetGo(_ j: inout GenericJog) {
        j.hand = false
        if j.deck >= 0 && j.deck < mixer.decks.count { djLog("controllers: jog wheel lets go of deck %d (moved %.2f s)", j.deck + 1, j.turns * Self.jogSecondsPerTurn) }
        if j.deck >= 0 && j.deck < mixer.decks.count { mixer.decks[j.deck].scratch(false) }
    }
    /// Every 30 ms: a wheel that stopped turning ends its nudge; one scratching untouched (jogScratch) lets go.
    private func jogWatch() {
        let now = CACurrentMediaTime()
        for (key, var j) in gjog {
            var changed = false
            if j.bend != 0 && now - j.lastMove > 0.08 {
                j.bend = 0; j.hist = []; changed = true
                let k = Int(key.split(separator: ".").last ?? "0") ?? 0
                if let di = jogDeck(k) { app.emitADJ("midi", ["a": "jogBend", "deck": di, "v": 0.0, "shift": false]) }
            }
            if j.hand && !j.touched && now - j.lastMove > 0.12 { jogLetGo(&j); changed = true }
            if changed { gjog[key] = j }
        }
    }
    /// Learn: a control the device's mapping doesn't have, from what it sends. A note: a button, at once. A CC: its
    /// values over a moment (until 0.35 s without one): 0 / 127 alone a button; small steps around 1 / 127 an endless
    /// knob (64 ± a few: the other kind of endless knob); with CC n + 32 alongside, a 14-bit fader; else a knob or fader.
    private var learnBuf: [Int: [Int]] = [:], learnWork: [Int: DispatchWorkItem] = [:]
    private func learnFeed(_ dev: MidiDevice, _ st: UInt8, _ d1: UInt8, _ d2: UInt8) {
        let kind = st & 0xF0, ch = Int(st & 0x0F) + 1, num = Int(d1)
        if kind == 0x90 && d2 > 0 { added(dev, dev.mapping?.learn(msg: "note", ch: ch, num: num, kind: "button")); return }
        if kind == 0xE0 { added(dev, dev.mapping?.learn(msg: "pb", ch: ch, num: 0, kind: "knob")); return }   // (pitch bend: a tempo fader)
        guard kind == 0xB0 else { return }
        let key = dev.id << 16 | ch << 8 | num
        learnBuf[key, default: []].append(Int(d2))
        learnWork[key]?.cancel()
        let w = DispatchWorkItem { [weak self, weak dev] in
            guard let self, let dev else { return }
            self.learnWork[key] = nil
            guard let vals = self.learnBuf.removeValue(forKey: key) else { return }
            let lsbKey = dev.id << 16 | ch << 8 | (num + 32)
            if num >= 32, self.learnBuf[key - (32)] != nil || self.learnWork[key - 32] != nil { return }   // (a 14-bit fader's second half: the first one's)
            if num < 32, let low = self.learnBuf.removeValue(forKey: lsbKey), !low.isEmpty {
                self.learnWork[lsbKey]?.cancel(); self.learnWork[lsbKey] = nil
                self.added(dev, dev.mapping?.learn(msg: "cc14", ch: ch, num: num, lsb: num + 32, kind: "knob")); return
            }
            let (k, v) = MappingEngine.classify(vals)
            self.added(dev, dev.mapping?.learn(msg: "cc", ch: ch, num: num, kind: k, value: v))
        }
        learnWork[key] = w
        DispatchQueue.main.asyncAfter(deadline: .now() + (learnBuf[key]!.count >= 40 ? 0 : 0.35), execute: w)
    }
    private func added(_ dev: MidiDevice, _ id: String?) {
        guard let id, let m = dev.mapping else { return }
        saveMapping(m)
        djLog("controllers: %@ learnt %@", dev.name, id)
        app.emitADJ("mapAdded", ["id": id]); emitMapping()
    }
    /// The generic devices' lights: each control by what it's bound to (on / off), what changed.
    private func showGenericLights(only: MidiDevice? = nil) {
        for dev in only.map({ [$0] }) ?? Array(generics.values) {
            guard dev.dst != 0, let m = dev.mapping else { continue }
            for (ch, num, value, cc) in m.lights(lightStates) {
                let key = (cc ? 1 << 16 : 0) | ch << 8 | num
                guard let v = value ?? (dev.lights[key] != nil ? 0 : nil), (0..<128).contains(v), dev.lights[key] != v else { continue }
                dev.lights[key] = v
                send((cc ? 0xB0 : 0x90) | UInt8(ch), UInt8(num), UInt8(v), to: dev.dst)
            }
        }
    }
    /// The controller's sound card, if the mix goes there: the Rane's while it's connected; the S3's if it's the chosen
    /// output (Settings, or the system default). `devs`: the device list this pass made.
    func outputDevice(in devs: [OutputDevice]) -> OutputDevice? {
        if raneName != nil, let d = devs.first(where: { $0.name == Self.raneName }) { return d }
        if let d = cuePairDevice(in: devs), app.mainUID(in: devs) == d.uid { return d }
        return nil
    }
    /// A connected controller's own sound card, with the headphones on its outputs 3-4: the S3's, or a MIDI
    /// controller's whose profile names it (audioDevice: the DDJ-REV1's). nil: none here.
    func cuePairDevice(in devs: [OutputDevice]) -> OutputDevice? {
        if s3?.connected == true, let d = devs.first(where: { $0.name == KontrolS3.productName }) { return d }
        for g in generics.values.sorted(by: { $0.id < $1.id }) {
            guard let a = g.mapping?.audioDevice else { continue }
            if let d = devs.first(where: { $0.name.localizedCaseInsensitiveContains(a) }) { return d }
        }
        return nil
    }
    /// Whether a connected controller has a sound card of its own to route to (the S3, or one whose profile names it).
    var hasCuePairController: Bool { s3?.connected == true || generics.values.contains { $0.mapping?.audioDevice != nil } }
    /// PHRASE EDITOR's deck (not the mixer's) on the same device as the mix: the controller's, else the chosen output
    /// (it stayed on the chosen one, the laptop's speakers, while the other modes played on the Rane)
    /// `devs`: a device list already made this pass (nil: list them now); so for applyRouting's.
    func routeEditor(_ devs: [OutputDevice]? = nil) {
        let dev = outputDevice(in: devs ?? listOutputDevices())
        let want = dev?.uid ?? app.mainOutputUID
        if app.deck.outputUID != want, app.deck.setOutput(uid: want) { djLog("editor deck output → %@", dev?.name ?? want ?? "system default") }
    }
    /// With the Rane connected and the deck mixer running: the decks to its outputs, each on its own; else as chosen
    /// in Settings (or the system's default output), mixed: on the S3's own outputs if that's it.
    func applyRouting(_ devs: [OutputDevice]? = nil) {
        let devs = devs ?? listOutputDevices()
        routeEditor(devs)
        guard app.mixerOn else { return }
        platters.withLock { $0.mixerOn = true }
        let mx = app.mixer
        if raneName != nil, let dev = devs.first(where: { $0.name == Self.raneName }) {
            if mx.outputUID != dev.uid { mx.setOutput(uid: dev.uid) }
            mx.setExternalMixer(channels: mx.outputChannels)
            djLog("controllers: decks to the %@ outputs, each its own pair (%d channels; channel map %@)", Self.raneName, mx.externalChannels, "\(mx.outputChannelMap)")
            startFXReturn()
        } else if let dev = cuePairDevice(in: devs), app.mainUID(in: devs) == dev.uid {
            // the S3 or the DDJ-REV1, chosen as the output (in Settings, or the system's default): the app mixes; the mix
            // on its outputs 1-2, the headphones on 3-4. Another output chosen: it only controls, the mix plays there
            if mx.externalChannels > 0 { mx.setFXReturn(returnFirst: nil); mx.setPaddle(0, false); mx.setPaddle(1, false); mx.setExternalMixer(channels: 0) }
            if mx.outputUID != dev.uid { mx.setOutput(uid: dev.uid) }
            if !mx.cuePairOn {
                app.stopCue(); mx.setCuePair(true)
                djLog("controllers: the mix on the %@ outputs 1-2, the headphones on 3-4 (%@)", dev.name, mx.cuePairOn ? "on" : "it has fewer than 4 outputs: the mix only")
            }
            app.emitDevices(devs)
        } else if mx.externalChannels > 0 || mx.cuePairOn {
            mx.setFXReturn(returnFirst: nil); mx.setPaddle(0, false); mx.setPaddle(1, false)
            mx.setExternalMixer(channels: 0); mx.setCuePair(false)
            mx.setOutput(uid: app.mainOutputUID)
            if app.cueWanted { app.startCue(devs) }
            app.emitDevices(devs)
            djLog("controllers: decks mixed again, on the chosen output")
        }
    }

    // ---- incoming
    // What the Rane's buttons, pads and knobs do is the mapping's (controllers/rane_one_mk2.json, with your changes:
    // MappingEngine; `mapcheck` checks it does exactly what the switch here did). What stays here is the hardware's
    // own: Shift, the crossfader and line faders (the scratch mix), the motor, the FX paddles (the audio to the FX
    // return), and what the Rane does by itself at a press (PLAY / CUE start and stop its motor; CUE or a pad pressed
    // on a held record at rest lets it go, PLAY never does; a pad's own light), by its note numbers, whatever the
    // control is mapped to.
    private func receive(_ ts: UInt64, _ st: UInt8, _ d1: UInt8, _ d2: UInt8) {
        let kind = st & 0xF0, ch = Int(st & 0x0F)
        let on = kind == 0x90 && d2 > 0, off = kind == 0x80 || (kind == 0x90 && d2 == 0)
        if watching, mapping?.control(st, d1, d2)?.fixed != nil { watched(st, d1, d2) }   // (the editor's monitor: fixed controls too)
        if ch == 15 && d1 == 50 && (on || off) { shift = on; return }
        if ch == 15 && kind == 0xB0 && d1 == 8 { mixer.setCrossfader(Float(d2) / 127); seenFader("crossfader", d2); return }   // (the scratch mix)
        func page(_ a: String, _ deck: Int, _ v: Double = 1) { app.emitADJ("midi", ["a": a, "deck": deck, "v": v, "shift": shift]) }
        if ch < 2 {   // the deck's own channel
            let k = ch
            if kind == 0xB0 && d1 == 28 {   // (the hardware's own; the page is told, for which deck is master)
                seenFader("line fader \(k + 1)", d2); lines[k] = Double(d2) / 127
                app.emitADJ("lineFader", ["deck": k, "v": Double(d2) / 127]); return
            }
            if on && [1, 5, 6, 49].contains(d1) { transportPressed(k) }
            if on && d1 <= 1 { pressAt[k] = Controllers.seconds(ts) }
            if d1 == 0 && (on || off) {
                // a press while the platter winds down after STOP comes as a release alone (no press before it): the
                // Rane starts its motor again, so it's a press (missed, the deck stayed stopped and the motor was stopped
                // again a moment later: "it spins for a second, then stops"; the mapping counts it as a press too)
                let press = on || !playDown[k]
                djLog("controllers: deck %d PLAY %@ (%02X %d)", k + 1, on ? "pressed" : press ? "let go alone: taken as a press" : "let go", Int(st), Int(d2))
                playDown[k] = on
                if press {
                    platters.withLock { $0.pressSettle(k) }
                    // (the Rane has started or stopped its motor itself: the app's state again, once the press has acted)
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { [weak self] in self?.shownPlaying[k] = nil }
                }
            }
        }
        if (ch == 4 || ch == 5) && (on || off) {   // the deck's pads and loop section
            let k = ch - 4
            if on && (20...35).contains(d1) { transportPressed(k) }
            if (20...35).contains(d1) { padTouched(ch, 20 + (Int(d1) - 20) % 8) }
            if (100...107).contains(d1) { padTouched(ch, Int(d1)) }
            if d1 == 36 {
                if on {
                    let m = platters.withLock { $0.plat[k].motorOn.toggle(); return $0.plat[k].motorOn }
                    djLog("controllers: deck %d motor %@", k + 1, m ? "on" : "off")
                }
                return
            }
        }
        // the FX section (as djay maps it; what the unit sends, from the log): channels 9 / 10 the left / right FX
        // buttons (notes 0-2 / 3-5; left: deck 1's 3 effects, right: deck 2's) and each deck's paddle (note 16, on and
        // off: its "on" shares a packet with FX DEPTH's value; the Rane switches the channel to its FX return itself);
        // channel 16 PARAMETER (CC 3, endless: 1 a click on, 127 back), FX DEPTH (CC 4), the beats joystick (CC 7: the
        // Rane counts 0-4 up and down). HW / SW sends nothing (the Rane's own). Each message is logged
        if ch == 8 || ch == 9 || (ch == 15 && ((kind == 0xB0 && [3, 4, 7].contains(d1)) || ((on || off) && [4, 41].contains(d1)))) {
            djLog("controllers: FX %02X %d %d", Int(st), Int(d1), Int(d2))
            if (ch == 8 || ch == 9) && d1 == 16 && (on || off) {
                app.mixer.setPaddle(ch - 8, on)   // (at once: the deck to the FX return; the page arms its effects)
                page("fxPaddle", ch - 8, on ? 1 : 0)
                // (what the Rane sent on its FX sends since the last paddle move: does it send with the paddle off?)
                let rp = app.mixer.takeReturnPeaks()
                djLog("controllers: deck %d FX paddle %@ · the returns' peaks since the last move: %.3f / %.3f", ch - 7, on ? "on" : "off", rp.ret1, rp.ret2)
                return
            }
        }
        guard let mapping else { return }
        if watching, kind == 0x90 || kind == 0x80 || kind == 0xB0 { watched(st, d1, d2) }
        if learning, mapping.control(st, d1, d2).map({ $0.fixed == nil }) == true { return }   // (Learn: a control only picks its row)
        switch mapping.handle(st, d1, d2, shift: shift) {
        case .events(let es): for e in es { page(e.a, e.deck, e.v) }
        case .unknown where on || off:
            if ch < 2 { djLog("controllers: deck %d note %d (not mapped)", ch + 1, Int(d1)) }
            else if ch == 4 || ch == 5 { djLog("controllers: deck %d pad-section note %d (not mapped)", ch - 3, Int(d1)) }
        default: break
        }
    }

    // ---- the mapping (MappingEngine): the Rane's profile, from the app's files, and your changes over it
    private(set) var mapping: MappingEngine?
    static var mappingsFolder: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("PhraseDJ/MIDI Mappings")
    }
    static func profileURL(_ file: String) -> URL {
        (AppDelegate.bundleResources?.appendingPathComponent("server") ?? AppDelegate.serverHome).appendingPathComponent("controllers/\(file)")
    }
    private(set) var s3Mapping: MappingEngine?   // (the Traktor Kontrol S3's: controllers/kontrol_s3.json; KontrolS3 uses it)
    /// (Re)load the controllers' mappings (the Rane's, the S3's): at launch, and when your changes to them change.
    func loadMapping() {
        mapping = Self.load("rane_one_mk2.json", Self.raneName)
        s3Mapping = Self.load("kontrol_s3.json", KontrolS3.productName)
    }
    private static func load(_ file: String, _ device: String) -> MappingEngine? {
        let url = profileURL(file)
        do {
            let m = try MappingEngine(profile: try Data(contentsOf: url))
            let mine = mappingsFolder.appendingPathComponent("\(m.name).json")
            if let d = try? Data(contentsOf: mine) {
                do { try m.setOverrides(d) } catch { djLog("controllers: your mapping %@ can't be read (%@): the defaults", mine.path, "\(error)") }
            }
            djLog("controllers: %@ mapping: %d controls, %d of yours", m.name, m.controls.count, m.overrideCount)
            return m
        } catch {
            djLog("controllers: no mapping for the %@ (%@: %@): its buttons do nothing", device, url.path, "\(error)")
            return nil
        }
    }

    // ---- the editor (Settings ▸ Controllers ▸ Mapping): its commands (TwoDeck.swift dd.map*), and what it's sent
    private(set) var watching = false, learning = false
    // the controller the editor shows: "rane" or "s3". Until you pick one, the one connected (the Rane if both); a
    // control touched on the other one while it's open switches to it
    private var editDevice = "rane", editPinned = false
    private func generic(_ key: String) -> MidiDevice? { generics.values.first { $0.key == key } }
    private var edited: MappingEngine? { editDevice == "s3" ? s3Mapping : editDevice == "rane" ? mapping : generic(editDevice)?.mapping }
    private func isConnected(_ dev: String) -> Bool { dev == "s3" ? s3?.connected == true : dev == "rane" ? raneName != nil : generic(dev) != nil }
    private var deviceKeys: [String] { ["rane", "s3"] + generics.values.sorted { $0.id < $1.id }.map(\.key) }
    /// A controller came or went (or the editor opened): the editor follows what's connected, unless you picked one.
    func pickEditDevice() {
        guard !editPinned || generic(editDevice) == nil && editDevice.hasPrefix("midi:"), !isConnected(editDevice) else { return }
        if let other = deviceKeys.first(where: { $0 != editDevice && isConnected($0) }) { editDevice = other; editPinned = false }
    }
    /// A control touched while the editor is open: on the other controller, the editor switches to it.
    private func editorFollows(_ dev: String) {
        guard watching, editDevice != dev else { return }
        editDevice = dev; editPinned = false; emitMapping()
    }
    private var watchedAt = 0.0, watchedPending: [String: Any]?
    /// A message while the editor is open: its control (or none), at most every 30 ms (a knob turning: the latest).
    func watched(_ st: UInt8, _ d1: UInt8, _ d2: UInt8, device: String = "rane", shift: Bool? = nil) {
        editorFollows(device)
        let c = (device == "s3" ? s3Mapping : device == "rane" ? mapping : generic(device)?.mapping)?.control(st, d1, d2)
        let kind = st & 0xF0
        djLog("controllers: monitor %@ %d ch %d value %d → %@", kind == 0xB0 ? "CC" : kind == 0xE0 ? "pitch bend" : kind == 0x80 ? "note off" : "note", Int(d1), Int(st & 0x0F) + 1, Int(d2), c?.id ?? "(none)")
        let d: [String: Any] = ["id": c?.id ?? "", "label": c?.label ?? "", "section": c?.section ?? "", "fixed": c?.fixed ?? "",
                                "msg": kind == 0xB0 ? "CC" : kind == 0xE0 ? "PB" : "note", "ch": Int(st & 0x0F) + 1, "num": Int(d1), "v": kind == 0xE0 ? Int(d2) << 7 | Int(d1) : Int(d2),
                                "press": kind == 0x90 && d2 > 0, "learn": learning, "shift": shift ?? self.shift, "device": device]
        let now = CACurrentMediaTime()
        if kind != 0xB0 || now - watchedAt > 0.03 { watchedAt = now; watchedPending = nil; app.emitADJ("ctlMsg", d); return }
        if watchedPending == nil {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.03) { [weak self] in
                guard let self, let p = self.watchedPending else { return }
                self.watchedPending = nil; self.watchedAt = CACurrentMediaTime(); self.app.emitADJ("ctlMsg", p)
            }
        }
        watchedPending = d
    }
    var mappingFile: URL? { edited.map { Self.mappingsFolder.appendingPathComponent("\(Self.fileName($0.name)).json") } }
    /// The editor's command: dd.mapGet, dd.mapSet {id, bind (null: the default)}, dd.mapResetAll, dd.mapWatch {on},
    /// dd.mapLearn {on}, dd.mapReveal. Each answers with the "mapping" event.
    func mappingCommand(_ cmd: String, _ m: [String: Any]) {
        switch cmd {
        case "dd.mapWatch": watching = m["on"] as? Bool ?? false; if !watching { learning = false; padPreview(nil) } else { pickEditDevice() }
        case "dd.mapDevice":   // {device: rane / s3}: the controller the editor shows
            if let dv = m["device"] as? String, deviceKeys.contains(dv) { editDevice = dv; editPinned = true }
        case "dd.mapImport":   // {overrides}: a djay mapping translated (djay_midi_import.py), in place of the device's own
            guard let mapping = edited, mapping.generic, let o = m["overrides"] as? [String: Any],
                  let data = try? JSONSerialization.data(withJSONObject: o) else { break }
            do { try mapping.setOverrides(data); saveMapping(mapping); generic(editDevice)?.lights = [:]; lightsChanged()
                 djLog("controllers: %@ mapping imported from djay: %d controls", mapping.name, mapping.controls.count) }
            catch { djLog("controllers: %@ import refused: %@", mapping.name, "\(error)") }
        case "dd.mapLabel":   // {id, label}: a control you added, named
            guard let mapping = edited, let id = m["id"] as? String, mapping.isAdded(id) else { break }
            mapping.setAdded(id, label: m["label"] as? String); saveMapping(mapping)
        case "dd.mapLight":   // {id, light?, on?, off?}: a generic device's control's light: whether it has one, its values
            guard let mapping = edited, mapping.generic, let id = m["id"] as? String else { break }
            mapping.setAdded(id, light: m["light"] as? Bool, lightOn: (m["on"] as? NSNumber)?.intValue, lightOff: (m["off"] as? NSNumber)?.intValue)
            saveMapping(mapping); generic(editDevice)?.lights = [:]; lightsChanged()
        case "dd.mapLightTest":   // {id}: its light on for a second (its "on" value), then as it was
            guard let dev = generic(editDevice), dev.dst != 0, let c = dev.mapping?.control(id: m["id"] as? String ?? "") else { break }
            let st: UInt8 = (c.msg == "cc" ? 0xB0 : 0x90) | UInt8(c.ch)
            let number = UInt8(c.num), off = UInt8(c.lightOff ?? 0)
            send(st, number, UInt8(c.lightOn ?? 127), to: dev.dst)
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self, weak dev] in
                guard let self, let dev else { return }
                self.send(st, number, off, to: dev.dst); dev.lights = [:]; self.showGenericLights(only: dev)
            }
            return
        case "dd.mapPadColors":   // {colors: [8] (null: the profile's)}: hot cues 1-8's pad colours
            guard let mapping else { break }
            mapping.setPadColors((m["colors"] as? [NSNumber])?.map(\.intValue)); saveMapping(mapping); showRaneLights()
            djLog("controllers: %@ hot cue colours %@", mapping.name, mapping.padColors.map { "\($0)" } ?? "the defaults")
        case "dd.mapPadPreview":   // {vals: [16]: deck 1's pads 1-8 then deck 2's, a colour each (0 off); null: back to the page's}
            padPreview((m["vals"] as? [NSNumber])?.map(\.intValue)); return
        case "dd.mapLearn": learning = m["on"] as? Bool ?? false; if learning { watching = true }
        case "dd.mapSet":
            guard let mapping = edited, let id = m["id"] as? String else { break }
            mapping.setOverride(id, m["bind"] as? [String: Any])
            saveMapping(mapping); lightsChanged()
            djLog("controllers: %@ %@ → %@", mapping.name, id, (m["bind"] as? [String: Any]).map { "\($0)" } ?? "its default")
        case "dd.mapAdd":   // {msg: note / cc, ch 1-16, num}: a message the profile doesn't know, as a control of its own
            guard let mapping = edited, let msg = m["msg"] as? String, let ch = (m["ch"] as? NSNumber)?.intValue, let num = (m["num"] as? NSNumber)?.intValue else { break }
            if let id = mapping.addCustom(msg: msg, ch: ch, num: num, button: m["button"] as? Bool ?? false) { saveMapping(mapping); djLog("controllers: %@ added %@", mapping.name, id); app.emitADJ("mapAdded", ["id": id]) }
        case "dd.mapKind":   // {id, kind: button / knob / encoder}: what a control you added is
            guard let mapping = edited, let id = m["id"] as? String, let kind = m["kind"] as? String else { break }
            mapping.setAddedKind(id, kind); saveMapping(mapping); lightsChanged()
        case "dd.mapRemove":
            guard let mapping = edited, let id = m["id"] as? String else { break }
            mapping.removeCustom(id); saveMapping(mapping); lightsChanged()
        case "dd.mapResetAll":
            guard let mapping = edited else { break }
            try? mapping.setOverrides(nil); saveMapping(mapping); lightsChanged()
            djLog("controllers: %@ mapping back to its defaults", mapping.name)
        case "dd.mapReveal":
            if let f = mappingFile {
                try? FileManager.default.createDirectory(at: Self.mappingsFolder, withIntermediateDirectories: true)
                NSWorkspace.shared.activateFileViewerSelecting([FileManager.default.fileExists(atPath: f.path) ? f : Self.mappingsFolder])
            }
        default: break
        }
        emitMapping()
    }
    private func saveMapping(_ mapping: MappingEngine) {
        let f = Self.mappingsFolder.appendingPathComponent("\(Self.fileName(mapping.name)).json")
        do {
            if let d = mapping.overridesData() {
                try FileManager.default.createDirectory(at: Self.mappingsFolder, withIntermediateDirectories: true)
                try d.write(to: f, options: .atomic)
            } else if FileManager.default.fileExists(atPath: f.path) { try FileManager.default.removeItem(at: f) }
        } catch { djLog("controllers: couldn't save %@: %@", f.path, "\(error)") }
    }
    /// A binding changed: every controller's lights again (each lights its controls by what they're bound to).
    private func lightsChanged() { showRaneLights(); s3?.refreshLights(); showGenericLights(); emitController() }   // (and the mixer's name: mapped to it now, or not)
    func emitMapping() {
        var d: [String: Any] = ["connected": isConnected(editDevice), "learn": learning, "watch": watching, "device": editDevice,
                                "devices": [["id": "rane", "name": Self.raneName, "connected": isConnected("rane")],
                                            ["id": "s3", "name": KontrolS3.productName, "connected": isConnected("s3")]]
                                    + generics.values.sorted { $0.id < $1.id }.map { ["id": $0.key, "name": $0.name, "connected": true, "generic": true, "lights": $0.dst != 0] }]
        if let mapping = edited {
            d["name"] = mapping.name; d["controls"] = mapping.describe(); d["file"] = mappingFile?.path ?? ""; d["generic"] = mapping.generic
            d["changed"] = mapping.overrideCount
            if !mapping.hotCueColors.isEmpty { d["padColors"] = mapping.padColors ?? mapping.hotCueColors; d["padColorsDefault"] = mapping.hotCueColors }
        } else { let n = editDevice == "s3" ? KontrolS3.productName : editDevice == "rane" ? Self.raneName : String(editDevice.dropFirst(5)); d["name"] = n; d["controls"] = []; d["error"] = "The \(n)'s mapping file couldn't be read" }
        if let a = try? Data(contentsOf: Self.profileURL("actions.json")), let j = try? JSONSerialization.jsonObject(with: a) { d["actions"] = j }
        app.emitADJ("mapping", d)
    }

    /// When PLAY / CUE was pressed (for sincePress)
    private nonisolated static let tick: Double = { var tb = mach_timebase_info_data_t(); mach_timebase_info(&tb); return Double(tb.numer) / Double(tb.denom) / 1e9 }()
    nonisolated static func seconds(_ ts: UInt64) -> Double { ts > 0 ? Double(ts) * tick : CACurrentMediaTime() }
    /// How long ago PLAY / CUE was pressed on the deck, if it just was (once; for the log).
    func sincePress(_ k: Int) -> Double? {
        guard pressAt.indices.contains(k), pressAt[k] > 0 else { return nil }
        defer { pressAt[k] = 0 }
        let s = CACurrentMediaTime() - pressAt[k]
        return s < 2 ? s : nil
    }

    func holdForStart(_ d: Int) -> Int? {
        guard raneName != nil, d < mixer.decks.count else { return nil }
        let dk = mixer.decks[d]
        guard dk.isLoaded, !dk.isPlayingOrCoasting, dk.direct == nil, !dk.scratching.load(ordering: .acquiring) else { return nil }
        return platters.withLock { [held] in $0.holdForStart(d, held: held) }
    }
}

/// Accessed under Controllers.platters from the MIDI thread, the watchdog and the main thread.
private struct Platters: Sendable {
    let mixer: Mixer
    var plat = [Platter(), Platter()]
    /// Each side plays its own engine deck, or AUTO-MODE's scratch deck while assigned to it.
    var target = [0, 1]
    var mixerOn = false

    // The Rane's motor turns the record while its deck plays and stops with it: its own PLAY button starts and stops
    // it (whatever the deck in the app is doing: a hot cue held plays the song with the record still). So the record
    // is expected to turn at the motor's speed when the motor runs, else to rest; anything else is a hand on it. While
    // the motor speeds up or slows down after PLAY / STOP / CUE (`settle`) the record is left alone: before, the deck
    // followed it as it slowed (fighting the vinyl stop: the waveform stuttered) and as it got going.
    struct Platter {
        var raw: Int? = nil, counts = 0
        var hist: [(t: Double, c: Int)] = []          // the last ~40 ms
        var lastMsg = 0.0                             // when it last moved (at rest it sends nothing)
        var motorRef = 0.0                            // counts a second the motor turns the record at (learnt)
        var motorOn = true                            // the motor is switched on (as the Rane starts; Shift + motor toggles it)
        var motorTold: Bool? = nil                    // the motor last told to run (true) or stop (false): the app's or the Rane's PLAY
        var running = false                           // … and turning the record now
        var settleUntil = 0.0, settleToSpeed = false  // the motor getting going (or stopping) after a press: until then, or then
        var settleEdge = 0.0                          // (meanwhile: the fastest it's been getting going, the slowest stopping)
        var steadyFrom = 0.0, steadyAt = 0.0          // (turning steadily since; at what speed)
        var hand = false, loads = 0                   // the deck follows the record (since that song was loaded)
        var anchorCounts = 0, anchorFrame = 0.0, perCount = 0.0
        var vel = 0.0                                 // its speed at its last move (counts a second)
        var traceUntil = 0.0, traceAt = 0.0, trace = ""   // (the log: its speed every 0.1 s for a while after a press / a motor command)
        // A record slowing down by itself (after a stop, or thrown with the motor off) while a hot cue / CUE is held on
        // its deck: not a hand. The cue plays at the deck's own speed, as it does with the record at rest; before, the
        // deck followed the slowing record from the cue. A hand still wins: pushed on, pulled back, or let go of the cue.
        var cueHeld = false                           // a hot cue / CUE held on its deck (setHeld)
        var freeLow = 0.0, freeFrom = 0.0             // turning forwards, never faster again, since; the slowest since
        var freeIgnored = false                       // slowing by itself, a cue held: no hand (until it rests or a hand shows)
        // PLAY from a stop (holdForStart): the deck holds the record and plays as it turns, as vinyl does: up to speed
        // as the motor takes it there (then let go: the deck plays on at its own speed), or held while a hand holds it
        var startHold = false
        var holdAt = 0.0, holdRate = 1.0, peak = 0.0  // (when it took hold, the deck's speed then, the fastest since)
        var movedAt = 0.0                             // (when the record first moved after that: the motor's own delay, or a hand's hold)
        var stillNoted = false                        // (the log: held a second with the record not moving)
        var motorLearnt = false                       // motorRef seen (not guessed)
        // The pitch fader sets the motor's speed (0 at the top: slower), whatever it's mapped to: a record changing speed
        // just after it moved is the motor. Was: taken for a hand, so a quick move (the fader mapped to the key) had
        // the deck follow the record for half a second: its speed bent, and its key gone (a scratch plays without it)
        var fader14 = 64 << 7, faderSeen = 64 << 7    // where it is (14 bits), and where it was when it last counted as moved
        var faderAt = 0.0                             // when it last moved (0: the motor has settled since)
        var motorRange = 0.0                          // (learnt) how far its ends take the motor: 0.08, 0.16 or 0.5 (0: not known)
        var faderPlace: Double { Double(fader14) / 8191.5 - 1 }   // −1 … 1
        /// The motor's speed with the fader where it is, once its range is known.
        var faderSpeed: Double? { motorRange > 0 ? 2000 * (1 + motorRange * faderPlace) : nil }
        var startLag = 0.11                           // (learnt) how far behind an instant start the platter's start leaves the song, s
        var expected: Double { motorOn && running ? motorRef : 0 }
    }
    /// The pitch fader moved (its high 7 bits, or `fine`, its low ones).
    mutating func fader(_ k: Int, _ v: UInt8, fine: Bool, _ t: Double) {
        guard plat.indices.contains(k) else { return }
        plat[k].fader14 = fine ? plat[k].fader14 & ~0x7F | Int(v) : Int(v) << 7 | plat[k].fader14 & 0x7F
        // (not quite still: not a move; nor the high bits alone, until the low ones that follow say where it is)
        guard abs(plat[k].fader14 - plat[k].faderSeen) > (fine ? 24 : 150) else { return }
        plat[k].faderSeen = plat[k].fader14; plat[k].faderAt = t
        Self.speedFromFader(&plat[k])
    }
    /// PITCH RANGE pressed: the Rane may change how far its fader takes the motor.
    mutating func rangePressed(_ k: Int, _ t: Double) {
        guard plat.indices.contains(k) else { return }
        plat[k].motorRange = 0; plat[k].faderAt = t
    }
    /// The motor not turning: the speed it will turn at is the fader's (its own was learnt before the fader moved).
    private static func speedFromFader(_ p: inout Platter) {
        if !p.running, !p.hand, let v = p.faderSpeed { p.motorRef = v; p.motorLearnt = true }
    }
    /// The motor's speed seen, turning steadily: with the fader well off its middle, that tells its range.
    private static func learnRange(_ p: inout Platter) {
        guard p.faderAt == 0, abs(p.faderPlace) > 0.3 else { return }
        let r = (p.motorRef / 2000 - 1) / p.faderPlace
        if let x = [0.08, 0.16, 0.5].min(by: { abs($0 - r) < abs($1 - r) }), abs(x - r) < 0.2 * x + 0.02 { p.motorRange = x } else { p.motorRange = 0 }
    }
    mutating func platter(_ k: Int, _ v: Int, _ t: Double) {
        var p = plat[k]
        defer { plat[k] = p }
        if let r = p.raw { var d = v - r; if d > 64 { d -= 128 } else if d < -64 { d += 128 }; p.counts += d }
        p.raw = v; p.lastMsg = t
        p.hist.append((t, p.counts)); while let f = p.hist.first, t - f.t > 0.04 { p.hist.removeFirst() }
        guard let f = p.hist.first, t - f.t >= 0.012 else { return }
        let vel = Double(p.counts - f.c) / (t - f.t)   // counts a second, now
        p.vel = vel
        // steady: the same speed (within 4%) for a while; a steady speed well above zero is the motor's (learnt, so
        // a pitch fader move updates it). Also while the deck follows the record: a motor first seen then had the deck
        // following the turning record, as if playing by itself
        if abs(vel - p.steadyAt) > max(40, 0.04 * abs(p.steadyAt)) { p.steadyAt = vel; p.steadyFrom = t }
        let steady = t - p.steadyFrom
        // the fader just moved: the motor is on its way to another speed, its own anywhere in its widest range (±50%).
        // Slower or faster than that is a hand all the same (a stop, a pull back, a push)
        if p.faderAt > 0 {
            let motor = vel > 850 && vel < 3250, since = t - p.faderAt
            // (there: at the fader's speed, its range known; else when it should be: it takes a moment to answer)
            let there = since > 0.2 && steady > 0.15 && p.faderSpeed.map { abs(p.steadyAt - $0) < 0.06 * $0 } == true
            if there || since > 0.7 {
                p.faderAt = 0
                if p.running && !p.hand && motor { p.motorRef = steady > 0.15 ? p.steadyAt : vel; p.motorLearnt = true; if steady > 0.15 { Self.learnRange(&p) } }
            } else if p.running && !p.hand && p.motorOn && motor {
                if let v = p.faderSpeed { p.motorRef = v } else if steady > 0.15 { p.motorRef = p.steadyAt }   // (for a hand meanwhile)
                return
            }
        }
        // (slowing by itself: forwards and never speeding up again, within the counts' jitter)
        let rose = vel > p.freeLow + max(150, 0.1 * p.freeLow)
        if vel > 150 && !rose { p.freeLow = min(p.freeLow, vel) } else { p.freeLow = max(0, vel); p.freeFrom = t }
        if p.freeIgnored && (vel < -150 || (rose && vel > 150)) {
            p.freeIgnored = false; djLog("controllers: deck %d record %@ while a cue is held: a hand", k + 1, vel < 0 ? "pulled back" : "pushed on")
        }
        // (not while the motor's been told to stop: a record pushed on steadily there is a hand. Was: taken as the
        // motor, its speed learnt as the motor's, the deck let go and caught again and again at that speed: the
        // song and the waveform jumped forward; pulled back it never could be, so backwards was fine)
        if steady > 0.3 && p.steadyAt > 500 && (!p.hand || p.expected == 0) && p.motorTold != false {
            if !p.motorOn || p.motorRef == 0 { djLog("controllers: deck %d motor turning: %.0f counts a second", k + 1, p.steadyAt) }
            p.motorOn = true; p.motorRef = p.steadyAt; p.motorLearnt = true
            if !p.running { djLog("controllers: deck %d platter turning (%.0f counts a second)", k + 1, p.steadyAt) }
            p.running = true; Self.learnRange(&p)
            if p.hand { letGo(k, &p, "turning steadily at %.0f counts a second: the motor's", p.steadyAt) }
        }
        // the motor getting up to speed after PLAY (or slowing after STOP): not a hand. Unless it can't be the motor:
        // the motor only ever ramps one way, smoothly, between rest and its speed; backwards, past its speed, or
        // turning back from the ramp (slowing while it gets going, speeding up while it stops) is a hand, and the deck
        // follows it at once. (Was: anything in the 1.5 s after PLAY / STOP was the motor: a scratch right after a
        // stop or a start went unheard until then, or until the record was moved again)
        // (a hand already on the record: no settling; its moves are followed, whatever the motor does under it)
        if t < p.settleUntil && !p.hand {
            if p.settleToSpeed && steady > 0.12 && p.steadyAt > 500 && (p.motorRef == 0 || abs(p.steadyAt - p.motorRef) < 0.12 * p.motorRef) {
                if !p.running { djLog("controllers: deck %d platter up to speed (%.0f counts a second)", k + 1, p.steadyAt) }
                p.settleUntil = 0; p.running = true; p.motorRef = p.steadyAt; p.motorLearnt = true
            } else {
                let ref = p.motorRef > 500 ? p.motorRef : 2000, tol = max(250, 0.15 * ref)
                var hand = vel < -150 || vel > ref + tol
                if p.settleToSpeed { hand = hand || vel < p.settleEdge - tol; p.settleEdge = max(p.settleEdge, vel) }
                else { hand = hand || vel > p.settleEdge + tol; p.settleEdge = min(p.settleEdge, vel) }
                guard hand else { return }
                djLog("controllers: deck %d a hand on the record while the motor %@ (%.0f counts a second)", k + 1, p.settleToSpeed ? "gets going" : "stops", vel)
                p.settleUntil = 0
                // (getting going: the motor runs, so the deck plays under the hand, and is let go only when the record
                // turns at the motor's speed again. Was: taken as a deck at rest until the platter had been seen up to
                // speed, so a record held still was let go 0.15 s later (the watchdog's) and the song played on under the hand)
                if p.settleToSpeed && p.motorOn { p.running = true; if p.motorRef < 500 { p.motorRef = 2000 } }
            }
        }
        freeCheck(k, &p, t)
        if p.freeIgnored { return }
        let di = target[k]
        guard mixerOn, di < mixer.decks.count else { return }
        let dk = mixer.decks[di]
        if p.hand && (!dk.isLoaded || dk.loads.load(ordering: .acquiring) != p.loads) {
            p.hand = false; p.startHold = false   // (a song loaded meanwhile: the deck has let go; the hand starts over with the new one)
        }
        let want = p.expected
        if !p.hand {
            let off = want > 0 ? abs(vel - want) > max(0.12 * want, 150) : abs(vel) > 120
            guard off, dk.isLoaded else { return }
            takeHold(k, &p, dk, vel, want)
        }
        dk.scratch(to: p.anchorFrame + Double(p.counts - p.anchorCounts) * p.perCount, at: t)
        // held for PLAY from a stop (holdForStart): the motor taking the record up to speed only ever speeds it up;
        // once it's there (95% of the motor's speed), let go at once, the deck playing on at its own speed from where
        // the record took it. Pulled back, or slowing from the fastest it's been: a hand, followed and let go as any
        if p.startHold {
            p.peak = max(p.peak, vel)
            if p.movedAt == 0 && p.counts != p.anchorCounts { p.movedAt = t }
            if vel < -150 || vel < p.peak - max(250, 0.15 * p.motorRef) {
                p.startHold = false
                djLog("controllers: deck %d a hand on the record as it got going (%.0f counts a second): it follows the hand", k + 1, vel)
            } else if vel >= 0.95 * p.motorRef {
                // how far behind an instant start that left the song (the record's turn against the deck's speed since
                // PLAY, and the scratch's own delay behind the record): a synced deck's next start is lined up that far on
                let gone = t - p.holdAt, turned = Double(p.counts - p.anchorCounts) * p.perCount / (p.holdRate * sampleRate)
                let lag = gone - turned + Deck.platterDelay + 2 * Deck.platterSoft
                // (learnt only from a start the motor took at once: not one a hand held back first)
                if p.movedAt > 0 && p.movedAt - p.holdAt < 0.1 && gone < 0.5 && lag > 0 && lag < 0.3 { p.startLag += (lag - p.startLag) * 0.4 }
                // (the fader off its middle and its range not known: the motor may still be speeding up)
                if p.motorRange == 0 && p.faderPlace > 0.05 { p.faderAt = t }
                letGo(k, &p, String(format: "up to the motor's speed after PLAY, in %.2f s (%%.0f counts a second; %.0f ms behind an instant start)", gone, lag * 1000), vel)
                return
            }
        }
        // let go: turning steadily at the motor's speed again (motor not running: at rest; also the watchdog's, as
        // then nothing more comes)
        if want > 0 ? (steady > 0.12 && p.steadyAt > 500) : (abs(vel) < 30 && steady > 0.15) {
            letGo(k, &p, want > 0 ? "back at the motor's speed (%.0f counts a second)" : "at rest (%.0f counts a second)", want > 0 ? p.steadyAt : vel)
        }
    }
    /// A hand on the record (at `vel`; the motor's speed is `want`): the deck follows it.
    private func takeHold(_ k: Int, _ p: inout Platter, _ dk: Deck, _ vel: Double, _ want: Double) {
        // the hand on the record: the deck follows it from where it is (a count is 1/2000 s of audio, or with the
        // motor turning, its share of a second at the deck's own speed)
        p.hand = true; p.loads = dk.loads.load(ordering: .acquiring); p.anchorCounts = p.counts
        p.anchorFrame = Double(dk.heardFrame)   // (what's heard: the record moves from exactly there)
        p.perCount = sampleRate * (want > 500 ? mixer.rate(of: target[k]) / want : 1 / 2000)
        dk.scratch(true, from: p.anchorFrame, platter: true)
        djLog("controllers: deck %d hand on the record (%.0f counts a second; the motor's %.0f)", k + 1, vel, want)
    }
    /// A cue held while the record slows down by itself (the motor not turning it): the deck lets go of it and plays
    /// the cue at its own speed.
    private func freeCheck(_ k: Int, _ p: inout Platter, _ t: Double) {
        guard p.cueHeld, !p.freeIgnored, p.expected == 0, t - p.lastMsg < 0.05, p.vel > 150, p.lastMsg - p.freeFrom > 0.06 else { return }
        p.freeIgnored = true
        djLog("controllers: deck %d record slowing by itself (%.0f counts a second) with a cue held: it plays at the deck's speed", k + 1, p.vel)
        if p.hand { letGo(k, &p, "slowing by itself, a cue held (%.0f counts a second)", p.vel) }
    }
    /// The deck lets go of the record (`why`: for the log, a format with one number).
    private func letGo(_ k: Int, _ p: inout Platter, _ why: String = "", _ n: Double = 0) {
        if p.hand && !why.isEmpty { djLog("controllers: deck %d hand off the record: %@", k + 1, String(format: why, n)) }
        // (the motor's speed learnt: turning steadily for a while, not on its way up to it)
        if p.expected > 0 && p.steadyAt > 500 && p.lastMsg - p.steadyFrom > 0.12 { p.motorRef = p.steadyAt; p.motorLearnt = true }
        p.hand = false; p.startHold = false
        if target[k] < mixer.decks.count { mixer.decks[target[k]].scratch(false) }
    }
    /// Every 20 ms: a record at rest sends nothing, so what stopped is seen here: the motor (after STOP), or, the
    /// motor not running, a hand that stopped moving the record (let go: the deck carries on as it was).
    mutating func platterWatch() {
        let now = CACurrentMediaTime()
        for k in plat.indices {
            if plat[k].traceUntil > 0 && now - plat[k].traceAt >= 0.1 {   // (the speed trace: one line when it ends)
                plat[k].traceAt = now
                plat[k].trace += String(format: " %.0f%@", now - plat[k].lastMsg > 0.1 ? 0 : plat[k].vel, plat[k].hand ? "h" : "")
                if now >= plat[k].traceUntil { djLog("controllers: deck %d platter speed every 0.1 s:%@", k + 1, plat[k].trace); plat[k].traceUntil = 0; plat[k].trace = "" }
            }
            let rest = now - plat[k].lastMsg
            // (held for PLAY a second with the record not moving: a hand holding it, or the motor not turning it; the log
            // says so once, in case PLAY seems to do nothing)
            if plat[k].startHold && !plat[k].stillNoted && now - plat[k].holdAt > 1 && rest > 1 {
                plat[k].stillNoted = true
                djLog("controllers: deck %d held for PLAY: the record hasn't moved for a second (a hand on it, or the motor isn't turning it)", k + 1)
            }
            // (the fader just moved, and the record, turning, sends nothing at all: a hand stopped it. Its own slowing was
            // taken for the motor's: see platter())
            if plat[k].faderAt > 0, now - plat[k].faderAt < 1, rest > 0.05, plat[k].running, !plat[k].hand, now >= plat[k].settleUntil,
               mixerOn, target[k] < mixer.decks.count, mixer.decks[target[k]].isLoaded, plat[k].lastMsg > 0 {
                var p = plat[k]
                p.faderAt = 0; p.hist.removeAll(); p.steadyAt = 0; p.steadyFrom = now
                takeHold(k, &p, mixer.decks[target[k]], 0, p.expected)
                plat[k] = p
            }
            guard rest > 0.1 else { continue }
            if plat[k].freeIgnored { plat[k].freeIgnored = false; djLog("controllers: deck %d record at rest (a cue held)", k + 1) }
            if now < plat[k].settleUntil && !plat[k].settleToSpeed { plat[k].settleUntil = 0 }   // (stopped)
            if !plat[k].hand && rest > 0.3 && now >= plat[k].settleUntil && plat[k].running { plat[k].running = false; djLog("controllers: deck %d platter at rest", k + 1) }
            if plat[k].hand && plat[k].expected == 0 && rest > 0.15 {
                plat[k].hist.removeAll(); plat[k].steadyAt = 0; plat[k].steadyFrom = now
                release(k, "still for %.2f s, the motor not running", rest)
            }
        }
    }
    /// The motor told to start or stop: the record is left alone while it gets going or stops (1.5 s at most). A hand
    /// on it stays on: the deck plays or stops under it and keeps following the record; once the hand lets go, the
    /// record is expected to turn at the motor's speed (the deck then plays on from where it is) or to rest.
    mutating func motorChanged(_ k: Int, starts up: Bool) {
        guard plat.indices.contains(k) else { return }
        var p = plat[k]
        defer { plat[k] = p }
        let now = CACurrentMediaTime()
        Self.traceStart(&p, now)
        p.motorTold = up
        p.freeIgnored = false
        // (was: the deck let go here, and at the press (pressSettle): it played or stopped by itself until the hand
        // was seen again, then was caught where it had got to, so the song and the waveform jumped under the hand)
        if p.hand {
            p.settleUntil = 0
            if p.motorOn { p.running = up; if up && p.motorRef < 500 { p.motorRef = 2000 } }   // (as when a hand is seen while it gets going)
            if !up { p.startHold = false }   // (stopped again before it got going: followed until it rests, as a hand)
            djLog("controllers: deck %d motor told to %@ with %@: the deck stays with the record", k + 1, up ? "start" : "stop",
                  p.startHold ? "the deck holding the record for PLAY" : "a hand on the record")
            return
        }
        guard p.motorOn else { return }
        p.settleToSpeed = up; p.settleUntil = now + 1.5; p.settleEdge = up ? 0 : .infinity
        if !up { p.running = false }
    }
    /// (the log: the platter's speed for the next 2.5 s)
    private static func traceStart(_ p: inout Platter, _ now: Double) {
        if p.traceUntil == 0 { p.traceAt = now; p.trace = "" }
        p.traceUntil = now + 2.5
    }
    /// The Rane's PLAY: it starts or stops its motor at once, before the app has; the record is left alone meanwhile
    /// (the app's change, a moment later, settles it properly: motorChanged). A hand on the record stays on: the
    /// deck plays or stops under it, and the song stays where the hand holds the record.
    mutating func pressSettle(_ k: Int) {
        guard plat.indices.contains(k) else { return }
        let now = CACurrentMediaTime()
        Self.traceStart(&plat[k], now)
        plat[k].motorTold = nil   // (which way the Rane switched it: the app's state says, 0.3 s on)
        if plat[k].hand { plat[k].settleUntil = 0; djLog("controllers: deck %d PLAY pressed with a hand on the record: the deck stays with the record", k + 1); return }
        guard plat[k].motorOn else { return }
        plat[k].settleToSpeed = !plat[k].running; plat[k].settleUntil = now + 1.5; plat[k].settleEdge = plat[k].settleToSpeed ? 0 : .infinity
    }
    /// PLAY from a stop on engine deck `d` (TWO / FOUR DECK's dd.play, the Rane's PLAY or the mouse; not a hot cue or
    /// CUE preview: the motor stays still for those), called just before the deck starts: if a Rane platter plays it,
    /// the deck takes hold of the record where it stands, so it starts as the record does, as vinyl does. The motor
    /// takes the record up to speed and the song with it, then the deck lets go and plays on at its own speed; a hand
    /// holding the record still keeps it there until it lets go. (Was: the song started at once at full speed, under
    /// a hand holding the record too.) Returns how far on a deck lined up with another should be put (frames: the
    /// ground the platter's start loses against an instant one, learnt), or nil if it isn't held.
    mutating func holdForStart(_ d: Int, held: [Bool]) -> Int? {
        guard mixerOn, let k = target.firstIndex(of: d), !held[k] else { return nil }
        let dk = mixer.decks[d]
        var p = plat[k]
        defer { plat[k] = p }
        let now = CACurrentMediaTime(), rate = max(0.5, mixer.rate(of: d))
        // (the motor switched off, a hand already on the record, or the record turning near the motor's speed already
        // (out of step with the deck): as before)
        guard p.motorOn, !p.hand, now - p.lastMsg > 0.1 || abs(p.vel) < 0.5 * max(500, p.motorRef) else { return nil }
        let ref = p.motorLearnt && p.motorRef > 500 ? p.motorRef : 2000 * rate   // (its speed; the pitch fader's if not seen yet)
        p.motorRef = ref; p.running = true; p.settleUntil = 0
        p.hand = true; p.startHold = true; p.holdAt = now; p.holdRate = rate; p.peak = 0; p.movedAt = 0; p.stillNoted = false
        p.loads = dk.loads.load(ordering: .acquiring); p.anchorCounts = p.counts
        p.anchorFrame = Double(dk.heardFrame)
        p.perCount = sampleRate * rate / ref   // (the record at the motor's speed: the deck's own speed)
        p.hist.removeAll(); p.steadyAt = 0; p.steadyFrom = now
        dk.hold(at: p.anchorFrame)
        dk.scratch(to: p.anchorFrame, at: now)
        djLog("controllers: deck %d PLAY from a stop: the deck holds the record at %.2f s and starts as it turns (the motor's %.0f counts a second)", k + 1, p.anchorFrame / sampleRate, ref)
        return Int(p.startLag * rate * sampleRate)
    }
    mutating func release(_ k: Int, _ why: String, _ n: Double = 0) {
        var p = plat[k]
        letGo(k, &p, why, n)
        plat[k] = p
    }
    mutating func setHeld(_ k: Int, _ on: Bool) {
        let now = CACurrentMediaTime()
        for c in plat.indices where target[c] == k {
            var p = plat[c]
            p.cueHeld = on
            if on { freeCheck(c, &p, now) } else if p.freeIgnored { p.freeIgnored = false; djLog("controllers: deck %d cue let go: the turning record is followed again", c + 1) }
            plat[c] = p
        }
    }
}

extension Controllers {
    /// The decks' play state to the Rane, when it changes (every tick; main thread): its PLAY button's light (green /
    /// red) and its motor follow the app's decks, as with djay (its mapping's only outputs: turntable1/2
    /// .isPlayingButtonState, note 0, 12 / 4).
    func showPlayState() {
        guard raneDst != 0 else { return }
        healMotors()
        let tg = platters.withLock { $0.target }
        // (a paused set: the decks are still "playing", but nothing is heard: the motors stop; the scratch deck plays on)
        let paused = mixer.paused.load(ordering: .relaxed)
        for k in 0..<min(2, mixer.decks.count) {
            // (the other controller deck while AUTO-MODE's scratch deck is on: its channel carries the set, so its motor
            // turns while the set plays; its record still does nothing)
            let setDeck = tg[k] == Controllers.noDeck
            let playing = setDeck
                ? !held[k] && !paused && mixer.decks.contains { !$0.independent.load(ordering: .relaxed) && $0.isPlayingOrCoasting }
                : tg[k] < mixer.decks.count && mixer.decks[tg[k]].isPlayingOrCoasting && !held[k]
                    && !(paused && !mixer.decks[tg[k]].independent.load(ordering: .relaxed))
            guard shownPlaying[k] != playing else { continue }
            let changed = shownPlaying[k] != nil   // (else: connecting, or re-sent after a press)
            shownPlaying[k] = playing
            platters.withLock { $0.plat[k].motorTold = playing }
            send(0x90 | UInt8(k), 0, playing ? 12 : 4)     // the PLAY light
            send(0xB0 | UInt8(k), playing ? 67 : 68, 127)  // the motor
            djLog("controllers: deck %d motor %@ (sent%@)", k + 1, playing ? "start" : "stop", changed ? "" : " again")
            if changed { platters.withLock { $0.motorChanged(k, starts: playing) } }
        }
    }
    /// The platter out of step with its deck (turning steadily at the motor's speed while the deck is stopped, or at
    /// rest for a second while it plays; no hand on it, the motor not starting or stopping): the deck's state is sent
    /// again (at most once a second), and the log says so.
    private func healMotors() {
        let now = CACurrentMediaTime()
        for k in 0..<min(2, mixer.decks.count) {
            guard let shown = shownPlaying[k], now - healAt[k] > 1 else { continue }
            let p = platters.withLock { $0.plat[k] }
            guard p.motorOn, !p.hand, now > p.settleUntil else { continue }
            // (turning: held at the motor's speed for half a second; slowing down after a stop isn't)
            let turning = p.running && now - p.lastMsg < 0.1 && p.motorRef > 0 && abs(p.steadyAt - p.motorRef) < 0.12 * p.motorRef && now - p.steadyFrom > 0.5
            let resting = !p.running && now - p.lastMsg > 1
            guard (turning && !shown) || (resting && shown) else { continue }
            healAt[k] = now
            djLog("controllers: deck %d out of step: the platter %@ (%.0f counts a second), the deck %@ — sending its state again", k + 1, turning ? "turning" : "at rest", turning ? p.steadyAt : 0, shown ? "playing" : "stopped")
            shownPlaying[k] = nil
        }
    }
    /// The Rane's software effects (djay's audio configuration for it: FX returns on outputs 7-8 deck 1, 9-10 deck 2).
    /// The Rane mixes the return in whatever its paddle does and cuts the channel while it's on, so the paddle moves the
    /// deck (its effects run in the deck) from its channel to the return (Mixer.setFXReturn / setPaddle)
    private func startFXReturn() {
        let mx = app.mixer
        mx.setFXReturn(returnFirst: mx.externalChannels >= 10 ? 6 : nil)
        djLog("controllers: FX return on outputs 7-10: a deck there while its paddle is on")
    }
    /// The buttons' and pads' lights (the page works them out: twodeck.html raneLights): note-ons, the ones that changed.
    /// The page's light states (twodeck / autodj / mashup.html, controller_lights.js): [action, deck, v, value], value
    /// as djay's for the Rane. The S3 shows them its own way; the Rane's buttons each show what they're bound to
    /// (MappingEngine.lights), sent as a note-on when it changes (one bound to something with no light now: off).
    func setLights(_ l: [(a: String, deck: Int, v: Double, value: Int)]) {
        var states: [String: Int] = [:]
        for x in l { states[MappingEngine.lightKey(x.a, x.deck, x.v)] = x.value }
        lightStates = states
        if s3?.connected == true { s3?.setLights(states) }
        showRaneLights(); showGenericLights()
    }
    /// Settings' pad colour picker: the Rane's 16 pads lit with these colours (deck 1's 1-8, deck 2's), until nil.
    private func padPreview(_ vals: [Int]?) {
        guard let mapping else { return }
        let was = previewing
        previewing = [:]
        if let vals, vals.count == 16 {
            for (j, v) in vals.enumerated() {
                guard let c = mapping.control(id: "deck\(j / 8 + 1).pad\(j % 8 + 1)"), c.msg == "note" else { continue }
                previewing[c.ch << 8 | c.num] = max(0, min(127, v))
            }
        }
        guard raneDst != 0 else { return }
        for (key, v) in previewing where lights[key] != v { lights[key] = v; send(0x90 | UInt8(key >> 8), UInt8(key & 0xFF), UInt8(v)) }
        if previewing.isEmpty && !was.isEmpty { for key in was.keys { lights[key] = nil }; showRaneLights() }
    }
    private func showRaneLights() {
        let states = lightStates
        guard raneDst != 0, let mapping else { return }
        for (ch, note, value, _) in mapping.lights(states) {
            let key = ch << 8 | note
            guard let v = value ?? (lights[key] != nil ? 0 : nil), (0..<128).contains(v) else { continue }
            wanted[key] = v
            if previewing[key] != nil { continue }   // (the colour picker's, for now)
            guard lights[key] != v else { continue }
            lights[key] = v
            send(0x90 | UInt8(ch), UInt8(note), UInt8(v))
        }
    }
    /// A pad pressed or let go: the Rane lights a pad itself as it's pressed and let go, so what it shows may no longer
    /// be what was sent (pressed quickly, the page's light had often not changed, so nothing was sent and the pad was
    /// left showing the Rane's own). Its light is sent again twice shortly after (30 and 120 ms), whatever was sent before.
    private func padTouched(_ ch: Int, _ note: Int) {
        let key = ch << 8 | note
        lights[key] = nil
        for after in [0.03, 0.12] {   // (after the page's new light, if the press changed it)
            DispatchQueue.main.asyncAfter(deadline: .now() + after) { [weak self] in
                guard let self, self.raneDst != 0, let v = self.previewing[key] ?? self.wanted[key] else { return }
                self.lights[key] = v; self.send(0x90 | UInt8(ch), UInt8(note), UInt8(v))
            }
        }
    }
    /// Rane deck `k` (0, 1) plays engine deck `deck` (nil: its own): AUTO-MODE's scratch deck, while it's on. A hand on
    /// the record lets go of the deck it held; the motor follows the new deck's state.
    /// A controller deck with no engine deck (the other one while AUTO-MODE's scratch deck is on: its platter does
    /// nothing; its motor turns while the set plays, which is heard on its channel)
    nonisolated static let noDeck = 1 << 20
    func assign(_ k: Int, deck: Int?) {
        guard (0...1).contains(k) else { return }
        s3?.assign(k, deck: deck)
        let d = deck ?? k
        let changed = platters.withLock { state in
            guard state.target[k] != d else { return false }
            if state.plat[k].hand { state.release(k, "its deck reassigned") }
            state.target[k] = d
            return true
        }
        guard changed else { return }
        if d == Controllers.noDeck { djLog("controllers: deck %d: the set's channel, its platter idle, its motor with the set (the scratch deck is on the other)", k + 1) }
        else { djLog("controllers: deck %d plays engine deck %d%@", k + 1, d + 1, d == k ? "" : " (the scratch deck)") }
        // (the motor follows the new deck on the next tick as a real start / stop, so the record is left alone while
        // it gets going or winds down: forgetting what was shown made it a "sent again", with no settling, and the
        // winding-down record dragged the scratch deck, the record getting going bent the set's deck)
    }
    /// (the log: the first move of each fader the scratch mix reads, to see the Rane sends them)
    private func seenFader(_ what: String, _ v: UInt8) {
        guard !faderSeen.contains(what) else { return }
        faderSeen.insert(what); djLog("controllers: %@ seen (%d)", what, Int(v))
    }
    func setHeld(_ k: Int, _ on: Bool) {
        if held.indices.contains(k) { held[k] = on }
        // (the platter playing that deck: a record slowing by itself lets go at once, before the cue's seek and play;
        // let go of the cue, the record still turning is followed again, from the cue)
        platters.withLock { $0.setHeld(k, on) }
    }
    func isHeld(_ k: Int) -> Bool { held.indices.contains(k) && held[k] }
    private func send(_ st: UInt8, _ d1: UInt8, _ d2: UInt8, to: MIDIEndpointRef? = nil) {
        Self.send(st, d1, d2, to: to ?? raneDst, port: outPort)
    }
    private nonisolated static func send(_ st: UInt8, _ d1: UInt8, _ d2: UInt8, to dst: MIDIEndpointRef, port: MIDIPortRef) {
        var list = MIDIEventList()
        let pk = MIDIEventListInit(&list, ._1_0)
        var w: UInt32 = 0x2000_0000 | UInt32(st) << 16 | UInt32(d1) << 8 | UInt32(d2)   // (a MIDI 1.0 channel voice message, group 0)
        _ = MIDIEventListAdd(&list, MemoryLayout<MIDIEventList>.size, pk, 0, 1, &w)
        MIDISendEventList(port, dst, &list)
    }
    /// CUE, a pad … pressed on the deck while its record rests under a hand: the deck lets go, so the press does what
    /// it says (a held deck ignored it).
    private func transportPressed(_ k: Int) {
        platters.withLock { state in
            guard state.plat.indices.contains(k), state.plat[k].hand, CACurrentMediaTime() - state.plat[k].lastMsg > 0.15 else { return }
            state.plat[k].hist.removeAll(); state.plat[k].steadyAt = 0; state.plat[k].steadyFrom = CACurrentMediaTime()
            state.release(k, "a CUE, pad or transport button pressed")
        }
    }
}

extension Deck {
    /// A song is loaded (frames: also while it's being swapped; `isLoaded` not then).
    var isReady: Bool { frames > 0 }
}
