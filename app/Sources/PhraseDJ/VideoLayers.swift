// VIDEO layers: what the video output shows, bottom to top, each on or off with its own opacity. The output window's
// content is a stack of views, one per layer, in the list's order:
//   clips     the video playlist (the two crossfading players; Video.swift)
//   color     a solid colour, or a gradient between two (an angle)
//   screen    Phrase DJ's own window, live (ScreenCaptureKit: needs the Screen Recording permission)
//   waves     the playing decks' waveforms and playheads only, scrolling, on a transparent background (the page
//             /videowave in a see-through web view; the app sends it the decks' positions); `scale`: how much of the
//             height they fill
//   camera    the Mac's camera: full screen or picture-in-picture (a corner, a size); `cutout`: the person only, on a
//             transparent background (Vision's person segmentation, about 15 times a second, on a low-priority queue
//             so the audio never waits)
// The list is kept in UserDefaults ("videoLayers"); the page edits it whole (video.layers). A Twitch broadcast of the
// VIDEO picture captures the output window, so it streams every layer as shown.
import AppKit
import AVFoundation
import CoreImage
import DeckEngine
import os
import ScreenCaptureKit
import Vision
import WebKit

struct VideoLayerSpec: Codable, Equatable {
    var id: String
    var type: String
    var on = true
    var opacity = 1.0
    var color: String?        // color: "#rrggbb"; gradient: the first
    var color2: String?       // a gradient's second colour (none: a solid colour)
    var angle: Double?        // a gradient's direction, degrees (0: left → right)
    var scale: Double?        // waves: share of the height (0.2 … 1)
    var mode: String?         // camera: "pip" | "full"
    var corner: String?       // camera pip: "br" | "bl" | "tr" | "tl"
    var size: Double?         // camera pip: share of the width
    var cutout: Bool?         // camera: the person only (background removed)
    var random: Bool?         // waves: a new colour of the twelve now and then (else `color`; none: the sections' colours)
    var every: Int?           // waves, color, random: every 1 beat, every 4 / 8 / 16 / 32 beats on the bar's 1, -1: every phrase, -2: every song
    var align: String?        // info: "left" | "center" | "right"
    var vertical: Bool?       // waves: side by side, deck 1 left and deck 2 right, scrolling up the screen
    var stems: Bool?          // waves, model3d: each deck's four stems in place of its one waveform
    var opposite: Bool?       // circle: deck 1's ring and deck 2's turn in opposite directions
    var autoInfo: Bool?       // waves: AUTO-MODE's / MASHUP's transition notes on the waveforms (their pages keep them in localStorage)
    var models: [String]?     // model3d: one model (both decks on it) or two (deck 1's, deck 2's): shape:… / library:… / custom:…
    var surface: String?      // model3d: "clear" | "white" | "black" | "color" (with color2: its colour)
    var turn: Double?         // model3d: how fast the models turn
    var grid: Bool?           // model3d: the models' mesh drawn over them in thin lines
    var gridOpacity: Double?  // model3d: those lines' opacity (default 0.3)
    var beatGrid: Bool?       // model3d: a line on every beat under the waveform (the bar's 1 bolder)
    var beatGridOpacity: Double?   // model3d: its opacity (default 1)
    var secs: Int?            // waves, model3d: the scrolling waveform's length (waves 3 / 6 / 8 / 12 / 24 s, default 8; model3d 3 / 6 / 12 / 24, default 12)
    var surface2: String?     // model3d, surface "gradient": its bottom colour (color2 its top)
    var surfaceOpacity: Double?   // model3d: the surface's opacity (the waveform stays solid)
    var pulse: Bool?          // model3d: they swell on each beat
    var randomModel: Bool?    // model3d: a new shape every `modelEvery` beats (-1 phrase, -2 song)
    var modelEvery: Int?
    var change: String?       // skyscapes: a new video on "phrase" | "song" | "timer" (default phrase)
    var minutes: Double?      // skyscapes, timer: every so many minutes (default 2)
    var fade: Double?         // skyscapes: the cross-dissolve, seconds (default 5)
    var rotate: Bool?         // skyscapes: portrait videos turned 90° to fill a landscape screen (default on)

