// Stem separation pauses while music plays: separating takes ~6 GB of memory and the GPU, which a live set shouldn't
// compete with. When a deck starts, the server's queue is paused (the song separating now finishes; no new one starts);
// once nothing has played for 3 minutes it resumes. A queue you paused yourself stays paused, and one you resume
// while playing isn't paused again until the music stops. Test copies (--page) leave the queue alone (unless
// PHRASEDJ_STEMPAUSE=1).
// Real-time stems: while a deck plays a song whose live stems aren't all separated yet, the server freezes the
// separation that's running (it would otherwise share the GPU: live stems fell behind, 1.2x real time beside it, 2.1x
// without, M2 Pro), whoever paused what. Asked again every 10 s; the server lets go 45 s after the last (a crash).
import Foundation

@MainActor
final class StemPause {
    private var pausedByUs = false     // (also in UserDefaults: an app that quit or crashed meanwhile resumes it)
    private var heldThisSet = false    // this stretch of playing has been handled (paused, or found paused already)
    private var lastPlaying = Date.distantPast, asking = false
    private let enabled = !CommandLine.arguments.contains("--page") || ProcessInfo.processInfo.environment["PHRASEDJ_STEMPAUSE"] == "1"   // (testing)
    private nonisolated static let key = "stemQueuePausedByApp"
    private var yieldAsked = Date.distantPast, yielding = false, lastLive = Date.distantPast

    init() {
        guard enabled, UserDefaults.standard.bool(forKey: StemPause.key) else { return }
        UserDefaults.standard.set(false, forKey: StemPause.key)
        post(pause: false) { _ in djLog("stems queue: resumed (the app had paused it before it last quit)") }
    }

    func update(playing: Bool) {
        guard enabled, !asking else { return }
        let now = Date()
        if playing {
            lastPlaying = now
            guard !heldThisSet else { return }
            heldThisSet = true; asking = true
            status { [weak self] paused in   // (already paused, by you: leave it to you)
                guard let self else { return }
                if paused != false { self.asking = false; return }
                self.post(pause: true) { ok in
                    self.asking = false
                    if ok { self.pausedByUs = true; UserDefaults.standard.set(true, forKey: StemPause.key); djLog("stems queue: paused while music plays") }
                }
            }
        } else if heldThisSet && now.timeIntervalSince(lastPlaying) > 180 {
            heldThisSet = false
            guard pausedByUs else { return }
            asking = true
            post(pause: false) { ok in
                self.asking = false
                if ok { self.pausedByUs = false; UserDefaults.standard.set(false, forKey: StemPause.key); djLog("stems queue: resumed (nothing has played for 3 minutes)") }
            }
        }
    }

    /// Each tick: whether a playing deck needs its live stems separated now (the server freezes its own separation).
    func update(live: Bool) {
        guard enabled else { return }
        let now = Date()
        if live { lastLive = now }
        if live, now.timeIntervalSince(yieldAsked) > 10 {
            yieldAsked = now
            if !yielding { djLog("stems queue: held while real-time stems play") }
            yielding = true; postYield(45)
        } else if !live && yielding && now.timeIntervalSince(lastLive) > 15 {   // (not at the first tick without: a load flickers)
            yielding = false; yieldAsked = .distantPast; postYield(0)
            djLog("stems queue: carries on (no real-time stems playing)")
        }
    }

    private func postYield(_ seconds: Int) {
        var req = URLRequest(url: URL(string: "\(server)/api/stems/queue/yield?seconds=\(seconds)")!); req.httpMethod = "POST"; req.timeoutInterval = 5
        URLSession.shared.dataTask(with: req).resume()
    }

    /// On quit: a queue paused here goes back on (and a frozen separation carries on).
    func quitting() {
        if enabled && yielding {
            var req = URLRequest(url: URL(string: "\(server)/api/stems/queue/yield?seconds=0")!); req.httpMethod = "POST"; req.timeoutInterval = 2
            let done = DispatchSemaphore(value: 0)
            URLSession.shared.dataTask(with: req) { _, _, _ in done.signal() }.resume()
            _ = done.wait(timeout: .now() + 2)
        }
        guard enabled, pausedByUs else { return }
        var req = URLRequest(url: URL(string: "\(server)/api/stems/queue/resume")!); req.httpMethod = "POST"; req.timeoutInterval = 2
        let done = DispatchSemaphore(value: 0)
        URLSession.shared.dataTask(with: req) { _, r, _ in
            if (r as? HTTPURLResponse)?.statusCode == 200 { UserDefaults.standard.set(false, forKey: StemPause.key) }
            done.signal()
        }.resume()
        _ = done.wait(timeout: .now() + 2)
    }

    private func status(_ then: @escaping @MainActor @Sendable (Bool?) -> Void) {
        var req = URLRequest(url: URL(string: "\(server)/api/stems/queue")!); req.timeoutInterval = 5
        URLSession.shared.dataTask(with: req) { d, _, _ in
            let j = d.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let paused = j?["paused"] as? Bool
            DispatchQueue.main.async { MainActor.assumeIsolated { then(paused) } }
        }.resume()
    }

    private func post(pause: Bool, _ then: @escaping @MainActor @Sendable (Bool) -> Void) {
        // (why=music: the server holds its quick analysis queue for this pause only, not for one you made)
        var req = URLRequest(url: URL(string: "\(server)/api/stems/queue/\(pause ? "pause?why=music" : "resume")")!); req.httpMethod = "POST"; req.timeoutInterval = 5
        URLSession.shared.dataTask(with: req) { _, r, _ in
            let ok = (r as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { MainActor.assumeIsolated { then(ok) } }
        }.resume()
    }
}
