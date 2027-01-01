// Two- and four-deck modes: you mix by hand on the mixer the Auto-DJ drives (twodeck.html; /fourdeck is the same page
// with four decks). Decks are 0…3 (the Auto-DJ uses 0 and 1).
// Page → app ("engine" handler, cmd "dd.*"; loading a deck is adj.load, events come back as the Auto-DJ's):
//   dd.init {decks}                         two- / four-deck mode: stop the decks, drop queued moves, flat channels; decks
//                                           the last page handed on (Handoff.swift) and within `decks` carry on as they are
//   dd.play {deck, bars, preview, start} start a deck (see below) / dd.pause {deck, stop} stop it; start / stop:
//                                           a vinyl start / stop over that many seconds (Settings ▸ Play & pause)
//   dd.seek {deck, frame, instant}          move the playhead now (a playing deck jumps at its next block; instant: heard from there at once)
//   dd.scratch {deck, on, frame, ts, soft, coast, play}  scratching (soft: the feel, s: tight 0.005 … loose 0.06;
//                                           off with coast: thrown, the record coasts on and eases into playing / a stop): hold the record (on, from frame) / let go (off: it goes on from
//                                           there, playing or not as it was); meanwhile you hear it move with your hand
//   dd.scratchTo {deck, frame, ts}          where the hand holds the record, and when it did (the page's clock, ms: the
//                                           record follows the path the moves trace, a little behind; a dragged waveform,
//                                           later a jog wheel)
//   dd.jumpAt {deck, at, to}                jump when the deck reaches frame `at` (a beat-locked jump; replaces a waiting one)
//   dd.cancelJump {deck}                    drop a waiting jump
//   dd.at {deck, clear, acts: [{at, act, …}]} actions at frames of the deck's audio, in frame order (a pre-trigger:
//                                           Shift + a button, at the phrase line). act: stem {group, v} · echo {group}
//                                           · loop {start, end} · loopOff · jump {to}. clear: drop what waits first
//   dd.beatJump {deck, beats}               jump by whole beats from where the deck is (keeps the beat's phase)
//   dd.loop {deck, start, end} / {deck, off} loop between two frames / stop looping
//   dd.vol {deck, v}                        channel level (fader × crossfader), linear
//   dd.eq {deck, low, mid, high}            EQ gains, linear (0 kills a band)
//   dd.filter {deck, v}                     filter knob, -1 (low-pass) … 0 (off) … 1 (high-pass)
//   dd.paddle {deck, on}                    the FX button, as the Rane's FX paddle (the deck to its FX return)
//   dd.fx {deck, slot, type, p1, p2, mix, stems}   a deck effect (3 slots; stems: bits 1 drums 2 bass 4 other 8 vocals; type: 0 none, 1 echo, 2 reverb, 3 flanger, 4 phaser,
//                                           5 filter, 6 bitcrusher, 7 tremolo, 8 autopan, 9 distortion; p1 / p2 / mix 0…1)
//   dd.echoOut {deck, group: V|D|B|BA|OT}   that stem cuts and echoes out (the last beat repeats, fading over ~2 bars)
//   dd.stem {deck, group: V|D|B|BA|OT, v}   a stem group's level (songs with stems); BA / OT: the 4-stem view's bass /
//                                           other, inside the other + bass group (B)
//   dd.key {deck, semitones}                key change from the song's own
//   dd.keylock {deck, on}                 key lock (on: the key stays put; off: it moves with the speed)
//   dd.pitch {deck, rate}                   speed (1 = the song's tempo; key stays put)
//   dd.sync {deck, on, mul, bars, master}   on: this deck follows deck `master`'s beat (it becomes the master; two-deck
//                                           mode: the other deck), `mul` of its beats per master beat (½, 1, 2); off:
//                                           free. Any number of decks can follow the master. `keep`: it's in phase already
//                                           (carried over from another mode): no snap onto the beat.
//   dd.bars {deck, fd, bpb}                 the deck's bars: a downbeat's beat index and beats per bar (for bar sync)
// Starting a deck while another plays, it lands on that deck's beat (`bars`: the same beat of the bar, at most half a
// bar away): a synced deck on its master's, the master on a playing follower's. Not synced, it starts exactly where it
// stands, Beat lock or not (it was put on the other deck's beat too: scratched off the grid, then PLAY, it jumped up to
// half a beat or bar). Only the deck being started moves, never one you're hearing. `preview`: the nearest beat only.
//   dd.state {why}                          write the mixer's state to the log (~/Library/Logs/PhraseDJ.log)
//   dd.cue {deck, on}                       send a deck to the headphones (as it sounds before its fader)
//   dd.lights {s: [[action, deck, v, value]]} the controller's lights: each action's state (controller_lights.js)
//   dd.held {deck, on}                      a hot cue / CUE held (playing only while held): a controller shows it stopped
//   dd.cueMix {v} / dd.hpGain {v}           headphones: 0 cued decks only … 1 main mix only / level, linear
//   audio.devices                           → event "devices" {list: [{uid, name, bluetooth}], main, cue, cueRunning}
//   audio.setOutput {main?, cue?}           choose the main / headphone device by uid ("" or null: main → the
//                                           system default, cue → off); kept for next time. Replies with "devices".
//                                           (Also from the Settings page; the headphones only play in two-deck mode.)
// Headphones play on their own device (CueOutput): the mixer writes their mix into a ring that device reads.
// The "tick" event carries "vu": [deck 1, deck 2, master, headphones] peaks since the last tick (linear), and "dvu":
// every deck's (four-deck mode has four).
import AppKit
import DeckEngine