    static let defaults = [VideoLayerSpec(id: "clips", type: "clips")]
    var dict: [String: Any] { (try? JSONSerialization.jsonObject(with: JSONEncoder().encode(self))) as? [String: Any] ?? [:] }
}

/// One layer's view in the stack.
@MainActor
protocol VideoLayerView: AnyObject {
    var view: NSView { get }
    func update(_ s: VideoLayerSpec)
    func start()
    func stop()
}

private func color(_ hex: String?, _ fallback: NSColor = .black) -> CGColor {
    guard let h = hex?.trimmingCharacters(in: CharacterSet(charactersIn: "#")), h.count == 6, let v = UInt32(h, radix: 16) else { return fallback.cgColor }
    return NSColor(srgbRed: CGFloat((v >> 16) & 255) / 255, green: CGFloat((v >> 8) & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1).cgColor
}

/// A view whose layer is set by us (layer-hosting), filling its parent.
class LayerHostView: NSView {
    init(_ layer: CALayer) {
        super.init(frame: .zero)
        self.layer = layer; wantsLayer = true
        autoresizingMask = [.width, .height]
    }
    required init?(coder: NSCoder) { nil }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }
}

// MARK: colour / gradient

final class ColorLayer: VideoLayerView {
    private let grad = CAGradientLayer()
    lazy var view: NSView = LayerHostView(grad)
    private var spec: VideoLayerSpec?, dealt: (String, String?)?, lastKey: Int?
    static let twelve = ["#2531F5", "#EF8732", "#75FB4C", "#964B00", "#737F8F", "#FFFFFF", "#E93423", "#000000", "#FFFF55", "#8218F6", "#ED72B1", "#75FBFE"]
    /// how often each is dealt: brown 6×, violet 3× less often than the others, as everywhere in the app (weights
    /// tuned by simulation for this dealer: never the same colour twice in a row)
    static let weights: [String: Double] = ["#964B00": 0.15, "#8218F6": 0.30]
    static func draw(_ from: [String]) -> String {
        let w = from.map { weights[$0] ?? 1 }
        var r = Double.random(in: 0..<w.reduce(0, +))
        for (c, x) in zip(from, w) { r -= x; if r < 0 { return c } }
        return from[from.count - 1]
    }
    /// Random colours: the playing deck's beat now; a new colour (a gradient: two) every `every` beats, past 1 on a
    /// bar's 1 (counted from the song's first downbeat)
    func tick(beat: Double, downbeat: Int, phrase: Int, song: Int) {
        guard let s = spec, s.random == true else { return }
        let e = s.every ?? 1, n = max(1, e)
        let key = e == -1 ? phrase : e == -2 ? song : n == 1 ? Int(beat.rounded(.down)) : Int(((beat - Double(downbeat)) / Double(n)).rounded(.down))
        guard key != lastKey else { return }
        lastKey = key
        let a = Self.draw(Self.twelve.filter { $0 != dealt?.0 })
        dealt = (a, s.color2 != nil ? Self.draw(Self.twelve.filter { $0 != a && $0 != dealt?.1 }) : nil)
        update(s)
    }
    func update(_ s: VideoLayerSpec) {
        spec = s
        if s.random != true { dealt = nil; lastKey = nil }
        CATransaction.begin(); CATransaction.setDisableActions(true)
        let a = color(dealt?.0 ?? s.color), b = s.color2 != nil ? color(dealt?.1 ?? s.color2) : a
        grad.colors = [a, b]
        let r = (s.angle ?? 0) * .pi / 180, dx = cos(r) / 2, dy = sin(r) / 2
        grad.startPoint = CGPoint(x: 0.5 - dx, y: 0.5 - dy); grad.endPoint = CGPoint(x: 0.5 + dx, y: 0.5 + dy)
        view.alphaValue = CGFloat(s.on ? s.opacity : 0)
        CATransaction.commit()
    }
    func start() {}
    func stop() {}
}

