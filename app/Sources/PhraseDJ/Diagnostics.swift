// What the app notes by itself to make problems reportable, and what a tester can send:
// - each launch's version, build and Mac at the top of its log, and sleep / wake, memory pressure and heat as they come
// - the main thread not answering for 2 s (the window frozen): logged, with a stack sample of the app
//   (~/Library/Logs/PhraseDJ/hangs) and the server's threads dumped into its log
// - the page's scripts blocked for over a second, or its web process gone (it's reloaded)
// - a session that ended without quitting (a crash, a force quit): said at the next launch, its crash report kept
// - Help ▸ Save Debug Report: the logs, samples, crash reports and the Mac's details, zipped onto the Desktop
// Dev mode (a source build, --dev, PHRASEDJ_DEV=1 or the devMode default; PHRASEDJ_DEV=0 turns it off) adds a Debug menu.
import AppKit
import DeckEngine
import WebKit
import Synchronization

enum Diag {
    static let dir = LogFile.dir.appendingPathComponent("PhraseDJ")
    static let hangs = dir.appendingPathComponent("hangs")
    static let crashes = dir.appendingPathComponent("crashes")
    private static let sentinel = dir.appendingPathComponent("running.plist")
    @MainActor private static var hangWatch: HangWatch?
    @MainActor private static var stallTimer: Timer?
    @MainActor private static var lastTick = 0.0
    static let thrown = Atomic<Int>(0)

    static let packaged = AppDelegate.bundleResources != nil
    static let devMode: Bool = {
        switch ProcessInfo.processInfo.environment["PHRASEDJ_DEV"] {
        case "0": return false
        case "1": return true
        default: return !packaged || CommandLine.arguments.contains("--dev") || UserDefaults.standard.bool(forKey: "devMode")
        }
    }()

    static var version: String {
        let info = Bundle.main.infoDictionary ?? [:]
        let v = info["CFBundleShortVersionString"] as? String ?? "?", b = info["CFBundleVersion"] as? String
        let commit = info["PhraseDJCommit"] as? String
        return v + (b.map { " (\($0))" } ?? "") + (commit.map { " \($0)" } ?? "")
    }

    /// One line: what's running, on what.
    static var summary: String {
        let os = ProcessInfo.processInfo.operatingSystemVersion
        let osBuild = sysctl("kern.osversion").map { " (\($0))" } ?? ""
        let gb = ProcessInfo.processInfo.physicalMemory / 1_073_741_824
        return "Phrase DJ \(version) · \(packaged ? "packaged" : "source build")\(devMode ? " · dev mode" : "")"
            + " · macOS \(os.majorVersion).\(os.minorVersion).\(os.patchVersion)\(osBuild)"
            + " · \(sysctl("hw.model") ?? "?") · \(sysctl("machdep.cpu.brand_string") ?? "?") · \(gb) GB"
    }

    // MARK: launch and quit

