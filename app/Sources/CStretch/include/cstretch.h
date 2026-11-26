// C interface to Signalsmith Stretch (MIT, vendored in ../vendor), for the Swift engine.
// Time-stretch with pitch kept (keylock). One instance per deck, set up off the audio thread;
// cstretch_process / cstretch_seek don't allocate, so they're safe to call from the render callback.
#ifndef CSTRETCH_H
#define CSTRETCH_H
#ifdef __cplusplus
extern "C" {
#endif

typedef struct CStretch CStretch;

CStretch *cstretch_create(int channels, float sampleRate);
void cstretch_destroy(CStretch *s);
// read inFrames per channel, write outFrames per channel; the ratio inFrames/outFrames is the speed
void cstretch_process(CStretch *s, float *const *in, int inFrames, float *const *out, int outFrames);
// after a jump: prime the stretcher with input at the new position so output continues without a gap
void cstretch_seek(CStretch *s, float *const *in, int inFrames, double rate);
// Start output exactly at a new place (after cstretch_reset): `in` = that place's audio, cstretch_output_seek_length(rate) frames.
void cstretch_output_seek(CStretch *s, float *const *in, int inFrames);
// The same where the audio is silence (`in`: inFrames of zeros): far cheaper, and its output stays aligned.
void cstretch_output_seek_silent(CStretch *s, float *const *in, int inFrames);
int cstretch_output_seek_length(const CStretch *s, double rate);
int cstretch_input_latency(const CStretch *s);
int cstretch_output_latency(const CStretch *s);
void cstretch_reset(CStretch *s);
// change pitch by semitones without changing speed; keepFormants: keep a voice's character (for vocals).
// Sets parameters only (no allocation): safe from the render callback.
void cstretch_set_transpose(CStretch *s, float semitones, int keepFormants);

#ifdef __cplusplus
}
#endif
#endif
