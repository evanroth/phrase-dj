"""Write and read Native Instruments STEM files (.stem.mp4), as Traktor and Mixxx expect them.

Same recipe as NI's own ni-stem tool (in /Applications/StemCreator.app):
  1. encode the mixdown and the four stems to AAC 256 kbps (Apple's encoder, aac_at)
  2. mp4box -add mix#ID=Z  -add stem#ID=Z:disable (x4)  -udta 0:type=stem:src=base64,<json>
  3. copy title/artist/album/year/genre tags from the original with mutagen
Track order: mix, drums, bass, other, vocals.
"""
import base64
import json
import os
import shutil
import struct
import subprocess
import tempfile

MP4BOX = "/Applications/StemCreator.app/Contents/Resources/sbin/GPAC_mac/mp4box"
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
        args = [MP4BOX, "-add", parts[0] + "#ID=Z", built]
        for p in parts[1:]:
            args += ["-add", p + "#ID=Z:disable"]
        args += ["-udta", "0:type=stem:src=base64," + base64.b64encode(json.dumps(METADATA).encode()).decode()]
        subprocess.run(args, check=True, capture_output=True)
        copy_tags(tag_src or mix_src, built)
        part = out_path + ".part"
        shutil.copyfile(built, part)
        os.replace(part, out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out_path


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
