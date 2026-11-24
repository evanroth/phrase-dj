// VIDEO's Skyscapes layer: Evan Roth's Skyscapes videos (one-minute loops of the sky, 9:16), streamed from skyscap.es,
// cross-dissolving from one to the next as the Skyscapes Clock does. Nothing is bundled: the list comes from
// https://skyscap.es/pieces.php (a snapshot, SkyscapesList.swift, when that can't be reached), and every video plays
// from the internet.
//   change   "phrase" (a phrase change of a deck heard), "song" (another song heard first), or "timer" (every
//            `minutes`); the counts are VIDEO's own (Video.swift: phraseCount, songCount)
//   fade     the cross-dissolve, seconds (default 5, as the clock)
//   rotate   turn a portrait video 90° on a landscape screen (or the reverse) so it fills it (default on)
// Each video plays once before any repeats (shuffled). One that doesn't load in 15 s is skipped for another; with
// nothing loading (no internet), the layer says so once.
import AppKit
import AVFoundation

struct SkyscapesPiece: Codable, Equatable {
    var url: String
    var city: String
    var year: String
}

final class SkyscapesLayer: VideoLayerView {
    private let host = CALayer()
    private let players = [AVPlayer(), AVPlayer()]
    private let shows: [AVPlayerLayer]
    lazy var view: NSView = { let v = SkyView(self); v.layer = host; v.wantsLayer = true; v.autoresizingMask = [.width, .height]; return v }()
    private var spec = VideoLayerSpec(id: "skyscapes", type: "skyscapes")
    private var front = 0                       // the player shown
    private var loading = false, running = false
    private var order: [SkyscapesPiece] = [], played = 0
    private var shape: [CGSize?] = [nil, nil]   // each player's video size, once known
    private var lastPhrase: Int?, lastSong: Int?, changedAt = Date()
    private var failures = 0, saidOffline = false
    private var ends: [NSObjectProtocol] = []
    var failed: ((String) -> Void)?

    static var list: [SkyscapesPiece]?          // (the live list, once loaded this run)
    static let listURL = URL(string: "https://skyscap.es/pieces.php")!

    final class SkyView: NSView {
        weak var owner: SkyscapesLayer?
        init(_ o: SkyscapesLayer) { owner = o; super.init(frame: .zero) }
        required init?(coder: NSCoder) { nil }
        override func layout() { super.layout(); owner?.place() }
        override func setFrameSize(_ newSize: NSSize) { super.setFrameSize(newSize); owner?.place() }
        override func hitTest(_ point: NSPoint) -> NSView? { nil }
    }

