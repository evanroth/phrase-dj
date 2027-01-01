// Offline measurements for the two-deck mixer (Auto-DJ stage 1). No audio output; nothing is written.
//   mixcheck <grid.json>
import AVFoundation
import DeckEngine
import Foundation
import QuartzCore

setbuf(stdout, nil)
let args = CommandLine.arguments
// mixcheck --load <file.stem.mp4>: decode a deck's stems and measure them the way Phrase DJ loads a song (timings)
// mixcheck --loads <file>...: decode several songs' stems at once, twice over (as quick mode switches do), with timings
if args.count > 2 && args[1] == "--loads" {
    let files = Array(args.dropFirst(2)), t0 = Date()
    let mx = Mixer()
    if ProcessInfo.processInfo.environment["WITH_OUTPUT"] != nil { try mx.startOutput(bufferFrames: 256); mx.manual.store(true, ordering: .relaxed); print("mixer output on") }
    for round in 1...2 {
        try await withThrowingTaskGroup(of: (String, Int, Double).self) { g in
            for f in files { g.addTask { let s = Date(); let tr = try await decodeTracks(URL(fileURLWithPath: f), only: [1, 2, 3, 4]); return (f, tr.count, -s.timeIntervalSinceNow) } }
            var k = 0
            for try await (f, n, dt) in g {
                print(String(format: "round %d: %d tracks in %.2f s · %@", round, n, dt, (f as NSString).lastPathComponent))
                if round == 1 && k < 2 && ProcessInfo.processInfo.environment["WITH_OUTPUT"] != nil {   // load it on a deck, as the app does
                    let tr = try await decodeTracks(URL(fileURLWithPath: f), only: [1, 2, 3, 4]); mx.decks[k].load(mix: nil, stems: (1...4).map { tr[$0]! }, beats: [0, 0.5, 1]); k += 1
                }
            }
        }
    }
    print(String(format: "all done in %.2f s", -t0.timeIntervalSinceNow)); exit(0)
}
if args.count > 2 && args[1] == "--load" {
    let t0 = Date()
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    print(String(format: "decoded %d tracks in %.2f s", tr.count, -t0.timeIntervalSinceNow))
    let st = (1...4).compactMap { tr[$0] }, t1 = Date()
    if let l = integratedLoudness(st) { print(String(format: "loudness %.1f LUFS, peak %.2f, in %.2f s", l.lufs, l.peak, -t1.timeIntervalSinceNow)) } else { print("loudness: none") }
    exit(0)
}
// mixcheck --latency: how far behind the engine's place the sound is (the stretcher's delays, the output device's)
// mixcheck --gridclick: Grid mode's click. A silent track, clicks on a grid: each must start on its exact frame, the 1 of
// each bar louder, none while paused or after they're turned off, and a seek must land on the right ones.
if args.count > 1 && args[1] == "--gridclick" {
    let sr = sampleRate, N = Int(10 * sr), blk = 256
    let dk = DeckEngine()
    dk.setAudio(mix: PCM([Float](repeating: 0, count: 2 * N)), stems: nil)
    let grid = (0..<16).map { 0.5 + Double($0) * 0.5 }
    dk.setClicks(beats: grid, fd: 1, beatsPerBar: 4)
    let l = UnsafeMutablePointer<Float>.allocate(capacity: blk), r = UnsafeMutablePointer<Float>.allocate(capacity: blk)
    func run(_ frames: Int) -> [Float] {
        var out = [Float]()
        while out.count < frames { dk.render(frames: blk, left: l, right: r); out += UnsafeBufferPointer(start: l, count: blk) }
        return out
    }
    func onsets(_ a: [Float], base: Int = 0) -> [(Int, Float)] {
        var found = [(Int, Float)](), i = 0
        while i < a.count { if abs(a[i]) > 1e-5 { let w = a[i..<min(a.count, i + 400)].map { abs($0) }.max() ?? 0; found.append((base + i, w)); i += Int(0.2 * sr) } else { i += 1 } }
        return found
    }
    var ok = true
    func expect(_ what: String, _ v: Bool) { print((v ? "ok   " : "FAIL ") + what); if !v { ok = false } }
    expect("paused: silent", { let a = run(blk * 4); return a.allSatisfy { $0 == 0 } }())
    dk.play()
    let on = onsets(run(Int(8.8 * sr)))
    expect("16 clicks heard (\(on.count))", on.count == 16)
    expect("each within a frame of its beat", zip(on, grid).allSatisfy { abs($0.0 - Int(($1 * sr).rounded())) <= 1 })
    expect("the 1 of each bar is louder", on.enumerated().allSatisfy { i, c in ((i - 1) % 4 + 4) % 4 == 0 ? c.1 > 0.3 : c.1 < 0.3 })
    dk.seek(2.25)
    let s = onsets(run(Int(0.4 * sr)))
    expect("after a seek: the next beat, on its frame", s.count == 1 && abs(s[0].0 - Int(0.25 * sr)) <= blk)
    dk.setClicks(beats: nil); dk.seek(1)
    expect("off: silent", { let a = run(Int(sr)); return a.allSatisfy { $0 == 0 } }())
    print(ok ? "All passed" : "FAILED")
    exit(ok ? 0 : 1)
}
if args.count > 1 && args[1] == "--latency" {
    let mx = Mixer(), d = mx.decks[0]
    print(String(format: "stretcher: input %d frames (%.1f ms), output %d frames (%.1f ms)", d.inputLatency, Double(d.inputLatency) / sampleRate * 1000, d.outputLatency, Double(d.outputLatency) / sampleRate * 1000))
    try mx.startOutput(bufferFrames: 256)
    print(String(format: "output device (default): %.1f ms (presentation latency + the 256-frame buffer)", mx.outputLatencySeconds * 1000))
    exit(0)
}
// mixcheck --scratchrelease <file.stem.mp4>: drag the record and let go, as the pages do (the hand's moves on their own
// clock, then dd.scratch off · dd.seek · dd.play, or a throw), on AUTO-MODE's scratch deck (independent, at the set's
// tempo) and on a two-deck deck: the deck's level in 20 ms windows after the release, against it playing on untouched
// mixcheck --preroll <file.stem.mp4>: a jog wheel pulls a playing deck back past the song's start (as the platter does:
// scratch on, the hand's path, scratch off with the deck still playing). It should report places before 0, be silent
// there, and play on into the song in time: its sound where the same song played from 0 has it, that much later
if args.count > 2 && args[1] == "--preroll" {
    do {
        let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
        let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }
        let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
        let w = Int(0.005 * sampleRate)
        func onset(_ out: [Float], from: Int) -> Double {   // the first 5 ms over -50 dB from `from` (s after it)
            var i = from
            while i + w <= out.count { var e = 0.0; for j in i..<(i + w) { e += Double(out[j] * out[j]) }
                if 10 * log10(max(1e-12, e / Double(w))) > -50 { return Double(i - from) / sampleRate }; i += w }
            return -1
        }
        func newDeck() -> (Mixer, Deck) {
            let mx = Mixer(deckCount: 2); mx.manual.store(true, ordering: .relaxed)
            let dk = mx.decks[0]; dk.load(mix: nil, stems: stems, beats: beats); return (mx, dk)
        }
        // the song played from its start (as dd.seek to 0, then PLAY)
        var (mx, dk) = newDeck(), out = [Float]()
        func render(_ secs: Double, _ each: ((Double) -> Void)? = nil) {
            var t = 0.0
            while t < secs { each?(t); mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N)); t += Double(N) / sampleRate }
        }
        dk.seek(frame: dk.inputLatency); dk.play(); render(3)
        let ref = onset(out, from: 0)
        print(String(format: "from the start: sound after %.3f s", ref))
        for back in [0.5, 2.0, 8.0] {
            (mx, dk) = newDeck(); out = []
            dk.seek(frame: Int(1.0 * sampleRate) + dk.inputLatency); dk.play(); render(0.5)
            // the hand on the platter: from what's heard, back to `back` s before the start over 0.6 s, then still 0.4 s
            let p0 = Double(dk.heardFrame) / sampleRate, goal = -back
            dk.scratch(true, from: p0 * sampleRate, platter: true)
            let T0 = CACurrentMediaTime(); var sent = 0.0, lowest = Double.infinity, loudBefore = 0, heldBlocks = 0
            let handAt = { (x: Double) -> Double in x < 0.6 ? p0 + (goal - p0) * x / 0.6 : goal }
            let held0 = out.count
            render(1.0) { now in
                while sent <= now + 0.02 && sent <= 1.0 { dk.scratch(to: handAt(sent) * sampleRate, at: T0 + sent); sent += 0.016 }
                let r = Double(dk.reportFrame) / sampleRate; lowest = min(lowest, r)
                if now > 0.75 { heldBlocks += 1 }
            }
            // silent while held still before the start (its last 0.2 s)
            let tail = Int(0.2 * sampleRate)
            for i in stride(from: out.count - tail, to: out.count - w, by: w) { var e = 0.0; for j in i..<(i + w) { e += Double(out[j] * out[j]) }; if 10 * log10(max(1e-12, e / Double(w))) > -50 { loudBefore += 1 } }
            _ = held0
            let atRelease = Double(dk.reportFrame) / sampleRate
            dk.scratch(false)   // (let go: the deck was playing all along, as with the Rane's motor running)
            let rel = out.count; var reports: [Double] = [], back0 = 0
            render(back + 3) { _ in let r = Double(dk.reportFrame) / sampleRate; if let l = reports.last, r < l - 1e-6 { back0 += 1 }; reports.append(r) }
            let snd = onset(out, from: rel), cross = reports.firstIndex { $0 >= 0 }.map { Double($0 * N) / sampleRate } ?? -1
            print(String(format: "pulled back to %.1f s before the start: lowest report %.3f s · at release %.3f s · %d loud 5 ms windows while held before 0 · after release: reports crossed 0 at %.3f s, sound at %.3f s (expected %.3f) · reports going backwards %d · playing %@",
                         back, lowest, atRelease, loudBefore, cross, snd, -atRelease + ref, back0, "\(dk.isPlaying)"))
        }
    }
    exit(0)
}
if args.count > 2 && args[1] == "--scratchrelease" {
    do {
        let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
        let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }
        let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
        // the hand ends moving at `endSpeed` (× the record's speed) for 0.3 s; the page decides as it does: faster than
        // 2.5× a throw (coasts), else dd.scratch off · dd.seek (where the hand is) · dd.play
        func run(_ label: String, scratchDeck: Bool, endSpeed: Double) {
            let throwIt = abs(endSpeed) > 2.5
            let mx = Mixer(deckCount: 4), k = scratchDeck ? 2 : 1, dk = mx.decks[k]
            mx.decks[0].load(mix: nil, stems: stems, beats: beats.map { $0 * 1.04 }); mx.decks[0].setVolume(0)   // the set, silent, at another tempo
            dk.load(mix: nil, stems: stems, beats: beats)
            mx.setMaster(0)
            if scratchDeck { dk.independent.store(true, ordering: .relaxed); dk.matchTempo.store(true, ordering: .relaxed); mx.setPitch(k, 1) }
            else { mx.manual.store(true, ordering: .relaxed) }
            mx.decks[0].seek(frame: Int(30 * sampleRate)); mx.decks[0].play()
            dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); dk.play()
            var t = 0.0, out = [Float](), marks: [(String, Int)] = []
            func render(_ secs: Double, _ each: ((Double) -> Void)? = nil) {
                let end = t + secs
                while t < end { each?(t); mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N)); t += Double(N) / sampleRate }
            }
            render(1.0)
            // take hold (the page: dd.pause, then dd.scratch on at what's shown)
            let shown = { Double(dk.heardFrame) / sampleRate }
            let p0 = shown(); dk.stop(); dk.scratch(true, from: p0 * sampleRate)
            let T0 = CACurrentMediaTime(), g0 = t
            // the hand: still 0.2 s, back and forth twice (0.5 s each way in 0.25 s), then still 0.15 s, or (a throw)
            // moving on at the record's speed for 0.3 s
            func handAt(_ x: Double) -> Double {
                if x < 0.2 { return p0 }
                let y = x - 0.2
                if y < 1.0 { let ph = y.truncatingRemainder(dividingBy: 0.5); return p0 - (ph < 0.25 ? ph / 0.25 : 1 - (ph - 0.25) / 0.25) * 0.5 }
                return p0 + (y - 1.0) * endSpeed
            }
            let holdFor = 1.5
            var sent = 0.0
            render(holdFor) { now in
                while sent <= now - g0 + 0.02 && sent <= holdFor { dk.scratch(to: handAt(sent) * sampleRate, at: T0 + sent); sent += 0.016 }
            }
            let rel = out.count, heldAt = handAt(holdFor)
            marks.append(("release", rel))
            if throwIt { dk.scratch(false, coast: true, play: true) }
            else { dk.scratch(false); dk.seek(frame: Int((heldAt * sampleRate).rounded()) + dk.inputLatency); dk.play() }
            render(2.0)
            let w = Int(0.02 * sampleRate)
            let db = { (i: Int) -> Double in var s = 0.0; for j in i..<min(out.count, i + w) { s += Double(out[j] * out[j]) }; return 10 * log10(max(1e-12, s / Double(w))) }
            let before = (0..<10).map { db(rel - (20 - $0) * w) }.reduce(0, +) / 10
            var line = "", firstSound = -1.0, gaps = 0
            for i in 0..<75 { let d = db(rel + i * w); if firstSound < 0 && d > -45 { firstSound = Double(i) * 0.02 }; if i > 0 && d < -45 { gaps += 1 }
                line += d < -45 ? "_" : d < before - 12 ? "." : "#" }
            print(String(format: "%@: sound after release in %.2f s · %d silent 20 ms windows in 1.5 s · rate %.3f\n  %@", label, firstSound, gaps, mx.rate(of: k), line))
        }
        for (lbl, sp) in [("let go still        ", 0.0), ("let go at play speed", 1.0), ("let go at 1.6×      ", 1.6), ("thrown at 4×        ", 4.0)] {
            run("scratch deck, " + lbl, scratchDeck: true, endSpeed: sp)
            run("two deck,     " + lbl, scratchDeck: false, endSpeed: sp)
        }
    }
    exit(0)
}
// mixcheck --handoff <file.stem.mp4>: scratching a stopped deck, then PLAY (and the like): where the sound carries on
// from, against where it should (where the record was let go, the cue), and where the pages draw the waveform before
// and after (the report: stopped drawn as it is, playing less the stretcher's delay; the device's delay left out).
// The hand's frames as the pages and controllers send them: heard frames, from heardFrame when it took hold.
if args.count > 2 && args[1] == "--handoff" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    func src(_ f: Int) -> Float { var v: Float = 0; for p in stems where f >= 0 && f < p.frames { v += p.data[2 * f] }; return v }
    var fails = 0
    let startAt = args.count > 3 ? Double(args[3]) ?? 60 : 60   // (where the deck stands first, s: near the start, a scratch goes back before it)
    // (the last two: PLAY / STOP pressed under the hand with Settings' vinyl start / stop on: the record moves only as
    // the hand moves it; let go, the deck plays on from there, or rests there)
    let ways = ["platter, let go, then PLAY", "PLAY with the hand on the platter", "mouse, let go, then PLAY", "scratched, CUE, then PLAY", "paused, then PLAY (no scratch)", "beat jump while stopped, PLAY",
                "vinyl start, the hand on the platter", "playing, vinyl STOP under the hand, PLAY"]
    for scratchDeck in [false, true] {
        for way in ways {
            let mx = Mixer(deckCount: 4), k = scratchDeck ? 2 : 1, dk = mx.decks[k]
            mx.decks[0].load(mix: nil, stems: stems, beats: beats); mx.decks[0].setVolume(0); mx.setMaster(0)
            dk.load(mix: nil, stems: stems, beats: beats)
            if scratchDeck { dk.independent.store(true, ordering: .relaxed); mx.setPitch(k, 1) } else { mx.manual.store(true, ordering: .relaxed) }
            let inL = dk.inputLatency, outL = dk.outputLatency, platter = way.contains("platter")
            dk.seek(frame: Int(startAt * sampleRate) + inL)
            var out = [Float]()
            func render(_ secs: Double, _ each: (() -> Void)? = nil) { for _ in 0..<Int(secs * sampleRate) / N { each?(); mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N)) } }
            let drawn = { () -> Double in Double(dk.reportFrame - (dk.isPlayingOrCoasting || dk.direct != nil ? outL : 0)) / sampleRate }
            render(0.2)
            var expect = 0.0, drawnBefore = 0.0, playIdx = 0, startIdx = 0, drawnStopped = 0.0, playedOn = false
            // PLAY as TWO DECK's dd.play does (from a stop, not lined up with another deck: primed); drawn just before
            func pressPlay() { drawnStopped = drawn(); playIdx = out.count; startIdx = playIdx; dk.play(primed: true) }
            if way.hasPrefix("paused") {
                dk.play(); render(1.0); drawnBefore = drawn(); dk.stop()   // (drawn as it stopped: playing, less the delay)
                render(0.01); expect = Double(dk.heardFrame) / sampleRate
                render(0.3); pressPlay()
            } else if way.hasPrefix("beat jump") {
                let at = Double(dk.heardFrame) / sampleRate
                // (dd.beatJump on a stopped deck, 4 beats: as TwoDeck.swift does it)
                let p = Double(dk.heardFrame), to = Int(dk.frameAt(beat: dk.beatAt(frame: p) + 4).rounded()); dk.seek(frame: to + inL)
                expect = Double(to) / sampleRate; drawnBefore = at + (expect - at)
                render(0.1); pressPlay()
            } else {
                if way.hasPrefix("playing") { dk.play(primed: true); render(0.5) }   // (the hand takes a playing record)
                // the hand: from what's heard, back 0.4 s and forward again over 0.6 s, then still
                let shownAt = Double(dk.heardFrame) / sampleRate
                dk.scratch(true, from: shownAt * sampleRate, platter: platter)
                let T0 = CACurrentMediaTime(); var x = 0.0
                func hand(_ x: Double) -> Double { x < 0.3 ? shownAt - x / 0.3 * 0.4 : x < 0.6 ? shownAt - 0.4 + (x - 0.3) / 0.3 * 0.3 : shownAt - 0.1 }
                render(1.2) { while x <= Double(out.count) / sampleRate - 0.2 + 0.01 && x < 1.2 { dk.scratch(to: hand(x) * sampleRate, at: T0 + x); x += platter ? 0.0005 : 0.016 } }
                expect = Double(dk.position - inL - outL) / sampleRate   // (where the record is)
                drawnBefore = drawn()
                switch way {
                case "platter, let go, then PLAY": dk.scratch(false); render(0.3); pressPlay()
                case "PLAY with the hand on the platter": drawnStopped = drawnBefore; playIdx = out.count; dk.play(primed: true); render(0.02); startIdx = out.count; dk.scratch(false)
                case "vinyl start, the hand on the platter":   // (TWO DECK's dd.play with a start time: spinUp)
                    drawnStopped = drawnBefore; playIdx = out.count; dk.spinUp(1.0); render(0.02); startIdx = out.count; dk.scratch(false)
                case "playing, vinyl STOP under the hand, PLAY":   // (dd.pause with a stop time: brake)
                    dk.brake(0.5); render(0.05); dk.scratch(false); render(0.3); playedOn = dk.isPlayingOrCoasting
                    if playedOn { dk.stop(); render(0.05) }   // (so PLAY below starts it: where it got to, for the report)
                    pressPlay()
                case "mouse, let go, then PLAY":
                    dk.scratch(false); dk.seek(frame: Int((hand(1.2) * sampleRate).rounded()) + inL); render(0.3); pressPlay()
                default:   // CUE (back to 50 s) after letting go
                    dk.scratch(false); render(0.05); dk.seek(frame: Int(50 * sampleRate) + inL); expect = 50; drawnBefore = 50
                    render(0.3); pressPlay()
                }
            }
            var reports: [(Int, Double)] = []
            render(0.6) { reports.append((out.count, drawn())) }
            var on = startIdx; while on < out.count && abs(out[on]) < 1e-4 { on += 1 }
            guard on + 1024 + 4096 + Int(0.3 * sampleRate) < out.count else {   // (it never started)
                fails += 1; print("\(scratchDeck ? "scratch deck" : "TWO DECK    ") · \(way.padding(toLength: 42, withPad: " ", startingAt: 0)): silent after PLAY — WRONG"); continue
            }
            let a = on + 1024, n = 4096, c0 = Int(expect * sampleRate) + (a - startIdx), span = Int(0.3 * sampleRate)
            var best = (lag: 0, c: -2.0)
            for lag in stride(from: -span, through: span, by: 1) {
                var ab = 0.0, aa = 0.0, bb = 0.0
                for i in stride(from: 0, to: n, by: 2) { let u = Double(out[a + i]), v = Double(src(c0 + lag + i)); ab += u * v; aa += u * u; bb += v * v }
                let c = ab / max(1e-12, (aa * bb).squareRoot()); if c > best.c { best = (lag, c) }
            }
            let heardFrom = (Double(c0 + best.lag) - Double(a - on)) / sampleRate, gap = Double(on - startIdx) / sampleRate
            let dp = reports.first { $0.0 >= startIdx + Int(0.3 * sampleRate) }!, heardThen = heardFrom + Double(dp.0 - on) / sampleRate
            let skip = (heardFrom - expect) * 1000, vis1 = (drawnStopped - drawnBefore) * 1000, vis2 = (dp.1 - heardThen) * 1000
            let ok = abs(skip) < 3 && abs(vis1) < 3 && abs(vis2) < 3 && best.c > 0.9 && !playedOn
            if !ok { fails += 1 }
            print(String(format: "%@ · %@: sound %+.1f ms from where it should (after %.0f ms, match %.2f) · drawn: stopped %+.1f ms, playing %+.1f ms%@ — %@",
                         scratchDeck ? "scratch deck" : "TWO DECK    ", way.padding(toLength: 42, withPad: " ", startingAt: 0), skip, gap * 1000, best.c, vis1, vis2,
                         playedOn ? " · played on once let go (STOP lost)" : "", ok ? "OK" : "JUMP"))
        }
    }
    print(String(format: "(the stretcher's delays: in %.1f ms, out %.1f ms)", Double(Mixer(deckCount: 1).decks[0].inputLatency) / sampleRate * 1000, Double(Mixer(deckCount: 1).decks[0].outputLatency) / sampleRate * 1000))
    exit(fails == 0 ? 0 : 1)
}
// mixcheck --platter <file.stem.mp4>: a controller's platter (the Rane: ~2000 moves a second, each timed) scratching
// a two-deck deck, as Controllers.swift sends it, with the platter's tight following and without (the page's): how far
// behind the hand the record plays, and how far it strays; then a song loaded mid-scratch (the deck must stay put)
if args.count > 2 && args[1] == "--platter" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    for platter in [false, true] {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
        let p0 = Double(dk.frames) / sampleRate / 2
        dk.seek(frame: Int(p0 * sampleRate) + dk.inputLatency)
        mx.render(frames: N, left: L, right: R)
        dk.scratch(true, from: p0 * sampleRate, platter: platter)
        let T0 = CACurrentMediaTime()
        // the hand: back and forth, 0.25 s of audio each way, 4 times a second (peak ~6× speed)
        func handAt(_ x: Double) -> Double { p0 + 0.25 * sin(2 * .pi * 4 * x) }
        var t = 0.0, sent = 0.0, heard: [(Double, Double)] = []
        while t < 2.0 {
            // the moves that have come by now (the MIDI thread: as they happen, one per count, ~0.5 ms apart)
            while sent <= t { dk.scratch(to: handAt(sent) * sampleRate, at: T0 + sent); sent += 0.0005 }
            mx.render(frames: N, left: L, right: R); t += Double(N) / sampleRate
            heard.append((t, Double(dk.position - dk.inputLatency - dk.outputLatency) / sampleRate))
        }
        // the lag: the delay that best lines the record up with the hand (after the first 0.3 s)
        var best = (lag: 0.0, err: Double.infinity)
        for ms in 0...200 {
            let lag = Double(ms) / 1000
            let err = heard.filter { $0.0 > 0.3 }.map { abs($0.1 - handAt($0.0 - lag)) }.reduce(0, +) / Double(heard.count)
            if err < best.err { best = (lag, err) }
        }
        let worst = heard.filter { $0.0 > 0.3 }.map { abs($0.1 - handAt($0.0 - best.lag)) }.max() ?? 0
        print(String(format: "%@: the record plays %.0f ms behind the hand · strays from its path by %.1f ms on average, %.1f ms at most",
                     platter ? "platter (tight)  " : "page's following ", best.lag * 1000, best.err * 1000, worst * 1000))
    }
    // a song loaded while the hand is on the record: the deck stays where the new song starts (it used to race to
    // where the hand had been in the old one)
    do {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
        dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); mx.render(frames: N, left: L, right: R)
        dk.scratch(true, from: 60 * sampleRate, platter: true)
        let T0 = CACurrentMediaTime(); var t = 0.0
        while t < 0.3 { dk.scratch(to: (60 + t) * sampleRate, at: T0 + t); mx.render(frames: N, left: L, right: R); t += Double(N) / sampleRate }
        dk.load(mix: nil, stems: stems, beats: beats)   // (the hand's moves stop: Controllers starts over with the new song)
        for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        let at = Double(dk.position) / sampleRate
        print(String(format: "loaded mid-scratch: after 1 s the deck is at %.2f s, playing %@ — %@", at, "\(dk.isPlaying)", at < 1 && !dk.isPlaying ? "OK" : "WRONG"))
    }
    exit(0)
}
// mixcheck --platterstart <file.stem.mp4>: PLAY from a stop on a Rane deck, as TWO DECK's dd.play and Controllers do
// it: the deck holds the record where it stands (hold(at:)) just before it starts, follows the platter as the motor
// takes it up to speed (still 20 ms, then a straight ramp to full speed over 0.15 s), and lets go at 95% of it. Where
// it's heard and drawn must never step back or jump (at the hold, through the ramp, at the let-go); after, the sound
// carries on from where the record took it. The ground lost against an instant start, as Controllers works it out
// (it learns it), against what's measured. Synced to a playing deck: lined up under the hold that far on (align's
// lead), it must be on the master's beat once up to speed.
if args.count > 2 && args[1] == "--platterstart" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    func src(_ f: Int) -> Float { var v: Float = 0; for p in stems where f >= 0 && f < p.frames { v += p.data[2 * f] }; return v }
    let d0 = 0.02, T = 0.15, letAt = d0 + 0.95 * T   // (the record still, the ramp, the let-go at 95%)
    func travel(_ x: Double) -> Double { x < d0 ? 0 : x < d0 + T ? 0.5 * (x - d0) * (x - d0) / T : 0.5 * T + (x - d0 - T) }   // seconds of the song
    // Controllers' estimate of the ground lost (Controllers.swift, the start hold's let-go): what it learns and lines up by
    let formula = letAt - travel(letAt) + Deck.platterDelay + 2 * Deck.platterSoft
    var fails = 0
    for synced in [false, true] {
        for useLead in synced ? [false, true] : [false] {
            let mx = Mixer(deckCount: 2), dk = mx.decks[1], ms = mx.decks[0]
            mx.manual.store(true, ordering: .relaxed)
            ms.load(mix: nil, stems: stems, beats: beats); dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
            ms.setVolume(0)   // (only the held deck in the output)
            if synced { ms.seek(frame: Int(40.1 * sampleRate) + ms.inputLatency); ms.play(primed: true); mx.setSync(1, true) }
            dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency)
            var out: [Float] = [], heard: [Double] = [], drawn: [Double] = []
            let outL = dk.outputLatency
            func block() {
                mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N))
                heard.append(Double(dk.heardFrame) / sampleRate)
                drawn.append(Double(dk.reportFrame - (dk.isPlayingOrCoasting || dk.direct != nil ? outL : 0)) / sampleRate)
            }
            for _ in 0..<Int(0.3 * sampleRate) / N { block() }
            // PLAY: hold first (holdForStart), then dd.play's line-up and play, before the audio thread runs
            let h = Double(dk.heardFrame), drawnBefore = drawn.last!, T0 = CACurrentMediaTime()
            dk.hold(at: h); dk.scratch(to: h, at: T0)
            if synced { mx.align(1, to: 0, ratio: 1, bars: false, lead: useLead ? Int(formula * sampleRate) : 0) }
            dk.play(primed: !synced)
            let startIdx = heard.count
            var x = 0.0, sent = 0.0
            while x < letAt {
                while sent <= x { dk.scratch(to: h + travel(sent) * sampleRate, at: T0 + sent); sent += 0.0005 }
                block(); x += Double(N) / sampleRate
            }
            let letIdx = heard.count, atLet = heard.last!
            dk.scratch(false)
            // (a synced deck's beat against the master's just after the let-go, before the lock has pulled it in)
            func phase() -> Double { let fh = dk.beatAt(frame: Double(dk.position - dk.inputLatency)), mh = ms.beatAt(frame: Double(ms.position - ms.inputLatency)); return ((fh - mh) - (fh - mh).rounded()) * 0.5 * 1000 }
            var phaseMs = 0.0
            for i in 0..<Int(0.8 * sampleRate) / N { block(); if i == 4 { phaseMs = phase() } }
            // (1) never back, never a jump: each block moves forward, by no more than its length at 1.5× speed
            let step = Double(N) / sampleRate
            var worstBack = 0.0, worstJump = 0.0
            // (synced: from after the first block, where the line-up puts it on the beat, as PLAY on a synced deck always has)
            for i in (synced ? startIdx + 1 : startIdx)..<heard.count {
                let dh = heard[i] - heard[i - 1], dd = drawn[i] - drawn[i - 1]
                worstBack = min(worstBack, dh, dd)
                worstJump = max(worstJump, dh - 1.5 * step, dd - 1.5 * step)
            }
            let atHold = abs(drawn[startIdx] - drawnBefore) * 1000   // (drawn where it stood at PLAY)
            // (2) the sound after the let-go: from where the record was (cross-correlation against the song)
            let a = letIdx * N + 2048, n = 4096, expect = Int((atLet + Double(2048) / sampleRate) * sampleRate)
            var best = (lag: 0, c: -2.0)
            for lag in stride(from: -Int(0.05 * sampleRate), through: Int(0.05 * sampleRate), by: 1) {
                var ab = 0.0, aa = 0.0, bb = 0.0
                for i in stride(from: 0, to: n, by: 2) { let u = Double(out[a + i]), v = Double(src(expect + lag + i)); ab += u * v; aa += u * u; bb += v * v }
                let c = ab / max(1e-12, (aa * bb).squareRoot()); if c > best.c { best = (lag, c) }
            }
            let skip = Double(best.lag) / sampleRate * 1000
            // (3) the ground lost against an instant start (0.5 s after the let-go), and a synced deck's beat against the master's
            let tEnd = Double(heard.count - startIdx) * step, lost = (h / sampleRate + tEnd - heard.last!) * 1000
            let phaseEnd = phase()
            // (synced: the lock nudges its speed for a block or two after the let-go, and its place reads up to ~1 ms back once)
            var ok = worstBack > (synced ? -0.0015 : -0.0005) && worstJump < 0.002 && (synced || atHold < 2) && abs(skip) < 3 && best.c > 0.9 && dk.isPlaying
            if !synced { ok = ok && abs(lost - formula * 1000) < 5 }
            if synced && useLead { ok = ok && abs(phaseMs) < 5 }
            if !ok && !(synced && !useLead) { fails += 1 }
            print(String(format: "%@: drawn at PLAY %+.1f ms from where it stood · steps back %.1f ms, jumps %.1f ms · sound after the let-go %+.1f ms (match %.2f) · %@ — %@",
                         synced ? (useLead ? "synced, lined up with the lead" : "synced, no lead (as before)   ") : "stopped deck, not synced      ",
                         atHold, -worstBack * 1000, worstJump * 1000, skip, best.c,
                         synced ? String(format: "off the master's beat %+.1f ms at the let-go, %+.1f ms 0.8 s on", phaseMs, phaseEnd) : String(format: "%.0f ms behind an instant start (Controllers' estimate %.0f)", lost, formula * 1000),
                         synced && !useLead ? "(for comparison)" : ok ? "OK" : "WRONG"))
        }
    }
    exit(fails == 0 ? 0 : 1)
}
// mixcheck --handplay <file.stem.mp4>: PLAY on a synced, stopped deck while a hand holds its record (the Rane's
// platter, as TWO DECK's dd.play does it): the record must stay where the hand has it (the waveform and the sound don't
// move at PLAY), and only once it's let go is the deck put on the master's beat. Let go well off the beat: moved there at
// the let-go, at once. Let go within 1/16 of a beat: left there, the lock easing it in (no step in the sound). Against
// the old way (lined up at PLAY, under the hand) for comparison.
if args.count > 2 && args[1] == "--handplay" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }   // (120 BPM: a beat is 0.5 s)
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let step = Double(N) / sampleRate
    var fails = 0
    for (name, offBeat, old) in [("let go well off the beat", 0.3, false), ("let go near the beat   ", 0.02, false), ("old: lined up at PLAY   ", 0.3, true)] {
        let mx = Mixer(deckCount: 2), dk = mx.decks[1], ms = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        ms.load(mix: nil, stems: stems, beats: beats); dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
        ms.setVolume(0)
        ms.seek(frame: Int(40.1 * sampleRate) + ms.inputLatency); ms.play(primed: true); mx.setSync(1, true)
        dk.seek(frame: Int(60.37 * sampleRate) + dk.inputLatency)
        var heard: [Double] = [], drawn: [Double] = []
        let outL = dk.outputLatency
        func block() {
            mx.render(frames: N, left: L, right: R)
            heard.append(Double(dk.heardFrame) / sampleRate)
            drawn.append(Double(dk.reportFrame - (dk.isPlayingOrCoasting || dk.direct != nil ? outL : 0)) / sampleRate)
        }
        // (the beat heard against the master's: + ahead, in beats, -0.5 … 0.5)
        func phase() -> Double { let x = dk.beatAt(frame: Double(dk.heardFrame)) - ms.beatAt(frame: Double(ms.heardFrame)); return x - x.rounded() }
        for _ in 0..<Int(0.3 * sampleRate) / N { block() }
        // the hand takes the record and nudges it back and forth a little (cueing), then holds it still
        let h0 = Double(dk.heardFrame), T0 = CACurrentMediaTime()
        dk.scratch(true, from: h0, platter: true)
        var x = 0.0, sent = 0.0, hand = h0
        func handTo(_ until: Double, _ at: (Double) -> Double) {
            while x < until {
                while sent <= x { hand = at(sent); dk.scratch(to: hand, at: T0 + sent); sent += 0.0005 }
                block(); x += step
            }
        }
        handTo(0.4) { h0 + 0.05 * sampleRate * sin(2 * .pi * 2.5 * $0) }
        handTo(0.6) { _ in h0 }
        // PLAY under the hand, as dd.play does it (old: lined up at once, the record moved under the hand)
        let atPlay = heard.count, before = (heard.last!, drawn.last!)
        if let p = mx.alignPartner(1) {
            if old { mx.align(1, to: p.j, ratio: p.ratio, bars: false) } else { mx.alignOnLetGo(1, bars: false) }
        }
        dk.play(primed: !old)
        handTo(0.8) { _ in h0 }   // (still held: 0.2 s)
        let afterPlay = (heard.last!, drawn.last!)
        let movedAtPlay = max(abs(afterPlay.0 - before.0), abs(afterPlay.1 - before.1)) * 1000
        // held on until the beat is `offBeat` away from the master's (the master plays on), then the record turns at
        // the deck's speed (the hand lets the motor take it) and is let go 0.3 s on
        while abs(phase() - (-offBeat)) > 0.012 && x < 2 { handTo(x + step) { _ in h0 } }
        let t1 = x
        handTo(t1 + 0.3) { h0 + max(0, $0 - t1) * sampleRate }
        let offAtLetGo = phase(), letIdx = heard.count
        dk.scratch(false)
        if ProcessInfo.processInfo.environment["TRACE"] != nil {
            for i in (letIdx - 4)..<letIdx { print(String(format: "  before %d: heard %.4f (step %.2f ms)", i - letIdx, heard[i], (heard[i] - heard[i - 1]) * 1000)) }
            for i in 0..<12 { block(); print(String(format: "  block %d: heard %.4f (step %.2f ms) drawn %.4f pos-inLat %.4f · phase %+.1f ms · master heard %.4f · aligns %d", i, heard.last!, (heard.last! - heard[heard.count - 2]) * 1000, drawn.last!, Double(dk.position - dk.inputLatency) / sampleRate, phase() * 500, Double(ms.heardFrame) / sampleRate, dk.letGoAligns.load(ordering: .relaxed))) }
        } else { for _ in 0..<3 { block() } }
        let offJustAfter = phase()
        for _ in 0..<Int(1.0 * sampleRate) / N { block() }
        let offLater = phase()
        // (the sound and the waveform under the hand: each block moves at most its length at 1.5× speed, never back
        // more than the nudging did (± 0.05 s at 2.5 Hz: ~0.8 ms a block), from PLAY to the let-go)
        var worst = 0.0
        for i in (atPlay + 1)..<letIdx { worst = max(worst, abs(heard[i] - heard[i - 1]) - 1.5 * step, abs(drawn[i] - drawn[i - 1]) - 1.5 * step) }
        // (after the let-go: one move at most (well off the beat), none near it)
        var jumpsAfter = 0, biggestAfter = 0.0
        for i in (letIdx + 1)..<heard.count {
            let j = abs(heard[i] - heard[i - 1] - step)
            if j > 0.002 { jumpsAfter += 1 }
            if i > letIdx + 1 { biggestAfter = max(biggestAfter, j) }   // (not counting the let-go block itself)
        }
        let ms_ = { (b: Double) in b * 500 }   // (beats to ms at 120 BPM)
        let near = offBeat < 1.0 / 16
        // (every let-go steps ~6 ms on (the old way too): well off the beat, on it within that once let go; near it,
        // not moved at all (the line-up's own record: 0 beats), the lock easing it in)
        let moved = Double(bitPattern: dk.letGoMoved.load(ordering: .relaxed)), lined = dk.letGoAligns.load(ordering: .relaxed) == 1
        var ok = movedAtPlay < 1 && worst < 0.002 && abs(ms_(offLater)) < 2 && biggestAfter < 0.002
        ok = ok && (old || lined && (near ? moved == 0 && jumpsAfter == 0 : moved != 0 && abs(ms_(offJustAfter)) < 8))
        if !ok && !old { fails += 1 }
        print(String(format: "%@: moved at PLAY %.1f ms (held 0.2 s) · steps under the hand %.1f ms · off the master's beat at the let-go %+.0f ms, just after %+.1f ms, 1 s on %+.1f ms · jumps after the let-go %d — %@",
                     name, movedAtPlay, worst * 1000, ms_(offAtLetGo), ms_(offJustAfter), ms_(offLater), jumpsAfter, old ? "(for comparison)" : ok ? "OK" : "WRONG"))
    }
    exit(fails == 0 ? 0 : 1)
}
// mixcheck --cuepreview <file.stem.mp4>: a hot cue held on a stopped, synced deck, as TWO DECK does it (dd.play primed
// with Mixer.setPhaseFree): heard at once from the cue itself, its beat left where it falls (the tempo follows) while
// held; PLAY latches it and the pad let go (dd.cueUp) puts it on the master's beat then. And the master previewing a cue
// with a synced deck playing: that deck holds its tempo and its place, not chasing the preview's beat.
if args.count > 2 && args[1] == "--cuepreview" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let step = Double(N) / sampleRate
    var fails = 0
    for (name, old, cue) in [("synced deck, cue near the beat", false, 60.37), ("synced deck, cue off the beat ", false, 60.2), ("old: lined up at the press    ", true, 60.37)] {
        let mx = Mixer(deckCount: 2), dk = mx.decks[1], ms = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        ms.load(mix: nil, stems: stems, beats: beats); dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
        ms.seek(frame: Int(40.1 * sampleRate) + ms.inputLatency); ms.play(primed: true); mx.setSync(1, true)
        for _ in 0..<Int(0.3 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        dk.seek(frame: Int(cue * sampleRate) + dk.inputLatency)   // (dd.seek: the cue, as it puts a stopped deck)
        let p = mx.alignPartner(1)!
        if old { mx.align(1, to: p.j, ratio: p.ratio) } else { mx.setPhaseFree(1, true) }
        dk.play(primed: !old)
        var heard: [Double] = []
        func phase() -> Double { let x = dk.beatAt(frame: Double(dk.heardFrame)) - ms.beatAt(frame: Double(ms.heardFrame)); return (x - x.rounded()) * 500 }
        mx.render(frames: N, left: L, right: R); heard.append(Double(dk.heardFrame) / sampleRate)
        let startErr = (heard[0] - step - cue) * 1000, ph0 = phase()
        for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R); heard.append(Double(dk.heardFrame) / sampleRate) }
        let drift = phase() - ph0
        var worst = 0.0
        for i in 1..<heard.count { worst = max(worst, abs(heard[i] - heard[i - 1] - step)) }
        // PLAY latched, then the pad let go (dd.cueUp)
        mx.setPhaseFree(1, false)
        let moved = old ? 0 : mx.align(1, to: p.j, ratio: p.ratio, within: 1.0 / 16)
        for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        let after = phase()
        let ok = abs(startErr) < 2 && abs(drift) < 1 && worst < 0.0005 && abs(after) < 2
        if !ok && !old { fails += 1 }
        print(String(format: "%@: heard from the cue %+.1f ms · off the master's beat %+.0f ms, drifting %+.1f ms over 1 s held · steps %.2f ms · let go: moved %+.2f beats, 1 s on %+.1f ms off the beat — %@",
                     name, startErr, ph0, drift, worst * 1000, moved, after, old ? "(for comparison)" : ok ? "OK" : "WRONG"))
    }
    // the master previewing (it was stopped), a synced deck playing on: that one keeps its tempo and place
    do {
        let mx = Mixer(deckCount: 2), ms = mx.decks[0], fl = mx.decks[1]
        mx.manual.store(true, ordering: .relaxed)
        ms.load(mix: nil, stems: stems, beats: beats); fl.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0); mx.setSync(1, true)
        fl.seek(frame: Int(30 * sampleRate) + fl.inputLatency); fl.play(primed: true)
        for _ in 0..<Int(0.3 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        ms.seek(frame: Int(70.13 * sampleRate) + ms.inputLatency); mx.setPhaseFree(0, true); ms.play(primed: true)
        let f0 = Double(fl.heardFrame) / sampleRate
        for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        let fl1 = Double(fl.heardFrame) / sampleRate, moved = (fl1 - f0 - Double(Int(1.0 * sampleRate) / N) * step) * 1000
        mx.setPhaseFree(0, false)
        let b = mx.align(0, to: 1, ratio: 1, within: 1.0 / 16)
        for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        let x = fl.beatAt(frame: Double(fl.heardFrame)) - ms.beatAt(frame: Double(ms.heardFrame)), after = (x - x.rounded()) * 500
        let ok = abs(moved) < 1 && abs(after) < 2
        if !ok { fails += 1 }
        print(String(format: "master previewing a cue   : the synced deck playing on moved %+.1f ms off its own pace over 1 s · let go: master moved %+.2f beats, 1 s on %+.1f ms off the beat — %@", moved, b, after, ok ? "OK" : "WRONG"))
    }
    exit(fails == 0 ? 0 : 1)
}
// mixcheck --cuejump <file.stem.mp4>: a hot cue pressed on a playing synced deck (Beat lock, 16 beats) a moment after
// the 4-bar line, a moment before it, and a beat after it. Near the line (.jumpInPhase): heard at once from the cue
// moved by that much, and still on the master's beat and bar 1 s on. A beat off: the page leaves it to the next line
// as before (the old way, for comparison: how long a press 40 ms late waited)
if args.count > 2 && args[1] == "--cuejump" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, beats = (0..<2000).map { Double($0) * 0.5 }   // (120 BPM: a beat 500 ms, 16 beats 8 s)
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let cue = 64.0, g = 16   // (the cue on a 4-bar line: beat 128)
    var fails = 0
    for (name, want) in [("pressed 40 ms after the line ", 0.08), ("pressed 40 ms before the line", -0.08), ("pressed 1 beat after the line", 1.0)] {
        let mx = Mixer(deckCount: 2), dk = mx.decks[1], ms = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        ms.load(mix: nil, stems: stems, beats: beats); dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
        ms.seek(frame: Int(40.0 * sampleRate) + ms.inputLatency); ms.play(primed: true)
        dk.seek(frame: Int(100.0 * sampleRate) + dk.inputLatency); dk.play(primed: true); mx.setSync(1, true)
        mx.align(1, to: 0, ratio: 1, bars: true)
        for _ in 0..<Int(0.5 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        // (each deck's place against the other's, beats: on the same beat and bar, it's a whole number of bars)
        func lead() -> Double { dk.beatAt(frame: Double(dk.heardFrame)) - ms.beatAt(frame: Double(ms.heardFrame)) }
        func barOff(_ x: Double) -> Double { let y = x - (x / 4).rounded() * 4; return y * 500 }   // ms off the bar
        // play on until what's heard is `want` beats from deck 1's 16-beat line (to within a block)
        func offNow() -> Double { let x = dk.beatAt(frame: Double(dk.heardFrame)); return x - (x / Double(g)).rounded() * Double(g) }
        var guardN = 0
        while !(offNow() >= want && offNow() < want + 0.02) && guardN < Int(20 * sampleRate) / N { mx.render(frames: N, left: L, right: R); guardN += 1 }
        let pressed = offNow(), before = barOff(lead())   // (by now the lock has had seconds to settle it)
        if abs(pressed) > 0.25 {   // (the page: too far from the line, wait for the next one, as before)
            let ok = dk.inPhase(Int(cue * sampleRate), every: g, base: 0, heard: Double(dk.heardFrame)).off == pressed
            if !ok { fails += 1 }
            print(String(format: "%@: %+.3f beats from the line: past ¼ beat, left to wait for the next line (as before) — %@", name, pressed, ok ? "OK" : "WRONG"))
            continue
        }
        let expect = Double(dk.inPhase(Int(cue * sampleRate), every: g, base: 0, heard: Double(dk.heardFrame)).frame)
        dk.now(.jumpInPhase(to: Int(cue * sampleRate), every: g, base: 0))
        mx.render(frames: N, left: L, right: R)
        let startErr = (Double(dk.heardFrame - N) - expect) / sampleRate * 1000   // (what was heard first, against the cue moved by the press)
        let got = Double(bitPattern: dk.inPhaseOff.load(ordering: .relaxed))
        for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        let after = barOff(lead()), bar = (lead() - (lead() / 4).rounded() * 4)
        let ok = abs(startErr) < 1 && abs(got - pressed) < 0.001 && abs(after - before) < 2 && abs(bar) < 0.01
        if !ok { fails += 1 }
        print(String(format: "%@: %+.3f beats from the line (engine: %+.3f): heard from %.1f ms %@ the cue (%+.2f ms from that), 1 s on %+.1f ms off the master's bar (before: %+.1f) — %@",
                     name, pressed, got, abs(got * 500), got >= 0 ? "into" : "before", startErr, after, before, ok ? "OK" : "WRONG"))
    }
    // the old way: a press 40 ms after the line waited for the next 16-beat line
    do {
        let mx = Mixer(deckCount: 2), dk = mx.decks[1]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: beats); dk.seek(frame: Int(100.04 * sampleRate) + dk.inputLatency); dk.play(primed: true)
        mx.render(frames: N, left: L, right: R)
        let h = Double(dk.heardFrame) / sampleRate, next = (h / 8).rounded(.up) * 8
        print(String(format: "old: pressed %.0f ms after the line: waited %.2f s (to the next 16-beat line) — (for comparison)", (h - 100) * 1000, next - h))
    }
    exit(fails == 0 ? 0 : 1)
}
// mixcheck --scratchcue: a hot cue pressed while the hand holds the record (moveRecord): the record goes there at
// once and the hand carries on scratching from there; nothing waits to play when it's let go; pressed as it's let go,
// it plays on from the cue. Stopped and playing.
if args.count > 1 && args[1] == "--scratchcue" {
    let SR = sampleRate, n = Int(20 * SR), N = 256
    let silent = PCM([Float](repeating: 0, count: 2 * n)), beats = (0..<40).map { Double($0) * 0.5 }
    let L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    var ok = true
    for playing in [false, true] {
        for race in [false, true] {
            let mx = Mixer(deckCount: 2), dk = mx.decks[0]
            mx.manual.store(true, ordering: .relaxed)
            dk.load(mix: nil, stems: [silent, silent, silent, silent], beats: beats); mx.setMaster(0)
            dk.seek(frame: Int(2 * SR) + dk.inputLatency); if playing { dk.play() }
            func render(_ s: Double) { for _ in 0..<max(1, Int(s * SR) / N) { mx.render(frames: N, left: L, right: R) } }
            render(0.1)
            let p0 = Double(dk.heardFrame)
            dk.scratch(true, from: p0, platter: true)
            let T0 = CACurrentMediaTime(); var t = 0.0
            func hand(_ until: Double, _ f: (Double) -> Double) {   // the hand's moves, as the blocks play
                while t < until { dk.scratch(to: f(t), at: T0 + t); mx.render(frames: N, left: L, right: R); t += Double(N) / SR }
            }
            hand(0.2) { _ in p0 }                                // held still
            let cue = 8.0
            var line = ""
            if race {   // pressed as it's let go (before the audio thread took it)
                dk.moveRecord(to: Int(cue * SR)); dk.scratch(false); render(0.3)
                let at = Double(dk.heardFrame) / SR, want = playing ? cue + 0.3 : cue
                let good = abs(at - want) < 0.08
                line = String(format: "pressed as it's let go: at %.2f s (want %.2f)", at, want); if !good { ok = false }
                print(String(format: "%@, %@ — %@", playing ? "playing" : "stopped", line, good ? "OK" : "WRONG")); continue
            }
            dk.moveRecord(to: Int(cue * SR))
            hand(0.3) { _ in p0 }                                // still held: at the cue
            let atCue = Double(dk.heardFrame) / SR
            hand(0.6) { x in p0 + (x - 0.3) / 0.3 * 0.5 * SR }  // the hand moves on half a second: from the cue
            hand(0.75) { _ in p0 + 0.5 * SR }
            let moved = Double(dk.heardFrame) / SR
            dk.scratch(false); render(0.3)
            let after = Double(dk.heardFrame) / SR, wantAfter = playing ? cue + 0.5 + 0.3 : cue + 0.5
            let good = abs(atCue - cue) < 0.02 && abs(moved - (cue + 0.5)) < 0.03 && abs(after - wantAfter) < 0.08
            if !good { ok = false }
            print(String(format: "%@: held at %.2f s, hot cue %.2f s → at %.2f s; hand on 0.5 s → %.2f s; let go, 0.3 s on: %.2f s (want %.2f) — %@",
                         playing ? "playing" : "stopped", p0 / SR, cue, atCue, moved, after, wantAfter, good ? "OK" : "WRONG"))
        }
    }
    exit(ok ? 0 : 1)
}
// mixcheck --brakeseek <file.stem.mp4>: a vinyl stop (0.5 s), and 0.1 s into it the stopped deck is put back at its
// cue point (CUE let go after PLAY stopped a CUE preview): it must rest there, not coast on and stop elsewhere
if args.count > 2 && args[1] == "--brakeseek" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.load(mix: nil, stems: stems, beats: (0..<2000).map { Double($0) * 0.5 }); mx.setMaster(0)
    let cue = 20.0
    dk.seek(frame: Int(cue * sampleRate) + dk.inputLatency); dk.play()
    for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
    dk.brake(0.5)
    for _ in 0..<Int(0.1 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
    dk.stop(); dk.seek(frame: Int(cue * sampleRate) + dk.inputLatency)
    var moved = 0.0, last = dk.position
    for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R); moved += Double(abs(dk.position - last)) / sampleRate; last = dk.position }
    let at = Double(dk.position - dk.inputLatency) / sampleRate
    print(String(format: "after the stop and the jump back: at %.3f s (cue %.3f s), moved %.3f s since, playing %@ — %@",
                 at, cue, moved, "\(dk.isPlaying)", abs(at - cue) < 0.01 && moved < 0.001 && !dk.isPlaying ? "OK" : "WRONG"))
    // STOP, PLAY while it slows, STOP again while it speeds back up (quick presses): it must end stopped, at rest
    dk.seek(frame: Int(cue * sampleRate) + dk.inputLatency); dk.play()
    for _ in 0..<Int(1.0 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
    dk.brake(0.5)
    for _ in 0..<Int(0.15 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
    dk.play()
    for _ in 0..<Int(0.1 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
    dk.brake(0.5)
    for _ in 0..<Int(1.5 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
    let p1 = dk.position
    for _ in 0..<Int(0.5 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
    print(String(format: "STOP, PLAY, STOP quickly: playing %@, moved %.3f s in the last 0.5 s — %@", "\(dk.isPlaying)",
                 Double(dk.position - p1) / sampleRate, !dk.isPlaying && dk.position == p1 ? "OK" : "WRONG"))
    exit(0)
}
// mixcheck --cuestart <file.stem.mp4>: a hot cue played from a stopped deck (as the page does: dd.seek to the cue, then
// dd.play): how long until it's heard, and whether it starts at the cue; with the start primed and without
if args.count > 2 && args[1] == "--cuestart" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    for primed in [false, true] {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: (0..<2000).map { Double($0) * 0.5 }); mx.setMaster(0)
        let cue = Double(dk.frames) / sampleRate / 2
        for _ in 0..<20 { mx.render(frames: N, left: L, right: R) }
        dk.seek(frame: Int(cue * sampleRate) + dk.inputLatency); dk.play(primed: primed)
        var out = [Float]()
        for _ in 0..<Int(0.3 * sampleRate) / N { mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N)) }
        let first = out.firstIndex { abs($0) > 1e-4 } ?? -1
        // where it started: the output against the song's own audio from the cue (best match of the first 20 ms of sound)
        // (normalised cross-correlation of 100 ms of output, from 20 ms after it starts, against the song ±100 ms around)
        let W = Int(0.1 * sampleRate), S = Int(0.1 * sampleRate), c0 = Int(cue * sampleRate), o0 = first + Int(0.02 * sampleRate)
        let song = { (f: Int) -> Float in stems.reduce(0) { $0 + $1.data[2 * f] } }
        var best = (0, -Float.infinity)
        if first >= 0 && o0 + W < out.count {
            for lag in -S...S {
                var xy: Float = 0, xx: Float = 0, yy: Float = 0
                for j in stride(from: 0, to: W, by: 2) { let x = out[o0 + j], y = song(c0 + Int(0.02 * sampleRate) + lag + j); xy += x * y; xx += x * x; yy += y * y }
                let r = xy / max(1e-9, (xx * yy).squareRoot()); if r > best.1 { best = (lag + 2000, r) }
            }
        }
        print(String(format: "%@: heard after %.1f ms · starts %+.1f ms from the cue (r %.2f) · (stretcher latency in %.1f ms, out %.1f ms)",
                     primed ? "primed  " : "unprimed", Double(first) / sampleRate * 1000, Double(best.0 - 2000) / sampleRate * 1000, best.1,
                     Double(dk.inputLatency) / sampleRate * 1000, Double(dk.outputLatency) / sampleRate * 1000))
    }
    exit(0)
}
// mixcheck --cuetaps <file.stem.mp4>: hot cues tapped fast on a stopped deck (as the page does: dd.seek, dd.play primed;
// let go: dd.pause at once, dd.seek back): each tap's sound, against the song's own level there (taps held 35 … 150 ms)
if args.count > 2 && args[1] == "--cuetaps" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }
    let N = 128, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.load(mix: nil, stems: stems, beats: (0..<2000).map { Double($0) * 0.5 }); mx.setMaster(0)
    let cue = Double(dk.frames) / sampleRate / 2, cf = Int(cue * sampleRate)
    func render(_ secs: Double) -> [Float] { var o = [Float](); for _ in 0..<max(1, Int(secs * sampleRate) / N) { mx.render(frames: N, left: L, right: R); o += Array(UnsafeBufferPointer(start: L, count: N)) }; return o }
    let rms = { (x: ArraySlice<Float>) -> Double in x.isEmpty ? 0 : (x.reduce(0.0) { $0 + Double($1 * $1) } / Double(x.count)).squareRoot() }
    _ = render(0.1)
    for hold in [0.035, 0.05, 0.08, 0.15] {
        var line = ""
        for _ in 0..<6 {
            dk.seek(frame: cf + dk.inputLatency); dk.play(primed: true)
            let on = render(hold)
            dk.stop(); dk.seek(frame: cf + dk.inputLatency)
            let after = render(0.12)
            let song = (0..<on.count).map { i -> Float in stems.reduce(0) { $0 + $1.data[2 * (cf + i)] } }
            let got = rms(on[...]), want = rms(song[...]), tail = rms(after.prefix(Int(0.03 * sampleRate)))
            line += String(format: " %3.0f%%", want > 0 ? 100 * got / want : 0) + (tail > 1e-4 ? "+tail" : "")
        }
        print(String(format: "held %3.0f ms: each tap's level against the song's there:%@", hold * 1000, line))
    }
    exit(0)
}
// mixcheck --roll <file.stem.mp4>: a roll on a playing deck (the page: a loop of 1/16 … 1 beat from where it's shown,
// set at once): does the deck stay in the loop over the next 0.5 s?
if args.count > 2 && args[1] == "--roll" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let beat = 0.5
    for beats in [1.0 / 16, 1.0 / 8, 1.0 / 4, 1.0] {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: (0..<2000).map { Double($0) * beat }); mx.setMaster(0)
        dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); dk.play()
        for _ in 0..<Int(0.5 * sampleRate) / N { mx.render(frames: N, left: L, right: R) }
        let shown = dk.position - dk.inputLatency, len = Int(beats * beat * sampleRate)
        dk.now(.loop(start: shown, end: shown + len))
        var outside = 0, n = 0
        for _ in 0..<Int(0.5 * sampleRate) / N {
            mx.render(frames: N, left: L, right: R)
            let p = dk.position; n += 1   // (where it reads: in the loop, give or take a block)
            if p < shown - N || p > shown + len + N { outside += 1 }
        }
        print(String(format: "%@ beat roll (%.0f ms): the deck stayed in it %d of %d blocks — %@", beats < 1 ? "1/\(Int(1 / beats))" : "1", beats * beat * 1000, n - outside, n, outside == 0 ? "OK" : "WRONG"))
    }
    exit(0)
}
// mixcheck --rollclick: what a roll sounds like. A track with one click, at the loop's start; a playing deck rolls
// there just after it's heard (as the page sets one), and from a stop. The clicks heard: one per turn, every turn the
// roll's length, the first within one (it was ~0.12 s more: the stretcher had read past the loop's end)
if args.count > 1 && args[1] == "--rollclick" {
    let n = Int(70 * sampleRate), c0 = Int(60 * sampleRate)
    var d = [Float](repeating: 0, count: 2 * n)
    for i in 0..<300 { let v = Float(sin(Double(i) * 2 * .pi * 2000 / sampleRate) * exp(-Double(i) / 60)); d[2 * (c0 + i)] = v; d[2 * (c0 + i) + 1] = v }
    let silent = [Float](repeating: 0, count: 2 * n), stems = [PCM(d), PCM(silent), PCM(silent), PCM(silent)]
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let beat = 0.5
    var bad = 0
    for stopped in [false, true] {
        for beats in [1.0 / 16, 1.0 / 8, 1.0 / 4] {
            let mx = Mixer(deckCount: 2), dk = mx.decks[0], len = Int(beats * beat * sampleRate)
            mx.manual.store(true, ordering: .relaxed)
            dk.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * beat }); mx.setMaster(0)
            if stopped { dk.seek(frame: c0 + dk.inputLatency); dk.now(.loop(start: c0, end: c0 + len)); dk.play(primed: true) }
            else {
                dk.seek(frame: c0 - Int(0.5 * sampleRate) + dk.inputLatency); dk.play()
                while dk.heardPosition < c0 + Int(0.005 * sampleRate) { mx.render(frames: N, left: L, right: R) }   // (the click just heard)
                dk.now(.loop(start: c0, end: c0 + len))
            }
            var out = [Float]()
            for _ in 0..<Int(0.6 * sampleRate) / N { mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N)) }
            let on = onsets(out, minGap: Int(0.012 * sampleRate)).map { $0 / sampleRate * 1000 }
            let gaps = zip(on.dropFirst(), on).map { $0 - $1 }, want = Double(len) / sampleRate * 1000
            let ok = !on.isEmpty && on[0] <= want + 6 && gaps.count >= 3 && gaps.allSatisfy { abs($0 - want) < 3 }
            if !ok { bad += 1 }
            print(String(format: "%@ 1/%d roll (%.0f ms): first click at %.0f ms, then every %@ ms — %@", stopped ? "stopped" : "playing", Int(1 / beats), want,
                         on.first ?? -1, gaps.prefix(5).map { String(format: "%.0f", $0) }.joined(separator: ", "), ok ? "OK" : "WRONG"))
        }
    }
    // a hot cue pressed while another plays (from a stop): the jump to it heard at once (a plain jump: ~0.12 s on)
    for instant in [false, true] {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * beat }); mx.setMaster(0)
        dk.seek(frame: Int(30 * sampleRate) + dk.inputLatency); dk.play(primed: true)
        for _ in 0..<20 { mx.render(frames: N, left: L, right: R) }
        if instant { dk.jumpNow(to: c0) } else { dk.now(.jump(to: c0)) }
        var out = [Float]()
        for _ in 0..<Int(0.3 * sampleRate) / N { mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N)) }
        let at = onsets(out, minGap: Int(0.012 * sampleRate)).first.map { $0 / sampleRate * 1000 } ?? -1
        let ok = !instant || (at >= 0 && at < 3)
        if !ok { bad += 1 }
        print(String(format: "hot cue jump, %@: its click heard after %.0f ms — %@", instant ? "jumpNow" : "plain .jump", at, instant ? (ok ? "OK" : "WRONG") : "(before)"))
    }
    exit(bad == 0 ? 0 : 1)
}
// mixcheck --fxin: the Rane's FX sends read as the FX return reads them (DeviceInput): 2 s in 256-frame blocks, as the
// output's render asks; how many blocks came, the level of each send channel (silent: nothing playing into the Rane's
// channels, or no microphone permission for this process)
if args.count > 1 && args[1] == "--fxin" {
    guard let dev = listOutputDevices().first(where: { $0.name == "Rane ONE MKII" }) else { print("no Rane"); exit(1) }
    guard let inp = DeviceInput(deviceID: dev.id, channels: [8, 9, 10, 11]), inp.start() else { print("couldn't open its input"); exit(1) }
    let N = 256, buf = UnsafeMutablePointer<Float>.allocate(capacity: 4 * N)
    var got = 0, missed = 0, peak = [Float](repeating: 0, count: 4)
    let t0 = Date()
    while Date().timeIntervalSince(t0) < 2 {
        usleep(UInt32(Double(N) / sampleRate * 1e6))
        if inp.read(N, into: buf, stride: N) { got += 1; for c in 0..<4 { for i in 0..<N { peak[c] = max(peak[c], abs(buf[c * N + i])) } } } else { missed += 1 }
    }
    print("blocks read \(got), not ready \(missed); peaks (inputs 9-12):", peak.map { String(format: "%.3f", $0) }.joined(separator: " "))
    exit(0)
}
// mixcheck --bounce: the Bounce effect (a roll). A track with a click on every beat (0.5 s); Bounce at 1/4 beat comes on
// 50 ms after a beat: the clicks heard every 125 ms (the loop from the beat's line), till it's off, then every 500 ms
if args.count > 1 && args[1] == "--bounce" {
    let n = Int(70 * sampleRate)
    var d = [Float](repeating: 0, count: 2 * n)
    for b in stride(from: 50.0, to: 69.0, by: 0.5) { let c0 = Int(b * sampleRate); for i in 0..<300 { let v = Float(sin(Double(i) * 2 * .pi * 2000 / sampleRate) * exp(-Double(i) / 60)); d[2 * (c0 + i)] = v; d[2 * (c0 + i) + 1] = v } }
    let silent = [Float](repeating: 0, count: 2 * n), stems = [PCM(d), PCM(silent), PCM(silent), PCM(silent)]
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); mx.setMaster(0)
    dk.effects[0].set(type: .bounce, p1: 0.4, p2: 0.5, mix: 0)   // (chosen in its slot, off: as the page has it)
    dk.seek(frame: Int(59.5 * sampleRate) + dk.inputLatency); dk.play()
    // (heard: the deck's position less the stretcher's latency; on 50 ms after the click at 60.0 s)
    var out = [Float](), onAt = -1, offAt = -1
    while out.count < Int(2.0 * sampleRate) {
        if onAt < 0 && dk.heardPosition >= Int(60.05 * sampleRate) { dk.effects[0].set(type: .bounce, p1: 0.4, p2: 0.5, mix: 1); onAt = out.count }
        if onAt >= 0 && offAt < 0 && out.count - onAt >= Int(0.6 * sampleRate) { dk.effects[0].set(type: .bounce, p1: 0.4, p2: 0.5, mix: 0); offAt = out.count }
        mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N))
    }
    let on = onsets(out, minGap: Int(0.03 * sampleRate)).map { ($0 - Double(onAt)) / sampleRate * 1000 }
    let during = on.filter { $0 > 0 && $0 < Double(offAt - onAt) / sampleRate * 1000 }
    let gaps = zip(during.dropFirst(), during).map { $0 - $1 }
    print("clicks after it came on (ms):", on.filter { $0 > -600 }.map { String(format: "%.0f", $0) }.joined(separator: " "), String(format: "(off at %.0f)", Double(offAt - onAt) / sampleRate * 1000))
    let ok = during.count >= 3 && gaps.allSatisfy { abs($0 - 125) < 3 } && during[0] < 130
    print("while on: every", gaps.map { String(format: "%.0f", $0) }.joined(separator: ", "), "ms —", ok ? "OK" : "WRONG")
    // on a mixer's FX return (the Rane), its send silent while the paddle is off: Bounce records the deck's own output
    let mx2 = Mixer(deckCount: 2), d2 = mx2.decks[0]
    mx2.manual.store(true, ordering: .relaxed)
    d2.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); mx2.setMaster(0)
    d2.effectsOnReturn.store(true, ordering: .relaxed)
    d2.effects[0].set(type: .bounce, p1: 0.4, p2: 0.5, mix: 0)
    d2.seek(frame: Int(59.5 * sampleRate) + d2.inputLatency); d2.play()
    let sL = UnsafeMutablePointer<Float>.allocate(capacity: N), sR = UnsafeMutablePointer<Float>.allocate(capacity: N)
    var ret = [Float](), on2 = -1
    while ret.count < Int(1.6 * sampleRate) {
        if on2 < 0 && d2.heardPosition >= Int(60.05 * sampleRate) { d2.effects[0].set(type: .bounce, p1: 0.4, p2: 0.5, mix: 1); on2 = ret.count }
        mx2.render(frames: N, left: L, right: R)
        sL.update(repeating: 0, count: N); sR.update(repeating: 0, count: N)   // (the send: silent until the paddle's on)
        if on2 >= 0 { sL.update(from: L, count: N); sR.update(from: R, count: N) }
        d2.processReturn(sL, sR, N, ownL: L, ownR: R)
        ret += Array(UnsafeBufferPointer(start: sL, count: N))
    }
    let r2 = onsets(ret, minGap: Int(0.03 * sampleRate)).map { ($0 - Double(on2)) / sampleRate * 1000 }.filter { $0 > 0 }
    let g2 = zip(r2.dropFirst(), r2).map { $0 - $1 }
    let ok2 = r2.count >= 4 && g2.prefix(4).allSatisfy { abs($0 - 125) < 3 }
    print("on the FX return, the send silent till then: every", g2.prefix(5).map { String(format: "%.0f", $0) }.joined(separator: ", "), "ms —", ok2 ? "OK" : "WRONG")
    // the case on the unit: armed before anything played (Bounce held one loop of silence, at full wet: silence), then
    // the paddle with a song playing. The page now sends it on only with the paddle, so it loops what's playing then
    func armed(early: Bool) -> Int {
        let m3 = Mixer(deckCount: 2), d3 = m3.decks[0]
        m3.manual.store(true, ordering: .relaxed)
        d3.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); m3.setMaster(0)
        d3.effectsOnReturn.store(true, ordering: .relaxed)
        d3.effects[0].set(type: .bounce, p1: 0.4, p2: 0.5, mix: early ? 1 : 0)
        d3.seek(frame: Int(60.3 * sampleRate) + d3.inputLatency)
        for _ in 0..<50 { m3.render(frames: N, left: L, right: R); sL.update(from: L, count: N); sR.update(from: R, count: N); d3.processReturn(sL, sR, N, ownL: L, ownR: R) }   // (stopped)
        d3.play()
        var o = [Float](), pad = -1
        while o.count < Int(1.5 * sampleRate) {
            if pad < 0 && d3.heardPosition >= Int(61.05 * sampleRate) { pad = o.count; if !early { d3.effects[0].set(type: .bounce, p1: 0.4, p2: 0.5, mix: 1) } }
            m3.render(frames: N, left: L, right: R); sL.update(from: L, count: N); sR.update(from: R, count: N)
            d3.processReturn(sL, sR, N, ownL: L, ownR: R)
            if pad >= 0 { o += Array(UnsafeBufferPointer(start: sL, count: N)) }
        }
        return onsets(o, minGap: Int(0.03 * sampleRate)).count
    }
    // where it starts (p2: the page's Beat Lock): on it at `after` s past the click at 61.0 s (heard); the clicks heard
    // while it's on (0.6 s), from when it came on
    func snapped(_ p2: Float, after: Double) -> [Double] {
        let m4 = Mixer(deckCount: 2), d4 = m4.decks[0]
        m4.manual.store(true, ordering: .relaxed)
        d4.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); m4.setMaster(0)
        d4.effects[0].set(type: .bounce, p1: 0.4, p2: p2, mix: 0)
        d4.seek(frame: Int(60.3 * sampleRate) + d4.inputLatency); d4.play()
        var o = [Float](), at = -1
        while at < 0 || o.count - at < Int(0.6 * sampleRate) {
            if at < 0 && d4.heardPosition >= Int((61.0 + after) * sampleRate) { d4.effects[0].set(type: .bounce, p1: 0.4, p2: p2, mix: 1); at = o.count }
            m4.render(frames: N, left: L, right: R); o += Array(UnsafeBufferPointer(start: L, count: N))
        }
        return onsets(Array(o[at...]), minGap: Int(0.03 * sampleRate)).map { $0 / sampleRate * 1000 }
    }
    let fmt = { (x: [Double]) in x.map { String(format: "%.0f", $0) }.joined(separator: " ") }
    let a = snapped(1, after: 0.1), b = snapped(1, after: 0.35), c = snapped(0, after: 0.1)
    // lock on, 0.1 s (1/5 beat) in: back to that beat: its click at once, then every 125
    let okA = a.count >= 4 && a[0] < 8 && zip(a.dropFirst(), a).allSatisfy { abs($0 - $1 - 125) < 3 }
    // lock on, 0.35 s (7/10) in: dry till the next beat (150 ms on), its click, then every 125
    let okB = b.count >= 3 && abs(b[0] - 150) < 8 && zip(b.dropFirst(), b).allSatisfy { abs($0 - $1 - 125) < 3 }
    // lock off, 0.1 s in: from that moment: the click (100 ms before) isn't in the loop; the next beat's isn't either
    let okC = c.isEmpty
    print("Beat Lock on, 1/5 beat in:", fmt(a), okA ? "OK" : "WRONG", "· 7/10 in:", fmt(b), okB ? "OK" : "WRONG", "· Beat Lock off:", c.isEmpty ? "no clicks" : fmt(c), okC ? "OK" : "WRONG")
    let early = armed(early: true), atPaddle = armed(early: false)
    print("armed while stopped, FX DEPTH full: clicks heard with the paddle on — on all along (before):", early, "· on with the paddle (now):", atPaddle, atPaddle >= 4 ? "OK" : "WRONG")
    exit(ok && ok2 && atPaddle >= 4 && okA && okB && okC ? 0 : 1)
}
// mixcheck --bouncereal <file.stem.mp4>: Bounce on the FX return as the Rane runs it: a song playing, its send = its
// own output; Bounce armed (dry / wet 50%) at 1 s; the return's level every 100 ms, against the dry song's
if args.count > 2 && args[1] == "--bouncereal" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let sL = UnsafeMutablePointer<Float>.allocate(capacity: N), sR = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.load(mix: nil, stems: stems, beats: (0..<2000).map { Double($0) * 0.5 }); mx.setMaster(0)
    dk.effectsOnReturn.store(true, ordering: .relaxed)
    for (i, t) in [FXType.echo, .flanger, .bounce].enumerated() { dk.effects[i].set(type: t, p1: 0.5, p2: 0.5, mix: 0) }
    dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); dk.play()
    var rows: [(Float, Float)] = [], accD: Float = 0, accR: Float = 0, cnt = 0
    for b in 0..<Int(4 * sampleRate) / N {
        if b == Int(1 * sampleRate) / N { dk.effects[2].set(type: .bounce, p1: 0.5, p2: 0.5, mix: 0.5) }
        mx.render(frames: N, left: L, right: R)
        sL.update(from: L, count: N); sR.update(from: R, count: N)
        dk.processReturn(sL, sR, N, ownL: L, ownR: R)
        for i in 0..<N { accD += L[i] * L[i]; accR += sL[i] * sL[i] }
        cnt += N
        if cnt >= Int(0.1 * sampleRate) { rows.append((sqrt(accD / Float(cnt)), sqrt(accR / Float(cnt)))); accD = 0; accR = 0; cnt = 0 }
    }
    print("every 100 ms, dry → return (Bounce armed at 1.0 s):")
    print(rows.enumerated().map { String(format: "%.1f:%.3f→%.3f", Double($0.offset) / 10, $0.element.0, $0.element.1) }.joined(separator: " "))
    exit(0)
}
// mixcheck --cpu <file.stem.mp4>: what a playing deck costs: 20 s rendered (stems, tempo +3%), the time it took, as a
// share of one core in real time
if args.count > 2 && args[1] == "--cpu" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.load(mix: nil, stems: stems, beats: (0..<2000).map { Double($0) * 0.5 }); mx.setMaster(0)
    mx.setPitch(0, 1.03)
    dk.seek(frame: Int(30 * sampleRate) + dk.inputLatency); dk.play()
    for _ in 0..<100 { mx.render(frames: N, left: L, right: R) }
    let blocks = Int(20 * sampleRate) / N, t0 = CACurrentMediaTime()
    for _ in 0..<blocks { mx.render(frames: N, left: L, right: R) }
    let took = CACurrentMediaTime() - t0
    print(String(format: "one deck, 20 s of audio in %.3f s: %.1f%% of a core", took, took / 20 * 100))
    exit(0)
}
// mixcheck --ranemaster <seconds>: the Rane's master (its recording inputs 5-6) read alongside the running app, its
// level (RMS, dBFS) every 100 ms, timed as PhraseDJ.log is: set against the log's paddle moves, how much louder (or
// quieter) the deck is on the FX return than on its channel
if args.count > 2 && args[1] == "--ranemaster", let secs = Double(args[2]) {
    guard let dev = listOutputDevices().first(where: { $0.name == "Rane ONE MKII" }) else { print("no Rane"); exit(1) }
    guard let inp = DeviceInput(deviceID: dev.id, channels: [4, 5]), inp.start() else { print("couldn't open its input"); exit(1) }
    let N = 256, buf = UnsafeMutablePointer<Float>.allocate(capacity: 2 * N)
    let fmt = DateFormatter(); fmt.dateFormat = "HH:mm:ss.SSS"
    var sum = 0.0, cnt = 0, pk: Float = 0, t = Date()
    let t0 = Date()
    while Date().timeIntervalSince(t0) < secs {
        usleep(UInt32(Double(N) / sampleRate * 1e6 / 2))
        while inp.read(N, into: buf, stride: N) { for i in 0..<(2 * N) { sum += Double(buf[i] * buf[i]); pk = max(pk, abs(buf[i])) }; cnt += 2 * N }
        if Date().timeIntervalSince(t) >= 0.1 {
            print(String(format: "%@ %6.1f dB  peak %.3f", fmt.string(from: t), cnt > 0 ? 10 * log10(sum / Double(cnt) + 1e-12) : -120, pk))
            sum = 0; cnt = 0; pk = 0; t = Date()
        }
    }
    exit(0)
}
// mixcheck --echoon <file.stem.mp4>: Echo switched on mid-song at the page's defaults (dry / wet 50%, 3/4 beat, feedback
// 0.54), as the paddle / FX button does (its dry / wet from 0). The level (RMS, dB) over the second before, then each
// 1/4 beat after: switching it on mustn't make it louder at once (the repeats start from what plays from then on);
// and at full wet (an echo-out) it still echoes what had played before
if args.count > 2 && args[1] == "--echoon" {
    // (ECHONOISE: steady noise in place of the song, so any change in level is the echo's alone)
    let stems: [PCM]
    if ProcessInfo.processInfo.environment["ECHONOISE"] != nil {
        var g = SystemRandomNumberGenerator(), n = Int(80 * sampleRate)
        let z = (0..<(2 * n)).map { _ in Float.random(in: -0.1...0.1, using: &g) }, silent = [Float](repeating: 0, count: 2 * n)
        stems = [PCM(z), PCM(silent), PCM(silent), PCM(silent)]
    } else { let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4]); stems = (1...4).map { tr[$0]! } }
    let beats = (0..<2000).map { Double($0) * 0.5 }   // (120 BPM: 1/4 beat 125 ms)
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    func take(_ mix: Float) -> (out: [Float], on: Int) {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
        dk.effects[0].set(type: .echo, p1: 0.5, p2: 0.6, mix: 0)   // (armed, off)
        dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); dk.play(primed: true)
        var out = [Float]()
        func run(_ s: Double) { for _ in 0..<Int(s * sampleRate) / N { mx.render(frames: N, left: L, right: R); for i in 0..<N { out.append(0.5 * (L[i] + R[i])) } } }
        run(2)
        let on = out.count
        dk.effects[0].set(type: .echo, p1: 0.5, p2: 0.6, mix: mix)
        run(4)
        return (out, on)
    }
    let dry = take(0)   // (the same song, the echo never on: each window is against this)
    func db(_ x: [Float], _ a: Int, _ b: Int) -> Double { var s = 0.0; for i in a..<b { s += Double(x[i] * x[i]) }; return 10 * log10(s / Double(b - a) + 1e-12) }
    var fails = 0
    for mix: Float in [0.25, 0.5, 1.0] {
        let (out, on) = take(mix), q = Int(0.125 * sampleRate)
        let quarters = (0..<8).map { db(out, on + $0 * q, on + ($0 + 1) * q) - db(dry.out, on + $0 * q, on + ($0 + 1) * q) }
        let later = db(out, on + Int(2 * sampleRate), out.count) - db(dry.out, on + Int(2 * sampleRate), out.count)
        let h = Int(0.5 * sampleRate), beatsOn = (0..<4).map { db(out, on + $0 * h, on + ($0 + 1) * h) - db(dry.out, on + $0 * h, on + ($0 + 1) * h) }
        // each beat (0.5 s) after switching it on, and 2-4 s on: no louder than the song alone (within 1 dB; a repeat can
        // still fill a quieter 1/4 beat: that's the echo); full wet (an echo-out): what had played still echoes out (not
        // silent: above −12 dB over the first 3/4 beat)
        if ProcessInfo.processInfo.environment["ECHODBG"] != nil {   // (25 ms slices: the added sound, and the song, dBFS)
            let w = Int(0.025 * sampleRate)
            print((0..<32).map { i -> String in
                let a = on + i * w, b = a + w; var d = 0.0, x = 0.0
                for j in a..<b { let e = Double(out[j] - dry.out[j]); d += e * e; x += Double(dry.out[j] * dry.out[j]) }
                return String(format: "%d:%.0f/%.0f", i * 25, 10 * log10(d / Double(w) + 1e-12), 10 * log10(x / Double(w) + 1e-12)) }.joined(separator: " "))
        }
        let ok = beatsOn.max()! < 1 && later < 1 && (mix < 1 || quarters.prefix(3).min()! > -12)
        if !ok { fails += 1 }
        print(String(format: "dry / wet %3.0f%%, against no echo: each beat after switching it on %@ dB · 2-4 s on %+.1f dB · each 1/4 beat %@ — %@",
                     mix * 100, beatsOn.map { String(format: "%+.1f", $0) }.joined(separator: " "), later,
                     quarters.map { String(format: "%+.1f", $0) }.joined(separator: " "), ok ? "OK" : "WRONG"))
    }
    // the fader pulled down with Echo on (it's after the fader): its repeats still ring out, not held under the fader
    do {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: beats); mx.setMaster(0)
        dk.effects[0].set(type: .echo, p1: 0.5, p2: 0.6, mix: 0.5)
        dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); dk.play(primed: true)
        var out = [Float]()
        func run(_ s: Double) { for _ in 0..<Int(s * sampleRate) / N { mx.render(frames: N, left: L, right: R); for i in 0..<N { out.append(0.5 * (L[i] + R[i])) } } }
        run(3)
        let down = out.count
        dk.setVolume(0); run(1.6)
        let w = Int(0.375 * sampleRate), before = db(out, down - Int(sampleRate), down)
        let tail = (0..<4).map { db(out, down + $0 * w, down + ($0 + 1) * w) - before }
        let ok = tail[0] > -10 && tail[1] > -18   // (the first repeat ~ −6 dB, each after 0.54 of the last: −5.4 dB)
        if !ok { fails += 1 }
        print(String(format: "fader down, Echo 50%% on: each 3/4 beat after, against before: %@ dB — %@",
                     tail.map { String(format: "%+.1f", $0) }.joined(separator: " "), ok ? "rings out, OK" : "WRONG"))
    }
    exit(fails == 0 ? 0 : 1)
}
// mixcheck --fxstems: an effect on some stems only (FXSlot.setStems). Drums click on each beat (0.5 s), vocals half a
// beat later; Echo at 3/8 beat on drums only, on vocals only, on all: the drums' echo is heard 3/8 beat after their
// click, the vocals' 3/8 after theirs; each where it's routed, not elsewhere
if args.count > 1 && args[1] == "--fxstems" {
    let n = Int(70 * sampleRate)
    func clicks(_ offset: Double) -> [Float] {
        var d = [Float](repeating: 0, count: 2 * n)
        for b in stride(from: 50.0 + offset, to: 69.0, by: 0.5) { let c0 = Int(b * sampleRate); for i in 0..<300 { let v = Float(sin(Double(i) * 2 * .pi * 2000 / sampleRate) * exp(-Double(i) / 60)); d[2 * (c0 + i)] = v; d[2 * (c0 + i) + 1] = v } }
        return d
    }
    let silent = [Float](repeating: 0, count: 2 * n)
    let stems = [PCM(clicks(0)), PCM(silent), PCM(silent), PCM(clicks(0.25))]   // (drums, bass, other, vocals)
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let sL = UnsafeMutablePointer<Float>.allocate(capacity: N), sR = UnsafeMutablePointer<Float>.allocate(capacity: N)
    func level(mask: Int, onReturn: Bool = false, mix: Float = 0.5) -> (drumsEcho: Float, vocalsEcho: Float, drumsDry: Float) {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); mx.setMaster(0)
        dk.effects[0].set(type: .echo, p1: 0.3, p2: 0.6, mix: mix); dk.effects[0].setStems(mask)
        dk.effectsOnReturn.store(onReturn, ordering: .relaxed)
        dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); dk.play()
        var out = [Float](), heard = [Int]()
        for _ in 0..<Int(4 * sampleRate) / N {
            heard.append(dk.heardPosition); mx.render(frames: N, left: L, right: R)
            if onReturn {   // (the return: the send, here the deck's own output, through the effects; the stems apart: made by the deck)
                sL.update(from: L, count: N); sR.update(from: R, count: N); dk.processReturn(sL, sR, N, ownL: L, ownR: R)
                out += Array(UnsafeBufferPointer(start: sL, count: N))
            } else { out += Array(UnsafeBufferPointer(start: L, count: N)) }
        }
        // the loudest in 8 ms from each place in the beat, over the last 2 s (the echo settled)
        func at(_ x: Double) -> Float {
            var pk: Float = 0
            for j in (out.count / 2)..<out.count {
                let f = heard[j / N] + j % N, inBeat = Double(f).truncatingRemainder(dividingBy: 0.5 * sampleRate) / sampleRate
                if inBeat >= x && inBeat < x + 0.008 { pk = max(pk, abs(out[j])) }
            }
            return pk
        }
        return (at(0.1875), at(0.4375), at(0.0))
    }
    var ok = true
    for (name, mask, d, v) in [("drums", 1, true, false), ("vocals", 8, false, true), ("all", 15, true, true)] {
        let r = level(mask: mask), hd = r.drumsEcho > 0.1, hv = r.vocalsEcho > 0.1   // (half wet: the input open)
        let good = hd == d && hv == v; ok = ok && good
        print(String(format: "Echo on %@: the drums' echo %.2f, the vocals' %.2f — %@", name, r.drumsEcho, r.vocalsEcho, good ? "OK" : "WRONG"))
    }
    // dry / wet half way: the track whole under the echo. Full wet: an echo-out: switched on mid-song, the repeats of
    // what had played (it records while off), fading, and nothing new: the drums' clicks after it came on not heard
    let half = level(mask: 1, mix: 0.5)
    do {
        let mx = Mixer(deckCount: 2), dk = mx.decks[0]
        mx.manual.store(true, ordering: .relaxed)
        dk.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); mx.setMaster(0)
        dk.effects[0].set(type: .echo, p1: 0.3, p2: 0.6, mix: 0); dk.effects[0].setStems(1)
        dk.seek(frame: Int(60 * sampleRate) + dk.inputLatency); dk.play()
        var out = [Float](), heard = [Int](), onAt = -1
        for b in 0..<Int(4 * sampleRate) / N {
            if b == Int(2.1 * sampleRate) / N { dk.effects[0].set(type: .echo, p1: 0.3, p2: 0.6, mix: 1); onAt = out.count }
            heard.append(dk.heardPosition); mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N))
        }
        // the loudest within 8 ms of each drum click (on the beat), and of the repeats (3/8 beat after), each 0.5 s after it came on
        func near(_ x: Double, from: Int, to: Int) -> Float {
            var pk: Float = 0
            for j in from..<min(to, out.count) {
                let f = heard[j / N] + j % N, inBeat = Double(f).truncatingRemainder(dividingBy: 0.5 * sampleRate) / sampleRate
                if inBeat >= x && inBeat < x + 0.008 { pk = max(pk, abs(out[j])) }
            }
            return pk
        }
        let w = Int(0.5 * sampleRate)
        let beats = (0..<3).map { near(0, from: onAt + 1500 + $0 * w, to: onAt + 1500 + ($0 + 1) * w) }
        let reps = (0..<3).map { near(0.1875, from: onAt + $0 * w, to: onAt + ($0 + 1) * w) }
        let okOut = beats.allSatisfy { $0 < 0.05 } && reps[0] > 0.2 && reps[2] < reps[0]
        ok = ok && okOut && half.drumsDry > 0.5
        print(String(format: "Echo half way: the drums' click %.2f under the echo; full wet (an echo-out), each 0.5 s after: the clicks %@, the repeats %@ — %@",
                     half.drumsDry, beats.map { String(format: "%.2f", $0) }.joined(separator: " "), reps.map { String(format: "%.2f", $0) }.joined(separator: " "), okOut ? "OK" : "WRONG"))
    }
    for (name, mask, d, v) in [("drums", 1, true, false), ("all", 15, true, true)] {
        let r = level(mask: mask, onReturn: true), hd = r.drumsEcho > 0.1, hv = r.vocalsEcho > 0.1
        let good = hd == d && hv == v; ok = ok && good
        print(String(format: "on the FX return, Echo on %@: the drums' echo %.2f, the vocals' %.2f — %@", name, r.drumsEcho, r.vocalsEcho, good ? "OK" : "WRONG"))
    }
    exit(ok ? 0 : 1)
}
// mixcheck --decode <file>: a song decoded in two goes (decodeTracksProgressive: its first 12 s, then the rest in the
// background) against all at once (decodeTracks): how soon it's playable, how long in all, and that the audio is the
// same, sample for sample (above all where the two goes meet)
if args.count > 2 && args[1] == "--decode" {
    let url = URL(fileURLWithPath: args[2]), want = args[2].hasSuffix(".stem.mp4") ? [1, 2, 3, 4] : [0]
    var t0 = CACurrentMediaTime()
    let whole = try await decodeTracks(url, only: want)
    let tWhole = CACurrentMediaTime() - t0
    t0 = CACurrentMediaTime()
    let prog = try await decodeTracksProgressive(url, only: want)
    let tHead = CACurrentMediaTime() - t0
    try await prog.finished.value
    let tAll = CACurrentMediaTime() - t0
    var worst: Float = 0, worstAt = 0, short = 0
    for i in want {
        let a = whole[i]!, b = prog.tracks[i]!
        short = max(short, a.frames - b.decodedFrames)
        for j in 0..<(2 * min(a.frames, b.decodedFrames)) { let d = abs(a.data[j] - b.data[j]); if d > worst { worst = d; worstAt = j / 2 } }
    }
    print(String(format: "all at once: %.2f s · in two goes: playable after %.2f s, all of it after %.2f s", tWhole, tHead, tAll))
    print(String(format: "largest difference %.6f (at %.3f s); frames short of the whole decode: %d", worst, Double(worstAt) / sampleRate, short), worst < 1e-4 && short <= 0 ? "— OK" : "— DIFFERENT")
    exit(0)
}
// mixcheck --loadrace <file.stem.mp4>: songs loaded onto a deck while another thread renders it without a break (as
// the audio thread does), each started at once as a hot cue does: the output stays sound (no NaN, nothing past 4), and
// each load waits for a block under way (Deck.load: it had reset the stretchers and swapped the stems mid-block)
if args.count > 2 && args[1] == "--loadrace" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let a = (1...4).map { tr[$0]! }, b = a.reversed().map { $0 }   // (two "songs": the stems in another order)
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.load(mix: nil, stems: a, beats: (0..<2000).map { Double($0) * 0.5 }); mx.setMaster(0)
    final class Bad: @unchecked Sendable { var n = 0, blocks = 0, worst: Float = 0; var stop = false }
    let bad = Bad()
    let th = Thread {
        let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
        while !bad.stop {
            L.update(repeating: 0, count: N); R.update(repeating: 0, count: N)
            mx.render(frames: N, left: L, right: R); bad.blocks += 1
            for i in 0..<N { let x = max(abs(L[i]), abs(R[i])); if !x.isFinite || x > 4 { bad.n += 1 }; if x.isFinite { bad.worst = max(bad.worst, x) } }
        }
    }
    th.start()
    let t0 = CACurrentMediaTime()
    for i in 0..<200 {
        dk.load(mix: nil, stems: i % 2 == 0 ? b : a, beats: (0..<2000).map { Double($0) * 0.5 })
        dk.seek(frame: Int(Double(i % 30 + 5) * sampleRate) + dk.inputLatency); dk.play(primed: true)
        usleep(UInt32.random(in: 500...8000))
        if i % 3 == 0 { dk.stop() }
    }
    bad.stop = true; usleep(50000)
    print(String(format: "200 loads in %.1f s while %d blocks rendered: %d bad samples (loudest %.2f) — %@", CACurrentMediaTime() - t0, bad.blocks, bad.n, bad.worst, bad.n == 0 ? "OK" : "WRONG"))
    exit(bad.n == 0 ? 0 : 1)
}
// mixcheck --taps <file.stem.mp4> [cue s]: the buzz on the unit: a song loaded, hot cue 1 (at `cue`) tapped as the log
// has it (held 233, 31, 64, 48, 45 ms, 160-450 ms apart), the deck's effects on an FX return (the Rane), then stopped:
// the level of the deck's output and of the return every 50 ms, through the taps and 2 s after
if args.count > 2 && args[1] == "--taps" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, cue = args.count > 3 ? Double(args[3]) ?? 0.02 : 0.02
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let sL = UnsafeMutablePointer<Float>.allocate(capacity: N), sR = UnsafeMutablePointer<Float>.allocate(capacity: N)
    // (an effect on some stems only: the deck makes the return itself; the buzz on the unit: its last block sent back
    // again and again once the deck stopped)
    var bad = false
    for mask in [15, 1] {
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.effectsOnReturn.store(true, ordering: .relaxed)
    for (i, t) in [FXType.echo, .flanger, .reverb].enumerated() { dk.effects[i].set(type: t, p1: 0.5, p2: 0.5, mix: 0); dk.effects[i].setStems(mask) }
    dk.load(mix: nil, stems: stems, beats: (0..<2000).map { Double($0) * 0.5 }); mx.setMaster(0)
    let cueF = Int(cue * sampleRate)
    dk.seek(frame: cueF + dk.inputLatency)
    var t = 0.0, rows: [(Double, Float, Float)] = [], accO: Float = 0, accR: Float = 0, cnt = 0
    func run(_ secs: Double) {
        for _ in 0..<Int(secs * sampleRate) / N {
            L.update(repeating: 0, count: N); R.update(repeating: 0, count: N)
            mx.render(frames: N, left: L, right: R)
            sL.update(from: L, count: N); sR.update(from: R, count: N)   // (the send: the deck's output)
            dk.processReturn(sL, sR, N, ownL: L, ownR: R)
            for i in 0..<N { accO = max(accO, abs(L[i])); accR = max(accR, abs(sL[i])) }
            cnt += N; t += Double(N) / sampleRate
            if cnt >= Int(0.05 * sampleRate) { rows.append((t, accO, accR)); accO = 0; accR = 0; cnt = 0 }
        }
    }
    run(1.5)
    for (hold, gap) in [(0.233, 0.17), (0.031, 0.09), (0.064, 0.4), (0.048, 0.1), (0.045, 0.5)] {
        dk.seek(frame: cueF + dk.inputLatency); dk.play(primed: true); run(hold)
        dk.stop(); dk.seek(frame: cueF + dk.inputLatency); run(gap)
    }
    let stopAt = t
    run(2)
    let after = rows.filter { $0.0 > stopAt + 0.3 }, loud = after.map { max($0.1, $0.2) }.max() ?? 0
    print(String(format: "effects on %@: after the taps, stopped: the deck's output / the return at most %.4f — %@", mask == 15 ? "all stems" : "drums only", loud, loud < 0.001 ? "silent, OK" : "SOUND"))
    if loud >= 0.001 { bad = true }
    }
    exit(bad ? 1 : 0)
}
// mixcheck --vinylstop: the Vinyl Stop effect. A 440 Hz tone; Vinyl Stop at 1 beat (0.5 s) on at 1 s, off at 2 s:
// its pitch every 50 ms (zero crossings) falls steadily to nothing within 0.5 s, silence till it's off, then 440 again
if args.count > 1 && args[1] == "--vinylstop" {
    let n = Int(70 * sampleRate)
    var tone = [Float](repeating: 0, count: 2 * n)
    for i in 0..<n { let v = Float(0.5 * sin(2 * Double.pi * 440 * Double(i) / sampleRate)); tone[2 * i] = v; tone[2 * i + 1] = v }
    let silent = [Float](repeating: 0, count: 2 * n), stems = [PCM(silent), PCM(silent), PCM(silent), PCM(tone)]
    let N = 256, L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    let mx = Mixer(deckCount: 2), dk = mx.decks[0]
    mx.manual.store(true, ordering: .relaxed)
    dk.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); mx.setMaster(0)
    dk.effects[0].set(type: .vinylStop, p1: 0.36, p2: 0.5, mix: 0)
    dk.seek(frame: Int(30 * sampleRate) + dk.inputLatency); dk.play()
    var out = [Float]()
    for b in 0..<Int(3 * sampleRate) / N {
        if b == Int(1 * sampleRate) / N { dk.effects[0].set(type: .vinylStop, p1: 0.36, p2: 0.5, mix: 1) }
        if b == Int(2 * sampleRate) / N { dk.effects[0].set(type: .vinylStop, p1: 0.36, p2: 0.5, mix: 0) }
        mx.render(frames: N, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: N))
    }
    let w = Int(0.05 * sampleRate)
    let hz = stride(from: 0, to: out.count - w, by: w).map { a -> (Double, Float) in
        var z = 0, pk: Float = 0
        for i in (a + 1)..<(a + w) { if (out[i - 1] < 0) != (out[i] < 0) { z += 1 }; pk = max(pk, abs(out[i])) }
        return (Double(z) / 2 / 0.05, pk)
    }
    print("every 50 ms from 0.8 s (on at 1.0, off at 2.0): Hz / peak")
    print(hz.enumerated().filter { $0.offset >= 16 && $0.offset < 46 }.map { String(format: "%.2f:%.0f/%.2f", Double($0.offset) * 0.05, $0.element.0, $0.element.1) }.joined(separator: " "))
    let falling = (20..<29).map { hz[$0].0 }, after = (32..<39).map { hz[$0].1 }, back = hz[42].0
    let ok = falling.first! > 300 && zip(falling.dropFirst(), falling).allSatisfy { $0 <= $1 + 25 } && after.allSatisfy { $0 < 0.01 } && abs(back - 440) < 30
    print("falls steadily, silent once stopped, back to 440 after —", ok ? "OK" : "WRONG")
    // the longest: 16 beats at 120 BPM (8 s; the record 4 s behind by the end): falling steadily the whole way
    let m2 = Mixer(deckCount: 2), d2 = m2.decks[0]
    m2.manual.store(true, ordering: .relaxed)
    d2.load(mix: nil, stems: stems, beats: (0..<140).map { Double($0) * 0.5 }); m2.setMaster(0)
    d2.effects[0].set(type: .vinylStop, p1: 0.95, p2: 0.5, mix: 0)
    d2.seek(frame: Int(30 * sampleRate) + d2.inputLatency); d2.play()
    var o2 = [Float]()
    for b in 0..<Int(11 * sampleRate) / N {
        if b == Int(1 * sampleRate) / N { d2.effects[0].set(type: .vinylStop, p1: 0.95, p2: 0.5, mix: 1) }
        m2.render(frames: N, left: L, right: R); o2 += Array(UnsafeBufferPointer(start: L, count: N))
    }
    let sec = Int(sampleRate), hz2 = (1..<10).map { s0 -> (Double, Float) in
        var z = 0, pk: Float = 0
        for i in (s0 * sec + 1)..<((s0 + 1) * sec) { if (o2[i - 1] < 0) != (o2[i] < 0) { z += 1 }; pk = max(pk, abs(o2[i])) }
        return (Double(z) / 2, pk)
    }
    print("16 beats: each second from 1 s, Hz / peak:", hz2.map { String(format: "%.0f/%.2f", $0.0, $0.1) }.joined(separator: " "))
    let f2 = hz2.prefix(7).map(\.0), ok2 = zip(f2.dropFirst(), f2).allSatisfy { $0 < $1 } && f2[0] > 380 && f2[6] < 120 && hz2[8].1 < 0.01
    print("falls steadily over 8 s, then silent —", ok2 ? "OK" : "WRONG")
    exit(ok && ok2 ? 0 : 1)
}
// mixcheck --visual: do AUTO-MODE's waveforms show what's heard? A transition through the moves the page sends (A at
// 120 BPM; B at 126, locked to A, so stretched), and after every 256-frame block what the page would draw: each deck's
// place as the app reports it (position − inputLatency) less the lag it's given (outputLatency, × the deck's speed;
// the device's own latency is added live and is 0 here). Compared with the audio: A's and B's beat clicks under the
// playhead, a cut on A and a stem in on B where the plan's notes are drawn (their bars), and B's place as drawn from
// A before it plays (the preview) against its own once it does.
if args.count > 1 && args[1] == "--visual" {
    let sr = sampleRate, n = 256, secs = 120.0, N = Int(secs * sr)
    let ga = (0..<240).map { 0.1 + Double($0) * 0.5 }, gb = (0..<252).map { 0.07 + Double($0) * 60 / 126 }
    func clicks(_ g: [Double], _ hz: Double, until: Int) -> PCM {
        var d = [Float](repeating: 0, count: 2 * N)
        for (i, b) in g.enumerated() where i < until { let f = Int((b * sr).rounded()); guard f + 400 < N else { continue }
            for j in 0..<400 { let v = Float(sin(Double(j) * 2 * .pi * hz / sr) * exp(-Double(j) / 60)); d[2 * (f + j)] = v; d[2 * (f + j) + 1] = v } }
        return PCM(d)
    }
    func tone(_ hz: Double) -> PCM { var d = [Float](repeating: 0, count: 2 * N); for i in 0..<N { let v = Float(0.3 * sin(Double(i) * 2 * .pi * hz / sr)); d[2 * i] = v; d[2 * i + 1] = v }; return PCM(d) }
    let silent = PCM([Float](repeating: 0, count: 2 * N))
    let mx = Mixer(), A = mx.decks[0], B = mx.decks[1]
    // [drums, bass, other, vocals]: A clicks (to its beat 70) and a 440 Hz tone on other; B clicks (to its beat 40), 660 Hz on vocals
    A.load(mix: nil, stems: [clicks(ga, 2000, until: 70), silent, tone(440), silent], beats: ga)
    B.load(mix: nil, stems: [clicks(gb, 3000, until: 40), silent, silent, tone(660)], beats: gb)
    B.setGain(.drums, 0); B.setGain(.vocals, 0); B.setGain(.otherBass, 0)
    mx.setMaster(0); mx.setTempo(bpm: 0); A.seek(frame: Int(ga[0] * sr)); A.play()
    let fA = { (b: Int) in Int((ga[b] * sr).rounded()) }
    // the plan, as the page sends it (gainMoves "cut": out at frame − 220 over 220, in at the frame over 220)
    let s = 48, entry = 8, cutAt = 80, vocAt = 88                 // A's beats; B's beat `entry` lines up with A's `s`
    mx.schedule(clock: 0, frame: fA(s - 8), target: 1, .cue(beat: Double(entry - 8), atClockBeat: Double(s - 8), mul: 1))
    mx.schedule(clock: 0, frame: fA(s), target: 1, .deck(.gain(.drums, 1, rampFrames: 220)))
    mx.schedule(clock: 0, frame: fA(cutAt) - 220, target: 0, .deck(.gain(.otherBass, 0, rampFrames: 220)))
    mx.schedule(clock: 0, frame: fA(vocAt), target: 1, .deck(.gain(.vocals, 1, rampFrames: 220)))
    let bVoc = Double(entry + (vocAt - s))                         // where the page draws B's vocals coming in (moveBeat)
    let L = UnsafeMutablePointer<Float>.allocate(capacity: n), R = UnsafeMutablePointer<Float>.allocate(capacity: n)
    let L2 = UnsafeMutablePointer<Float>.allocate(capacity: n), R2 = UnsafeMutablePointer<Float>.allocate(capacity: n)
    var outA = [Float](), outB = [Float](), shownA = [Double](), shownB = [Double](), rateB = [Double](), bPlaying = [Bool]()
    let lag = Double(A.outputLatency) / sr
    var previewErr = [Double]()
    for _ in 0..<(Int(60 * sr) / n) {
        mx.render(frames: n, mL: L, mR: R, sL: L2, sR: R2)
        outA += Array(UnsafeBufferPointer(start: L, count: n)); outB += Array(UnsafeBufferPointer(start: L2, count: n))
        let ra = mx.rate(of: 0), rb = mx.rate(of: 1)
        let tA = Double(A.position - A.inputLatency) / sr, tB = Double(B.position - B.inputLatency) / sr
        let sA = tA - lag * ra, sB = tB - lag * rb                  // the page's tShow
        shownA.append(sA); shownB.append(sB); rateB.append(rb); bPlaying.append(B.isPlaying)
        // the page's preview of B (drawn from A while B isn't playing yet): entry + (A's beat − s) × mul, against B's own
        if B.isPlaying { previewErr.append(Double(entry) + (A.beatAt(frame: sA * sr) - Double(s)) - B.beatAt(frame: sB * sr)) }
    }
    // what the page shows for output sample g: its block's value, less the samples after g in the block (× the speed)
    func shownAt(_ shown: [Double], _ rate: (Int) -> Double, _ g: Int) -> Double { let k = g / n; return shown[k] - Double(n - 1 - g % n) / sr * rate(k) }
    func onsets(_ x: [Float]) -> [Int] { var r = [Int](), last = -100000; for (i, v) in x.enumerated() where abs(v) > 0.6 && i - last > Int(0.2 * sr) { r.append(i); last = i }; return r }
    func stats(_ e: [Double]) -> String { let a = e.map(abs).sorted(); return a.isEmpty ? "none" : String(format: "%d, median %.2f ms, worst %.2f ms", a.count, a[a.count / 2], a.last!) }
    // 1. A's clicks: the beat the playhead is on as each is heard (only while A's tone is down? clicks are louder: fine)
    var eA = [Double]()
    for g in onsets(outA.map { $0 }) { let t = shownAt(shownA, { _ in 1 }, g); if let b = ga.min(by: { abs($0 - t) < abs($1 - t) }), abs(b - t) < 0.1 { eA.append((t - b) * 1000) } }
    // 2. B's clicks, stretched (B plays at 120 / 126)
    var eB = [Double]()
    for g in onsets(outB) where bPlaying[g / n] { let t = shownAt(shownB, { rateB[$0] }, g); if let b = gb.min(by: { abs($0 - t) < abs($1 - t) }), abs(b - t) < 0.1 { eB.append((t - b) * 1000) } }
    // 3. A's tone cut at its beat 80, 4. B's vocals in at its beat bVoc: where each crosses half its level, by the playhead
    func level(_ x: [Float], from: Int, rising: Bool) -> Int? {
        var i = from
        while i + 64 < x.count { var m: Float = 0; for j in i..<(i + 64) { m = max(m, abs(x[j])) }; if rising ? m > 0.15 : m < 0.15 { return i + 32 }; i += 16 }
        return nil
    }
    let cutG = level(outA, from: Int((ga[cutAt] - 2) * sr), rising: false)
    let vocG = level(outB, from: Int(gb.count > 0 ? max(0, (ga[vocAt] - 2) * sr) : 0), rising: true)
    print("--visual: what AUTO-MODE draws against what's heard (offline; live adds the output device's latency to both)")
    print("   A's beat clicks under its playhead: " + stats(eA))
    print("   B's beat clicks under its playhead (stretched to \(String(format: "%.4f", rateB.last ?? 1))×): " + stats(eB))
    if let g = cutG { let t = shownAt(shownA, { _ in 1 }, g); print(String(format: "   A's other + bass cut (note drawn at its beat %d, %.3f s): half way when the playhead shows %.3f s: %+.2f ms (the move ends on the line: about −2.5 expected)", cutAt, ga[cutAt], t, (t - ga[cutAt]) * 1000)) }
    if let g = vocG { let t = shownAt(shownB, { rateB[$0] }, g), want = gb[0] + bVoc * 60 / 126; print(String(format: "   B's vocals in (note drawn at its beat %.0f, %.3f s): half way when its playhead shows %.3f s: %+.2f ms (starts on the line: about +2.5 expected)", bVoc, want, t, (t - want) * 1000)) }
    print("   B drawn from A (the preview) against B's own playhead: " + stats(previewErr.map { $0 * 60 / 126 * 1000 }) + " (in B's time)")
    exit(0)
}
// mixcheck --keychange <file.stem.mp4> [semitones]: a playing deck's music retuned mid-song (MASHUP does this on a
// vocal change): the output's level in 20 ms windows around the change, against the same song without it
// mixcheck --queue: a move not due yet doesn't hold up the queue. Deck 2's clock gets a move a minute ahead (a fill
// timed on a deck that then jumped back), then deck 1's clock a cue starting deck 2 and a stop on deck 1 a second in:
// both happen on time; the far one waits for its frame
if args.count > 1 && args[1] == "--queue" {
    let SR = sampleRate, n = Int(90 * SR)
    let silent = PCM([Float](repeating: 0, count: 2 * n)), st = [silent, silent, silent, silent], beats = (0..<200).map { Double($0) * 0.5 }
    // (deck 1 the master, deck 2 playing all along (the far move's clock), deck 3 cued in by deck 1's clock)
    let mx = Mixer(deckCount: 4), a = mx.decks[0], b = mx.decks[2], c = mx.decks[1]
    a.load(mix: nil, stems: st, beats: beats); b.load(mix: nil, stems: st, beats: beats); c.load(mix: nil, stems: st, beats: beats)
    mx.setMaster(0); a.play(); c.seek(frame: Int(10 * SR)); c.play()
    mx.schedule(clock: 1, frame: Int(70 * SR), target: 1, .deck(.gain(.vocals, 0, rampFrames: 1)))   // (a minute ahead)
    mx.schedule(clock: 0, frame: Int(1 * SR), target: 2, .cue(beat: 40, atClockBeat: 4))
    mx.schedule(clock: 0, frame: Int(1.5 * SR), target: 0, .deck(.stop))
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    var cueAt = -1.0, stopAt = -1.0, done = 0
    for i in 0..<Int(3 * SR) / 256 {
        mx.render(frames: 256, left: L, right: R)
        let t = Double((i + 1) * 256) / SR
        if cueAt < 0 && b.isPlaying { cueAt = t }
        if stopAt < 0 && !a.isPlaying { stopAt = t }
        done = mx.movesDone.load(ordering: .relaxed)
    }
    // deck 1 stopped: its clock's moves would fire now; the far move is on deck 2's (playing) clock: still waiting
    let ok = cueAt > 0.9 && cueAt < 1.1 && stopAt > 1.4 && stopAt < 1.6 && done == 2
    print(String(format: "queue: a move a minute ahead on deck 2's clock first; deck 3 cued at %.2f s (1.00), deck 1 stopped at %.2f s (1.50); moves done %d (2: the far one still waiting) — %@",
                 cueAt, stopAt, done, ok ? "OK" : "WRONG"))
    exit(ok ? 0 : 1)
}
// mixcheck --scratchmix: AUTO-MODE's scratch deck (deck 3, independent) apart from the set when asked (the scratch mix:
// the Rane's FX returns), and playing on while the set is paused (the set silent); the crossfader's scratch curve
if args.count > 1 && args[1] == "--scratchmix" {
    let SR = sampleRate, n = Int(10 * SR)
    func tone(_ A: Float, _ f: Double) -> PCM { var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { let v = A * Float(sin(2 * .pi * f * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }; return PCM(d) }
    let silent = PCM([Float](repeating: 0, count: 2 * n)), beats = (0..<40).map { Double($0) * 0.5 }
    let mx = Mixer(deckCount: 3), a = mx.decks[0], sd = mx.decks[2]
    a.load(mix: nil, stems: [silent, tone(0.3, 220), silent, silent], beats: beats)
    sd.load(mix: nil, stems: [silent, tone(0.3, 550), silent, silent], beats: beats)
    sd.independent.store(true, ordering: .releasing)
    mx.setMaster(0); a.play(); sd.play()
    let B = (0..<6).map { _ in UnsafeMutablePointer<Float>.allocate(capacity: 256) }
    func peaks(_ blocks: Int, apart: Bool) -> (m: Float, s: Float, i: Float) {
        var p: (m: Float, s: Float, i: Float) = (0, 0, 0)
        for _ in 0..<blocks {
            mx.render(frames: 256, mL: B[0], mR: B[1], sL: B[2], sR: B[3], iL: apart ? B[4] : nil, iR: apart ? B[5] : nil)
            for j in 0..<256 { p.m = max(p.m, abs(B[0][j])); p.s = max(p.s, abs(B[2][j])); if apart { p.i = max(p.i, abs(B[4][j])) } }
        }
        return p
    }
    _ = peaks(Int(SR) / 256, apart: false)   // (the stretchers primed)
    let together = peaks(100, apart: false), apart = peaks(100, apart: true)
    mx.paused.store(true, ordering: .releasing)
    let pausedApart = peaks(100, apart: true), pausedTogether = peaks(100, apart: false)
    // (the sharpest: full up to the Rane's last step but one, cut at the end; smooth: 0.75 in the middle)
    let xs: [Float] = [0, 0.5, 126 / 127, 1], ys: [Float] = [0, 1 / 127, 1], zs: [Float] = [0.5, 1]
    var c: [Float] = xs.map { Mixer.scratchCurve($0, side: 0) }
    c += ys.map { Mixer.scratchCurve($0, side: 1) }
    c += zs.map { Mixer.scratchCurve($0, side: 0, curve: 0) }
    let want: [Float] = [1, 1, 1, 0, 0, 1, 1, 0.75, 0]
    var curveOK = true
    for j in 0..<want.count where abs(want[j] - c[j]) > 2e-3 { curveOK = false }
    let setOK = together.m > 0.1 && together.s > 0.1 && apart.m > 0.1 && apart.s < 1e-4 && apart.i > 0.1
    let pausedOK = pausedApart.m < 1e-4 && pausedApart.i > 0.1 && pausedTogether.m < 1e-4 && pausedTogether.s > 0.1
    let ok = setOK && pausedOK && curveOK
    print(String(format: "scratch mix: set %.2f / scratch deck on the other pair %.2f; apart: other pair %.4f, own %.2f; paused: set %.4f, scratch deck %.2f (apart) %.2f (with the others); curve %@ — %@",
                 together.m, together.s, apart.s, apart.i, pausedApart.m, pausedApart.i, pausedTogether.s, c.map { String(format: "%.2f", $0) }.joined(separator: " "), ok ? "OK" : "WRONG"))
    exit(ok ? 0 : 1)
}
// mixcheck --scratchchan: the scratch mix's channels (the Rane: outputs 1-2 channel 1, 3-4 channel 2): the scratch
// deck alone on its controller deck's channel, the set's two decks together on the other (as loud as they were, kept
// under the ceiling when summed); the set's master on the scratch deck's channel when it comes on carries on, moved
// across within the block
if args.count > 1 && args[1] == "--scratchchan" {
    let n = 256, mx = Mixer(deckCount: 3)
    let ch = (0..<4).map { _ in UnsafeMutablePointer<Float>.allocate(capacity: n) }
    let sL = UnsafeMutablePointer<Float>.allocate(capacity: n), sR = UnsafeMutablePointer<Float>.allocate(capacity: n)
    sL.update(repeating: 0.5, count: n); sR.update(repeating: 0.5, count: n)
    func run(pair: Int, a: Float, b: Float) -> [Float] {   // set decks at `a` (channel 1) and `b` (channel 2): each output at the block's end
        mx.indepPair.store(pair, ordering: .releasing)
        var out = [Float](repeating: 0, count: 4)
        for _ in 0..<200 {   // (the limiter settled)
            ch[0].update(repeating: a, count: n); ch[1].update(repeating: a, count: n)
            ch[2].update(repeating: b, count: n); ch[3].update(repeating: b, count: n)
            mx.scratchMixCheck(n, ch[0], ch[1], ch[2], ch[3], sL, sR)
            for i in 0..<4 { out[i] = ch[i][n - 1] }
        }
        return out
    }
    let f = { (v: [Float]) in v.map { String(format: "%.2f", $0) }.joined(separator: " ") }
    let d1 = run(pair: 0, a: 0.3, b: 0)       // scratch deck on deck 1; the set's master was on channel 1: now on 2
    let d1b = run(pair: 0, a: 0.3, b: 0.2)    // mid-transition: both set decks, summed on channel 2
    let d2 = run(pair: 1, a: 0.3, b: 0.2)     // on deck 2: the set on channel 1
    let hot = run(pair: 0, a: 0.8, b: 0.8)    // loud overlap: no higher than the ceiling
    let near = { (x: Float, y: Float) in abs(x - y) < 0.01 }
    let ok = near(d1[0], 0.5) && near(d1[1], 0.5) && near(d1[2], 0.3) && near(d1[3], 0.3)
        && near(d1b[0], 0.5) && near(d1b[2], 0.5) && near(d2[2], 0.5) && near(d2[3], 0.5) && near(d2[0], 0.5)
        && hot[2] <= mx.ceiling * 1.002 && hot[2] > 0.85 && near(hot[0], 0.5)
    print("scratch deck on deck 1, set on channel 1: outputs 1-4 \(f(d1)); both set decks: \(f(d1b)); on deck 2: \(f(d2)); loud overlap: \(f(hot)) (ceiling \(String(format: "%.3f", mx.ceiling)), got \(String(format: "%.4f", hot[2]))) — \(ok ? "OK" : "WRONG")")
    exit(ok ? 0 : 1)
}
// mixcheck --cut: the crossfader's cut (Deck.setCut, the Kontrol S3's crossfader worked by the engine): a deck at
// full, cut to 0 — silent within 2 ms (the level's own 20 ms glide would still be at a third); back to 1 — full again
// within 2 ms; the level (setVolume) and the cut multiply
if args.count > 1 && args[1] == "--cut" {
    let SR = sampleRate, n = Int(10 * SR)
    var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { let v = 0.3 * Float(sin(2 * .pi * 220 * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }
    let silent = PCM([Float](repeating: 0, count: 2 * n))
    let mx = Mixer(deckCount: 2), a = mx.decks[0]
    a.load(mix: nil, stems: [silent, PCM(d), silent, silent], beats: (0..<40).map { Double($0) * 0.5 })
    mx.setMaster(0); a.play()
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 64), R = UnsafeMutablePointer<Float>.allocate(capacity: 64)
    func peak(_ ms: Double) -> Float {   // the loudest over the next `ms` (blocks of 64)
        var p: Float = 0
        for _ in 0..<max(1, Int(ms / 1000 * SR / 64)) { mx.render(frames: 64, left: L, right: R); for j in 0..<64 { p = max(p, abs(L[j])) } }
        return p
    }
    _ = peak(1000)   // (primed)
    let full = peak(50)
    a.setCut(0); _ = peak(2); let cut = peak(20)
    a.setCut(1); _ = peak(2); let back = peak(20)
    a.setVolume(0.25); _ = peak(200); let vol = peak(50)
    a.setCut(0.5); _ = peak(5); let both = peak(50)
    let ok = full > 0.1 && cut < 1e-4 && abs(back - full) < 0.02 * full && abs(both - vol * 0.5) < 0.03 * vol
    print(String(format: "cut: full %.3f · cut (after 2 ms) %.5f · back (after 2 ms) %.3f · level ¼ %.3f, × cut ½ %.3f — %@", full, cut, back, vol, both, ok ? "OK" : "WRONG"))
    exit(ok ? 0 : 1)
}
// mixcheck --eject: a playing deck ejected (TWO DECK's eject: dd.eject → Deck.unload): silent at once; play, a jog
// touch and a scratch on the empty deck do nothing (and don't crash); a new song loads and plays as usual
if args.count > 1 && args[1] == "--eject" {
    let SR = sampleRate, n = Int(10 * SR)
    var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { let v = 0.3 * Float(sin(2 * .pi * 220 * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }
    let silent = PCM([Float](repeating: 0, count: 2 * n))
    let mx = Mixer(deckCount: 2), a = mx.decks[0]
    a.load(mix: nil, stems: [silent, PCM(d), silent, silent], beats: (0..<40).map { Double($0) * 0.5 })
    mx.setMaster(0); a.play()
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 64), R = UnsafeMutablePointer<Float>.allocate(capacity: 64)
    func peak(_ ms: Double) -> Float {
        var p: Float = 0
        for _ in 0..<max(1, Int(ms / 1000 * SR / 64)) { mx.render(frames: 64, left: L, right: R); for j in 0..<64 { p = max(p, abs(L[j])) } }
        return p
    }
    _ = peak(500); let before = peak(50)
    a.stop(); a.clearScheduled(); a.unload()
    let after = peak(50)
    a.play(); a.scratch(true, from: 1000, platter: true); a.scratch(to: 5000, at: 0.1); let touched = peak(100); a.scratch(false)
    let empty = !a.isLoaded && !a.isPlaying
    a.load(mix: PCM(d), stems: nil, beats: (0..<40).map { Double($0) * 0.5 }); a.play(); _ = peak(500); let again = peak(50)
    let ok = before > 0.1 && after < 1e-4 && touched < 1e-4 && empty && again > 0.1
    print(String(format: "eject: playing %.3f · ejected %.5f · play / scratch on the empty deck %.5f (loaded %@) · a new song %.3f — %@", before, after, touched, a.isLoaded ? "yes" : "no", again, ok ? "OK" : "WRONG"))
    exit(ok ? 0 : 1)
}
// mixcheck --scratchstems: stems changed while the deck is read directly (here a vinyl stop's coast, the path a
// platter's scratch takes too): drums (a 200 Hz tone) on, vocals (a 900 Hz tone) off; mid-stop, vocals alone. What's
// heard after: the vocals' tone (the levels stayed as they were: the drums' tone)
if args.count > 1 && args[1] == "--scratchstems" {
    let SR = sampleRate, n = Int(20 * SR)
    func tone(_ f: Double) -> PCM { var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { let v = 0.3 * Float(sin(2 * .pi * f * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }; return PCM(d) }
    let silent = PCM([Float](repeating: 0, count: 2 * n))
    let mx = Mixer(), d = mx.decks[0]
    d.load(mix: nil, stems: [tone(200), silent, silent, tone(900)], beats: (0..<40).map { Double($0) * 0.5 })
    d.setGain(.vocals, 0, rampFrames: 1); mx.setMaster(0); d.play()
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    for _ in 0..<Int(SR) / 256 { mx.render(frames: 256, left: L, right: R) }
    d.brake(4)                                      // (4 s to a halt: read directly all the way)
    for _ in 0..<40 { mx.render(frames: 256, left: L, right: R) }
    d.setGain(.vocals, 1, rampFrames: 441); d.setGain(.drums, 0, rampFrames: 441)
    for _ in 0..<40 { mx.render(frames: 256, left: L, right: R) }
    var out = [Float](); for _ in 0..<16 { mx.render(frames: 256, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 256)) }
    // the playback slows (a few % over this short stretch): each tone's energy over a band around it
    func band(_ f0: Double) -> Double { var best = 0.0; for f in stride(from: f0 * 0.85, through: f0 * 1.02, by: 2) {
        var re = 0.0, im = 0.0; for (i, x) in out.enumerated() { let a = 2 * .pi * f * Double(i) / SR; re += Double(x) * cos(a); im += Double(x) * sin(a) }
        best = max(best, (re * re + im * im).squareRoot() / Double(out.count)) }; return best }
    let direct = d.direct != nil, dr = band(200), vo = band(900), ok = vo > 4 * dr && direct
    print(String(format: "stems changed mid vinyl stop: drums' tone %.4f, vocals' tone %.4f (read directly: %@) — %@", dr, vo, "\(direct)", ok ? "OK" : "WRONG"))
    exit(ok ? 0 : 1)
}
// mixcheck --jumpfade: a jump back with a fade-in (AUTO-MODE's jumps back to a verse): a steady tone, jumped from 10 s
// back to 5.0123 s (a different phase: a plain jump clicks there). With the fade: silent as it lands, full after the
// fade, no step bigger than the tone's own; without: full at once
if args.count > 1 && args[1] == "--jumpfade" {
    let SR = sampleRate, n = Int(14 * SR), f = 330.0, A: Float = 0.5
    var d = [Float](repeating: 0, count: 2 * n)
    for i in 0..<n { let v = A * Float(sin(2 * .pi * f * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }
    let silent = PCM([Float](repeating: 0, count: 2 * n)), tone = PCM(d)
    let at = Int(10 * SR), to = Int(5.0123 * SR), fade = Int(0.15 * SR)
    func run(_ fadeIn: Int) -> [Float] {
        let mx = Mixer()
        mx.decks[0].load(mix: nil, stems: [silent, tone, silent, silent], beats: (0..<30).map { Double($0) * 0.5 })
        mx.setMaster(0); mx.decks[0].seek(frame: Int(8 * SR)); mx.decks[0].play()
        mx.decks[0].schedule(.jump(to: to, fadeIn: fadeIn), atFrame: at)
        var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
        for _ in 0..<Int(4 * SR) / 256 { mx.render(frames: 256, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 256)) }
        let lat = mx.decks[0].inputLatency + mx.decks[0].outputLatency
        return Array(out[(at - Int(8 * SR) + lat)...])   // (from where the jump is heard)
    }
    func rms(_ x: [Float], _ a: Int, _ len: Int) -> Double { var s = 0.0; for i in a..<a + len { s += Double(x[i] * x[i]) }; return sqrt(s / Double(len)) }
    func db(_ v: Double) -> Double { 20 * log10(max(1e-9, v)) }
    let natural = Double(A) * 2 * .pi * f / SR   // the tone's own biggest step
    var bad = 0
    for fadeIn in [0, fade] {
        let x = run(fadeIn), full = rms(x, Int(0.5 * SR), 4096)
        let w = Int(0.01 * SR), first = rms(x, 0, w), mid = rms(x, fade / 2 - w / 2, w), after = rms(x, fade + w, w)
        var step = 0.0; for i in 1..<Int(0.02 * SR) { step = max(step, Double(abs(x[i] - x[i - 1]))) }
        let ok = fadeIn == 0 ? true : db(first / full) < -15 && abs(db(mid / full) + 6) < 3 && abs(db(after / full)) < 0.5
        if !ok { bad += 1 }
        print(String(format: "jump back%@: first 10 ms %.1f dB, half way %.1f dB, after the fade %.1f dB · biggest step %.3f (the tone's own %.3f) — %@",
                     fadeIn == 0 ? " (no fade)" : String(format: ", %.0f ms fade-in", Double(fadeIn) / SR * 1000), db(first / full), db(mid / full), db(after / full),
                     step, natural, fadeIn == 0 ? "(before)" : ok ? "OK" : "WRONG"))
    }
    exit(bad == 0 ? 0 : 1)
}
if args.count > 2 && args[1] == "--keychange" {
    let tr = try await decodeTracks(URL(fileURLWithPath: args[2]), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }, semis = Float(args.count > 3 ? Double(args[3]) ?? -2 : -2)
    func render(_ change: Bool) -> [Float] {
        let mx = Mixer()
        mx.decks[0].load(mix: nil, stems: stems, beats: (0..<400).map { Double($0) * 0.5 })
        mx.setMaster(0); mx.decks[0].seek(frame: Int(60 * sampleRate)); mx.decks[0].play()
        if change { mx.decks[0].schedule(.key(.music, semis), atFrame: Int(63 * sampleRate)) }
        var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        for _ in 0..<(Int(6 * sampleRate) / 512) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
        return out
    }
    let w = Int(0.02 * sampleRate)
    let db = { (x: [Float]) in stride(from: 0, to: x.count - w, by: w).map { i -> Double in var s = 0.0; for j in i..<i + w { s += Double(x[j] * x[j]) }; return 10 * log10(max(1e-12, s / Double(w))) } }
    let a = db(render(false)), b = db(render(true))
    let at = Int(3 / 0.02)
    print(String(format: "key %+.0f at 3.00 s; level (dB) in 20 ms windows, without → with the change:", semis))
    for i in stride(from: at - 5, to: at + 40, by: 1) where abs(b[i] - a[i]) > 6 || b[i] < -50 {
        print(String(format: "  %.2f s  %6.1f → %6.1f", Double(i) * 0.02, a[i], b[i]))
    }
    let worst = (at..<(at + 40)).map { b[$0] - a[$0] }.min() ?? 0
    print(String(format: "biggest drop vs the unchanged song in the 0.8 s after: %.1f dB", worst) + (worst > -12 ? "  OK (no gap)" : "  GAP"))
    exit(0)
}
let grid = try JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[1]))) as! [String: Any]
let beatsA = (grid["beats"] as! [NSNumber]).map(\.doubleValue)
let SR = sampleRate

/// A "drums" stem with a short click on every beat of `beats`, other stems silent.
func clickStems(_ beats: [Double], seconds: Double) -> [PCM] {
    let n = Int(seconds * SR)
    var d = [Float](repeating: 0, count: 2 * n)
    for b in beats {
        let f = Int((b * SR).rounded()); guard f + 400 < n else { continue }
        for i in 0..<400 { let v = Float(sin(Double(i) * 2 * .pi * 2000 / SR) * exp(-Double(i) / 80)); d[2 * (f + i)] = v; d[2 * (f + i) + 1] = v }
    }
    let silent = [Float](repeating: 0, count: 2 * n)
    return [PCM(d), PCM(silent), PCM(silent), PCM(silent)]
}
/// Onset times (output frames) of clicks in a mono signal: the frame where the envelope first crosses half its local peak.
func onsets(_ x: [Float], minGap: Int) -> [Double] {
    var env = [Float](repeating: 0, count: x.count); var e: Float = 0
    for i in 0..<x.count { e = max(abs(x[i]), e * 0.995); env[i] = e }
    var out: [Double] = []; var i = 0
    while i < x.count {
        if env[i] > 0.05 {
            var pk: Float = 0; for j in i..<min(x.count, i + 600) { pk = max(pk, env[j]) }
            var k = i; while k < x.count && env[k] < pk * 0.5 { k += 1 }
            out.append(Double(k)); i += minGap
        } else { i += 1 }
    }
    return out
}

func onsetsLow(_ x: [Float], minGap: Int) -> [Double] {
    var env = [Float](repeating: 0, count: x.count); var e: Float = 0
    for i in 0..<x.count { e = max(abs(x[i]), e * 0.995); env[i] = e }
    var out: [Double] = []; var i = 0; var floor_: Float = 0
    while i < x.count {
        if env[i] > max(0.004, floor_ * 3) {
            var pk: Float = 0; for j in i..<min(x.count, i + 600) { pk = max(pk, env[j]) }
            var k = i; while k < x.count && env[k] < pk * 0.5 { k += 1 }
            out.append(Double(k)); i += minGap; floor_ = 0
        } else { floor_ = max(floor_ * 0.9999, env[i]); i += 1 }
    }
    return out
}

// ---- 1. keylock: a 440 Hz tone at +5% speed stays at 440 Hz
do {
    let mx = Mixer()
    let secs = 12.0, n = Int(secs * SR)
    var s = [Float](repeating: 0, count: 2 * n)
    for i in 0..<n { let v = Float(0.5 * sin(Double(i) * 2 * .pi * 440 / SR)); s[2 * i] = v; s[2 * i + 1] = v }
    let beats = stride(from: 0.0, to: secs, by: 0.5).map { $0 }   // 120 BPM
    mx.decks[0].load(mix: PCM(s), stems: nil, beats: beats)
    mx.setMaster(0); mx.setTempo(bpm: 126)   // +5%
    mx.decks[0].play()
    var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
    for _ in 0..<(Int(8 * SR) / 512) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
    let seg = Array(out[Int(2 * SR)..<Int(7 * SR)])
    var zc = 0; for i in 1..<seg.count where seg[i - 1] < 0 && seg[i] >= 0 { zc += 1 }
    let hz = Double(zc) / 5.0
    print(String(format: "1. Keylock: 440 Hz tone played at +5%% speed (rate %.3f) comes out at %.1f Hz %@", mx.rate(of: 0), hz, abs(hz - 440) < 2 ? "OK" : "PITCH CHANGED"))
}

// ---- 2. sync: deck B (a faster, wobbling grid) locked to deck A's real grid, then a tempo glide
do {
    let mx = Mixer()
    let secs = min(beatsA.last! - 2, 330.0)
    let a = beatsA.filter { $0 < secs }
    var b: [Double] = []; var t = 0.3
    var i = 0
    while t < secs { b.append(t); let base = 60 / (75.0 * 1.04); t += base * (1 + 0.01 * sin(Double(i) / 23)); i += 1 }  // ~78 BPM ±1%
    mx.decks[0].load(mix: nil, stems: clickStems(a, seconds: secs + 1), beats: a)
    mx.decks[1].load(mix: nil, stems: clickStems(b, seconds: secs + 1), beats: b)
    mx.setMaster(0); mx.setTempo(bpm: 0)
    mx.decks[0].play()
    mx.decks[1].seek(frame: Int(b[8] * SR))
    mx.decks[1].play()
    mx.lock()   // B's beat 8 lines up with A's beat 0 (phase lock keeps the 8-beat offset it starts with)
    let bpmA = 60 / ((a[40] - a[8]) / 32)
    mx.tempoRamp(fromBeat: 120, toBeat: 184, bpm0: bpmA, bpm1: bpmA * 1.05)   // +5% over 64 beats, then holds
    let n = 512, total = Int((secs - 10) * SR) / n
    var outA = [Float](), outB = [Float]()
    outA.reserveCapacity(total * n); outB.reserveCapacity(total * n)
    let aL = UnsafeMutablePointer<Float>.allocate(capacity: n), aR = UnsafeMutablePointer<Float>.allocate(capacity: n)
    let bL = UnsafeMutablePointer<Float>.allocate(capacity: n), bR = UnsafeMutablePointer<Float>.allocate(capacity: n)
    let t0 = Date()
    for _ in 0..<total {
        mx.render(frames: n, mL: aL, mR: aR, sL: bL, sR: bR)
        outA += Array(UnsafeBufferPointer(start: aL, count: n)); outB += Array(UnsafeBufferPointer(start: bL, count: n))
    }
    let took = -t0.timeIntervalSinceNow, audio = Double(total * n) / SR
    let oa = onsets(outA, minGap: Int(0.25 * SR)), ob = onsets(outB, minGap: Int(0.25 * SR))
    var errs: [Double] = []
    for x in oa where x > 10 * SR {   // after the lock has settled
        if let y = ob.min(by: { abs($0 - x) < abs($1 - x) }), abs(y - x) < 0.2 * SR { errs.append((y - x) / SR * 1000) }
    }
    let sorted = errs.map(abs).sorted()
    let p50 = sorted[sorted.count / 2], p99 = sorted[Int(Double(sorted.count) * 0.99)], mx_ = sorted.last!
    print(String(format: "2. Sync over %.0f s (deck B ~4%% faster, tempo wobbling ±1%%, then a +5%% glide): %d click pairs · error median %.2f ms, 99%% %.2f ms, worst %.2f ms %@",
                 audio, errs.count, p50, p99, mx_, p99 < 1 ? "OK" : "TOO LOOSE"))
    print(String(format: "   rates at the end: master %.4f, follower %.4f · offline render speed: %.0f× real time (two decks)", mx.rate(of: 0), mx.rate(of: 1), audio / took))
}

// ---- 3. scheduled actions fire on their exact frame
do {
    let mx = Mixer()
    let secs = 60.0
    let a = beatsA.filter { $0 < secs }
    mx.decks[0].load(mix: nil, stems: clickStems(a, seconds: secs + 1), beats: a)
    mx.setMaster(0); mx.decks[0].play()
    let frames = [Int(a[16] * SR), Int(a[24] * SR), Int(a[32] * SR)]
    mx.decks[0].schedule(.gain(.drums, 0, rampFrames: 64), atFrame: frames[0])
    mx.decks[0].schedule(.jump(to: Int(a[8] * SR)), atFrame: frames[1])
    mx.decks[0].schedule(.gain(.drums, 1, rampFrames: 64), atFrame: frames[2])
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
    var fired: [Int] = []; var last = 0
    for _ in 0..<(Int(40 * SR) / 512) {
        mx.render(frames: 512, left: L, right: R)
        let k = mx.decks[0].actionsFired.load(ordering: .relaxed)
        if k > last { fired.append(mx.decks[0].lastActionFrame.load(ordering: .relaxed)); last = k }
    }
    print("3. Actions: scheduled at frames \(frames), fired at \(fired) \(fired.count == 3 && fired[0] == frames[0] && fired[2] == frames[2] ? "OK" : "OFF") (the jump continues 8 beats back, so the 3rd lands later in time but on its frame)")
}

// ---- 4. echo-out: vocals cut on a beat, the last beat repeats on the grid and fades
do {
    let mx = Mixer()
    let secs = 40.0
    let a = beatsA.filter { $0 < secs }
    let c = clickStems(a, seconds: secs + 1)
    mx.decks[0].load(mix: nil, stems: [c[1], c[1], c[1], c[0]], beats: a)   // the clicks as the vocal stem
    mx.setMaster(0); mx.decks[0].play()
    let cut = Int(a[16] * SR), beatLen = Int((a[17] - a[16]) * SR)
    mx.decks[0].schedule(.echoOut(.vocals, delayFrames: beatLen, feedback: 0.6), atFrame: cut)
    var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
    for _ in 0..<(Int(30 * SR) / 512) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
    let lat = Double(mx.decks[0].inputLatency + mx.decks[0].outputLatency)
    // repeats are quieter each time: find them with a lower threshold, on the stretch of audio after the cut
    let tail = Array(out[max(0, cut - Int(lat))...])
    let on = onsetsLow(tail, minGap: Int(0.25 * SR)).map { $0 + Double(max(0, cut - Int(lat))) }
    var peaks: [Float] = []
    for o in on.prefix(8) { var pk: Float = 0; for j in Int(o)..<min(out.count, Int(o) + 2000) { pk = max(pk, abs(out[j])) }; peaks.append(pk) }
    let gaps = zip(on.prefix(8), on.prefix(8).dropFirst()).map { ($1 - $0) / Double(beatLen) }
    print("4. Echo-out: repeats every " + gaps.map { String(format: "%.3f", $0) }.joined(separator: ", ") + " beats; levels " + peaks.map { String(format: "%.2f", $0) }.joined(separator: " → ") +
          ((gaps.allSatisfy { abs($0 - 1) < 0.02 } && zip(peaks, peaks.dropFirst()).allSatisfy { $1 < $0 }) ? "  OK (on the grid, fading)" : "  CHECK"))
}

// ---- 5. live: two real stem tracks through the sound card (silent), locked, with a tempo glide
if let i = args.firstIndex(of: "--live"), let secs = Double(args[i + 1]), let stemFile = args.firstIndex(of: "--stems").map({ args[$0 + 1] }) {
    let tr = try await decodeTracks(URL(fileURLWithPath: stemFile), only: [1, 2, 3, 4])
    let stems = (1...4).map { tr[$0]! }
    let mx = Mixer()
    mx.decks[0].load(mix: nil, stems: stems, beats: beatsA); mx.decks[1].load(mix: nil, stems: stems, beats: beatsA)
    mx.setMaster(0); mx.decks[0].seek(frame: Int(beatsA[16] * SR)); mx.decks[1].seek(frame: Int(beatsA[80] * SR))
    mx.decks[0].play(); mx.decks[1].play(); mx.lock()
    let bpm = 60 / ((beatsA[48] - beatsA[16]) / 32)
    mx.tempoRamp(fromBeat: 24, toBeat: 88, bpm0: bpm, bpm1: bpm * 1.05)
    try mx.startOutput(bufferFrames: 256, volume: 0)
    try await Task.sleep(nanoseconds: UInt64(secs * 1e9))
    mx.engine.stop()
    print(String(format: "5. Live, two stretched stem decks locked + tempo glide, %.0f s: %d callbacks, %d late, slowest render %.2f ms of a %.1f ms budget · beats apart at the end: %.4f",
                 secs, mx.callbacks.load(ordering: .relaxed), mx.lateCallbacks.load(ordering: .relaxed), Double(mx.maxRenderNanos.load(ordering: .relaxed)) / 1e6, 256 / SR * 1000,
                 mx.heardBeat(1) - mx.heardBeat(0)))
}

// ---- 6. a whole transition through the mixer's timed moves (deck A → deck B), measured from the audio
do {
    let mx = Mixer()
    let secs = 200.0
    let a = beatsA.filter { $0 < secs }
    var b: [Double] = []; var t = 0.25; var i = 0
    while t < secs { b.append(t); t += 60 / (75.0 * 1.03) * (1 + 0.008 * sin(Double(i) / 17)); i += 1 }   // ~77 BPM, wobbling
    let ca = clickStems(a, seconds: secs + 1)
    mx.decks[0].load(mix: nil, stems: [ca[1], ca[1], ca[1], ca[0]], beats: a)   // A's clicks on its vocals (on until the end)
    mx.decks[1].load(mix: nil, stems: clickStems(b, seconds: secs + 1), beats: b)  // B's on its drums (in from the swap)
    mx.setMaster(0); mx.decks[0].seek(frame: Int(a[0] * SR)); mx.decks[0].play()
    let A = mx.decks[0], B = mx.decks[1]
    let fA = { (beat: Int) in Int((a[beat] * SR).rounded()) }, fB = { (beat: Int) in Int((b[beat] * SR).rounded()) }
    let s = 64, entry = 0, loopLen = 16, verse = 96, end = s + 48          // A's beat numbers / B's beat numbers
    let bpmA = 60 / ((a[s] - a[s - 32]) / 32), bpmB = 60 / ((b[60] - b[28]) / 32)
    // 2 bars before the start, B starts silently, its beat `entry - 8` lined up with A's beat `s - 8`
    mx.schedule(clock: 0, frame: fA(s - 8), target: 1, .cue(beat: Double(entry - 8), atClockBeat: Double(s - 8)))
    mx.schedule(clock: 0, frame: fA(s) - 220, target: 0, .deck(.gain(.drums, 0, rampFrames: 220)))     // A drums out, ending on the 1
    mx.schedule(clock: 0, frame: fA(s), target: 1, .deck(.gain(.drums, 1, rampFrames: 220)))           // B drums in from the 1
    mx.schedule(clock: 0, frame: fA(s), target: 1, .deck(.loop(start: fB(entry), end: fB(entry + loopLen))))
    mx.schedule(clock: 0, frame: fA(s), target: 0, .tempoRamp(fromBeat: Double(s), toBeat: Double(end), bpm0: bpmA, bpm1: bpmB))
    mx.schedule(clock: 0, frame: fA(end), target: 1, .deck(.loopOff))
    mx.schedule(clock: 0, frame: fA(end), target: 1, .deck(.jump(to: fB(verse))))
    mx.schedule(clock: 0, frame: fA(end), target: 1, .setMaster(bpm: 0))
    mx.schedule(clock: 0, frame: fA(end), target: 0, .unlock)
    // render both decks apart; deck 0 is A throughout (render puts the master in the first buffers, so map by index)
    let n = 256, total = Int(150 * SR) / n
    var outA = [Float](), outB = [Float]()
    let b1 = UnsafeMutablePointer<Float>.allocate(capacity: n), b2 = UnsafeMutablePointer<Float>.allocate(capacity: n)
    let b3 = UnsafeMutablePointer<Float>.allocate(capacity: n), b4 = UnsafeMutablePointer<Float>.allocate(capacity: n)
    var bAt = [Int](), masterSwitchAt = -1, jumpSeen = -1
    for k in 0..<total {
        let mIdx = mx.masterIndex
        mx.render(frames: n, mL: b1, mR: b2, sL: b3, sR: b4)
        let (pa, pb) = mIdx == 0 ? (b1, b3) : (b3, b1)
        outA += Array(UnsafeBufferPointer(start: pa, count: n)); outB += Array(UnsafeBufferPointer(start: pb, count: n))
        if masterSwitchAt < 0 && mx.masterIndex == 1 { masterSwitchAt = k * n }
        if jumpSeen < 0 && B.position > fB(verse) - 2 * n && B.position < fB(verse) + 4 * n { jumpSeen = k * n }
        bAt.append(B.position)
    }
    _ = A
    let oa = onsets(outA, minGap: Int(0.25 * SR)), ob = onsets(outB, minGap: Int(0.25 * SR))
    // B's clicks pair with A's (A's drums are off from the start, but its clicks were rendered before that; after
    // A stops, compare B with A's beat grid continued): use pairs while both have clicks
    var errs: [Double] = []
    for x in ob where masterSwitchAt < 0 || x < Double(masterSwitchAt) { if let y = oa.min(by: { abs($0 - x) < abs($1 - x) }), abs(y - x) < 0.1 * SR { errs.append((x - y) / SR * 1000) } }
    let sorted = errs.map(abs).sorted()
    print("6. diagnostics: A onsets \(oa.count), B onsets \(ob.count), pairs \(errs.count), moves done \(mx.movesDone.load(ordering: .relaxed)), B playing \(B.isPlaying), B pos at 30 s \(bAt.count > Int(30 * SR) / n ? bAt[Int(30 * SR) / n] : -1), at 60 s \(bAt.count > Int(60 * SR) / n ? bAt[Int(60 * SR) / n] : -1)")
    guard !sorted.isEmpty else { print("   no click pairs: B never sounded alongside A"); exit(1) }
    print(String(format: "6. Transition through timed moves: B came in, looped, jumped, took over · %d paired clicks while both played · error median %.2f ms, 99%% %.2f ms, worst %.2f ms %@",
                 errs.count, sorted[sorted.count / 2], sorted[Int(Double(sorted.count) * 0.99)], sorted.last!, sorted[Int(Double(sorted.count) * 0.99)] < 1 ? "OK" : "TOO LOOSE"))
    print(String(format: "   moves done %d of 9 · B became master at %.2f s (A's beat %d is at %.2f s) · B jumped to its beat %d at %.2f s",
                 mx.movesDone.load(ordering: .relaxed), Double(masterSwitchAt) / SR, end, a[end], verse, Double(jumpSeen) / SR))
    let bAfter = B.isPlaying, aAfter = A.isPlaying
    print("   after the hand-over: B playing \(bAfter), A still playing \(aAfter) (A stops when the plan says so; here it was just unlocked)")
}

// ---- 7. pause freezes everything; a move on a deck whose track ended doesn't hold up the queue
do {
    let mx = Mixer()
    var a: [Double] = [], b: [Double] = []
    for k in 0..<24 { a.append(0.5 + Double(k) * 0.5) }      // A: 120 BPM, its audio ends at 13 s
    for k in 0..<120 { b.append(0.5 + Double(k) * 0.5) }     // B: 60 s
    mx.decks[0].load(mix: nil, stems: clickStems(a, seconds: 13), beats: a)
    mx.decks[1].load(mix: nil, stems: clickStems(b, seconds: 61), beats: b)
    mx.setMaster(0); mx.decks[0].seek(frame: Int(a[0] * SR)); mx.decks[0].play()
    let f = { (t: Double) in Int(t * SR) }
    mx.schedule(clock: 0, frame: f(a[4]), target: 1, .cue(beat: 0, atClockBeat: 4))
    mx.schedule(clock: 0, frame: f(20), target: 0, .deck(.stop))                                  // after A's end: stale
    mx.schedule(clock: 0, frame: f(21), target: 1, .deck(.gain(.vocals, 1, rampFrames: 64)))       // stale too
    mx.schedule(clock: 0, frame: f(22), target: 1, .setMaster(bpm: 0))
    mx.schedule(clock: 0, frame: f(22), target: 0, .unlock)
    let n = 256, buf = (0..<4).map { _ in UnsafeMutablePointer<Float>.allocate(capacity: n) }
    let run = { (secs: Double) in for _ in 0..<Int(secs * SR) / n { mx.render(frames: n, mL: buf[0], mR: buf[1], sL: buf[2], sR: buf[3]) } }
    run(1)                                                    // before the cue (A's beat 4 is at 2.5 s)
    mx.paused.store(true, ordering: .sequentiallyConsistent)
    let p0 = mx.decks[0].position, d0 = mx.movesDone.load(ordering: .relaxed)
    run(5)
    let frozen = mx.decks[0].position == p0 && mx.movesDone.load(ordering: .relaxed) == d0 && !mx.decks[1].isPlaying
    mx.paused.store(false, ordering: .sequentiallyConsistent)
    run(16)
    let done = mx.movesDone.load(ordering: .relaxed)
    print("7. Pause: A held at frame \(p0), no move fired, B not started while paused \(frozen ? "OK" : "OFF")")
    print("   after A's track ended: moves done \(done) of 5, master deck \(mx.masterIndex), B playing \(mx.decks[1].isPlaying), A playing \(mx.decks[0].isPlaying) \(done == 5 && mx.masterIndex == 1 && mx.decks[1].isPlaying && !mx.decks[0].isPlaying ? "OK" : "OFF")")
}

// ---- 8. transition effects: a 1-bar fade is linear and on time; filter sweeps out / in; an echo on the drums
do {
    let secs = 12.0, n = Int(secs * SR)
    func tones(_ fs: [Double]) -> PCM {   // a steady stereo mix of sine tones
        var d = [Float](repeating: 0, count: 2 * n)
        for i in 0..<n { var v = 0.0; for f in fs { v += sin(2 * .pi * f * Double(i) / SR) }; d[2 * i] = Float(v * 0.25); d[2 * i + 1] = Float(v * 0.25) }
        return PCM(d)
    }
    let silent = PCM([Float](repeating: 0, count: 2 * n)), both = tones([100, 5000])
    /// level of a frequency over a window (Goertzel), in dB
    func level(_ x: [Float], _ f: Double, at: Int, len: Int = 4096) -> Double {
        let w = 2 * cos(2 * .pi * f / SR); var s1 = 0.0, s2 = 0.0
        for i in at..<min(x.count, at + len) { let s0 = Double(x[i]) + w * s1 - s2; s2 = s1; s1 = s0 }
        return 10 * log10(max(1e-12, (s1 * s1 + s2 * s2 - w * s1 * s2) / Double(len * len)))
    }
    /// render deck 0 (other+bass = `pcm`, the rest silent) with `moves` at frames; returns the output (left) aligned to source frames
    func render(_ pcm: PCM, drums: PCM? = nil, _ moves: [(Int, Action)]) -> [Float] {
        let mx = Mixer()
        mx.decks[0].load(mix: nil, stems: [drums ?? silent, pcm, silent, silent], beats: (0..<30).map { Double($0) * 0.5 })
        mx.setMaster(0); mx.decks[0].play()
        for (f, a) in moves { mx.decks[0].schedule(a, atFrame: f) }
        var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        for _ in 0..<(n / 512 - 4) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
        let lat = mx.decks[0].inputLatency + mx.decks[0].outputLatency
        return Array(out[lat...])
    }
    let bar = Int(2 * SR), f0 = Int(3 * SR)   // a 2-second bar from 3 s
    // fade out over a bar: half way ≈ -6 dB, at the end silent
    let fo = render(tones([440]), [(f0, .gain(.otherBass, 0, rampFrames: bar))])
    let l0 = level(fo, 440, at: f0 - 8192), lh = level(fo, 440, at: f0 + bar / 2 - 2048), le = level(fo, 440, at: f0 + bar + 2048)
    print(String(format: "8. Fade out over a bar: %.1f dB half way, %.1f dB after", lh - l0, le - l0) + (abs(lh - l0 + 6) < 1.5 && le - l0 < -60 ? "  OK (linear, on time)" : "  CHECK"))
    // high-pass sweep out: the 100 Hz tone goes, the 5 kHz one stays
    let hp = render(both, [(f0, .sweep(.otherBass, highPass: true, from: 40, to: 6000, frames: bar, bypassAtEnd: false))])
    let lowDrop = level(hp, 100, at: f0 + bar - 4096) - level(hp, 100, at: f0 - 8192), highDrop = level(hp, 5000, at: f0 + bar / 4) - level(hp, 5000, at: f0 - 8192)
    print(String(format: "   High-pass out: 100 Hz %.1f dB at the end of the bar, 5 kHz %.1f dB a quarter in", lowDrop, highDrop) + (lowDrop < -30 && highDrop > -3 ? "  OK" : "  CHECK"))
    // low-pass sweep in: 5 kHz muffled at first, all back (filter off) after the bar
    let lp = render(both, [(f0, .sweep(.otherBass, highPass: false, from: 200, to: 18000, frames: bar, bypassAtEnd: true))])
    let early = level(lp, 5000, at: f0 + 512) - level(lp, 5000, at: f0 - 8192), after = level(lp, 5000, at: f0 + bar + 4096) - level(lp, 5000, at: f0 - 8192)
    print(String(format: "   Low-pass in: 5 kHz %.1f dB at the start, %.1f dB after the bar", early, after) + (early < -20 && abs(after) < 0.5 ? "  OK (opens, then off)" : "  CHECK"))
    // echo on the drums: cut on the 1, the last beat repeats
    let a = (0..<30).map { Double($0) * 0.5 }, clicks = clickStems(a, seconds: secs)[0]
    let ec = render(silent, drums: clicks, [(Int(a[8] * SR), .echoOut(.drums, delayFrames: Int(0.5 * SR), feedback: 0.6))])
    let after8 = onsetsLow(Array(ec[Int(a[8] * SR)...]), minGap: Int(0.25 * SR)).prefix(4).map { ($0 / (0.5 * SR)).rounded() }
    print("   Echo on the drums: repeats \(after8.count) beats after the cut, on beats \(after8.map { Int($0) })" + (after8.count >= 3 ? "  OK" : "  CHECK"))
}

// ---- 9. key change: the music moves 2 semitones up, the vocals stay; position and speed don't change
do {
    let secs = 8.0, n = Int(secs * SR)
    func tone(_ f: Double) -> PCM { var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { let v = Float(0.3 * sin(2 * .pi * f * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }; return PCM(d) }
    let silent = PCM([Float](repeating: 0, count: 2 * n))
    func pitch(_ x: [Float], at: Int, len: Int = 16384) -> Double {   // the strongest frequency 300-700 Hz, 0.1 Hz steps
        var best = 0.0, bf = 0.0
        for k in 3000...7000 { let f = Double(k) / 10, w = 2 * cos(2 * .pi * f / SR); var s1 = 0.0, s2 = 0.0
            for i in at..<at + len { let s0 = Double(x[i]) + w * s1 - s2; s2 = s1; s1 = s0 }
            let p = s1 * s1 + s2 * s2 - w * s1 * s2; if p > best { best = p; bf = f } }
        return bf
    }
    func run(music: Double, vocals: Double, _ moves: [(Int, Action)]) -> (out: [Float], pos: Int) {
        let mx = Mixer()
        mx.decks[0].load(mix: nil, stems: [silent, music > 0 ? tone(music) : silent, silent, vocals > 0 ? tone(vocals) : silent], beats: (0..<20).map { Double($0) * 0.5 })
        mx.setMaster(0); mx.decks[0].play()
        for (f, a) in moves { mx.decks[0].schedule(a, atFrame: f) }
        var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        for _ in 0..<(Int(6 * SR) / 512) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
        return (out, mx.decks[0].position)
    }
    let at = Int(2 * SR)
    let plain = run(music: 440, vocals: 0, []), up = run(music: 440, vocals: 0, [(at, .key(.music, 2))])
    let before = pitch(up.out, at: at - 20000), after = pitch(up.out, at: at + 20000)
    print(String(format: "9. Key +2 on the music: %.1f Hz before, %.1f Hz after (493.9 expected); position after 6 s %d vs %d unshifted",
                 before, after, up.pos, plain.pos) + (abs(before - 440) < 1 && abs(after - 493.9) < 1.5 && up.pos == plain.pos ? "  OK (tempo and grid untouched)" : "  CHECK"))
    let mixed = run(music: 0, vocals: 330, [(at, .key(.music, -3))])
    let v = pitch(mixed.out, at: at + 20000)
    print(String(format: "   Vocals keep their key when only the music moves: %.1f Hz (330 expected)", v) + (abs(v - 330) < 1 ? "  OK" : "  CHECK"))
}

// ---- 10. a vocal stem turned off is silent: after a cut (also with the key moved), after an echo-out once its tail
// has gone, and on the incoming deck before its vocals come in
do {
    let secs = 14.0, n = Int(secs * SR)
    func tone(_ f: Double, _ a: Double = 0.3) -> PCM { var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { let v = Float(a * sin(2 * .pi * f * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }; return PCM(d) }
    let silent = PCM([Float](repeating: 0, count: 2 * n)), beats = (0..<40).map { Double($0) * 0.5 }
    func level(_ x: [Float], _ f: Double, at: Int, len: Int = 8192) -> Double {
        let w = 2 * cos(2 * .pi * f / SR); var s1 = 0.0, s2 = 0.0
        for i in at..<min(x.count, at + len) {   // Hann-windowed: the loud music tone mustn't leak into the vocal's bin
            let h = 0.5 - 0.5 * cos(2 * .pi * Double(i - at) / Double(len))
            let s0 = Double(x[i]) * h + w * s1 - s2; s2 = s1; s1 = s0 }
        return 10 * log10(max(1e-20, (s1 * s1 + s2 * s2 - w * s1 * s2) / Double(len * len)))
    }
    func rms(_ x: [Float], at: Int, len: Int) -> Double { var s = 0.0; for i in at..<at + len { s += Double(x[i] * x[i]) }; return 10 * log10(max(1e-20, s / Double(len))) }
    func run(_ moves: [(Int, Action)], key: Float = 0) -> [Float] {
        let mx = Mixer()
        mx.decks[0].load(mix: nil, stems: [silent, tone(110), silent, tone(440)], beats: beats)   // music 110 Hz, vocals 440 Hz
        mx.setMaster(0); mx.decks[0].setKey(.all, key); mx.decks[0].play()
        for (f, a) in moves { mx.decks[0].schedule(a, atFrame: f) }
        var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        for _ in 0..<(Int(12 * SR) / 512) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
        return out
    }
    let cut = Int(3 * SR), v = 440.0
    let a = run([(cut, .gain(.vocals, 0, rampFrames: 220))])
    let on = level(a, v, at: cut - 20000), off = level(a, v, at: cut + Int(SR)), music = level(a, 110, at: cut + Int(SR)) - level(a, 110, at: cut - 20000)
    print(String(format: "10. Vocals cut: 440 Hz %.0f dB below where it played, 1 s later (music %+.1f dB)", on - off, music) + (on - off > 90 && abs(music) < 0.5 ? "  OK (silent)" : "  CHECK"))
    let k = run([(cut, .gain(.vocals, 0, rampFrames: 220))], key: 2), vk = v * pow(2, 2.0 / 12)
    let kon = level(k, vk, at: cut - 20000), koff = level(k, vk, at: cut + Int(SR))
    print(String(format: "    Vocals cut with the key moved +2: %.0f dB down 1 s later", kon - koff) + (kon - koff > 90 ? "  OK (silent)" : "  CHECK"))
    let e = run([(cut, .echoOut(.vocals, delayFrames: Int(0.5 * SR), feedback: 0.55))])
    let tail = stride(from: 0, to: 12, by: 1).map { level(e, v, at: cut + Int(Double($0) * 0.5 * SR) + 2000, len: 4096) - on }
    let gone = tail.firstIndex { $0 < -60 }
    print("    Echo-out on the vocals: the tail, beat by beat (dB): " + tail.prefix(10).map { String(format: "%.0f", $0) }.joined(separator: " ") +
          (gone != nil ? "  → below -60 dB after \(gone!) beats  OK" : "  CHECK"))
    // the incoming deck: cued (silent) 2 s in, its vocals stay silent until their own move
    let mx = Mixer()
    mx.decks[0].load(mix: nil, stems: [silent, tone(110), silent, silent], beats: beats)
    mx.decks[1].load(mix: nil, stems: [silent, tone(220), silent, tone(660)], beats: beats)
    mx.decks[1].setGain(.vocals, 1, rampFrames: 1)    // left over from its last song
    mx.setMaster(0); mx.decks[0].play()
    let c = Int(2 * SR), inAt = Int(6 * SR)
    mx.schedule(clock: 0, frame: c, target: 1, .cue(beat: 4, atClockBeat: 4))
    mx.schedule(clock: 0, frame: c + Int(SR), target: 1, .deck(.gain(.otherBass, 1, rampFrames: 220)))
    mx.schedule(clock: 0, frame: inAt, target: 1, .deck(.gain(.vocals, 1, rampFrames: 220)))
    var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
    for _ in 0..<(Int(9 * SR) / 512) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
    let pre = level(out, 660, at: c + Int(2 * SR)), post = level(out, 660, at: inAt + Int(SR)), its = level(out, 220, at: c + Int(2 * SR))
    print(String(format: "    Incoming deck before its vocals come in: 660 Hz %.0f dB below after (its music plays at %.0f dB)", post - pre, its) +
          (post - pre > 90 && its > -40 ? "  OK (silent)" : "  CHECK"))
}

// ---- 11. an edited plan: moves from a frame on are dropped and sent again, earlier ones still fire; an echo's length
do {
    let n = Int(8 * SR), silent = PCM([Float](repeating: 0, count: 2 * n)), beats = (0..<20).map { Double($0) * 0.5 }
    let mx = Mixer()
    mx.decks[0].load(mix: nil, stems: [silent, silent, silent, silent], beats: beats)
    mx.setMaster(0); mx.decks[0].play()
    let f = [Int(1 * SR), Int(3 * SR), Int(5 * SR)]
    for x in f { mx.schedule(clock: 0, frame: x, target: 0, .deck(.gain(.drums, 0.5, rampFrames: 1))) }
    mx.clearMoves(from: Int(2 * SR))                                   // keeps the 1 s move, drops 3 s and 5 s
    mx.schedule(clock: 0, frame: Int(4 * SR), target: 0, .deck(.gain(.drums, 0.25, rampFrames: 1)))   // the edited one
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
    for _ in 0..<(Int(7 * SR) / 512) { mx.render(frames: 512, left: L, right: R) }
    let done = mx.movesDone.load(ordering: .relaxed)
    print("11. Requeue from 2 s: \(done) moves fired (the 1 s one kept, the new 4 s one; 3 s and 5 s dropped)" + (done == 2 ? "  OK" : "  CHECK"))
}

// ---- 12. auto gain: the loudness meter (BS.1770: a 1 kHz sine at -18 dBFS in both channels reads -18.0 LUFS),
// gating (silence doesn't count), and a deck's trim scaling everything it plays
do {
    let n = Int(10 * SR)
    func sine(_ a: Double, from: Int = 0) -> PCM {
        var d = [Float](repeating: 0, count: 2 * n)
        for i in from..<n { let v = Float(a * sin(2 * .pi * 1000 * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }
        return PCM(d)
    }
    let silent = PCM([Float](repeating: 0, count: 2 * n)), a18 = pow(10, -18.0 / 20)
    let l1 = integratedLoudness([sine(a18), silent])!.lufs, l2 = integratedLoudness([silent, sine(a18, from: n / 2)])!.lufs
    let l3 = integratedLoudness([sine(a18), sine(a18)])!.lufs   // stems add up: +6 dB
    print(String(format: "12. Loudness: -18 dBFS sine %.2f LUFS (-18.00), half of it silence %.2f (gated: about -18; the block at the start is part silent), two stems %.2f (-11.98)", l1, l2, l3) +
          (abs(l1 + 18) < 0.1 && abs(l2 + 18) < 0.2 && abs(l3 + 11.98) < 0.1 ? "  OK" : "  CHECK"))
    let beats = (0..<40).map { Double($0) * 0.5 }
    var lv = [Float]()
    for t: Float in [1, 0.5] {
        let mx = Mixer(); mx.limiterOn.store(false, ordering: .relaxed)
        mx.decks[0].load(mix: nil, stems: [silent, sine(0.3), silent, silent], beats: beats, trim: t)
        mx.setMaster(0); mx.decks[0].play()
        let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        var pk: Float = 0
        for b in 0..<(Int(3 * SR) / 512) { mx.render(frames: 512, left: L, right: R); if b > Int(SR) / 512 { for i in 0..<512 { pk = max(pk, abs(L[i])) } } }
        lv.append(pk)
    }
    let db = 20 * log10(Double(lv[1] / lv[0]))
    print(String(format: "    Trim 0.5: the deck plays %.2f dB lower (-6.02)", db) + (abs(db + 6.02) < 0.2 ? "  OK" : "  CHECK"))
}

// ---- 13. the single player: its trim, and its limiter (a boost can't clip)
do {
    let n = Int(4 * SR)
    var d = [Float](repeating: 0, count: 2 * n)
    for i in 0..<n { let v = Float(0.5 * sin(2 * .pi * 1000 * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }
    let silent = PCM([Float](repeating: 0, count: 2 * n)), tone = PCM(d)
    var pk = [Float]()
    for t: Float in [1, 0.5, 4] {
        let e = DeckEngine()
        e.setAudio(mix: nil, stems: [silent, tone, silent, silent], trim: t); e.play()
        let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        var p: Float = 0
        for b in 0..<(Int(2 * SR) / 512) { e.render(frames: 512, left: L, right: R); if b > Int(SR) / 512 { for i in 0..<512 { p = max(p, abs(L[i])) } } }
        pk.append(p)
    }
    let db = 20 * log10(Double(pk[1] / pk[0]))
    print(String(format: "13. Single player: trim 0.5 plays %.2f dB lower (-6.02); trim 4 on a 0.5 sine peaks at %.3f (limited to 0.891)", db, pk[2]) +
          (abs(db + 6.02) < 0.2 && pk[2] <= 0.892 && pk[2] > 0.85 ? "  OK" : "  CHECK"))
}

// ---- 14. two-deck mode: the channel strip (flat EQ changes nothing; a band kill; the filter knob), the deck's own
// speed, and the meter
do {
    let n = Int(6 * SR), beats = (0..<20).map { Double($0) * 0.5 }
    func tones(_ fs: [Double]) -> PCM { var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { var v = 0.0; for f in fs { v += 0.2 * sin(2 * .pi * f * Double(i) / SR) }; d[2 * i] = Float(v); d[2 * i + 1] = Float(v) }; return PCM(d) }
    let silent = PCM([Float](repeating: 0, count: 2 * n)), both = tones([80, 6000])
    func level(_ x: [Float], _ f: Double, at: Int, len: Int = 16384) -> Double {   // Hann-windowed Goertzel, dB
        let w = 2 * cos(2 * .pi * f / SR); var s1 = 0.0, s2 = 0.0
        for i in at..<min(x.count, at + len) {
            let h = 0.5 - 0.5 * cos(2 * .pi * Double(i - at) / Double(len))
            let s0 = Double(x[i]) * h + w * s1 - s2; s2 = s1; s1 = s0 }
        return 10 * log10(max(1e-20, (s1 * s1 + s2 * s2 - w * s1 * s2) / Double(len * len)))
    }
    func run(_ setup: (Mixer) -> Void, seconds: Double = 3) -> (out: [Float], pos: Int, peak: Float) {
        let mx = Mixer(); mx.limiterOn.store(false, ordering: .relaxed); mx.manual.store(true, ordering: .relaxed)
        mx.decks[0].load(mix: nil, stems: [silent, both, silent, silent], beats: beats)
        mx.setMaster(0); setup(mx); mx.decks[0].play()
        var out = [Float](); let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        for _ in 0..<(Int(seconds * SR) / 512) { mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512)) }
        return (out, mx.decks[0].position, mx.decks[0].takePeak())
    }
    let at = Int(2 * SR)
    let flat = run { _ in }, lowKill = run { $0.decks[0].setEQ(low: 0, mid: 1, high: 1) }, lp = run { $0.decks[0].setFilter(-0.8) }
    let hp = run { $0.decks[0].setFilter(0.8) }, fast = run { $0.setPitch(0, 1.08) }
    let d80 = level(lowKill.out, 80, at: at) - level(flat.out, 80, at: at), d6k = level(lowKill.out, 6000, at: at) - level(flat.out, 6000, at: at)
    print(String(format: "14. EQ low kill: 80 Hz %.0f dB, 6 kHz %+.1f dB", d80, d6k) + (d80 < -30 && abs(d6k) < 1 ? "  OK" : "  CHECK"))
    let lp6 = level(lp.out, 6000, at: at) - level(flat.out, 6000, at: at), hp80 = level(hp.out, 80, at: at) - level(flat.out, 80, at: at)
    print(String(format: "    Filter knob: low-pass 6 kHz %.0f dB, high-pass 80 Hz %.0f dB", lp6, hp80) + (lp6 < -30 && hp80 < -30 ? "  OK" : "  CHECK"))
    let ratio = Double(fast.pos) / Double(flat.pos)
    print(String(format: "    Pitch +8%%: the deck moved %.3f× as far (1.080); meter %.2f (two 0.2 tones: about 0.4)", ratio, flat.peak) +
          (abs(ratio - 1.08) < 0.01 && abs(flat.peak - 0.4) < 0.05 ? "  OK" : "  CHECK"))
}

// ---- 15. two-deck sync: deck 2 (125 BPM) synced to deck 1 (120 BPM), started a third of a beat off; then deck 1's
// tempo moves +4%; then deck 1 pauses (deck 2 carries on at its own matched speed)
do {
    let n = Int(30 * SR), silent = PCM([Float](repeating: 0, count: 2 * n))
    let g120 = (0..<70).map { Double($0) * 0.5 }, g125 = (0..<70).map { Double($0) * 0.48 }
    let mx = Mixer(); mx.manual.store(true, ordering: .relaxed)
    mx.decks[0].load(mix: nil, stems: [silent, silent, silent, silent], beats: g120)
    mx.decks[1].load(mix: nil, stems: [silent, silent, silent, silent], beats: g125)
    mx.setMaster(0); mx.decks[0].seek(frame: Int(2 * SR)); mx.decks[0].play()
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    func run(_ s: Double) { for _ in 0..<Int(s * SR / 256) { mx.render(frames: 256, left: L, right: R) } }
    func heard(_ i: Int) -> Double { let d = mx.decks[i]; return d.beatAt(frame: Double(d.position - d.inputLatency)) }
    func phase() -> Double { let d = heard(1) - heard(0); return d - d.rounded() }
    run(1)
    // the page: deck 2's own speed matched (if deck 1 stops), sync on, start it a third of a beat off
    mx.setPitch(1, 0.48 / 0.5); mx.setMaster(0); mx.lock()
    mx.decks[1].seek(frame: Int((3 * 0.48 + 0.16) * SR)); mx.align(1); mx.decks[1].play()   // what dd.play does
    run(0.25); let p0 = phase(); run(2.75); let p1 = phase(), r1 = mx.rate(of: 1)
    print(String(format: "15. Sync: cued a third of a beat off, PLAY → %+.4f beats after 0.25 s, %+.4f after 3 s; deck 2 at %.4f× (0.9600)", p0, p1, r1) +
          (abs(p0) < 0.01 && abs(p1) < 0.01 && abs(r1 - 0.96) < 0.005 ? "  OK" : "  CHECK"))
    // SYNC pressed while both play, half a beat apart: onto the beat at once
    mx.unlock(); mx.decks[1].now(.jump(to: mx.decks[1].position + Int(0.24 * SR))); run(0.5)
    let off = phase(); mx.lock(); mx.align(1); run(0.1); let pa = phase()
    print(String(format: "    SYNC while both play, %+.2f beats apart → %+.4f beats 0.1 s later", off, pa) + (abs(off) > 0.3 && abs(pa) < 0.01 ? "  OK" : "  CHECK"))
    mx.setPitch(0, 1.04); run(3); let p2 = phase(), r2 = mx.rate(of: 1)
    print(String(format: "    Deck 1 at +4%%: phase %+.4f beats after 3 s; deck 2 at %.4f× (0.9984)", p2, r2) + (abs(p2) < 0.01 && abs(r2 - 0.9984) < 0.005 ? "  OK" : "  CHECK"))
    mx.setPitch(1, 0.48 / 0.5 * 1.04); mx.decks[0].stop(); run(2); let r3 = mx.rate(of: 1)
    print(String(format: "    Deck 1 paused: deck 2 carries on at %.4f× (0.9984, its own matched speed)", r3) + (abs(r3 - 0.9984) < 0.001 ? "  OK" : "  CHECK"))
}

// ---- 16. sync a deck cued at its very start (its first beat a hair before 0:00): it still starts on the beat
do {
    let n = Int(20 * SR), silent = PCM([Float](repeating: 0, count: 2 * n))
    let g120 = (0..<40).map { Double($0) * 0.5 }, gEarly = (0..<45).map { -0.034 + Double($0) * 0.48 }
    let mx = Mixer(); mx.manual.store(true, ordering: .relaxed)
    mx.decks[0].load(mix: nil, stems: [silent, silent, silent, silent], beats: g120)
    mx.decks[1].load(mix: nil, stems: [silent, silent, silent, silent], beats: gEarly)
    mx.setMaster(0); mx.decks[0].seek(frame: Int(2.2 * SR)); mx.decks[0].play()
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    func run(_ s: Double) { for _ in 0..<Int(s * SR / 256) { mx.render(frames: 256, left: L, right: R) } }
    func heard(_ i: Int) -> Double { let d = mx.decks[i]; return d.beatAt(frame: Double(d.position - d.inputLatency)) }
    run(0.6)
    mx.setPitch(1, 0.48 / 0.5); mx.lock(); mx.decks[1].seek(frame: 0); mx.align(1); mx.decks[1].play()
    run(0.25); let d = heard(1) - heard(0), p = d - d.rounded()
    print(String(format: "16. Sync from a deck cued at 0:00 (first beat at -0.034 s): %+.4f beats off 0.25 s after PLAY", p) + (abs(p) < 0.01 ? "  OK" : "  CHECK"))
}

// ---- 17. headphone cue: a cued deck with its fader down is in the headphones, not the main mix; the cue mix knob
// at "main" gives the main mix; nothing is written to the headphone ring while the headphones are off
do {
    let n = Int(4 * SR), beats = (0..<16).map { Double($0) * 0.5 }
    func tone(_ f: Double) -> PCM { var d = [Float](repeating: 0, count: 2 * n); for i in 0..<n { let v = Float(0.2 * sin(2 * .pi * f * Double(i) / SR)); d[2 * i] = v; d[2 * i + 1] = v }; return PCM(d) }
    let silent = PCM([Float](repeating: 0, count: 2 * n))
    func level(_ x: [Float], _ f: Double, at: Int, len: Int = 16384) -> Double {
        let w = 2 * cos(2 * .pi * f / SR); var s1 = 0.0, s2 = 0.0
        for i in at..<min(x.count, at + len) {
            let h = 0.5 - 0.5 * cos(2 * .pi * Double(i - at) / Double(len))
            let s0 = Double(x[i]) * h + w * s1 - s2; s2 = s1; s1 = s0 }
        return 10 * log10(max(1e-20, (s1 * s1 + s2 * s2 - w * s1 * s2) / Double(len * len)))
    }
    func run(send: Bool = true, _ setup: (Mixer) -> Void) -> (main: [Float], hp: [Float], written: Int) {
        let mx = Mixer(); mx.manual.store(true, ordering: .relaxed)
        mx.decks[0].load(mix: nil, stems: [silent, tone(440), silent, silent], beats: beats)
        mx.decks[1].load(mix: nil, stems: [silent, tone(1000), silent, silent], beats: beats)
        mx.setMaster(0); mx.cueSend.store(send, ordering: .relaxed); setup(mx)
        mx.decks[0].play(); mx.decks[1].play()
        var out = [Float](), hp = [Float]()
        let L = UnsafeMutablePointer<Float>.allocate(capacity: 512), R = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        let hL = UnsafeMutablePointer<Float>.allocate(capacity: 512), hR = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        for _ in 0..<(Int(3 * SR) / 512) {
            mx.render(frames: 512, left: L, right: R); out += Array(UnsafeBufferPointer(start: L, count: 512))
            if send { mx.cueRing.read(hL, hR, 512); hp += Array(UnsafeBufferPointer(start: hL, count: 512)) }
        }
        return (out, hp, mx.cueRing.framesWritten)
    }
    let at = Int(1.5 * SR)
    let cue = run { mx in mx.decks[0].setVolume(0); mx.setCue(0, true); mx.setCueMix(0) }
    let m440 = level(cue.main, 440, at: at), m1k = level(cue.main, 1000, at: at), h440 = level(cue.hp, 440, at: at), h1k = level(cue.hp, 1000, at: at)
    print(String(format: "17. Deck 1 cued, fader down: main 440 Hz %.0f dB / 1 kHz %.0f dB; headphones 440 Hz %.0f dB / 1 kHz %.0f dB", m440, m1k, h440, h1k) +
          (m440 < -80 && m1k > -30 && h440 > -30 && h1k < -80 ? "  OK (pre-fader, cued deck only)" : "  CHECK"))
    let mainMix = run { mx in mx.setCue(0, true); mx.setCueMix(1); mx.setHeadphoneGain(1) }
    // RMS, not a single frequency: the headphones' drift correction moves their pitch by a hair
    func rms(_ x: [Float]) -> Double { 10 * log10(x[at..<(at + 32768)].reduce(0.0) { $0 + Double($1 * $1) } / 32768) }
    let d = rms(mainMix.hp) - rms(mainMix.main)
    print(String(format: "    Cue mix at main: headphones vs main %+.2f dB", d) + (abs(d) < 0.1 ? "  OK" : "  CHECK"))
    let off = run(send: false) { mx in mx.setCue(0, true) }
    print("    Headphones off: \(off.written) frames written to the ring" + (off.written == 0 ? "  OK" : "  CHECK"))
}

// ---- 18. headphone clock drift: the headphone device runs 0.3% fast, then 0.3% slow, for a minute each (simulated
// callbacks: the main mix in 256-frame blocks, the headphones in 512); the ring holds near its target, no dropouts
do {
    for drift in [1.003, 0.997] {
        let ring = CueRing()
        let wL = UnsafeMutablePointer<Float>.allocate(capacity: 256), wR = UnsafeMutablePointer<Float>.allocate(capacity: 256)
        let rL = UnsafeMutablePointer<Float>.allocate(capacity: 512), rR = UnsafeMutablePointer<Float>.allocate(capacity: 512)
        wL.initialize(repeating: 0.1, count: 256); wR.initialize(repeating: 0.1, count: 256)
        var tw = 0.0, tr = 0.0, lo = Double.infinity, hi = 0.0, settledUnder = -1, target = 0
        while tw < 60 || tr < 60 {
            if tw <= tr { ring.write(wL, wR, 256); tw += 256 / SR }
            else {
                ring.read(rL, rR, 512); tr += 512 / (SR * drift)
                let s = ring.stats; target = s.target
                if tr > 15 { lo = min(lo, s.fill); hi = max(hi, s.fill); if settledUnder < 0 { settledUnder = s.underruns } }
            }
        }
        let s = ring.stats, t = Double(target)
        print(String(format: "18. Headphones %.1f%% %@: fill %.0f…%.0f frames after 15 s (target %d), ratio %.5f, dropouts after settling %d",
                     abs(drift - 1) * 100, drift > 1 ? "fast" : "slow", lo, hi, target, s.ratio, s.underruns - settledUnder) +
              (lo > 0.75 * t && hi < 1.25 * t && s.underruns == settledUnder && abs(s.ratio - 1 / drift) < 0.001 ? "  OK" : "  CHECK"))
    }
}

// ---- 19–22. two-deck sync, the Mixxx way: the deck that starts moves, never the one playing; quantized PLAY without
// sync; half / double tempo; bar sync
do {
    let n = Int(40 * SR), silent = PCM([Float](repeating: 0, count: 2 * n))
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    func setup(_ g0: [Double], _ g1: [Double]) -> Mixer {
        let mx = Mixer(); mx.manual.store(true, ordering: .relaxed)
        mx.decks[0].load(mix: nil, stems: [silent, silent, silent, silent], beats: g0)
        mx.decks[1].load(mix: nil, stems: [silent, silent, silent, silent], beats: g1)
        mx.setMaster(0); return mx
    }
    func run(_ mx: Mixer, _ s: Double) { for _ in 0..<Int(s * SR / 256) { mx.render(frames: 256, left: L, right: R) } }
    func heard(_ mx: Mixer, _ i: Int) -> Double { let d = mx.decks[i]; return d.beatAt(frame: Double(d.position - d.inputLatency)) }
    func phase(_ mx: Mixer, mul: Double = 1) -> Double { let d = heard(mx, 1) - mul * heard(mx, 0); return d - d.rounded() }
    let g120 = (0..<90).map { Double($0) * 0.5 }, g125 = (0..<90).map { Double($0) * 0.48 }

    // 19. deck 2 synced and playing, deck 1 (its master) paused, then started again: deck 1 lines up, deck 2 doesn't jump
    do {
        let mx = setup(g120, g125)
        mx.setPitch(1, 0.96); mx.lock(); mx.decks[0].seek(frame: Int(3.1 * SR)); mx.decks[1].seek(frame: Int(2 * SR)); mx.decks[1].play()
        run(mx, 1)
        // what dd.play does for the master while its synced deck plays
        let before = mx.decks[1].position
        mx.align(0, to: 1, ratio: 1 / mx.beatMul); mx.decks[0].play()
        run(mx, 0.5); let moved = mx.decks[1].position - before, expect = Int(0.5 * SR * 0.96)
        let p = phase(mx)
        print(String(format: "19. Master restarted under its playing synced deck: deck 2 moved %d frames in 0.5 s (%d at its speed), phase %+.4f beats", moved, expect, p) +
              (abs(moved - expect) < 600 && abs(p) < 0.01 ? "  OK (no jump; the master lined up)" : "  CHECK"))
    }
    // 20. quantized PLAY without sync: deck 2 starts on deck 1's beat, each at its own speed
    do {
        let mx = setup(g120, g120)
        mx.decks[0].play(); run(mx, 1.3)
        mx.decks[1].seek(frame: Int(4.17 * SR)); mx.align(1, to: 0); mx.decks[1].play()
        run(mx, 0.1); let p = phase(mx), r = mx.rate(of: 1)
        print(String(format: "20. Quantized PLAY (no sync): %+.4f beats off deck 1, deck 2 at %.4f× (its own)", p, r) + (abs(p) < 0.01 && r == 1 ? "  OK" : "  CHECK"))
    }
    // 21. half / double: a 70 BPM song synced to 140 BPM plays at its own speed, two of the master's beats to one of its
    do {
        let g140 = (0..<100).map { Double($0) * 60 / 140 }, g70 = (0..<50).map { Double($0) * 60 / 70 }
        let mx = setup(g140, g70)
        mx.decks[0].seek(frame: Int(2 * SR)); mx.decks[0].play(); run(mx, 0.5)
        mx.setBeatMul(0.5); mx.setPitch(1, 1); mx.lock()
        mx.decks[1].seek(frame: Int(3.3 * SR)); mx.align(1); mx.decks[1].play()
        var worst = 0.0
        for _ in 0..<20 { run(mx, 0.5); worst = max(worst, abs(phase(mx, mul: 0.5))) }
        let r = mx.rate(of: 1)
        print(String(format: "21. 70 BPM synced to 140 (½): deck 2 at %.4f×, worst phase over 10 s %.4f beats", r, worst) + (abs(r - 1) < 0.002 && worst < 0.01 ? "  OK" : "  CHECK"))
    }
    // 22. bar sync: from each beat of the bar, deck 2 starts on deck 1's beat of the bar, at most 2 beats from its cue
    do {
        var ok = true, notes = [String]()
        for startBeat in 8...11 {
            let mx = setup(g120, g125)
            mx.decks[0].downbeat = 1; mx.decks[0].beatsPerBar = 4; mx.decks[1].downbeat = 0; mx.decks[1].beatsPerBar = 4
            mx.decks[0].seek(frame: Int(4.0 * SR)); mx.decks[0].play(); run(mx, 0.7)
            mx.setPitch(1, 0.96); mx.lock()
            let cue = Double(startBeat); mx.decks[1].seek(frame: Int(cue * 0.48 * SR))
            mx.align(1, to: 0, ratio: 1, bars: true); mx.decks[1].play(); run(mx, 0.3)
            let b0 = heard(mx, 0), b1 = heard(mx, 1)
            let inBar0 = ((b0 - 1).rounded() + 400).truncatingRemainder(dividingBy: 4), inBar1 = (b1.rounded() + 400).truncatingRemainder(dividingBy: 4)
            let shift = (Double(mx.decks[1].position) / SR / 0.48) - 0.3 * 0.96 / 0.48 - cue
            notes.append(String(format: "cue on beat %d of its bar → beat %.0f (deck 1 on %.0f), moved %+.1f", startBeat % 4 + 1, inBar1 + 1, inBar0 + 1, shift))
            if inBar0 != inBar1 || abs(shift) > 2.6 || abs(phase(mx)) > 0.01 { ok = false }
        }
        print("22. Bar sync: " + notes.joined(separator: "; ") + (ok ? "  OK" : "  CHECK"))
    }
}

// ---- 23. four decks: three followers on one master (each its own beat multiple), all locked; the render keeps up
do {
    let n = Int(40 * SR), silent = PCM([Float](repeating: 0, count: 2 * n))
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    let g120 = (0..<90).map { Double($0) * 0.5 }, g125 = (0..<90).map { Double($0) * 0.48 }, g60 = (0..<45).map { Double($0) * 1.0 }
    let g118 = (0..<90).map { 0.13 + Double($0) * 60 / 118 }
    let mx = Mixer(deckCount: 4); mx.manual.store(true, ordering: .relaxed)
    for (i, g) in [g120, g125, g60, g118].enumerated() { mx.decks[i].load(mix: nil, stems: [silent, silent, silent, silent], beats: g) }
    func heard(_ i: Int) -> Double { let d = mx.decks[i]; return d.beatAt(frame: Double(d.position - d.inputLatency)) }
    func phase(_ i: Int) -> Double { let d = heard(i) - mx.syncMul(i) * heard(0); return d - d.rounded() }
    var worstBlock = 0.0, total = 0.0, blocks = 0
    func run(_ s: Double) {
        for _ in 0..<Int(s * SR / 256) {
            let t0 = Date(); mx.render(frames: 256, left: L, right: R); let dt = -t0.timeIntervalSinceNow
            worstBlock = max(worstBlock, dt); total += dt; blocks += 1
        }
    }
    mx.setMaster(0); mx.setPitch(0, 1.02); mx.decks[0].seek(frame: Int(2 * SR)); mx.decks[0].play(); run(0.5)
    for (i, mul, start) in [(1, 1.0, 3.3), (2, 0.5, 5.6), (3, 1.0, 7.0)] {
        mx.setSync(i, true, mul: mul); mx.decks[i].seek(frame: Int(start * SR)); mx.align(i, to: 0, ratio: mul); mx.decks[i].play()
    }
    var worst = [0.0, 0.0, 0.0]
    for _ in 0..<10 { run(0.5); for i in 1...3 { worst[i - 1] = max(worst[i - 1], abs(phase(i))) } }
    let rates = (1...3).map { mx.rate(of: $0) }
    // deck 3 lets go: it plays at its own pitch, the other two stay locked
    mx.setSync(2, false); mx.setPitch(2, 1); run(1)
    let free = mx.rate(of: 2), still = max(abs(phase(1)), abs(phase(3)))
    let budget = 256 / SR
    print(String(format: "23. Four decks, three synced to deck 1 at 1.02×: worst phase %.4f / %.4f / %.4f beats, rates %.4f %.4f %.4f; deck 3 unsynced → %.4f×, decks 2 and 4 still %.4f off",
                 worst[0], worst[1], worst[2], rates[0], rates[1], rates[2], free, still) +
          (worst.allSatisfy { $0 < 0.01 } && abs(rates[0] - 1.02 * 0.48 / 0.5) < 0.01 && abs(rates[1] - 1.02) < 0.01 && free == 1 && still < 0.01 ? "  OK" : "  CHECK"))
    print(String(format: "    render with four decks playing: mean %.2f ms, worst %.2f ms per 256-frame block (%.2f ms of audio)", total / Double(blocks) * 1000, worstBlock * 1000, budget * 1000))
}

// ---- 23b. the crown handed over as two decks play (TWO DECK's handOver): a synced deck made master at the speed it has,
// the old master following it from where it is (keepPhase): neither jumps, both stay on the beat; with a half-time deck
// too, on the old master's odd beat (½, and ×2 the other way round)
for (mul, start) in [(1.0, 3.3), (0.5, 5.6), (0.5, 6.1), (2.0, 4.2)] {
    let n = Int(60 * SR), silent = PCM([Float](repeating: 0, count: 2 * n))
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    defer { L.deallocate(); R.deallocate() }
    let mx = Mixer(); mx.manual.store(true, ordering: .relaxed)
    let len = 0.48 / mul, pitch = 1.02 * mul * len / 0.5
    mx.decks[0].load(mix: nil, stems: [silent, silent, silent, silent], beats: (0..<115).map { 0.05 + Double($0) * 0.5 })
    mx.decks[1].load(mix: nil, stems: [silent, silent, silent, silent], beats: (0..<Int(58 / len)).map { 0.11 + Double($0) * len })
    func heard(_ i: Int) -> Double { let d = mx.decks[i]; return d.beatAt(frame: Double(d.position - d.inputLatency)) }
    func run(_ s: Double) { for _ in 0..<Int(s * SR / 256) { mx.render(frames: 256, left: L, right: R) } }
    mx.setMaster(0); mx.setPitch(0, 1.02); mx.decks[0].seek(frame: Int(2 * SR)); mx.decks[0].play(); run(0.5)
    mx.setSync(1, true, mul: mul); mx.setPitch(1, pitch); mx.decks[1].seek(frame: Int(start * SR)); mx.align(1, to: 0, ratio: mul); mx.decks[1].play(); run(3)
    let gap = heard(1) - mul * heard(0), a0 = heard(0), b0 = heard(1)
    mx.setMaster(1); mx.setSync(1, false); mx.setSync(0, true, mul: 1 / mul); mx.keepPhase(0)
    var worst = 0.0, off = 0.0
    for _ in 0..<12 { run(0.25); off = max(off, abs(heard(1) - mul * heard(0) - gap)); worst = max(worst, abs(mx.rate(of: 0) - 1.02)) }
    let T = Double(12 * Int(0.25 * SR / 256) * 256) / SR, ea = heard(0) - a0 - T * 1.02 / 0.5, eb = heard(1) - b0 - T * pitch / len
    print(String(format: "23b. The crown handed to a deck synced at ×%g: the gap between them moved %.4f beats at most, the old master's speed %.4f off, each %.4f / %.4f beats from where it would have been",
                 mul, off, worst, ea, eb) + (off < 0.02 && worst < 0.01 && abs(ea) < 0.03 && abs(eb) < 0.03 ? "  OK" : "  CHECK"))
}

// ---- 24. the Auto-DJ at half tempo: a 70 BPM song comes in under a 140 BPM one (cue with mul ½, on one of the
// master's odd beats), stays locked at its own speed, then takes over as master (the tempo carries on, nothing jumps);
// and a MASHUP acapella (in sync, ×2 against a 70 BPM master) is re-counted (syncMul ½) when a 140 BPM master takes over
do {
    let n = Int(60 * SR), silent = PCM([Float](repeating: 0, count: 2 * n))
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 256), R = UnsafeMutablePointer<Float>.allocate(capacity: 256)
    let g140 = (0..<140).map { 0.05 + Double($0) * 60 / 140 }, g70 = (0..<70).map { 0.11 + Double($0) * 60 / 70 }
    let mx = Mixer(deckCount: 4)
    for (i, g) in [g140, g70, g70, g140].enumerated() { mx.decks[i].load(mix: nil, stems: [silent, silent, silent, silent], beats: g) }
    func heard(_ i: Int) -> Double { let d = mx.decks[i]; return d.beatAt(frame: Double(d.position - d.inputLatency)) }
    func run(_ s: Double) { for _ in 0..<Int(s * SR / 256) { mx.render(frames: 256, left: L, right: R) } }
    mx.setMaster(0); mx.setTempo(bpm: 0); mx.decks[0].seek(frame: Int(1 * SR)); mx.decks[0].play(); run(0.5)
    // deck 2 (70) comes in, lined up so that at the master's beat 21 (odd) it's at its beat 10
    mx.schedule(clock: 0, frame: Int(mx.decks[0].frameAt(beat: 20)), target: 1, .cue(beat: 10 - 0.5, atClockBeat: 20, mul: 0.5))
    run(10)   // (the master reaches its beat 20 about 8 s in)
    var worst = 0.0
    for _ in 0..<20 { run(0.25); let e = heard(1) - (10 + 0.5 * (heard(0) - 21)); worst = max(worst, abs(e - e.rounded())) }
    let rate = mx.rate(of: 1)
    // deck 2 takes over: master at its own tempo (70)
    let before = heard(1), t0 = mx.decks[1].position
    mx.schedule(clock: 0, frame: mx.decks[0].position + 512, target: 1, .setMaster(bpm: 0)); mx.schedule(clock: 0, frame: mx.decks[0].position + 512, target: 1, .unlock)
    run(2)
    let after = heard(1), adv = after - before, expect = 2 * 70.0 / 60
    print(String(format: "24. Auto-DJ half tempo: a 70 BPM song under a 140 BPM one (cued on an odd beat): worst phase %.4f beats, rate %.4f; it takes over: %.3f beats in 2 s (%.3f at its own tempo)",
                 worst, rate, adv, expect) + (worst < 0.01 && abs(rate - 1) < 0.01 && abs(adv - expect) < 0.05 && mx.decks[1].position > t0 ? "  OK" : "  CHECK"))
    // MASHUP: deck 3 (70) in sync ×2 against... the master is deck 2 (70) now: deck 3 at 1:1; deck 4 (140) cued in at ×2 and
    // made master; deck 3 re-counted at ½
    mx.setSync(2, true, mul: 1); mx.decks[2].seek(frame: Int(10 * SR)); mx.align(2, to: 1); mx.decks[2].play(); run(2)
    let c = heard(1)
    mx.schedule(clock: 1, frame: Int(mx.decks[1].frameAt(beat: c.rounded(.up) + 2)), target: 3, .cue(beat: 30, atClockBeat: c.rounded(.up) + 2, mul: 2))
    run(4)
    let sw = mx.decks[1].position + 512
    mx.schedule(clock: 1, frame: sw, target: 3, .setMaster(bpm: 0)); mx.schedule(clock: 1, frame: sw, target: 2, .syncMul(0.5)); mx.schedule(clock: 1, frame: sw, target: 3, .unlock)
    let v0 = heard(2); run(3); let v1 = heard(2)
    var w2 = 0.0
    for _ in 0..<12 { run(0.25); let e = heard(2) - 0.5 * heard(3) - Double(bitPattern: mx.decks[2].followFracBits.load(ordering: .relaxed)); w2 = max(w2, abs(e - e.rounded())) }
    print(String(format: "    MASHUP acapella (70) re-counted ½ when a 140 BPM instrumental takes over: %.3f beats in 3 s (%.3f expected), worst phase %.4f, rate %.4f",
                 v1 - v0, 3 * 70.0 / 60, w2, mx.rate(of: 2)) + (abs((v1 - v0) - 3.5) < 0.06 && w2 < 0.01 && abs(mx.rate(of: 2) - 1) < 0.01 ? "  OK" : "  CHECK"))
}
