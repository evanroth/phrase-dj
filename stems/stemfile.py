"""Write and read Native Instruments STEM files (.stem.mp4), as Traktor and Mixxx expect them.

The same file NI's own ni-stem tool makes (with mp4box, from Stem Creator), made with ffmpeg alone, so no other app
is needed:
  1. encode the mixdown and the four stems to AAC 256 kbps (Apple's encoder, aac_at)
  2. ffmpeg puts the five in one MP4: the mix the only enabled track, the four stems disabled (tkhd flags 3 / 2,
     as mp4box's :disable); the moov box last
  3. NI's metadata as a moov/udta/stem box (JSON), added here (_add_stem_box)
  4. copy title/artist/album/year/genre tags from the original with mutagen
Track order: mix, drums, bass, other, vocals.
"""
import json
import os
import shutil
import struct
import subprocess
import tempfile

ORDER = ("drums", "bass", "other", "vocals")
# NI's mastering block (compressor and limiter off) and Okabe-Ito colors, as used by stemgen
METADATA = {
    "mastering_dsp": {
        "compressor": {"enabled": False, "ratio": 3, "output_gain": 0.5, "release": 0.300000011920929,
                       "attack": 0.003000000026077032, "input_gain": 0.5, "threshold": 0, "hp_cutoff": 300, "dry_wet": 50},
        "limiter": {"enabled": False, "release": 0.05000000074505806, "threshold": 0, "ceiling": -0.3499999940395355},
    },
    "version": 1,
    "stems": [{"name": "Drums", "color": "#009E73"}, {"name": "Bass", "color": "#D55E00"},
              {"name": "Other", "color": "#CC79A7"}, {"name": "Vocals", "color": "#56B4E9"}],
}


def _aac(src, out):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-vn", "-ac", "2", "-ar", "44100",
                    "-c:a", "aac_at", "-b:a", "256k", out], check=True)


def write_stem(mix_src, stem_files, out_path, tag_src=None, work_dir=None):
    """mix_src: original audio file. stem_files: {"drums": path, ...} (any format ffmpeg reads).
    Writes out_path atomically (via out_path + '.part')."""
    tmp = tempfile.mkdtemp(prefix="stemfile-", dir=work_dir)
    try:
        parts = [os.path.join(tmp, "0_mix.m4a")]
        _aac(mix_src, parts[0])
        for i, name in enumerate(ORDER, 1):
            parts.append(os.path.join(tmp, f"{i}_{name}.m4a"))
            _aac(stem_files[name], parts[-1])
        built = os.path.join(tmp, "out.stem.mp4")
        args = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
        for p in parts:
            args += ["-i", p]
        for i in range(len(parts)):
            args += ["-map", f"{i}:a"]
        args += ["-c", "copy", "-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact",
                 "-disposition:a:0", "default"]
        for i in range(1, len(parts)):
            args += [f"-disposition:a:{i}", "0"]
        subprocess.run(args + ["-f", "mp4", built], check=True, capture_output=True)
        _add_stem_box(built, json.dumps(METADATA).encode())
        copy_tags(tag_src or mix_src, built)
        part = out_path + ".part"
        shutil.copyfile(built, part)
        os.replace(part, out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out_path


def _add_stem_box(path, payload):
    """Put NI's metadata in moov/udta/stem. ffmpeg writes the moov box last (no faststart), so it can grow in place
    without moving any audio (the chunk offsets stay right)."""
    with open(path, "rb") as f:
        buf = f.read()
    moov = [(s, e) for kind, s, e in _boxes(buf, 0, len(buf)) if kind == b"moov"]
    assert len(moov) == 1 and moov[0][1] == len(buf), "the moov box isn't last"
    s, e = moov[0]
    start = buf.rfind(b"moov", 0, s) - 4   # (the box's own start: its size field, 8 or 16 bytes before its contents)
    stem = _box(b"stem", payload)
    kids, had_udta = b"", False
    for kind, ks, ke in _boxes(buf, s, e):
        if kind == b"udta":   # (ffmpeg's own, if it wrote one: the stem box goes in it)
            kids += _box(b"udta", buf[ks:ke] + stem)
            had_udta = True
        else:
            kids += _box(kind, buf[ks:ke])
    if not had_udta:
        kids += _box(b"udta", stem)
    with open(path, "r+b") as f:
        f.seek(start)
        f.write(_box(b"moov", kids))
        f.truncate()


def _box(kind, body):
    return struct.pack(">I4s", 8 + len(body), kind) + body


def copy_tags(src, dst):
    try:
        import mutagen
        from mutagen.easymp4 import EasyMP4
    except ImportError:
        return
    try:
        s = mutagen.File(src, easy=True)
        d = EasyMP4(dst)
        for k in ("title", "artist", "album", "albumartist", "date", "genre", "tracknumber", "bpm"):
            if s and s.get(k):
                d[k] = [str(v) for v in s[k]]
        d.save()
    except Exception:
        pass  # tags are a convenience; the STEM file is valid without them


def _boxes(buf, start, end):
    p = start
    while p + 8 <= end:
        size, kind = struct.unpack(">I4s", buf[p:p + 8])
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack(">Q", buf[p + 8:p + 16])[0], 16
        elif size == 0:
            size = end - p
        if size < hdr:
            return
        yield kind, p + hdr, p + size
        p += size


def read_stem_metadata(path):
    """The NI 'stem' JSON from moov/udta/stem, or None. Reads only; writes nothing."""
    with open(path, "rb") as f:
        buf = f.read()
    for kind, s, e in _boxes(buf, 0, len(buf)):
        if kind == b"moov":
            for k2, s2, e2 in _boxes(buf, s, e):
                if k2 == b"udta":
                    for k3, s3, e3 in _boxes(buf, s2, e2):
                        if k3 == b"stem":
                            return json.loads(buf[s3:e3].decode("utf-8"))
    return None


def probe(path):
    """Audio streams: [{index, codec, duration, disabled}] via ffprobe."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                          "stream=index,codec_name,duration:stream_disposition=default",
                          "-of", "json", path], capture_output=True, text=True, check=True).stdout
    return [{"index": s["index"], "codec": s.get("codec_name"), "duration": float(s.get("duration") or 0),
             "default": bool(s.get("disposition", {}).get("default"))} for s in json.loads(out)["streams"]]


def verify(path):
    """Raise AssertionError unless `path` is a well-formed 4-stem NI STEM file."""
    st = probe(path)
    assert len(st) == 5, f"expected 5 audio tracks, found {len(st)}"
    assert all(s["codec"] == "aac" for s in st), f"codecs: {[s['codec'] for s in st]}"
    d = [s["duration"] for s in st]
    assert max(d) - min(d) < 0.2, f"track lengths differ: {d}"
    meta = read_stem_metadata(path)
    assert meta and [x["name"] for x in meta["stems"]] == ["Drums", "Bass", "Other", "Vocals"], f"stem metadata: {meta}"
    return {"tracks": len(st), "duration": round(d[0], 2), "stems": [x["name"] for x in meta["stems"]],
            "bytes": os.path.getsize(path)}
