// The Python server (djay_server.py) gives the app its pages. After a restart of the Mac nothing has started it, and the
// window stayed white: so at launch, if it isn't answering, the app starts it (as Terminal would: under Rosetta, with the
// login shell's PATH for ffmpeg) and opens the page once it answers. The server keeps running after the app quits, as
// one started from Terminal does (it may be separating stems). Its output goes to ~/Library/Logs/PhraseDJ-server.log.
//
// The packaged app (tools/package.sh: Resources/server, Resources/python, Resources/bin, Resources/models) starts its
// own: the bundled Python, natively, with PHRASEDJ_BUNDLE set (config.py: where it writes, its models) and its ffmpeg
// first on PATH; it stops when the app quits, and is started again once if it dies. A server already answering that
// isn't this bundle's is said, not used: a development server on the same port (often one left running) with a button
// that stops it and starts the app's own; another copy of the app's, only said.
import AppKit
import WebKit

@MainActor private var bundledServer: Process?
@MainActor private var bundledRestarts = 0
@MainActor private var quittingServer = false
@MainActor private var pendingServerURL: URL?   // (the page to open once a development server in the way is stopped)

extension AppDelegate {
    static var serverHome: URL {
        ProcessInfo.processInfo.environment["DJAY_HOME"].map { URL(fileURLWithPath: $0) }
            ?? Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    }

    /// The packaged app's Resources, if this is one (its server is inside it).
    static var bundleResources: URL? {
        guard let r = Bundle.main.resourceURL, FileManager.default.fileExists(atPath: r.appendingPathComponent("server/djay_server.py").path) else { return nil }
        return r
    }

    /// Opens `url` once the server answers, starting the server first if it isn't running.
    func loadWhenServerUp(_ url: URL) {
        serverAnswers { [weak self] up, bundle, uid in
            guard let self else { return }
            if up, let uid, uid != Int(getuid()) {
                self.showServerMessage("Another account on this Mac has a Phrase DJ server on this app's port (\(server)). Quit it there, then reopen Phrase DJ.")
                return
            }
            if up, let r = AppDelegate.bundleResources, bundle != r.path {
                if bundle == nil {   // (a development server, often one left running from Terminal: offered to be stopped, not just said)
                    pendingServerURL = url
                    self.showServerMessage("A development Phrase DJ server is already running on this Mac.",
                                           button: ("Stop It and Open Phrase DJ", "server.stopOther"))
                } else {
                    self.showServerMessage("Another copy of Phrase DJ is running its server on this Mac (\(bundle!)). Quit it, then reopen Phrase DJ.")
                }
                return
            }
            if up, AppDelegate.bundleResources == nil {
                // (a development build: the server must be this folder's. One left running from another copy, as another
                // worktree's build, serves that copy's pages and code: it's stopped and this folder's started, at once)
                DispatchQueue.global(qos: .userInitiated).async {
                    let home = AppDelegate.serverFolder()
                    DispatchQueue.main.async { MainActor.assumeIsolated {
                        if let home, !AppDelegate.samePath(home, AppDelegate.serverHome.path) {
                            djLog("server: the one running is from %@, not %@: restarting it", home, AppDelegate.serverHome.path)
                            pendingServerURL = url
                            self.stopOtherServer()
                        } else {
                            self.web.load(URLRequest(url: url))
                        }
                    } }
                }
                return
            }
            if up { self.web.load(URLRequest(url: url)); return }
            self.showServerMessage("Starting the library server…")
            guard self.startServer() else { return }
            self.waitForServer(until: Date().addingTimeInterval(90)) { [weak self] up in
                guard let self else { return }
                if up { self.web.load(URLRequest(url: url)) }
                else { self.showServerMessage("The library server didn't start. See ~/Library/Logs/PhraseDJ-server.log, then View ▸ Reload Page.") }
            }
        }
    }