// MARK: the clips (the players live in VideoOutput; this places their view in the stack)

final class ClipsLayer: VideoLayerView {
    let view: NSView
    init(_ v: NSView) { view = v }
    func update(_ s: VideoLayerSpec) { view.alphaValue = CGFloat(s.on ? s.opacity : 0) }
    func start() {}
    func stop() {}
}

// MARK: Phrase DJ's window, live

final class ScreenLayer: NSObject, VideoLayerView, SCStreamDelegate {
    private let display = AVSampleBufferDisplayLayer()
    private lazy var frames = ScreenFrames(display.sampleBufferRenderer)
    lazy var view: NSView = LayerHostView(display)
    weak var appWindow: NSWindow?
    private var stream: SCStream?
    private let q = DispatchQueue(label: "video.screen", qos: .userInitiated)
    var failed: ((String) -> Void)?
    override init() { super.init(); display.videoGravity = .resizeAspect; display.backgroundColor = NSColor.clear.cgColor }
    func update(_ s: VideoLayerSpec) {
        view.alphaValue = CGFloat(s.on ? s.opacity : 0)
        if s.on && stream == nil { start() } else if !s.on && stream != nil { stop() }
    }
    func start() {
        guard stream == nil, let w = appWindow else { return }
        Task { @MainActor in
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
                guard let win = content.windows.first(where: { $0.windowID == CGWindowID(w.windowNumber) }) else { throw NSError(domain: "video", code: 1, userInfo: [NSLocalizedDescriptionKey: "Phrase DJ's window wasn't found"]) }
                let cfg = SCStreamConfiguration()
                let scale = w.backingScaleFactor
                cfg.width = Int(w.frame.width * scale); cfg.height = Int(w.frame.height * scale)
                cfg.minimumFrameInterval = CMTime(value: 1, timescale: 30); cfg.queueDepth = 4; cfg.showsCursor = true
                let st = SCStream(filter: SCContentFilter(desktopIndependentWindow: win), configuration: cfg, delegate: self)
                try st.addStreamOutput(frames, type: .screen, sampleHandlerQueue: q)
                try await st.startCapture()
                self.stream = st
            } catch { djLog("video: screen layer: %@", "\(error)"); self.failed?("The screen layer needs the Screen Recording permission (System Settings ▸ Privacy & Security): \(error.localizedDescription)") }
        }
    }
    func stop() { let st = stream; stream = nil; Task { try? await st?.stopCapture() }; display.sampleBufferRenderer.flush() }
    nonisolated func stream(_ stream: SCStream, didStopWithError error: Error) {
        let id = ObjectIdentifier(stream)
        DispatchQueue.main.async {
            if let current = self.stream, ObjectIdentifier(current) == id { self.stream = nil }
        }
    }
}

/// ScreenCaptureKit delivers frames on video.screen. Only the renderer, not its view, is needed there.
private final class ScreenFrames: NSObject, SCStreamOutput {
    private let renderer: AVSampleBufferVideoRenderer
    init(_ renderer: AVSampleBufferVideoRenderer) { self.renderer = renderer }
    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sb.isValid,
              let att = (CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]])?.first,
              let raw = att[.status] as? Int, SCFrameStatus(rawValue: raw) == .complete else { return }
        renderer.enqueue(sb)
    }
}

// MARK: the waveforms

