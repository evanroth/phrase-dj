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

/// The system's default output device. `devs`: a list already made this pass (nil: list them now).
public func defaultOutputDevice(in devs: [OutputDevice]? = nil) -> OutputDevice? {
    guard let id = defaultOutputID() else { return nil }
    return (devs ?? listOutputDevices()).first { $0.id == id }
}

private func defaultOutputID() -> AudioDeviceID? {
    prop(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal, 0)
}

/// The device an engine plays on now.
public func currentDevice(_ engine: AVAudioEngine, in devs: [OutputDevice]? = nil) -> OutputDevice? {
    guard let au = engine.outputNode.audioUnit else { return nil }
    var id: AudioDeviceID = 0, size = UInt32(MemoryLayout<AudioDeviceID>.size)
    guard AudioUnitGetProperty(au, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &id, &size) == noErr else { return nil }
    return (devs ?? listOutputDevices()).first { $0.id == id }
}

/// Point an engine's output at a device (by uid; nil: the system default). Call while the engine is stopped.
/// Returns false if the device isn't connected (the engine is left as it was).
@discardableResult
public func setOutputDevice(_ engine: AVAudioEngine, uid: String?, in devs: [OutputDevice]? = nil) -> Bool {
    pointOutput(engine, uid: uid, in: devs) != nil
}

/// Each engine's device, as last pointed at or started on (main thread only). An engine whose device vanished can
/// report the new default as its device while it still waits on the old one, silent: this says it was elsewhere.
private nonisolated(unsafe) var playedOn: [ObjectIdentifier: AudioDeviceID] = [:]

/// Note the device an engine plays on now (after it starts).
public func rememberOutput(_ engine: AVAudioEngine, in devs: [OutputDevice]? = nil) {
    if let d = currentDevice(engine, in: devs) { playedOn[ObjectIdentifier(engine)] = d.id }
}

/// setOutputDevice, giving the device it chose.
private func pointOutput(_ engine: AVAudioEngine, uid: String?, in devs: [OutputDevice]? = nil) -> OutputDevice? {
    let all = devs ?? listOutputDevices()
    guard let dev = uid.flatMap({ u in all.first { $0.uid == u } }) ?? (uid == nil ? defaultOutputDevice(in: all) : nil),
          let au = engine.outputNode.audioUnit else { return nil }
    var id = dev.id
    guard AudioUnitSetProperty(au, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &id, UInt32(MemoryLayout<AudioDeviceID>.size)) == noErr else { return nil }
    playedOn[ObjectIdentifier(engine)] = dev.id
    return dev
}

/// Move a running (or stopped) engine to another device, restarting it if it was running. `label` names the engine
/// in the log line (how long the move took: a Bluetooth device can hold the main thread a while).
@discardableResult
public func moveOutput(_ engine: AVAudioEngine, uid: String?, bufferFrames: UInt32, label: String = "engine") -> Bool {
    let t0 = DispatchTime.now(), was = engine.isRunning
    if was { engine.stop() }
    let dev = pointOutput(engine, uid: uid)
    if let au = engine.outputNode.audioUnit {
        var frames = bufferFrames
        AudioUnitSetProperty(au, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, UInt32(MemoryLayout<UInt32>.size))
    }
    var problem = dev == nil ? " (not connected: left where it was)" : ""
    if was { engine.prepare(); do { try engine.start() } catch { problem += " (restart failed: \(error))" } }
    engineLog("\(label) output → \(dev?.name ?? uid ?? "system default") in \(msSince(t0)) ms\(problem)")
    return dev != nil
}

/// After the devices change: an engine still on the device it wants (`uid`; nil, or not connected now: the system's
/// default), else moved there. macOS doesn't always tell an engine that the device it plays on went away (a display's
/// speakers, when the display sleeps or unplugs): it kept "playing" there, silent, its decks standing still, while
/// saying it was on the new default. So a device gone from the list moves it too. True if it moved.
@discardableResult
public func followDevice(_ engine: AVAudioEngine, uid: String?, in devs: [OutputDevice], bufferFrames: UInt32, label: String) -> Bool {
    let chosen = uid.flatMap { u in devs.first { $0.uid == u } }
    guard let want = chosen ?? defaultOutputDevice(in: devs) else { return false }
    let gone = playedOn[ObjectIdentifier(engine)].map { was in !devs.contains { $0.id == was } } ?? false
    guard gone || currentDevice(engine, in: devs)?.id != want.id else { return false }
    return moveOutput(engine, uid: chosen?.uid, bufferFrames: bufferFrames, label: label)
}

/// Main queue only: the listeners' pending call and how many notifications it stands for.
private final class DeviceWatch: @unchecked Sendable {
    var pending: DispatchWorkItem?
    var count = 0
    var first = DispatchTime.now()
}

/// Call `changed` on the main queue whenever a device connects or disconnects (or the default output changes).
/// One switch sends a burst of these (the device list, the default, the engines' own private devices coming and going
/// as they restart): `changed` runs once, a quarter second after the last of them.
public func watchOutputDevices(_ changed: @escaping @Sendable () -> Void) {
    let watch = DeviceWatch()
    for sel in [kAudioHardwarePropertyDevices, kAudioHardwarePropertyDefaultOutputDevice] {
        var addr = AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &addr, .main) { _, _ in
            // (the default's name straight from its id: two asks of Core Audio, not a whole device list)
            let def = defaultOutputID().map { string($0, kAudioObjectPropertyName) ?? "device \($0)" } ?? "none"
            engineLog("output devices: \(sel == kAudioHardwarePropertyDevices ? "device list" : "default output") changed (default: \(def))")
            if watch.count == 0 { watch.first = .now() }
            watch.count += 1
            watch.pending?.cancel()
            let work = DispatchWorkItem {
                engineLog("output devices: handling \(watch.count) notification(s) from the last \(msSince(watch.first)) ms")
                watch.count = 0; watch.pending = nil
                changed()
            }
            watch.pending = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25, execute: work)
        }
    }
}
