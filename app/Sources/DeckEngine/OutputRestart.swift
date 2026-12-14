import AVFoundation
import AudioToolbox

/// An output's heartbeat. The audio thread counts its render calls (beat); the main thread checks about once a second
/// (check) that they go on. When they stop while the engine says it runs, the output has stalled on a device that's gone
/// or stuck without macOS saying so (a display's speakers when the display sleeps or unplugs): the decks stay "playing"
/// and nothing moves. check restarts it, on the device it wants if that's connected, else the system default; at most
/// once every few seconds, so a device that won't play isn't hammered.
public final class OutputHeartbeat: @unchecked Sendable {
    private let beats = Atomic<Int>(0)
    private var seen = -1, since = DispatchTime.now(), lastFix = DispatchTime(uptimeNanoseconds: 0)
    public init() {}
    /// The audio thread: one render call.
    @inline(__always) public func beat() { beats.add(1, ordering: .relaxed) }
    /// The main thread: how long the output has been stalled (ms), once it's over 1.5 s (and not more often than every
    /// 5 s); nil while it plays (or the engine is stopped).
    public func stalled(_ engine: AVAudioEngine) -> Int? {
        let n = beats.load(ordering: .relaxed)
        if n != seen || !engine.isRunning { seen = n; since = .now(); return nil }
        guard msSince(since) > 1500, msSince(lastFix) > 5000 else { return nil }
        let ms = msSince(since)
        lastFix = .now(); since = .now()
        return ms
    }
    /// The main thread: true when the output had stalled and was restarted.
    public func check(_ engine: AVAudioEngine, uid: String?, bufferFrames: UInt32, label: String) -> Bool {
        guard let ms = stalled(engine) else { return false }
        let devs = listOutputDevices(), chosen = uid.flatMap { u in devs.first { $0.uid == u } }
        engineLog("\(label) output stalled for \(ms) ms on \(currentDevice(engine, in: devs)?.name ?? "a device that's gone"): restarting")
        return moveOutput(engine, uid: chosen?.uid, bufferFrames: bufferFrames, label: label)
    }
}

/// Coalesce a burst of configuration changes on the main queue. Keep the same counter when a cue output
/// switches devices while its previous notification is still pending.
final class PendingRestart: Sendable {
    @MainActor private var count = 0

    func observe(_ engine: AVAudioEngine, restart: @escaping @MainActor @Sendable (Int) -> Void) -> NSObjectProtocol {
        NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { _ in
            MainActor.assumeIsolated {
                self.count += 1
                guard self.count == 1 else { return }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
                    let n = self.count
                    self.count = 0
                    restart(n)
                }
            }
        }
    }
}

/// macOS stops an AVAudioEngine when its output device changes (headphones plugged in, a Bluetooth device
/// connecting, the default output switched) and leaves it stopped: the decks stay "playing" but no audio is
/// pulled, so nothing moves. This starts it again on the new device, asking for the same I/O size.
/// Read the current output from its owner on the main queue. If the owner is gone, skip the restart.
/// One switch can send several changes back to back: the restart waits a moment and runs once, if the engine is
/// still stopped then. `label` names the engine in the log.
func restartOnDeviceChange(_ engine: AVAudioEngine, label: String, bufferFrames: UInt32,
                           output: @escaping @MainActor @Sendable () -> (AVAudioEngine, String?)?,
                           restarted: @escaping @MainActor @Sendable (AVAudioEngine) -> Void = { _ in }) -> NSObjectProtocol {
    PendingRestart().observe(engine) { n in
        guard let (engine, uid) = output() else { return }
        guard !engine.isRunning else { engineLog("\(label) output: \(n) configuration change(s), still running"); return }
        let t0 = DispatchTime.now(), devs = listOutputDevices()
        if let uid, !setOutputDevice(engine, uid: uid, in: devs) { setOutputDevice(engine, uid: nil, in: devs) }
        if let au = engine.outputNode.audioUnit {
            var frames = bufferFrames
            AudioUnitSetProperty(au, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, UInt32(MemoryLayout<UInt32>.size))
        }
        engine.prepare()
        let on = currentDevice(engine, in: devs)?.name ?? "unknown device"
        do {
            try engine.start(); rememberOutput(engine, in: devs); restarted(engine)
            engineLog("\(label) output restarted on \(on) in \(msSince(t0)) ms (\(n) configuration change(s))")
        } catch {
            engineLog("\(label) output restart on \(on) failed in \(msSince(t0)) ms: \(error)")
        }
    }
}
