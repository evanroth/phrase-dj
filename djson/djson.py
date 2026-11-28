# SPDX-License-Identifier: MIT
"""Read, write and check DJSON files (see SPEC.md). Standard library only; knows nothing about any one DJ application.
Hashing needs ffmpeg and ffprobe on the PATH.

    doc = load("Song.mp3.djson")     # keeps anything it doesn't understand
    problems = check(doc)            # [] when all is well
    save(doc, "Song.mp3.djson")
"""
import hashlib
import json
import os
import struct
import subprocess
import tempfile

VERSION = "0.1"
MERGE_TOLERANCE = 0.0009   # seconds. Under the spec's 1 ms, leaving room for rounding times to 5 places
LOSSLESS = {"flac", "alac", "wavpack", "tta", "ape", "truehd"}   # plus every pcm_* codec
KEYS = {f"{n} major" for n in ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")} | \
       {f"{n} minor" for n in ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B")}


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def dumps(doc):
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def save(doc, path):
    """Written whole or not at all: a failure part way through leaves any existing file as it was."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(dumps(doc))
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def grid_value(beats, bpm=None, beats_per_bar=None, downbeat=None):
    """A `beatgrid` claim's value from a list of beat times. Beats merge into evenly spaced stretches when every beat
    stays within MERGE_TOLERANCE, so a steady song needs one marker and a moving one as many as it takes."""
    beats = [float(b) for b in beats]
    if not beats:
        raise ValueError("no beats")
    if any(b <= a for a, b in zip(beats, beats[1:])):
        raise ValueError("beats must keep rising")
    if len(beats) == 1:
        if not bpm:
            raise ValueError("one beat and no tempo")
        last = {"t": round(beats[0], 5), "bpm": round(float(bpm), 6)}
        markers = []
    else:
        markers, i, n = [], 0, len(beats)
        while True:
            j, step = _stretch(beats, i)
            if j == n - 1:
                last = {"t": round(beats[i], 5), "bpm": round(60.0 / step, 6)}
                break
            markers.append({"t": round(beats[i], 5), "beatsToNext": j - i})
            i = j
    value = {"markers": markers, "last": last}
    if beats_per_bar:
        value["meter"] = [{"fromBeat": 0, "beatsPerBar": int(beats_per_bar), "downbeat": int(downbeat or 0)}]
    value["bpm"] = round(float(bpm), 6) if bpm else last["bpm"]
    return value


def _stretch(beats, i):
    """The furthest beat j that evenly spaced beats from i can reach with every beat between within tolerance, and that
    spacing. The range of spacings still possible narrows beat by beat; j must itself lie inside the range."""
    low, high = float("-inf"), float("inf")
    best, best_step = i + 1, beats[i + 1] - beats[i]
    for j in range(i + 1, len(beats)):
        n = j - i
        step = (beats[j] - beats[i]) / n
        if low <= step <= high:
            best, best_step = j, step
        low = max(low, (beats[j] - MERGE_TOLERANCE - beats[i]) / n)
        high = min(high, (beats[j] + MERGE_TOLERANCE - beats[i]) / n)
        if low > high:
            break
    return best, best_step


def grid_beats(value, until):
    """Beat times from beat 0 up to the time `until`, from a `beatgrid` claim's value."""
    out = []
    marks = value.get("markers") or []
    last = value["last"]
    for m, nxt in zip(marks, marks[1:] + [last]):
        step = (nxt["t"] - m["t"]) / m["beatsToNext"]
        out += [m["t"] + k * step for k in range(m["beatsToNext"])]
    step, k = 60.0 / last["bpm"], 0
    while last["t"] + k * step <= until:
        out.append(last["t"] + k * step)
        k += 1
    return out


def _pcm_hash(path):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-c:a", "pcm_s32le",
                        "-f", "hash", "-hash", "sha256", "-"], capture_output=True, text=True)
    out = r.stdout.strip()
    if r.returncode or not out.startswith("SHA256="):
        raise OSError(f"could not hash {path}: {r.stderr.strip()[:200]}")
    return out[len("SHA256="):].lower()


def audio_end(f, size):
    """Where audio data stops: before any tags at the end of the file (ID3v1, an APE tag, or both in either order).
    A demuxer can count those bytes into the last audio packet, and editing tags changes them."""
    end = size
    while True:
        if end >= 128:
            f.seek(end - 128)
            if f.read(3) == b"TAG":
                end -= 128
                continue
        if end >= 32:
            f.seek(end - 32)
            footer = f.read(32)
            if footer[:8] == b"APETAGEX":
                length, flags = struct.unpack_from("<I", footer, 12)[0], struct.unpack_from("<I", footer, 20)[0]
                end -= length + (32 if flags & 0x80000000 else 0)   # (the tag's size counts its footer, not its header)
                continue
        return max(end, 0)


