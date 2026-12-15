"""Your grid edits, kept beside the phrasing edits in the data folder. djay's beat grid is never changed, and a song with
no edit file gets its grid back untouched. Two kinds of file, one per song; standard library only:

  downbeat fix (no "version"): firstDownBeatIndex overrides which beat counts as beat 1, in this project's viewer,
      phrasing analysis and stem analysis. Ignored once djay re-analyzes the track and its beat count changes.
  grid edit ("version": 2): what you did in the grid editor, kept as times so it survives djay re-analyzing the
      song. Applied in a fixed order to the grid underneath (edit_grid). It stays in force when that grid changes,
      and gridEdit.baseChanged then says so.
"""
import datetime
import json
import os

import config
import djay_grid
import djay_hints
import djay_seen
import phrase_grids

VERSION = 2
EDIT_FIELDS = ("tempoFactor", "beatsPerBar", "bpm", "bpmAt", "shift", "anchors", "beatOne", "confirmed")


def _path(uuid):
    return os.path.join(config.GRID_DIR, f"{uuid}.json")


def _read(uuid):
    """The song's file as it is, or None (no file, or one that can't be read)."""
    try:
        with open(_path(uuid)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _downbeat(e, nbeats):
    """A downbeat fix's firstDownBeatIndex for a grid of `nbeats` beats, or None."""
    try:
        fd = int(e["firstDownBeatIndex"])
        return fd if e.get("beats") == nbeats and 0 <= fd < nbeats else None
    except (ValueError, KeyError, TypeError):
        return None


def _edit(e):
    return e if isinstance(e, dict) and e.get("version") == VERSION else None


def load(uuid, nbeats):
    """The overriding firstDownBeatIndex for a grid of `nbeats` beats, or None."""
    return _downbeat(_read(uuid), nbeats)


def load_edit(uuid):
    """The song's grid edit, or None (no file, a downbeat fix, or a file that can't be read)."""
    return _edit(_read(uuid))


def all_edits():
    """Every song's grid edit, {uuid: edit}, reading only the files there are."""
    try:
        names = os.listdir(config.GRID_DIR)
    except OSError:
        return {}
    found = {n[:-5]: load_edit(n[:-5]) for n in names if n.endswith(".json")}
    return {u: e for u, e in found.items() if e}


def edited_bpm(bpm, edit):
    """The BPM a list of songs should show for a song with this grid edit."""
    if edit.get("bpm"):
        return edit["bpm"]
    return bpm * edit["tempoFactor"] if bpm and edit.get("tempoFactor") else bpm


def clean(edit):
    """Only well-formed fields, so a bad value is refused when saving rather than met while reading a grid."""
    out = {}
    f = edit.get("tempoFactor")
    if f not in (None, 1):
        if f not in (.125, .25, .5, 2, 4, 8):
            raise ValueError("tempoFactor must halve or double")
        out["tempoFactor"] = f
    n = edit.get("beatsPerBar")
    if n is not None:
        if not isinstance(n, int) or not 2 <= n <= 12:
            raise ValueError("beatsPerBar must be 2 to 12")
        out["beatsPerBar"] = n
    if edit.get("bpm") is not None:
        if not 20 <= float(edit["bpm"]) <= 400:
            raise ValueError("bpm must be 20 to 400")
        out["bpm"] = float(edit["bpm"])
        if edit.get("bpmAt") is not None:
            out["bpmAt"] = float(edit["bpmAt"])
    if edit.get("shift"):
        out["shift"] = float(edit["shift"])
    if edit.get("anchors"):
        out["anchors"] = sorted(float(t) for t in edit["anchors"])
    if edit.get("beatOne") is not None:
        out["beatOne"] = float(edit["beatOne"])
    if edit.get("confirmed"):
        out["confirmed"] = True
    return out


def edit_grid(grid, edit):
    """A beatGrid dict with a grid edit applied, as a new dict. The order: tempo (x2, /2), bar length, a typed tempo
    (a straight grid), shift, anchors, beat 1. Anchors are downbeats, so with anchors they decide where beat 1 is
    (djay_grid._with_markers) and beatOne is not used."""
    g = dict(grid)
    beats, fd, bpb = list(g["beats"]), g.get("firstDownBeatIndex") or 0, g.get("beatsPerBar") or 4
    sig, bpm = djay_grid.signature(beats, fd), g.get("bpm")
    orig_fd = fd
    info = {"version": VERSION, "baseChanged": bool(edit.get("baseSig")) and edit["baseSig"] != sig, "confirmed": bool(edit.get("confirmed")),
            "edit": {k: edit[k] for k in EDIT_FIELDS if k in edit}}
    if not any(edit.get(k) not in (None, []) for k in EDIT_FIELDS if k not in ("confirmed", "bpmAt")):   # (only marked as checked: the grid stays exactly as it is)
        g.update(gridEdit=info, djayFirstDownBeatIndex=orig_fd)
        return g
    f = edit.get("tempoFactor") or 1
    while f >= 2:
        beats = [x for a, b in zip(beats, beats[1:]) for x in (a, (a + b) / 2)] + beats[-1:]
        fd, f, bpm = fd * 2, f / 2, bpm and bpm * 2
    while f <= .5:
        odd = fd % 2
        beats, fd, f, bpm = beats[odd::2], (fd - odd) // 2, f * 2, bpm and bpm / 2
    bpb = edit.get("beatsPerBar") or bpb
    straight = g.get("isStraightGrid")
    if edit.get("bpm"):
        bpm, straight = edit["bpm"], True
        at, step = edit.get("bpmAt", beats[min(fd, len(beats) - 1)]), 60.0 / bpm
        first = at - int((at - beats[0]) / step) * step
        beats = [first + i * step for i in range(int((beats[-1] - first) / step) + 1)]
        fd = int(round((at - first) / step))
    if edit.get("shift"):
        beats = [b + edit["shift"] for b in beats]
    laid = djay_grid._with_markers(beats, bpb, edit["anchors"]) if edit.get("anchors") else None
    if laid:
        beats, fd, straight = laid[0], laid[1], False
    elif edit.get("beatOne") is not None:
        fd = djay_grid._nearest(beats, edit["beatOne"])
    fd %= bpb
    beats = [round(b, 5) for b in beats]
    moved = beats != g["beats"]
    g.update(beats=beats, firstDownBeatIndex=fd, beatsPerBar=bpb, bpm=bpm, isStraightGrid=straight,
             djayFirstDownBeatIndex=orig_fd, downbeats=beats[fd::bpb],
             editedBeatsPerBar=bpb if bpb != (grid.get("beatsPerBar") or 4) else None,
             gridEdit=info)
    if moved:
        g["alternateBeats"] = []   # (djay's other reading of the beats: not of this grid any more)
    return g


def grid_source(has_djay_grid, edit=None, has_estimate=True, djay6=None):
    """Whose grid a song gets: "djay" (djay's analysis file), "djay6" (djay 6's, worked out by djay_hints from what djay
    Pro 6 keeps readable), "phrase" (Phrase DJ's estimate) or None (none of them). djay6: the song's djay 6 grid, or its
    summary. In order:
      your edit stays on the grid it was made on (even once djay has analysed the song, or djay 6's points changed);
      Settings ▸ Library preferring Phrase DJ's own grids: the estimate;
      djay's analysis file (one djay 5 or earlier made: djay 6's grid never replaces it);
      djay 6's grid;
      the estimate."""
    edit = edit or {}
    base = edit.get("baseSource")
    if base == "phrase" and has_estimate:
        return "phrase"
    if base == "djay6" and djay6:
        return "djay6"
    if edit and not base and has_djay_grid:
        return "djay"
    if not config.grids().get("useDjay", True) and has_estimate:
        return "phrase"
    if has_djay_grid:
        return "djay"
    if djay6:
        return "djay6"
    return "phrase" if has_estimate else None


def estimate_wins(has_djay_grid, edit=None):
    """Phrase's estimate is the song's grid, when it has one (grid_source, with no djay 6 grid)."""
    return grid_source(has_djay_grid, edit) == "phrase"


def base_estimate(uuid, grid, edit=None):
    """Put Phrase's estimate, or the song's djay 6 grid, under a beatGrid dict in place, where it wins (grid_source).
    Any other grid, and a song with neither yet, is untouched: djay's grid is the fallback."""
    six, est = phrase_grids.load_djay6(uuid)
    src = grid_source(bool(grid.get("beats")), edit, bool(est), six)
    if src == "djay6":
        fd, bpb = six["firstDownBeatIndex"], six["beatsPerBar"]
        seen = six["how"] == "seen"   # (djay's grid as djay draws it: djay_seen)
        grid.update(beats=six["beats"], firstDownBeatIndex=fd, beatsPerBar=bpb, bpm=six["bpm"], analyzedBPM=six["bpm"],
                    bpmConfidence=None, alternateBeats=[], isStraightGrid=six["how"] == "rebuilt" or bool(seen and six.get("steady")),
                    model="djay 6", downbeats=six["beats"][fd::bpb], djayAutoFirstDownBeatIndex=fd, djayEdits={"applied": [], "ignored": []},
                    djay6=djay_seen.summary(six) if seen else djay_hints.summary(six),
                    **({"estimate": {k: est.get(k) for k in phrase_grids.SUMMARY}} if est and six["how"] not in phrase_grids.EXACT else {}))
        grid.pop("bpmChangeTimes", None)
        grid.pop("prevalentBPMs", None)
    elif src == "phrase" and est:
        grid.update(beats=est["beats"], firstDownBeatIndex=est.get("firstDownBeatIndex") or 0, beatsPerBar=est.get("beatsPerBar") or 4,
                    bpm=est.get("bpm"), analyzedBPM=est.get("bpm"), bpmConfidence=None, alternateBeats=[], isStraightGrid=False,
                    model=est.get("model"), **({} if est.get("trusted") else {"estimate": {k: est.get(k) for k in phrase_grids.SUMMARY}}))
    return grid


def apply(uuid, grid):
    """Apply the song's edit to a beatGrid dict in place. No edit file and a djay grid: the grid is left exactly as it
    came. A downbeat fix: djay's value goes to djayFirstDownBeatIndex."""
    if grid is None:
        return grid
    saved = _read(uuid)   # (read once: an edit, or a downbeat fix)
    edit = _edit(saved)
    base_estimate(uuid, grid, edit)
    beats = grid.get("beats") or []
    if edit and beats:
        try:
            grid.update(edit_grid(grid, edit))
        except (TypeError, ValueError, KeyError, IndexError):
            pass   # an edit that can't be applied never costs the song its grid
        return grid
    fd = _downbeat(saved, len(beats)) if beats else None
    if fd is not None:
        grid["djayFirstDownBeatIndex"] = grid.get("firstDownBeatIndex") or 0
        grid["firstDownBeatIndex"] = fd
    return grid


def _write(uuid, data):
    config.makedirs_on_drive(config.GRID_DIR)
    out = _path(uuid)
    tmp = f"{out}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump({**data, "updated": datetime.datetime.now().isoformat(timespec="seconds")}, f, indent=1)
    os.replace(tmp, out)


def save(uuid, fd, nbeats, djay_fd, title=None, artist=None):
    _write(uuid, {"uuid": uuid, "title": title, "artist": artist, "firstDownBeatIndex": fd, "djayFirstDownBeatIndex": djay_fd,
                  "beats": nbeats})


def save_edit(uuid, edit, base, title=None, artist=None):
    """Save a grid edit made on the grid `base` (the grid as it is underneath the edit)."""
    kept = clean(edit)
    _write(uuid, {"version": VERSION, "uuid": uuid, "title": title, "artist": artist,
                  **({"baseSource": "djay6"} if base.get("djay6") else {"baseSource": "phrase"} if base.get("estimate") else {}),
                  "baseSig": djay_grid.signature(base.get("beats") or [], base.get("firstDownBeatIndex") or 0), **kept})
    return kept


def delete(uuid):
    config.require_drive()
    if os.path.exists(_path(uuid)):
        os.remove(_path(uuid))