    /// Whether the server answers, and whose it is (`bundle`: the packaged app's Resources it runs from; nil: a
    /// development server), and which account runs it (`uid`: nil from a server too old to say).
    private func serverAnswers(_ done: @escaping @MainActor (Bool, String?, Int?) -> Void) {
        var req = URLRequest(url: URL(string: "\(server)/api/status")!); req.timeoutInterval = 1.5
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            let ok = (resp as? HTTPURLResponse)?.statusCode == 200
            let json = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let bundle = json?["bundle"] as? String, uid = json?["uid"] as? Int
            DispatchQueue.main.async { MainActor.assumeIsolated { done(ok, bundle, uid) } }
        }.resume()
    }

    private func waitForServer(until deadline: Date, _ done: @escaping @MainActor (Bool) -> Void) {
        serverAnswers { [weak self] up, _, _ in
            if up || Date() > deadline { done(up); return }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { MainActor.assumeIsolated { self?.waitForServer(until: deadline, done) } }
        }
    }

    private func startServer() -> Bool {
        if let r = AppDelegate.bundleResources { return startBundledServer(r) }
        let home = AppDelegate.serverHome
        guard FileManager.default.fileExists(atPath: home.appendingPathComponent("djay_server.py").path) else {
            showServerMessage("Can't find djay_server.py beside the app (\(home.path)).")
            return false
        }
        let logURL = AppDelegate.freshServerLog()
        let p = Process()
        // (x86_64, as from Terminal: the server expects to run under Rosetta and starts the stem separator as arm64 itself)
        p.executableURL = URL(fileURLWithPath: "/usr/bin/arch")
        p.arguments = ["-x86_64", "/bin/zsh", "-lc", "exec python3 djay_server.py --no-open --port \(URL(string: server)?.port ?? 8777)"]
        p.currentDirectoryURL = home
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/usr/local/bin:/opt/homebrew/bin:" + (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin")
        p.environment = env
        if let log = try? FileHandle(forWritingTo: logURL) { p.standardOutput = log; p.standardError = log }
        p.standardInput = FileHandle.nullDevice
        do { try p.run() } catch {
            djLog("server: couldn't start: %@", "\(error)")
            showServerMessage("Couldn't start the library server: \(error.localizedDescription)")
            return false
        }
        djLog("server: started (pid %d)", p.processIdentifier)
        return true
    }

    /// The packaged app's server: its Python, natively, from Resources/server.
    private func startBundledServer(_ r: URL) -> Bool {
        let logURL = AppDelegate.freshServerLog()
        let p = Process()
        p.executableURL = r.appendingPathComponent("python/bin/python3")
        p.arguments = [r.appendingPathComponent("server/djay_server.py").path, "--no-open", "--port", String(URL(string: server)?.port ?? 8777)]   // (this account's port, or PHRASEDJ_SERVER's: a test copy beside a development server)
        p.currentDirectoryURL = r.appendingPathComponent("server")
        var env = ProcessInfo.processInfo.environment
        env["PHRASEDJ_BUNDLE"] = r.path
        env["PATH"] = r.appendingPathComponent("bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONNOUSERSITE"] = "1"; env["PYTHONDONTWRITEBYTECODE"] = "1"   // (nothing from the user's own Python; the bundle stays as signed)
        env.removeValue(forKey: "PYTHONPATH"); env.removeValue(forKey: "PYTHONHOME")
        p.environment = env
        if let log = try? FileHandle(forWritingTo: logURL) { log.seekToEndOfFile(); p.standardOutput = log; p.standardError = log }
        p.standardInput = FileHandle.nullDevice
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async { MainActor.assumeIsolated {
                guard let self, !quittingServer, bundledServer === proc else { return }
                djLog("server: stopped (status %d)", proc.terminationStatus)
                bundledServer = nil
                if bundledRestarts < 1 { bundledRestarts += 1; _ = self.startBundledServer(r) }   // (once: a crash loop isn't hidden)
                else { self.showServerMessage("The library server stopped. See ~/Library/Logs/PhraseDJ-server.log, then reopen Phrase DJ.") }
            } }
        }
        do { try p.run() } catch {
            djLog("server: couldn't start: %@", "\(error)")
            showServerMessage("Couldn't start the library server: \(error.localizedDescription)")
            return false
        }
        bundledServer = p
        djLog("server: started from the app (pid %d)", p.processIdentifier)
        return true
    }

    /// Quitting: the packaged app's server stops with it (a development server keeps running, as before).
    func stopBundledServer() {
        quittingServer = true
        guard let p = bundledServer, p.isRunning else { return }
        p.terminate()
        let until = Date().addingTimeInterval(2)
        while p.isRunning && Date() < until { usleep(20_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }

    /// The development server on this app's port, asked to stop (SIGTERM: as Ctrl+C, its helpers stop too, and a
    /// separation cut short starts again next time), then this app's own started and the page opened. Only a process of
    /// this account's that is djay_server.py is stopped: whatever else holds the port is said, not touched.
    func stopOtherServer() {
        guard let url = pendingServerURL else { return }
        showServerMessage("Stopping the development server…")
        let port = URL(string: server)?.port ?? 8777
        DispatchQueue.global(qos: .userInitiated).async {
            let pids = AppDelegate.run("/usr/sbin/lsof", ["-nP", "-a", "-u", String(getuid()), "-iTCP:\(port)", "-sTCP:LISTEN", "-t"])
                .split(whereSeparator: \.isNewline).compactMap { pid_t($0) }
            let ours = pids.filter { AppDelegate.run("/bin/ps", ["-o", "command=", "-p", String($0)]).contains("djay_server.py") }
            guard !ours.isEmpty, ours.count == pids.count else {
                DispatchQueue.main.async { MainActor.assumeIsolated {
                    self.showServerMessage("Something else is using this app's port (\(port)), so Phrase DJ didn't stop it. Quit it, then reopen Phrase DJ.")
                } }
                return
            }
            for p in ours { djLog("server: stopping the development server (pid %d)", p); kill(p, SIGTERM) }
            let until = Date().addingTimeInterval(8)   // (it may be saving its stem queue)
            while ours.contains(where: { kill($0, 0) == 0 }) && Date() < until { usleep(100_000) }
            for p in ours where kill(p, 0) == 0 { kill(p, SIGKILL) }
            DispatchQueue.main.async { MainActor.assumeIsolated {
                pendingServerURL = nil
                self.loadWhenServerUp(url)
            } }
        }
    }

    /// The folder the server on this app's port runs from (its working directory, which djay_server.py's own is): nil
    /// when it can't be told (not this account's, or not djay_server.py).
    nonisolated static func serverFolder() -> String? {
        let port = URL(string: server)?.port ?? 8777
        let pids = run("/usr/sbin/lsof", ["-nP", "-a", "-u", String(getuid()), "-iTCP:\(port)", "-sTCP:LISTEN", "-t"])
            .split(whereSeparator: \.isNewline).compactMap { pid_t($0) }
        guard let pid = pids.first, run("/bin/ps", ["-o", "command=", "-p", String(pid)]).contains("djay_server.py") else { return nil }
        return run("/usr/sbin/lsof", ["-a", "-p", String(pid), "-d", "cwd", "-Fn"])
            .split(whereSeparator: \.isNewline).first { $0.hasPrefix("n") }.map { String($0.dropFirst()) }
    }

    nonisolated static func samePath(_ a: String, _ b: String) -> Bool {
        URL(fileURLWithPath: a).resolvingSymlinksInPath().standardizedFileURL.path
            == URL(fileURLWithPath: b).resolvingSymlinksInPath().standardizedFileURL.path
    }

    /// The server's log for a new start, the last one's kept as PhraseDJ-server.1.log (it used to be emptied).
    static func freshServerLog() -> URL {
        let log = LogFile(name: "PhraseDJ-server")
        log.startOver()
        FileManager.default.createFile(atPath: log.url.path, contents: nil)
        return log.url
    }

    /// A short command's output (lsof, ps).
    nonisolated static func run(_ tool: String, _ args: [String]) -> String {
        let p = Process(), out = Pipe()
        p.executableURL = URL(fileURLWithPath: tool); p.arguments = args
        p.standardOutput = out; p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return "" }
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return String(decoding: data, as: UTF8.self)
    }

    private func showServerMessage(_ text: String, button: (title: String, cmd: String)? = nil) {
        let esc = { (s: String) in s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;") }
        let btn = button.map { b in
            "<p><button onclick=\"this.disabled=true;window.webkit.messageHandlers.engine.postMessage({cmd:'\(b.cmd)'})\" "
            + "style=\"margin-top:14px;padding:7px 16px;border:0;border-radius:6px;background:#3a7bf0;color:#fff;font:inherit;cursor:pointer\">"
            + "\(esc(b.title))</button></p>"
        } ?? ""
        web.loadHTMLString("<!doctype html><html><body style=\"margin:0;height:100vh;display:flex;align-items:center;justify-content:center;"
                           + "background:#111;color:#bbb;font:15px -apple-system,sans-serif\"><div style=\"text-align:center;max-width:36em;padding:0 16px\">"
                           + "\(esc(text))\(btn)</div></body></html>", baseURL: nil)
    }
}
