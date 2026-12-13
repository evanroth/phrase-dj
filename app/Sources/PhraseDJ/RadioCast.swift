// BROADCAST (internet radio): the broadcast's AAC, live to a radio station's DJ input (Icecast's source protocol, as
// BUTT and Mixxx send it): one HTTP PUT whose body never ends, over TLS when the station has it (Stuy Radio:
// stuyradio.org:8006). The show's details go along as Ice-* headers. What's playing is sent as a metadata update on a
// second, short connection (Icecast's /admin/metadata, which Liquidsoap's DJ input also takes). If the connection
// drops, it reconnects every 5 s; a refused password or a station that's busy ends it with a message instead.
import Foundation
import Network
import os

final class RadioCast: CastSink, @unchecked Sendable {
    /// Where to send. The password isn't here: it's in the Keychain (BroadcastUI.swift).
    struct Server: Codable, Equatable {
        var host = "", port = 8000, mount = "/live", user = "source", tls = false
        static let stuyRadio = Server(host: "stuyradio.org", port: 8006, mount: "/live", user: "source", tls: true)
        var path: String { mount.hasPrefix("/") ? mount : "/" + mount }
    }

    let server: Server
    private let password: String
    private let q: DispatchQueue                     // the hub's queue: audio() comes on it, and everything here runs on it
    private var conn: NWConnection?
    private var response = Data()                    // partial status line for the current connection, on q
    private var streaming = false, stopping = false
    private var pending = 0                          // bytes handed to the connection, not sent yet
    private var retry: DispatchWorkItem?
    private var info = ShowInfo(), sentTitle = ""
    private var rate: [(Date, Int)] = []
    struct Progress {
        var status = "Connecting…", error: String?
        var reconnects = 0, kbps = 0, startedAt = Date()
        var ended = false   // the station said no (the app then turns it off, keeping `error`)
    }
    private let progress = OSAllocatedUnfairLock(initialState: Progress())
    var snapshot: Progress { progress.withLock { $0 } }
    @MainActor var changed: (() -> Void)?

    init(server: Server, password: String, queue: DispatchQueue) {
        self.server = server; self.password = password; q = queue
    }

    func start(_ i: ShowInfo) { q.async { self.info = i; self.connect() } }

    func stop() {
        q.async {
            self.stopping = true
            self.retry?.cancel(); self.retry = nil
            self.conn?.cancel(); self.conn = nil; self.streaming = false
            djLog("radio: off (%d reconnects)", self.snapshot.reconnects)
        }
    }

    /// The show's details and what's playing (main thread → here). A new song goes to the station at once.
    func setInfo(_ i: ShowInfo) {
        q.async {
            self.info = i
            if self.streaming && i.nowPlaying != self.sentTitle { self.sendTitle() }
        }
    }

    // MARK: the stream

    private var params: NWParameters {
        let tcp = NWProtocolTCP.Options()
        tcp.enableKeepalive = true; tcp.connectionTimeout = 10
        return server.tls ? NWParameters(tls: NWProtocolTLS.Options(), tcp: tcp) : NWParameters(tls: nil, tcp: tcp)
    }

    private var auth: String { "Basic " + Data("\(server.user):\(password)".utf8).base64EncodedString() }

    private func connect() {
        guard !stopping, let port = NWEndpoint.Port(rawValue: UInt16(clamping: server.port)) else { return }
        set { $0.status = $0.reconnects == 0 ? "Connecting…" : "Reconnecting…" }
        let c = NWConnection(host: NWEndpoint.Host(server.host), port: port, using: params)
        conn = c; streaming = false; pending = 0
        c.stateUpdateHandler = { [weak self, weak c] st in
            guard let self, let c, c === self.conn else { return }
            switch st {
            case .ready: self.ask(c)
            case .failed(let e), .waiting(let e): self.lost("\(e.localizedDescription)")
            default: break
            }
        }
        c.start(queue: q)
    }

    /// The PUT, then the station's answer: 100 or 200 means go, anything else says why not.
    private func ask(_ c: NWConnection) {
        let one = { (s: String) in String(s.replacingOccurrences(of: "\r", with: "").replacingOccurrences(of: "\n", with: " ").prefix(200)) }
        let v = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "dev"
        var h = "PUT \(server.path) HTTP/1.1\r\nHost: \(server.host):\(server.port)\r\nAuthorization: \(auth)\r\n"
        h += "User-Agent: Phrase DJ/\(v)\r\nContent-Type: audio/aac\r\nExpect: 100-continue\r\nIce-Public: 0\r\n"
        h += "Ice-Name: \(one(info.name.isEmpty ? "Phrase DJ" : info.name))\r\nIce-Audio-Info: bitrate=192;channels=2;samplerate=44100\r\n"
        if !info.genre.isEmpty { h += "Ice-Genre: \(one(info.genre))\r\n" }
        if !info.website.isEmpty { h += "Ice-Url: \(one(info.website))\r\n" }
        if !info.location.isEmpty { h += "Ice-Description: \(one(info.location))\r\n" }
        c.send(content: Data((h + "\r\n").utf8), completion: .contentProcessed { _ in })
        response.removeAll(keepingCapacity: true)
        readResponse(c)
    }

