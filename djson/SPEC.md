# DJSON: DJ metadata as JSON

**Version 0.1, working draft, 2026-11-07. "DJSON" is a working title. Not stable: anything here may change before 1.0.**

This specification is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Anyone may use, implement
or adapt it, including in commercial software, with credit. Reference code for reading and writing DJSON will be under the
MIT license.

DJSON describes what is known about one piece of audio for DJing: its beat grid, tempo, key, sections and cue points. It
also records who or what produced each statement and how far to trust it. A DJSON file holds no audio.

The words MUST, SHOULD and MAY are used as in RFC 2119.

## 1. Guiding principles

When two choices conflict, these decide. The first three come first.

1. **Easy to understand:** someone should be able to read a DJSON file and this document and follow them without special
   tools or music software experience. Plain names beat clever ones, and a small file for a simple song stays small.
2. **Open:** the format is free to implement, with no fee, account or permission needed. Changes are proposed and discussed
   in public, and shared data can always be downloaded and taken elsewhere.
3. **Flexible:** the format should be able to grow and change as more people use it. New ideas can be tried without
   asking anyone, and older software keeps working when it meets something new (section 12).
4. **Portable:** one small file per song, usable by any software.
5. **Honest:** every statement says where it came from and how confident it is. Unknown stays unknown.
6. **Comparable:** many submissions for one song can be compared and combined, field by field.
7. **Correct on other copies:** data made on one copy of a song can be checked and moved onto another copy.

A complete, valid file can be this short:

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

It says: on this audio, an analyzer found a steady 124 BPM, starting 0.412 seconds in, and nobody has checked it.

DJSON doesn't cover playlists, crates, play history, waveforms or stems. Waveforms can be regenerated from the audio, and
stems are audio.

## 2. Files

- **Encoding:** a DJSON document is UTF-8 JSON (RFC 8259). JSON was chosen over XML for its size and how widely it's
  read.
- **Extension:** `.djson`. Provisional media type: `application/vnd.djson+json`.
- **Sidecar (the usual place):** a song's DJSON file sits beside its audio, in the same folder, named after the full
  audio filename: `Song.mp3` → `Song.mp3.djson`, `Song.stem.mp4` → `Song.stem.mp4.djson`. Copying or moving the folder
  then takes the data with the music, to another computer or another app, with no database. Keeping the audio's
  extension means two versions of a song in one folder (`Song.mp3`, `Song.flac`) never share a file.
  - **Writers** SHOULD write the sidecar there. Where they can't (no local file, as with streaming; a folder that can't
    be written), they keep the file in their own storage instead.
  - **Readers** SHOULD look for, in order: `<full filename>.djson`; the filename without its extension(s)
    (`Song.djson`, `Song.stem.djson`), as people and other software may name it; then a `.djson` file in the same folder
    whose `audio.hashes` match the audio, for a pair renamed apart.
  - A sidecar found this way is a proposal like any other DJSON file: a reader shows what differs, and doesn't apply it
    unasked.
- **Audio files stay untouched:** DJSON data MUST NOT require writing to the audio file. A sidecar can be missing or out
  of date, so readers always check `audio.hashes` (section 4) rather than trusting the filename.

Top level:

| Field | Required | Meaning |
|---|---|---|
| `djson` | yes | Spec version, `"0.1"` |
| `kind` | yes | `submission` (one source's statements) or `consensus` (computed from many, section 9) |
| `audio` | yes | Which audio this is (section 4) |
| `timeline` | yes | What the times are measured against (section 5) |
| `alignment` | no | Data for finding the offset on another copy (section 6) |
| `claims` | yes | The statements (section 7) |
| `ext` | no | Vendor data, keyed by reverse domain name (section 12) |

## 3. Time

All times are in **seconds from the start of `timeline`**, as JSON numbers. Writers SHOULD keep at least four decimal
places. Seconds were chosen over sample frames because they don't depend on sample rate.

## 4. `audio`: identity

```json
"audio": {
  "hashes": [{ "alg": "packets-sha256-v1", "value": "…" }],
  "fingerprint": { "alg": "chromaprint", "version": 2, "value": "AQAA…", "seconds": 214 },
  "externalIds": { "acoustid": "…", "musicbrainzRecording": "…", "isrc": "…" },
  "codec": "mp3",
  "tags": { "title": "…", "artist": "…" }
}
```

`hashes` MUST hold at least one entry when the audio file was available to the writer. Later versions may add methods, and
readers ignore any `alg` they don't know.

| `alg` | Definition | Matches |
|---|---|---|
| `packets-sha256-v1` | SHA-256 of the first audio stream's compressed packets, in order, with no decoding. Bytes from tags at the end of the file (ID3v1, APE) are left out, even where a demuxer counts them into the last packet | The same encode, whatever its tags or container padding |
| `pcm-sha256-v1` | SHA-256 of decoded signed 32-bit little-endian samples, at the native rate and channels. **Lossless sources only** | The same audio in any lossless format |

`djson.audio_hashes` is the reference implementation of both. For `pcm-sha256-v1` this command is equivalent:

```sh
ffmpeg -v error -i FILE -map 0:a:0 -c:a pcm_s32le -f hash -hash sha256 -
```

For `packets-sha256-v1` there's no single-command equivalent: `ffmpeg -c copy -f hash` includes a trailing ID3v1 tag in
an MP3's last packet, so editing that tag would change the hash.

A hash of the whole file MUST NOT be used, because editing a tag changes it. `pcm-sha256-v1` MUST NOT be used on lossy
audio, because decoders aren't guaranteed to produce identical samples.

`fingerprint` identifies the recording across different encodes. It is required for submissions to a shared repository
and optional otherwise. `tags` are hints for display and MUST NOT be used to establish identity, since people retitle
songs. Different edits of a song (radio, extended) are different audio, even if a fingerprint service groups them.

## 5. `timeline`: what the times mean

```json
"timeline": {
  "sampleRate": 44100,
  "frames": 9437184,
  "decoder": { "name": "ffmpeg", "version": "8.0" },
  "calibration": "measured"
}
```

The same MP3 can start at a different moment in different decoders. Mixxx's Rekordbox importer, for example, applies
corrections of up to 50 ms depending on the file and decoder. So a time has no exact meaning without its decoder.

`frames` is the decoded length. `calibration` says how the claims' times relate to `decoder`:

- `measured`: the times were produced on, or measured against, this decoder's output.
- `assumed`: the times came from elsewhere, such as another application's analysis, and were not checked against this
  decoder. They may be off by tens of milliseconds, so readers MUST verify them (section 8), even on an exact hash match.

## 6. `alignment`: fitting data to another copy

**Experimental. The algorithm will be fixed only after the alignment test in `NOTES/djson-plan.md`.**

A fingerprint says two files are the same recording, but it's too coarse to line up beats. By our calculation from its
published parameters, Chromaprint advances about 124 ms per step. `alignment` holds short rhythm outlines from the
writer's copy, which a reader correlates against its own copy:

```json
"alignment": {
  "alg": "onset-v0",
  "hz": 200,
  "windows": [{ "t": 30.0, "data": "<base64 of unsigned 8-bit onset strength values>" }]
}
```

- Writers SHOULD include three or more windows of about 10 seconds, spread across the song.
- The result is `t_reader = rate × t_writer + offset`. Several windows are needed to measure `rate`, which catches
  speed differences such as those in vinyl rips.
- Windows MUST be too coarse to reconstruct listenable audio.

## 7. `claims`

A claim is one source's statement about one aspect of the song. A document MAY hold several claims of the same type.

```json
{
  "type": "beatgrid",
  "value": { },
  "provenance": { },
  "confidence": { },
  "visibility": "public"
}
```

| Field | Required | Meaning |
|---|---|---|
| `type` | yes | `beatgrid`, `key`, `sections`, `events`, `cues` or an `x-` type. Others are reserved, including `loudness` |
| `value` | yes | Depends on the type, below |
| `provenance` | yes | Who or what made it (7.1) |
| `confidence` | no | How far to trust it (7.2). Absent means unknown |
| `visibility` | no | `private` (default) or `public` (7.3) |
| `alternatives` | no | Other readings: `[{ "value": …, "share": 0.13, "support": … }]`. `share` is meaningful only in consensus documents, and `support` only appears there |
| `verification` | no | The result of checking this claim against audio (section 8) |
| `support`, `status` | consensus only | Section 9 |
| `id` | no | `sha256:` of the claim's `type` and `value`, canonicalized with RFC 8785. Lets a repository spot identical statements |

### 7.1 `provenance`

```json
"provenance": {
  "kind": "human-edited",
  "tool": { "name": "Phrase DJ", "version": "0.1.0-beta.1" },
  "analyzer": { "name": "djay Pro", "version": null },
  "createdAt": "2026-11-07T08:33:00Z",
  "author": "opaque-pseudonym"
}
```

| `kind` | Meaning |
|---|---|
| `machine` | Automatic analysis, not reviewed by a person |
| `imported` | Read from another system whose own origin is unknown, such as a file tag |
| `human-confirmed` | A person checked it and kept it unchanged |
| `human-edited` | A person changed it. `analyzer` names what they started from, if known |
| `consensus` | Computed by a repository (section 9) |

`tool` is the software that wrote the claim, and `analyzer` is what produced the underlying data. For `machine` claims
`analyzer` is required, with its version when known, because identical output from one analyzer version is one opinion,
however many people submit it. `author` is optional and MUST NOT be anything that identifies a person.

### 7.2 `confidence`

```json
"confidence": { "overall": 0.86, "tempo": 0.95, "beats": 0.9, "downbeat": 0.7, "basis": "consensus" }
```

Each value is a number from 0 to 1: the estimated probability that this aspect is right, within the tolerance in section
9.2. Aspect fields depend on the claim type.

| `basis` | Meaning |
|---|---|
| `self-reported` | The analyzer's own score. Not comparable between analyzers |
| `calibrated` | Tested against reference data |
| `consensus` | Computed by a repository from independent sources |

- Writers MUST NOT invent a confidence value. If there isn't one, leave it out.
- A person's review is recorded in `provenance.kind`, not by setting confidence to 1.
- Readers MUST NOT compare `self-reported` values from different analyzers.

### 7.3 `visibility`

`private` claims MUST NOT leave the user's machine. Claims are private unless explicitly marked `public`, and only the
user's own action should mark them so. Cue points and notes are personal, so software SHOULD NOT make them public by
default.

### 7.4 `beatgrid`

```json
"value": {
  "markers": [{ "t": 0.412, "beatsToNext": 64 }],
  "last": { "t": 31.380, "bpm": 124.0 },
  "meter": [{ "fromBeat": 0, "beatsPerBar": 4, "downbeat": 0 }],
  "bpm": 124.0
}
```

- `markers` is zero or more points where the tempo may change. Beats are evenly spaced from each marker to the next, so
  `beatsToNext` beats fit between them.
- A marker MAY have a slightly negative `t`: some grids place a beat just before the audio starts.
- `last` is required: the final marker and the tempo from there on. A steady song has empty `markers`, and `last` sits on
  its first beat.
- The grid continues past both ends at the nearest tempo, as far as the audio goes.
- **Beat numbering:** beat 0 is the first marker's beat (`last` if `markers` is empty). Beats before it are negative.
- `meter` is optional, and leaving it out means the bars are unknown. Otherwise it's one or more entries in beat order.
  `downbeat` is the number of a beat that starts a bar. Readers that don't support meter changes use the first entry.
- `bpm` is the tempo to display. For a varying song, the writer chooses the most representative one.
- **A grid that moves beat by beat:** use one marker per beat with `beatsToNext: 1`. Writers MAY merge markers when every
  beat stays within 1 ms.

Confidence aspects: `tempo`, `beats`, `downbeat`, `overall`.

### 7.5 `key`

```json
"value": {
  "key": "Bb minor",
  "tuningHz": 440.0,
  "changes": [{ "t": 92.5, "key": "C minor" }]
}
```

`key` is one of 24 fixed spellings: `C`, `Db`, `D`, `Eb`, `E`, `F`, `F#`, `G`, `Ab`, `A`, `Bb`, `B` followed by ` major`,
and `C`, `C#`, `D`, `Eb`, `E`, `F`, `F#`, `G`, `G#`, `A`, `Bb`, `B` followed by ` minor`. Display notations such as Camelot
are for the application to derive. `tuningHz` and `changes` are optional.

### 7.6 `sections`

```json
"value": {
  "items": [
    { "t": 0.412, "label": "intro", "bar": 1, "beat": 1, "note": "", "confidence": { "boundary": 0.9, "label": 0.6 } },
    { "t": 16.203, "label": "verse", "bar": 9, "beat": 1 }
  ],
  "end": 214.5
}
```

- `t` is the authority for where a section starts. `bar` and `beat` (both counted from 1) are hints, since they are only
  meaningful against one grid.
- A section ends where the next starts. The last ends at `end`.
- **Labels:** `intro`, `verse`, `prechorus`, `chorus`, `bridge`, `break`, `buildup`, `drop`, `instrumental`, `outro`,
  `other`, or an `x-` label. `label` may be null if only the boundary is known.
- Boundaries and labels have separate confidence, because a boundary can be reliable while its name is a guess.

### 7.7 `events`

Moments rather than spans, such as an instrument coming in.

```json
"value": { "items": [{ "t": 8.731, "what": "drums", "change": "in" }] }
```

`what` is `drums`, `bass`, `vocals`, `melody` or an `x-` value. `change` is `in` or `out`.

### 7.8 `cues`

```json
"value": {
  "items": [{ "t": 16.203, "end": 31.692, "kind": "loop", "index": 0, "label": "Verse loop", "color": "#FF8C00" }]
}
```

`kind` is `hotcue`, `main`, `loop`, `jump`, `intro`, `outro`, `marker` or an `x-` value. `end` is for ranges. `index` is the pad number,
counted from 0.

## 8. Reading

Given an audio file and DJSON data, a reader:

1. **Identifies:** computes its own `packets-sha256-v1` (and `pcm-sha256-v1` if lossless) and compares them with
   `audio.hashes`.
2. **Places the times:**
   - Same hash, same decoder, `calibration` `measured`: use the times as they are.
   - Anything else: find `rate` and `offset` from `alignment` and apply them to every time. If that isn't possible, the
     data is unverified.
3. **Verifies:** scores beat positions against onsets in its own audio. If the score is poor, it treats the claim as
   unverified. It MAY record the outcome:
   `"verification": { "alg": "…", "score": 0.92, "offset": 0.026, "rate": 1.0 }`.
4. **Chooses per claim type**, highest first:
   1. The user's own local data
   2. `human-edited` or `human-confirmed` claims the user chose to trust
   3. `consensus`
   4. Other `human-edited` or `human-confirmed` claims
   5. `machine`, then `imported`

**Readers MUST NOT silently replace the user's data.** Remote or imported data arrives as a proposal the user can accept,
unless they have explicitly asked otherwise. A damaged claim MUST NOT cost the rest of the document: ignore that claim and
keep the others.

## 9. Consensus

A repository calculates a consensus document from its raw submissions, which it keeps so the result can be recomputed when
methods improve.

### 9.1 Shape (normative)

```json
{
  "type": "beatgrid",
  "value": { },
  "provenance": { "kind": "consensus", "method": "weighted-v1", "computedAt": "2026-11-07T12:00:00Z" },
  "status": "supported",
  "confidence": { "overall": 0.86, "tempo": 0.82, "beats": 0.9, "downbeat": 0.88, "basis": "consensus" },
  "support": { "submissions": 3, "independentSources": 3, "humanConfirmed": 0, "humanEdited": 3, "share": 0.87 },
  "alternatives": [{
    "value": { },
    "share": 0.13,
    "support": { "submissions": 7, "independentSources": 1, "humanConfirmed": 0, "humanEdited": 0, "share": 0.13 }
  }]
}
```

- `submissions` is the raw count, and `independentSources` the count after duplicates collapse.
- `share` is the fraction of weighted evidence behind this answer. It can differ a lot from the fraction of submissions.
- `status`: `unverified` (one independent source, however careful), `supported` or `disputed` (no clear leader).

Published consensus MUST NOT identify contributors.

### 9.2 Method (informative)

1. **Align** every submission onto a common timeline.
2. **Separate versions:** submissions that form groups with different section lengths, or that shift partway through,
   may be different masters. They become separate audio versions and aren't averaged together.
3. **Group answers that agree:**

   | Aspect | Agree when | Note |
   |---|---|---|
   | Beat positions | Within about 10–20 ms | Combine with the median of the largest group, never of all |
   | Tempo | Same value, within 0.1 BPM | ×2 and ÷2 are related answers, and are never averaged |
   | Downbeat | Same beat | |
   | Key | Same key | Relative keys count as near misses |
   | Section boundary | Within one bar | |
   | Section label | Same label | Publish shares rather than one winner when they split |

4. **Weight the groups:**
   - The same analyzer and version with identical output counts once.
   - `human-edited` outweighs `human-confirmed`, which outweighs `machine`. A correction is the strongest signal, because
     someone rejected the data they started from.
   - `verification` results raise or lower a claim's weight.
   - Sources earn limited weight from their record of agreeing with later consensus. New accounts start low.
5. **Publish** the leading group with its confidence and any alternatives holding a meaningful share. `weighted-v1` will
   be defined after testing against real data.

## 10. Repository (informative sketch)

A shared repository isn't needed to use DJSON files.

| Operation | Purpose |
|---|---|
| `GET /v0/audio/{alg}/{hashPrefix}` | Exact match. A short prefix returns several candidates and the client picks locally, so the server doesn't learn exactly which song was requested |
| `POST /v0/lookup` | Search by fingerprint |
| `POST /v0/submissions` | Submit public claims |
| Bulk download | The whole data set, on a schedule, from day one |

Reads should work without an account. Repository data should be published under CC0, so the community can always take it
elsewhere if the service closes or its owners change course, as happened with CDDB.

## 11. Conformance

- **Writer:** produces valid documents, never invents confidence, and defaults claims to `private`.
- **Reader:** follows section 8 and keeps unknown data when rewriting a file (section 12).
- **Repository:** accepts only `public` claims, keeps raw submissions and offers bulk downloads.

`djson-0.1.schema.json` checks a document's structure. It can't check meaning, such as whether the times fit the audio.

## 12. Growing and changing

### 12.1 Trying something new

No permission is needed. Choose the smallest route that fits:

| To add | Use | Example |
|---|---|---|
| A new kind of data | An `x-` claim type | `"type": "x-energy-curve"` |
| A new label or cue kind | An `x-` value | `"label": "x-toast"` |
| Data specific to one application | `ext`, keyed by reverse domain name | `"ext": { "org.phrasedj": { } }` |
| A new hash or alignment method | A new `alg` name | `"alg": "packets-blake3-v1"` |

Local details such as file paths and library IDs belong in `ext` and MUST be removed before sharing.

### 12.2 Older software keeps working

A reader MUST keep anything it doesn't understand when rewriting a file, and otherwise handles it like this:

| It meets | It does this |
|---|---|
| An unknown field, claim type or `ext` entry | Ignores it |
| An unknown section label | Treats it as `other` |
| An unknown cue kind | Treats it as `marker` |
| An unknown `what` in an event | Ignores that event |
| An unknown `alg` | Ignores that entry |
| An unknown `provenance.kind` | Gives the claim the lowest trust |
| A newer minor version | Reads it normally |
| A newer major version | Reads only what it recognizes and doesn't rewrite the file |

### 12.3 Becoming part of the standard

An `x-` name that several independent applications use is a candidate for the standard. Proposals, reasoning and decisions
are kept in public. When a name is adopted, the `x-` prefix comes off, and readers SHOULD accept both spellings from then on.

### 12.4 Versions

The version has the form `major.minor`. After 1.0, a minor version only adds and never changes what existing data means, and
only a major version may break readers. Before 1.0, any version may make breaking changes, but each should be recorded with
a way to convert existing files.

## 13. License

This specification and its JSON schema are licensed under CC BY 4.0. Implementing the format doesn't require a license from
anyone. Reference code will be under the MIT license, so any software can use it, whatever its own license. Repository data
should be published under CC0 (section 10).

## Appendix A: Mapping to Mixxx (informative)

Checked against Mixxx's `main` branch on 2026-11-07. Mixxx has no DJSON support; this shows how the two line up, and the
Mixxx project hasn't reviewed it.

| DJSON | Mixxx | Fit |
|---|---|---|
| `beatgrid.markers` + `last` | `Beats`: 0–N `BeatMarker`s plus one final tempo marker (`track/beats.h`) | Same structure. Convert seconds to frames |
| `beatgrid.meter` | None. Bar display is an open request (#10164) | DJSON only |
| `key` | `ChromaticKey`, the same 24 keys (`proto/keys.proto`) | One to one |
| `key.tuningHz`, `key.changes` | `global_tuning_frequency_hz`, `KeyChange` | Direct |
| `cues.kind` | `CueType`: HotCue, MainCue, Loop, Jump, Intro, Outro (`track/cueinfo.h`) | Direct |
| `cues.t`, `cues.end`, `index`, `label`, `color` | `CueInfo`: start and end in ms, hot cue index from 0, label, color | Direct |
| `provenance.kind` | `Source`: ANALYZER, FILE_METADATA, USER (`proto/beats.proto`) | `machine`, `imported`, `human-*` |
| `provenance.analyzer` | `beats_version`, `beats_sub_version`, and the `keys_` equivalents (`res/schema.xml`) | Close |
| `sections` | None. A maintainer suggests hot cues or saved loops as a workaround (#15062) | DJSON only |
| `confidence` | None in these formats | DJSON only |
| `alignment` | Fixed corrections by decoder and file type (`CueInfoImporter`, `BeatsImporter`, `mp3guessenc`) | DJSON measures the offset instead of guessing it |
| `fingerprint`, `externalIds` | Chromaprint and AcoustID lookup for tagging (`src/musicbrainz/`) | Same tools, different purpose |

The natural Mixxx integration point is the importer interfaces its Serato support already uses, `BeatsImporter` and
`CueInfoImporter`.
