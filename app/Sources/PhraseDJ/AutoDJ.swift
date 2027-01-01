// Auto-DJ bridge: the two-deck mixer (DeckEngine.Mixer) driven by the Auto-DJ page (autodj.html).
// Page → app ("engine" handler, cmd "adj.*"):
//   adj.load {deck, uuid, beats, early}     decode the track's 4 stems into a deck (beats = its grid, seconds; early:
//                                           "loaded" once its start is decoded, the rest after: TWO / FOUR DECK)
//   adj.start {deck, frame}                 play that deck alone as master from a frame (stops the one-deck player)
//   adj.schedule {moves: [...]}             timed moves on a deck's clock (see move(_:))
//   adj.pause / adj.resume / adj.stop       freeze the mixer (moves wait) / carry on / stop everything and drop queued moves
//   adj.clear                               drop queued moves (decks keep playing)
//   adj.requeue {frame}                     drop the queued moves from that frame on (an edited plan; no unlock)
//   adj.key {deck, part, semitones}         set a deck's key now (semitones from its own; tempo and grid untouched)
//   adj.gain {deck, group, value}           a stem group's level now (you turning a stem on or off by hand; ~10 ms glide)
//   adj.autogain {on}                       auto gain on/off: each song trimmed to the same loudness (see autoTrim)
//   a move {kind: "key", part: "music"|"vocals"|"all", semitones} changes a deck's key (tempo and grid untouched)
//   half / double tempo: a "cue" move's {mul} (the incoming deck's beats per clock beat: ½, 1 or 2); a "syncMul" move
//   {mul} re-counts a deck in sync against a new master (MASHUP's acapella when the instrumental changes)
//   adj.export.*                            render the set to an MP3 instead (Export.swift)
// MASHUP (mashup.html) drives the same mixer with four decks: 0 / 1 the instrumentals (master and partner, as the
// Auto-DJ's), 2 / 3 the acapellas (sync on: they follow whichever instrumental is master):
//   mash.start {inst, frame, bpm, vocals, continue}   like adj.start, at bpm (the acapella's tempo), its vocals off
//                                                     unless `vocals` (a song carried in from another mode)
//   mash.clear                                        drop queued moves (decks keep playing, the acapellas in sync)
// App → page: window.__adjEvent(name, data): "loaded" {deck, uuid, duration}, "error" {deck, message},
//   "loaded" also carries {lufs, peakDb, trimDb} (the song's loudness and the trim auto gain gives it);
//   "tick" {decks: [{t, playing, uuid}], master, movesDone}
import AppKit
import DeckEngine

