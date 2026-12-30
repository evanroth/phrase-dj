# Phrase DJ

A DJ app for the Mac. It reads your djay Pro library (playlists, cues, BPM, keys) and the analysis djay 5 or earlier
made (beat grids, song structure), splits songs into stems, finds their phrases (intro, verse, chorus, bridge…) and
mixes on those phrases. Songs with no djay grid (or every song, if you choose in Settings ▸ Library) get Phrase DJ's
own beat grid, made from the audio (`estimate_worker.py`; how it compares with djay's: `research/beat-grids-2026-11`).
djay Pro 6 keeps the analysis it makes in a form other apps can't read, so songs only djay 6 has analysed get Phrase
DJ's own grid too. When Phrase DJ makes a grid it also estimates the song's key locally with
[S-KEY](https://github.com/deezer/skey), or with its built-in key profiles if the model is unavailable.

Phrase DJ works alongside djay Pro. djay Pro is a product of Algoriddim; Phrase DJ is not made or endorsed by
Algoriddim. Phrase DJ only reads djay Pro's library. It writes hot cues back only if you turn that on in Settings ▸
Library.

Website: <https://phrasedj.evan-roth.com>

## Modes

- **TWO DECK / FOUR DECK** (`twodeck.html`): decks with stem lanes and waveforms coloured by section.
  **Settings ▸ Library ▸ Auto-cues for new songs** sets what the pads do the first time you load a song: use your saved cues and loops (default) or jump to sections.
  Switch **Auto-cues** on a deck to change that song’s setting. Phrase DJ remembers it across decks.
  The current section appears under the title. Turn off **Stems** for a single waveform.
- **AUTO-MODE** (`autodj.html`, `autodj/`): mixes a playlist by itself, phrase to phrase, and can export the mix. Downloaded songs work without saved stems; beat-grid analysis must be ready.
- **MASHUP** (`mashup.html`): an acapella over an instrumental, matched in key and tempo.
- **PHRASE EDITOR** (`viz_template.html`): edit a song's sections, beat grid and cues.
- **VIDEO** (`video.html`, `videowave.html`, `video3d.js`): visuals driven by the mix.
- **BROADCAST** (`broadcast.html`, the antenna button in the top bar): your mix, live (see below).
- **Settings** (`settings.html`): themes, controller mappings, stems, the library and where beat grids come from.

## Broadcasting

The antenna button opens BROADCAST. One encoder (AAC, 192 kbps) feeds every destination at once, so you can go live
in several places together:

- **Friends**: a private link. Your Mac serves the stream, and friends listen in a browser.
- **Twitch**: public, with a picture (the Phrase DJ window, the VIDEO output or a card). Needs your stream key.
- **Internet radio**: a station's DJ input (Icecast), encrypted (TLS) when the station has it. The show's name and
  each song's title go to the station.
- **Recording**: what went out, saved to `~/Music/Phrase DJ Broadcasts`.

To go live on [Stuy Radio](https://stuyradio.org):

1. Open BROADCAST and press **Stuy Radio** under Internet radio. It fills in `stuyradio.org`, port `8006`, mount
   `/live`, user `source` and TLS.
2. Copy the password from the station's Control Center (Live & Talk ▸ Live DJ input) and press **Save**. It's kept
   in the Keychain.
3. Fill in **Your show** at the top: listeners see its name.
4. Press **Go live on the radio**. The music on the station fades out, and listeners hear you about 4 seconds late.
   Press **Stop radio** to end the show.

Another station works the same way: type its address, port, mount, user and password. A station that only takes MP3
or Shoutcast needs BUTT instead; BROADCAST has the steps.

## Keyboard

TWO DECK and FOUR DECK work without a controller. Phrase DJ's own layout puts deck 1 under the left hand and deck 2
under the right:

| | Deck 1 | Deck 2 |
|---|---|---|
| Hot cues 1-4 (an empty one is set; shift clears) | `1` `2` `3` `4` | `7` `8` `9` `0` |
| Stems on / off: vocals, melody, bass, drums (shift: alone) | `Q` `W` `E` `R` | `U` `I` `O` `P` |
| Nudge slower / faster (held) | `A` `S` | `J` `K` |
| Jump back / forward a bar (shift: 8 bars) | `D` `F` | `L` `;` |
| CUE, PLAY, SYNC | `Z` `X` `C` | `M` `,` `.` |
| Load the song you clicked in the library | ⌘← or shift `G` | ⌘→ or shift `H` |

Space plays or stops the last deck you used. Enter opens the library. Drag its centered handle up to expand it or down
to return to the decks. A quick flick snaps it into place; clicking the handle toggles it too.
Up and Down select the previous or next library track without loading it, keeping the selected row in view.

Settings ▸ Keyboard switches to djay Pro's layout, changes any key (click it, press the new one) and saves your own
sets, which you can export and share. The layouts are plain `"key": "action"` lists in `keyboard_map.js`.

## How it's built

- `app/`: the Swift app (macOS, Apple Silicon). It shows the pages and plays the audio.
- `phrasedj_server.py`: a local Python server (port 8777) that serves the pages and reads the library.
- `phrasing/`: finds a song's sections (see `phrasing/README.md`).
- `stems/`: stem separation. A song with no STEM file is separated while it plays (real-time stems:
  `stems/LIVE.md`). Saved stems are separated offline, for
  good (`stems/separate.py`), at Best or with Meta's Stem Fission (`stems/fission`, experimental).
- `controllers/`: MIDI mappings. The Traktor Kontrol S3 is read over HID (`app/Sources/PhraseDJ/KontrolS3.swift`). The
  controllers that work as soon as they're plugged in (DDJ-FLX4, DDJ-400, Mixtrack Platinum FX, Inpulse 500, Mixtour
  Pro …) are made by `tools/make_controllers.py` from djay Pro's and Mixxx's mappings, checked against each other
  (`tools/controller_specs.py` says what neither does); the DDJ-REV1's by `tools/make_ddj_rev1.py`.
- `spotify_sync.py`: Spotify login and playlist sync (Settings ▸ Library ▸ Spotify). Each track is found on YouTube and
  downloaded with yt-dlp into the data folder's `Spotify/`. Source builds only: the installer leaves it out.
  The Spotify sidebar filters playlists by fully synced, partially synced, or not synced, using their last-read tracks.
  Open a playlist to update its status. Missing track lists or a disconnected drive show an unavailable status.
- `djson/`: DJSON, an open format for DJ metadata (its own licence, `djson/LICENSE.md`).

## Running it from the source

You need macOS on Apple Silicon, Xcode's command line tools, uv or native Python 3.14, ffmpeg and djay Pro (for its library).

Run `make dev` to build and open Phrase DJ. On main it pulls updates first. `make build` builds without opening
the app. Both prepare the Python environments and link available stem models automatically. For live reload, use
`tools/dev.sh` instead.

The first run asks where djay Pro's library is and where Phrase DJ should keep its files.

Stem separation disables [ONNX Runtime telemetry](https://github.com/microsoft/onnxruntime/blob/v1.32.0/docs/Privacy.md)
by default. To opt in to Microsoft diagnostics, launch with `ORT_DISABLE_TELEMETRY=0`.

`tools/package.sh` makes the standalone app and DMG (its own Python, ffmpeg and stem models inside).

`AGENTS.md` has the rest of the developer notes: the stem models, checks, logs and debugging.

## Licence

Phrase DJ is free software under the GNU General Public License, version 3 or later (`LICENSE`). Copyright (C) 2026
Evan Roth.

The name "Phrase DJ" and its logo aren't covered by the GPL. If you share a changed version, give it a different name
and icon. `NOTICE.md` has the details and lists the parts under other licences.
