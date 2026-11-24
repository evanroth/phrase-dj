// The first SECONDS of a file, decoded as the decks decode it (app/Sources/DeckEngine/Decode.swift: AVAssetReader,
// interleaved stereo Float32 at 44.1 kHz). Used by measure.py. Build: swiftc -O avdecode.swift -o avdecode
let a = CommandLine.arguments
let asset = AVURLAsset(url: URL(fileURLWithPath: a[1]))
let sem = DispatchSemaphore(value: 0)
Task {
  do {
    let tracks = try await asset.loadTracks(withMediaType: .audio)
    let reader = try AVAssetReader(asset: asset)
    let s: [String: Any] = [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 44100.0, AVNumberOfChannelsKey: 2,
      AVLinearPCMBitDepthKey: 32, AVLinearPCMIsFloatKey: true, AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsNonInterleaved: false]
    let out = AVAssetReaderTrackOutput(track: tracks[0], outputSettings: s)
    reader.add(out); reader.startReading()
    FileManager.default.createFile(atPath: a[2], contents: nil)
    let h = FileHandle(forWritingAtPath: a[2])!
    var left = Int(Double(a[3])! * 44100 * 8)
    while left > 0, let b = out.copyNextSampleBuffer(), let bb = CMSampleBufferGetDataBuffer(b) {
      var n = 0; var p: UnsafeMutablePointer<CChar>?
      CMBlockBufferGetDataPointer(bb, atOffset: 0, lengthAtOffsetOut: nil, totalLengthOut: &n, dataPointerOut: &p)
      let m = min(n, left); h.write(Data(bytes: p!, count: m)); left -= m
    }
    reader.cancelReading(); try h.close()
  } catch { print("ERR \(error)"); exit(1) }
  sem.signal()
}
sem.wait()