extension AppDelegate {
    func handleAutoDJ(_ cmd: String, _ m: [String: Any]) {
        let num = { (k: String) in (m[k] as? NSNumber)?.doubleValue }
        let int = { (k: String) in (m[k] as? NSNumber)?.intValue }
        let mx = activeMixer
        switch cmd {
        case let c where c.hasPrefix("adj.export."):
            handleExport(c, m)
        case "adj.load":
            guard let d = int("deck"), mx.decks.indices.contains(d), let uuid = m["uuid"] as? String,
                  uuid.range(of: "^[0-9a-f]{32}$", options: .regularExpression) != nil else { return }
            let beats = (m["beats"] as? [NSNumber])?.map(\.doubleValue) ?? []
            if let info = adoptOrMove(deck: d, uuid: uuid, beats: beats) { adjLoadSeq[d] += 1; adjCancel[d]?.cancel(); emitADJ("loaded", info); return }
            // early: loaded once its start is decoded (TWO / FOUR DECK, whose page keeps hot cues and jumps out of the
            // rest till it's there); AUTO-MODE and MASHUP bring songs in anywhere in them, and an export renders faster
            // than a song decodes: loaded once all of it is
            adjLoad(deck: d, uuid: uuid, beats: beats, early: m["early"] as? Bool == true && exporter == nil)
        case "adj.livepeaks":   // {deck}: its live stems' lane waveforms so far, all of them (a page that's just opened)
            if let d = int("deck"), mx.decks.indices.contains(d) { emitLivePeaks(deck: d, mx.decks[d], all: true) }
        case "adj.start":
            guard let d = int("deck"), (0...1).contains(d) else { return }
            let (dk, carried) = startMaster(d, mx, m)
            mx.setTempo(bpm: 0)
            // fadeIn: frames for its stems to come up (an emergency change: from where they are, usually 0 on the
            // deck that last went out)
            let fade = max(1, int("fadeIn") ?? 441)
            if !carried { dk.setGain(.vocals, 1, rampFrames: fade); dk.setGain(.drums, 1, rampFrames: fade); dk.setGain(.otherBass, 1, rampFrames: fade) }
            // continue: it's playing already (carried on from another mode): it stays where it is
            if !(m["continue"] as? Bool == true && dk.isPlaying) { dk.seek(frame: int("frame") ?? 0); dk.play() }
            // keep: decks left playing (one echoing out after an emergency change; the page stops it after its tail)
            let spare = Set(((m["keep"] as? [NSNumber]) ?? []).map(\.intValue))
            for k in mx.decks.indices where k != d && !fadingOut.contains(k) && !spare.contains(k) && !mx.decks[k].independent.load(ordering: .relaxed) { mx.decks[k].stop() }
        case "mash.start":
            guard let d = int("inst"), (0...1).contains(d) else { return }
            let (dk, carried) = startMaster(d, mx, m)
            mx.setTempo(bpm: carried ? 0 : (num("bpm") ?? 0))
            if !carried { dk.setGain(.vocals, m["vocals"] as? Bool == true ? 1 : 0, rampFrames: 64); dk.setGain(.drums, 1); dk.setGain(.otherBass, 1) }
            if !(m["continue"] as? Bool == true && dk.isPlaying) { dk.seek(frame: int("frame") ?? 0); dk.play() }
            for k in mx.decks.indices where k != d && !fadingOut.contains(k) && !mx.decks[k].independent.load(ordering: .relaxed) { mx.decks[k].stop() }
            for k in 2..<mx.decks.count { mx.setSync(k, true) }
        case "mash.clear":
            mx.clearMoves(); mx.releaseFollow()
        case "adj.schedule":
            for mv in (m["moves"] as? [[String: Any]]) ?? [] {
                guard let clock = (mv["clock"] as? NSNumber)?.intValue, let frame = (mv["frame"] as? NSNumber)?.intValue,
                      let target = (mv["target"] as? NSNumber)?.intValue, let a = move(mv) else { continue }
                mx.schedule(clock: clock, frame: frame, target: target, a)
            }
        case "adj.key":     // a deck's key now (the incoming deck, before it's heard): {deck, part, semitones}
            guard let d = int("deck"), mx.decks.indices.contains(d) else { return }
            mx.decks[d].setKey(["music": .music, "vocals": .vocals][(m["part"] as? String) ?? ""] ?? .all, Float(num("semitones") ?? 0))
        case "adj.gain":    // by hand: {deck, group "V" | "D" | "B" | "BA" | "OT" (the 4-stem view's bass / other), value 0..1}
            if let d = int("deck"), mx.decks.indices.contains(d), let part = m["group"] as? String, part == "BA" || part == "OT" {
                let v = Float(max(0, min(1, num("value") ?? 1)))
                part == "BA" ? mx.decks[d].setParts(bass: v) : mx.decks[d].setParts(other: v)
                djLog("adj.gain deck %d %@ → %.2f (by hand)", d + 1, part, Double(v)); return
            }
            guard let d = int("deck"), mx.decks.indices.contains(d),
                  let g = (["V": .vocals, "D": .drums, "B": .otherBass] as [String: Group])[(m["group"] as? String) ?? ""] else { return }
            mx.decks[d].setGain(g, Float(max(0, min(1, num("value") ?? 1))), rampFrames: 441)
            djLog("adj.gain deck %d %@ → %.2f (by hand)", d + 1, (m["group"] as? String) ?? "?", num("value") ?? 1)
        case "adj.clear":   // drop the queued transition (a hot cue jump or a loop on the playing deck; the page plans again)
            mx.clearMoves(); mx.unlock()
        case "adj.requeue": // an edited plan: drop the moves from {frame} on (the page sends them again); decks stay locked
            mx.clearMoves(from: int("frame") ?? Int.max)
        case "adj.autogain":
            autoGain = (m["on"] as? Bool) ?? true
            for d in mx.decks.indices { mx.decks[d].setTrim(trim(adjLevel[d])) }   // glides there, mid-song too
            deck.setTrim(singleTrim(singleLevel))
        case "adj.pause":
            mx.paused.store(true, ordering: .sequentiallyConsistent)
        case "adj.resume":
            mx.paused.store(false, ordering: .sequentiallyConsistent)
        case "adj.scratchDeck":   // {deck, on}: AUTO-MODE's scratch deck (Deck.independent): on its own, untouched by the set
            guard let d = int("deck"), mx.decks.indices.contains(d), d >= 2 else { return }
            let on = m["on"] as? Bool == true
            mx.decks[d].independent.store(on, ordering: .releasing); mx.decks[d].matchTempo.store(on, ordering: .releasing)
            if on { mx.setPitch(d, 1); mx.setSync(d, false) } else { mx.decks[d].stop(); mx.setCue(d, false) }
            if on { ensureMixer(); if !cueOutput.isRunning { startCue() } } else if !onTwoDeck { stopCue() }   // (headphones: to cue it)
        case "adj.xfCurve":   // {v 0…1}: the scratch deck's crossfader curve (Settings)
            mx.setCrossfaderCurve(Float(num("v") ?? 1))
        case "adj.raneDeck":   // {rane 0 | 1, deck (engine deck; null: its own)}: the controller's deck plays that one (the scratch deck)
            // (deck -1: none, the other controller deck while the scratch deck is on: its channel the set's, its
            // platter idle, its motor turning while the set plays). Each message changes the scratch mix only for its own controller deck: the page sends both,
            // and the second ("its own") turned off what the first had just turned on, so the scratch deck never had
            // outputs of its own (it played with the set's other deck, under that deck's line fader)
            guard let r = int("rane"), (0...1).contains(r) else { return }
            let raw = int("deck"), d = raw.flatMap { mx.decks.indices.contains($0) ? $0 : nil }
            controllers?.assign(r, deck: raw == -1 ? Controllers.noDeck : d)
            if let d, d >= 2 { mixer.indepPair.store(r, ordering: .releasing) }
            else if mixer.indepPair.load(ordering: .relaxed) == r { mixer.indepPair.store(-1, ordering: .releasing) }
        case "adj.stop":
            mx.paused.store(false, ordering: .sequentiallyConsistent)
            mx.clearMoves(); mx.unlock()
            mx.decks.forEach { if !$0.independent.load(ordering: .relaxed) { $0.stop() } }   // (the scratch deck plays on)
        default: break
        }
    }

