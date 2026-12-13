// Auto-DJ export: the same set the Auto-DJ would play, rendered offline (much faster than real time) by a second
// mixer that isn't connected to the speakers, and streamed into ffmpeg as a 320 kbps MP3. The page drives it like the
// live set, but time only moves when it asks: plan → render a chunk → tick → plan … A song without a STEM file is
// separated whole (live stems) before it's loaded (AutoDJ.swift's separateWhole); stems that can't be made stop the
// export ("exportError"), never a set rendered from the mix.
// Page → app:
//   adj.export.begin {minutes, title, file}   new export mixer + encoder (~/Music/Auto-DJ Mixes/<file>.mp3)
//   adj.export.render {seconds}                render that much more (the last 10 s of the length fade out)
//   adj.export.finish {tracklist}              close the MP3; the tracklist goes beside it as .txt
//   adj.export.cancel                          stop and delete the partial file
//   adj.export.reveal {path}                   show the file in Finder
// App → page: "exportStarted" {path, total}, "rendered" {frames, total} (after a "tick"), "exported" {path, ok,
//   bytes, error}, "exportError" {message}
import AppKit
import DeckEngine

final class MixExport: @unchecked Sendable {
    let mixer = Mixer(deckCount: 4)   // (MASHUP uses four)
    let url: URL
    let totalFrames: Int, fadeFrames: Int
    private(set) var written = 0
    let queue = DispatchQueue(label: "phrasedj.export", qos: .userInitiated)
    private let proc = Process(), input = Pipe(), errors = Pipe()
    private var failed: String?
    private(set) var stemsMissing: String?   // (on `queue`)

    init(url: URL, minutes: Double, title: String) throws {
        self.url = url
        totalFrames = Int(minutes * 60 * sampleRate); fadeFrames = Int(10 * sampleRate)
        let ffmpeg = SessionRecorder.findFFmpeg()
        guard let ffmpeg else { throw NSError(domain: "export", code: 1, userInfo: [NSLocalizedDescriptionKey: "ffmpeg not found"]) }
        proc.executableURL = URL(fileURLWithPath: ffmpeg)
        proc.arguments = ["-hide_banner", "-loglevel", "error", "-y", "-f", "f32le", "-ar", "\(Int(sampleRate))", "-ac", "2", "-i", "pipe:0",
                          "-c:a", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3",
                          "-metadata", "title=\(title)", "-metadata", "artist=Phrase DJ Auto-DJ", url.path]
        proc.standardInput = input; proc.standardOutput = FileHandle.nullDevice; proc.standardError = errors
        try proc.run()
    }

    /// Render up to `seconds` more (never past the length) into the encoder. Call on `queue`. Returns frames so far;
    /// a deck with live stems not all separated (shouldn't be: separateWhole) stops it: `stemsMissing`.
    func render(seconds: Double) -> Int {
        let block = 1024
        let L = UnsafeMutablePointer<Float>.allocate(capacity: block), R = UnsafeMutablePointer<Float>.allocate(capacity: block)
        defer { L.deallocate(); R.deallocate() }
        var left = min(Int(seconds * sampleRate), totalFrames - written)
        var out = [Float](); out.reserveCapacity(2 * left)
        while left > 0 {
            if let live = mixer.decks.lazy.compactMap(\.live).first(where: { $0.done < 1 }) {
                stemsMissing = String(format: "a song's live stems weren't all separated (%.0f %%); the export stopped rather than render it without them", live.done * 100)
                break
            }
            let n = min(block, left)
            mixer.render(frames: n, left: L, right: R)
            for i in 0..<n {
                let f = written + i, g: Float = f >= totalFrames - fadeFrames ? Float(totalFrames - f) / Float(fadeFrames) : 1
                out.append(L[i] * g); out.append(R[i] * g)
            }
            written += n; left -= n
        }
        if failed == nil, !out.isEmpty {
            do { try out.withUnsafeBytes { try input.fileHandleForWriting.write(contentsOf: Data($0)) } }
            catch { failed = "the MP3 encoder stopped (\(error.localizedDescription))" }
        }
        return written
    }

