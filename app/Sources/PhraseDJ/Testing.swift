import AppKit
import WebKit

/// Flags for running the app under a test or an agent (AGENTS.md: Check your change). The others, older, where they act:
/// --page <path> and --shot <png> [--shot-after s] (main.swift), --no-controllers, --log-main-stalls (Diagnostics.swift),
/// --auto-confirm (JSDialogs.swift), --dev.
///   --silent           plays to no one: every output at volume 0 (the engines still run, as they would)
///   --always-draw      the page draws, and runs its timers on time, behind other windows too
///   --quit-after <s>   quits then, without asking even with music playing
extension AppDelegate {
    static let outputVolume: Float = CommandLine.arguments.contains("--silent") ? 0 : 1
    @MainActor static var quitAsked = false
    nonisolated(unsafe) private static var noNap: NSObjectProtocol?

    /// WebKit stops drawing a page it can't see (behind other windows), and macOS slows an app in the background (App
    /// Nap: its timers late, the page's too): a run in the background, or a --shot of it, showed the page as it was when
    /// covered. Both off. (WebKit's switch is its own: `_setWindowOcclusionDetectionEnabled:`, there since macOS 10.13.)
    func alwaysDraw() {
        AppDelegate.noNap = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .latencyCritical], reason: "--always-draw")
        let sel = Selector(("_setWindowOcclusionDetectionEnabled:"))
        guard web.responds(to: sel), let m = class_getInstanceMethod(type(of: web), sel) else { djLog("--always-draw: this WebKit has no way to keep drawing"); return }
        typealias Set = @convention(c) (AnyObject, Selector, Bool) -> Void
        unsafeBitCast(method_getImplementation(m), to: Set.self)(web, sel, false)
    }
}
