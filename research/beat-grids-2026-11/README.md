# Beat grids without djay Pro

Jamie, with Claude running the benchmark · 2026-11-26 · shipped in [PR #9](https://github.com/evanroth/phrase-dj/pull/9) ·
full report: [report.html](report.html) (open it in a browser: charts by genre, tempo, drift and decade, every song)

**The short version:** we can make our own beat grids now. A hybrid of [beatgrid](https://github.com/tha23rd/beatgrid)
and [Beat This!](https://github.com/CPJKU/beat_this) puts 81% of beats within 15 ms of djay Pro's, across 1,171 songs
(what Phrase DJ made before: 64%), and 90-96% on hip hop, dance and jungle. Downbeats are the open problem.

## 1. Which grid wins where

![Which grid is best for what](charts/best-for-what.png)

- **Steady, programmed music** (dance, hip hop, drum & bass, most pop): fit one exact tempo. beatgrid gets 94-98% of
  beats within 15 ms of djay's. Mixxx's default grid is close on dance and hip hop (88-95%) but counts most D&B at the
  wrong tempo (50%).
- **Played music** (rock, soul, funk, jazz, anything from before ~1990): place every beat on its own, which is what djay's
  Fluid Beatgrid does. "Phrase fluid" (our Beat This! beats, moved 7.6 ms earlier and smoothed) gets 72-79%; beatgrid
  42-53%; Mixxx's constant grid 16-18%. Rock & live was out of whack for every steady-grid tool.
- **Downbeats:** no method puts bar 1 where djay does on more than 63% of songs. Mixxx and essentia don't try at all.

![Beats within 15 ms of djay's, all songs](charts/overall.png)

| method | beats ±15 ms | beats ±30 ms | same tempo as djay | downbeats right | no grid |
|---|---|---|---|---|---|
| Phrase today (what we shipped before) | 64.0% | 91.7% | 85.9% | 62.9% | 0.8% |
| beatgrid | 83.6% | 97.3% | 84.3% | 50.1% | 0.9% |
| beatgrid auto | 84.1% | 97.5% | 84.3% | 50.7% | 0.9% |
| beatgrid variable | 86.0% | 97.9% | 84.1% | 58.6% | 0.9% |
| beatgrid variable, folded | 86.2% | 97.9% | 86.4% | 59.9% | 0.9% |
| Phrase fluid | 79.2% | 93.9% | 85.9% | 62.3% | 0.8% |
| **Hybrid** | **80.6%** | **95.9%** | **85.9%** | **61.8%** | **0.8%** |
| Mixxx constant | 60.6% | 89.0% | 78.0% | n/a | 0% |
| Mixxx beat map | 73.9% | 90.1% | 77.8% | n/a | 0% |
| essentia multifeature | 28.9% | 84.8% | 78.0% | n/a | 0.3% |
| essentia degara | 67.2% | 89.6% | 76.6% | n/a | 0% |
| librosa | 1.2% | 14.5% | 70.1% | 4.6% | 0% |

beatgrid alone tops the "all songs" column because most of the library is steady. The hybrid gives up a few points
there to keep the drifting songs: on songs whose tempo moves 3-8%, it's 69% against beatgrid's 38%.

![Beats within 15 ms of djay's, by how much djay's tempo moves](charts/by-drift.png)

## 2. What we shipped

`estimate_worker.py` makes the hybrid: beatgrid's grid (variable tempo, folded into 72-180 BPM) wherever 85% of its
beats are within 25 ms of Phrase fluid's, and Phrase fluid's everywhere else. Phrase fluid holds each bar at one tempo
between its downbeats, an idea from the adaptive grid in [Mixxx's wiki](https://github.com/mixxxdj/mixxx/wiki/Beat-and-Bar-Edit-Workflow):
it costs nothing in accuracy and makes loops and sync steadier. Settings ▸ Library gets two choices:

- **Grid estimates:** Best (the hybrid), Beat This! only, or beatgrid only.
- **Use djay Pro's beat grids:** on by default. Off, our grid wins and djay's is the fallback until a song is estimated.

The shipped code, run through the benchmark on 300 songs, matches the experiments: 79.4% of beats within 15 ms
against 58.0% for the old estimate on those songs ([output](experiments/output/shipped_estimator.txt)), and it keeps
beatgrid's grid on exactly the songs the experiment says it should.

## 3. How we measured

- **The answer key is djay Pro 5.6.11's grid**, with any edits made in djay. It's not the truth: where djay is wrong, a
  better grid scores lower. None of these songs had a grid fixed by hand.
- **Songs:** Jamie's djay library on 2026-11-26. 1,187 songs had both a djay grid and an audio file; 16 a cappella or
  spoken tracks are left out (no beat to grid), leaving 1,171. 461 are in a "Rock" playlist made for this, 70 are
  jungle / drum & bass. 2 jungle songs djay never analysed aren't in it.
- **Every method got the same audio** (decoded with ffmpeg) and was scored the same way (`gridbench/eval_grid.py score`):
  - *beats ±15 ms / ±30 ms*: the share of djay's beats with one of the method's beats that close, median over songs.
    15 ms is about where a mix starts to flam.
  - *same tempo*: the method's median beat gap within 3% of djay's. Half or double time counts as a miss.
  - *downbeats right*: same tempo, and at least 80% of bars start on djay's downbeats.
- **How much djay's tempo moves:** its 16-beat average tempo, 95th percentile over 5th. Steady programmed tracks are
  under 1%; live bands drifting a few BPM are 3-8%; over 8% is a real tempo change, or often djay switching to double
  or half time mid-song.
- **Genre** comes from djay's genre tags, with a few fixes: the Rock playlist counts as rock & live, a "jungle" playlist
  or folder as drum & bass, and R&B from before 1985 as soul.
- **Anything we calibrated** (the 7.6 ms shift, the hybrid's rule) was measured on half the songs, split by a hash of
  their djay id, and checked on the other half. The held-out numbers match the training ones.

## 4. What we tested

| method | what it is | version | license |
|---|---|---|---|
| [Beat This!](https://github.com/CPJKU/beat_this) | transformer beat + downbeat tracker, no DBN (Foscarin et al., ISMIR 2024) | commit `b95c8ab`, checkpoint final0 | MIT |
| Phrase today | Beat This! + our bar fitting and tempo folding, as shipped before | Phrase DJ before PR #9 | ours |
| Phrase fluid | Phrase today, shifted 7.6 ms earlier, smoothed over 9 beats, constant bars | PR #9 | ours |
| [beatgrid](https://github.com/tha23rd/beatgrid) | small network distilled from Beat This!, then an exact tempo fit; constant, auto or variable tempo | 0.1.0, commit `ae25ffb` | MIT or Apache-2.0 |
| Hybrid | beatgrid where it agrees with Phrase fluid, else Phrase fluid | PR #9 | ours |
| [Mixxx](https://github.com/mixxxdj/mixxx) 2.5 | Queen Mary beat tracker (qm-dsp), then BeatUtils' constant regions; or its beat map | branch 2.5, commit `769561f` | GPL-2.0+ |
| [essentia](https://github.com/MTG/essentia) | RhythmExtractor2013, multifeature and degara | 2.1b6.dev1389 | AGPL-3.0 (reference only, not shipped) |
| [librosa](https://github.com/librosa/librosa) | onset strength + beat_track, one tempo | 1.0.1 | ISC |

Mixxx was run from its own source: `gridbench/mixxx_qm/qm_beats.cpp` is Mixxx's analyser built from its bundled qm-dsp
(no Qt), and `gridbench/mixxx_beats.py` ports BeatUtils. Its [notes](https://github.com/mixxxdj/mixxx/wiki/Beat-and-Bar-Edit-Workflow)
propose an adaptive grid it never shipped; we tried it on our beats ([experiment](experiments/output/adaptive_grid.txt)):
constant regions cost 3-5 points, constant bars cost nothing, so the shipped grid uses constant bars.
djay's Fluid Beatgrid isn't published; Algoriddim's [support page](https://help.algoriddim.com/hc/en-us/articles/11611322144284-How-do-I-use-Fluid-Beatgrid-in-djay-Pro-for-Mac)
only says it follows fluctuating tempos. Its files store a time for every beat.

## 5. Caveats and open questions

- It's one person's library, 40% rock. A DJ's crate of house and techno would score everything higher.
- djay is the answer key. At 30 ms the hybrid already matches 96% of its beats, so some of the 15 ms misses may be djay's.
- Half or double time is partly convention: most tempo misses are songs djay puts under 90 BPM that the methods count
  double, or fast songs counted at half. Maybe pick the octave per genre, as beatgrid's EDM profile does?
- Downbeats are where djay still wins. I'd vote for that next: combine beatgrid's and Beat This!'s downbeat votes, or
  use hot cues and section edits as hints.
- Raw Beat This! (no folding) only ran on 530 songs and isn't in the report: it's the same model as Phrase today.

## Appendix

**Files here**

| file | what |
|---|---|
| [report.html](report.html) | the whole benchmark as one page: every chart, every song (self-contained, 2.7 MB) |
| [charts/](charts) | the report's main charts as PNGs |
| [data/songs.csv](data/songs.csv) | one row per song and method (14,052): scores, djay's BPM, how much its tempo moves, genre, year |
| [data/summary.json](data/summary.json) | every method's scores, overall and per group (genre, BPM, tempo moves, decade, playlist), with the metric definitions |
| [data/environment.json](data/environment.json) | versions, commits, hardware, dates |
| [experiments/](experiments) | the calibration scripts and their [outputs](experiments/output) |

Beat times themselves aren't kept here (about 20 MB compressed): the commands below make them again.

**Experiments** ([outputs](experiments/output), all on the held-out half unless noted)

- `offsets.py`: Beat This! puts beats +7.6 ms after djay's (the median song; middle half +3.8 to +13.3 ms). beatgrid
  -0.3 ms, Mixxx +1.5 ms, essentia degara +7.7 ms.
- `fluid_calibration.py`: shifting alone takes Phrase today from 64% to 75%; smoothing over 9 beats to 80% (5 and 13
  are close). For the hybrid, 25 ms and 85% keeps drifting songs at their best (63%) while steady songs reach 90%;
  looser rules gain steady songs and lose drifting ones.
- `adaptive_grid.py`: Mixxx's adaptive grid ideas on our beats (see section 4).
- `grid_check_odds.py`: the odds behind Grids to check. When the hybrid keeps beatgrid's grid, downbeats match djay's
  ~85% of the time; when it keeps Phrase fluid, 18-66% depending on how much Beat This!'s downbeats agree.

**Reproduce** (from the repo root, a Python with torch, beat-this, beatgrid, essentia, librosa, scipy, matplotlib;
djay Pro's library readable)

```sh
python gridbench/eval_grid.py run --method phrase          # and beatgrid, beatgrid-auto, beatgrid-variable,
                                                           # mixxx, mixxx-variable, essentia, essentia-degara, librosa
# once, before the mixxx methods: Mixxx's source at the commit we used, then its analyser
git clone --filter=blob:none --sparse https://github.com/mixxxdj/mixxx work/mixxx-src
git -C work/mixxx-src sparse-checkout set src/analyzer src/track lib/qm-dsp
git -C work/mixxx-src checkout 769561fd942ccead0b99b2fc39bf9fe4c4b4f4e4
gridbench/mixxx_qm/build.sh
python gridbench/grid_report.py --skip final0 --export research/beat-grids-2026-11
python research/beat-grids-2026-11/experiments/fluid_calibration.py   # and the other experiments
python gridbench/eval_grid.py run --method est-hybrid --limit 300     # the shipped estimator
```

Each run is resumable and writes `work/grid-bench/results_<method>.jsonl` (gitignored). On the M3 Max (Beat This! on its
GPU), a song takes about 1 s for Beat This!, 0.6 s for beatgrid, 0.8 s for Mixxx, 0.7-2 s for essentia.