extension AppDelegate {
    func handleTwoDeck(_ cmd: String, _ m: [String: Any]) {
        let num = { (k: String) in (m[k] as? NSNumber)?.doubleValue }
        let int = { (k: String) in (m[k] as? NSNumber)?.intValue }
        guard exporter == nil else { return }   // an Auto-DJ export owns the mixer until it's done
        let mx = mixer
        if cmd.hasPrefix("audio.") || ["dd.cueMix", "dd.hpGain"].contains(cmd) { handleOutputs(cmd, m); return }
        if cmd.hasPrefix("dd.map") { controllers?.mappingCommand(cmd, m); return }   // Settings ▸ Controllers ▸ Mapping
        if cmd.hasPrefix("dd.rec") { handleRecord(cmd, m); return }   // the record button (SessionRecorder.swift)
        if cmd == "dd.lights" {   // the controller's lights: the page's states by action, [[action, deck, v, value]]
            controllers?.setLights((m["s"] as? [[Any]] ?? []).compactMap { x in
                guard x.count == 4, let a = x[0] as? String, let d = x[1] as? NSNumber, let v = x[2] as? NSNumber, let val = x[3] as? NSNumber else { return nil }
                return (a, d.intValue, v.doubleValue, val.intValue)
            }); return
        }
        if cmd == "dd.ctrl" {   // the page asks which controller is connected (Controllers.swift) {decks?, sides?, curve?}
            controllers?.applyRouting()
            controllers?.mappingCommand("dd.mapWatch", ["on": false])   // (a mode's page opened: Settings' Learn isn't on any more)
            controllers?.s3?.pageOpened(decks: int("decks") ?? 2, sides: (m["sides"] as? [NSNumber])?.map(\.intValue), curve: num("curve").map { Float($0) })
            controllers?.emitController(); return
        }
        if cmd == "dd.xf" {   // the S3's crossfader, worked here (KontrolS3): {sides? (each deck's: 0 left, 1 right, -1 not on it), curve?, v? (the page's own crossfader moved)}
            controllers?.s3?.setCrossfader(sides: (m["sides"] as? [NSNumber])?.map(\.intValue), curve: num("curve").map { Float($0) }, position: num("v").map { Float($0) }); return
        }
        if cmd == "dd.state" {
            let d = mx.decks.indices.map { i -> String in
                let k = mx.decks[i]
                let g = k.gains, p = k.parts
                let gaps = zip(scratchArrivals.dropFirst(), scratchArrivals).map { ($0 - $1) * 1000 }
                let arr = i == 1 && !gaps.isEmpty ? String(format: " · moves arrived %d, gaps %.1f–%.1f ms (over 40 ms: %d)", gaps.count + 1, gaps.min()!, gaps.max()!, gaps.filter { $0 > 40 }.count) : ""
                let sc = Double(bitPattern: k.scStats.load(ordering: .relaxed)), scm = sc > 0 ? Double(bitPattern: k.scStatsSum.load(ordering: .relaxed)) / sc : 0
                let scsd = sc > 0 ? (max(0, Double(bitPattern: k.scStatsSq.load(ordering: .relaxed)) / sc - scm * scm)).squareRoot() : 0
                let scr = sc > 0 ? String(format: " · last scratch %d blocks, %.2f× ± %.2f, biggest change between blocks %.2f×", Int(sc), scm, scsd, Double(bitPattern: k.scStatsJump.load(ordering: .relaxed))) : ""
                return "deck \(i + 1): ready \(k.isReady) playing \(k.isPlaying) frame \(k.position)/\(k.frames) rate \(String(format: "%.4f", mx.rate(of: i))) stems V\(g.vocals) D\(g.drums) B\(g.otherBass) (bass \(p.bass) other \(p.other)) vol \(String(format: "%.2f", k.volume)) key \(k.key.music)/\(k.key.vocals) trim \(String(format: "%.2f", k.trim)) eq \(k.eqTargets) filter \(String(format: "%.2f", k.filterTarget))\(scr)\(arr) \(adjUUID[i] ?? "-")"
            }
            djLog("state (%@): mixer on %@, manual %@, master deck %d, sync lock %@, paused %@ · render worst %.2f ms, %d of %d callbacks late · audio kept in RAM %d MB%@ · %@", (m["why"] as? String) ?? "", "\(mixerOn)",
                  "\(mx.manual.load(ordering: .relaxed))", mx.masterIndex + 1, "\(mx.isLocked)", "\(mx.paused.load(ordering: .relaxed))",
                  Double(mx.maxRenderNanos.load(ordering: .relaxed)) / 1e6, mx.lateCallbacks.load(ordering: .relaxed), mx.callbacks.load(ordering: .relaxed),
                  PCM.wiredBytes.load(ordering: .relaxed) >> 20, PCM.wireFailures.load(ordering: .relaxed) > 0 ? " (\(PCM.wireFailures.load(ordering: .relaxed)) couldn't be)" : "", d.joined(separator: " · "))
            cueLog(force: true)
            return
        }
        if cmd == "dd.init" {
            ensureMixer()
            if handoff?.single == nil { deck.pause() }   // (the single player's song handed on: it plays until it moves)
            mx.paused.store(false, ordering: .sequentiallyConsistent)
            mx.clearMoves(); mx.unlock(); mx.setTempo(bpm: 0)
            let kept = claimKept(below: int("decks") ?? 2), held = handoff?.keep ?? []
            for d in kept.union(held) { mx.setPitch(d, mx.rate(of: d)) }   // at the speed it plays at now (the Auto-DJ's tempo, say; a deck about to move too)
            mx.manual.store(true, ordering: .sequentiallyConsistent)
            for d in mx.decks.indices {
                mx.setCue(d, false)
                if kept.contains(d) || held.contains(d) || fadingOut.contains(d) { continue }
                mx.decks[d].stop(); mx.decks[d].clearScheduled(); mx.decks[d].resetStrip(); mx.setPitch(d, 1)
            }
            if !kept.isEmpty { djLog("dd.init: decks %@ carry on", kept.sorted().map { "\($0 + 1)" }.joined(separator: ",")) }
            startCue()
            return
        }
        guard let d = int("deck"), mx.decks.indices.contains(d) else { return }
        let dk = mx.decks[d]
        defer {   // what the transport commands did (the log: ~/Library/Logs/PhraseDJ.log)
            if ["dd.play", "dd.pause", "dd.sync", "dd.seek", "dd.jumpAt", "dd.beatJump"].contains(cmd) {
                // (from the controller's PLAY / CUE: how long the press took to get here, through the page)
                let press = ["dd.play", "dd.pause"].contains(cmd) ? controllers?.sincePress(d).map { String(format: " · %.0f ms after the controller's press", $0 * 1000) } ?? "" : ""
                // (sync: how many of its beats per master beat (½, 1, 2) and the speed that takes)
                let sync = cmd == "dd.sync" && mx.isSynced(d) ? String(format: " · ×%g of the master's beat, speed %+.1f%%", mx.syncMul(d), (mx.rate(of: d) - 1) * 100) : ""
                djLog("%@ deck %d → playing %@ · frame %d · master deck %d · synced %@ · playing decks %@%@%@", cmd, d + 1, "\(dk.isPlaying)", dk.position,
                      mx.masterIndex + 1, mx.decks.indices.filter { mx.isSynced($0) }.map { "\($0 + 1)" }.joined(separator: ","),
                      mx.decks.indices.filter { mx.decks[$0].isPlaying }.map { "\($0 + 1)" }.joined(separator: ","), sync, press)
            }
        }
        switch cmd {
        case "dd.play":
            let bars = m["bars"] as? Bool == true && m["preview"] as? Bool != true
            // (a hand on the record already (a platter, a jog wheel, the waveform): it stays under the hand)
            let underHand = dk.scratching.load(ordering: .acquiring)
            // (a Rane platter plays it: the deck holds the record and starts as the motor turns it, as vinyl does; not a
            // hot cue / CUE preview (`primed`): the motor stays still for those. Lined up with another deck, it's put
            // that much further on, the ground the platter's start loses, so it's on the beat once up to speed)
            let platterLead = m["primed"] as? Bool == true ? nil : controllers?.holdForStart(d)
            // a synced deck starts on the master's beat (the master starts again: on a synced deck's): at once, or
            // with a hand on the record, once it's let go (the record stays where the hand has it until then; lined up
            // at once, it was moved out from under the hand: the waveform and the sound jumped at PLAY)
            // A hot cue / CUE preview (`primed`: held, from the cue): heard at once from the cue, its beat left as it is
            // (the tempo follows), and lined up once the cue's let go with the deck playing on (dd.cueUp). Was: lined
            // up at once, so it played from up to half a bar away from the cue
            var aligned = false
            endCueAlign(d)
            if let p = mx.alignPartner(d) {
                let preview = m["primed"] as? Bool == true
                if underHand { mx.alignOnLetGo(d, bars: bars); djLog("dd.play deck %d: a hand on the record: onto deck %d's beat once it's let go", d + 1, p.j + 1) }
                else if preview { cueAlign[d] = m["bars"] as? Bool == true; mx.setPhaseFree(d, true); djLog("dd.play deck %d: a cue preview: from the cue, onto deck %d's beat once it's let go playing on", d + 1, p.j + 1) }
                else { mx.align(d, to: p.j, ratio: p.ratio, bars: bars, lead: platterLead ?? 0); aligned = true }
            }
            if let start = num("start"), start > 0.01 {
                // a vinyl start: up to speed over `start` s; lined up with another deck's beat, it starts half that way
                // ahead (spinning up covers half the ground), so it's on the beat once it's at speed (held for the
                // platter: the platter's own start, its lead above)
                if aligned && platterLead == nil { dk.seek(frame: dk.position + Int(mx.rate(of: d) * start * sampleRate / 2)) }
                dk.spinUp(start)
            } else { dk.play(primed: !aligned) }   // (from a stop: heard at once, from exactly where it shows (it was ~0.1 s of silence, then 60 ms on: a jump); not one lined up with another deck)
        case "dd.bars":
            dk.downbeat = int("fd") ?? 0; dk.beatsPerBar = max(0, int("bpb") ?? 0)
        case "dd.eject":   // {deck}: its song taken off (a load under way given up), the deck empty
            adjLoadSeq[d] += 1; adjCancel[d]?.cancel(); adjCancel[d] = nil
            dk.stop(); dk.clearScheduled(); mx.setCue(d, false); controllers?.setHeld(d, false)
            dk.unload(); adjUUID[d] = nil; adjLevel[d] = nil
            djLog("dd.eject deck %d", d + 1)
        case "dd.pause":   // {deck, stop}: a vinyl stop over `stop` s, or at once
            endCueAlign(d)   // (a cue preview let go: stopped, back at the cue; nothing to line up)
            if let stop = num("stop"), stop > 0.01 { dk.brake(stop) } else { dk.stop() }
        case "dd.cueUp":   // {deck}: a hot cue / CUE let go after PLAY latched its preview: the deck plays on, now on the beat
            guard let bars = cueAlign[d] else { return }
            endCueAlign(d)
            if dk.isPlaying, let p = mx.alignPartner(d) {
                // (off by under 1/16 of a beat: left there, the lock eases it in, no step; a hand on the record by now:
                // once it's let go)
                if dk.scratching.load(ordering: .acquiring) { mx.alignOnLetGo(d, bars: bars); djLog("dd.cueUp deck %d: a hand on the record: onto the beat once it's let go", d + 1) }
                else {
                    let b = mx.align(d, to: p.j, ratio: p.ratio, bars: bars, within: 1.0 / 16)
                    djLog("dd.cueUp deck %d: cue let go, playing on: %@", d + 1, b == 0 ? "on the beat within 1/16 of a beat, left there (the lock eases it in)" : String(format: "onto deck %d's beat, moved %+.2f beats", p.j + 1, b))
                }
            }
        case "dd.cue": mx.setCue(d, m["on"] as? Bool == true)
        case "dd.held": controllers?.setHeld(d, m["on"] as? Bool == true)   // (a hot cue / CUE held: Controllers.showPlayState)
        case "dd.seek":
            let f = int("frame") ?? 0
            // (stopped: the deck reports, and plays from, where it reads less the stretcher's input delay: so it's put
            // that much on, to show and start exactly at `f`, as a playing deck's jump does)
            // (the hand on the record: put there under it, at once: a hot cue always works)
            if dk.scratching.load(ordering: .acquiring) { dk.clearScheduled(); dk.moveRecord(to: f); djLog("dd.seek deck %d while scratching: the record to %.2f s", d + 1, Double(f) / sampleRate) }
            else if dk.isPlaying { if m["instant"] as? Bool == true { dk.jumpNow(to: f) } else { dk.now(.jump(to: f)) } } else { dk.seek(frame: f + dk.inputLatency) }
        case "dd.jumpAt":
            guard let at = int("at"), let to = int("to") else { return }
            if dk.scratching.load(ordering: .acquiring) { dk.clearScheduled(); dk.moveRecord(to: to); return }   // (no beat to wait for: there now)
            dk.clearScheduled(); dk.schedule(.jump(to: to), atFrame: at)
        case "dd.jumpInPhase":   // {deck, to, every, base}: a hot cue pressed near a grid line (Beat lock): in at once, on the grid
            guard let to = int("to") else { return }
            dk.clearScheduled()
            if dk.scratching.load(ordering: .acquiring) { dk.moveRecord(to: to); return }   // (as dd.jumpAt: under the hand, there now)
            let n0 = dk.inPhaseJumps.load(ordering: .acquiring)
            dk.now(.jumpInPhase(to: to, every: max(1, int("every") ?? 1), base: int("base") ?? 0))
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {   // (the log: how far from the line the audio thread found it)
                guard dk.inPhaseJumps.load(ordering: .acquiring) != n0 else { djLog("dd.jumpInPhase deck %d: not taken up within 0.1 s", d + 1); return }
                let off = Double(bitPattern: dk.inPhaseOff.load(ordering: .relaxed))
                djLog("dd.jumpInPhase deck %d: in at once, pressed %+.3f beats (%+.0f ms) from the grid line: heard from that far %@ the cue", d + 1, off,
                      off * dk.beatLength(atFrame: Double(to)) / sampleRate * 1000, off >= 0 ? "into" : "before")
            }
        case "dd.cancelJump": dk.clearScheduled()
        case "dd.at":
            // (the page sends them in frame order, a beat-locked jump still waiting among them: the queue fires in order)
            guard let acts = m["acts"] as? [[String: Any]] else { return }
            if m["clear"] as? Bool == true { dk.clearScheduled() }
            var kinds: [String] = []
            for x in acts {
                guard let at = (x["at"] as? NSNumber)?.intValue, let act = x["act"] as? String else { continue }
                let n = { (k: String) in (x[k] as? NSNumber)?.doubleValue }, g = x["group"] as? String ?? ""
                let group: Group? = ["V": .vocals, "D": .drums, "B": .otherBass][g]
                var a: Action?
                switch act {
                case "stem":
                    let v = Float(n("v") ?? 1)
                    a = g == "BA" ? .part(0, v) : g == "OT" ? .part(1, v) : group.map { .gain($0, v, rampFrames: 441) }
                case "echo":   // (as dd.echoOut: one beat repeats, fading over ~2 bars; the beat where it cuts)
                    let beat = max(512, Int(dk.beatLength(atFrame: Double(at)).rounded()))
                    a = g == "BA" || g == "OT" ? .partEcho(g == "BA" ? 0 : 1, delayFrames: beat, feedback: 0.55, repeats: 8)
                        : group.map { .echoOut($0, delayFrames: beat, feedback: 0.55, repeats: 8) }
                case "loop": if let s = n("start"), let e = n("end"), e > s { a = .loop(start: Int(s), end: Int(e)) }
                case "loopOff": a = .loopOff
                case "jump": if let to = n("to") { a = .jump(to: Int(to)) }
                default: break
                }
                if let a, dk.schedule(a, atFrame: at) { kinds.append(act + (g.isEmpty ? "" : " " + g)) }
            }
            djLog("dd.at deck %d: %@ at frame %d (now %d)", d + 1, kinds.joined(separator: ", "), (acts.first?["at"] as? NSNumber)?.intValue ?? 0, dk.position)
        case "dd.beatJump":
            guard let n = num("beats") else { return }
            // playing: from a frame a moment ahead (~50 ms), so the jump lands exactly n beats on, whatever the timing
            // (stopped: n beats on from what's heard there, and heard from there)
            if dk.scratching.load(ordering: .acquiring) { let p = Double(dk.heardFrame); dk.moveRecord(to: Int(dk.frameAt(beat: dk.beatAt(frame: p) + n).rounded())); return }
            let p = Double(dk.isPlaying ? dk.position + 2048 : dk.heardFrame), to = Int(dk.frameAt(beat: dk.beatAt(frame: p) + n).rounded())
            if dk.isPlaying { dk.clearScheduled(); dk.schedule(.jump(to: to), atFrame: Int(p)) } else { dk.seek(frame: to + dk.inputLatency) }
        case "dd.loop":
            if m["off"] as? Bool == true { dk.now(.loopOff) }
            else if let a = int("start"), let b = int("end"), b > a { dk.now(.loop(start: a, end: b)) }
        case "dd.scratch":     // {deck, on, frame}: hold the record (from frame) / let go
            let on = m["on"] as? Bool == true, now = CACurrentMediaTime()
            if let soft = num("soft") { dk.scratchSoft.store(max(0.002, min(0.2, soft)).bitPattern, ordering: .relaxed) }   // (the feel)
            dk.scratch(on, from: num("frame"), coast: m["coast"] as? Bool == true, play: m["play"] as? Bool == true)
            if on {   // the path starts where the record is, when you took hold
                scratchClockOffset = .infinity
                if let ts = num("ts") { scratchClockOffset = now - ts / 1000 }
                if let f = num("frame") { dk.scratch(to: f, at: num("ts").map { $0 / 1000 + scratchClockOffset } ?? now) }
            }
        case "dd.scratchTo":   // {deck, frame}: where the hand holds it now
            // the move's own time (the page's clock, ms) on this clock: its smallest delay so far taken as its delivery,
            // so the moves keep their spacing however bunched they arrive
            let now = CACurrentMediaTime()
            if let f = num("frame") {
                if let ts = num("ts") { scratchClockOffset = min(scratchClockOffset, now - ts / 1000); dk.scratch(to: f, at: ts / 1000 + scratchClockOffset) }
                else { dk.scratch(to: f, at: now) }
            }
            if scratchArrivals.last.map({ now - $0 < 0.5 }) != true { scratchArrivals = [] }
            scratchArrivals.append(now)
        case "dd.echoOut":   // {deck, group: V|D|B|BA|OT}: that stem cuts and echoes out (1 beat repeats, fading over ~2 bars)
            let beat = max(512, Int(dk.beatLength(atFrame: Double(dk.position)).rounded()))
            switch m["group"] as? String ?? "" {
            case "V": dk.now(.echoOut(.vocals, delayFrames: beat, feedback: 0.55, repeats: 8))
            case "D": dk.now(.echoOut(.drums, delayFrames: beat, feedback: 0.55, repeats: 8))
            case "B": dk.now(.echoOut(.otherBass, delayFrames: beat, feedback: 0.55, repeats: 8))
            case "BA": dk.now(.partEcho(0, delayFrames: beat, feedback: 0.55, repeats: 8))
            case "OT": dk.now(.partEcho(1, delayFrames: beat, feedback: 0.55, repeats: 8))
            default: break
            }
        case "dd.paddle": mx.setPaddle(d, m["on"] as? Bool == true)   // (the page's FX button, as the Rane's paddle: the deck to its FX return)
        case "dd.fx":   // {deck, slot 0…2, type, p1, p2, mix, stems}: one of the deck's effects (DeckFX.swift)
            guard let i = int("slot"), dk.effects.indices.contains(i) else { return }
            dk.effects[i].setStems(int("stems") ?? 15)
            dk.effects[i].set(type: FXType(rawValue: int("type") ?? 0) ?? .none, p1: Float(num("p1") ?? 0.5), p2: Float(num("p2") ?? 0.5), mix: Float(num("mix") ?? 0))
        case "dd.vol": dk.setVolume(Float(num("v") ?? 1))
        case "dd.eq": dk.setEQ(low: Float(num("low") ?? 1), mid: Float(num("mid") ?? 1), high: Float(num("high") ?? 1))
        case "dd.filter": dk.setFilter(Float(num("v") ?? 0))
        case "dd.stem":
            // (the 4-stem view: "BA" bass / "OT" other, each its own level inside the other + bass group)
            if let part = m["group"] as? String, part == "BA" || part == "OT" {
                let v = Float(num("v") ?? 1)
                part == "BA" ? dk.setParts(bass: v) : dk.setParts(other: v); return
            }
            guard let g: Group = ["V": .vocals, "D": .drums, "B": .otherBass][(m["group"] as? String) ?? ""] else { return }
            dk.setGain(g, Float(num("v") ?? 1), rampFrames: 441)
        case "dd.key": dk.setKey(.all, Float(num("semitones") ?? 0))
        case "dd.pitch": mx.setPitch(d, num("rate") ?? 1)
        case "dd.keylock": mx.setKeyLock(d, (num("on") ?? 1) != 0)
        case "dd.sync":
            endCueAlign(d)   // (lined up here, or free)
            if m["on"] as? Bool == true {
                let ms = int("master") ?? (d == 0 ? 1 : 0)
                guard ms != d, mx.decks.indices.contains(ms) else { return }
                if mx.masterIndex != ms { mx.setMaster(ms) }
                mx.setSync(ms, false); mx.setSync(d, true, mul: num("mul") ?? 1)
                // (hold: the crown handed over, the decks in phase already: they stay where they are)
                if m["hold"] as? Bool == true { mx.keepPhase(d); return }
                // both playing: onto the beat now (a hand on the record: once it's let go, the record left under the hand)
                if dk.isPlaying && mx.decks[ms].isPlaying && m["keep"] as? Bool != true {
                    if dk.scratching.load(ordering: .acquiring) { mx.alignOnLetGo(d, bars: m["bars"] as? Bool == true) }
                    else { mx.align(d, to: ms, ratio: mx.syncMul(d), bars: m["bars"] as? Bool == true) }
                }
            } else { mx.setSync(d, false) }
        default: break
        }
    }
}