/// A see-through page fed the decks heard (30 times a second): the waveforms ("waves"), the songs' titles and artists
/// ("info"), or their records turning ("spin"): /videowave?kind=…
final class WavesLayer: VideoLayerView {
    let web: WKWebView
    let kind: String
    var view: NSView { web }
    private var page = ""
    var lanes: Double?          // info: the waveform layer's height (its titles under each deck's lane); nil: none shown
    var columns = false         // info: the waveform layer is vertical (its titles at the foot of each deck's column)
    var foot: Double?           // waves: the track info layer's scale (room left under each lane for its titles); nil: none on
    func reload() { page = ""; if let s = last { update(s) } }
    private var last: VideoLayerSpec?
    private var stems = false   // the stem view (waves, circle, 3d): fed live stems' lanes too
    private var liveSent: [String: (progress: Double, at: Date)] = [:]   // (the page's: gone when it loads again)
    init(kind: String = "waves") {
        self.kind = kind
        let cfg = WKWebViewConfiguration()
        web = WKWebView(frame: .zero, configuration: cfg)
        web.setValue(false, forKey: "drawsBackground")   // (see-through: the layers below show)
        web.autoresizingMask = [.width, .height]
    }
    func update(_ s: VideoLayerSpec) {
        view.alphaValue = CGFloat(s.on ? s.opacity : 0)
        last = s
        let sc = max(0.2, min(kind == "spin" ? 1.6 : kind == "3d" ? 2 : 1, s.scale ?? (kind == "3d" ? 1.05 : 0.85)))
        var q = URLComponents(string: "\(server)/videowave")!
        q.queryItems = [URLQueryItem(name: "kind", value: kind), URLQueryItem(name: "scale", value: "\(sc)")] + (s.color.map { [URLQueryItem(name: "color", value: $0)] } ?? [])
            + (s.random == true ? [URLQueryItem(name: "random", value: "1"), URLQueryItem(name: "every", value: "\(s.every ?? 1)")] : [])
            + (kind == "info" ? [URLQueryItem(name: "align", value: s.align ?? "center")] + (columns ? [URLQueryItem(name: "cols", value: "1")] : lanes.map { [URLQueryItem(name: "lanes", value: "\($0)")] } ?? []) : [])
            + (kind == "waves" && s.vertical == true ? [URLQueryItem(name: "vertical", value: "1")] : [])
            + ((kind == "waves" || kind == "circle" || kind == "3d") && s.stems == true ? [URLQueryItem(name: "stems", value: "1")] : [])
            + (kind == "circle" && s.opposite == true ? [URLQueryItem(name: "opp", value: "1")] : [])
            + (kind == "waves" && s.autoInfo == true ? [URLQueryItem(name: "auto", value: "1")] : [])
            + (kind == "waves" ? s.secs.map { [URLQueryItem(name: "secs", value: "\($0)")] } ?? [] : [])
            + (kind == "3d" ? [URLQueryItem(name: "models", value: (s.models ?? ["shape:torusKnot", "shape:torusKnot"]).joined(separator: ",")),
                               URLQueryItem(name: "surface", value: s.surface ?? "gradient"), URLQueryItem(name: "salpha", value: "\(s.surfaceOpacity ?? 0.05)"), URLQueryItem(name: "turn", value: "\(s.turn ?? 1)"),
                               URLQueryItem(name: "secs", value: "\(s.secs ?? 12)")]
                + (s.surface == nil || s.surface == "color" || s.surface == "gradient" ? [URLQueryItem(name: "scolor", value: s.color2 ?? (s.surface == "color" ? "#202020" : "#d6d6d6"))] : [])
                + (s.surface == nil || s.surface == "gradient" ? [URLQueryItem(name: "scolor2", value: s.surface2 ?? "#ffffff")] : [])
                + (s.pulse == true ? [URLQueryItem(name: "pulse", value: "1")] : [])
                + (s.grid == true ? [URLQueryItem(name: "grid", value: "1"), URLQueryItem(name: "gridop", value: "\(s.gridOpacity ?? 0.3)")] : [])
                + (s.beatGrid == true ? [URLQueryItem(name: "beats", value: "1"), URLQueryItem(name: "beatsop", value: "\(s.beatGridOpacity ?? 1)")] : [])
                + (s.randomModel == true ? [URLQueryItem(name: "rmodel", value: "1"), URLQueryItem(name: "mevery", value: "\(s.modelEvery ?? 16)")] : []) : [])
            + (kind == "waves" ? foot.map { [URLQueryItem(name: "foot", value: "\($0)")] } ?? [] : [])
        stems = (kind == "waves" || kind == "circle" || kind == "3d") && s.stems == true
        if let u = q.url, u.absoluteString != page { page = u.absoluteString; liveSent = [:]; web.load(URLRequest(url: u)) }
    }
    func start() {}
    func stop() {}
    /// The decks now (the app's tick), as JSON: [{uuid, t, rate, playing, level}]
    func feed(_ json: String) {
        guard view.alphaValue > 0 else { return }
        web.evaluateJavaScript("window.__waves && window.__waves(\(json))")
    }
    /// A song without saved stems, separated as it plays: its stem lanes for the stem view, all of them every 2 s while
    /// they come in (the page may have just loaded), and once more when they're all there.
    func feedLive(_ uuid: String, _ live: LiveStems) {
        guard stems, view.alphaValue > 0 else { return }
        let progress = live.state == "done" ? 2 : live.done   // ("done" comes after the last piece's lanes are measured)
        if let s = liveSent[uuid], s.progress == progress || -s.at.timeIntervalSinceNow < 2 { return }
        liveSent[uuid] = (progress, Date())
        let (rate, env) = live.envelopes()
        let p: [String: Any] = ["uuid": uuid, "rate": rate, "ranges": live.readyRanges(), "stems": env.mapValues { Data($0.0).base64EncodedString() }]
        guard let json = jsonText(p) else { return }
        // (the page still loading: sent again next time)
        web.evaluateJavaScript("window.__liveStems ? (window.__liveStems(\(json)), 1) : 0") { [weak self] r, _ in
            if (r as? NSNumber)?.intValue != 1 { self?.liveSent[uuid] = nil }
        }
    }
}

