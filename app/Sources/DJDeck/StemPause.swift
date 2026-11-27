// Stem separation pauses while music plays: separating takes ~6 GB of memory and the GPU, which a live set shouldn't
// compete with. When a deck starts, the server's queue is paused (the song separating now finishes; no new one starts);
// once nothing has played for 3 minutes it resumes. A queue you paused yourself stays paused, and one you resume
// while playing isn't paused again until the music stops. Test copies (--page) leave the queue alone (unless
// DJDECK_STEMPAUSE=1).
import Foundation

@MainActor
final class StemPause {
    private var pausedByUs = false     // (also in UserDefaults: an app that quit or crashed meanwhile resumes it)
    private var heldThisSet = false    // this stretch of playing has been handled (paused, or found paused already)
    private var lastPlaying = Date.distantPast, asking = false
    private let enabled = !CommandLine.arguments.contains("--page") || ProcessInfo.processInfo.environment["DJDECK_STEMPAUSE"] == "1"   // (testing)
    private static let key = "stemQueuePausedByApp"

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

    /// On quit: a queue paused here goes back on.
    func quitting() {
        guard enabled, pausedByUs else { return }
        var req = URLRequest(url: URL(string: "\(server)/api/stems/queue/resume")!); req.httpMethod = "POST"; req.timeoutInterval = 2
        let done = DispatchSemaphore(value: 0)
        URLSession.shared.dataTask(with: req) { _, r, _ in
            if (r as? HTTPURLResponse)?.statusCode == 200 { UserDefaults.standard.set(false, forKey: StemPause.key) }
            done.signal()
        }.resume()
        _ = done.wait(timeout: .now() + 2)
    }

    private func status(_ then: @escaping @MainActor (Bool?) -> Void) {
        var req = URLRequest(url: URL(string: "\(server)/api/stems/queue")!); req.timeoutInterval = 5
        URLSession.shared.dataTask(with: req) { d, _, _ in
            let j = d.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let paused = j?["paused"] as? Bool
            DispatchQueue.main.async { MainActor.assumeIsolated { then(paused) } }
        }.resume()
    }

    private func post(pause: Bool, _ then: @escaping @MainActor (Bool) -> Void) {
        // (why=music: the server holds its quick analysis queue for this pause only, not for one you made)
        var req = URLRequest(url: URL(string: "\(server)/api/stems/queue/\(pause ? "pause?why=music" : "resume")")!); req.httpMethod = "POST"; req.timeoutInterval = 5
        URLSession.shared.dataTask(with: req) { _, r, _ in
            let ok = (r as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { MainActor.assumeIsolated { then(ok) } }
        }.resume()
    }
}
