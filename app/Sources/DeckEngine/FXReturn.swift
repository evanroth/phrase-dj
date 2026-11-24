import AudioToolbox
import CoreAudio
import Foundation
import Synchronization

/// A mixer's FX sends, read back for its FX return (the Rane ONE MKII's software effects: with a paddle on, the Rane
/// plays what comes back on its FX return outputs in place of that channel; djay's Rane mapping: sends on inputs 9-10
/// and 11-12, returns on outputs 7-8 and 9-10). An input-only AUHAL on the device; its callback keeps the send channels
/// in a ring (one writer, the device's input thread; one reader, the output's render). The device runs at its own rate
/// (48 kHz) and the engine at `sampleRate`: the reader resamples (cubic), at the fixed ratio of the two (one device,
/// one clock), and keeps ~10 ms in hand (more than that, it skips ahead; less, it starts over).
public final class DeviceInput: @unchecked Sendable {
    let unit: AudioUnit
    let keep: [Int], devChans: Int, devRate: Double
    static let cap = 1 << 15
    let ring: UnsafeMutablePointer<Float>                      // keep.count × cap, planar
    let written = Atomic<Int>(0)                               // frames written in all (the writer's)
    var readPos = 0.0, primed = false                          // (the reader's: where it reads, in frames written)
    let bufs: [UnsafeMutablePointer<Float>], abl: UnsafeMutableAudioBufferListPointer
    static let maxFrames = 4096
    public private(set) var running = false

    /// `channels`: the device input channels to keep (0-based), in pairs.
    public init?(deviceID: AudioDeviceID, channels: [Int]) {
        var desc = AudioComponentDescription(componentType: kAudioUnitType_Output, componentSubType: kAudioUnitSubType_HALOutput,
                                             componentManufacturer: kAudioUnitManufacturer_Apple, componentFlags: 0, componentFlagsMask: 0)
        guard let comp = AudioComponentFindNext(nil, &desc) else { return nil }
        var u: AudioUnit?
        guard AudioComponentInstanceNew(comp, &u) == noErr, let u else { return nil }
        unit = u
        var one: UInt32 = 1, zero: UInt32 = 0, dev = deviceID
        let sz = UInt32(MemoryLayout<UInt32>.size)
        AudioUnitSetProperty(u, kAudioOutputUnitProperty_EnableIO, kAudioUnitScope_Input, 1, &one, sz)
        AudioUnitSetProperty(u, kAudioOutputUnitProperty_EnableIO, kAudioUnitScope_Output, 0, &zero, sz)
        guard AudioUnitSetProperty(u, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &dev, UInt32(MemoryLayout<AudioDeviceID>.size)) == noErr else {
            AudioComponentInstanceDispose(u); return nil
        }
        // the device's side of the input: its channels and rate; ours the same, as Float32 a channel a buffer
        var hw = AudioStreamBasicDescription(), hs = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
        AudioUnitGetProperty(u, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Input, 1, &hw, &hs)
        devChans = Int(hw.mChannelsPerFrame); devRate = hw.mSampleRate > 0 ? hw.mSampleRate : sampleRate
        keep = channels.filter { $0 < Int(hw.mChannelsPerFrame) }
        guard !keep.isEmpty, devChans > 0 else { AudioComponentInstanceDispose(u); return nil }
        var fmt = AudioStreamBasicDescription(mSampleRate: devRate, mFormatID: kAudioFormatLinearPCM,
                                              mFormatFlags: kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked | kAudioFormatFlagIsNonInterleaved,
                                              mBytesPerPacket: 4, mFramesPerPacket: 1, mBytesPerFrame: 4, mChannelsPerFrame: UInt32(devChans),
                                              mBitsPerChannel: 32, mReserved: 0)
        guard AudioUnitSetProperty(u, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Output, 1, &fmt, hs) == noErr else {
            AudioComponentInstanceDispose(u); return nil
        }
        var frames: UInt32 = 256
        AudioUnitSetProperty(u, kAudioDevicePropertyBufferFrameSize, kAudioUnitScope_Global, 0, &frames, sz)
        ring = .allocate(capacity: keep.count * Self.cap); ring.initialize(repeating: 0, count: keep.count * Self.cap)
        bufs = (0..<devChans).map { _ in UnsafeMutablePointer<Float>.allocate(capacity: Self.maxFrames) }
        abl = AudioBufferList.allocate(maximumBuffers: devChans)
        for (i, b) in bufs.enumerated() { abl[i] = AudioBuffer(mNumberChannels: 1, mDataByteSize: UInt32(Self.maxFrames * 4), mData: b) }
        var cb = AURenderCallbackStruct(inputProc: { ref, flags, ts, _, n, _ -> OSStatus in
            Unmanaged<DeviceInput>.fromOpaque(ref).takeUnretainedValue().captured(flags, ts, n)
        }, inputProcRefCon: Unmanaged.passUnretained(self).toOpaque())
        guard AudioUnitSetProperty(u, kAudioOutputUnitProperty_SetInputCallback, kAudioUnitScope_Global, 0, &cb, UInt32(MemoryLayout<AURenderCallbackStruct>.size)) == noErr,
              AudioUnitInitialize(u) == noErr else {
            AudioComponentInstanceDispose(u); ring.deallocate(); bufs.forEach { $0.deallocate() }; free(abl.unsafeMutablePointer); return nil
        }
    }
    deinit {
        AudioOutputUnitStop(unit); AudioUnitUninitialize(unit); AudioComponentInstanceDispose(unit)
        ring.deallocate(); bufs.forEach { $0.deallocate() }; free(abl.unsafeMutablePointer)
    }
    public func start() -> Bool { running = AudioOutputUnitStart(unit) == noErr; return running }
    public func stop() { AudioOutputUnitStop(unit); running = false }