extension AppDelegate {
    /// A cue preview's wait for its line-up over (let go, stopped, played again, synced or not): the lock again.
    func endCueAlign(_ d: Int) {
        guard cueAlign.removeValue(forKey: d) != nil || mixer.decks[d].phaseFree.load(ordering: .relaxed) else { return }
        mixer.setPhaseFree(d, false)
    }
}

// MARK: outputs (main and headphones)

@MainActor private var outputCheckAt = Date.distantPast   // (checkOutputs: once a second)
@MainActor private var lastOutputName: String?            // (outputsChanged: where the main output was, to say when it moves)

extension AppDelegate {
    /// The chosen devices, kept between launches (nil: the system default / no headphones).
    var mainOutputUID: String? {
        get { UserDefaults.standard.string(forKey: "mainOutputUID") }
        set { UserDefaults.standard.set(newValue, forKey: "mainOutputUID") }
    }
    /// The chosen main device's name, as it was when chosen (to say which one isn't connected).
    var mainOutputName: String? {
        get { UserDefaults.standard.string(forKey: "mainOutputName") }
        set { UserDefaults.standard.set(newValue, forKey: "mainOutputName") }
    }
    var cueOutputUID: String? {
        get { UserDefaults.standard.string(forKey: "cueOutputUID") }
        set { UserDefaults.standard.set(newValue, forKey: "cueOutputUID") }
    }

