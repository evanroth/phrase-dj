import AVFoundation
import AudioToolbox

/// Main queue only: a restart waiting to run, and how many configuration changes it stands for.
private final class PendingRestart: @unchecked Sendable { var count = 0 }

/// macOS stops an AVAudioEngine when its output device changes (headphones plugged in, a Bluetooth device
/// connecting, the default output switched) and leaves it stopped: the decks stay "playing" but no audio is
/// pulled, so nothing moves. This starts it again on the new device, asking for the same I/O size.
/// `device`: the chosen output's uid (nil: the system default); back on it if it's still connected, else the default.
/// One switch can send several changes back to back: the restart waits a moment and runs once, if the engine is
/// still stopped then. `label` names the engine in the log.
func restartOnDeviceChange(_ engine: AVAudioEngine, label: String, bufferFrames: UInt32, device: @escaping () -> String? = { nil },
                           restarted: @escaping (AVAudioEngine) -> Void = { _ in }) -> NSObjectProtocol {
    let pending = PendingRestart()
    return NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { _ in
        pending.count += 1
        guard pending.count == 1 else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
            let n = pending.count
            pending.count = 0
            guard !engine.isRunning else { engineLog("\(label) output: \(n) configuration change(s), still running"); return }
            let t0 = DispatchTime.now(), devs = listOutputDevices()
            if let uid = device() { if !setOutputDevice(engine, uid: uid, in: devs) { setOutputDevice(engine, uid: nil, in: devs) } }
            if let au = engine.outputNode.audioUnit {
                var frames = bufferFrames
                AudioUnitSetProperty(au, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, UInt32(MemoryLayout<UInt32>.size))
            }
            engine.prepare()
            let on = currentDevice(engine, in: devs)?.name ?? "unknown device"
            do {
                try engine.start(); restarted(engine)
                engineLog("\(label) output restarted on \(on) in \(msSince(t0)) ms (\(n) configuration change(s))")
            } catch {
                engineLog("\(label) output restart on \(on) failed in \(msSince(t0)) ms: \(error)")
            }
        }
    }
}