    // ---- the device's input thread
    private func captured(_ flags: UnsafeMutablePointer<AudioUnitRenderActionFlags>, _ ts: UnsafePointer<AudioTimeStamp>, _ n: UInt32) -> OSStatus {
        let n = Int(n); guard n <= Self.maxFrames else { return noErr }
        for i in 0..<devChans { abl[i].mDataByteSize = UInt32(n * 4) }
        let err = AudioUnitRender(unit, flags, ts, 1, UInt32(n), abl.unsafeMutablePointer)
        guard err == noErr else { return err }
        let w = written.load(ordering: .relaxed), mask = Self.cap - 1
        for (c, ch) in keep.enumerated() {
            let src = bufs[ch], dst = ring + c * Self.cap
            for i in 0..<n { dst[(w + i) & mask] = src[i] }
        }
        written.store(w + n, ordering: .releasing)
        return noErr
    }

    // ---- the output's render
    /// `n` frames at the engine's rate of each kept channel into `out` (planar, `stride` apart). False while there's
    /// not enough in hand yet (just started, or the input stalled): then `out` is untouched.
    public func read(_ n: Int, into out: UnsafeMutablePointer<Float>, stride: Int) -> Bool {
        let w = Double(written.load(ordering: .acquiring)), step = devRate / sampleRate, need = Double(n) * step
        let target = 0.010 * devRate + need                    // (~10 ms in hand, besides this block)
        if !primed {                                                        // (starting: once there's enough, from ~10 ms back)
            guard w >= target + 4 else { return false }
            readPos = w - target; primed = true
        } else if w - readPos < need + 3 { primed = false; return false }   // the input stalled: start over when it's back
        else if w - readPos > target + 0.040 * devRate { readPos = w - target }   // fallen behind: catch up
        let mask = Self.cap - 1
        for c in 0..<keep.count {
            let src = ring + c * Self.cap, dst = out + c * stride
            for i in 0..<n {
                let p = readPos + Double(i) * step, i1 = Int(p), t = Float(p - Double(i1))
                let y0 = src[(i1 - 1) & mask], y1 = src[i1 & mask], y2 = src[(i1 + 1) & mask], y3 = src[(i1 + 2) & mask]
                // (Catmull-Rom between y1 and y2)
                let a: Float = 0.5 * (y3 - y0) + 1.5 * (y1 - y2)
                let b: Float = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3
                let cc: Float = 0.5 * (y2 - y0)
                dst[i] = ((a * t + b) * t + cc) * t + y1
            }
        }
        readPos += need
        return true
    }
}
