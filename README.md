# Phrase DJ

A DJ app for the Mac. It reads your djay Pro library and analysis (beat grids, cues, keys), splits songs into stems,
finds their phrases (intro, verse, chorus, bridge…) and mixes on those phrases.

Phrase DJ works alongside djay Pro. djay Pro is a product of Algoriddim; Phrase DJ is not made or endorsed by
Algoriddim. Phrase DJ only reads djay Pro's library. It writes hot cues back only if you turn that on in Settings ▸
Library.

Website: <https://phrasedj.evan-roth.com>

## Modes

- **TWO DECK / FOUR DECK** (`twodeck.html`): decks with stem lanes and waveforms coloured by section.
- **AUTO-MODE** (`autodj.html`, `autodj/`): mixes a playlist by itself, phrase to phrase, and can export the mix.
- **MASHUP** (`mashup.html`): an acapella over an instrumental, matched in key and tempo.
- **PHRASE EDITOR** (`viz_template.html`): edit a song's sections, beat grid and cues.
- **VIDEO** (`video.html`, `videowave.html`, `video3d.js`): visuals driven by the mix; broadcast to Twitch
  (`broadcast.html`).
- **Settings** (`settings.html`): themes, controller mappings, stems, the library.

## How it's built

- `app/`: the Swift app (macOS, Apple Silicon). It shows the pages and plays the audio.
- `djay_server.py`: a local Python server (port 8777) that serves the pages and reads the library.
- `phrasing/`: finds a song's sections (see `phrasing/README.md`).
- `stems/`: stem separation. A song with no STEM file is separated while it plays (real-time stems:
  `stems/LIVE.md`). Best stems are separated offline and saved, for good (`stems/separate.py`).
- `controllers/`: MIDI mappings. The Traktor Kontrol S3 is read over HID (`app/Sources/DJDeck/KontrolS3.swift`).
- `djson/`: DJSON, an open format for DJ metadata (its own licence, `djson/LICENSE.md`).

## Running it from the source

You need macOS on Apple Silicon, Xcode's command line tools, Python 3, ffmpeg and djay Pro (for its library).

```
python3 -m venv phrasing/.venv && phrasing/.venv/bin/pip install -r phrasing/requirements.txt
python3 -m venv stems/.venv && stems/.venv/bin/pip install -r stems/requirements.txt
app/build.sh                      # builds app/build/PhraseDJ.app
open app/build/PhraseDJ.app       # starts the server too
```

The first run asks where djay Pro's library is and where Phrase DJ should keep its files.

`tools/package.sh` makes the standalone app and DMG (its own Python, ffmpeg and stem models inside).

Checks that need no person and no window, for agents too: `livecheck` (built beside the app) plays real-time stems
through a real deck. `tools/check_live_stems.py` checks the separator alone. `tools/audio_report.py` turns WAVs into
a picture and finds clicks. The app takes `--silent --always-draw --quit-after <s>` with `--page …&selftest=…` and
`--shot`, and writes what it sees to `~/Library/Logs/DJDeck.log`. `stems/LIVE.md` has the commands.

## Licence

Phrase DJ is free software under the GNU General Public License, version 3 or later (`LICENSE`). Copyright (C) 2026
Evan Roth.

The name "Phrase DJ" and its logo aren't covered by the GPL. If you share a changed version, give it a different name
and icon. `NOTICE.md` has the details and lists the parts under other licences.