// MARK: the camera

final class CameraLayer: VideoLayerView {
    private let host = CALayer(), shot = CALayer()
    private var preview: AVCaptureVideoPreviewLayer?
    lazy var view: NSView = { let v = CameraView(self); v.layer = host; v.wantsLayer = true; v.autoresizingMask = [.width, .height]; return v }()
    private var session: OSAllocatedUnfairLock<AVCaptureSession>?
    private var frames: CameraFrames?
    private var starting: Task<Void, Never>?
    private let q = DispatchQueue(label: "video.camera", qos: .utility)
    private var spec = VideoLayerSpec(id: "camera", type: "camera")
    var failed: ((String) -> Void)?
    final class CameraView: NSView {
        weak var owner: CameraLayer?
        init(_ o: CameraLayer) { owner = o; super.init(frame: .zero) }
        required init?(coder: NSCoder) { nil }
        override func layout() { super.layout(); owner?.place() }
        override func hitTest(_ point: NSPoint) -> NSView? { nil }
    }
    init() {
        shot.contentsGravity = .resizeAspectFill; shot.masksToBounds = true
        host.addSublayer(shot)
    }
    func update(_ s: VideoLayerSpec) {
        let cutChanged = (s.cutout ?? false) != (spec.cutout ?? false)
        spec = s
        view.alphaValue = CGFloat(s.on ? s.opacity : 0)
        if !s.on { stop() }
        else {
            if cutChanged, session != nil { stop() }
            start()
        }
        place()
    }
    /// Full screen, or a corner (pip) at its size share of the width, 16:9.
    func place() {
        CATransaction.begin(); CATransaction.setDisableActions(true)
        let b = view.bounds
        var f = b
        if spec.mode != "full" {
            let w = b.width * max(0.1, min(0.6, spec.size ?? 0.28)), h = w * 9 / 16, m = b.width * 0.025
            let c = spec.corner ?? "br"
            f = CGRect(x: c.hasSuffix("l") ? m : b.width - w - m, y: c.hasPrefix("t") ? b.height - h - m : m, width: w, height: h)
        }
        preview?.frame = f; shot.frame = f
        CATransaction.commit()
    }
    func start() {
        guard session == nil, starting == nil else { return }
        starting = Task { [weak self] in
            let ok = await AVCaptureDevice.requestAccess(for: .video)
            guard let self, !Task.isCancelled else { return }
            starting = nil
            guard ok else { failed?("The camera layer needs camera access (System Settings ▸ Privacy & Security ▸ Camera)"); return }
            guard let dev = AVCaptureDevice.default(for: .video), let input = try? AVCaptureDeviceInput(device: dev) else { failed?("No camera found"); return }
            let s = AVCaptureSession(); s.sessionPreset = .high
            guard s.canAddInput(input) else { return }
            s.addInput(input)
            if spec.cutout == true {
                let out = AVCaptureVideoDataOutput()
                out.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
                out.alwaysDiscardsLateVideoFrames = true
                frames = CameraFrames { [weak self] image in
                    guard let self, self.frames != nil else { return }
                    CATransaction.begin(); CATransaction.setDisableActions(true); self.shot.contents = image; CATransaction.commit()
                }
                out.setSampleBufferDelegate(frames, queue: q)
                if s.canAddOutput(out) { s.addOutput(out) }
            } else {
                let p = AVCaptureVideoPreviewLayer(session: s); p.videoGravity = .resizeAspectFill
                host.addSublayer(p); preview = p
            }
            // After setup, only the camera queue drives the session, in start/stop order.
            let capture = OSAllocatedUnfairLock(uncheckedState: s)
            session = capture
            place()
            q.async { capture.withLock { $0.startRunning() } }
        }
    }
    func stop() {
        starting?.cancel(); starting = nil
        if let session { q.async { session.withLock { $0.stopRunning() } } }
        session = nil; frames = nil
        preview?.removeFromSuperlayer(); preview = nil; shot.contents = nil
    }
}

