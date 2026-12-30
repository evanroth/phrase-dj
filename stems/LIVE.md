# Real-time stems

A song with no STEM file is separated while it plays, a few seconds ahead of the playhead, and nothing is saved.
Offline separation (`separate.py`: Best, or Stem Fission) is still there for keeps: Settings ▸ Stems ▸ Separate and save. A song with a
STEM file always plays from it.

## How it works

```mermaid
flowchart LR
  file[song file] -->|decode| shm[(shared memory:<br>mix + 4 stems)]
  shm -->|mix| helper[stems/live.py<br>StemgenRT or BS-RoFormer]
  helper -->|stems| shm
  sched[LiveSeparator<br>what next] -->|job: blocks a..b| helper
  shm --> deck[deck render:<br>stems where ready,<br>mix elsewhere]
  deck -->|playhead| sched
```

- `app/Sources/DeckEngine/LiveStems.swift`: the shared memory, a ready flag per 4096-frame block, and the scheduler. It
  works on the block a playing deck will reach soonest, skipping ahead when a job couldn't finish in time. Once every
  deck is covered, it fills in the rest of each song.
- `stems/live.py`: one helper process for the app, fed jobs as JSON lines. OTHER is always the mix less the other three
  stems, so stems and mix add up to the same song.
- The decks play stems where a block is ready and the mix where it isn't, with a 5 ms crossfade. With every stem up
  you can't hear the swap: `livecheck` measures the difference at −113 dB or lower.
- The page shows `stems 12 s ahead` (or `stems coming…`) on the deck's line, fills the stem lanes in as they arrive,
  and draws a strip under the overview showing what's separated so far.

## The engines (Settings ▸ Stems ▸ Real-time stems)

BS-RoFormer is the one the app ships with. StemgenRT is for comparison in a development copy: Settings shows it only
once its model is downloaded (below). `stembench/report.html` compares them, Best and Demucs on real studio stems.

| | BS-RoFormer (default) | StemgenRT (dev only) |
|---|---|---|
| Model | the same 4-stem model as Best's drums and bass | [StemgenRT](https://github.com/sweetspotsoundsystem/stemgen-rt) 0.8.0, three causal ONNX models |
| Runs on | GPU (MPS): 1–2 s pieces after a jump, ~9 s while a deck catches up (~5 s with under 24 GB of memory), 3–5 s once every deck is 20 s ahead; 1 s of context either side | CPU, 3 threads, 128-sample hops |
| Speed (M3 Max) | 4.5× real time catching up | 4.6–5.0× real time |
| Stems after a load | 0.6–1.5 s (the model loads at launch) | 0.8–0.9 s |
| Stems after a jump ahead | ~2 s (0.8–4.5) | 0.7–1.3 s |
| Against real studio stems (MUSDB18, SDR) | 8.3 dB, a little under Best's 8.9 | 3.2 dB |
| Licence | MIT, ships in the app | weights CC BY-NC-SA 4.0: **not** packaged, a development copy only |

Load at launch (Settings ▸ Stems, on unless turned off): the app loads the model and runs it once when it opens, so the
first song's stems come ~3 s sooner. Off, its memory is free until the first song without stems.

## Different Macs

BS-RoFormer's speed follows the GPU, which varies a lot between Macs. StemgenRT's follows one CPU core, which doesn't:
a Mac with a small GPU can run StemgenRT faster than BS-RoFormer, though it sounds far worse.

- **Measured as the model loads.** The helper times two short runs and tells the app (`loaded`: `perSecond`). The
  scheduler plans its jobs by that from the first one, and the server keeps the best seen
  (`live_stems_measured.json`).
- **What you're told** (`live_advice` in `phrasedj_server.py`): 3× real time or more is enough for two decks. From 1.5×,
  one deck. Under that it can't keep up, and the app suggests turning it off and saving stems instead. Settings ▸
  Stems and the onboarding's last step always say it. The deck pages say it once in a dialog (`activity.js`) when it
  isn't "fast".
- **Memory.** Longer pieces take more of the GPU's memory, so a Mac with under 24 GB runs ~5 s pieces, not ~9 s.
- **The CPU isn't a way out.** BS-RoFormer on the CPU runs at about the music's own speed even on an M3 Max.
- **Trying it:** `PHRASEDJ_LIVE_SLOW=2.5` in the environment of the app or `livecheck` makes every model run take 2.5
  times as long, as a slower Mac would.

Measured 2026-11-27 on an M3 Max (30-core GPU, 36 GB), with other work on the GPU, so speeds run a little low:

| A piece and its context | Takes | × real time | GPU memory |
|---|---:|---:|---:|
| 1 s + 2 s | 0.43 s | 2.3 | 1.8 GB |
| 2 s + 2 s | 0.56 s | 3.6 | 1.8 GB |
| 5 s + 2 s | 1.15 s | 4.3 | 2.9 GB |
| 9 s + 2 s | 1.9–2.0 s | 4.5–4.7 | 4.1 GB |

- Half precision on the GPU: 5 % faster, not worth it.
- On the CPU, a 2 s piece: 0.8× real time with 2 threads, 1.3× with 8.
- Shorter pieces sound worse. SDR against Best, averaged over three songs (drums / vocals, dB): 9 s 19.6 / 17.3, 5 s
  19.1 / 16.7, 2 s 17.1 / 16.1, 1 s 15.4 / 15.7. Half the context (0.5 s) costs another 1–2 dB on short pieces.

StemgenRT's model files go in `stems/models/stemgenrt/`. `live.py` checks their sha256 before using them:

