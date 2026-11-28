// Set telemetry for DJDeck.log: enough to follow a set afterwards and find what went wrong, one line per event.
// - every command the page sends the engine (the effect of every click, key and controller move): at once, or, for a
//   knob, fader or scratch, one line once it settles (first → last value, how many moves, how long)
// - while music plays, every 30 s: memory, CPU and GPU (the app, the library server and the helpers), the mixer's
//   audio (worst render against its budget, late callbacks), each playing deck's song, speed and live stems, heat
// - a deck's live stems falling behind it (it plays the mix, without stems) and catching up, as they happen
// - a set's start, and its summary after 3 minutes of silence or at quit
import AppKit
import Darwin
import DeckEngine
import IOKit

@MainActor final class SetLog {
    static let shared = SetLog()

    // (logged where they're handled already, or polls with nothing to say)
    private let skip: Set<String> = ["log", "dd.play", "dd.pause", "dd.sync", "dd.seek", "dd.jumpAt", "dd.beatJump", "dd.init", "dd.state",
                                     "adj.load", "adj.livepeaks", "adj.export.render", "audio.devices", "cast.status", "cast.state", "cast.info",
                                     "dd.recState", "video.snap", "handoff", "load", "play", "pause", "seek", "qjump", "gains", "gridclick"]
    // (moved continuously: one line once the gesture settles)
    private let continuous: Set<String> = ["dd.pitch", "dd.filter", "dd.vol", "dd.eq", "dd.stem", "dd.fx", "dd.hpGain", "dd.cueMix", "dd.xf",
                                           "adj.gain", "dd.scratch", "dd.scratchTo", "dd.paddle", "dd.held", "dd.ctrl"]

    private struct Gesture { var first: String, last: String, moves: Int, start: Date, at: Date }
    private var gestures: [String: Gesture] = [:]
    private var settle: Timer?

    /// A command from the page to the engine.
    func command(_ cmd: String, _ m: [String: Any]) {
        if cmd == "adj.load" { loads += 1 }
        guard !skip.contains(cmd) else { return }
        let (key, value) = describe(cmd, m)
        guard continuous.contains(cmd) else { djLog("action: %@%@", key, value.isEmpty ? "" : " · \(value)"); return }
        let now = Date()
        if var g = gestures[key] { g.last = value; g.moves += 1; g.at = now; gestures[key] = g }
        else { gestures[key] = Gesture(first: value, last: value, moves: 1, start: now, at: now) }
        if settle == nil {
            settle = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { _ in MainActor.assumeIsolated { SetLog.shared.settled(all: false) } }
        }
    }

    /// The command as "what" (its name, deck, and the words that say which control) and "how much" (its numbers).
    private func describe(_ cmd: String, _ m: [String: Any]) -> (String, String) {
        var key = cmd, vals: [String] = []
        if let d = (m["deck"] as? NSNumber)?.intValue { key += " deck \(d + 1)" }
        for k in m.keys.sorted() where k != "cmd" && k != "deck" {
            switch m[k] {
            case let n as NSNumber where CFGetTypeID(n) == CFBooleanGetTypeID(): key += " \(k) \(n.boolValue)"
            case let n as NSNumber: vals.append("\(k) \(Self.num(n.doubleValue))")
            case let s as String: key += cmd.hasPrefix("cast.") ? " \(k) …" : " \(k) \(s.count > 40 ? s.prefix(40) + "…" : s)"   // (BROADCAST: keys and passwords)
            case let a as [Any]: vals.append("\(k) [\(a.count)]")
            case is [String: Any]: vals.append("\(k) {…}")
            default: break
            }
        }
        return (key, vals.joined(separator: ", "))
    }

    private static func num(_ x: Double) -> String { x == x.rounded() && abs(x) < 1e9 ? String(Int(x)) : String(format: "%.3f", x) }

    private func settled(all: Bool) {
        let now = Date()
        for (k, g) in gestures where all || now.timeIntervalSince(g.at) > 0.6 {
            gestures[k] = nil
            djLog("action: %@ · %@%@", k, g.first == g.last ? g.last : "\(g.first) → \(g.last)",
                  g.moves > 1 ? String(format: " (%d moves over %.1f s)", g.moves, g.at.timeIntervalSince(g.start)) : "")
        }
        if gestures.isEmpty { settle?.invalidate(); settle = nil }
    }

    // MARK: while music plays

    private weak var app: AppDelegate?
    private var setStart: Date?, quietSince: Date?
    private var loads = 0, behindEvents = 0, lateTotal = 0, peakMB = 0, peakGPU = 0, worstRender = 0.0
    private var behind: Set<Int> = []
    private var lastCallbacks = 0, lastLate = 0, lastSample = Date.distantPast
    private let sampler = DispatchQueue(label: "set telemetry", qos: .utility)
    nonisolated(unsafe) private var lastCPU: [pid_t: UInt64] = [:]   // (the sampler queue only)
    nonisolated(unsafe) private var lastCPUAt = Date()

