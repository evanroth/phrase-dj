// The app starts its Python server if needed and waits for it before opening the page. It stops its server on quit
// (a separation cut short starts again next time) and is started again once if it dies; one started elsewhere, as by
// tools/dev.sh or Terminal, is left alone. Its output goes to ~/Library/Logs/PhraseDJ-server.log.
//
// The packaged app (tools/package.sh: Resources/server, Resources/python, Resources/bin, Resources/models) starts its
// own: the bundled Python, natively, with PHRASEDJ_BUNDLE set (config.py: where it writes, its models) and its ffmpeg
// first on PATH. A server already answering that isn't this bundle's is said, not used: a development server on the
// same port (often one left running) with a button that stops it and starts the app's own; another copy of the app's,
// only said.
import AppKit
import WebKit

private let serverScript = "phrasedj_server.py"

@MainActor private var ownServer: Process?   // (the server this app started: it stops when the app quits)
@MainActor private var ownRestarts = 0
@MainActor private var quittingServer = false
@MainActor private var pendingServerURL: URL?   // (the page to open once a development server in the way is stopped)

extension AppDelegate {
    nonisolated static var serverHome: URL {
        ProcessInfo.processInfo.environment["PHRASEDJ_HOME"].map { URL(fileURLWithPath: $0) }
            ?? Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    }