```sh
mkdir -p stems/models/stemgenrt && for k in drums bass vocals; do
  curl -L -o stems/models/stemgenrt/$k.onnx https://media.githubusercontent.com/media/sweetspotsoundsystem/stemgen-rt/main/model/parallel/$k.onnx
done
```

## SCNet small, and Auto (2026-11-27, M2 Pro, 16 GPU cores, 16 GB)

BS-RoFormer fell behind on an M2 Pro: ~2x real time on its own, less beside the page, so a deck's stems trailed the
playhead and it played as the mix. SCNet small (stems/scnet, MIT code; the weights Best's bass uses, 42 MB) runs the
same way (pieces with 1 s of context either side, the GPU, the CPU if that runs out of memory), in shorter pieces: ~2 s
after a jump, ~4 s catching up, ~3 s ahead (its GPU memory grows with a piece's length: ~2 GB for 4 s with context, ~5 GB
for 11 s; a piece of another length first empties the cache).

| M2 Pro | SCNet small | BS-RoFormer |
|---|---:|---:|
| Speed (`check_live_stems.py`, "Skin") | 17.7x | 1.4x |
| First stems after a load / a jump | 0.3 s / 0.3 s | 2.7 s / 2.1 s |
| Model load | 1.7 s | 4-47 s (47 with the Mac swapping) |
| `livecheck --two` (deck 1 from the load / after a jump to 60 % / to 25 %; deck 2) | 100 / 99 / 100 %; 97 % | 67 / 26 / 34 %; 59 % |
| Against two songs' Best stems, 4 s pieces (vocals; drums; bass) | 13-15; 15-19; 14 dB | 18-19; 20-22; 16 dB |

(BS-RoFormer's drums and bass are Best's own model, so its numbers there run high.) `livecheck` still flags one render
over the 5.8 ms budget at a jump on the M2 Pro, with either engine (SCNet 6.2-6.3 ms, BS-RoFormer 6.9 ms): the lanes
refilled there, with all four stems ready.

Settings ▸ Stems ▸ Real-time stems: Auto (the default), SCNet (faster), BS-RoFormer (better), Off. Auto picks
BS-RoFormer on a Mac with 30 or more GPU cores and 32 GB or more (an M Max or Ultra), SCNet small elsewhere
(phrasedj_server.py `live_auto`). The helper keeps one GPU engine loaded: loading the other unloads it unless a song still
open uses it.

## Measured (2026-11-25, M3 Max, 36 GB; updated 2026-11-26)

Quality is the median 1 s SDR against the song's offline Best stems (`tools/check_live_stems.py --library 3`), in dB.
Higher is closer to Best. Best's drums and bass come from the same model as BS-RoFormer, so its numbers there run
high. Its vocals and OTHER are fairer to compare.

| Song | Engine | Vocals | Drums | Bass | Other |
|---|---|---:|---:|---:|---:|
| Drake, "0 To 100" | StemgenRT | 7.6 | 0.6 | 8.0 | 3.5 |
| | BS-RoFormer | 18.7 | 16.8 | 22.1 | 15.7 |
| Lil Dicky, "$ave Dat Money" | StemgenRT | 9.5 | 6.6 | 3.1 | 0.5 |
| | BS-RoFormer | 19.4 | 19.5 | 10.9 | 8.3 |
| Taylor Swift, "…Ready For It? (BloodPop Remix)" | StemgenRT | 8.5 | 9.2 | 10.5 | 2.4 |
| | BS-RoFormer | 14.7 | 21.6 | 25.9 | 10.3 |

StemgenRT's drums on "0 To 100" (0.6 dB) mostly don't line up with Best's: it hears much of the beat as OTHER.
Listen before trusting it on drum-led hip-hop.

- **Seams between jobs:** the biggest sample step at a seam is at most 1.6× the music's own (each job fades 512 frames
  into its neighbour).
- **StemgenRT after a jump:** the models start cold 1 s before the target. Their quality settles within 0.5–1 s of a
  cold start (it matched a continuous run from there).
- **Two decks at once** (`livecheck --two`): StemgenRT keeps both covered (~96 %, stems within ~1.3 s). With
  BS-RoFormer (2026-11-25), the second deck waited ~7 s for its first stems, then both were covered.
- **The audio thread:** one deck renders in 0.17–0.3 ms on average, 99 % of the time within ~1 ms of its 5.8 ms. A jump
  used to refill all four lanes' time-stretchers at once, 3–10 ms with BS-RoFormer busy on the GPU: 2 of 15 runs went
  over (a possible click). Now only the lanes with sound are refilled (right after a jump that's one: the stems aren't
  there yet), and none of 11 runs went over, the longest render 4.1 ms (2026-11-26, `stembench/`). With other work
  busy on the same GPU (another app separating), 6 of 14 runs still went over once, never at a jump: at play start or
  in the first seconds after a load.

## Checking it

| Check | What it runs | What it says |
|---|---|---|
| `stems/.venv/bin/python tools/check_live_stems.py [--song F --ref F.stem.mp4 \| --library N]` | the helper alone, as the app drives it | stems add up to the mix, job by job equals one long job, seams, speed, quality against Best |
| `app/.build/…/livecheck <song> [--two <song>] [--out DIR]` | the real deck and scheduler, in real time, no window | stems after a load / jump, share played with stems, render times, the swap residual; WAVs to look at |
| `PhraseDJ --silent --always-draw --quit-after 34 --page "/twodeck?a=<uuid>&selftest=live" --shot x.png --shot-after 18` | the app | each second in PhraseDJ.log: the deck's line, the lanes drawn, what's separated, the page's frame rate |
| `stems/.venv/bin/python tools/audio_report.py A.wav B.wav [--at S]` | any WAVs | a PNG (waveform, spectrogram, level) and the clicks in each |
