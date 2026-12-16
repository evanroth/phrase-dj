// Reads djay Pro's deck waveform off a capture of djay's window: the playhead, every beat and bar line, and where the
// song starts or ends in view. Settings ▸ Library ▸ Learn grids from djay (DjayLearn.swift) sends these readings to the
// server (djay_seen.py), which works the grid out. seencheck runs it on saved captures.
//
// What djay draws (djay Pro 6, at 2x): the detail waveform runs the window's width, with the playhead a white line 2 px
// wide at its centre, the full height of the band, longer than anything else white (waveform peaks stop short of the
// band's lower edge). Below the waveform, only the lines and the background: beat lines grey and bar lines yellow, or
// (a grid with markers) dark and bright blue; either way a bar line is far brighter (its strongest channel 178 or
// more, a beat line's about 100). The song's background is black; before and after it, dark grey. A dialog over djay
// dims the whole window evenly.
import CoreGraphics
import Foundation

public enum DjayReaderError: Error, CustomStringConvertible {
    case noWaveform(String)
    public var description: String { if case .noWaveform(let s) = self { return s }; return "" }
}

public struct DjayLine: Sendable {
    public var x: Double, bar: Bool, bright: Double, inSong: Bool
}

/// djay 6's section bar (under the overview waveform): the whole song, one block a section (the server names them)
public struct DjaySectionBar: Sendable {
    public var rows: (Int, Int), span: (Int, Int), segments: [(x0: Int, x1: Int, rgb: (Int, Int, Int))]
    /// As the server takes it, but for the labels (DjayLearn reads those): {span, segments: [[x0, x1, [r, g, b]]]}
    public var json: [String: Any] { ["span": [span.0, span.1], "segments": segments.map { [$0.x0, $0.x1, [$0.rgb.0, $0.rgb.1, $0.rgb.2]] }] }
}

public struct DjayShot: Sendable {
    public var playhead: Double, width: Int, band: (Int, Int), free: (Int, Int), dimmed: Bool
    public var lines: [DjayLine], songStart: Double?, songEnd: Double?
    public var sections: DjaySectionBar?
    /// The lines over the song, as the server takes them: [[x, bar]]
    public var songLines: [[Any]] { lines.filter(\.inSong).map { [$0.x, $0.bar] } }
}

/// An image's pixels, RGB, 8 bits each, row by row (no conversion of colour: as djay drew them on this screen)
public struct DjayPixels: Sendable {
    public let width: Int, height: Int
    public var rgb: [UInt8]

    public init?(_ img: CGImage) {
        if let raw = Self.raw(img) { width = img.width; height = img.height; rgb = raw; return }
        let w = img.width, h = img.height
        let cs = img.colorSpace?.model == .rgb ? img.colorSpace! : CGColorSpaceCreateDeviceRGB()
        var rgba = [UInt8](repeating: 0, count: w * h * 4)
        let ok = rgba.withUnsafeMutableBytes { buf -> Bool in
            guard let ctx = CGContext(data: buf.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                      space: cs, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return false }
            ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
            return true
        }
        guard ok else { return nil }
        var out = [UInt8](repeating: 0, count: w * h * 3)
        for i in 0..<(w * h) { out[3 * i] = rgba[4 * i]; out[3 * i + 1] = rgba[4 * i + 1]; out[3 * i + 2] = rgba[4 * i + 2] }
        width = w; height = h; rgb = out
    }

    /// The image's own 8-bit values, unconverted (djay's colours as it drew them: section names go by colour). nil: a
    /// layout other than 8-bit RGB(A)/BGRA, drawn instead
    static func raw(_ img: CGImage) -> [UInt8]? {
        guard img.bitsPerComponent == 8, img.bitsPerPixel == 32 || img.bitsPerPixel == 24, img.colorSpace?.model == .rgb,
              let data = img.dataProvider?.data, let base = CFDataGetBytePtr(data) else { return nil }
        let w = img.width, h = img.height, bpr = img.bytesPerRow, step = img.bitsPerPixel / 8
        let alpha = img.alphaInfo, little = img.bitmapInfo.contains(.byteOrder32Little)
        let alphaFirst = [.first, .premultipliedFirst, .noneSkipFirst].contains(alpha)
        guard CFDataGetLength(data) >= bpr * h, step == 4 || alpha == .none else { return nil }
        // where R, G and B are in each pixel's bytes
        let (r, g, b): (Int, Int, Int) = step == 3 ? (0, 1, 2) : little ? (alphaFirst ? (2, 1, 0) : (3, 2, 1)) : (alphaFirst ? (1, 2, 3) : (0, 1, 2))
        var out = [UInt8](repeating: 0, count: w * h * 3)
        for y in 0..<h {
            let row = base + y * bpr
            for x in 0..<w {
                let p = row + x * step, i = 3 * (y * w + x)
                out[i] = p[r]; out[i + 1] = p[g]; out[i + 2] = p[b]
            }
        }
        return out
    }