    func start(_ app: AppDelegate) {
        self.app = app
        Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { _ in MainActor.assumeIsolated { SetLog.shared.second() } }
    }

    /// Once a second: the set starting or ending, live stems falling behind, and every 30 s the numbers.
    private func second() {
        guard let app else { return }
        let mx = app.mixer, now = Date()
        let playing = mx.decks.indices.filter { mx.decks[$0].isPlaying }
        if !playing.isEmpty {
            quietSince = nil
            if setStart == nil {
                setStart = now; behindEvents = 0; lateTotal = 0; peakMB = 0; peakGPU = 0; worstRender = 0   // (loads: counted from the last set's end, so the first songs count)
                lastCallbacks = mx.callbacks.load(ordering: .relaxed); lastLate = mx.lateCallbacks.load(ordering: .relaxed)
                _ = mx.windowMaxRenderNanos.exchange(0, ordering: .relaxed)
                djLog("set: started (deck %@ playing)", playing.map { "\($0 + 1)" }.joined(separator: ","))
            }
        } else if setStart != nil {
            if quietSince == nil { quietSince = now }
            if now.timeIntervalSince(quietSince!) > 180 { finish("3 minutes without music") }
        }
        for i in mx.decks.indices {
            let dk = mx.decks[i]
            guard let live = dk.live, dk.isPlaying, dk.position < live.frames else { if behind.remove(i) != nil { djLog("set: deck %d live stems: stopped behind", i + 1) }; continue }
            let ready = live.isReady(frame: dk.position)
            if !ready && behind.insert(i).inserted {
                behindEvents += 1
                djLog("set: deck %d live stems fell behind the playhead at %.1f s (%@): it plays the mix, without stems, %.0f%% separated",
                      i + 1, Double(dk.position) / sampleRate, app.adjUUID[i].map { String($0.prefix(8)) } ?? "-", live.done * 100)
            } else if ready && behind.remove(i) != nil {
                djLog("set: deck %d live stems caught up at %.1f s", i + 1, Double(dk.position) / sampleRate)
            }
        }
        if setStart != nil && now.timeIntervalSince(lastSample) >= 30 { lastSample = now; sample() }
    }

    /// The numbers: the audio's here (cheap), the processes' and the GPU's on a background queue.
    private func sample() {
        guard let app else { return }
        let mx = app.mixer
        let cb = mx.callbacks.load(ordering: .relaxed), late = mx.lateCallbacks.load(ordering: .relaxed)
        let render = Double(mx.windowMaxRenderNanos.exchange(0, ordering: .relaxed)) / 1e6
        let budget = 256 / sampleRate * 1000   // (ms: the mixer's 256-frame buffer)
        let audio = String(format: "audio worst render %.2f of %.1f ms, %d of %d callbacks late", render, budget, late - lastLate, cb - lastCallbacks)
        lateTotal += late - lastLate; worstRender = max(worstRender, render)
        lastCallbacks = cb; lastLate = late
        let decks = mx.decks.indices.filter { mx.decks[$0].isPlaying }.map { i -> String in
            let dk = mx.decks[i]
            let live = dk.live == nil ? "" : String(format: ", live stems %.0f s ahead", dk.liveAhead ?? 0)
            return String(format: "deck %d %@ at %+.1f%%%@%@", i + 1, app.adjUUID[i].map { String($0.prefix(8)) } ?? "-", (mx.rate(of: i) - 1) * 100,
                          mx.isSynced(i) ? String(format: " synced ×%g", mx.syncMul(i)) : i == mx.masterIndex ? " master" : "", live)
        }.joined(separator: "; ")
        let liveStats = LiveSeparator.shared.stats.compactMap { k, v -> String? in
            guard let e = v as? [String: Double], let x = e["xRealtime"] else { return nil }
            return String(format: "%@ %.0f jobs at %.1f× real time", k, e["jobs"] ?? 0, x)
        }.sorted().joined(separator: ", ")
        sampler.async { [self] in
            let procs = processes()
            let gpu = Self.gpu()
            let mb = Diag.footprintMB()
            DispatchQueue.main.async { MainActor.assumeIsolated {
                self.peakMB = max(self.peakMB, mb); self.peakGPU = max(self.peakGPU, gpu?.util ?? 0)
                djLog("set: %@ · %@ · GPU %@ · %@ · thermal %@%@", decks.isEmpty ? "nothing playing" : decks, audio,
                      gpu.map { "\($0.util)%, \($0.memMB) MB" } ?? "?", procs, Diag.thermalName, liveStats.isEmpty ? "" : " · live stems: \(liveStats)")
            } }
        }
    }

