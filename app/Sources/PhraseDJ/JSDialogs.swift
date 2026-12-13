import AppKit
import WebKit

// The pages' alert / confirm / prompt as sheets on the window: a WKWebView without a UI delegate answers them itself
// (confirm: false, prompt: nothing), so "Delete…" in the library's sidebar never deleted.
extension AppDelegate: WKUIDelegate {
    private func dialog(_ text: String, buttons: [String], field: NSTextField? = nil, _ done: @escaping @MainActor (Bool) -> Void) {
        if CommandLine.arguments.contains("--auto-confirm") {   // (testing: OK at once, logged)
            djLog("dialog (answered OK, --auto-confirm): %@", text); done(true); return
        }
        let a = NSAlert()
        a.messageText = text
        buttons.forEach { a.addButton(withTitle: $0) }
        if let field { a.accessoryView = field; a.window.initialFirstResponder = field }
        guard let w = window, w.isVisible, w.attachedSheet == nil else { done(a.runModal() == .alertFirstButtonReturn); return }
        a.beginSheetModal(for: w) { done($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor () -> Void) {
        dialog(message, buttons: ["OK"]) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor (Bool) -> Void) {
        dialog(message, buttons: ["OK", "Cancel"], completionHandler)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor (String?) -> Void) {
        let f = NSTextField(string: defaultText ?? "")
        f.frame = NSRect(x: 0, y: 0, width: 260, height: 24)
        dialog(prompt, buttons: ["OK", "Cancel"], field: f) { ok in completionHandler(ok ? f.stringValue : nil) }
    }

    // a page's <input type="file"> (Settings ▸ Keyboard's Import): without this WebKit opens nothing
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor ([URL]?) -> Void) {
        let p = NSOpenPanel()
        p.canChooseFiles = true; p.canChooseDirectories = parameters.allowsDirectories; p.allowsMultipleSelection = parameters.allowsMultipleSelection
        guard let w = window, w.isVisible, w.attachedSheet == nil else { completionHandler(p.runModal() == .OK ? p.urls : nil); return }
        p.beginSheetModal(for: w) { completionHandler($0 == .OK ? p.urls : nil) }
    }
}