    @MainActor static func start() {
        try? FileManager.default.createDirectory(at: hangs, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: crashes, withIntermediateDirectories: true)
        let day = ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: [.withFullDate])
        djLog("==== %@ · pid %d · %@", summary, getpid(), day)
        engineLog = { djLog("%@", $0) }
        NSSetUncaughtExceptionHandler { e in
            LogFile.app.appendNow("uncaught exception \(e.name.rawValue): \(e.reason ?? "")\n\(e.callStackSymbols.joined(separator: "\n"))")
        }
        // every Objective-C exception as it's thrown, caught or not: frameworks that catch their own (WebKit does, around
        // a drag's start) can leave the app half-working with nothing said. The first 20 in a session, with where.
        objc_setExceptionPreprocessor { obj in
            if let e = obj as? NSException, Diag.thrown.add(1, ordering: .relaxed).newValue <= 20 {
                let stack = Thread.callStackSymbols.dropFirst().prefix(40).joined(separator: "\n")
                LogFile.app.append("exception thrown \(e.name.rawValue): \(e.reason ?? "")\n\(stack)")
            }
            return obj
        }
        checkLastSession()
        hangWatch = HangWatch(); hangWatch?.start()
        watchSystem()
        if CommandLine.arguments.contains("--log-main-stalls") { setStallLogging(true) }
    }

    /// A clean quit: the next launch doesn't report this session.
    static func quitting() {
        try? FileManager.default.removeItem(at: sentinel)
        LogFile.app.appendNow("==== quit")
    }

    private static func checkLastSession() {
        let last = NSDictionary(contentsOf: sentinel)
        NSDictionary(dictionary: ["pid": getpid(), "start": Date().timeIntervalSince1970, "version": version]).write(to: sentinel, atomically: true)
        guard let last, let start = last["start"] as? Double else { return }
        let started = Date(timeIntervalSince1970: start)
        let lastVersion = last["version"] as? String ?? "?", pid = "\(last["pid"] ?? "?")"
        DispatchQueue.global(qos: .utility).async {
            let found = crashReports(since: started)
            for r in found { try? FileManager.default.copyItem(at: r, to: crashes.appendingPathComponent(r.lastPathComponent)) }
            djLog("the last session (%@, pid %@, started %@) ended without quitting: a crash, a force quit or the Mac restarting. %@",
                  lastVersion, pid, started.formatted(date: .abbreviated, time: .standard),
                  found.isEmpty ? "No crash report found." : "Crash reports: \(found.map(\.lastPathComponent).joined(separator: ", ")) (copied to \(crashes.path))")
        }
    }

    /// macOS's crash reports for the app, and for Pythons the app started (the server and its helpers), since `date`.
    static func crashReports(since date: Date) -> [URL] {
        let fm = FileManager.default
        let dirs = [LogFile.dir.appendingPathComponent("DiagnosticReports"), URL(fileURLWithPath: "/Library/Logs/DiagnosticReports")]
        return dirs.flatMap { d in
            ((try? fm.contentsOfDirectory(at: d, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []).filter { u in
                let name = u.lastPathComponent
                guard name.hasSuffix(".ips") || name.hasSuffix(".crash") || name.hasSuffix(".hang"),
                      let mod = try? u.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate, mod >= date else { return false }
                if name.hasPrefix("PhraseDJ") { return true }
                guard name.hasPrefix("python") || name.hasPrefix("Python"), let h = try? FileHandle(forReadingFrom: u) else { return false }
                defer { try? h.close() }
                let head = String(decoding: h.readData(ofLength: 16384), as: UTF8.self)
                return head.contains("PhraseDJ") || head.contains("Phrase DJ") || head.contains("phrase-dj")
            }
        }
    }

    // MARK: the system around the app

    @MainActor private static var memorySource: DispatchSourceMemoryPressure?
    /// The Mac's memory pressure as last reported: normal, warning or critical (the pages say why real-time stems fall behind).
    @MainActor static var pressure = "normal"

    @MainActor private static func watchSystem() {
        let ws = NSWorkspace.shared.notificationCenter
        ws.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: .main) { _ in djLog("system: going to sleep") }
        ws.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { _ in djLog("system: woke") }
        NotificationCenter.default.addObserver(forName: ProcessInfo.thermalStateDidChangeNotification, object: nil, queue: .main) { _ in
            djLog("system: thermal state %@", thermalName)
        }
        let src = DispatchSource.makeMemoryPressureSource(eventMask: [.warning, .critical, .normal], queue: .global(qos: .utility))
        src.setEventHandler {
            let e = src.data, level = e.contains(.critical) ? "critical" : e.contains(.warning) ? "warning" : "normal"
            LiveSeparator.shared.setMemoryPressure(level != "normal")
            djLog("system: memory pressure %@ (the app uses %d MB)", level, footprintMB())
            DispatchQueue.main.async { MainActor.assumeIsolated { Diag.pressure = level } }
        }
        src.resume(); memorySource = src
        // every 10 minutes, how big the app is (a leak shows as a climb)
        Timer.scheduledTimer(withTimeInterval: 600, repeats: true) { _ in
            djLog("status: the app uses %d MB, thermal %@", footprintMB(), thermalName)
        }
    }

    static var thermalName: String {
        switch ProcessInfo.processInfo.thermalState {
        case .nominal: "nominal"
        case .fair: "fair"
        case .serious: "serious"
        case .critical: "critical"
        @unknown default: "unknown"
        }
    }

    /// The app's memory as Activity Monitor shows it.
    static func footprintMB() -> Int {
        var info = task_vm_info_data_t()
        var count = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<natural_t>.size)
        let kr = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count) }
        }
        return kr == KERN_SUCCESS ? Int(info.phys_footprint / 1_048_576) : -1
    }

    static func sysctl(_ name: String) -> String? {
        var size = 0
        guard sysctlbyname(name, nil, &size, nil, 0) == 0, size > 0 else { return nil }
        var buf = [CChar](repeating: 0, count: size)
        guard sysctlbyname(name, &buf, &size, nil, 0) == 0 else { return nil }
        return String(cString: buf)
    }

    // MARK: stack samples

    /// A few seconds of the app's stacks (macOS's `sample`), into hangs/; `done` gets the file (nil if it failed).
    static func sampleApp(_ why: String, seconds: Int = 3, done: (@Sendable (URL?) -> Void)? = nil) {
        let url = hangs.appendingPathComponent("\(why)-\(fileStamp()).txt")
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/sample")
        p.arguments = [String(getpid()), String(seconds), "-mayDie", "-file", url.path]
        p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
        p.terminationHandler = { pr in
            let ok = pr.terminationStatus == 0 && FileManager.default.fileExists(atPath: url.path)
            djLog(ok ? "stack sample: %@" : "stack sample failed: %@", url.path)
            done?(ok ? url : nil)
        }
        do { try p.run() } catch { djLog("stack sample failed: %@", "\(error)"); done?(nil) }
    }

    /// The server's pid, if that process is alive (it writes its pid on start: phrasedj_server.py, server_log.py).
    static func serverPID() -> pid_t? {
        guard let s = try? String(contentsOf: dir.appendingPathComponent("server-\(serverPort).pid"), encoding: .utf8),
              let pid = pid_t(s.trimmingCharacters(in: .whitespacesAndNewlines)), kill(pid, 0) == 0 else { return nil }
        return pid
    }

    /// The server's threads, dumped into its log.
    @discardableResult
    static func dumpServerThreads() -> Bool {
        guard let pid = serverPID(), AppDelegate.isServer(pid) else { return false }
        kill(pid, SIGUSR1)
        djLog("server: asked to dump its threads into its log (pid %d)", pid)
        return true
    }

    static func fileStamp() -> String {
        let f = DateFormatter(); f.dateFormat = "yyyyMMdd-HHmmss"; f.locale = Locale(identifier: "en_US_POSIX")
        return f.string(from: Date())
    }

    /// (Debug ▸ Log Main-Thread Stalls, or --log-main-stalls) every hold-up of the main thread over 60 ms.
    @MainActor static func setStallLogging(_ on: Bool) {
        stallTimer?.invalidate(); stallTimer = nil
        guard on else { return }
        lastTick = CACurrentMediaTime()
        stallTimer = Timer.scheduledTimer(withTimeInterval: 0.02, repeats: true) { _ in
            MainActor.assumeIsolated {
                let now = CACurrentMediaTime()
                if now - lastTick > 0.08 { djLog("main thread held up ~%.0f ms", (now - lastTick - 0.02) * 1000) }
                lastTick = now
            }
        }
    }
}

