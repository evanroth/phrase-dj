// BROADCAST (Twitch): RTMPS through the Mac's own TLS. The ffmpeg here only has the old SecureTransport TLS, which
// connects to Twitch's RTMPS ingest and then stalls; so ffmpeg sends plain RTMP to this relay on 127.0.0.1, and the
// relay carries the bytes to the server over TLS (Network.framework: TLS 1.3, the system's certificates) — what
// stunnel does for RTMPS. RTMPS is RTMP inside TLS, so nothing else changes. Only this Mac can connect to the relay.
import Foundation
import Network

final class RTMPSRelay: @unchecked Sendable {
    let host: String, port: UInt16
    private let queue = DispatchQueue(label: "phrasedj.rtmps")
    private var listener: NWListener?
    private var pairs: [(NWConnection, NWConnection)] = []
    private(set) var localPort: UInt16 = 0
    var failed: ((String) -> Void)?

    init(host: String, port: UInt16) { self.host = host; self.port = port }

    /// Listen on 127.0.0.1 (a free port); returns that port.
    func start() throws -> UInt16 {
        let p = NWParameters.tcp
        p.requiredLocalEndpoint = NWEndpoint.hostPort(host: "127.0.0.1", port: .any)
        let l = try NWListener(using: p)
        let ready = DispatchSemaphore(value: 0)
        l.stateUpdateHandler = { st in if case .ready = st { ready.signal() }; if case .failed = st { ready.signal() } }
        l.newConnectionHandler = { [weak self] c in self?.accept(c) }
        l.start(queue: queue)
        _ = ready.wait(timeout: .now() + 3)
        guard let port = l.port?.rawValue, port > 0 else { l.cancel(); throw NSError(domain: "rtmps", code: 1, userInfo: [NSLocalizedDescriptionKey: "the relay couldn't start"]) }
        listener = l; localPort = port
        return port
    }

    func stop() {
        queue.async {
            self.listener?.cancel(); self.listener = nil
            for (a, b) in self.pairs { a.cancel(); b.cancel() }
            self.pairs = []
        }
    }

    private func accept(_ local: NWConnection) {
        let remote = NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!, using: NWParameters(tls: NWProtocolTLS.Options(), tcp: NWProtocolTCP.Options()))
        pairs.append((local, remote))
        let close: @Sendable (String?) -> Void = { [weak self] why in
            local.cancel(); remote.cancel()
            self?.pairs.removeAll { $0.0 === local }
            if let why { djLog("twitch: relay closed (%@)", why) }
        }
        remote.stateUpdateHandler = { [weak self] st in
            switch st {
            case .ready: djLog("twitch: TLS connection to %@ open", self?.host ?? "?")
            case .failed(let e): close("server: \(e)"); self?.failed?("\(e)")
            case .waiting(let e): djLog("twitch: TLS waiting (%@)", "\(e)")
            default: break
            }
        }
        local.stateUpdateHandler = { st in if case .failed(let e) = st { close("ffmpeg side: \(e)") } }
        local.start(queue: queue); remote.start(queue: queue)
        pump(from: local, to: remote, close)
        pump(from: remote, to: local, close)
    }

    /// Copy one direction until it ends (then both close).
    private func pump(from a: NWConnection, to b: NWConnection, _ close: @escaping @Sendable (String?) -> Void) {
        a.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, err in
            if let data, !data.isEmpty {
                b.send(content: data, completion: .contentProcessed { [weak self] e in
                    if e != nil { close(nil); return }
                    if done { close(nil) } else { self?.pump(from: a, to: b, close) }
                })
            } else if done || err != nil { close(nil) }
            else { self?.pump(from: a, to: b, close) }
        }
    }
}
