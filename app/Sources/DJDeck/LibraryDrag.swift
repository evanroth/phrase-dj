import AppKit
import UniformTypeIdentifiers
import WebKit

// Songs dragged out of the library carry their files: a page's drag only holds web data (djay, Finder and other apps
// see no files), so as a row's drag starts the page sends its songs' paths ("dragFiles"), and when WebKit starts the
// drag here, a file URL for each is added beside WebKit's own item (drops inside the page read WebKit's, as before).
// Nothing is written: the app that takes the drop decides what to do with the files (djay: add them to a playlist).
final class DragWebView: WKWebView {
    private var pending: (paths: [String], at: Date)?

    func dragFiles(_ paths: [String]) {
        let ok = paths.filter { FileManager.default.fileExists(atPath: $0) }
        pending = ok.isEmpty ? nil : (ok, Date())
        djLog("library drag: the page sent %d path(s), %d found", paths.count, ok.count)
    }

    // (this drag's files, once: the page posts them just before WebKit starts the drag)
    private func takePending() -> [String] {
        defer { pending = nil }
        guard let p = pending, Date().timeIntervalSince(p.at) < 2 else { return [] }
        return p.paths
    }

    // WebKit starts a page's drag with the older dragImage(…pasteboard:…) (its data already on the drag pasteboard),
    // which Swift can't override (marked unavailable): added at run time. The files go on the pasteboard too, as file
    // URLs (AppKit turns the list of file names into one item per file; a URL item as well made djay add songs twice)
    private static let hooked: Void = {
        let sel = NSSelectorFromString("dragImage:at:offset:event:pasteboard:source:slideBack:")
        guard let m = class_getInstanceMethod(WKWebView.self, sel) else { djLog("library drag: no dragImage to hook"); return }
        typealias F = @convention(c) (AnyObject, Selector, NSImage, NSPoint, NSSize, NSEvent, NSPasteboard, AnyObject, ObjCBool) -> Void
        let orig = unsafeBitCast(method_getImplementation(m), to: F.self)
        let block: @convention(block) (AnyObject, NSImage, NSPoint, NSSize, NSEvent, NSPasteboard, AnyObject, ObjCBool) -> Void = { obj, img, at, off, ev, pb, src, slide in
            (obj as? DragWebView)?.addFiles(to: pb)
            orig(obj, sel, img, at, off, ev, pb, src, slide)
        }
        class_addMethod(DragWebView.self, sel, imp_implementationWithBlock(block), method_getTypeEncoding(m))
    }()

    override init(frame: NSRect, configuration: WKWebViewConfiguration) {
        _ = DragWebView.hooked
        super.init(frame: frame, configuration: configuration)
    }
    required init?(coder: NSCoder) { fatalError() }

    fileprivate func addFiles(to pb: NSPasteboard) {
        let paths = takePending()
        guard !paths.isEmpty else { djLog("library drag: started (dragImage), no files"); return }
        // (on WebKit's own item, as the older list of file names: AppKit then makes one item per file itself. A file URL
        // written as an item of its own crashed: this old drag call wants one image per item)
        let legacy = NSPasteboard.PasteboardType("NSFilenamesPboardType")
        pb.addTypes([legacy], owner: nil)
        pb.setPropertyList(paths, forType: legacy)
        logDrag(pb, paths.count, "dragImage")
    }

