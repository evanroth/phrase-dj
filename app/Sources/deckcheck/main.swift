// Measurements for the Phrase DJ test build (read-only: it only decodes files and renders audio).
//
//   deckcheck <track.stem.mp4> <original audio> <grid.json> [--live SECONDS]
//
// 1. Stem sync: the 4 decoded stems summed vs the STEM file's mix track, and vs the original file,
//    at the start, middle and end (a constant offset = no drift).
// 2. Beat lock jumps: offline renders through the real render() at every lock size, checking the
//    jump happens on the exact frame of the grid line and lands on the target.
// 3. --live: real Core Audio output at volume 0 (silent) for SECONDS, counting late callbacks and
//    the slowest render, with jumps firing the whole time.
import DeckEngine
import Foundation
import Darwin

func rss() -> Double {
    var info = mach_task_basic_info(), count = mach_msg_type_number_t(MemoryLayout<mach_task_basic_info>.size / MemoryLayout<natural_t>.size)
    let kr = withUnsafeMutablePointer(to: &info) { $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { task_info(mach_task_self_, task_flavor_t(MACH_TASK_BASIC_INFO), $0, &count) } }
    return kr == KERN_SUCCESS ? Double(info.resident_size) / 1e6 : -1
}

/// mono samples [start, start+len) of a sum of tracks
func mono(_ pcms: [PCM], _ start: Int, _ len: Int) -> [Float] {
    var out = [Float](repeating: 0, count: len)
    for p in pcms {
        for i in 0..<len where start + i < p.frames { out[i] += (p.data[2 * (start + i)] + p.data[2 * (start + i) + 1]) * 0.5 }
    }
    return out
}

/// best lag (b relative to a, in frames) within ±maxLag, and the correlation there
func bestLag(_ a: [Float], _ b: [Float], maxLag: Int) -> (Int, Double) {
    var best = (0, -2.0)
    let n = a.count - 2 * maxLag
    for lag in -maxLag...maxLag {
        var ab = 0.0, aa = 0.0, bb = 0.0
        for i in stride(from: maxLag, to: maxLag + n, by: 1) {
            let x = Double(a[i]), y = Double(b[i + lag]); ab += x * y; aa += x * x; bb += y * y
        }
        let c = ab / max(1e-12, (aa * bb).squareRoot())
        if c > best.1 { best = (lag, c) }
    }
    return best
}

let args = CommandLine.arguments
guard args.count >= 4 else { print("usage: deckcheck <track.stem.mp4> <original> <grid.json> [--live SECONDS]"); exit(2) }
let stemURL = URL(fileURLWithPath: args[1]), origURL = URL(fileURLWithPath: args[2])
let grid = try JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[3]))) as! [String: Any]
let beats = (grid["beats"] as! [NSNumber]).map(\.doubleValue), fd = (grid["fd"] as? Int) ?? 0
let live = args.firstIndex(of: "--live").flatMap { Double(args[$0 + 1]) }

let mem0 = rss()
var t = Date()
let st = try await decodeTracks(stemURL)
print(String(format: "Decoded %d tracks of %@ in %.1f s", st.count, stemURL.lastPathComponent, -t.timeIntervalSinceNow))
t = Date()
let orig = try await decodeTracks(origURL, only: [0])[0]!
print(String(format: "Decoded the original (%@) in %.1f s", origURL.lastPathComponent, -t.timeIntervalSinceNow))
let stems = (1...4).map { st[$0]! }, mixTrack = st[0]!
print("Lengths (frames): mix \(mixTrack.frames), stems \(stems.map(\.frames)), original \(orig.frames)")

print("\n1. Stem sync (lag in frames; 0 = sample-locked; same lag everywhere = no drift)")
for (label, at) in [("start", 30.0), ("middle", 180.0), ("end", 330.0)] {
    let s = Int(at * sampleRate), len = Int(4 * sampleRate), ml = 3000
    let sum = mono(stems, s - ml, len + 2 * ml)
    let (l1, c1) = bestLag(sum, mono([mixTrack], s - ml, len + 2 * ml), maxLag: ml)
    let (l2, c2) = bestLag(sum, mono([orig], s - ml, len + 2 * ml), maxLag: ml)
    print(String(format: "   %-6@ %3.0fs  stems vs STEM mix: lag %5d, r %.4f   stems vs original: lag %5d, r %.4f", label, at, l1, c1, l2, c2))
}

