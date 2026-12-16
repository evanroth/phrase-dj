# Working on Phrase DJ

Notes for people and coding agents working in this repo. `README.md` covers what the app is and how it's put together;
this file covers how to build it, run it, check it and debug it. `CLAUDE.md` is a link to this file.

## Run it

`make dev` builds and opens Phrase DJ. On main it pulls updates first. `make build` and `app/build.sh` build without
opening it. All three use `tools/setup.sh` to prepare the Python environments and models before launch.

`tools/dev.sh` (pass app options after it, e.g. `--no-controllers`) runs this folder's Phrase DJ, any worktree, beside
djay Pro and an installed copy:

- sets up what's missing, once: both venvs and the stem models (linked from the main checkout or a packaged app)
- starts this folder's server on its own port, with `--reload`: it starts again when its Python changes, and the app
  reloads its page when a page changes
- builds and opens the app. Quit it (⌘Q) and press Enter to rebuild and reopen it (Swift changes). Ctrl-C stops it all
- the server's and app's logs follow in the terminal as `[server]` and `[app]` lines

Songs saying "djay hasn't analysed this song yet" when djay has: the terminal needs Full Disk Access to read djay's
analysis (dev.sh warns).

## Set up by hand

- macOS on Apple Silicon, Xcode (or its command line tools), uv or native Python 3.14, ffmpeg and djay Pro for its library.
- Run `tools/setup.sh` for just the dependencies. It installs the pinned lists with `--no-deps`. Beatgrid builds
  from source with Rust (rustup). Without it, grids use Beat This! alone and Settings says so.
- Stem models go in `stems/models/` (gitignored). `tools/package.sh` lists the ones it needs (`MODELS`). Copy them from
  a packaged app's `Contents/Resources/models`, or download them. `stems/separate.py` says where each one comes from.

## Build and run

- `app/build.sh` builds `app/build/PhraseDJ.app`. `open app/build/PhraseDJ.app` starts it, and it starts the server
  (`phrasedj_server.py`) from this folder if one isn't running.
- A source build is in dev mode: "(dev)" in the window title and a Debug menu.
- A source build stops any other `phrasedj_server.py` on its port, including a packaged app's. To run beside an installed
  copy, give it its own port and leave the controllers alone:
  `PHRASEDJ_SERVER=http://127.0.0.1:8790 app/build/PhraseDJ.app/Contents/MacOS/PhraseDJ --no-controllers`
- Source and packaged builds share a bundle id (`local.djaypro.djdeck`), so they share settings and permissions.
- `tools/package.sh` makes the standalone app and DMG in `dist/`. It packages HEAD's server code, so commit first.
  `PHRASEDJ_TEST_BUILD=1` makes a test build with no release tag.

## Check your change

For beat grids, sections and automatic cues, prioritize accuracy on house, techno, disco, hip-hop and fast drum and
bass / jungle. Check each style separately. Listen for the first beat of builds, drops and vocal changes, and check
for half-time grids on fast tracks. Rock and older live recordings are secondary, not the tuning target.
Keep a fast path for laptops with weaker GPUs. Make heavier analysis optional on faster Macs and compare its
accuracy and processing time against the fast path.

There's no single test suite. CI (`.github/workflows/ci.yml`) lints, checks every page's scripts, runs the
self-contained Python checks, and builds the app and runs `mixcheck` and `mapcheck` when it changes. The rest need
djay's library, venvs or audio, so run the checks for what you touched:

- `make typecheck` (requires uv) checks Python types and deprecated APIs, then builds Swift with full concurrency
  checks and warnings as errors.
- Swift: `app/build.sh` must build cleanly. `deckcheck`, `mixcheck`, `mapcheck`, `reccheck` and `livecheck` (built
  beside the app; `swift build --show-bin-path` says where) measure the engine, the mixer, the controller mapping, the
  recorder and real-time stems (a real deck in real time, no window). `seencheck` reads djay's waveform off saved
  captures of its window (Learn grids from djay). Each file's header says how to run it.
- Learn grids from djay, live: with its mapping open in djay and a song of a djay playlist selected there,
  `PhraseDJ --no-controllers --silent --djay-learn <playlist id> <n>` learns n songs from it; "djay learn:" lines in the log.
- Python: `tools/check_*.py`. Each says at the top what it checks and whether it needs `phrasing/.venv`.
  `tools/check_live_stems.py` checks the real-time separator alone (`stems/LIVE.md`). `tools/check_estimates.py`
  covers which grid a song gets (djay's or Phrase DJ's own, Settings ▸ Library).
- Beat grids: `gridbench/eval_grid.py` scores a grid estimator against djay's grids on your library, and
  `gridbench/grid_report.py` draws the results. `research/beat-grids-2026-11` is the last full run: what was tested,
  how, the numbers, and how to run it again. `gridbench/seen_check.py` scores the grids learned from djay Pro 6's
  screen against djay 5's (a `--djay-learn … yardstick` run; its header says how).
