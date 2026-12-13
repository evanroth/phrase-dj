// BROADCAST (friends): this Mac serves the live stream itself. Only someone with the link (it carries a random key)
// gets anything; every other address is "not found". It runs only while the friends stream is on.
//   GET /listen/<key>   the listening page (a play button, the show's details, what's playing)
//   GET /live/<key>     the stream: AAC (ADTS) over HTTP, as internet radio sends it (browsers, VLC, phones play it)
//   GET /now/<key>      the show as JSON (whether it's on, details, what's playing, listeners); other Phrase DJs'
//                       "Friends live now" list reads it
// Each listener gets the last ~2 s at once (so it starts quickly), then the stream as it comes. One that can't keep
// up (its unsent audio past ~10 s) is dropped.
import Foundation
import Network
import os

struct ShowInfo: Codable {
    var name = "", location = "", genre = "", website = "", notes = ""
    var nowPlaying = ""
}

final class FriendsServer: CastSink {
    let port: UInt16, key: String
    private let queue: DispatchQueue
    private let since = Date()
    @MainActor var failed: ((String) -> Void)?

    private final class Client: Sendable {
        let conn: NWConnection
        let pending = OSAllocatedUnfairLock(initialState: 0)
        init(_ c: NWConnection) { conn = c }
    }

    struct Counts {
        var listeners = 0, peak = 0, served = 0
    }

    private struct Request {
        let conn: NWConnection
        var head = Data()
    }

    private struct State {
        var maxListeners: Int
        var info = ShowInfo()
        var counts = Counts()
        var listener: NWListener?
        var requests: [ObjectIdentifier: Request] = [:]
        var clients: [ObjectIdentifier: Client] = [:]
        var backlog: [Data] = []   // the last ~2 s of ADTS frames
    }

    // The hub queue orders audio and network callbacks. The UI only reads a snapshot.
    private let state: OSAllocatedUnfairLock<State>
    var counts: Counts { state.withLock { $0.counts } }

    init(port: UInt16, key: String, queue: DispatchQueue, maxListeners: Int) {
        self.port = port; self.key = key; self.queue = queue
        state = OSAllocatedUnfairLock(initialState: State(maxListeners: maxListeners))
    }

    func setMaxListeners(_ max: Int) { queue.async { self.state.withLock { $0.maxListeners = max } } }
    func setInfo(_ info: ShowInfo) { queue.async { self.state.withLock { $0.info = info } } }

    func start() throws {
        let p = NWParameters.tcp
        p.allowLocalEndpointReuse = true
        let l = try NWListener(using: p, on: NWEndpoint.Port(rawValue: port)!)
        l.newConnectionHandler = { [weak self] c in self?.accept(c) }
        l.stateUpdateHandler = { [weak self] st in
            if case .failed(let e) = st {
                djLog("broadcast friends: listener failed %@", "\(e)")
                DispatchQueue.main.async { [weak self] in self?.failed?("\(e)") }
            }
        }
        state.withLock { $0.listener = l }
        l.start(queue: queue)
    }

    func stop() {
        queue.async {
            let old = self.state.withLock { state in
                let old = state
                state.listener = nil; state.requests = [:]; state.clients = [:]; state.counts.listeners = 0
                return old
            }
            old.listener?.cancel()
            for request in old.requests.values { request.conn.cancel() }
            for c in old.clients.values { c.conn.cancel() }
        }
    }

    // MARK: audio in (hub queue)

    func audio(_ p: AACPacket) {
        let f = adts(p.data)
        let clients = state.withLock { state in
            state.backlog.append(f)
            if state.backlog.count > 90 { state.backlog.removeFirst(state.backlog.count - 90) }
            return state.clients.values
        }
        for c in clients { send(c, f) }
    }

    private func send(_ c: Client, _ d: Data) {
        let size = d.count
        let ready = c.pending.withLock { bytes in
            guard bytes <= 240_000 else { return false }   // ~10 s unsent at 192 kbps
            bytes += size
            return true
        }
        guard ready else { drop(c, "too slow"); return }
        c.conn.send(content: d, completion: .contentProcessed { [weak self] e in
            c.pending.withLock { $0 -= size }
            if e != nil { self?.drop(c, nil) }
        })
    }

    private func drop(_ c: Client, _ why: String?) {
        let remaining = state.withLock { state -> Int? in
            guard state.clients.removeValue(forKey: ObjectIdentifier(c)) != nil else { return nil }
            state.counts.listeners = state.clients.count
            return state.counts.listeners
        }
        guard let listeners = remaining else { return }
        c.conn.cancel()
        djLog("broadcast friends: a listener left%@ (%d now)", why.map { " (\($0))" } ?? "", listeners)
    }