    /// adj.start / mash.start: deck `d` alone as master, from a stop (the one-deck player paused, moves dropped, the lock
    /// off). Carried on from another mode, still playing (`continue`), it stays exactly as it sounds (its speed, key,
    /// stems, level, EQ, filter) and is on at exactly the speed it had (until a blend changes the tempo); only the other
    /// decks get flat channels. Returns the deck, and whether it was carried.
    private func startMaster(_ d: Int, _ mx: Mixer, _ m: [String: Any]) -> (Deck, Bool) {
        if exporter == nil { ensureMixer() }   // an export renders silently
        deck.pause()
        mx.paused.store(false, ordering: .sequentiallyConsistent)
        mx.clearMoves(); mx.unlock()
        let carried = m["continue"] as? Bool == true && mx.decks[d].isPlaying
        let keepRate = carried ? mx.rate(of: d) : 1
        if mx.manual.exchange(false, ordering: .sequentiallyConsistent) {   // coming from two-deck mode: flat channels
            for k in mx.decks.indices where !(carried && k == d) { mx.decks[k].resetStrip(); mx.setPitch(k, 1) }
        }
        mx.setMaster(d); mx.setBeatMul(1)
        mx.masterFixedRate.store(keepRate.bitPattern, ordering: .releasing)
        return (mx.decks[d], carried)
    }

