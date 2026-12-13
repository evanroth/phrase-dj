#define SIGNALSMITH_USE_ACCELERATE 1
#include "signalsmith-stretch/signalsmith-stretch.h"
#include "cstretch.h"

struct CStretch {
    signalsmith::stretch::SignalsmithStretch<float> s;
};

extern "C" {

CStretch *cstretch_create(int channels, float sampleRate) {
    auto *p = new CStretch;
    // Spread each transform across callbacks. Otherwise 16 synced stem lanes can miss a buffer together.
    // This adds one hop (30 ms) to the output latency reported to the mixer.
    p->s.presetDefault(channels, sampleRate, true);
    return p;
}
void cstretch_destroy(CStretch *s) { delete s; }
void cstretch_process(CStretch *s, float *const *in, int inFrames, float *const *out, int outFrames) {
    s->s.process(in, inFrames, out, outFrames);
}
// From a new place with nothing to fade from (after a reset): `in` is the audio from that place on, `inFrames` of it
// (cstretch_output_seek_length for the rate); the next output starts exactly there. No allocation after setup.
void cstretch_output_seek(CStretch *s, float *const *in, int inFrames) { s->s.outputSeek(in, inFrames); }
// The same for a place where this lane is silent (`in`: inFrames of zeros): reset, then fed silence until it takes its
// quiet path, as after a long silence; no spectra worked out (cstretch_output_seek does several). Its output stays
// aligned with the other lanes', so sound arriving later (live stems) lines up.
void cstretch_output_seek_silent(CStretch *s, float *const *in, int inFrames) {
    s->s.reset();
    float *none[2] = {nullptr, nullptr};   // (no output asked for: never read)
    for (int fed = 0; inFrames > 0 && fed < 2 * s->s.blockSamples(); fed += inFrames) s->s.process(in, inFrames, none, 0);
}
int cstretch_output_seek_length(const CStretch *s, double rate) { return s->s.outputSeekLength(rate); }
int cstretch_input_latency(const CStretch *s) { return s->s.inputLatency(); }
int cstretch_output_latency(const CStretch *s) { return s->s.outputLatency(); }
void cstretch_reset(CStretch *s) { s->s.reset(); }
void cstretch_set_transpose(CStretch *s, float semitones, int keepFormants) {
    s->s.setTransposeSemitones(semitones);
    s->s.setFormantFactor(1, keepFormants != 0);
}

}