    @inline(__always) func at(_ x: Int, _ y: Int) -> (Int, Int, Int) {
        let i = 3 * (y * width + x)
        return (Int(rgb[i]), Int(rgb[i + 1]), Int(rgb[i + 2]))
    }
    @inline(__always) func maxc(_ x: Int, _ y: Int) -> Int { let (r, g, b) = at(x, y); return max(r, g, b) }

    /// Undo a dialog's dimming over djay: out = 0.386 * in + 13.8
    func undimmed() -> DjayPixels {
        var p = self
        for i in 0..<p.rgb.count { p.rgb[i] = UInt8(max(0, min(255, ((Double(rgb[i]) - 13.8) / 0.386).rounded()))) }
        return p
    }
}

public enum DjayReader {
    /// The detail waveform: (top, bottom, the playhead's x)
    static func findBand(_ p: DjayPixels) throws -> (Int, Int, Double) {
        var run = [Int](repeating: 0, count: p.width), top = [Int](repeating: 0, count: p.width)
        for x in 0..<p.width {
            var start = -1
            for y in 0...p.height {
                let white: Bool
                if y < p.height { let (r, g, b) = p.at(x, y); white = min(r, g, b) > 190 } else { white = false }
                if white { if start < 0 { start = y } } else if start >= 0 {
                    if y - start > run[x] { run[x] = y - start; top[x] = start }
                    start = -1
                }
            }
        }
        let x = run.indices.max { run[$0] < run[$1] || (run[$0] == run[$1] && $0 > $1) }!   // (the first of the longest)
        let pair = [x - 1, x + 1].filter { $0 >= 0 && $0 < p.width && abs(run[$0] - run[x]) <= 2 && abs(top[$0] - top[x]) <= 2 }
        guard run[x] >= 60, pair.count == 1 else { throw DjayReaderError.noWaveform("no playhead line (longest white run \(run[x]) px at x=\(x))") }
        let c0 = min(x, pair[0]), c1 = max(x, pair[0])
        let around = Array(run[max(c0 - 40, 0)..<max(c0 - 1, 0)]) + Array(run[min(c1 + 2, p.width)..<min(c1 + 41, p.width)])
        if let m = around.max(), Double(m) > 0.8 * Double(run[x]) { throw DjayReaderError.noWaveform("the longest white line at x=\(x) isn't alone") }
        return (top[x], top[x] + run[x], Double(c0) + 0.5)
    }

    /// The rows at the band's bottom the waveform doesn't reach (lines and background only): up to 24, top to bottom
    static func freeRows(_ p: DjayPixels, _ top: Int, _ bottom: Int) throws -> [Int] {
        let h = bottom - top, last = top + h - 2
        let upright = (0..<p.width).map { p.maxc($0, last) > 45 }   // (columns lit on the last row: lines run down to it)
        var rows: [Int] = []
        var y = h - 2
        while Double(y) > Double(h) * 0.5 {
            var lit = 0
            for x in 0..<p.width where !upright[x] && p.maxc(x, top + y) > 45 { lit += 1 }
            if Double(lit) / Double(p.width) >= 0.003 { break }
            rows.append(top + y); y -= 1
        }
        guard rows.count >= 6 else { throw DjayReaderError.noWaveform("no clear rows below the waveform (\(rows.count))") }
        return Array(rows.prefix(24)).sorted()
    }

