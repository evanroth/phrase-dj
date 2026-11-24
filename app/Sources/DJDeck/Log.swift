import Foundation

/// NSLog, and the same line appended to ~/Library/Logs/DJDeck.log (DJ Deck opened from Finder prints nowhere else
/// that can be read back). The file starts over once it passes 2 MB.
func djLog(_ format: String, _ args: CVarArg...) {
    let line = String(format: format, arguments: args)
    NSLog("%@", line)
    let url = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/DJDeck.log")
    let stamp = ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: [.withFullTime, .withFractionalSeconds])
    let data = Data("\(stamp) \(line)\n".utf8)
    if let size = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int), size > 2_000_000 { try? FileManager.default.removeItem(at: url) }
    if let h = try? FileHandle(forWritingTo: url) { h.seekToEndOfFile(); h.write(data); try? h.close() }
    else { try? data.write(to: url) }
}