print("\n2. Beat lock jumps (offline, through the real render path, 512-frame buffers)")
let deck = DeckEngine()
deck.setAudio(mix: nil, stems: stems)
let L = UnsafeMutablePointer<Float>.allocate(capacity: 4096), R = UnsafeMutablePointer<Float>.allocate(capacity: 4096)
var allExact = true
for n in [1, 4, 8, 16, 32] {
    for (from, to) in [(25.3, 200.0), (101.7, 46.0), (300.05, 120.0)] {
        deck.seek(from); deck.play()
        let target = beats[fd + n * Int(((Double(beats.firstIndex { $0 >= to } ?? 0) - Double(fd)) / Double(n)).rounded())]
        let fired0 = deck.jumpsFired.load(ordering: .relaxed)
        guard let line = deck.quantizedJump(to: target, beats: beats, fd: fd, every: n) else { print("   no line"); continue }
        var rendered = 0
        while deck.jumpsFired.load(ordering: .relaxed) == fired0 && rendered < Int(40 * sampleRate) { deck.render(frames: 512, left: L, right: R); rendered += 512 }
        let lineF = deck.lastJumpLine.load(ordering: .relaxed), fromF = deck.lastJumpFrom.load(ordering: .relaxed), toF = deck.lastJumpTo.load(ordering: .relaxed)
        let onLine = fromF == lineF && lineF == Int((line * sampleRate).rounded())
        let landed = toF == Int((target * sampleRate).rounded())
        let beatsWaited = beats.filter { $0 > from && $0 <= line }.count
        allExact = allExact && onLine && landed
        print(String(format: "   lock %2d: at %6.2fs → %6.2fs  waited %2d beats to the line at %7.3fs · jumped on frame %d (line %d) %@ · landed %@",
                     n, from, target, beatsWaited, line, fromF, lineF, onLine ? "EXACT" : "OFF", landed ? "on target" : "OFF TARGET"))
        deck.pause()
    }
}
// a line the audio thread only sees late: the overshoot must carry over
deck.seek(50); deck.play()
let now = Int(50 * sampleRate)
deck.scheduleJump(at: now - 100, to: Int(100 * sampleRate))
deck.render(frames: 512, left: L, right: R)
let carried = Int(deck.position * sampleRate) - Int(100 * sampleRate)
print("   late line (100 frames past): continued at target + \(carried) frames (expected 100 + 512 = 612) \(carried == 612 ? "OK" : "WRONG")")
allExact = allExact && carried == 612
deck.pause()
print(allExact ? "   All jumps sample-exact." : "   SOME JUMPS WERE OFF.")

print(String(format: "\nMemory: %.0f MB resident (was %.0f MB before decoding). Stems in memory: %.0f MB; mix + original: %.0f MB",
             rss(), mem0, Double(stems.map(\.bytes).reduce(0, +)) / 1e6, Double(mixTrack.bytes + orig.bytes) / 1e6))

if let secs = live {
    print("\n3. Live Core Audio output, silent (volume 0), \(Int(secs)) s, a beat lock jump every 2 s")
    let out = DeckEngine()
    out.setAudio(mix: nil, stems: stems)
    try out.startOutput(bufferFrames: 128, volume: 0)
    print(String(format: "   I/O buffer %d frames (%.1f ms) · output latency %.1f ms", out.bufferFrames, Double(out.bufferFrames) / sampleRate * 1000, out.outputLatencySeconds * 1000))
    out.seek(20); out.play()
    let start = Date()
    var jumps = 0, exact = 0, lastFired = 0
    while -start.timeIntervalSinceNow < secs {
        try await Task.sleep(nanoseconds: 2_000_000_000)
        let f = out.jumpsFired.load(ordering: .relaxed)
        if f > lastFired { lastFired = f; jumps += 1; if out.lastJumpFrom.load(ordering: .relaxed) == out.lastJumpLine.load(ordering: .relaxed) { exact += 1 } }
        if !out.isPlaying { out.seek(20); out.play() }
        let to = beats[min(beats.count - 1, fd + 4 * Int.random(in: 2...80))]
        out.quantizedJump(to: to, beats: beats, fd: fd, every: 4)
    }
    out.pause()
    let cb = out.callbacks.load(ordering: .relaxed), late = out.lateCallbacks.load(ordering: .relaxed)
    print(String(format: "   %d callbacks · %d late (gap > 1.5 buffers) · longest gap %.2f ms · slowest render %.3f ms of a %.2f ms budget",
                 cb, late, Double(out.maxGapNanos.load(ordering: .relaxed)) / 1e6, Double(out.maxRenderNanos.load(ordering: .relaxed)) / 1e6,
                 Double(out.bufferFrames) / sampleRate * 1000))
    print("   jumps fired live: \(jumps), on the exact frame: \(exact)")
}

print("\n4. Loop (offline, through the real render path, 512-frame buffers)")
do {
    let deck = DeckEngine()
    deck.setAudio(mix: nil, stems: stems)
    let L = UnsafeMutablePointer<Float>.allocate(capacity: 4096), R = UnsafeMutablePointer<Float>.allocate(capacity: 4096)
    // a 4-bar loop on the grid: bars 9-12
    let s = beats[fd + 8 * 4], e = beats[fd + 12 * 4]
    deck.seek(s + 1.0); deck.play(); deck.setLoop(start: s, end: e)
    let sF = Int((s * sampleRate).rounded()), eF = Int((e * sampleRate).rounded())
    var minPos = Int.max, maxPos = 0, frames = 0
    while frames < Int(60 * sampleRate) {  // a minute of playback
        deck.render(frames: 512, left: L, right: R); frames += 512
        let p = Int((deck.position * sampleRate).rounded()); minPos = min(minPos, p); maxPos = max(maxPos, p)
    }
    let loops = deck.loopsTaken.load(ordering: .relaxed)
    let expected = (60.0 - (e - s - 1.0)) / (e - s)
    print(String(format: "   loop %.3f–%.3f s (%.2f s): %d wraps in 60 s (expected about %.1f) · playhead stayed in %d…%d (loop %d…%d) %@",
                 s, e, e - s, loops, expected + 1, minPos, maxPos, sF, eF, (minPos >= sF && maxPos <= eF) ? "OK" : "LEFT THE LOOP"))
    // a jump that lands past the loop isn't pulled back
    deck.seek(e + 20); let before = deck.position
    deck.render(frames: 512, left: L, right: R)
    print(String(format: "   seek past the loop end: continued from %.3f s to %.3f s (no wrap) %@", before, deck.position, deck.position > e ? "OK" : "WRAPPED"))
    deck.setLoop(start: nil, end: nil); deck.pause()
}
