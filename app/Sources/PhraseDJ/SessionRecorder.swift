// RECORD: TWO / FOUR DECK's record button. What you play goes into ffmpeg as it happens, a 320 kbps MP3 in
// ~/Music/Phrase DJ Recordings ("Session 2026-11-08 21.40.mp3").
// Where the sound comes from:
//   - the Rane ONE MKII: its own master. The app sends it each deck on a channel of its own and the Rane's faders, EQ,
//     crossfader and effects do the mixing in the hardware, so the app's output isn't the mix. The Rane sends its
//     master back to the computer on its USB inputs 5-6 (djay's audio configuration for it: recordingInputChannelOffset
//     4), read here by an engine of its own (macOS asks once for the microphone permission: it's an audio input);
//   - otherwise (the Mac's output, the S3, any other sound card): the app's mix as it goes out (Mixer.recRing).
// Page → app: dd.rec {on}, dd.recState, dd.recReveal {path}. App → page: "rec" {on, path, seconds, source, error?, saved?}.
import AVFoundation
import AppKit
import DeckEngine

extension AppDelegate {
    /// dd.rec {on}, dd.recState, dd.recReveal {path}
    func handleRecord(_ cmd: String, _ m: [String: Any]) {
        switch cmd {
        case "dd.rec":
            if m["on"] as? Bool == true { startSessionRecording() } else { stopSessionRecording() }
        case "dd.recReveal":
            let p = m["path"] as? String ?? recorder?.url.path ?? ""
            if !p.isEmpty, FileManager.default.fileExists(atPath: p) { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p)]) }
            else { try? FileManager.default.createDirectory(at: SessionRecorder.folder, withIntermediateDirectories: true); NSWorkspace.shared.open(SessionRecorder.folder) }
        default: emitRecState()
        }
    }
    func emitRecState(_ extra: [String: Any] = [:]) {
        var d: [String: Any] = ["on": recorder != nil]
        if let r = recorder { d["path"] = r.url.path; d["seconds"] = r.seconds; d["source"] = r.source; d["since"] = r.started.timeIntervalSince1970 * 1000 }
        emitADJ("rec", d.merging(extra) { $1 })
    }
    private func startSessionRecording() {
        guard recorder == nil else { emitRecState(); return }
        // the Rane playing the decks: its own master (the app's output to it isn't the mix)
        let out = currentDevice(mixer.engine)
        let rane = controllers?.raneName != nil && out?.name.localizedCaseInsensitiveContains("Rane") == true ? out?.id : nil
        let go: @MainActor @Sendable () -> Void = { [self] in
            do {
                let r = try SessionRecorder(mixer: mixer, raneDevice: rane)
                recorder = r
                djLog("record: started, %@ → %@", r.source, r.url.path)
                emitRecState()
                watchRecording(r)
            } catch {
                djLog("record: couldn't start: %@", error.localizedDescription)
                emitRecState(["error": "Couldn't start recording: \(error.localizedDescription)"])
            }
        }
        guard rane != nil else { go(); return }
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: go()
        case .notDetermined: AVCaptureDevice.requestAccess(for: .audio) { ok in DispatchQueue.main.async { ok ? go() : self.emitRecState(["error": "Recording the Rane needs Phrase DJ to be allowed audio input (System Settings ▸ Privacy & Security ▸ Microphone)."]) } }
        default: emitRecState(["error": "Recording the Rane needs Phrase DJ to be allowed audio input: System Settings ▸ Privacy & Security ▸ Microphone, then try again."])
        }
    }
    /// Every second while recording: a reason to stop (disk low, encoder gone, the Rane unplugged) stops it, keeping
    /// what was recorded; audio dropped because the encoder fell behind is logged.
    private func watchRecording(_ r: SessionRecorder) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self, weak r] in
            guard let self, let r, self.recorder === r else { return }
            let lost = r.dropped()
            if lost > 0 { djLog("record: %.1f s dropped (the encoder fell behind)", lost) }
            if let why = r.problem() {
                djLog("record: stopping by itself: %@", why)
                self.stopSessionRecording(note: "Recording stopped: \(why). What was recorded is saved.")
            } else { self.watchRecording(r) }
        }
    }
    /// Stop (the page's button, or quitting). `then`: once the MP3 is closed.
    func stopSessionRecording(note: String? = nil, then: (@MainActor @Sendable () -> Void)? = nil) {
        guard let r = recorder else { emitRecState(); then?(); return }
        recorder = nil
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            let secs = r.seconds, err = r.finish()
            DispatchQueue.main.async { [self] in
                djLog("record: stopped, %.0f s → %@ %@", secs, r.url.path, err ?? "ok")
                let exists = FileManager.default.fileExists(atPath: r.url.path)
                var d: [String: Any] = ["seconds": secs]
                if exists { d["saved"] = r.url.path }
                if let note { d["error"] = note }
                else if let err { d["error"] = exists ? "The recording stopped early (\(err)); what was recorded is saved." : "The recording couldn't be saved: \(err)" }
                emitRecState(d)
                then?()
            }
        }
    }
}