    func handleOutputs(_ cmd: String, _ m: [String: Any]) {
        let num = { (k: String) in (m[k] as? NSNumber)?.doubleValue }
        switch cmd {
        case "dd.cueMix": mixer.setCueMix(Float(num("v") ?? 0.5))
        case "dd.hpGain": mixer.setHeadphoneGain(Float(num("v") ?? 1))
        case "audio.setOutput":
            var problem: String?
            if m.keys.contains("main") {
                let uid = (m["main"] as? String).flatMap { $0.isEmpty ? nil : $0 }
                if uid != nil && uid == cueOutputUID { problem = "That device is the headphones' — choose another for one of them." }
                else {
                    mainOutputName = uid.flatMap { u in listOutputDevices().first { $0.uid == u }?.name } ?? (uid != nil && uid == mainOutputUID ? mainOutputName : nil)
                    mainOutputUID = uid
                    if mixerOn {
                        controllers?.applyRouting()   // (the S3 chosen: onto its outputs; another chosen: off them)
                        if !mixer.cuePairOn && !mixer.setOutput(uid: uid) { problem = "That device isn't connected." }
                    }
                    deck.setOutput(uid: uid); controllers?.routeEditor()   // (PHRASE EDITOR's deck: the controller's card if the mix is there)
                    lastOutputName = (mixerOn ? mixer : nil)?.outputName() ?? deck.outputName()   // (your choice: no note that it moved)
                    djLog("main output → %@", uid ?? "system default")
                }
            }
            if m.keys.contains("cue") {
                let uid = (m["cue"] as? String).flatMap { $0.isEmpty ? nil : $0 }
                if uid != nil && uid == effectiveMainUID { problem = "The headphones need a different device from the main output." }
                else { cueOutputUID = uid; djLog("headphone output → %@", uid ?? "off"); if cueWanted { startCue() } else { stopCue() } }   // (chosen in Settings: it starts in two-deck mode, or AUTO-MODE's scratch deck)
            }
            if let problem { emitADJ("outputError", ["message": problem]) }
            emitDevices()
        default: emitDevices()   // audio.devices
        }
    }

