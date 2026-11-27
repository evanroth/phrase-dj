// livecheck: real-time stems (LiveStems.swift with stems/live.py) as a deck uses them, in real time, headless (no window,
// no audio output: the mixer rendered on this thread at the pace the output would ask for it).
//   livecheck <song> [--engine stemgen|roformer|both] [--two <song>] [--out DIR] [--json FILE] [--play S] [--mute] [--cold]
// Run from the project folder (it starts stems/.venv/bin/python stems/live.py). A deck loads the song as the app does
// (its start decoded, then playable) and plays: from the start, then a jump to 60 % of the song, then one back to 25 %.
// --two: a second deck plays another song from its start at the same time (both separated at once).
// It measures, per deck and engine:
//   - stems at the playhead: how long after the load, and after each jump; the share of what played that had them
//   - the render: its longest block, and 99 %, against the time it has (the audio thread's budget)
//   - what going between the mix and the stems does to the sound: with every stem up the two are the same song, so the
//     render must match a reference made once the whole song is separated (the same timeline, no swaps). The residual
//     (live - reference) is measured everywhere and near each swap; a click there is a burst in it.
// --mute: vocals off instead (to hear them go as the stems come: the WAVs; the residual is then the vocals, unchecked).
// --cold: the model loads as the first song does (the app loads it at launch, unless turned off: Settings ▸ Stems).
// --out: the renders as WAVs (live, reference, residual: tools/audio_report.py draws them) and report.json. Exits 1 if a
// check fails.
import AVFoundation
import DeckEngine
import Foundation

setbuf(stdout, nil)
let args = CommandLine.arguments
func opt(_ k: String) -> String? { args.firstIndex(of: k).flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil } }
let mute = args.contains("--mute"), cold = args.contains("--cold")
guard args.count > 1, !args[1].hasPrefix("--") else {
    print("usage: livecheck <song> [--engine stemgen|roformer|both] [--two <song>] [--out DIR] [--json FILE] [--play S] [--mute] [--cold]"); exit(2)
}
let root = FileManager.default.currentDirectoryPath
let py = "\(root)/stems/.venv/bin/python", script = "\(root)/stems/live.py"
guard FileManager.default.fileExists(atPath: script) else { print("run it from the project folder (no stems/live.py here)"); exit(2) }
let T0 = Date()
func now() -> Double { -T0.timeIntervalSinceNow }
LiveSeparator.shared.command = [FileManager.default.fileExists(atPath: py) ? py : "/usr/bin/python3", script]
LiveSeparator.shared.log = { print(String(format: "  [%6.2f s] %@", now(), $0)) }
// every job (for report.json: what the separator did when, around a jump)
let jobLock = NSLock()
var jobs: [(id: Int, a: Int, b: Int, at: Double, took: Double)] = []
LiveSeparator.shared.onJob = { id, a, b, t0, took in jobLock.lock(); jobs.append((id, a, b, t0.timeIntervalSince(T0), took)); jobLock.unlock() }
let engines = (opt("--engine") ?? "both") == "both" ? ["stemgen", "roformer"] : [opt("--engine")!]
let songs = [args[1]] + (opt("--two").map { [$0] } ?? [])
let outDir = opt("--out"), playFrom = Double(opt("--play") ?? "12") ?? 12
if let outDir { try? FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true) }

let N = 256                                  // frames a render (the app's mixer asks for 256)
let budget = Double(N) / sampleRate          // seconds it has
/// This thread scheduled as Core Audio's I/O thread is (time-constraint: every buffer period, up to half of it to work),
/// so the render timings say what the app's audio thread would see while the separator works the CPU / GPU.
func realtime() {
    var tb = mach_timebase_info_data_t(); mach_timebase_info(&tb)
    let abs = { (s: Double) in UInt32(s * 1e9 * Double(tb.denom) / Double(tb.numer)) }
    var p = thread_time_constraint_policy_data_t(period: abs(budget), computation: abs(budget / 2), constraint: abs(budget), preemptible: 1)
    let count = MemoryLayout<thread_time_constraint_policy_data_t>.size / MemoryLayout<integer_t>.size   // (THREAD_TIME_CONSTRAINT_POLICY_COUNT)
    let r = withUnsafeMutablePointer(to: &p) {
        $0.withMemoryRebound(to: integer_t.self, capacity: count) {
            thread_policy_set(pthread_mach_thread_np(pthread_self()), thread_policy_flavor_t(THREAD_TIME_CONSTRAINT_POLICY), $0, mach_msg_type_number_t(count))
        }
    }
    if r != KERN_SUCCESS { print("  (couldn't make the render thread real-time: \(r))") }
}
var report: [[String: Any]] = [], failed: [String] = []

