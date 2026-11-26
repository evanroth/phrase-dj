import Foundation

/// Where the engine's output-device lines go (a device change, an engine restarted or moved): NSLog by default; the
/// app points it at its own log file. One line per event, never per render or per tick.
public nonisolated(unsafe) var engineLog: (String) -> Void = { NSLog("%@", $0) }

/// Whole milliseconds since `start`, for timing lines.
public func msSince(_ start: DispatchTime) -> Int {
    Int((DispatchTime.now().uptimeNanoseconds &- start.uptimeNanoseconds) / 1_000_000)
}