    /// The set's summary: at quit, or once nothing has played for 3 minutes.
    func finish(_ why: String) {
        settled(all: true)
        guard let start = setStart else { return }
        djLog("set: ended (%@) after %.0f min · %d songs loaded · worst render %.2f ms · %d late callbacks · live stems fell behind %d times · peak memory %d MB · peak GPU %d%%",
              why, Date().timeIntervalSince(start) / 60, loads, worstRender, lateTotal, behindEvents, peakMB, peakGPU)
        setStart = nil; quietSince = nil; loads = 0
    }

    // MARK: processes and GPU (the sampler queue)

    /// Each process's CPU (since the last sample) and memory: the app, its helpers, the server and the server's helpers.
    nonisolated private func processes() -> String {
        let port = URL(string: server)?.port ?? 8777
        let srv = (try? String(contentsOf: Diag.dir.appendingPathComponent("server-\(port).pid"), encoding: .utf8))
            .flatMap { pid_t($0.trimmingCharacters(in: .whitespacesAndNewlines)) }.flatMap { kill($0, 0) == 0 ? $0 : nil }
        var list: [(pid_t, String)] = [(getpid(), "app")] + Self.children(getpid()).map { ($0, Self.script($0) ?? "app helper") }
        if let srv { list += [(srv, "server")] + Self.children(srv).map { ($0, Self.script($0) ?? "server helper") } }
        var tb = mach_timebase_info_data_t(); mach_timebase_info(&tb)
        let now = Date(), secs = max(0.001, now.timeIntervalSince(lastCPUAt))
        var seen: [pid_t: UInt64] = [:]
        let parts = list.compactMap { pid, name -> String? in
            var ri = rusage_info_v4()
            let ok = withUnsafeMutablePointer(to: &ri) { $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) { proc_pid_rusage(pid, RUSAGE_INFO_V4, $0) } } == 0
            guard ok else { return nil }
            let ticks = ri.ri_user_time + ri.ri_system_time
            seen[pid] = ticks
            let cpu = lastCPU[pid].map { Double(ticks &- $0) * Double(tb.numer) / Double(tb.denom) / 1e9 / secs * 100 }
            return "\(name) \(cpu.map { String(format: "%.0f%%", $0) } ?? "–") \(ri.ri_phys_footprint >> 20) MB"
        }
        lastCPU = seen; lastCPUAt = now
        return parts.joined(separator: ", ")
    }

    nonisolated private static func children(_ pid: pid_t) -> [pid_t] {
        var buf = [pid_t](repeating: 0, count: 64)
        let n = proc_listchildpids(pid, &buf, Int32(buf.count * MemoryLayout<pid_t>.size))
        return n > 0 ? Array(buf.prefix(Int(n))).filter { $0 > 0 } : []
    }

    /// A Python process's script (estimate_worker.py, service.py…), from its arguments.
    nonisolated private static func script(_ pid: pid_t) -> String? {
        var mib: [Int32] = [CTL_KERN, KERN_PROCARGS2, pid], size = 0
        guard sysctl(&mib, 3, nil, &size, nil, 0) == 0, size > 0 else { return nil }
        var buf = [CChar](repeating: 0, count: size)
        guard sysctl(&mib, 3, &buf, &size, nil, 0) == 0 else { return nil }
        let words = buf.split(separator: 0, omittingEmptySubsequences: true).map { String(cString: Array($0) + [0]) }
        return words.first { $0.hasSuffix(".py") }.map { ($0 as NSString).lastPathComponent }
    }

    /// The GPU's use (%) and the memory in use on it (MB), from IOKit's accelerator statistics.
    nonisolated private static func gpu() -> (util: Int, memMB: Int)? {
        var it: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOAccelerator"), &it) == KERN_SUCCESS else { return nil }
        defer { IOObjectRelease(it) }
        var out: (Int, Int)?
        var s = IOIteratorNext(it)
        while s != 0 {
            var props: Unmanaged<CFMutableDictionary>?
            if IORegistryEntryCreateCFProperties(s, &props, kCFAllocatorDefault, 0) == KERN_SUCCESS,
               let d = props?.takeRetainedValue() as? [String: Any], let ps = d["PerformanceStatistics"] as? [String: Any] {
                out = ((ps["Device Utilization %"] as? NSNumber)?.intValue ?? 0, ((ps["In use system memory"] as? NSNumber)?.intValue ?? 0) >> 20)
            }
            IOObjectRelease(s); s = IOIteratorNext(it)
        }
        return out
    }
}