    /// The packaged app's Resources, if this is one (its server is inside it).
    nonisolated static var bundleResources: URL? {
        guard let r = Bundle.main.resourceURL, FileManager.default.fileExists(atPath: r.appendingPathComponent("server/\(serverScript)").path) else { return nil }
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
            guard self.startServer() else { return }
            self.showStartup()
            self.waitForServer(until: Date().addingTimeInterval(90)) { [weak self] up in
                guard let self else { return }
                if up { self.web.load(URLRequest(url: url)) }
                else { self.showServerMessage("The library server didn't start. See ~/Library/Logs/PhraseDJ-server.log, then View ▸ Reload Page.") }
            }
        }
    }

    /// Whether the server answers, and whose it is (`bundle`: the packaged app's Resources it runs from; nil: a
    /// development server), and which account runs it (`uid`: nil from a server too old to say).
    private func serverAnswers(_ done: @escaping @MainActor @Sendable (Bool, String?, Int?) -> Void) {
        var req = URLRequest(url: URL(string: "\(server)/api/status")!); req.timeoutInterval = 1.5
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            let ok = (resp as? HTTPURLResponse)?.statusCode == 200
            let json = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let bundle = json?["bundle"] as? String, uid = json?["uid"] as? Int
            DispatchQueue.main.async { MainActor.assumeIsolated { done(ok, bundle, uid) } }
        }.resume()
    }

    private func waitForServer(until deadline: Date, _ done: @escaping @MainActor @Sendable (Bool) -> Void) {
        serverAnswers { [weak self] up, _, _ in
            if up || Date() > deadline { done(up); return }
            if let pid = ownServer?.processIdentifier { self?.updateStartup(pid) }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { MainActor.assumeIsolated { self?.waitForServer(until: deadline, done) } }
        }
    }

    // Only a cold launch waits here. A running server goes straight to the decks.
    private func showStartup() {
        web.loadHTMLString("""
        <!doctype html><meta charset="utf-8"><title>Starting Phrase DJ</title>
        <style>
          body { margin:0; min-height:100vh; display:grid; place-items:center; background:#101615; color:#e3eee9;
                 font:14px/1.85 ui-monospace,Menlo,monospace }
          main { width:min(66ch,90vw) }
          .boot-title { display:flex; align-items:baseline; gap:1em; padding-bottom:12px; margin-bottom:16px;
                   border-bottom:1px solid #34443e; color:#9aafa7; font-size:12px }
          strong { font-size:18px; color:#e3eee9; margin-right:auto }
          b { color:#77e8aa; font-weight:500; white-space:pre }
          .warn { color:#ffd180 }
          time { color:#9ed3ff; font-variant-numeric:tabular-nums }
          footer { margin-top:12px; color:#9aafa7 }
          @media (prefers-reduced-motion:no-preference) { i { animation:pulse 1s steps(2) infinite } }
          @keyframes pulse { 50% { opacity:0 } }
        </style>
        <main>
          <div class="boot-title"><strong>Phrase DJ</strong><span id="version"></span><time></time></div>
          <div><b>[  OK  ]</b> Started library process <span id="pid"></span></div>
          <div id="steps" role="log"></div>
          <footer>Waiting for localhost:\(serverPort) <b><i>▌</i></b></footer>
        </main>
        <script>
          document.getElementById("version").textContent = \(jsonText(Diag.version) ?? "''");
          document.getElementById("pid").textContent = \(ownServer?.processIdentifier ?? 0);
          const clock = document.querySelector("time"), steps = document.getElementById("steps");
          setInterval(() => clock.textContent = (performance.now() / 1000).toFixed(1) + " s", 100);
          function boot(pid, lines) {
            const id = document.getElementById("pid");
            if (id.textContent !== String(pid)) { id.textContent = pid; delete steps.dataset.count; }
            if (steps.dataset.count === String(lines.length)) return;
            steps.replaceChildren();
            steps.dataset.count = lines.length;
            for (let n = 0; n < lines.length; n++) {
              const row = document.createElement("div"), status = document.createElement("b");
              const prev = steps.lastElementChild?.firstChild;
              const warning = lines[n].startsWith("Warning: ");
              if (warning) steps.lastElementChild?.remove();
              else if (prev && !prev.className) prev.textContent = "[  OK  ]";
              if (warning) {
                status.className = "warn"; status.textContent = "[ WARN ]";
              } else status.textContent = "[ .... ]";
              row.append(status, " " + lines[n].replace(/^Warning: /, "")); steps.append(row);
            }
          }
        </script>
        """, baseURL: nil)
    }

    // Read a bounded prefix off the main thread, alongside the existing readiness checks.
    private func updateStartup(_ pid: pid_t) {
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let file = try? FileHandle(forReadingFrom: LogFile.dir.appendingPathComponent("PhraseDJ-server.log")) else { return }
            defer { try? file.close() }
            guard let data = try? file.read(upToCount: 8192) else { return }
            let prefix = "boot[\(pid)] "
            let lines = String(decoding: data, as: UTF8.self).components(separatedBy: "\n").dropLast().compactMap { line -> String? in
                let message = line.dropFirst(24)   // server_log.stamp()
                return message.hasPrefix(prefix) ? String(message.dropFirst(prefix.count)) : nil
            }
            guard !lines.isEmpty else { return }
            DispatchQueue.main.async { [weak self] in
                guard ownServer?.processIdentifier == pid, let web = self?.web, web.url?.scheme == "about" else { return }
                web.callAsyncJavaScript("window.boot?.(pid, lines)", arguments: ["pid": pid, "lines": lines], in: nil, in: .page, completionHandler: nil)
            }
        }
    }

    /// Use the bundled Python or the same native Python as tools/dev.sh.
    private func startServer() -> Bool {
        let p = Process()
        var env = ProcessInfo.processInfo.environment
        if let r = AppDelegate.bundleResources {
            p.executableURL = r.appendingPathComponent("python/bin/python3")
            p.currentDirectoryURL = r.appendingPathComponent("server")
            env["PHRASEDJ_BUNDLE"] = r.path
            env["PATH"] = r.appendingPathComponent("bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin"
            env["PYTHONNOUSERSITE"] = "1"; env["PYTHONDONTWRITEBYTECODE"] = "1"   // (nothing from the user's own Python; the bundle stays as signed)
            env.removeValue(forKey: "PYTHONPATH"); env.removeValue(forKey: "PYTHONHOME")
        } else {
            let home = AppDelegate.serverHome
            let python = home.appendingPathComponent("phrasing/.venv/bin/python")
            guard FileManager.default.isExecutableFile(atPath: python.path),
                  FileManager.default.fileExists(atPath: home.appendingPathComponent(serverScript).path) else {
                djLog("server: missing %@ or %@", serverScript, python.path)
                showServerMessage("The development files are missing. Run make build in \(home.path), then reopen Phrase DJ.")
                return false
            }
            p.executableURL = python
            p.currentDirectoryURL = home
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin")
        }
        p.arguments = [serverScript, "--no-open", "--port", String(serverPort)]
        p.environment = env
        if let log = try? FileHandle(forWritingTo: AppDelegate.freshServerLog()) { log.seekToEndOfFile(); p.standardOutput = log; p.standardError = log }
        p.standardInput = FileHandle.nullDevice
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async { [weak self] in MainActor.assumeIsolated {
                guard let self, !quittingServer, ownServer === proc else { return }
                djLog("server: stopped (status %d)", proc.terminationStatus)
                ownServer = nil
                if ownRestarts < 1 { ownRestarts += 1; _ = self.startServer() }   // (once: a crash loop isn't hidden)
                else { self.showServerMessage("The library server stopped. See ~/Library/Logs/PhraseDJ-server.log, then reopen Phrase DJ.") }
            } }
        }
        do { try p.run() } catch {
            djLog("server: couldn't start: %@", "\(error)")
            showServerMessage("Couldn't start the library server: \(error.localizedDescription)")
            return false
        }
        ownServer = p
        djLog("server: started from the app (pid %d)", p.processIdentifier)
        return true
    }

    /// Quitting: the server the app started stops with it (one started elsewhere, as by tools/dev.sh, keeps running).
    func stopOwnServer() {
        quittingServer = true
        guard let p = ownServer, p.isRunning else { return }
        p.terminate()
        let until = Date().addingTimeInterval(2)
        while p.isRunning && Date() < until { usleep(20_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }

    /// The development server on this app's port, asked to stop (SIGTERM: as Ctrl+C, its helpers stop too, and a
    /// separation cut short starts again next time), then this app's own started and the page opened. Only a process of
    /// this account's that is phrasedj_server.py is stopped: whatever else holds the port is said, not touched.
    func stopOtherServer() {
        guard let url = pendingServerURL else { return }
        showServerMessage("Stopping the development server…")
        let port = serverPort
        DispatchQueue.global(qos: .userInitiated).async {
            let pids = AppDelegate.listeningPIDs()
            let ours = pids.filter { AppDelegate.isServer($0) }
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

    /// The folder the server on this app's port runs from (its working directory, which phrasedj_server.py's own is): nil
    /// when it can't be told (not this account's, or not phrasedj_server.py).
    nonisolated static func serverFolder() -> String? {
        guard let pid = listeningPIDs().first, isServer(pid) else { return nil }
        return run("/usr/sbin/lsof", ["-a", "-p", String(pid), "-d", "cwd", "-Fn"])
            .split(whereSeparator: \.isNewline).first { $0.hasPrefix("n") }.map { String($0.dropFirst()) }
    }

    /// This account's processes listening on the server's port.
    nonisolated static func listeningPIDs() -> [pid_t] {
        run("/usr/sbin/lsof", ["-nP", "-a", "-u", String(getuid()), "-iTCP:\(serverPort)", "-sTCP:LISTEN", "-t"])
            .split(whereSeparator: \.isNewline).compactMap { pid_t($0) }
    }

    /// Whether process `pid` is a phrasedj_server.py.
    nonisolated static func isServer(_ pid: pid_t) -> Bool {
        run("/bin/ps", ["-o", "command=", "-p", String(pid)]).contains(serverScript)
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