    /// One timed move from the page: {kind, ...} → MixAction.
    func move(_ mv: [String: Any]) -> MixAction? {
        let d = { (k: String) in (mv[k] as? NSNumber)?.doubleValue ?? 0 }
        let i = { (k: String) in (mv[k] as? NSNumber)?.intValue ?? 0 }
        let group: Group? = ["V": .vocals, "D": .drums, "B": .otherBass][(mv["group"] as? String) ?? ""]
        switch mv["kind"] as? String {
        case "gain": return group.map { .deck(.gain($0, Float(d("value")), rampFrames: max(1, i("rampFrames")))) }
        case "jump": return .deck(.jump(to: i("to"), fadeIn: max(0, i("fadeIn"))))
        case "loop": return .deck(.loop(start: i("start"), end: i("end")))
        case "loopOff": return .deck(.loopOff)
        case "echoOut": return .deck(.echoOut(group ?? .vocals, delayFrames: i("delayFrames"), feedback: Float(d("feedback")), repeats: max(1, mv["repeats"] == nil ? 8 : i("repeats"))))
        case "sweep": return group.map { .deck(.sweep($0, highPass: (mv["highPass"] as? Bool) ?? false, from: Float(d("from")), to: Float(d("to")),
                                                       frames: max(1, i("frames")), bypassAtEnd: (mv["bypassAtEnd"] as? Bool) ?? false)) }
        case "key": return .deck(.key(["music": .music, "vocals": .vocals][(mv["part"] as? String) ?? ""] ?? .all, Float(d("semitones"))))
        case "stop": return .deck(.stop)
        case "cue": return .cue(beat: d("beat"), atClockBeat: d("atClockBeat"), mul: mv["mul"] == nil ? 1 : d("mul"))
        case "syncMul": return .syncMul(d("mul") > 0 ? d("mul") : 1)
        case "tempoRamp": return .tempoRamp(fromBeat: d("fromBeat"), toBeat: d("toBeat"), bpm0: d("bpm0"), bpm1: d("bpm1"))
        case "setMaster": return .setMaster(bpm: d("bpm"))
        case "unlock": return .unlock
        default: return nil
        }
    }

    /// Auto gain, the way DJ software does it (rekordbox / Serato / Traktor "auto gain", from loudness analysis): every
    /// song is trimmed so its integrated loudness lands on the same target, and the master limiter catches the peaks.
    /// A boost stops where the song's peaks would hit the limiter more than ~3 dB (a quiet, very dynamic song stays
    /// a little quieter rather than getting squashed); cuts go down to -12 dB.
    func autoTrimDb(_ level: (lufs: Double, peak: Double)) -> Double {
        let target = -11.0                                                  // LUFS, before the mixer's headroom
        let room = -1 - 20 * log10(max(1e-9, level.peak * Double(mixer.headroom))) + 3   // dB of boost the peaks allow
        return max(-12, min(target - level.lufs, min(8, max(0, room))))
    }
    /// The single player's trim: the same loudness as the Auto-DJ (whose mixer also takes `headroom` off), so a song
    /// sounds as loud in either. Without auto gain it plays as it is (its limiter still stops clipping).
    func singleTrim(_ level: (lufs: Double, peak: Double)?) -> Float {
        guard autoGain, let level else { return 1 }
        return Float(pow(10, autoTrimDb(level) / 20)) * mixer.headroom
    }
    /// Tell the track page its song's loudness and trim: "gain" {on, lufs, peakDb, trimDb} (trimDb as heard, headroom in).
    func emitGain() {
        var d: [String: Any] = ["on": autoGain]
        if let l = singleLevel {
            d["lufs"] = l.lufs; d["peakDb"] = 20 * log10(max(1e-9, l.peak))
            d["trimDb"] = 20 * log10(Double(singleTrim(l))); d["boostDb"] = autoTrimDb(l)
        }
        emit("gain", d)
    }
    func trim(_ level: (lufs: Double, peak: Double)?) -> Float {
        guard autoGain, let level else { return 1 }
        return Float(pow(10, autoTrimDb(level) / 20))
    }