for engine in engines {
    print("\(engine): \(songs.map { ($0 as NSString).lastPathComponent }.joined(separator: " + "))")
    let mx = Mixer(deckCount: 2); mx.manual.store(true, ordering: .relaxed)
    var lives: [LiveStems] = [], loadAt: [Double] = [], tracks: [(PCM, [PCM])] = []
    func setUp(_ m: Mixer, _ k: Int) {
        let dk = m.decks[k]
        dk.load(mix: tracks[k].0, stems: tracks[k].1, beats: [])
        if mute { dk.setGain(.vocals, 0, rampFrames: 1) }   // (vocals out: where the stems are, they're gone; where not yet, there)
        dk.seek(frame: dk.inputLatency); dk.play()
    }
    if !cold {   // (as the app does at launch: the model loaded before any song)
        let t = now(); LiveSeparator.shared.prepare(engine)
        while !LiveSeparator.shared.loaded(engine) && now() - t < 60 { usleep(50_000) }
    }
    for (k, path) in songs.enumerated() {
        let t = now()
        LiveSeparator.shared.prepare(engine)   // (as the app does: the model loads while the song decodes)
        let prog = try await decodeTracksProgressive(URL(fileURLWithPath: path), only: [0], make: { try LiveStems(frames: $0, engine: engine).makeMix() })
        let mix = prog.tracks[0]!, live = mix.live!
        LiveSeparator.shared.add(live)
        tracks.append((mix, live.makeStems())); setUp(mx, k)
        lives.append(live); loadAt.append(t)
        print(String(format: "  deck %d loaded in %.2f s (%.0f s song)", k + 1, now() - t, Double(live.frames) / sampleRate))
    }
    // the timeline (seconds of play): two jumps on deck 1, at the same output frames in the reference render below
    let total = Int((playFrom + 8 + 6) * sampleRate) / N * N
    let jumps: [(at: Int, to: Double)] = [(Int(playFrom * sampleRate) / N * N, 0.6), (Int((playFrom + 8) * sampleRate) / N * N, 0.25)]
    let L = UnsafeMutablePointer<Float>.allocate(capacity: N), R = UnsafeMutablePointer<Float>.allocate(capacity: N)
    var maxRender = 0.0, sumRender = 0.0, late = 0, renders: [Double] = []
    /// Renders the timeline on `m`: paced (the output's clock) or as fast as it goes. `each`: after each block.
    func play(_ m: Mixer, paced: Bool, _ each: (Int) -> Void = { _ in }) -> [Float] {
        var out = [Float](), played = 0, next = 0
        out.reserveCapacity(total)
        if paced { realtime() }
        let start = now()
        while played < total {
            if paced {
                let due = start + Double(played) / sampleRate
                if now() < due { usleep(UInt32((due - now()) * 1e6)) }
                if now() - due > budget { late += 1 }
            }
            if next < jumps.count && played >= jumps[next].at { m.decks[0].jumpNow(to: Int(Double(lives[0].frames) * jumps[next].to)); next += 1 }
            let t0 = DispatchTime.now().uptimeNanoseconds
            m.render(frames: N, left: L, right: R)
            if paced { let took = Double(DispatchTime.now().uptimeNanoseconds - t0) / 1e9; maxRender = max(maxRender, took); sumRender += took; renders.append(took) }
            out += UnsafeBufferPointer(start: L, count: N)
            each(played)
            played += N
        }
        return out
    }
    struct Seg { var name: String; var startT: Double; var firstStems: Double? = nil; var blocks = 0; var withStems = 0 }
    var segs = [[Seg]](repeating: [Seg(name: "load", startT: 0)], count: songs.count)
    for k in 0..<songs.count { segs[k][0].startT = loadAt[k] }
    var swaps: [Int] = []                                          // output frames where deck 1 went between stems and mix
    var lastReady = [Bool](repeating: false, count: songs.count)
    var nextSeg = 0
    let x = play(mx, paced: true) { played in
        if nextSeg < jumps.count && played >= jumps[nextSeg].at {
            segs[0].append(Seg(name: String(format: "jump to %.0f %%", jumps[nextSeg].to * 100), startT: now())); nextSeg += 1
        }
        for k in 0..<songs.count {
            let dk = mx.decks[k], live = lives[k]
            let ready = live.isReady(frame: dk.position)
            var s = segs[k][segs[k].count - 1]
            s.blocks += 1; if ready { s.withStems += 1; if s.firstStems == nil { s.firstStems = now() - s.startT } }
            segs[k][segs[k].count - 1] = s
            if ready != lastReady[k] { if k == 0 { swaps.append(played) }; lastReady[k] = ready }
        }
    }
    let played = total
    // the reference: the same timeline once the whole song is separated (no swaps), rendered at once
    let tw = now()
    while lives.contains(where: { $0.done < 1 }) && now() - tw < 180 { usleep(100_000) }
    print(String(format: "  all of it separated %.1f s later", now() - tw))
    let rm = Mixer(deckCount: 2); rm.manual.store(true, ordering: .relaxed)
    for k in 0..<songs.count { setUp(rm, k) }
    let ref = play(rm, paced: false)
    for k in 0..<songs.count { rm.decks[k].stop(); rm.decks[k].unload() }
    // what swapping did to the sound: the residual (live - reference), its peak against the reference's, over the whole
    // render and over each swap (from just before it to past the deck's delay); and its biggest burst of high-frequency
    // energy (second difference, 64-frame windows) against the music's own there
    let lag = mx.decks[0].inputLatency + mx.decks[0].outputLatency
    let res = zip(x, ref).map { $0 - $1 }, refPeak = max(1e-6, ref.map(abs).max() ?? 0)
    func db(_ v: Float) -> Double { (20 * log10(Double(max(v, 1e-9)) / Double(refPeak)) * 10).rounded() / 10 }
    func hf(_ a: [Float], _ i0: Int) -> Float { var e: Float = 0; for i in max(2, i0)..<min(a.count, i0 + 64) { let d = a[i] - 2 * a[i - 1] + a[i - 2]; e += d * d }; return e }
    let resPeak = db(res.map(abs).max() ?? 0)
    let st: [(at: Int, peak: Double, burst: Double)] = swaps.map { s in
        let lo = max(0, s - 1024), hi = min(x.count, s + lag + 4096)
        let pk = db(res[lo..<hi].map(abs).max() ?? 0)
        let burst = stride(from: lo, to: hi, by: 64).map { Double(hf(res, $0) / max(hf(ref, $0), 1e-7)) }.max() ?? 0
        return (s, pk, (burst * 100).rounded() / 100)
    }
    for k in 0..<songs.count {
        var r: [String: Any] = ["engine": engine, "deck": k + 1, "song": (songs[k] as NSString).lastPathComponent]
        r["segments"] = segs[k].map { s -> [String: Any] in
            ["what": s.name, "stemsAfter": s.firstStems.map { (($0 * 100).rounded()) / 100 } ?? NSNull(), "at": (s.startT * 1000).rounded() / 1000,
             "withStems": s.blocks > 0 ? ((Double(s.withStems) / Double(s.blocks)) * 1000).rounded() / 1000 : 0, "seconds": Double(s.blocks * N) / sampleRate]
        }
        r["jobs"] = jobLock.withLock { jobs.filter { $0.id == lives[k].id } }.map { j -> [String: Any] in
            ["from": Double(j.a) / sampleRate, "to": Double(j.b) / sampleRate, "at": (j.at * 1000).rounded() / 1000, "took": (j.took * 1000).rounded() / 1000]
        }
        r["separated"] = (lives[k].done * 1000).rounded() / 1000
        let p99 = renders.sorted()[min(renders.count - 1, renders.count * 99 / 100)]
        if k == 0 { r["renderMaxMs"] = (maxRender * 1e5).rounded() / 100; r["renderMeanMs"] = (sumRender / Double(max(1, played / N)) * 1e5).rounded() / 100; r["renderP99Ms"] = (p99 * 1e5).rounded() / 100
                    r["budgetMs"] = (budget * 1e5).rounded() / 100; r["lateBlocks"] = late
                    r["residualPeakDb"] = resPeak
                    r["swaps"] = st.map { ["at": (Double($0.at) / sampleRate * 1000).rounded() / 1000, "residualPeakDb": $0.peak, "burst": $0.burst] } }
        print("  deck \(k + 1): " + (r["segments"] as! [[String: Any]]).map { s in
            "\(s["what"]!): stems after \(s["stemsAfter"] is NSNull ? "never" : String(format: "%.2f s", s["stemsAfter"] as! Double)), \(Int(((s["withStems"] as! Double) * 100).rounded())) % with stems"
        }.joined(separator: "; ") + String(format: "; %.0f %% of the song separated", lives[k].done * 100))
        let slow = renders.enumerated().filter { $0.element > budget / 2 }.map { String(format: "%.2f s (%.1f ms)", Double($0.offset * N) / sampleRate, $0.element * 1000) }   // (when: say, as a model loads)
        if k == 0 { print(String(format: "  render: longest %.2f ms of %.2f ms, 99th percentile %.3f ms, mean %.3f ms; %d late; over half its time at %@", maxRender * 1000, budget * 1000,
                                 p99 * 1000, sumRender / Double(max(1, played / N)) * 1000, late, slow.isEmpty ? "none" : slow.prefix(12).joined(separator: ", ")))
                    print(String(format: "  against the reference: residual peak %.1f dB%@; swaps (s: residual peak dB, its HF burst x the music's): %@", resPeak, mute ? " (vocals muted: that's them)" : "",
                                 st.map { String(format: "%.2f: %.1f dB, %.2fx", Double($0.at) / sampleRate, $0.peak, $0.burst) }.joined(separator: "; "))) }
        report.append(r)
        // the checks
        let segsK = r["segments"] as! [[String: Any]]
        if segsK.contains(where: { $0["stemsAfter"] is NSNull }) { failed.append("\(engine) deck \(k + 1): no stems after a load or jump") }
        if let lim = engine == "stemgen" ? 2.0 : 12.0, let worst = segsK.compactMap({ $0["stemsAfter"] as? Double }).max(), worst > lim {
            failed.append("\(engine) deck \(k + 1): stems only \(worst) s after a load or jump (over \(lim) s)")
        }
    }
    // (a render over its time is a dropout; 1 % over half of it leaves too little room on a slower Mac)
    if maxRender > budget { failed.append("\(engine): a render took \(maxRender * 1000) ms, over the \(budget * 1000) ms there is (a dropout)") }
    if let p99 = renders.sorted().dropLast(renders.count / 100).last, p99 > budget * 0.5 { failed.append("\(engine): 1 % of renders took over \(p99 * 1000) ms (half the \(budget * 1000) ms there is)") }
    if !mute, resPeak > -40 { failed.append("\(engine): the live render strays from the reference by \(resPeak) dB (stems and mix should sound the same)") }
    if !mute, let worst = st.map(\.burst).max(), worst > 0.1 { failed.append("\(engine): a click where stems and mix swapped (high frequencies \(worst)x the music's)") }
    if let outDir {   // the live render, the reference, and what's different (mono, deck 1's side: tools/audio_report.py)
        for (name, a) in [("live", x), ("reference", ref), ("residual", res)] {
            let url = URL(fileURLWithPath: "\(outDir)/\(engine).\(name).wav")
            let fmt = AVAudioFormat(standardFormatWithSampleRate: sampleRate, channels: 1)!
            if let f = try? AVAudioFile(forWriting: url, settings: fmt.settings), let b = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: AVAudioFrameCount(a.count)) {
                b.frameLength = AVAudioFrameCount(a.count)
                a.withUnsafeBufferPointer { b.floatChannelData![0].update(from: $0.baseAddress!, count: a.count) }
                try? f.write(from: b)
            }
        }
    }
    for k in 0..<songs.count { mx.decks[k].stop(); mx.decks[k].unload() }
    lives = []
    print("  separator: \(LiveSeparator.shared.stats)")
}
if let path = opt("--json") ?? outDir.map({ "\($0)/report.json" }),
   let d = try? JSONSerialization.data(withJSONObject: ["runs": report, "failed": failed], options: [.prettyPrinted, .sortedKeys]) {
    FileManager.default.createFile(atPath: path, contents: d)
}
for f in failed { print("FAIL \(f)") }
print(failed.isEmpty ? "ok" : "\(failed.count) failed")
exit(failed.isEmpty ? 0 : 1)
