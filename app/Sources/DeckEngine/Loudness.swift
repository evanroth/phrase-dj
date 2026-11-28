import Foundation

/// Integrated loudness in LUFS (ITU-R BS.1770-4 / EBU R128): K-weighting, 400 ms blocks every 100 ms, an absolute
/// gate at -70 LUFS and a relative gate 10 LU under the level of what passed it. `tracks` are summed first (a deck's
/// stems → the song as it plays with every stem up). Also the sample peak (linear). Returns nil for silence.
public func integratedLoudness(_ tracks: [PCM], rate: Double = sampleRate) -> (lufs: Double, peak: Double)? {
    let frames = tracks.map(\.frames).min() ?? 0
    let hop = Int(rate / 10)
    guard frames >= 4 * hop else { return nil }
    // K-weighting: a high shelf (+4 dB above ~1.7 kHz, the head) then a high pass at ~38 Hz (RLB), for any rate
    func shelf() -> [Double] {
        let f0 = 1681.974450955533, g = 3.999843853973347, q = 0.7071752369554196
        let k = tan(.pi * f0 / rate), vh = pow(10, g / 20), vb = pow(vh, 0.4996667741545416), a0 = 1 + k / q + k * k
        return [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    }
    func highPass() -> [Double] {
        let f0 = 38.13547087602444, q = 0.5003270373238773
        let k = tan(.pi * f0 / rate), a0 = 1 + k / q + k * k
        return [1, -2, 1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    }
    let s1 = shelf(), s2 = highPass()
    // per channel: the two biquads' state (direct form II transposed)
    var z = [Double](repeating: 0, count: 8)
    var hops = [Double](); hops.reserveCapacity(frames / hop + 1)
    var acc = 0.0, inHop = 0, peak = 0.0
    let data = tracks.map(\.data)   // (read straight, not through each PCM, ~100 M times for a song's stems)
    for f in 0..<frames {
        for c in 0..<2 {
            var x = 0.0
            for d in data { x += Double(d[2 * f + c]) }
            peak = max(peak, abs(x))
            let o = 4 * c
            let y1 = s1[0] * x + z[o]; z[o] = s1[1] * x - s1[3] * y1 + z[o + 1]; z[o + 1] = s1[2] * x - s1[4] * y1
            let y2 = s2[0] * y1 + z[o + 2]; z[o + 2] = s2[1] * y1 - s2[3] * y2 + z[o + 3]; z[o + 3] = s2[2] * y1 - s2[4] * y2
            acc += y2 * y2
        }
        inHop += 1
        if inHop == hop { hops.append(acc); acc = 0; inHop = 0 }
    }
    // 400 ms blocks (4 hops, 75% overlap): mean square summed over both channels
    let per = 1 / Double(4 * hop)
    var blocks = [Double]()
    for i in 0...(hops.count - 4) {
        let sum: Double = hops[i] + hops[i + 1] + hops[i + 2] + hops[i + 3]
        blocks.append(sum * per)
    }
    let lufs = { (ms: Double) in -0.691 + 10 * log10(ms) }
    let loud = blocks.filter { $0 > 0 && lufs($0) > -70 }
    guard !loud.isEmpty else { return nil }
    let gate = lufs(loud.reduce(0, +) / Double(loud.count)) - 10
    let kept = loud.filter { lufs($0) > gate }
    return (lufs(kept.reduce(0, +) / Double(kept.count)), peak)
}
