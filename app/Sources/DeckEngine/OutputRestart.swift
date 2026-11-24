import AVFoundation
import AudioToolbox

/// macOS stops an AVAudioEngine when its output device changes (headphones plugged in, a Bluetooth device
/// connecting, the default output switched) and leaves it stopped: the decks stay "playing" but no audio is
/// pulled, so nothing moves. This starts it again on the new device, asking for the same I/O size.
/// `device`: the chosen output's uid (nil: the system default); back on it if it's still connected, else the default.
func restartOnDeviceChange(_ engine: AVAudioEngine, bufferFrames: UInt32, device: @escaping () -> String? = { nil },
                           restarted: @escaping (AVAudioEngine) -> Void = { _ in }) -> NSObjectProtocol {
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { _ in
        guard !engine.isRunning else { return }
        if let uid = device() { if !setOutputDevice(engine, uid: uid) { setOutputDevice(engine, uid: nil) } }
        if let au = engine.outputNode.audioUnit {
            var frames = bufferFrames
            AudioUnitSetProperty(au, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, UInt32(MemoryLayout<UInt32>.size))
        }
        engine.prepare()
        do { try engine.start(); restarted(engine) } catch { NSLog("audio output restart failed: \(error)") }
    }
}