    /// The mixer the page drives: the export's while one runs, else the live one.
    var activeMixer: Mixer { exporter?.mixer ?? mixer }

    func ensureMixer() {
        guard !mixerOn else { return }
        do { try mixer.startOutput(bufferFrames: 256, volume: AppDelegate.outputVolume, deviceUID: mainOutputUID); mixerOn = true } catch { djLog("mixer output failed: %@", "\(error)") }
        if mixerOn, cueWanted, !cueOutput.isRunning { startCue() }   // (the scratch deck switched on before anything played)
        if mixerOn { controllers?.applyRouting() }   // (a controller with its own mixer: the decks on its outputs)
    }

    func adjLoad(deck d: Int, uuid: String, beats: [Double], early: Bool = false) {
        adjLoadSeq[d] += 1
        let seq = adjLoadSeq[d]
        adjCancel[d]?.cancel()   // the load this one replaces: it stops (or never starts decoding)
        let cancel = DecodeCancel(); adjCancel[d] = cancel
        let ex = exporter   // (an export's load: its songs' live stems separated whole first)
        djLog("adj.load deck %d %@ (load %d)", d, uuid, seq)
        Task {
            do {
                var req = URLRequest(url: URL(string: "\(server)/api/stems/\(uuid)")!); req.timeoutInterval = 10
                let (data, _) = try await URLSession.shared.data(for: req)
                let st = try JSONSerialization.jsonObject(with: data) as? [String: Any] ?? [:]
                // a newer load for this deck came in meanwhile: stop here (decoding it would only take time and memory)
                if await MainActor.run(body: { seq != self.adjLoadSeq[d] }) { djLog("adj.load deck %d: superseded before decoding", d); return }
                djLog("adj.load deck %d: stems %@, decoding", d, (st["state"] as? String) ?? "?")
                // its first seconds decoded, then it's loaded (playable); the rest decodes in the background (silence
                // past what's decoded: the page keeps hot cues and jumps out of it till then). Was all of it first:
                // 1.5 to 2.5 s a song, ~0.15 s now
                var stems: [PCM]? = nil, mix: PCM? = nil
                let prog: ProgressiveDecode
                if st["state"] as? String == "done", let file = st["file"] as? String {
                    prog = try await decodeTracksProgressive(URL(fileURLWithPath: file), only: [1, 2, 3, 4], cancel: cancel)
                    guard prog.tracks.count == 4 else { throw DecodeError.noAudio(URL(fileURLWithPath: file)) }
                    stems = (1...4).map { prog.tracks[$0]! }
                } else if let src = st["source"] as? String {   // no stems: the song's own file, separated as it plays (LiveStems)
                    prog = try await decodeLive(src, engine: st["live"] as? String, cancel: cancel)
                    mix = prog.tracks[0]
                    if let live = mix?.live { stems = live.makeStems(); LiveSeparator.shared.add(live) }
                } else { throw DecodeError.noAudio(URL(fileURLWithPath: "/")) }
                // (loudness: from the STEM file's stems, or the mix: live stems aren't there yet)
                guard let audio = mix.map({ [$0] }) ?? stems else { throw DecodeError.noAudio(URL(fileURLWithPath: "/")) }
                if early { djLog("adj.load deck %d: its start decoded, loading (the rest decoding)", d) }
                else { try await prog.finished.value; djLog("adj.load deck %d: all of it decoded, loading", d) }
                if let ex {
                    if let live = mix?.live { try await separateWhole(live, deck: d, seq: seq, ex: ex, cancel: cancel) }
                    else if stems == nil, let e = st["live"] as? String, e != "off" {   // (decodeLive found no room for them)
                        throw ExportStemsError(description: "no room for live stems for a song without a STEM file (see the log); the export stopped rather than render it without them")
                    }
                }
                let level = await MainActor.run { self.adjLevels[uuid] }   // (measured once per song, from all of it: below)
                await MainActor.run {
                    guard seq == self.adjLoadSeq[d] else { djLog("adj.load deck %d: superseded by a newer load", d); cancel.cancel(); return }
                    let dk = self.activeMixer.decks[d]
                    if dk.isPlaying { djLog("adj.load deck %d: refused, that deck is playing", d); cancel.cancel(); self.emitADJ("error", ["deck": d, "message": "that deck is playing"]); return }
                    self.adjLevel[d] = level
                    // AUTO-DJ and MASHUP (not two-deck mode, where the padlock keeps its setting from song to song): a new
                    // song plays in its own key. A deck handed on from two-deck mode with key lock off kept it off, every
                    // song after on that deck in the wrong key
                    if !self.activeMixer.manual.load(ordering: .relaxed) { self.activeMixer.setKeyLock(d, true) }
                    dk.load(mix: mix, stems: stems, beats: beats, trim: self.trim(level))
                    self.adjUUID[d] = uuid
                    var info: [String: Any] = ["deck": d, "uuid": uuid, "duration": Double(dk.frames) / sampleRate, "stems": stems != nil]
                    if let live = mix?.live { info["live"] = live.engine }
                    if let level {
                        info["lufs"] = level.lufs; info["peakDb"] = 20 * log10(max(1e-9, level.peak))
                        info["trimDb"] = autoTrimDb(level)
                    }
                    self.emitADJ("loaded", info)
                    djLog("adj.load deck %d: loaded (%@)", d, mix?.live != nil ? "live stems, \(mix!.live!.engine)" : stems != nil ? "stems" : "mix")
                }
                try await prog.finished.value
                if early { djLog("adj.load deck %d: all of it decoded", d) }
                // a song not measured before: measured now, from all of it; its trim applied if the deck hasn't started
                // yet (playing, it stays as it is this time: a level change under you would be stranger)
                if level == nil, let lv = await withCheckedContinuation({ c in DispatchQueue.global(qos: .userInitiated).async { c.resume(returning: integratedLoudness(audio)) } }) {
                    await MainActor.run {
                        self.adjLevels[uuid] = lv
                        guard seq == self.adjLoadSeq[d], self.adjUUID[d] == uuid else { return }
                        let dk = self.activeMixer.decks[d]
                        self.adjLevel[d] = lv
                        if !dk.isPlaying { dk.setTrim(self.trim(lv)) }
                        self.emitADJ("level", ["deck": d, "uuid": uuid, "lufs": lv.lufs, "peakDb": 20 * log10(max(1e-9, lv.peak)), "trimDb": self.autoTrimDb(lv), "applied": !dk.isPlaying])
                    }
                }
            } catch is CancellationError {
                djLog("adj.load deck %d: cancelled (a newer load replaced it)", d)   // says nothing to the page: the newer load answers it
            } catch {
                djLog("adj.load deck %d failed: %@", d, "\(error)")
                await MainActor.run {
                    if let ex, error is ExportStemsError { self.failExport(ex, "\(error)") }
                    else { self.emitADJ("error", ["deck": d, "message": "\(error)"]) }
                }
            }
        }
    }