    public static func read(_ image: DjayPixels) throws -> DjayShot {
        var p = image, dimmed = false
        let (top, bottom, play): (Int, Int, Double)
        do { (top, bottom, play) = try findBand(p) } catch {
            p = image.undimmed(); dimmed = true
            (top, bottom, play) = try findBand(p)
        }
        let rows = try freeRows(p, top, bottom)
        let W = p.width, n = rows.count
        var med = [Double](repeating: 0, count: W), score = [Double](repeating: 0, count: W)
        for x in 0..<W {
            let col = rows.map { Double(p.maxc(x, $0)) }
            let s = col.sorted(), m = n % 2 == 1 ? s[n / 2] : (s[n / 2 - 1] + s[n / 2]) / 2
            med[x] = m
            score[x] = Double(col.filter { $0 > 45 && abs($0 - m) < 20 }.count) / Double(n)
        }
        // lines: columns lit evenly down the free rows, in groups no wider than 4 px
        var lines: [DjayLine] = []
        var x = 0
        while x < W {
            guard score[x] > 0.8 && med[x] > 45 else { x += 1; continue }
            var e = x
            while e + 1 < W && score[e + 1] > 0.8 && med[e + 1] > 45 { e += 1 }
            if e - x + 1 <= 4 {
                let w = Array(max(x - 2, 0)..<min(e + 3, W))
                let lum = w.map { c in rows.reduce(0.0) { acc, y in let (r, g, b) = p.at(c, y); return acc + Double(r + g + b) / 3 } / Double(n) }
                let lo = lum.min() ?? 0
                let wt = lum.map { max(0, $0 - lo) }, sum = wt.reduce(0, +)
                if sum > 0 {
                    let cx = zip(w, wt).reduce(0.0) { $0 + Double($1.0) * $1.1 } / sum
                    let bright = (x...e).map { med[$0] }.max() ?? 0
                    if abs(cx - play) > 3 { lines.append(DjayLine(x: cx, bar: bright > 150, bright: bright, inSong: true)) }
                }
            }
            x = e + 1
        }
        // the song: the longest stretch of black background (a line over it doesn't break it)
        var song = (0..<W).map { med[$0] < 8 }
        var i = 0
        while i < W {
            guard !song[i] else { i += 1; continue }
            var e = i
            while e + 1 < W && !song[e + 1] { e += 1 }
            if e - i + 1 <= 4 && i > 0 && e < W - 1 && song[i - 1] && song[e + 1] { for k in i...e { song[k] = true } }
            i = e + 1
        }
        var best = (0, -1), s = -1
        for k in 0...W {
            let b = k < W && song[k]
            if b && s < 0 { s = k }
            if !b && s >= 0 { if k - s > best.1 - best.0 + 1 { best = (s, k - 1) }; s = -1 }
        }
        let margin = 80   // (buttons drawn over the waveform's ends make false edges)
        let start: Double? = best.1 >= 0 && best.0 > margin ? Double(best.0) - 0.5 : nil
        let end: Double? = best.1 >= 0 && best.1 < W - margin ? Double(best.1) + 0.5 : nil
        for k in lines.indices {
            lines[k].inSong = (start.map { lines[k].x > $0 + 1 } ?? true) && (end.map { lines[k].x < $0 - 1 } ?? true)
        }
        return DjayShot(playhead: play, width: W, band: (top, bottom), free: (rows.first!, rows.last! + 1), dimmed: dimmed,
                        lines: lines, songStart: start, songEnd: end, sections: sectionBar(p, above: top))
    }

    /// djay 6's section bar: the lowest run of 12 rows or more, up to 90 rows above the waveform, filled across most of
    /// the width (not the background, the colour at the window's left edge); split into blocks at the background
    /// colour (a 3 px gap between sections). nil: no bar (djay 5, or sections not shown).
    static func sectionBar(_ p: DjayPixels, above top: Int) -> DjaySectionBar? {
        let W = p.width
        func bg(_ a: (Int, Int, Int), _ b: (Int, Int, Int)) -> Bool { max(abs(a.0 - b.0), abs(a.1 - b.1), abs(a.2 - b.2)) <= 2 }
        var good: [(Int, Bool)] = []
        for y in max(0, top - 90)..<max(0, top - 2) {
            let back = p.at(2, y)
            var fill = 0, flat = 0, n = 0
            for x in stride(from: 0, to: W - 1, by: 3) {
                n += 1
                let c = p.at(x, y)
                if !bg(c, back) { fill += 1; if c == p.at(x + 1, y) { flat += 1 } }
            }
            good.append((y, Double(fill) / Double(max(n, 1)) > 0.85 && Double(flat) / Double(max(fill, 1)) > 0.5))
        }
        var runs: [(Int, Int)] = [], start: Int?
        for (i, (y, g)) in good.enumerated() {
            if g && start == nil { start = y }
            if (!g || i == good.count - 1), let s = start { runs.append((s, g ? y + 1 : y)); start = nil }
        }
        guard let rows = runs.filter({ $0.1 - $0.0 >= 12 }).max(by: { $0.0 < $1.0 }) else { return nil }
        let y = rows.0 + 2, back = p.at(2, y)
        var segs: [(x0: Int, x1: Int, rgb: (Int, Int, Int))] = [], s: Int?
        for x in 0...W {
            let fill = x < W && !bg(p.at(x, y), back)
            if fill && s == nil { s = x }
            if !fill, let a = s {
                if x - a >= 3 { segs.append((a, x, p.at((a + x) / 2, y))) }
                s = nil
            }
        }
        guard let first = segs.first, let last = segs.last, last.x1 - first.x0 > 100 else { return nil }
        return DjaySectionBar(rows: rows, span: (first.x0, last.x1), segments: segs)
    }
}
