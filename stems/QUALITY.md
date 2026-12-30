# Vocal separation quality (stems/separate.py --quality)

Problem: vocals audible in OTHER. OTHER is the remainder (mix − vocals − drums − bass), so any voice the vocal
model misses ends up there.

## Measured (2026-10-19, M2 Pro with 16 GB, djay Pro / Mixxx / DJ Deck open)

Metric: an independent vocal model (UVR-MDX-NET Voc FT) separates the song minus the vocal stem; how loud the voice it
still finds is, relative to the vocal stem (dB; lower = less voice left in drums + bass + OTHER).

"Big Brother" (Stevie Wonder, 3:34):

| Vocals                                           | left over | time      |
|--------------------------------------------------|-----------|-----------|
| Mel-Band RoFormer, Kim (fast, the old default)   | −19.3 dB  | ~1 min    |
| + second pass on what's left (high)              | −22.9 dB  | +1 min    |
| + third pass                                     | −23.1 dB  | +1 min    |
| Kim + BS-RoFormer ViperX 1297 averaged + 2nd pass (best) | −24.2 dB | +20 min |
| Kim + BS-RoFormer averaged (no pass)             | −18.3 dB  |           |
| BS-RoFormer ViperX 1297 alone                    | −15.4 dB  | ~20 min   |
| Aname "vocal fullness" alone                     | −14.4 dB  | ~8 min    |
| becruily alone                                   | −12.5 dB  | ~8 min    |
| Gabox FV4 alone                                  | −12.1 dB  | ~5 min    |

"There She Goes Again" (2:41): one pass already leaves −40 dB; extra passes change nothing (and add only −47 dB).

So: the second pass is what helps (more than halves what's left); other models alone and plain averages are worse
than Kim's; BS-RoFormer only helps combined with Kim and a second pass, and is ~20× slower (dim 512, depth 12).
Listening files: the scratch folder of this session (`<song>__rest_<variant>.wav`).

## The real leak: Demucs's vocals (2026-10-19, "Lucifer" by Jay Z)

On "Lucifer" the vocals stayed audible in OTHER at every quality: the voice left followed the rap all the way through,
~21 dB under the vocal stem. Demucs (drums + bass, step 3) finds most of it as vocals of its own, but OTHER was the
remainder (instrumental − drums − bass), so Demucs's vocals ended up in OTHER. Now they join the vocal stem
(pipeline 2). Voice left in OTHER:

| Vocals                     | before (pipeline 1) | with Demucs's vocals moved (pipeline 2) |
|----------------------------|---------------------|-----------------------------------------|
| fast (1 pass)              | −4.8 dB             | −42.0 dB                                |
| high (2 passes)            | −20.9 dB            | −51.6 dB                                |
| Kim + BS-RoFormer + 2nd pass | −21.0 dB          | −51.5 dB                                |

htdemucs_ft caught slightly less (−48.7 dB) at 5× the time. So: high is the default, best is a third pass, and
BS-RoFormer isn't used (no gain once Demucs's vocals are moved, ~20 min a song).

## Drums + bass: BS-RoFormer replaces Demucs (pipeline 3, 2026-11-24)

Why: Demucs htdemucs's weights and diffq (which audio-separator's Demucs code imports) aren't licensed for sale
(NOTES/licence-audit-2026-11-23.md). Candidates tested on Kim's instrumental (work/stemtest-2026-11-24, M2 Pro 16 GB,
MPS capped at ~5.9 GB): SCNet huge (Aname) and SCNet XL (ZFTurbo) run out of GPU memory even in 5 s pieces (their
LSTMs take ~4–5 GB; uncapped, SCNet huge froze the Mac); BS-RoFormer (ZFTurbo, ep 17, release v1.0.12) runs in
~0.75× the song's length, using ~7 GB of the Mac's memory at its lowest. NUO-STEMS 4 uses the same pair (Kim's
Mel-Band RoFormer for vocals, BS-RoFormer for the rest).

The app at Best, old (Demucs, high, or Best for Beamer) against new (BS-RoFormer, best), dB:

