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
        let t = Timer(timeInterval: 5, repeats: true) { [weak self] _ in self?.watch() }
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

    // MARK: SPUStandardUserDriverDelegate

    var supportsGentleScheduledUpdateReminders: Bool { true }

    func standardUserDriverShouldHandleShowingScheduledUpdate(_ update: SUAppcastItem, andInImmediateFocus immediateFocus: Bool) -> Bool {
        guard busy() else { return true }
        heldUpdate = true
        djLog("updates: %@ found, held until the music stops", update.displayVersionString)
        return false
    }
}