    init() {
        shows = players.map { AVPlayerLayer(player: $0) }
        host.backgroundColor = NSColor.black.cgColor
        for (i, s) in shows.enumerated() {
            s.videoGravity = .resizeAspectFill; s.opacity = 0; s.backgroundColor = NSColor.clear.cgColor
            host.addSublayer(s)
            players[i].isMuted = true; players[i].actionAtItemEnd = .none
            // a one-minute loop: from the top again at its end
            ends.append(NotificationCenter.default.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: nil, queue: .main) { [weak self] n in
                guard let self, let item = n.object as? AVPlayerItem, self.players[i].currentItem === item else { return }
                self.players[i].seek(to: .zero)
            })
        }
    }
    deinit { ends.forEach { NotificationCenter.default.removeObserver($0) } }

    func update(_ s: VideoLayerSpec) {
        let was = spec
        spec = s
        view.alphaValue = CGFloat(s.on ? s.opacity : 0)
        if s.on && !running { start() } else if !s.on && running { stop() }
        if was.rotate != s.rotate { place() }
        if was.change != s.change || was.minutes != s.minutes { changedAt = Date() }
    }

    func start() {
        guard spec.on, !running else { return }
        running = true
        if players[front].currentItem == nil { next() } else { players[front].play() }
    }
    func stop() {
        running = false
        players.forEach { $0.pause() }
    }

    /// VIDEO's tick (60 a second while the output is on): a new video on the phrase, the song or the timer.
    func tick(phrase: Int, song: Int) {
        guard running, !loading else { return }
        let change = spec.change ?? "phrase"
        defer { lastPhrase = phrase; lastSong = song }
        switch change {
        case "song": if let l = lastSong, l != song { next() }
        case "timer": if Date().timeIntervalSince(changedAt) >= max(0.25, spec.minutes ?? 2) * 60 { next() }
        default: if let l = lastPhrase, l != phrase { next() }
        }
    }

    // MARK: the list

    private func pieces(_ done: @escaping ([SkyscapesPiece]) -> Void) {
        if let l = Self.list { done(l); return }
        var req = URLRequest(url: Self.listURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 6)
        req.setValue("Phrase DJ", forHTTPHeaderField: "User-Agent")
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            let ok = (resp as? HTTPURLResponse)?.statusCode == 200
            let live = ok ? data.flatMap { try? JSONDecoder().decode([SkyscapesPiece].self, from: $0) } : nil
            DispatchQueue.main.async {
                if let live, !live.isEmpty { Self.list = live; djLog("video: skyscapes: %d pieces from skyscap.es", live.count); done(live) }
                else { djLog("video: skyscapes: the live list couldn't be loaded; the bundled one (%d)", Self.fallback.count); done(Self.fallback) }
            }
        }.resume()
    }
    /// The next piece: shuffled, each once before any repeats (and never the one showing again at once)
    private func pick(_ from: [SkyscapesPiece]) -> SkyscapesPiece? {
        if played >= order.count || order.isEmpty || Set(order.map(\.url)) != Set(from.map(\.url)) {
            var o = from.shuffled()
            if o.count > 1, let cur = current, o.first?.url == cur.url { o.swapAt(0, o.count - 1) }
            order = o; played = 0
        }
        guard played < order.count else { return nil }
        defer { played += 1 }
        return order[played]
    }
    private var current: SkyscapesPiece?

    /// The folder names use symbols (○□): the path percent-encoded, as the clock and DOOM Reader do
    static func encoded(_ s: String) -> URL? {
        if let u = URL(string: s) { return u }
        guard let r = s.range(of: "://"), let slash = s[r.upperBound...].firstIndex(of: "/") else { return nil }
        let path = String(s[slash...]).addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? ""
        return URL(string: String(s[..<slash]) + path)
    }

    // MARK: changing

    /// Load the next piece on the hidden player; once it can play, dissolve to it.
    func next() {
        guard running, !loading else { return }
        loading = true; changedAt = Date()
        pieces { [weak self] list in
            guard let self else { return }
            guard self.running, let p = self.pick(list), let url = Self.encoded(p.url) else { self.loading = false; return }
            let back = 1 - self.front, item = AVPlayerItem(url: url)
            item.preferredForwardBufferDuration = 8
            self.players[back].replaceCurrentItem(with: item)
            self.shape[back] = nil
            self.waitReady(item, back, p, started: Date())
        }
    }
    private func waitReady(_ item: AVPlayerItem, _ i: Int, _ p: SkyscapesPiece, started: Date) {
        guard running, players[i].currentItem === item else { loading = false; return }
        if item.status == .readyToPlay {
            Task { @MainActor in
                let size = (try? await item.asset.loadTracks(withMediaType: .video).first?.load(.naturalSize, .preferredTransform)).map { s, t in
                    let r = CGRect(origin: .zero, size: s).applying(t); return CGSize(width: abs(r.width), height: abs(r.height)) }
                self.shape[i] = size
                self.dissolve(to: i, p)
            }
            return
        }
        if item.status == .failed || Date().timeIntervalSince(started) > 15 {
            players[i].replaceCurrentItem(with: nil)
            failures += 1
            djLog("video: skyscapes: %@ didn't load (%@)", p.url, item.error?.localizedDescription ?? "timed out")
            loading = false
            if failures >= 3 && !saidOffline {
                saidOffline = true
                failed?("The Skyscapes layer streams its videos from skyscap.es and couldn't load any: is the Mac online?")
            }
            if failures < 6 { DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in self?.next() } }   // (another piece)
            else { DispatchQueue.main.asyncAfter(deadline: .now() + 60) { [weak self] in self?.failures = 3; self?.next() } }   // (try again in a minute)
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { [weak self] in self?.waitReady(item, i, p, started: started) }
    }
    private func dissolve(to i: Int, _ p: SkyscapesPiece) {
        guard running else { loading = false; return }
        failures = 0; saidOffline = false
        let old = front
        front = i; current = p
        place()
        players[i].seek(to: .zero); players[i].play()
        let secs = max(0, spec.fade ?? 5)
        CATransaction.begin()
        CATransaction.setAnimationDuration(secs)
        CATransaction.setAnimationTimingFunction(CAMediaTimingFunction(name: .easeInEaseOut))
        CATransaction.setCompletionBlock { [weak self] in
            guard let self, self.front == i else { return }
            self.players[old].pause(); self.players[old].replaceCurrentItem(with: nil)
        }
        shows[i].opacity = 1; shows[old].opacity = 0
        CATransaction.commit()
        loading = false
        djLog("video: skyscapes: %@ %@, %@", p.city, p.year, (p.url as NSString).lastPathComponent)
    }

    /// Each player's frame: the stage, or (rotated) its sides swapped and turned 90°, when the video's shape is the
    /// other way round from the screen's, so a 9:16 piece fills a 16:9 screen without bars.
    func place() {
        CATransaction.begin(); CATransaction.setDisableActions(true)
        let b = view.bounds; host.frame = b
        for (i, s) in shows.enumerated() {
            let v = shape[i]
            let turn = (spec.rotate ?? true) && v != nil && b.width > 0 && (v!.height > v!.width) != (b.height > b.width) && abs(v!.width - v!.height) > 1
            s.setAffineTransform(.identity)
            s.bounds = CGRect(x: 0, y: 0, width: turn ? b.height : b.width, height: turn ? b.width : b.height)
            s.position = CGPoint(x: b.midX, y: b.midY)
            if turn { s.setAffineTransform(CGAffineTransform(rotationAngle: -.pi / 2)) }   // (clockwise on screen, as the clock)
        }
        CATransaction.commit()
    }
}