    /// Two- or four-deck mode is the page (the headphones play there).
    var onTwoDeck: Bool { web.url.map { $0.path.hasPrefix("/twodeck") || $0.path.hasPrefix("/fourdeck") } == true }
    var onFourDeck: Bool { web.url?.path.hasPrefix("/fourdeck") == true }
    /// The headphones run in two- / four-deck mode, and in AUTO-MODE while its scratch deck is on (to cue it).
    var cueWanted: Bool { onTwoDeck || mixer.decks.contains { $0.independent.load(ordering: .relaxed) } }
    var onMashup: Bool { web.url?.path.hasPrefix("/mashup") == true }

    /// The device the main mix plays on (the chosen one, or what the system default is now).
    var effectiveMainUID: String? { mainOutputUID ?? defaultOutputDevice()?.uid }
    /// The same, from a device list already made this pass (each list is a burst of round trips to Core Audio).
    func mainUID(in devs: [OutputDevice]) -> String? { mainOutputUID ?? defaultOutputDevice(in: devs)?.uid }

    /// Headphones on the chosen device (two-deck mode), or off if there's none or it isn't connected.
    /// `devs`: a device list already made this pass (nil: list them now).
    func startCue(_ devs: [OutputDevice]? = nil) {
        stopCue()
        guard !mixer.cuePairOn else { return }   // (the S3's own headphone outputs instead)
        guard mixerOn, let uid = cueOutputUID else { return }
        let devs = devs ?? listOutputDevices()
        guard uid != mainUID(in: devs), let dev = devs.first(where: { $0.uid == uid }) else { return }
        cueOutput.lost = { [weak self] in
            guard let self else { return }
            self.mixer.cueSend.store(false, ordering: .releasing)
            djLog("headphone output: the device went away")
            self.emitDevices()
        }
        mixer.cueSend.store(true, ordering: .releasing)   // the ring fills first, so the headphones start primed
        let t0 = DispatchTime.now()
        if !cueOutput.start(deviceUID: uid, in: devs) { mixer.cueSend.store(false, ordering: .releasing); djLog("headphone output: %@ wouldn't start", uid) }
        else { djLog("headphone output on: %@ (%d ms)", dev.name, msSince(t0)) }
    }