    /// Close the encoder and wait for it. Call on `queue`. Returns an error message, or nil.
    func finish() -> String? {
        try? input.fileHandleForWriting.close()
        proc.waitUntilExit()
        let err = String(data: errors.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let failed { return failed }
        return proc.terminationStatus == 0 ? nil : (err?.isEmpty == false ? err : "ffmpeg exited with status \(proc.terminationStatus)")
    }

    func cancel() {
        try? input.fileHandleForWriting.close()
        if proc.isRunning { proc.terminate() }
        proc.waitUntilExit()
        try? FileManager.default.removeItem(at: url)
    }
}

extension AppDelegate {
    func handleExport(_ cmd: String, _ m: [String: Any]) {
        switch cmd {
        case "adj.export.begin":
            if let old = exporter { exporter = nil; old.queue.async { old.cancel() } }   // (on its queue: it may be rendering)
            // the live set stops: the export has its own decks
            deck.pause()
            mixer.clearMoves(); mixer.unlock(); mixer.decks.forEach { $0.stop() }
            let minutes = max(1, min(240, (m["minutes"] as? NSNumber)?.doubleValue ?? 60))
            let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Music/Auto-DJ Mixes", isDirectory: true)
            let base = ((m["file"] as? String) ?? "Auto-DJ mix").replacingOccurrences(of: "[/:\\\\]", with: "-", options: .regularExpression)
            var url = dir.appendingPathComponent("\(base).mp3"), k = 2
            while FileManager.default.fileExists(atPath: url.path) { url = dir.appendingPathComponent("\(base) \(k).mp3"); k += 1 }
            do {
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                let ex = try MixExport(url: url, minutes: minutes, title: (m["title"] as? String) ?? base)
                exporter = ex
                emitADJ("exportStarted", ["path": url.path, "total": ex.totalFrames])
            } catch {
                emitADJ("exportError", ["message": error.localizedDescription])
            }
        case "adj.export.render":
            guard let ex = exporter else { return }
            let secs = max(0.05, min(30, (m["seconds"] as? NSNumber)?.doubleValue ?? 1))
            ex.queue.async {
                let f = ex.render(seconds: secs), missing = ex.stemsMissing
                DispatchQueue.main.async {
                    guard self.exporter === ex else { return }
                    if let missing { self.failExport(ex, missing); return }
                    self.adjTick(ex.mixer)
                    self.emitADJ("rendered", ["frames": f, "total": ex.totalFrames])
                }
            }
        case "adj.export.finish":
            guard let ex = exporter else { return }
            let list = m["tracklist"] as? String
            ex.queue.async {
                let err = ex.finish()
                if let list, err == nil { try? list.write(to: ex.url.deletingPathExtension().appendingPathExtension("txt"), atomically: true, encoding: .utf8) }
                let bytes = (try? FileManager.default.attributesOfItem(atPath: ex.url.path)[.size] as? Int) ?? 0
                DispatchQueue.main.async {
                    if self.exporter === ex { self.exporter = nil }
                    self.emitADJ("exported", ["path": ex.url.path, "ok": err == nil, "bytes": bytes, "error": err ?? NSNull()])
                }
            }
        case "adj.export.cancel":
            guard let ex = exporter else { return }
            exporter = nil
            ex.queue.async { ex.cancel() }
        case "adj.export.reveal":
            if let p = m["path"] as? String { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p)]) }
        default: break
        }
    }

    /// The export can't go on (a song's live stems couldn't be made): stopped, its partial file deleted, and the page
    /// told ("exportError").
    func failExport(_ ex: MixExport, _ message: String) {
        guard exporter === ex else { return }
        exporter = nil
        ex.queue.async { ex.cancel() }
        djLog("export stopped: %@", message)
        emitADJ("exportError", ["message": message])
    }
}

/// Why an export stopped rather than render a song without its stems (the page's "exportError").
struct ExportStemsError: Error, CustomStringConvertible {
    let description: String
}
