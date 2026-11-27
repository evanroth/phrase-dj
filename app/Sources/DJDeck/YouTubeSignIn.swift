import AppKit
import WebKit

/// Settings ▸ Library ▸ Spotify ▸ Sign in to YouTube: YouTube asks some Macs to sign in before it lets yt-dlp download
/// ("Sign in to confirm you're not a bot"). This window is Google's own sign-in page, in a cookie jar of its own; once
/// YouTube knows you, its cookies go to the server (/api/spotify/youtube), which hands them to yt-dlp, and it closes.
@MainActor
final class YouTubeSignIn: NSObject, WKNavigationDelegate, NSWindowDelegate {
    static var shared: YouTubeSignIn?
    // (a fixed jar: signing in once lasts, and the app's pages never see Google's cookies)
    static let store = UUID(uuidString: "6F1B3C2E-5A4D-4E8F-9B7A-2C1D0E3F4A5B")!
    static let safari = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"

    let window: NSWindow
    let web: WKWebView
    var sent = false

    static func open() {
        if let s = shared { s.window.makeKeyAndOrderFront(nil); return }
        shared = YouTubeSignIn()
    }

    static func signOut() {
        shared?.window.close()
        WKWebsiteDataStore.remove(forIdentifier: store) { err in if let err { djLog("youtube: sign-out: %@", "\(err)") } }
    }

    override init() {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = WKWebsiteDataStore(forIdentifier: Self.store)
        web = WKWebView(frame: .zero, configuration: cfg)
        web.customUserAgent = Self.safari   // (Google turns away sign-ins from pages it takes for an app's web view)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 720), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        super.init()
        web.navigationDelegate = self
        window.title = "Sign in to YouTube"
        window.contentView = web
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        web.load(URLRequest(url: URL(string: "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F")!))
        window.makeKeyAndOrderFront(nil)
        djLog("youtube: sign-in window opened")
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView.url?.host?.hasSuffix("youtube.com") == true { sendCookies(close: true) }
    }

    func windowWillClose(_ notification: Notification) {
        sendCookies(close: false)
        Self.shared = nil
    }

    /// YouTube's cookies, once signed in (LOGIN_INFO), as yt-dlp reads them (a Netscape cookies.txt), to the server.
    func sendCookies(close: Bool) {
        guard !sent else { return }
        web.configuration.websiteDataStore.httpCookieStore.getAllCookies { [weak self] cookies in
            guard let self, !self.sent else { return }
            let mine = cookies.filter { $0.domain.hasSuffix("youtube.com") || $0.domain.hasSuffix("google.com") }
            guard mine.contains(where: { $0.name == "LOGIN_INFO" && $0.domain.hasSuffix("youtube.com") }) else { return }
            self.sent = true
            let lines = mine.map { c in
                let d = c.domain, sub = d.hasPrefix(".") ? "TRUE" : "FALSE", exp = Int(c.expiresDate?.timeIntervalSince1970 ?? 0)
                return [c.isHTTPOnly ? "#HttpOnly_\(d)" : d, sub, c.path, c.isSecure ? "TRUE" : "FALSE", "\(exp)", c.name, c.value].joined(separator: "\t")
            }
            let text = "# Netscape HTTP Cookie File\n" + lines.joined(separator: "\n") + "\n"
            var req = URLRequest(url: URL(string: "\(server)/api/spotify/youtube")!)
            req.httpMethod = "POST"; req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try? JSONSerialization.data(withJSONObject: ["cookies": text])
            URLSession.shared.dataTask(with: req) { _, resp, err in
                djLog("youtube: signed in, cookies sent (%d)", (resp as? HTTPURLResponse)?.statusCode ?? -1)
                if let err { djLog("youtube: sending cookies failed: %@", "\(err)") }
            }.resume()
            if close { self.window.close() }
        }
    }
}
