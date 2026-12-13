import Foundation

/// NSLog, and the same line appended to ~/Library/Logs/PhraseDJ.log (Phrase DJ opened from Finder prints nowhere else
/// that can be read back). Safe from any thread: the line is stamped here and written on a queue of its own, so the
/// main thread never waits on the disk. Past 4 MB the log moves to PhraseDJ.1.log (the one before is dropped), so what
/// led up to a problem is still there after it.
func djLog(_ format: String, _ args: CVarArg...) {
    let line = String(format: format, arguments: args)
    NSLog("%@", line)
    LogFile.app.append(line)
}

/// A log file under ~/Library/Logs, written on its own queue, with one older generation kept (`name`.1.log).
final class LogFile: @unchecked Sendable {
    static let app = LogFile(name: "PhraseDJ")
    static let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs")

    let url: URL, previous: URL
    private let queue: DispatchQueue
    private var handle: FileHandle?
    private var size = 0
    private let limit = 4_000_000

    init(name: String) {
        url = LogFile.dir.appendingPathComponent("\(name).log")
        previous = LogFile.dir.appendingPathComponent("\(name).1.log")
        queue = DispatchQueue(label: "phrasedj.log.\(name)", qos: .utility)
    }

    func append(_ line: String) {
        let data = Data("\(LogFile.stamp()) \(line)\n".utf8)
        queue.async { self.write(data) }
    }

    /// Written before returning: for the last words before a crash, which a queued line wouldn't outlive.
    func appendNow(_ line: String) {
        let data = Data("\(LogFile.stamp()) \(line)\n".utf8)
        queue.sync { self.write(data) }
    }

    /// Waits for every line queued so far (a debug report copies the file after this).
    func flush() { queue.sync { try? handle?.synchronize() } }

    /// The old file kept as `name`.1.log and a new one started (a server's log, once per start).
    func startOver() { queue.sync { rotate() } }

    private func write(_ data: Data) {
        if handle == nil { open() }
        if size + data.count > limit { rotate(); open() }
        guard let handle else { return }
        // (write(contentsOf:) throws on a full disk; the older write(_:) raised an exception, which ended the app)
        guard (try? handle.write(contentsOf: data)) != nil else { return }
        size += data.count
    }

    private func open() {
        let fm = FileManager.default
        if !fm.fileExists(atPath: url.path) { fm.createFile(atPath: url.path, contents: nil) }
        handle = try? FileHandle(forWritingTo: url)
        size = Int((try? handle?.seekToEnd()) ?? 0)
    }

    private func rotate() {
        try? handle?.close(); handle = nil; size = 0
        let fm = FileManager.default
        guard fm.fileExists(atPath: url.path) else { return }
        try? fm.removeItem(at: previous)
        try? fm.moveItem(at: url, to: previous)
    }

    /// The time as the log has always shown it (mixcheck --ranemaster lines up with it): 20:52:13.585-05:00.
    static func stamp() -> String {
        ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: [.withFullTime, .withFractionalSeconds])
    }
}
