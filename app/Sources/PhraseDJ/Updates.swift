// Updates, with Sparkle 2 (MIT, sparkle-project.org). The feed is SUFeedURL in Info.plist (app/build.sh:
// https://phrasedj.evan-roth.com/updates/appcast.xml); each update must be signed with the Sparkle key, whose public
// half tools/package.sh writes as SUPublicEDKey. A build without that key (app/build.sh on its own, for development)
// never checks: Check for Updates… is greyed out.
//
// No update window while music plays: a scheduled check is put off while a deck plays (or an export renders), and an
// update a check finds just before a set starts waits. Either comes back once nothing has played for a minute.
// Check for Updates… always checks at once: you asked.
import AppKit
import Sparkle

final class Updates: NSObject, SPUUpdaterDelegate, SPUStandardUserDriverDelegate {
    private let busy: () -> Bool
    private var controller: SPUStandardUpdaterController!
    private var heldCheck = false, heldUpdate = false   // a scheduled check put off; an update found, not yet shown
    private var idleSince: Date?
    private var timer: Timer?
    static let idleWait: TimeInterval = 60

    /// Whether this build may update itself: a feed and the Sparkle key's public half in Info.plist.
    let enabled: Bool

    init(busy: @escaping () -> Bool) {
        self.busy = busy
        let info = Bundle.main.infoDictionary ?? [:]
        enabled = (info["SUFeedURL"] as? String)?.isEmpty == false && (info["SUPublicEDKey"] as? String)?.isEmpty == false
        super.init()
        controller = SPUStandardUpdaterController(startingUpdater: false, updaterDelegate: self, userDriverDelegate: self)
        guard enabled else { djLog("updates: off (no feed or Sparkle key in this build)"); return }
        controller.startUpdater()
        let t = Timer(timeInterval: 5, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.watch() } }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    /// The menu item (Phrase DJ ▸ Check for Updates…).
    func menuItem() -> NSMenuItem {
        let item = NSMenuItem(title: "Check for Updates…", action: #selector(checkNow(_:)), keyEquivalent: "")
        item.target = self
        return item
    }

    @objc private func checkNow(_ sender: Any?) {
        heldCheck = false; heldUpdate = false
        controller.checkForUpdates(sender)
    }

    @objc func validateMenuItem(_ item: NSMenuItem) -> Bool {
        item.action == #selector(checkNow(_:)) ? enabled && controller.updater.canCheckForUpdates : true
    }

    // Music stopped for a minute: what was held comes now.
    private func watch() {
        guard heldCheck || heldUpdate else { idleSince = nil; return }
        if busy() { idleSince = nil; return }
        let since = idleSince ?? Date(); idleSince = since
        guard Date().timeIntervalSince(since) >= Self.idleWait else { return }
        idleSince = nil
        if heldUpdate {
            heldUpdate = false; heldCheck = false
            djLog("updates: showing the update held during the set")
            controller.checkForUpdates(nil)   // (brings the waiting update forward)
        } else {
            heldCheck = false
            djLog("updates: the check put off during the set")
            controller.updater.checkForUpdatesInBackground()
        }
    }

    // MARK: SPUUpdaterDelegate

    func updater(_ updater: SPUUpdater, mayPerform updateCheck: SPUUpdateCheck) throws {
        guard updateCheck == .updatesInBackground, busy() else { return }
        heldCheck = true
        djLog("updates: scheduled check put off (music is playing)")
        throw NSError(domain: "PhraseDJ.Updates", code: 1, userInfo: [NSLocalizedDescriptionKey: "Music is playing: the update check waits."])
    }

    // what an update does, a line each step, so a Debug Report says why one failed (with the disk's free space: an
    // update needs room for the download and the unpacked app, ~5 GB without a delta)
    func updater(_ updater: SPUUpdater, didFindValidUpdate item: SUAppcastItem) {
        djLog("updates: found %@ (build %@)", item.displayVersionString, item.versionString)
    }

    func updater(_ updater: SPUUpdater, willDownloadUpdate item: SUAppcastItem, with request: NSMutableURLRequest) {
        djLog("updates: downloading %@ from %@ · %@ free", item.displayVersionString, request.url?.lastPathComponent ?? "?", Self.freeSpace())
    }

    func updater(_ updater: SPUUpdater, didDownloadUpdate item: SUAppcastItem) {
        djLog("updates: downloaded %@", item.displayVersionString)
    }

    func updater(_ updater: SPUUpdater, failedToDownloadUpdate item: SUAppcastItem, error: Error) {
        djLog("updates: download of %@ failed: %@ · %@ free", item.displayVersionString, Self.describe(error), Self.freeSpace())
    }

    func updater(_ updater: SPUUpdater, willInstallUpdate item: SUAppcastItem) {
        djLog("updates: installing %@", item.displayVersionString)
    }

    func updater(_ updater: SPUUpdater, didAbortWithError error: Error) {
        let e = error as NSError
        if e.domain == SUSparkleErrorDomain, e.code == Int(SUError.noUpdateError.rawValue) { return }   // (up to date: not a failure)
        djLog("updates: stopped: %@ · %@ free", Self.describe(error), Self.freeSpace())
    }

    /// An error with what lies under it (Sparkle wraps the network's or the disk's).
    private static func describe(_ error: Error) -> String {
        var e: NSError? = error as NSError, parts: [String] = []
        while let x = e, parts.count < 4 { parts.append("\(x.localizedDescription) [\(x.domain) \(x.code)]"); e = x.userInfo[NSUnderlyingErrorKey] as? NSError }
        return parts.joined(separator: " ← ")
    }

    /// Free space on the disk the download goes to (the user's caches), as macOS counts it for important data.
    private static func freeSpace() -> String {
        let url = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        guard let n = try? url.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]).volumeAvailableCapacityForImportantUsage else { return "? GB" }
        return String(format: "%.1f GB", Double(n) / 1e9)
    }

    // MARK: SPUStandardUserDriverDelegate

    nonisolated var supportsGentleScheduledUpdateReminders: Bool { true }

    nonisolated func standardUserDriverShouldHandleShowingScheduledUpdate(_ update: SUAppcastItem, andInImmediateFocus immediateFocus: Bool) -> Bool {
        // Sparkle's standard driver runs on the main thread, but its delegate lacks the annotation.
        let version = update.displayVersionString
        return MainActor.assumeIsolated {
            guard busy() else { return true }
            heldUpdate = true
            djLog("updates: %@ found, held until the music stops", version)
            return false
        }
    }
}