    func stopCue() {
        mixer.cueSend.store(false, ordering: .releasing)
        if cueOutput.isRunning || cueOutput.deviceUID != nil { cueOutput.stop() }
    }

    /// A device connected or went away: headphones back on if theirs came back, the page told. (one pass per burst of
    /// device notifications; the devices listed once and shared, each step timed: a slow one holds the main thread)
    func outputsChanged() {
        let t0 = DispatchTime.now(), devs = listOutputDevices(), main = mainUID(in: devs), cueWas = cueOutput.isRunning
        let listed = msSince(t0)
        // (the S3's sound card came after its controls, or the default output moved to it or away: the mix follows)
        if controllers?.hasCuePairController == true || mixer.cuePairOn { controllers?.applyRouting(devs) } else { controllers?.routeEditor(devs) }
        // (the chosen device back, or gone, or the system's default moved: the engines on the right one, whether or not
        // macOS told them; it doesn't always, as with a display's speakers)
        deck.followOutput(in: devs); mixer.followOutput(in: devs)
        let routed = msSince(t0)
        if cueOutput.isRunning, let u = cueOutput.deviceUID, !devs.contains(where: { $0.uid == u }) {
            stopCue(); djLog("headphone output off: its device went away"); pageNote("Headphones off: their device went away. They come back on when it does")
        }
        if cueOutput.isRunning, cueOutput.deviceUID == main { stopCue(); djLog("headphone output off: the main output moved to its device") }
        if mixerOn, cueOutputUID != nil, !cueOutput.isRunning, cueWanted { startCue(devs) }
        if !cueWas, cueOutput.isRunning, let u = cueOutput.deviceUID, let d = devs.first(where: { $0.uid == u }) { pageNote("Headphones on \(d.name)") }
        let cued = msSince(t0)
        // the main output somewhere else now: said, so the sound moving (or stopping on speakers you didn't expect) isn't a mystery
        let now = (mixerOn ? mixer : nil)?.outputName(in: devs) ?? deck.outputName(in: devs)
        if let now, let was = lastOutputName, now != was {
            let chosenGone = mainOutputUID.map { u in !devs.contains { $0.uid == u } } ?? false
            pageNote(chosenGone ? "\(mainOutputName ?? "Your chosen output") isn't connected: playing on \(now) until it's back" : "Sound now on \(now)")
            djLog("main output now on %@%@", now, chosenGone ? " (the chosen one isn't connected)" : "")
        }
        lastOutputName = now
        emitDevices(devs)
        djLog("outputs changed: %d devices, default %@; listing %d ms, routing %d ms, headphones %d ms, page %d ms",
              devs.count, defaultOutputDevice(in: devs)?.name ?? "none", listed, routed - listed, cued - routed, msSince(t0) - cued)
    }