    private func readResponse(_ c: NWConnection) {
        c.receive(minimumIncompleteLength: 1, maximumLength: 2048) { [weak self] d, _, done, e in
            guard let self, c === self.conn else { return }
            if let d { self.response.append(d) }
            guard let end = self.response.range(of: Data("\r\n".utf8)) else {
                if e != nil || done || self.response.count > 4096 { self.lost("the station closed the connection") }
                else { self.readResponse(c) }
                return
            }
            let line = String(decoding: self.response[..<end.lowerBound], as: UTF8.self)
            let code = Int(line.split(separator: " ").dropFirst().first ?? "") ?? 0
            switch code {
            case 100, 200: self.onAir()
            case 401: self.refused("The station refused the user or password")
            case 403, 409: self.refused("The station is busy: someone else is live on it")
            case 404: self.refused("The station has no mount \(self.server.path)")
            default: self.lost("the station answered \(line.isEmpty ? "nothing" : line)")
            }
        }
    }

    private func onAir() {
        streaming = true; sentTitle = ""
        djLog("radio: live on %@:%d%@%@", server.host, server.port, server.path, server.tls ? " (TLS)" : "")
        set {
            $0.status = "Live"; $0.error = nil
            if $0.reconnects == 0 { $0.startedAt = Date() }
        }
        if !info.nowPlaying.isEmpty { sendTitle() }
    }

    func audio(_ p: AACPacket) {
        guard streaming, let c = conn else { return }
        if pending > 240_000 { lost("the connection can't keep up"); return }     // ~10 s unsent at 192 kbps
        let d = adts(p.data)
        let size = d.count
        pending += size
        c.send(content: d, completion: .contentProcessed { [weak self] e in
            guard let self, c === self.conn else { return }
            self.pending -= size
            if let e { self.lost(e.localizedDescription) }
        })
        let now = Date()
        rate.append((now, d.count)); rate.removeAll { now.timeIntervalSince($0.0) > 5 }
        if let first = rate.first {
            let kbps = Int(Double(rate.reduce(0) { $0 + $1.1 }) * 8 / 1000 / max(1, now.timeIntervalSince(first.0)))
            progress.withLock { $0.kbps = kbps }
        }
    }

    /// The connection went: try again in 5 s.
    private func lost(_ why: String) {
        guard !stopping else { return }
        conn?.cancel(); conn = nil; streaming = false
        djLog("radio: lost (%@), reconnecting", why)
        set {
            $0.reconnects += 1
            $0.error = "Lost the station (\(why)): trying again"
            $0.status = "Reconnecting…"
        }
        let w = DispatchWorkItem { [weak self] in self?.connect() }
        retry = w; q.asyncAfter(deadline: .now() + 5, execute: w)
    }

    /// The station said no: no point trying again until something changes.
    private func refused(_ why: String) {
        conn?.cancel(); conn = nil; streaming = false
        djLog("radio: %@", why)
        set { $0.error = why; $0.ended = true; $0.status = "Off" }
    }

    private func set(_ update: @Sendable (inout Progress) -> Void) {
        progress.withLock(update)
        DispatchQueue.main.async { self.changed?() }
    }

    // MARK: what's playing

    private func sendTitle() {
        let song = info.nowPlaying
        sentTitle = song
        guard let port = NWEndpoint.Port(rawValue: UInt16(clamping: server.port)) else { return }
        var ok = CharacterSet.alphanumerics; ok.insert(charactersIn: "-._~")
        let enc = { (s: String) in s.addingPercentEncoding(withAllowedCharacters: ok) ?? "" }
        let req = "GET /admin/metadata?mode=updinfo&mount=\(enc(server.path))&song=\(enc(song))&title=\(enc(song)) HTTP/1.0\r\n"
            + "Host: \(server.host):\(server.port)\r\nAuthorization: \(auth)\r\nUser-Agent: Phrase DJ\r\n\r\n"
        let c = NWConnection(host: NWEndpoint.Host(server.host), port: port, using: params)
        c.stateUpdateHandler = { st in
            switch st {
            case .ready:
                c.send(content: Data(req.utf8), completion: .contentProcessed { _ in
                    c.receive(minimumIncompleteLength: 1, maximumLength: 512) { _, _, _, _ in c.cancel() }
                })
            case .failed, .waiting: c.cancel()
            default: break
            }
        }
        c.start(queue: q)
        q.asyncAfter(deadline: .now() + 10) { c.cancel() }
    }
}