/// The main thread's heartbeat, checked from a thread of its own: no beat for `limit` seconds while the app is in
/// front is a hang (one where you can't click anything). Logged when it starts and ends, with a stack sample at most
/// every 2 minutes. In the background it isn't checked (App Nap slows the beat there).
final class HangWatch: @unchecked Sendable {
    private let lock = NSLock()
    private var beat = CACurrentMediaTime(), active = true, hungSince: Double?, sampledAt = -1e9
    private let queue = DispatchQueue(label: "phrasedj.hangwatch", qos: .userInitiated)
    private var timer: DispatchSourceTimer?
    let limit = 2.0

    @MainActor func start() {
        let t = Timer(timeInterval: 0.25, repeats: true) { [weak self] _ in self?.beatNow() }
        RunLoop.main.add(t, forMode: .common)
        let nc = NotificationCenter.default
        nc.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in self?.setActive(true) }
        nc.addObserver(forName: NSApplication.didResignActiveNotification, object: nil, queue: .main) { [weak self] _ in self?.setActive(false) }
        let s = DispatchSource.makeTimerSource(queue: queue)
        s.schedule(deadline: .now() + 1, repeating: 0.5)
        s.setEventHandler { [weak self] in self?.check() }
        s.resume(); timer = s
    }

    private func setActive(_ on: Bool) { lock.lock(); active = on; beat = CACurrentMediaTime(); lock.unlock() }

    private func beatNow() {
        let now = CACurrentMediaTime()
        lock.lock(); let was = hungSince; hungSince = nil; beat = now; lock.unlock()
        if let was { djLog("main thread: answering again after %.1f s", now - was) }
    }

    private func check() {
        let now = CACurrentMediaTime()
        lock.lock()
        let gap = now - beat, starts = active && hungSince == nil && gap > limit
        if starts { hungSince = beat }
        let sample = starts && now - sampledAt > 120
        if sample { sampledAt = now }
        lock.unlock()
        guard starts else { return }
        djLog("main thread: not answering for %.1f s (the window is frozen)%@", gap, sample ? "; sampling it" : "")
        if sample {
            Diag.sampleApp("hang")
            Diag.dumpServerThreads()
        }
    }
}