def _packet_hash(path):
    """packets-sha256-v1: the first audio stream's packets, read from the file where the demuxer finds them, stopping
    at the tags at the end of the file."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pos,size",
                        "-of", "compact=p=0", path], capture_output=True, text=True)   # ("size=…|pos=…": by name, as
                        # ffprobe's own field order isn't the order asked for)
    if r.returncode:
        raise OSError(f"could not read packets of {path}: {r.stderr.strip()[:200]}")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        stop = audio_end(f, os.fstat(f.fileno()).st_size)
        for line in r.stdout.split():
            f_ = dict(kv.split("=", 1) for kv in line.split("|") if "=" in kv)
            pos, size = f_.get("pos", ""), int(f_["size"])
            if not pos.isdigit():   # (ffprobe says N/A for a packet whose place in the file it doesn't know)
                raise OSError(f"a packet in {path} has no position")
            pos = int(pos)
            n = min(size, stop - pos)
            if n > 0:
                f.seek(pos)
                h.update(f.read(n))
    return h.hexdigest()


def probe(path):
    """The first audio stream's codec and sample rate."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name,sample_rate",
                        "-of", "json", path], capture_output=True, text=True)
    streams = json.loads(r.stdout or "{}").get("streams") or []
    if r.returncode or not streams:
        raise OSError(f"no audio stream in {path}")
    return {"codec": streams[0].get("codec_name"), "sampleRate": int(streams[0].get("sample_rate") or 0) or None}


def is_lossless(codec):
    return bool(codec) and (codec in LOSSLESS or codec.startswith("pcm_"))


def audio_hashes(path, codec=None):
    """The hashes of SPEC.md section 4. pcm-sha256-v1 only for lossless sources."""
    codec = codec or probe(path)["codec"]
    out = [{"alg": "packets-sha256-v1", "value": _packet_hash(path)}]
    if is_lossless(codec):
        out.append({"alg": "pcm-sha256-v1", "value": _pcm_hash(path)})
    return out


def _rising(items):
    times = [x.get("t") for x in items]
    return all(isinstance(t, (int, float)) for t in times) and all(b >= a for a, b in zip(times, times[1:]))


def check(doc):
    """What's wrong with a document, in words: the things that matter to a reader, including some a JSON schema can't
    express, such as times running backwards. Anything this doesn't know about is left alone."""
    problems = []
    for field in ("djson", "kind", "audio", "timeline", "claims"):
        if field not in doc:
            problems.append(f"missing {field}")
    if problems:
        return problems
    for n, claim in enumerate(doc["claims"]):
        at = f"claim {n} ({claim.get('type')})"
        v = claim.get("value")
        prov = claim.get("provenance") or {}
        if not isinstance(v, dict) or not prov.get("kind"):
            problems.append(f"{at}: needs a value and provenance.kind")
            continue
        if prov["kind"] == "machine" and not prov.get("analyzer"):
            problems.append(f"{at}: a machine claim must name its analyzer")
        for aspect, score in (claim.get("confidence") or {}).items():
            if aspect != "basis" and not (isinstance(score, (int, float)) and 0 <= score <= 1):
                problems.append(f"{at}: confidence.{aspect} isn't between 0 and 1")
        kind = claim.get("type")
        if kind == "beatgrid":
            last = v.get("last") or {}
            if not last.get("bpm") or last["bpm"] <= 0 or "t" not in last:
                problems.append(f"{at}: needs last.t and a positive last.bpm")
            elif not _rising((v.get("markers") or []) + [last]):
                problems.append(f"{at}: marker times must keep rising")
        elif kind == "key":
            if v.get("key") not in KEYS:
                problems.append(f"{at}: {v.get('key')!r} isn't one of the 24 keys")
        elif kind in ("sections", "events", "cues"):
            items = v.get("items")
            if not isinstance(items, list):
                problems.append(f"{at}: needs items")
            elif kind != "cues" and not _rising(items):
                problems.append(f"{at}: times must keep rising")
            elif any(not isinstance(x.get("t"), (int, float)) or x["t"] < 0 for x in items):
                problems.append(f"{at}: every item needs a time of 0 or more")
    return problems