/// Vision's request and mask timing belong to the camera callback queue, not the view.
private final class CameraFrames: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let show: @MainActor @Sendable (CGImage) -> Void
    private let ci = CIContext(options: [.useSoftwareRenderer: false])
    private var lastMask = Date.distantPast
    init(show: @escaping @MainActor @Sendable (CGImage) -> Void) { self.show = show }
    // the person only: Vision's mask over the frame, about 15 times a second
    private lazy var request: VNGeneratePersonSegmentationRequest = {
        let r = VNGeneratePersonSegmentationRequest(); r.qualityLevel = .balanced; r.outputPixelFormat = kCVPixelFormatType_OneComponent8; return r
    }()
    func captureOutput(_ output: AVCaptureOutput, didOutput sb: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard Date().timeIntervalSince(lastMask) > 1.0 / 15, let px = CMSampleBufferGetImageBuffer(sb) else { return }
        lastMask = Date()
        let h = VNImageRequestHandler(cvPixelBuffer: px, options: [:])
        guard (try? h.perform([request])) != nil, let mask = request.results?.first?.pixelBuffer else { return }
        let frame = CIImage(cvPixelBuffer: px)
        var m = CIImage(cvPixelBuffer: mask)
        m = m.transformed(by: CGAffineTransform(scaleX: frame.extent.width / m.extent.width, y: frame.extent.height / m.extent.height))
        let out = frame.applyingFilter("CIBlendWithMask", parameters: [kCIInputBackgroundImageKey: CIImage.empty(), kCIInputMaskImageKey: m])
        guard let cg = ci.createCGImage(out, from: frame.extent) else { return }
        DispatchQueue.main.async { [show] in show(cg) }
    }
}

// MARK: the stack

@MainActor
final class VideoLayerStack {
    private let ud = UserDefaults.standard
    private(set) var specs: [VideoLayerSpec]
    private var views: [String: VideoLayerView] = [:]
    private let stage: NSView, clips: NSView
    weak var appWindow: NSWindow?
    var failed: ((String) -> Void)?
    private(set) var running = false
    /// Every layer fed the decks (waveforms, track info, spinners) that's on
    var feeds: [WavesLayer] { specs.filter { ["waves", "circle", "info", "spinners", "model3d"].contains($0.type) && $0.on }.compactMap { views[$0.id] as? WavesLayer } }