/// The page's own process answering: a no-op script every 2 s, timed. Over 3 s without an answer is logged as it
/// happens, and how long when it ends. (The page's scripts blocked for over a second are logged from the page too:
/// stallScript.)
@MainActor final class PageWatch {
    private weak var web: WKWebView?
    private var sentAt: Double?, said = false, generation = 0

    init(_ web: WKWebView) {
        self.web = web
        Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.probe() } }
    }

    /// A new page: an answer still owed by the last one doesn't count.
    func reset() { generation += 1; sentAt = nil; said = false }

    private func probe() {
        guard let web, NSApp.isActive else { return }
        let now = CACurrentMediaTime()
        if let s = sentAt {
            if now - s > 3 && !said { said = true; djLog("page: not answering for %.0f s (%@)", now - s, web.url?.path ?? "?") }
            return
        }
        sentAt = now
        let gen = generation
        web.evaluateJavaScript("0") { [weak self] _, _ in
            guard let self, gen == self.generation, let s = self.sentAt else { return }
            let took = CACurrentMediaTime() - s
            if self.said { djLog("page: answering again after %.1f s", took) } else if took > 1 { djLog("page: answered after %.0f ms", took * 1000) }
            self.sentAt = nil; self.said = false
        }
    }

    /// In every page: its scripts held up for over a second (a long task; the page can't be clicked meanwhile).
    static let stallScript = """
    (() => {
      if (window.__pdjStallWatch) return; window.__pdjStallWatch = true;
      let last = performance.now();
      setInterval(() => {
        const now = performance.now(), late = now - last - 500; last = now;
        if (late > 1000 && document.visibilityState === "visible") {
          try { webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `page: scripts held up ~${Math.round(late)} ms (${location.pathname})` }); } catch (_) {}
        }
      }, 500);
    })();
    """
}

// MARK: menus

