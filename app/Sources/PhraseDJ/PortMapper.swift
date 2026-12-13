// BROADCAST (friends): opening a port on the home router so friends outside can reach the stream on this Mac.
// Tries UPnP (most home routers) and then NAT-PMP / PCP (Apple and some others). Each mapping is leased for an
// hour and renewed while it's on; it's removed when the stream stops (a crash leaves it to run out).
import Darwin
import Foundation
import os

struct PortMapping {
    var method = ""                 // "UPnP" / "NAT-PMP"
    var externalIP: String?         // the router's address on the internet (as the router sees it)
    var error: String?
    var controlURL: URL?, service = ""   // UPnP: where to renew / remove it
    var gateway: String?            // NAT-PMP: the router
}

enum PortMapper {
    /// Open `port` (TCP) on the router to this Mac's same port. Blocking: call off the main thread.
    static func open(port: UInt16) -> PortMapping {
        let u = upnp(port: port)
        if let u, u.error == nil { return u }
        if let gw = defaultGateway() {
            var n = natpmp(gateway: gw, port: port, lifetime: 3600)
            if n.error == nil { return n }
            n.error = [u?.error ?? "no UPnP router found", n.error].compactMap { $0 }.joined(separator: "; ")
            return n
        }
        return u ?? PortMapping(error: "no router found")
    }

    static func remove(_ m: PortMapping, port: UInt16) {
        if let c = m.controlURL {
            _ = soap(c, m.service, "DeletePortMapping", "<NewRemoteHost></NewRemoteHost><NewExternalPort>\(port)</NewExternalPort><NewProtocol>TCP</NewProtocol>")
        } else if let gw = m.gateway { _ = natpmp(gateway: gw, port: port, lifetime: 0) }
    }

    // MARK: UPnP

    private static func upnp(port: UInt16) -> PortMapping? {
        guard let loc = ssdp() else { return nil }
        guard let (data, _) = fetch(URLRequest(url: loc, timeoutInterval: 3)), let xml = String(data: data, encoding: .utf8) else {
            return PortMapping(method: "UPnP", error: "the router didn't describe itself")
        }
        // the WAN connection service and its control URL
        var found: (String, String)?
        for st in ["urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANIPConnection:1", "urn:schemas-upnp-org:service:WANPPPConnection:1"] {
            guard let r = xml.range(of: "<serviceType>\(st)</serviceType>") else { continue }
            let rest = xml[r.upperBound...]
            if let a = rest.range(of: "<controlURL>"), let b = rest.range(of: "</controlURL>"), a.upperBound < b.lowerBound {
                found = (st, String(rest[a.upperBound..<b.lowerBound]).trimmingCharacters(in: .whitespaces)); break
            }
        }
        guard let (service, path) = found, let ctl = URL(string: path, relativeTo: loc)?.absoluteURL else {
            return PortMapping(method: "UPnP", error: "the router doesn't allow port mapping (UPnP)")
        }
        guard let me = localAddress(towards: loc.host ?? "") else { return PortMapping(method: "UPnP", error: "no local address") }
        var m = PortMapping(method: "UPnP", controlURL: ctl, service: service)
        for lease in [3600, 0] {   // (some routers only take permanent ones)
            let r = soap(ctl, service, "AddPortMapping", "<NewRemoteHost></NewRemoteHost><NewExternalPort>\(port)</NewExternalPort><NewProtocol>TCP</NewProtocol>"
                         + "<NewInternalPort>\(port)</NewInternalPort><NewInternalClient>\(me)</NewInternalClient><NewEnabled>1</NewEnabled>"
                         + "<NewPortMappingDescription>Phrase DJ broadcast</NewPortMappingDescription><NewLeaseDuration>\(lease)</NewLeaseDuration>")
            if r.ok { m.error = nil; break }
            m.error = "the router refused the port (\(r.fault ?? "error"))"
        }
        if m.error == nil {
            let r = soap(ctl, service, "GetExternalIPAddress", "")
            if r.ok, let a = r.body.range(of: "<NewExternalIPAddress>"), let b = r.body.range(of: "</NewExternalIPAddress>") {
                m.externalIP = String(r.body[a.upperBound..<b.lowerBound])
            }
        }
        return m
    }

