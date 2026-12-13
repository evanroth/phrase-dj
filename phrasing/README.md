# Phrasing analysis

Finds a track's sections (intro, verse, chorus, breakdown, outro…) and moments like "drums in", using djay Pro's beat grid as the bar ruler. It only reads djay's data. Results and caches are written inside this folder.

## Setup (once)
```
python3 -m venv phrasing/.venv
phrasing/.venv/bin/pip install -r phrasing/requirements.txt
```

## Use
```
phrasing/.venv/bin/python phrasing/analyze.py "Watermelon Man"     # table in the terminal
phrasing/.venv/bin/python phrasing/analyze.py --all                # whole library -> phrasing/out/
phrasing/.venv/bin/python phrasing/evaluate.py                     # benchmark against your hot cues
```
The track viewer (`phrasedj_server.py`) shows the result in a Phrasing panel and as a section band on the waveform.

## How it works
1. **Features per bar** (`features.py`). The audio file is decoded with ffmpeg. Per bar we measure loudness, timbre (MFCC), harmony (chroma), and drum/bass/mid-range energy, using a harmonic/percussive split. If the audio file can't be found, djay's own waveform and onset data are used instead, which is coarser.
2. **Boundaries** (`segment.py`). Novelty measures how much the sound changes at each bar line. The phrase grid's phase is estimated, then a search picks boundaries that follow strong changes while preferring 4/8/16/32-bar lengths.
3. **Labels** (`label.py`). Sections are compared bar by bar in order, so a repeated chord sequence matches. Similar sections share a letter, and the number of letters is chosen per song. Roles are guesses from energy, drums and repetition.

## Accuracy (held-out half of the library, 328 tracks, 731 on-beat hot cues)
| Method | Cue within ±1 bar | Exact bar | Bars per boundary |
|---|---|---|---|
| Every 8 bars, estimated phase | 63% | 55% | 8.1 |
| Every 4 bars | 85% | 59% | 4.1 |
| Phrasing analysis | 82% | 71% | 7.2 |

Limits: boundaries are much more reliable than role names. "Vocal range" is mid-frequency tonal energy, so lead instruments count too. Live and jazz forms often don't follow the 8-bar grid.
