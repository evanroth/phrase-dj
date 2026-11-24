# DJSON

**An open file format for DJ metadata: beat grids, tempo, key, sections and cue points, in one small JSON file per song.**

Version 0.1, a working draft. "DJSON" is a working title, and anything here may change before 1.0.

DJing software spends a lot of effort working out where the beats, bars and sections of a song are, and DJs spend more
fixing it by hand. Today that work is locked inside each app's own database. DJSON keeps it in a plain file that sits
next to the song, so it goes wherever the music goes, and any software can read it.

## The file sits beside the song

```
Music/
  Song.mp3
  Song.mp3.djson        ← its beat grid, key, sections and cues
  Other Song.flac
  Other Song.flac.djson
```

- **Named after the whole file name.** `Song.mp3` gets `Song.mp3.djson`, so `Song.mp3` and `Song.flac` in one folder
  never share a file. Readers also accept `Song.djson`.
- **Move the folder and the data moves with it.** This works between computers, drives and apps, with no database to
  export or import.
- **The audio is never touched.** Nothing is written into the music files, and a DJSON file holds no audio.
- **Matched by fingerprint, not by name.** Each file carries a hash of the audio it was made on (one that survives
  retagging). A file renamed apart from its song is still found, and data is never applied to the wrong recording.
- **Proposals, not overwrites.** Software that finds a DJSON file shows what differs from what it has, and applies it
  only when you accept.
- **A fallback for songs with no folder.** Streaming tracks, and folders that can't be written to, keep the file in the
  app's own storage instead.

## What's in a file

Every statement says where it came from (your own edit, or an analyser and its version) and how confident it is. A
complete, valid file can be this short:

```json
{
  "djson": "0.1",
  "kind": "submission",
  "audio": { "hashes": [{ "alg": "packets-sha256-v1", "value": "60c763b5…" }] },
  "timeline": { "decoder": { "name": "ffmpeg" }, "calibration": "measured" },
  "claims": [{
    "type": "beatgrid",
    "value": { "last": { "t": 0.412, "bpm": 124.0 } },
    "provenance": { "kind": "machine", "analyzer": { "name": "Example Analyzer", "version": "1.0" } }
  }]
}
```

It says: on this audio, an analyser found a steady 124 BPM starting 0.412 seconds in, and nobody has checked it.

Claims can be a `beatgrid` (including tempo changes and time signatures), `key`, `sections` (intro, verse, chorus,
drop…), musical `events` (where drums, bass or vocals come in) and `cues`. Software can add its own data under `ext`
without breaking anyone else's reader.

## In this repository

| File | What it is |
|---|---|
| [`SPEC.md`](SPEC.md) | The specification |
| [`djson-0.1.schema.json`](djson-0.1.schema.json) | JSON Schema for version 0.1 |
| [`examples/`](examples/) | A submission and a consensus document |
| [`djson.py`](djson.py) | Reference code: load, check, save and hash (Python, standard library only; hashing needs ffmpeg) |

```python
import djson
doc = djson.load("Song.mp3.djson")   # keeps anything it doesn't understand
problems = djson.check(doc)          # [] when all is well
djson.save(doc, "Song.mp3.djson")
```

## Used by

- Phrase DJ exports a song's data as a DJSON file beside it and reads DJSON files back as
  proposals.

## Taking part

The format is meant to change in public. Open an issue to propose a change, ask a question or report how it fits your
software. Section 12 of the spec covers how new ideas are tried out and how older software keeps working when they are.

## License

The specification, schema and examples are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The code is
under MIT. See [LICENSE.md](LICENSE.md).