extension AppDelegate {
    /// The page's process ended (crashed, or macOS ended it for memory): the window would stay blank. Logged, reloaded.
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        djLog("page: its web process ended (%@, the app uses %d MB); reloading", webView.url?.path ?? "?", Diag.footprintMB())
        pageWatch?.reset()
        webView.reload()
    }

    func helpMenuItem() -> NSMenuItem {
        let item = NSMenuItem(), menu = NSMenu(title: "Help")   // (macOS adds its search field: menu items and Settings' rows, AppMenus.swift)
        menu.addItem(withTitle: "Phrase DJ Website", action: #selector(openWebsite), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Keyboard Shortcuts", action: #selector(openKeyboardHelp), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "Save Debug Report to Desktop", action: #selector(saveDebugReport), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Show Logs in Finder", action: #selector(showLogs), keyEquivalent: "").target = self
        item.submenu = menu
        NSApp.helpMenu = menu
        return item
    }

    func debugMenuItem() -> NSMenuItem {
        let item = NSMenuItem(), menu = NSMenu(title: "Debug")
        menu.addItem(withTitle: "Follow Logs in Terminal", action: #selector(followLogs), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Sample the App Now", action: #selector(sampleNow), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Dump Server Threads to Its Log", action: #selector(dumpServer), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "Log Main-Thread Stalls", action: #selector(toggleStalls(_:)), keyEquivalent: "").target = self
        menu.addItem(withTitle: "Freeze the Main Thread for 5 s", action: #selector(simulateHang), keyEquivalent: "").target = self
        item.submenu = menu
        return item
    }

    @objc func showLogs() {
        LogFile.app.flush()
        NSWorkspace.shared.activateFileViewerSelecting([LogFile.app.url])
    }

    @objc func followLogs() {
        let script = Diag.dir.appendingPathComponent("follow-logs.command")
        let body = "#!/bin/sh\nexec tail -n 50 -F '\(LogFile.app.url.path)' '\(LogFile.dir.appendingPathComponent("PhraseDJ-server.log").path)'\n"
        try? body.write(to: script, atomically: true, encoding: .utf8)
        chmod(script.path, 0o755)
        NSWorkspace.shared.open(script)
    }

    @objc func sampleNow() {
        Diag.sampleApp("sample") { url in
            guard let url else { return }
            DispatchQueue.main.async { NSWorkspace.shared.activateFileViewerSelecting([url]) }
        }
    }

    @objc func dumpServer() {
        if !Diag.dumpServerThreads() { djLog("server: no thread dump (no server of this version on %@)", server) }
    }

    @objc func toggleStalls(_ item: NSMenuItem) {
        item.state = item.state == .on ? .off : .on
        Diag.setStallLogging(item.state == .on)
    }

    @objc func simulateHang() {
        djLog("debug: freezing the main thread for 5 s")
        Thread.sleep(forTimeInterval: 5)
    }

    /// The logs, hang samples, crash reports and this Mac's details, zipped onto the Desktop and shown in the Finder.
    @objc func saveDebugReport() {
        djLog("debug report: collecting")
        let devices = listOutputDevices().map { "  \($0.name)\($0.isBluetooth ? " (Bluetooth)" : "")" }.joined(separator: "\n")
        let state = """
        page: \(web.url?.path ?? "none")
        system default output: \(defaultOutputDevice()?.name ?? "?")
        main output chosen: \(mainOutputUID ?? "system default") · headphones: \(cueOutputUID ?? "off")
        output devices:
        \(devices)
        """
        DispatchQueue.global(qos: .userInitiated).async {
            LogFile.app.flush()
            let fm = FileManager.default, stamp = Diag.fileStamp()
            let folder = fm.temporaryDirectory.appendingPathComponent("PhraseDJ-debug-\(stamp)")
            try? fm.createDirectory(at: folder, withIntermediateDirectories: true)
            let since = Date().addingTimeInterval(-14 * 86400)
            let run = { (t: String, a: [String]) in AppDelegate.run(t, a) }
            let info = """
            \(Diag.summary)
            report made \(Date()) · the app uses \(Diag.footprintMB()) MB · thermal \(Diag.thermalName) · uptime \(run("/usr/bin/uptime", []).trimmingCharacters(in: .whitespacesAndNewlines))

            \(state)

            sw_vers:
            \(run("/usr/bin/sw_vers", []))
            processes:
            \(run("/bin/ps", ["-U", String(getuid()), "-o", "pid,ppid,%cpu,%mem,rss,etime,command"]).split(separator: "\n").filter { $0.contains("PID") || $0.contains("PhraseDJ") || $0.contains("phrasedj_server") || $0.contains("separate.py") || $0.contains("autodj") || $0.contains("phras") }.joined(separator: "\n"))

            vm_stat:
            \(run("/usr/bin/vm_stat", []))
            """
            try? info.write(to: folder.appendingPathComponent("system.txt"), atomically: true, encoding: .utf8)
            for name in ["PhraseDJ.log", "PhraseDJ.1.log", "PhraseDJ-server.log", "PhraseDJ-server.1.log"] {
                try? fm.copyItem(at: LogFile.dir.appendingPathComponent(name), to: folder.appendingPathComponent(name))
            }
            for (src, sub) in [(Diag.hangs, "hangs"), (Diag.crashes, "crashes")] {
                let recent = ((try? fm.contentsOfDirectory(at: src, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []).filter {
                    ((try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) >= since
                }
                guard !recent.isEmpty else { continue }
                try? fm.createDirectory(at: folder.appendingPathComponent(sub), withIntermediateDirectories: true)
                for f in recent { try? fm.copyItem(at: f, to: folder.appendingPathComponent(sub).appendingPathComponent(f.lastPathComponent)) }
            }
            let reports = Diag.crashReports(since: since)
            if !reports.isEmpty { try? fm.createDirectory(at: folder.appendingPathComponent("crashes"), withIntermediateDirectories: true) }
            for r in reports { try? fm.copyItem(at: r, to: folder.appendingPathComponent("crashes").appendingPathComponent(r.lastPathComponent)) }
            let zip = fm.homeDirectoryForCurrentUser.appendingPathComponent("Desktop/PhraseDJ-debug-\(stamp).zip")
            _ = run("/usr/bin/ditto", ["-c", "-k", "--keepParent", folder.path, zip.path])
            try? fm.removeItem(at: folder)
            let ok = fm.fileExists(atPath: zip.path)
            djLog(ok ? "debug report: %@" : "debug report: couldn't write %@", zip.path)
            DispatchQueue.main.async {
                let a = NSAlert()
                if ok {
                    a.messageText = "Debug report saved to your Desktop"
                    a.informativeText = "\(zip.lastPathComponent) has Phrase DJ's logs (with song names and file paths), any hang samples and crash reports, and this Mac's model and macOS version. Send it to whoever asked for it."
                    NSWorkspace.shared.activateFileViewerSelecting([zip])
                } else {
                    a.messageText = "The debug report couldn't be saved"
                    a.informativeText = "The logs are in ~/Library/Logs (PhraseDJ.log, PhraseDJ-server.log)."
                }
                a.beginSheetModal(for: self.window)
            }
        }
    }
}