    /// Find the router (an Internet Gateway Device) on the local network: its description's URL.
    private static func ssdp() -> URL? {
        let s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard s >= 0 else { return nil }
        defer { Darwin.close(s) }
        var tv = timeval(tv_sec: 0, tv_usec: 300_000)
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        var to = sockaddr_in(); to.sin_family = sa_family_t(AF_INET); to.sin_port = in_port_t(1900).bigEndian
        inet_pton(AF_INET, "239.255.255.250", &to.sin_addr)
        let deadline = Date().addingTimeInterval(2.5)
        for st in ["urn:schemas-upnp-org:device:InternetGatewayDevice:1", "urn:schemas-upnp-org:service:WANIPConnection:1", "urn:schemas-upnp-org:device:InternetGatewayDevice:2"] {
            let msg = "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\nST: \(st)\r\n\r\n"
            _ = msg.withCString { p in withUnsafePointer(to: &to) { a in a.withMemoryRebound(to: sockaddr.self, capacity: 1) { sendto(s, p, strlen(p), 0, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } } }
        }
        var buf = [UInt8](repeating: 0, count: 2048)
        while Date() < deadline {
            let n = recv(s, &buf, buf.count, 0)
            guard n > 0, let text = String(bytes: buf[0..<n], encoding: .utf8) else { continue }
            for line in text.components(separatedBy: "\r\n") where line.lowercased().hasPrefix("location:") {
                if let u = URL(string: line.dropFirst(9).trimmingCharacters(in: .whitespaces)) { return u }
            }
        }
        return nil
    }

    private static func soap(_ url: URL, _ service: String, _ action: String, _ args: String) -> (ok: Bool, body: String, fault: String?) {
        var r = URLRequest(url: url, timeoutInterval: 4)
        r.httpMethod = "POST"
        r.setValue("text/xml; charset=\"utf-8\"", forHTTPHeaderField: "Content-Type")
        r.setValue("\"\(service)#\(action)\"", forHTTPHeaderField: "SOAPAction")
        r.httpBody = ("<?xml version=\"1.0\"?><s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\">"
                      + "<s:Body><u:\(action) xmlns:u=\"\(service)\">\(args)</u:\(action)></s:Body></s:Envelope>").data(using: .utf8)
        guard let (data, resp) = fetch(r) else { return (false, "", "no answer") }
        let body = String(data: data, encoding: .utf8) ?? ""
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        var fault: String?
        if code != 200 {
            if let a = body.range(of: "<errorDescription>"), let b = body.range(of: "</errorDescription>") { fault = String(body[a.upperBound..<b.lowerBound]) }
            else { fault = "HTTP \(code)" }
        }
        return (code == 200, body, fault)
    }

    static func publicAddress() -> String? {
        let request = URLRequest(url: URL(string: "https://api.ipify.org")!, timeoutInterval: 5)
        guard let (data, response) = fetch(request), (response as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func fetch(_ r: URLRequest) -> (Data, URLResponse)? {
        let sem = DispatchSemaphore(value: 0)
        let result = OSAllocatedUnfairLock<(Data, URLResponse)?>(initialState: nil)
        let task = URLSession.shared.dataTask(with: r) { data, response, _ in
            if let data, let response { result.withLock { $0 = (data, response) } }
            sem.signal()
        }
        task.resume()
        guard sem.wait(timeout: .now() + r.timeoutInterval + 1) == .success else { task.cancel(); return nil }
        return result.withLock { $0 }
    }

    // MARK: NAT-PMP (RFC 6886)

    private static func natpmp(gateway: String, port: UInt16, lifetime: UInt32) -> PortMapping {
        var m = PortMapping(method: "NAT-PMP", gateway: gateway)
        let s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard s >= 0 else { m.error = "NAT-PMP: no socket"; return m }
        defer { Darwin.close(s) }
        var tv = timeval(tv_sec: 1, tv_usec: 0)
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        var to = sockaddr_in(); to.sin_family = sa_family_t(AF_INET); to.sin_port = in_port_t(5351).bigEndian
        inet_pton(AF_INET, gateway, &to.sin_addr)
        func ask(_ req: [UInt8], _ want: Int) -> [UInt8]? {
            var buf = [UInt8](repeating: 0, count: 64)
            for _ in 0..<2 {
                _ = req.withUnsafeBytes { p in withUnsafePointer(to: &to) { a in a.withMemoryRebound(to: sockaddr.self, capacity: 1) { sendto(s, p.baseAddress, req.count, 0, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } } }
                let n = recv(s, &buf, buf.count, 0)
                if n >= want { return Array(buf[0..<n]) }
            }
            return nil
        }
        let p = [UInt8(port >> 8), UInt8(port & 0xFF)], l = [UInt8(lifetime >> 24), UInt8((lifetime >> 16) & 0xFF), UInt8((lifetime >> 8) & 0xFF), UInt8(lifetime & 0xFF)]
        guard let r = ask([0, 2, 0, 0] + p + p + l, 16) else { m.error = "NAT-PMP: the router didn't answer"; return m }
        let code = Int(r[2]) << 8 | Int(r[3])
        if code != 0 { m.error = "NAT-PMP: the router refused (code \(code))"; return m }
        if lifetime > 0, let e = ask([0, 0], 12), (Int(e[2]) << 8 | Int(e[3])) == 0 { m.externalIP = "\(e[8]).\(e[9]).\(e[10]).\(e[11])" }
        return m
    }

    // MARK: addresses

    /// The default route's gateway (the home router).
    static func defaultGateway() -> String? {
        let text = AppDelegate.run("/sbin/route", ["-n", "get", "default"])
        return text.components(separatedBy: "\n").first { $0.contains("gateway:") }?.components(separatedBy: ":").last?.trimmingCharacters(in: .whitespaces)
    }

    /// This Mac's address on the way to `host` (the interface the router is on).
    static func localAddress(towards host: String) -> String? {
        let s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard s >= 0 else { return nil }
        defer { Darwin.close(s) }
        var to = sockaddr_in(); to.sin_family = sa_family_t(AF_INET); to.sin_port = in_port_t(9).bigEndian
        guard inet_pton(AF_INET, host, &to.sin_addr) == 1 else { return nil }
        let ok = withUnsafePointer(to: &to) { a in a.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(s, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } }
        guard ok == 0 else { return nil }
        var me = sockaddr_in(), len = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &me) { a in a.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(s, $0, &len) } }
        var b = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
        inet_ntop(AF_INET, &me.sin_addr, &b, socklen_t(INET_ADDRSTRLEN))
        return String(cString: b)
    }

    /// This Mac's address on the local network (for friends on the same Wi-Fi).
    static func lanAddress() -> String? {
        if let gw = defaultGateway(), let a = localAddress(towards: gw) { return a }
        return nil
    }

    /// A private / shared address (not reachable from the internet): 10/8, 172.16/12, 192.168/16, 100.64/10 (CGNAT).
    static func isPrivate(_ ip: String) -> Bool {
        let p = ip.split(separator: ".").compactMap { Int($0) }
        guard p.count == 4 else { return true }
        return p[0] == 10 || (p[0] == 172 && (16...31).contains(p[1])) || (p[0] == 192 && p[1] == 168) || (p[0] == 100 && (64...127).contains(p[1])) || p[0] == 127 || p[0] == 0
    }
}