    // MARK: requests

    private func accept(_ c: NWConnection) {
        let id = ObjectIdentifier(c)
        let active = state.withLock { state in
            guard state.listener != nil else { return false }
            state.requests[id] = Request(conn: c)
            return true
        }
        guard active else { c.cancel(); return }
        c.start(queue: queue)
        queue.asyncAfter(deadline: .now() + 10) { [weak self, weak c] in
            guard let self, let c else { return }
            if self.state.withLock({ $0.requests.removeValue(forKey: id) }) != nil { c.cancel() }
        }
        readRequest(c)
    }

    private func readRequest(_ c: NWConnection) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 4096) { [weak self] data, _, done, error in
            guard let self else { c.cancel(); return }
            let id = ObjectIdentifier(c)
            let head = self.state.withLock { state -> Data? in
                if let data { state.requests[id]?.head.append(data) }
                return state.requests[id]?.head
            }
            guard let head else { return }   // timed out or stopped
            if let r = head.range(of: Data("\r\n\r\n".utf8)) {
                self.state.withLock { $0.requests[id] = nil }
                self.answer(c, String(decoding: head[..<r.lowerBound], as: UTF8.self))
            } else if error != nil || done || head.count > 8192 {
                self.state.withLock { $0.requests[id] = nil }
                c.cancel()
            } else { self.readRequest(c) }
        }
    }

    private func answer(_ c: NWConnection, _ head: String) {
        let first = head.split(separator: "\r\n", maxSplits: 1).first.map(String.init) ?? ""
        let parts = first.split(separator: " ")
        guard parts.count >= 2, parts[0] == "GET" || parts[0] == "HEAD" else { reply(c, 405, "text/plain", Data("no".utf8)); return }
        let path = String(parts[1].split(separator: "?").first ?? "")
        let seg = path.split(separator: "/").map(String.init)
        guard seg.count == 2, seg[1] == key else { reply(c, 404, "text/plain", Data("not found".utf8)); return }
        switch seg[0] {
        case "listen": reply(c, 200, "text/html; charset=utf-8", Data(FriendsServer.page.utf8))
        case "now": reply(c, 200, "application/json", nowJSON())
        case "live":
            if parts[0] == "HEAD" { reply(c, 200, "audio/aac", Data()); return }
            let cl = Client(c)
            let stream = state.withLock { state -> (String, Int, [Data])? in
                guard state.clients.count < state.maxListeners else { return nil }
                state.clients[ObjectIdentifier(cl)] = cl
                state.counts.listeners = state.clients.count
                state.counts.peak = max(state.counts.peak, state.clients.count)
                state.counts.served += 1
                return (state.info.name, state.clients.count, state.backlog)
            }
            guard let (name, listeners, backlog) = stream else { reply(c, 503, "text/plain", Data("full".utf8)); return }
            let h = "HTTP/1.1 200 OK\r\nContent-Type: audio/aac\r\nCache-Control: no-cache, no-store\r\nAccess-Control-Allow-Origin: *\r\n"
                + "icy-name: \(name.isEmpty ? "Phrase DJ" : String(name.prefix(80)).replacingOccurrences(of: "\r", with: "").replacingOccurrences(of: "\n", with: " "))\r\nConnection: close\r\n\r\n"
            djLog("broadcast friends: a listener joined (%d now)", listeners)
            c.stateUpdateHandler = { [weak self, weak cl] st in
                guard let self, let cl else { return }
                switch st { case .failed, .cancelled: self.drop(cl, nil); default: break }
            }
            send(cl, Data(h.utf8))
            for f in backlog { send(cl, f) }
        default: reply(c, 404, "text/plain", Data("not found".utf8))
        }
    }

    private func nowJSON() -> Data {
        let (info, listeners) = state.withLock { ($0.info, $0.counts.listeners) }
        var d: [String: Any] = ["live": true, "listeners": listeners, "since": since.timeIntervalSince1970, "app": "Phrase DJ"]
        d["name"] = info.name; d["location"] = info.location; d["genre"] = info.genre; d["website"] = info.website
        d["notes"] = info.notes; d["nowPlaying"] = info.nowPlaying
        return (try? JSONSerialization.data(withJSONObject: d)) ?? Data("{}".utf8)
    }

    private func reply(_ c: NWConnection, _ code: Int, _ type: String, _ body: Data) {
        let text = [200: "OK", 404: "Not Found", 405: "Method Not Allowed", 503: "Service Unavailable"][code] ?? "Error"
        var d = Data("HTTP/1.1 \(code) \(text)\r\nContent-Type: \(type)\r\nContent-Length: \(body.count)\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n".utf8)
        d.append(body)
        c.send(content: d, completion: .contentProcessed { _ in c.cancel() })
    }

    /// The page a friend opens: plays the stream, shows the show (from /now, refreshed), reconnects if it drops.
    static let page = """
    <!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Live</title>
    <style>
    :root { --bg: #0f1216; --panel: #171b21; --ink: #eceff4; --muted: #8d95a3; --line: #2a3039; --live: #e66767; color-scheme: dark; }
    * { box-sizing: border-box; }
    body { margin: 0; min-height: 100vh; background: var(--bg); color: var(--ink); font: 15px/1.45 -apple-system, "Helvetica Neue", Arial, sans-serif; display: grid; place-items: center; padding: 16px; }
    .card { width: min(440px, 100%); background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 22px; display: flex; flex-direction: column; gap: 14px; }
    .st { font: 600 11px ui-monospace, Menlo, monospace; letter-spacing: .1em; color: var(--muted); }
    .st.on { color: var(--live); }
    h1 { margin: 0; font-size: 24px; line-height: 1.2; overflow-wrap: anywhere; }
    .meta { color: var(--muted); overflow-wrap: anywhere; }
    .now { border-top: 1px solid var(--line); padding-top: 12px; min-height: 3.2em; overflow-wrap: anywhere; }
    .now small { display: block; font: 600 10.5px ui-monospace, Menlo, monospace; letter-spacing: .1em; color: var(--muted); }
    button { font-weight: 600; font-size: 16px; font-family: inherit; height: 54px; border-radius: 27px; border: 0; background: var(--ink); color: var(--bg); cursor: pointer; }
    button.playing { background: var(--live); color: #fff; }
    .notes { white-space: pre-wrap; color: var(--ink); opacity: .85; overflow-wrap: anywhere; }
    a { color: #7fb2ff; overflow-wrap: anywhere; }
    .foot { font-size: 12px; color: var(--muted); }
    </style></head><body>
    <div class="card">
      <div class="st" id="st">CONNECTING…</div>
      <h1 id="name">Live</h1>
      <div class="meta" id="meta"></div>
      <button type="button" id="play">▶ Listen</button>
      <div class="now"><small>NOW PLAYING</small><span id="now">–</span></div>
      <div class="notes" id="notes"></div>
      <div id="web"></div>
      <div class="foot" id="foot">Streaming from Phrase DJ</div>
    </div>
    <script>
    const $ = id => document.getElementById(id), K = location.pathname.split("/")[2];
    const au = new Audio(); au.preload = "none";
    let want = false, retry = 0;
    function show(d) {
      $("st").textContent = d ? "● LIVE" + (d.listeners ? " · " + d.listeners + " listening" : "") : "OFF AIR";
      $("st").className = "st" + (d ? " on" : "");
      if (!d) return;
      $("name").textContent = d.name || "Live"; document.title = (d.name || "Live") + " · live";
      $("meta").textContent = [d.genre, d.location].filter(Boolean).join(" · ");
      $("now").textContent = d.nowPlaying || "–";
      $("notes").textContent = d.notes || "";
      $("web").textContent = "";
      if (/^https?:\\/\\//i.test(d.website || "")) { const a = document.createElement("a"); a.href = d.website; a.textContent = d.website; a.target = "_blank"; a.rel = "noopener"; $("web").append(a); }
    }
    async function poll() { try { const r = await fetch("/now/" + K, { cache: "no-store" }); show(r.ok ? await r.json() : null); } catch (_) { show(null); } }
    poll(); setInterval(poll, 10000);
    function start() { au.src = "/live/" + K + "?t=" + Date.now(); au.play().catch(() => {}); }
    $("play").onclick = () => {
      want = !want;
      if (want) { start(); $("play").textContent = "■ Stop"; $("play").className = "playing"; }
      else { au.pause(); au.removeAttribute("src"); au.load(); $("play").textContent = "▶ Listen"; $("play").className = ""; }
    };
    for (const ev of ["error", "ended"]) au.addEventListener(ev, () => { if (want) { clearTimeout(retry); retry = setTimeout(start, 3000); } });
    </script></body></html>
    """
}
