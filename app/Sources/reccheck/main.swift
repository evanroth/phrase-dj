// reccheck: the session recorder (DeckEngine/SessionRecorder.swift) can't put the app at risk. With a mixer that isn't
// playing (its recRing fed here, as the audio thread would), the app's memory is measured throughout:
//   1. a long set (30 min of audio, fed as fast as the encoder takes it): memory flat, the MP3 as long as what went in;
//   2. the encoder frozen (SIGSTOP) while audio keeps coming for 12 s: memory flat (audio dropped, not queued), and
//      stopping returns within seconds;
//   3. the encoder killed mid-set: no crash; it says why; stopping is quick; what was recorded is kept;
//   4. the disk nearly full: it won't start; during a recording, it says to stop.
//   reccheck [minutes for 1, default 30]
import Foundation
import Darwin
import DeckEngine

func footprintMB() -> Double {
    var info = task_vm_info_data_t(), count = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<integer_t>.size)
    let r = withUnsafeMutablePointer(to: &info) { $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count) } }
    return r == KERN_SUCCESS ? Double(info.phys_footprint) / 1048576 : -1
}
let dir = FileManager.default.temporaryDirectory.appendingPathComponent("reccheck-\(getpid())")
try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
defer { try? FileManager.default.removeItem(at: dir) }
let minutes = Double(CommandLine.arguments.dropFirst().first ?? "") ?? 30
var bad = 0
setvbuf(stdout, nil, _IONBF, 0)
@MainActor
func check(_ ok: Bool, _ what: String) { print(ok ? "  ok  \(what)" : "  BAD \(what)"); if !ok { bad += 1 } }
let mixer = Mixer(deckCount: 2)
let block = 4096
let L = UnsafeMutablePointer<Float>.allocate(capacity: block), R = UnsafeMutablePointer<Float>.allocate(capacity: block)
var ph = 0.0
@MainActor
func tone() { for i in 0..<block { L[i] = 0.3 * Float(sin(ph)); R[i] = 0.3 * Float(sin(ph * 1.5)); ph += 2 * .pi * 440 / sampleRate; _ = i } }
func duration(_ u: URL) -> Double {
    let p = Process(); p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    p.arguments = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", u.path]
    let o = Pipe(); p.standardOutput = o
    do { try p.run() } catch { print("ffprobe: \(error)"); return -1 }
    p.waitUntilExit()
    return Double(String(data: o.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "") ?? -1
}

// 1. a long set
do {
    print("1. a \(Int(minutes)) minute set, as fast as the encoder takes it")
    let r = try SessionRecorder(mixer: mixer, raneDevice: nil, folder: dir)
    let total = Int(minutes * 60 * sampleRate)
    var fed = 0, peak = 0.0, samples: [Double] = []
    let m0 = footprintMB(), t0 = Date()
    while fed < total {
        while fed - r.frames > Int(2 * sampleRate) { usleep(2000) }   // (keep 2 s waiting at most, as real time would)
        tone(); mixer.recRing.write(L, R, block); fed += block
        if fed % Int(60 * sampleRate) < block { let m = footprintMB(); samples.append(m); peak = max(peak, m) }
    }
    while r.frames < fed && Date().timeIntervalSince(t0) < 600 { usleep(10000) }
    let err = r.finish(), d = duration(r.url)
    print(String(format: "  %.0f s of audio in %.0f s; memory %.1f MB at the start, %.1f MB at most (each minute: %@)", Double(fed) / sampleRate, Date().timeIntervalSince(t0), m0, peak, samples.map { String(format: "%.1f", $0) }.joined(separator: " ")))
    check(err == nil, "finished cleanly (\(err ?? "ok"))")
    check(abs(d - Double(fed) / sampleRate) < 0.2, String(format: "the MP3 is %.2f s long, %.2f s went in", d, Double(fed) / sampleRate))
    check(peak - m0 < 20, String(format: "memory grew %.1f MB over the set", peak - m0))
    check(r.dropped() == 0, "nothing dropped")
} catch { print("1: \(error)"); bad += 1 }

// 2. the encoder frozen while audio keeps coming: memory stays flat; let go, it carries on (the audio while it was
// frozen past the ring dropped); frozen and stopped, stopping still returns within seconds, keeping the set till then
@MainActor
func realtime(_ secs: Double, _ each: (Int) -> Void = { _ in }) {
    for i in 0..<Int(secs * sampleRate) / block { tone(); mixer.recRing.write(L, R, block); usleep(UInt32(Double(block) / sampleRate * 1e6)); each(i) }
}
do {
    print("2. the encoder frozen (SIGSTOP) for 12 s, audio coming in real time, then let go")
    let r = try SessionRecorder(mixer: mixer, raneDevice: nil, folder: dir)
    realtime(2)
    kill(r.encoderPID, SIGSTOP)
    let m0 = footprintMB(); var peak = m0
    realtime(12) { i in if i % 20 == 0 { peak = max(peak, footprintMB()) } }
    kill(r.encoderPID, SIGCONT)
    let f0 = r.frames
    realtime(3)
    let lost = r.dropped(), err = r.finish()
    check(peak - m0 < 5, String(format: "memory while frozen: %.1f → %.1f MB at most", m0, peak))
    check(lost > 3 && lost < 12, String(format: "%.1f s dropped (past the ring), not queued", lost))
    check(r.frames > f0 && err == nil, "let go, it carried on and finished cleanly (\(err ?? "ok"))")
    let d = duration(r.url)
    check(d > 9 && d < 16, String(format: "the MP3: %.1f s", d))
    print("2b. the encoder frozen, then stopped while frozen")
    let r2 = try SessionRecorder(mixer: mixer, raneDevice: nil, folder: dir)
    realtime(3)
    kill(r2.encoderPID, SIGSTOP)
    realtime(5)
    let t = Date(), err2 = r2.finish(), took = Date().timeIntervalSince(t)
    check(took < 10, String(format: "stopping took %.1f s (%@)", took, err2 ?? "ok"))
    let d2 = duration(r2.url)
    check(d2 > 2, String(format: "what came before is kept (%.1f s)", d2))
} catch { print("2: \(error)"); bad += 1 }

// 3. the encoder killed mid-set
do {
    print("3. the encoder killed mid-set")
    let r = try SessionRecorder(mixer: mixer, raneDevice: nil, folder: dir)
    for _ in 0..<Int(3 * sampleRate) / block { tone(); mixer.recRing.write(L, R, block); usleep(UInt32(Double(block) / sampleRate * 1e6)) }
    kill(r.encoderPID, SIGKILL)
    for _ in 0..<Int(2 * sampleRate) / block { tone(); mixer.recRing.write(L, R, block); usleep(UInt32(Double(block) / sampleRate * 1e6)) }
    let why = r.problem(), t = Date(), err = r.finish(), took = Date().timeIntervalSince(t)
    check(why != nil, "it says to stop: \(why ?? "nothing")")
    check(took < 2, String(format: "stopping took %.1f s (%@)", took, err ?? "ok"))
    check(FileManager.default.fileExists(atPath: r.url.path), "the file up to there is kept")
} catch { print("3: \(error)"); bad += 1 }

// 4. the disk nearly full
print("4. the disk nearly full")
do {
    SessionRecorder.minFreeToStart = Int64.max
    do { _ = try SessionRecorder(mixer: mixer, raneDevice: nil, folder: dir); check(false, "it started anyway") }
    catch { check(true, "won't start: \(error.localizedDescription)") }
    SessionRecorder.minFreeToStart = 0
    let r = try SessionRecorder(mixer: mixer, raneDevice: nil, folder: dir)
    tone(); mixer.recRing.write(L, R, block); usleep(200000)
    check(r.problem() == nil, "plenty of room: nothing to stop for")
    SessionRecorder.minFree = Int64.max
    check(r.problem()?.contains("disk") == true, "during a recording: \(r.problem() ?? "nothing")")
    _ = r.finish()
} catch { print("4: \(error)"); bad += 1 }
print(bad == 0 ? "ALL OK" : "\(bad) BAD")
exit(bad == 0 ? 0 : 1)