    init(stage: NSView, clips: NSView) {
        self.stage = stage; self.clips = clips
        specs = (ud.data(forKey: "videoLayers").flatMap { try? JSONDecoder().decode([VideoLayerSpec].self, from: $0) }) ?? VideoLayerSpec.defaults
        if !specs.contains(where: { $0.type == "clips" }) { specs.insert(VideoLayerSpec(id: "clips", type: "clips"), at: 0) }
    }

    func set(_ new: [VideoLayerSpec]) {
        var s = new
        if !s.contains(where: { $0.type == "clips" }) { s.insert(VideoLayerSpec(id: "clips", type: "clips", on: false), at: 0) }   // (the clips are always in the list)
        specs = s
        if let d = try? JSONEncoder().encode(specs) { ud.set(d, forKey: "videoLayers") }
        if running { apply() }
    }

    private func make(_ s: VideoLayerSpec) -> VideoLayerView? {
        switch s.type {
        case "clips": return ClipsLayer(clips)
        case "color": return ColorLayer()
        case "screen": let l = ScreenLayer(); l.appWindow = appWindow; l.failed = { [weak self] m in self?.failed?(m) }; return l
        case "waves": return WavesLayer()
        case "circle": return WavesLayer(kind: "circle")
        case "info": return WavesLayer(kind: "info")
        case "spinners": return WavesLayer(kind: "spin")
        case "model3d": return WavesLayer(kind: "3d")
        case "camera": let l = CameraLayer(); l.failed = { [weak self] m in self?.failed?(m) }; return l
        case "skyscapes": let l = SkyscapesLayer(); l.failed = { [weak self] m in self?.failed?(m) }; return l
        default: return nil
        }
    }

    /// The views, made or updated, in the list's order (bottom first); layers removed from the list go.
    func apply() {
        let wasRunning = running
        running = true
        let wavesVertical = specs.first { $0.type == "waves" && $0.on }?.vertical == true
        let infoScale = specs.first { $0.type == "info" && $0.on }.map { $0.scale ?? 0.85 }
        let wavesScale = specs.first { $0.type == "waves" && $0.on }?.scale ?? (specs.contains { $0.type == "waves" && $0.on } ? 0.85 : nil)
        let ids = Set(specs.map(\.id))
        for (id, v) in views where !ids.contains(id) { v.stop(); v.view.removeFromSuperview(); views[id] = nil }
        var below: NSView? = nil
        for s in specs {
            guard let v = views[s.id] ?? make(s) else { continue }
            views[s.id] = v
            if v.view.superview !== stage { v.view.frame = stage.bounds }
            stage.addSubview(v.view, positioned: below == nil ? .below : .above, relativeTo: below)   // (the first at the bottom)
            if let w = v as? WavesLayer, w.kind == "info" { w.lanes = wavesScale; w.columns = wavesVertical }
            if let w = v as? WavesLayer, w.kind == "waves" { w.foot = infoScale }   // (and the lanes make room for them)   // (titles under the waveforms' lanes)
            v.update(s)
            below = v.view
        }
        if !wasRunning { views.values.compactMap { $0 as? WavesLayer }.forEach { $0.reload() } }   // (the output starting: their pages as they are now)
    }
    /// The colour / gradient layers with random colours on
    var randomColors: [ColorLayer] { specs.filter { $0.type == "color" && $0.on && $0.random == true }.compactMap { views[$0.id] as? ColorLayer } }

    /// The Skyscapes layers that are on (VIDEO's tick changes their video on the phrase, song or timer)
    var skyscapes: [SkyscapesLayer] { specs.filter { $0.type == "skyscapes" && $0.on }.compactMap { views[$0.id] as? SkyscapesLayer } }

    /// The output went off: cameras and captures stop (the views stay, ready for next time).
    func halt() { running = false; views.values.forEach { $0.stop() } }
}