| Song                  | voice left in OTHER | bass left in OTHER | other sounds in BASS |
|-----------------------|---------------------|--------------------|----------------------|
| Beamer Whethan        | −49.6 → −11.5 *     | −15.2 → −17.5      | −16.5 → −16.2        |
| There She Goes Again  | −60.4 → −51.4       | −12.1 → −14.1      | −38.7 → −35.9        |
| Big Brother           | −22.1 → −23.5       | −6.1 → −6.2        | −16.3 → −17.1        |

\* Beamer Whethan: the "voice" Kim finds in the new OTHER (20–55 s, 65–90 s) is a vocal-like synth; the user listened:
"it's other". Demucs put it in its vocals, which the app moves to the vocal stem.

Also fixed: audio-separator scaled any input peaking over 1.0 down to 1.0, with its stems, and never back, so the
rest (of the voice, drums and bass) stayed in OTHER (Beamer Whethan's decoded mix peaks at 1.27: 0.79×). Its
spec_utils.normalize is now a no-op (separate.py, _patch_audio_separator). User listened to all three songs:
"BS-RoFormer sounds fine".

## Two vocal passes, and SCNet's bass too (pipeline 4, 2026-11-26)

Measured on real studio stems for once: MUSDB18's 50 test songs (7 s of each; `stembench/`, M3 Max). Median SDR
against the real stems, dB (higher: closer):

| Best | Vocals | Bass | Other | Time |
|---|---:|---:|---:|---:|
| three passes, BS-RoFormer's bass (before) | 10.7 | 7.1 | 6.3 | 1.0× the song |
| one pass, bass averaged with SCNet small's | 10.9 | 8.0 | 6.5 | 0.7× |
| **two passes, bass averaged with SCNet small's (now)** | **10.9** | **8.0** | **6.5** | **0.9×** |

- The passes: on these songs a second and third find almost nothing (vocals within 0.3 dB). Two stay, as the second
  pass more than halved the voice left on "Big Brother" (above); the third added 0.2 dB there.
- The bass: SCNet small (starrytong, MIT; ZFTurbo's release v.1.0.6, trained on MUSDB18's training songs only) on the
  same instrumental, averaged with BS-RoFormer's: closer on 42 of 50 songs. SCNet small alone: 7.9 dB (32 of 50);
  SCNet large alone 8.2 dB, but only 26 of 50 closer, and it peaks at 9 GB of the GPU (over the 5.9 GB a 16 GB Mac
  allows it; small: 4.3 GB).
- The horns and organ heard as vocals on instrumentals (Miles Davis, the Meters: −18 and −14 dB under the song) are the
  same with one, two or three passes.

## Stem Fission Small, experimental (2026-12-30)

`--quality small` (Settings ▸ Stems ▸ Saved stems): Meta's Stem Fission v1-Small (MIT) makes the stems in one go. Best
stays the default. Compared on 18 clips (`stembench/listen.py`), M2 Pro with 16 GB; median SDR in dB on the ten 7 s
MUSDB18 clips, which have real stems, and votes (mostly blind) on 16 of the 18:

|                         | vocals | drums | bass | other |
|-------------------------|--------|-------|------|-------|
| Best                    | 9.9    | 10.5  | 4.3  | 3.9   |
| Small                   | 10.8   | 12.8  | 8.4  | 7.5   |
| Large, medium           | 12.1   | 15.0  | 11.1 | 8.2   |
| votes: Best             | 1      | 4     | 1    | 1     |
| votes: Small            | 7      | 1     | 3    | 7     |
| votes: Large            | 3      | 3     | 9    | 2     |
| votes: no difference    | 3      | 7     | 3    | 2     |

- Drums are the open question: Best's won on the house, disco and hip-hop clips. Before Small could be the default:
  `run_bench.py --phase fission` (all 50 MUSDB18 songs) and listening to drums on those styles.
- Large took ~18× the clip's length on the M2 Pro, so it isn't offered.
- Memory: ~5 GB with the attention in slices (separator.FRAMES), so Macs under 16 GB aren't offered it.
- Whole songs on the M2 Pro: 3:12 in 2:46 and 8:10 in 6:43 (~0.85× the song's length; Best is ~1.75×), 4.9 and 5.4 GB
  at most. The 8 s pieces overlap by half, and no clicks or level steps show where they join.
