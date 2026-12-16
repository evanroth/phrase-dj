// seencheck: djay's waveform read off saved captures of djay's window (DjayReader), one line of JSON a file: the
// playhead, the lines over the song ([x, bar]), the song's start and end in view. Learn grids from djay reads the same
// way (DjayLearn.swift); NOTES/djay6-grid-kit has the Python reader it was ported from, to compare.
//   $(swift build --show-bin-path)/seencheck shot.png...
import DjayReader
import Foundation
import ImageIO

for path in CommandLine.arguments.dropFirst() {
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil), let px = DjayPixels(img) else {
        print(#"{"file": "\#(path)", "error": "can't read the image"}"#); continue
    }
    let t0 = Date()
    do {
        let s = try DjayReader.read(px)
        let d: [String: Any] = ["file": path, "playhead": s.playhead, "width": s.width, "band": [s.band.0, s.band.1],
                                "free": [s.free.0, s.free.1], "dimmed": s.dimmed, "songStart": s.songStart ?? NSNull(),
                                "songEnd": s.songEnd ?? NSNull(), "lines": s.songLines, "ms": Date().timeIntervalSince(t0) * 1000,
                                "sections": s.sections.map { $0.json.merging(["rows": [$0.rows.0, $0.rows.1]]) { a, _ in a } } ?? NSNull()]
        print(String(data: try JSONSerialization.data(withJSONObject: d), encoding: .utf8)!)
    } catch {
        print(String(data: try! JSONSerialization.data(withJSONObject: ["file": path, "error": "\(error)"]), encoding: .utf8)!)
    }
}
