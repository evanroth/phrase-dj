// Mode switches without a gap (SINGLE ↔ TWO / FOUR DECK ↔ AUTO-MODE): the music keeps playing through the page change.
// Page → app, just before the page navigates:
//   handoff {single: true}        the single player's song carries on
//   handoff {keep: [deck, …]}     these mixer decks carry on (the others stop, as before)
// The next page picks the music up:
//   - dd.init {decks}: kept decks within the page's decks stay as they are (two ↔ four-deck mode: same mixer, nothing moves)
//   - adj.load of the song a kept deck holds: that deck if it's the one asked for; else the song moves to the deck asked
//     for (its audio shared, not decoded again) at the same place, crossfaded; the same from the single player
//   - load (the single player) of the song a kept mixer deck plays: it moves into the single player the same way
// "loaded" then says {kept: true, playing, t, rate}, so the page takes the deck as it is instead of cueing it.
// Music the next page doesn't pick up within 15 s stops.
import AppKit
import DeckEngine

struct PendingHandoff { var single: String?; var keep: Set<Int>; let at: Date }

extension AppDelegate {
    func beginHandoff(_ m: [String: Any]) {
        var h = PendingHandoff(single: nil, keep: [], at: Date())
        if m["single"] as? Bool == true, deck.isPlaying, let u = singleUUID { h.single = u }
        if mixerOn { for d in (m["keep"] as? [NSNumber])?.map(\.intValue) ?? [] where mixer.decks.indices.contains(d) && mixer.decks[d].isPlaying { h.keep.insert(d) } }
        handoff = h.single != nil || !h.keep.isEmpty ? h : nil
        djLog("handoff: single %@, mixer decks %@", h.single ?? "-", h.keep.sorted().map { "\($0 + 1)" }.joined(separator: ","))
        guard handoff != nil else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 15) { [weak self] in
            guard let self, let p = self.handoff, p.at == h.at else { return }
            self.handoff = nil   // not picked up: it stops
            if p.single != nil { self.deck.pause() }
            for d in p.keep { self.mixer.decks[d].stop() }
            djLog("handoff: not picked up, stopped")
        }
    }

    /// A page's dd.init: the kept decks among its own are its now (the rest stay kept for an adj.load to move).
    func claimKept(below n: Int) -> Set<Int> {
        guard var h = handoff else { return [] }
        let mine = h.keep.filter { $0 < n }
        h.keep.subtract(mine); handoff = h.keep.isEmpty && h.single == nil ? nil : h
        return mine
    }

    /// adj.load {deck d, uuid}: the song is already there (kept), or playing on a kept deck or in the single player
    /// (it moves to d). Returns the "loaded" event to send, or nil to load it as usual.
    func adoptOrMove(deck d: Int, uuid: String, beats: [Double]) -> [String: Any]? {
        let mx = activeMixer
        guard exporter == nil else { return nil }
        let dk = mx.decks[d]
        // the single player's song, handed on (first: this deck may still hold it, paused, from before)
        if var h = handoff, h.single == uuid, deck.isPlaying, !dk.isPlaying {
            h.single = nil; handoff = h.keep.isEmpty ? nil : h
            moveSingle(to: d, uuid: uuid, beats: beats)
            return loadedInfo(d, kept: true)
        }
        if adjUUID[d] == uuid && dk.isReady {
            if var h = handoff { h.keep.remove(d); handoff = h.keep.isEmpty && h.single == nil ? nil : h }
            djLog("adj.load deck %d: %@ is already there (%@)", d + 1, uuid, dk.isPlaying ? "playing: carries on" : "paused")
            return loadedInfo(d, kept: true)
        }
        guard !dk.isPlaying else { return nil }
        if var h = handoff, let k = h.keep.first(where: { $0 != d && adjUUID[$0] == uuid && mx.decks[$0].isPlaying }) {
            h.keep.remove(k); handoff = h.keep.isEmpty && h.single == nil ? nil : h
            moveDeck(k, to: d, beats: beats)
            return loadedInfo(d, kept: true)
        }
        return nil
    }

    /// The speed deck d plays at, steadily: tempo-locked (AUTO-MODE, MASHUP), its speed follows the beat grid's small
    /// irregularities moment by moment, so the speed over the whole song (the target tempo over its average tempo)
    /// rather than this moment's; else (a set speed) that.
    func steadyRate(_ d: Int) -> Double {
        let mx = activeMixer, dk = mx.decks[d], b = dk.beatFrames
        guard !mx.manual.load(ordering: .relaxed), d == mx.masterIndex, mx.tempoTarget > 0, b.count > 8 else { return mx.rate(of: d) }
        let avgLocal = 60 * sampleRate * Double(b.count - 1) / max(1, b[b.count - 1] - b[0])
        return mx.tempoTarget / avgLocal
    }

    func loadedInfo(_ d: Int, kept: Bool) -> [String: Any] {
        let dk = activeMixer.decks[d]
        var info: [String: Any] = ["deck": d, "uuid": adjUUID[d] ?? "", "duration": Double(dk.frames) / sampleRate, "stems": dk.audio.stems != nil,
                                   "kept": kept, "playing": dk.isPlaying, "t": Double(dk.position - dk.inputLatency) / sampleRate, "rate": steadyRate(d),
                                   "key": Double(dk.key.music),
                                   // how it sounds: the page that takes it on shows (and keeps) these
                                   "gains": ["V": dk.gains.vocals, "D": dk.gains.drums, "B": dk.gains.otherBass, "BA": dk.parts.bass, "OT": dk.parts.other],
                                   "vol": dk.volume, "eq": dk.eqTargets, "filter": dk.filterTarget]
        if let level = adjLevel[d] { info["lufs"] = level.lufs; info["peakDb"] = 20 * log10(max(1e-9, level.peak)); info["trimDb"] = autoTrimDb(level) }
        if let live = dk.live { info["live"] = live.engine }   // (live stems: the page asks for their lanes so far)
        return info
    }

    /// Crossfade: `fadeIn` comes up to its level and `fadeOut` goes down, once the new one's stretcher has filled
    /// (~120 ms; until then it plays at 0), then the old one stops.
    private func crossfade(in fadeIn: @escaping () -> Void, out fadeOut: @escaping () -> Void, done: @escaping () -> Void) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) {
            fadeIn(); fadeOut()   // both glide (~50 ms)
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { done() }
        }
    }

    /// Mixer deck k's song onto deck d (stopped), at the same place and speed, then k fades out and stops.
    func moveDeck(_ k: Int, to d: Int, beats: [Double]) {
        let mx = mixer, src = mx.decks[k], dst = mx.decks[d], level = adjLevel[k]
        adjLoadSeq[d] += 1; adjCancel[d]?.cancel()
        dst.load(mix: src.audio.mix, stems: src.audio.stems, beats: beats.isEmpty ? src.beats : beats, trim: 0)
        dst.downbeat = src.downbeat; dst.beatsPerBar = src.beatsPerBar
        dst.setKey(.music, src.key.music); dst.setKey(.vocals, src.key.vocals)
        let g = src.gains   // its stems as they were (a MASHUP deck plays some of them)
        dst.setGain(.vocals, g.vocals, rampFrames: 1); dst.setGain(.drums, g.drums, rampFrames: 1); dst.setGain(.otherBass, g.otherBass, rampFrames: 1)
        // and its channel as it was: level, EQ, filter, bass / other (it sounds the same through the move)
        let e = src.eqTargets
        dst.setVolume(src.volume); dst.setEQ(low: e[0], mid: e[1], high: e[2]); dst.setFilter(src.filterTarget)
        dst.setParts(bass: src.parts.bass, other: src.parts.other)
        mx.setPitch(d, mx.rate(of: k))
        adjUUID[d] = adjUUID[k]; adjLevel[d] = level
        dst.seek(frame: src.position); dst.play()
        fadingOut.insert(k)
        crossfade(in: { dst.setTrim(self.trim(level)) }, out: { src.setTrim(0) }, done: {
            src.stop(); src.setTrim(self.trim(level)); self.fadingOut.remove(k)
        })
        djLog("handoff: deck %d → deck %d at %.3f s", k + 1, d + 1, Double(src.position) / sampleRate)
    }

    /// The single player's song onto mixer deck d, where it is as heard, then the single player fades out.
    func moveSingle(to d: Int, uuid: String, beats: [Double]) {
        ensureMixer()
        let mx = mixer, dst = mx.decks[d], level = singleLevel ?? adjLevels[uuid]
        adjLoadSeq[d] += 1; adjCancel[d]?.cancel()
        dst.load(mix: deck.audio.mix, stems: deck.audio.stems, beats: beats, trim: 0)
        adjUUID[d] = uuid; adjLevel[d] = level
        mx.setPitch(d, 1)
        // heard at the speaker now: the single player's position less its latency = the deck's less its own
        let lead = mx.outputLatencySeconds - deck.outputLatencySeconds
        dst.seek(frame: Int(((deck.position + lead) * sampleRate).rounded()) + dst.inputLatency + dst.outputLatency); dst.play()
        let single = deck
        crossfade(in: { dst.setTrim(self.trim(level)) }, out: { single.setTrim(0) }, done: {
            single.pause(); single.setTrim(self.singleTrim(level))
        })
        djLog("handoff: single → deck %d at %.3f s (deck fed to %.3f s)", d + 1, deck.position, Double(dst.position) / sampleRate)
    }

    /// load (the single player): the song plays on a kept mixer deck: it moves into the single player. True if it did.
    func moveToSingle(_ uuid: String) -> Bool {
        guard var h = handoff, let k = h.keep.first(where: { adjUUID[$0] == uuid && mixer.decks[$0].isPlaying }) else { return false }
        h.keep.remove(k); handoff = h.keep.isEmpty && h.single == nil ? nil : h
        let mx = mixer, src = mx.decks[k], level = adjLevel[k] ?? adjLevels[uuid]
        loadSeq += 1; singleCancel?.cancel()
        deck.setAudio(mix: src.audio.mix, stems: src.audio.stems, trim: 0)
        singleUUID = uuid; singleLevel = level
        // where the deck is heard at the speaker now, plus the single player's own latency
        let heard = (Double(src.position - src.inputLatency) - Double(src.outputLatency) * mx.rate(of: k)) / sampleRate - mx.outputLatencySeconds
        deck.seek(heard + deck.outputLatencySeconds); deck.play()
        fadingOut.insert(k)
        let single = deck
        crossfade(in: { single.setTrim(self.singleTrim(level)) }, out: { src.setTrim(0) }, done: {
            src.stop(); src.setTrim(self.trim(level)); self.fadingOut.remove(k)
        })
        emit("loaded", ["duration": deck.duration, "stems": deck.hasStems, "loop": true, "kept": true])
        emit("play")
        if level != nil { emitGain() }
        djLog("handoff: deck %d → single at %.3f s", k + 1, heard)
        return true
    }
}
