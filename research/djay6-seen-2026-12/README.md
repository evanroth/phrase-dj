# Grids learned from djay Pro 6's screen, against djay 5's (2026-12-16)

How reliable and how accurate are the beat grids that Settings ▸ Library ▸ Learn grids from djay reads off djay Pro 6's
window (`djay_seen.py`, `DjayLearn.swift`)? djay 6 encrypts its analysis, so there's no exact djay 6 grid to check
against. Most songs in the library also have djay 5's grid, which djay 6 mostly draws too, so that's the yardstick.

## Method

- Songs: djay's `+2026` folder, 153 songs, 145 with a djay 5 grid. Mostly hip-hop and untagged. By tag, 10 techno, 6
  disco/funk and 1 house; by djay 5's tempo, 47 below 90 BPM, 46 at 90–110, 32 at 110–135, 16 at 135–160 and **none
  above 160 BPM** (no drum and bass).
- Two full runs with `PhraseDJ --no-controllers --silent --djay-learn <playlist> 160 yardstick[+again]`:
  - **r1** at djay's usual window size (1304 points wide);
  - **r2** at 1440 points wide: another zoom, so every line falls on other pixels.
- `gridbench/seen_check.py` keeps each run's readings in `work/seen-check/<run>/`. It works every song out again with
  today's `djay_seen`, then scores it against djay 5's grid as djay plays it (your edits in djay applied):
  - **match:** the same tempo, 90% of djay 5's beats within 35 ms, the same beat 1, and 95% of beats within 20 ms;
  - otherwise the kind of difference: tempo, beat 1, a shifted or a different grid.
- Where a song differs, three things tell whose difference it is:
  - **the other run (r2):** a reading error moves with the zoom, and djay 6's own grid doesn't;
  - **djay 6's own library data:** its BPM, its Magic Cue bar points, and the grid `djay_hints` rebuilds from them;
  - **the audio:** onset strength on each grid's beats over that between them. It judges tempo and timing, not beat 1.

## Results

**Reliability.**
- Both runs:
  - no song was taken for another (each learned length matches the library's within 1.5 s);
  - 21.5 s a song;
  - 4 songs show no grid in djay.
- r1:
  - learned 151 of the 153 songs;
  - 4 screenshots couldn't be read and were retaken;
  - stalled once for 2½ hours on a screen capture that never answered (now cut off after 10 s and retried).
- r2:
  - learned 149;
  - 3 couldn't be read;
  - one title ("Kuny") misread twice, so it wasn't recognised.

**Accuracy against djay 5** (r1; r2 within 2 points):

| | songs | match | \|error\| median | 95th percentile, median song | worst song |
|---|---|---|---|---|---|
| all | 141 | 110 (78%) | 2.4 ms | 6.6 ms | 34 ms |
| djay 5 grid bends | 107 | 83 (78%) | 2.3 ms | 6.2 ms | 34 ms |
| djay 5 grid straight | 34 | 27 (79%) | 3.2 ms | 10.5 ms | 34 ms |

On songs at djay 5's tempo:
- 93.5% of beats are within 10 ms and 97.4% within 20 ms;
- the bias is +0.3 ms (no constant offset);
- drift from start to end is 1.7 ms typically.

No tempo band or style differs much.

**Repeatability at another zoom** (r1 against r2, 137 songs):
- the same tempo on all 137, and the same beat 1 on 134;
- the readings differ by 2.4 ms typically, 6.6 ms at the 95th percentile, and 16 ms on the worst song.

That's about the whole error against djay 5 on the songs that match, so the remaining error is the reading's own.

**The 31 songs that differ from djay 5:**
- **26 read the same at both zooms,** so djay 6 draws them that way:
  - 9 differ only in beat 1;
  - 4 in tempo: djay 6 at half time, or ×1.19;
  - 1 is shifted 126 ms (God Lives Through);
  - 11 are a different grid, and 1 has loose timing.
- **What backs that up for those 26:**
  - 10 have grid edits made in djay;
  - for 4, the grid rebuilt from djay 6's own library data agrees with the reading.
- **3 read differently at the other zoom,** so they're reading errors: Fantastic Damage, Oblighetto, Chrome.
  - Cause, found afterwards: each lost shots in r1 (1 to 3 seeks the app couldn't read, dropped without a word), and
    the grid was guessed across the hole. 6 songs in r1 lost shots, none in r2 or r0. Since then the app tries a shot
    three times and logs one it can't read, and `djay_seen.solve` reports unseen spans as `holes`: such a song is
    learned again in the next run.
- **2 weren't read in r2:** Roads and flurry.
- **The audio's verdict:**
  - djay 5's grid sits better on the beat for 8 songs: sade you will, God Lives Through, Secret Tunnel, WE GOT IT
    ALL, Takin' Care Of Business, Victim of Yo' Own Shit, Oblighetto and Fantastic Damage;
  - the learned grid is better for 3: The Ballad of St Nick's Park, Souls of Mischief, Roads;
  - the rest are even, mostly beat 1 only.

**In short:**
- The reading is faithful to what djay 6 draws for about 97% of songs, typically within 2–3 ms, with the same tempo
  every time.
- djay 6's own grid differs from djay 5's on about 1 song in 5, mostly beat 1.
- For songs only djay 6 has analysed, the learned grid is as good as djay 6's.
- Still to check:
  - fast drum and bass / jungle, since this folder has no songs above 160 BPM;
  - more house, techno and disco.

## Run it again

See `gridbench/seen_check.py`'s header. In short:
1. Select a song of the playlist in djay.
2. Run `--djay-learn <playlist> <n> yardstick` (or `yardstick+again` to read songs learned before as well).
3. Run `seen_check.py keep <run> --since <start> --log-from <line>`.
4. Run `seen_check.py score <run> --retest <another run> --audio`.

`keep` takes the yardstick grids back out of the library's data: for songs with a djay 5 grid, they're never used.