    /// An export: time stands still while a song loads, and it renders far faster than live stems are separated. A
    /// song without a STEM file is separated whole before it's loaded, so no start, jump or loop the plan schedules can
    /// land where only the mix would play. Throws if separation fails, or stops moving (a minute separating; three
    /// loading the model), or the load or the export is cancelled.
    private func separateWhole(_ live: LiveStems, deck d: Int, seq: Int, ex: MixExport, cancel: DecodeCancel) async throws {
        let hold = WholeSong(); live.attach(hold)   // (a stopped deck at its start: the separator works through all of it)
        defer { live.detach(hold) }
        let t0 = Date()
        var progress = -1.0, since = Date()
        djLog("adj.load deck %d: export, separating its live stems (%@) before loading", d, live.engine)
        while live.done < 1 {
            if cancel.isCancelled { throw CancellationError() }
            if await MainActor.run(body: { seq != self.adjLoadSeq[d] || self.exporter !== ex }) { throw CancellationError() }
            if let why = live.failure { throw ExportStemsError(description: "live stems failed for a song without a STEM file (\(why)); the export stopped rather than render it without them") }
            if live.done != progress { progress = live.done; since = Date() }
            else if -since.timeIntervalSinceNow > (live.state == "separating" ? 60 : 180) {
                throw ExportStemsError(description: String(format: "live stems stopped coming (%.0f %% of a song separated, %@); the export stopped rather than render it without them", live.done * 100, live.state))
            }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        djLog("adj.load deck %d: live stems separated in %.1f s", d, -t0.timeIntervalSinceNow)
    }

    /// (separateWhole) where the separator sees a song that isn't on a deck yet: stopped at its start.
    private final class WholeSong: LivePlayhead {
        var liveFrame: Int { 0 }
        var livePlaying: Bool { false }
    }

    /// The live set's playhead report (60 times a second); an export reports after each chunk it renders instead.
    func adjTick() {
        guard mixerOn, exporter == nil else { return }
        // nothing playing, scratched or moved since the last tick: 10 reports a second, not 60 (each is a JSON event
        // the page parses and draws from, on any page, for as long as the app is open)
        var busy = false
        for (i, deck) in mixer.decks.enumerated() {
            let frame = deck.reportFrame
            if frame != adjTickAt[i] || deck.isPlayingOrCoasting || deck.direct != nil { busy = true }
            adjTickAt[i] = frame
        }
        adjIdleTicks = busy ? 0 : adjIdleTicks + 1
        if adjIdleTicks <= 30 || adjIdleTicks % 6 == 0 { adjTick(mixer) }   // (half a second on at full rate: the meters fall)
        controllers?.showPlayState()   // (the Rane's PLAY buttons, and its motors, follow the decks)
        // (the log: a deck let go after PLAY / SYNC under the hand, lined up with the other's beat then: Mixer.alignOnLetGo)
        for (i, dk) in mixer.decks.enumerated() where i < letGoAligns.count {
            let n = dk.letGoAligns.load(ordering: .acquiring)
            guard n != letGoAligns[i] else { continue }
            letGoAligns[i] = n
            let beats = Double(bitPattern: dk.letGoMoved.load(ordering: .relaxed)), ms = beats * dk.beatLength(atFrame: Double(dk.position)) / sampleRate * 1000
            if beats == 0 { djLog("deck %d let go (PLAY / SYNC under the hand): on the beat within 1/16 of a beat, left there (the lock eases it in)", i + 1) }
            else { djLog("deck %d let go (PLAY / SYNC under the hand): onto the other deck's beat, moved %+.2f beats (%+.0f ms)", i + 1, beats, ms) }
        }
    }

    /// mach ticks to milliseconds
    private static let machMsPerTick: Double = { var t = mach_timebase_info_data_t(); mach_timebase_info(&t); return Double(t.numer) / Double(t.denom) / 1e6 }()

    func adjTick(_ mixer: Mixer) {
        let machMs = Self.machMsPerTick
        // the decks the page has: four in four-deck mode and MASHUP, else two (the Auto-DJ's and two-deck mode's)
        // (AUTO-MODE with its scratch deck: that one too)
        let shown = 0..<((onFourDeck && mixer === self.mixer) || onMashup ? mixer.decks.count : mixer.decks.count > 2 && mixer.decks[2].independent.load(ordering: .relaxed) ? 3 : 2)
        let ticks = mach_absolute_time()
        let decks = shown.map { i -> [String: Any] in
            let dk = mixer.decks[i]
            // (v: read directly, scratched or slowing / speeding up: its speed, so the page's waveform moves smoothly)
            // (dec: how much of its song is decoded, in seconds, while the rest still is: the page keeps hot cues and
            // jumps out of what isn't yet) (live: its live stems, how far along: LiveStemsApp.swift)
            var d: [String: Any] = ["t": Double(dk.reportFrame) / sampleRate, "playing": dk.isPlayingOrCoasting, "uuid": adjUUID[i] ?? NSNull(), "v": dk.direct ?? NSNull(),
                                    "dec": dk.decodeComplete ? NSNull() : Double(dk.decodedFrames) / sampleRate]
            // (s: its place at this very moment, `at`, where `t` is the last audio block's: TWO DECK draws from it)
            if mixer === self.mixer, let f = mixer.drawnFrame(i, at: ticks) { d["s"] = f / sampleRate }
            if let l = liveInfo(dk.live, at: dk.position) { d["live"] = l }
            return d
        }
        if mixer === self.mixer { for i in shown { emitLivePeaks(deck: i, mixer.decks[i]) } }   // (the stem lanes as they fill in)
        let peaks = shown.map { mixer.decks[$0].takePeak() }, avgs = shown.map { mixer.decks[$0].takeAverage() }
        let mPeak = mixer.takeMasterPeak()
        if mixer === self.mixer { controllers?.s3?.showMeters(peaks, master: mPeak) }   // (the S3's level meters)
        // lag: how long after the reported place it's heard (the stretcher's output delay and the output device's);
        // the pages draw the playhead that much later, so what's under it is what you hear (× the deck's rate in song time)
        let lag = mixer === self.mixer ? Double(mixer.decks[0].outputLatency) / sampleRate + mixer.outputLatencySeconds : 0
        let lagOut = mixer === self.mixer ? Double(mixer.decks[0].outputLatency) / sampleRate : 0   // (of it: the stretcher's)
        emitADJ("tick", ["decks": decks, "master": mixer.masterIndex, "movesDone": mixer.movesDone.load(ordering: .relaxed), "lag": lag, "lagOut": lagOut,
                         "at": Double(ticks) * machMs,   // (ms)
                         "rates": shown.map { mixer.rate(of: $0) },
                         // each deck's stem levels as the engine has them now (scheduled moves included): the page
                         // draws and judges silence from these, not from its own idea of the plan
                         "gains": shown.map { k -> [Float] in let dk = mixer.decks[k], g = dk.gains, p = dk.parts; return [g.vocals, g.drums, g.otherBass, p.bass, p.other] },
                         "vu": [peaks[0], peaks[1], mPeak, mixer.takeHeadphonePeak()], "dvu": peaks,
                         // the meters' bars (Mixxx's VU: the average level), and the mix before its limiter (the clip light)
                         "davg": avgs, "mavg": mixer.masterAvg.take(), "havg": mixer.hpAvg.take(), "mpre": mixer.takeMasterPrePeak()])
        if mixer === self.mixer { cueLog() }
    }

    func emitADJ(_ name: String, _ d: [String: Any]) {
        guard let js = hookScript("__adjEvent", name, d) else { if name != "tick" { djLog("emit %@: not JSON", name) }; return }
        if name == "tick" { web.evaluateJavaScript(js); return }
        web.evaluateJavaScript(js) { _, err in
            if let err { djLog("emit %@ failed: %@", name, "\(err)") }
        }
    }
}