    private func logDrag(_ pb: NSPasteboard, _ n: Int, _ how: String) {
        djLog("library drag (%@): %d song file(s) · pasteboard items %d · files readable %d · types %@", how, n, pb.pasteboardItems?.count ?? 0,
              pb.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true])?.count ?? 0,
              (pb.types ?? []).map(\.rawValue).joined(separator: ", "))
    }

    // Music files dragged in from another app (Finder) become songs in the library. A page never sees a dropped file's
    // path, so the drop is taken here, before WebKit, and the paths go to the page (song_drop.js). The page at "/" keeps
    // its own drop; a drag from this app's own library has a source, and goes on to WebKit as before.
    private var fileDrag = false
    private func filesDragged(_ info: NSDraggingInfo) -> [String] {
        guard info.draggingSource == nil, url?.path != "/" else { return [] }
        let urls = info.draggingPasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL]
        return (urls ?? []).map(\.path)
    }
    override func draggingEntered(_ info: NSDraggingInfo) -> NSDragOperation {
        fileDrag = !filesDragged(info).isEmpty
        return fileDrag ? .copy : super.draggingEntered(info)
    }
    override func draggingExited(_ info: NSDraggingInfo?) {
        if fileDrag { fileDrag = false } else { super.draggingExited(info) }
    }
    override func prepareForDragOperation(_ info: NSDraggingInfo) -> Bool {
        fileDrag ? true : super.prepareForDragOperation(info)
    }
    override func concludeDragOperation(_ info: NSDraggingInfo?) {
        if fileDrag { fileDrag = false } else { super.concludeDragOperation(info) }
    }

    // what a drop over the page comes to (the log: a drop that did nothing shows here)
    private var lastOp: NSDragOperation?
    override func draggingUpdated(_ info: NSDraggingInfo) -> NSDragOperation {
        if fileDrag { return .copy }
        let op = super.draggingUpdated(info)
        if op != lastOp { lastOp = op; djLog("library drag: over the page, operation %lu at %.0f,%.0f", op.rawValue, info.draggingLocation.x, info.draggingLocation.y) }
        return op
    }
    override func performDragOperation(_ info: NSDraggingInfo) -> Bool {
        if fileDrag {
            let paths = filesDragged(info)
            djLog("files dropped on the page: %d", paths.count)
            let json = (try? JSONSerialization.data(withJSONObject: paths)).flatMap { String(data: $0, encoding: .utf8) } ?? "[]"
            evaluateJavaScript("window.__filesDropped ? (window.__filesDropped(\(json)), true) : false") { r, _ in
                if (r as? Bool) != true { djLog("files dropped: this page takes no files"); NSSound.beep() }
            }
            return true
        }
        let ok = super.performDragOperation(info)
        djLog("library drag: dropped on the page (operation %lu): %@", lastOp?.rawValue ?? 0, ok ? "taken" : "not taken")
        lastOp = nil
        return ok
    }

    override func beginDraggingSession(with items: [NSDraggingItem], event: NSEvent, source: NSDraggingSource) -> NSDraggingSession {
        let paths = takePending()
        var all = items
        let frame = items.first?.draggingFrame ?? NSRect(origin: convert(event.locationInWindow, from: nil), size: .zero)
        all += paths.map { path in
            let it = NSDraggingItem(pasteboardWriter: URL(fileURLWithPath: path) as NSURL)
            // (WebKit's image stands for them. 1×1, not zero: macOS 27 throws on a zero-size frame, which WebKit swallowed,
            // leaving the drag unstarted and every click after it queued behind its mouse-down: the window froze)
            it.setDraggingFrame(NSRect(origin: frame.origin, size: NSSize(width: 1, height: 1)), contents: nil)
            return it
        }
        let session = super.beginDraggingSession(with: all, event: event, source: source)
        if paths.isEmpty { djLog("library drag: started (session), no files") } else { logDrag(session.draggingPasteboard, paths.count, "session") }
        return session
    }
}

extension AppDelegate {
    // a playlist file (djay's import XML, an .m3u8, other text) the page made: where to save it is asked; the page hears the outcome (__savedFile)
    func saveFile(_ m: [String: Any]) {
        guard let text = m["text"] as? String, let id = m["id"] as? String else { return }
        let name = ((m["name"] as? String) ?? "Playlist.m3u8").replacingOccurrences(of: "/", with: "-")
        let ext = (name as NSString).pathExtension.isEmpty ? "m3u8" : (name as NSString).pathExtension
        // (a playlist: beside the others; anything else, as Settings ▸ Keyboard's exported layout: Documents)
        let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(ext == "json" ? "Documents" : "Music/Phrase DJ Playlists", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let panel = NSSavePanel()
        panel.directoryURL = dir
        panel.nameFieldStringValue = name
        if let t = UTType(filenameExtension: ext) { panel.allowedContentTypes = [t] }
        panel.message = ext == "xml" ? "Save the playlist, then in djay Pro: External Apps ▸ RB Collection ▸ Select File (or Configure, to switch files)"
                      : ext == "json" ? "Save the file" : "Save the playlist file"
        let reply = { [weak self] (r: [String: Any]) in
            let s = (try? JSONSerialization.data(withJSONObject: r)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
            self?.web.evaluateJavaScript("window.__savedFile && window.__savedFile(\(String(reflecting: id)), \(s))")
        }
        panel.beginSheetModal(for: window) { res in
            guard res == .OK, let url = panel.url else { reply(["ok": false]); return }
            do {
                try text.write(to: url, atomically: true, encoding: .utf8)
                djLog("playlist saved: %@", url.path)
                reply(["ok": true, "path": url.path])
            } catch { reply(["ok": false, "error": error.localizedDescription]) }
        }
    }
}
