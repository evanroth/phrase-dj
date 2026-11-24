import AVFoundation
import CoreAudio

/// An output device as Core Audio lists it. `uid` is stable across launches and reconnects (the id isn't).
public struct OutputDevice: Sendable {
    public let id: AudioDeviceID, uid: String, name: String, isBluetooth: Bool
}

private func prop<T>(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal, _ empty: T) -> T? {
    var addr = AudioObjectPropertyAddress(mSelector: sel, mScope: scope, mElement: kAudioObjectPropertyElementMain)
    var v = empty, size = UInt32(MemoryLayout<T>.size)
    return AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, &v) == noErr ? v : nil
}

private func string(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector) -> String? {
    var addr = AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var s: Unmanaged<CFString>?, size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    guard AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, &s) == noErr, let s else { return nil }
    return s.takeRetainedValue() as String
}

/// Every device that can play sound (has output streams), in Core Audio's order.
public func listOutputDevices() -> [OutputDevice] {
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size) == noErr else { return [] }
    var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
    guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &ids) == noErr else { return [] }
    return ids.compactMap { id in
        var sa = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioObjectPropertyScopeOutput, mElement: kAudioObjectPropertyElementMain)
        var ss: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(id, &sa, 0, nil, &ss) == noErr, ss > 0, let uid = string(id, kAudioDevicePropertyDeviceUID),
              !uid.hasPrefix("CADefaultDeviceAggregate") else { return nil }   // (a private device an engine makes for itself)
        let transport: UInt32 = prop(id, kAudioDevicePropertyTransportType, kAudioObjectPropertyScopeGlobal, 0) ?? 0
        return OutputDevice(id: id, uid: uid, name: string(id, kAudioObjectPropertyName) ?? uid,
                            isBluetooth: transport == kAudioDeviceTransportTypeBluetooth || transport == kAudioDeviceTransportTypeBluetoothLE)
    }
}

/// The system's default output device.
public func defaultOutputDevice() -> OutputDevice? {
    guard let id: AudioDeviceID = prop(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal, 0) else { return nil }
    return listOutputDevices().first { $0.id == id }
}

/// The device an engine plays on now.
public func currentDevice(_ engine: AVAudioEngine) -> OutputDevice? {
    guard let au = engine.outputNode.audioUnit else { return nil }
    var id: AudioDeviceID = 0, size = UInt32(MemoryLayout<AudioDeviceID>.size)
    guard AudioUnitGetProperty(au, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &id, &size) == noErr else { return nil }
    return listOutputDevices().first { $0.id == id }
}

/// Point an engine's output at a device (by uid; nil: the system default). Call while the engine is stopped.
/// Returns false if the device isn't connected (the engine is left as it was).
@discardableResult
public func setOutputDevice(_ engine: AVAudioEngine, uid: String?) -> Bool {
    guard let dev = uid.flatMap({ u in listOutputDevices().first { $0.uid == u } }) ?? (uid == nil ? defaultOutputDevice() : nil),
          let au = engine.outputNode.audioUnit else { return false }
    var id = dev.id
    return AudioUnitSetProperty(au, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &id, UInt32(MemoryLayout<AudioDeviceID>.size)) == noErr
}

/// Move a running (or stopped) engine to another device, restarting it if it was running.
@discardableResult
public func moveOutput(_ engine: AVAudioEngine, uid: String?, bufferFrames: UInt32) -> Bool {
    let was = engine.isRunning
    if was { engine.stop() }
    let ok = setOutputDevice(engine, uid: uid)
    if let au = engine.outputNode.audioUnit {
        var frames = bufferFrames
        AudioUnitSetProperty(au, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, UInt32(MemoryLayout<UInt32>.size))
    }
    if was { engine.prepare(); try? engine.start() }
    return ok
}

/// Call `changed` on the main queue whenever a device connects or disconnects (or the default output changes).
public func watchOutputDevices(_ changed: @escaping @Sendable () -> Void) {
    for sel in [kAudioHardwarePropertyDevices, kAudioHardwarePropertyDefaultOutputDevice] {
        var addr = AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &addr, .main) { _, _ in changed() }
    }
}