    /// About once a second (the app's tick): an output whose audio stopped coming while its engine says it runs is
    /// started again (OutputHeartbeat), then everything is put right as after a device change.
    func checkOutputs() {
        guard -outputCheckAt.timeIntervalSinceNow >= 1 else { return }
        outputCheckAt = Date()
        let a = deck.checkOutput(), b = mixer.checkOutput(), c = cueOutput.checkOutput()
        if a || b || c { outputsChanged() }
    }

    /// A short note on the page (the mode pages' toast, from SettingsOverlay.swift).
    func pageNote(_ text: String) {
        guard let s = jsonText(text) else { return }
        web.evaluateJavaScript("window.__settingsToast && window.__settingsToast(\(s))")
    }

    /// The device list to the page. `devs`: a list already made this pass (nil: list them now).
    func emitDevices(_ devs: [OutputDevice]? = nil) {
        let devs = devs ?? listOutputDevices()
        let playing = (mixerOn ? mixer : nil)?.outputName(in: devs) ?? deck.outputName(in: devs)
        if lastOutputName == nil { lastOutputName = playing }   // (where it starts: a later move is said)
        let list = devs.filter { !$0.name.isEmpty }.map { ["uid": $0.uid, "name": $0.name, "bluetooth": $0.isBluetooth] as [String: Any] }
        // (cuePair: the controller's own headphone outputs, the S3's 3-4; mainName: the chosen device's name, for
        // when it isn't connected; playing: where the main output is now)
        emitADJ("devices", ["list": list, "main": mainOutputUID ?? "", "cue": cueOutputUID ?? "", "cueRunning": cueOutput.isRunning || mixer.cuePairOn, "cuePair": mixer.cuePairOn,
                            "defaultName": defaultOutputDevice(in: devs)?.name ?? "", "mainName": mainOutputName ?? "",
                            "playing": playing ?? ""])
    }

    /// The headphone ring's health, into the log once a minute while the headphones play (or now).
    func cueLog(force: Bool = false) {
        guard cueOutput.isRunning, force || -cueLogAt.timeIntervalSinceNow > 60 else { return }
        cueLogAt = Date()
        let s = mixer.cueRing.stats
        djLog("headphones: fill %.0f frames (target %d), ratio %.5f, underruns %d, overflows %d", s.fill, s.target, s.ratio, s.underruns, s.overflows)
    }
}