- Stems, live and saved: `stembench/run_bench.py` measures every engine (quality on real studio stems and on our music,
  waits, clicks, speed) into `work/stem-bench/`, and `stembench/stem_report.py` draws `stembench/report.html`. Hours on
  the GPU: keep the Mac otherwise idle, or the timings mean little.
- Page logic: `node tools/check_pages.js` (every page's scripts parse, alone and together), `node tools/check_lights.js`
  and `node tools/autodj_drawcheck.js`.
- The whole app: `tools/selftests.py` runs the pages' self-tests one by one in the real app (silent, behind your
  windows, about 40 min) against a server already running from this folder, and fails any that crashes, logs a page
  error, FAIL or a frozen window, or makes the audio late. Each line also has the worst render, longest main-thread
  hold-up and peak memory; `--json` saves them to compare two branches. `--only` runs a few.
- Sound: `tools/audio_report.py` (stems venv) draws WAVs (waveform, spectrogram, level) as a PNG and finds clicks.
- UI changes: run the app and look. For an agent, without a person: `PhraseDJ --silent --always-draw --quit-after 30
  --page "/twodeck?a=<uuid>&selftest=live&theme=light" --shot out.png --shot-after 18` plays to no one, draws though
  hidden, and quits; a `?selftest=` writes what the page sees to `PhraseDJ.log` (twodeck.html has them all).
- BROADCAST: `--page "/video?selftest=cast&secs=30&then=<a twodeck selftest URL, encoded>"` opens the broadcast
  window and records; add `&radio=127.0.0.1:<port>&rpw=<password>` to stream to a local Icecast or Liquidsoap
  (Stuy Radio's `dev/sandbox.py` works), `&twkey=rtmp://127.0.0.1/…` for Twitch. `PHRASEDJ_TESTURLS=1` allows other
  hosts. Saved keys and passwords aren't touched.

## Debug

Logs live in `~/Library/Logs`:

- `PhraseDJ.log` is the app's log, with the page's notes and errors. `PhraseDJ.1.log` is the one before it.
- `PhraseDJ-server.log` is the server's log, time-stamped. `PhraseDJ-server.1.log` is from the previous start.
- `PhraseDJ/hangs` holds stack samples taken when the main thread stops answering for 2 s.
- `PhraseDJ/crashes` holds crash reports from sessions that ended without quitting.

Every launch starts the log with a `====` line: version, commit, macOS and Mac model. The app also logs these by itself:

- main-thread hangs, with a stack sample
- the page's scripts held up for over a second, or the page not answering
- the page's web process ending (the page is then reloaded)
- output device changes and engine restarts, with timings
- slow server requests (over 1 s)
- sleep and wake, memory pressure, and heat
- a set (`SetLog.swift`, lines starting `set:` and `action:`): every command the page sends the engine, with knobs,
  faders and scratches as one line once they settle; each deck's song, BPM and grid as it loads (`set_log.js`);
  AUTO-MODE's picks, transitions and why no next song was found; and while music plays, every 30 s, each process's
  CPU and memory, the GPU, the audio's worst render and late callbacks, and how far ahead live stems are. A deck's
  live stems falling behind is said as it happens; the set's summary comes at quit or after 3 minutes of silence
- in the server's log: each grid estimate, grid edit, downbeat move and stem separation

Tools:

- **Help ▸ Save Debug Report** zips the logs, samples, crash reports and the Mac's details onto the Desktop. Ask
  testers for this.
- **The Debug menu** (dev mode) can follow both logs in Terminal, sample the app, dump the server's threads,
  log every main-thread hold-up over 60 ms, and freeze the main thread for 5 s to check the hang watch.
- `kill -USR1 $(cat ~/Library/Logs/PhraseDJ/server-8777.pid)` dumps every server thread's stack into its log.
- Safari ▸ Develop ▸ (this Mac) ▸ Phrase DJ opens the Web Inspector on the page.
- Dev mode can be set with `--dev` or `PHRASEDJ_DEV=1`, or turned off with `PHRASEDJ_DEV=0`.

## Conventions

- `NOTES/` (to-test list, plans, reviews, the licence audit) is its own private repo, `evanroth/phrase-dj-notes`,
  checked out inside this folder and ignored here. Commit notes there: `git -C NOTES commit …`, `git -C NOTES push`.
- Match the code around you. Comments say what something does and why, briefly. The code shows the how.
- The Swift package uses Swift 5 language mode and builds arm64 (`app/build.sh` forces it).
- Log with `djLog` in the app and `engineLog` in DeckEngine. Log one line per event, never per tick or audio block.
- Keep the main thread free. CoreAudio, file and network calls on it freeze the window while the music plays on.
