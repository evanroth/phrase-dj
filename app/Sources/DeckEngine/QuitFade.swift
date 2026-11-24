import Synchronization

/// Quitting: every output fades to silence (~60 ms) before its engine stops, so the music doesn't end on a cut (a
/// click, or a buzz from a block left half rendered as the process goes). One flag for all; each output's render keeps
/// its own gain, and applies it last, to what goes to the device.
public enum QuitFade {
    static let on = Atomic<Bool>(false)
    /// The fade's length, seconds.
    public static let seconds = 0.06
    public static func begin() { on.store(true, ordering: .releasing) }
    public static var isOn: Bool { on.load(ordering: .acquiring) }

    /// The render's own gain (`g`: 1 until the fade, then down to 0 and staying there) on `n` frames of each buffer.
    @inline(__always)
    static func apply(_ g: inout Float, _ n: Int, _ a: UnsafeMutablePointer<Float>, _ b: UnsafeMutablePointer<Float>,
                      _ c: UnsafeMutablePointer<Float>? = nil, _ d: UnsafeMutablePointer<Float>? = nil) {
        guard on.load(ordering: .relaxed) else { return }
        let step = Float(1 / (seconds * sampleRate)), g0 = g
        @inline(__always) func ramp(_ p: UnsafeMutablePointer<Float>) { var x = g0; for i in 0..<n { p[i] *= x; x = max(0, x - step) } }
        ramp(a); ramp(b); if let c { ramp(c) }; if let d { ramp(d) }   // (fixed arguments: no array on the audio thread)
        g = max(0, g0 - step * Float(n))
    }
}
