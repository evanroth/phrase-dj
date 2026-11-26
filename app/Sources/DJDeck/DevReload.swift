import AppKit

/// A development build with a server run with --reload (tools/dev.sh): the page reloads by itself when a page's code
/// changes (the server counts those: /api/dev/stamp). The server starting again (its Python changed) isn't a reason.
/// A server without --reload says no and this stops asking.
extension AppDelegate {
    func reloadPagesOnChange() {
        guard AppDelegate.bundleResources == nil else { return }
        var last: String? = nil
        Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            var req = URLRequest(url: URL(string: "\(server)/api/dev/stamp")!); req.timeoutInterval = 0.8
            URLSession.shared.dataTask(with: req) { data, resp, _ in
                let code = (resp as? HTTPURLResponse)?.statusCode
                let d = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
                let since = d?["since"] as? Double, pages = d?["pages"] as? Int
                DispatchQueue.main.async { MainActor.assumeIsolated {
                    if code == 404 { timer.invalidate(); return }   // (not --reload)
                    guard let since, let pages else { return }       // (the server starting again: asked again in a second)
                    let now = "\(since)/\(pages)"
                    if let l = last, l != now, l.hasPrefix("\(since)/"), let self { djLog("dev: the pages changed, reloading"); self.web.reload() }
                    last = now
                } }
            }.resume()
        }
    }
}
