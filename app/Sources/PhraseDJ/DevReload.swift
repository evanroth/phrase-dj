import AppKit

/// A development build with a server run with --reload (tools/dev.sh): the page reloads by itself when a page's code
/// changes (the server counts those: /api/dev/stamp). The server starting again (its Python changed) isn't a reason.
/// A server without --reload says no and this stops asking.
extension AppDelegate {
    func reloadPagesOnChange() {
        guard AppDelegate.bundleResources == nil else { return }
        struct Stamp: Decodable { let since: Double; let pages: Int }
        let request = URLRequest(url: URL(string: "\(server)/api/dev/stamp")!, timeoutInterval: 0.8)
        Task { @MainActor [weak self] in
            var last: Stamp?
            while self != nil {
                do { try await Task.sleep(for: .seconds(1)) } catch { return }
                // A restarting server can miss a poll. Never overlap requests or reload for a new server.
                guard let (data, response) = try? await URLSession.shared.data(for: request) else { continue }
                if (response as? HTTPURLResponse)?.statusCode == 404 { return }
                guard let stamp = try? JSONDecoder().decode(Stamp.self, from: data) else { continue }
                if let last, last.since == stamp.since, last.pages != stamp.pages {
                    djLog("dev: the pages changed, reloading")
                    self?.web.reload()
                }
                last = stamp
            }
        }
    }
}
