import AppKit
import DeckEngine

/// Real-time stems in the app: songs without a STEM file are separated while they play (LiveStems.swift does the
/// work; stems/live.py, the helper, separates). Here: starting the helper, loading songs into live stems, and telling
/// the pages how far along each deck's are.
extension AppDelegate {
    /// The helper: the packaged app's own Python, or the project's stems venv. Its log goes to the server's.
    func setUpLiveStems() {
        let sep = LiveSeparator.shared
        var env = ProcessInfo.processInfo.environment
        env["PYTHONNOUSERSITE"] = "1"; env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.removeValue(forKey: "PYTHONPATH"); env.removeValue(forKey: "PYTHONHOME")
        if let r = AppDelegate.bundleResources {
            sep.command = [r.appendingPathComponent("python/bin/python3").path, r.appendingPathComponent("server/stems/live.py").path]
            env["PHRASEDJ_BUNDLE"] = r.path
            env["PATH"] = r.appendingPathComponent("bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin"
        } else {
            let home = AppDelegate.serverHome
            sep.command = [home.appendingPathComponent("stems/.venv/bin/python").path, home.appendingPathComponent("stems/live.py").path]
        }
        sep.environment = env
        sep.logFile = LogFile.dir.appendingPathComponent("PhraseDJ-server.log")
        sep.log = { msg in djLog("%@", msg) }
        // an engine's speed on this Mac, measured as its model loaded: the server keeps it (Settings and the pages' advice)
        sep.onMeasured = { engine, x, device in
            var req = URLRequest(url: URL(string: "\(server)/api/stems/live")!); req.httpMethod = "POST"; req.timeoutInterval = 5
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try? JSONSerialization.data(withJSONObject: ["measured": [
                "engine": engine, "x": x, "device": device, "mac": Diag.sysctl("machdep.cpu.brand_string") ?? "",
                "ramGB": Int(ProcessInfo.processInfo.physicalMemory / 1_073_741_824)]])
            URLSession.shared.dataTask(with: req).resume()
        }
        preloadLiveEngine()
    }

    /// The chosen engine's model loaded now, once the server answers (Settings ▸ Stems ▸ Load at launch, on unless turned
    /// off): the first song's stems then come ~3 s sooner, and the model doesn't load while songs play. On its own thread.
    private func preloadLiveEngine() {
        DispatchQueue.global(qos: .utility).async {
            let deadline = Date().addingTimeInterval(90)
            while Date() < deadline {
                var req = URLRequest(url: URL(string: "\(server)/api/stems/live")!); req.timeoutInterval = 2
                let sem = DispatchSemaphore(value: 0); var got: Data?
                URLSession.shared.dataTask(with: req) { d, r, _ in if (r as? HTTPURLResponse)?.statusCode == 200 { got = d }; sem.signal() }.resume()
                sem.wait()
                if let got, let j = try? JSONSerialization.jsonObject(with: got) as? [String: Any] {
                    if (j["preload"] as? Bool) != false, let e = j["engine"] as? String, e != "off" {
                        djLog("live stems: loading %@ at launch", e); LiveSeparator.shared.prepare(e)
                    }
                    return
                }
                Thread.sleep(forTimeInterval: 1)
            }
        }
    }

    /// A song without a STEM file, decoded progressively into live stems that `engine` separates as it plays; or, with
    /// no engine ("off"), or no room for them, decoded as it is.
    func decodeLive(_ src: String, engine: String?, cancel: DecodeCancel) async throws -> ProgressiveDecode {
        let url = URL(fileURLWithPath: src)
        guard let engine, engine != "off" else { return try await decodeTracksProgressive(url, only: [0], cancel: cancel) }
        LiveSeparator.shared.prepare(engine)   // (its model loads while the song decodes)
        do {
            return try await decodeTracksProgressive(url, only: [0], cancel: cancel, make: { try LiveStems(frames: $0, engine: engine).makeMix() })
        } catch let e as LiveError {
            djLog("live stems: %@; playing it without", "\(e)")
            return try await decodeTracksProgressive(url, only: [0], cancel: cancel)
        }
    }

    /// The same for a song decoded whole (the single player): its mix copied into live stems. Any thread.
    nonisolated func liveStems(for mix: PCM, engine: String?) -> (PCM, [PCM])? {
        guard let engine, engine != "off" else { return nil }
        do {
            let live = try LiveStems(frames: mix.frames, engine: engine)
            let m = live.makeMix(copying: mix), s = live.makeStems()
            LiveSeparator.shared.add(live)
            return (m, s)
        } catch { djLog("live stems: %@; playing it without", "\(error)"); return nil }
    }

    /// For the pages: how a deck's live stems stand (nil: it has none). ahead: seconds of stems from where it plays.
    func liveInfo(_ live: LiveStems?, at frame: Int) -> [String: Any]? {
        guard let live else { return nil }
        var d: [String: Any] = ["engine": live.engine, "state": live.state, "done": (live.done * 1000).rounded() / 1000,
                                "ahead": (live.secondsReady(from: frame) * 10).rounded() / 10, "pressure": Diag.pressure]
        if let f = live.failure { d["failure"] = f }
        return d
    }

    /// The stem lanes' waveforms as live stems fill in: what changed since the last time (or all of it: `all`).
    func emitLivePeaks(deck d: Int, _ dk: Deck, all: Bool = false) {
        guard let live = dk.live else { return }
        let from: Int, rate: Double, stems: [String: ([UInt8], [UInt8])]
        if all { (rate, stems) = live.envelopes(); from = 0 }
        else if let e = live.takeEnvelopes() { (from, rate, stems) = e } else { return }
        var s: [String: Any] = [:]
        for (k, v) in stems { s[k] = ["max": Data(v.0).base64EncodedString(), "rms": Data(v.1).base64EncodedString()] }
        emitADJ("livepeaks", ["deck": d, "uuid": adjUUID[d] ?? NSNull(), "rate": rate, "from": from, "length": live.frames / LiveStems.envHop + 1,
                              "stems": s, "ranges": live.readyRanges()])
    }
}
