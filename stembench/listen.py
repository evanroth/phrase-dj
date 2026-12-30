#!/usr/bin/env python3
"""A listening test, outside the app: the same 20 s of a song through Phrase DJ's own stems (stems/separate.py) and Stem
Fission (stembench/fission_run.py), in step, in a page that switches between them at once, blind or not. Everything lands
in work/stem-listen/. Run from the project folder with the stems venv:

  stems/.venv/bin/python stembench/listen.py make     separate the clips (skips what's done, so it can be stopped)
  stems/.venv/bin/python stembench/listen.py serve    the page, at http://127.0.0.1:8791 (this Mac only); votes are saved
  stems/.venv/bin/python stembench/listen.py add "Kind" FILE START_SECONDS     another song (then make again)

`make --versions small,medium,highest` picks Stem Fission's runs (Large at highest takes six times medium).
The songs are work/stem-listen/songs.json: {"kind", "label", "file", "at"}. With "musdb": true the file is a MUSDB18 song
with its real stems: those are on the page too, and only there can a version get a score (SDR, dB).
Fair play: every version gets the same clip (8 s more either side, cut off afterwards), makes OTHER as the mix less the
rest, goes through one AAC encoding as Phrase saves it, and plays at the same gain. The user's library is only read:
separate.py gets a data folder of its own in work/.
"""
import argparse
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import time

import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
OUT = os.path.join(ROOT, "work", "stem-listen")
SONGS, VOTES, PAGE = (os.path.join(OUT, f) for f in ("songs.json", "votes.json", "page"))
FISSION_PY = os.path.join(ROOT, "work", "fission-venv", "bin", "python")   # (run_bench.py's fission phase makes it)
PY = os.path.join(ROOT, "stems", ".venv", "bin", "python")
SR = 44100
ORDER = ("drums", "bass", "other", "vocals")
SECONDS, MARGIN = 20, 8
RUNS = {"small": ("v1-Small", "medium"), "medium": ("v1-Large", "medium"), "highest": ("v1-Large", "highest")}
NAMES = {"phrase": "Phrase now (Best)", "small": "Fission Small", "medium": "Fission Large, medium",
         "highest": "Fission Large, highest", "hybrid": "Phrase with Fission Large's bass"}


def songs():
    return json.load(open(SONGS)) if os.path.exists(SONGS) else []


def key(s):
    return hashlib.sha1(f"{s['file']}@{s['at']}".encode()).hexdigest()[:10]


def save(path, x):
    with open(path + ".part", "w") as f:
        json.dump(x, f, indent=1)
    os.replace(path + ".part", path)


def decode(path, track=0, at=None, seconds=None):
    cut = (["-ss", str(at)] if at else []) + (["-t", str(seconds)] if seconds else [])
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *cut, "-i", path, "-map", f"0:a:{track}", "-ac", "2", "-ar", str(SR),
                        "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.float32).reshape(-1, 2)


def through_aac(x):
    """As Phrase would play it back: one AAC encoding, as stems/stemfile.py makes."""
    with tempfile.TemporaryDirectory(dir=OUT) as d:
        sf.write(d + "/a.wav", x, SR, subtype="FLOAT")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", d + "/a.wav", "-c:a", "aac_at", "-b:a", "256k", d + "/a.m4a"], check=True)
        return decode(d + "/a.m4a")


def sdr(ref, est):
    return round(float(10 * np.log10((ref ** 2).sum() / max(1e-12, ((ref - est) ** 2).sum()))), 1) if (ref ** 2).sum() > 1e-2 else None


def run_phrase(k, wav):
    """Phrase's own stems of the clip, by the app's own script, with its records in work/ and not in the user's data folder."""
    dest = os.path.join(OUT, "phrase", k + ".stem.mp4")
    record = dest.replace(".stem.mp4", ".json")
    if not os.path.exists(record):
        settings = os.path.join(OUT, "settings", "settings.json")
        for d in (os.path.dirname(dest), os.path.dirname(settings)):
            os.makedirs(d, exist_ok=True)
        save(settings, {"dataRoot": os.path.join(OUT, "data"), "musicRoot": None, "djay": {"enabled": False}})
        if os.path.exists(dest):   # (from a run that was stopped)
            os.remove(dest)
        r = subprocess.run(["arch", "-arm64", PY, os.path.join(ROOT, "stems", "separate.py"), f"listen-{k}", "--src", wav, "--dest", dest],
                           env={**os.environ, "PHRASEDJ_SETTINGS": settings}, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("separate.py: " + r.stderr[-800:])
        t = json.loads(r.stdout.splitlines()[-1])["seconds"]
        save(record, {"seconds": t["vocals"] + t["drums_bass"] + t["bass"]})
    return {s: decode(dest, i + 1) for i, s in enumerate(ORDER)}, json.load(open(record))["seconds"]


def make(versions):
    todo = songs()
    if not todo:
        sys.exit(f"no songs yet: add some, or write {SONGS}")
    os.makedirs(os.path.join(OUT, "clips"), exist_ok=True)
    clips = {}
    for s in todo:
        k = key(s)
        clips[k] = os.path.join(OUT, "clips", k + ".wav")
        if not os.path.exists(clips[k]):
            start = max(0, s["at"] - MARGIN)
            sf.write(clips[k], decode(s["file"], 0, start, s["at"] - start + SECONDS + MARGIN), SR, subtype="FLOAT")
    for s in todo:
        t0 = time.time()
        run_phrase(key(s), clips[key(s)])
        print(f"Phrase: {s['label']} ({time.time() - t0:.0f} s)", flush=True)
    build(todo, clips)
    for v in versions:
        model, quality = RUNS[v]
        r = subprocess.run([FISSION_PY, "-W", "ignore", os.path.join(ROOT, "stembench", "fission_run.py"), model, quality,
                            os.path.join(OUT, v), "vocals,drums,bass", *clips.values()])
        if r.returncode:
            print(f"{NAMES[v]} failed (its error is above)", flush=True)
        build(todo, clips)   # (what there is so far can be heard)


def build(todo, clips):
    """The page's audio (FLAC, one per version and stem) and page.json: songs, versions, times and scores."""
    page = []
    for s in todo:
        k = key(s)
        margin = min(MARGIN, s["at"])
        cut = lambda x: x[int(margin * SR):int((margin + SECONDS) * SR)]
        mix = sf.read(clips[k], dtype="float32", always_2d=True)[0]
        got, took = {}, {}
        got["phrase"], took["phrase"] = run_phrase(k, clips[k])
        for v in RUNS:
            d = os.path.join(OUT, v, k)
            run = json.load(open(d + "/run.json")) if os.path.exists(d + "/run.json") else {}
            if len(set("+".join(run).split("+")) & {"vocals", "drums", "bass"}) < 3:
                continue
            raw = {x: sf.read(f"{d}/{x}.wav", dtype="float32", always_2d=True)[0] for x in ("vocals", "drums", "bass")}
            raw["other"] = mix - raw["vocals"] - raw["drums"] - raw["bass"]
            got[v], took[v] = {x: through_aac(y) for x, y in raw.items()}, sum(r["seconds"] for r in run.values())
            if v == "medium":
                p = got["phrase"]
                n = min(len(mix), *(len(x) for x in p.values()))
                rest = mix[:n] - p["vocals"][:n] - p["drums"][:n] - raw["bass"][:n]
                got["hybrid"] = {"vocals": p["vocals"], "drums": p["drums"], "bass": got[v]["bass"], "other": through_aac(rest)}
                took["hybrid"] = took["phrase"] + run["bass"]["seconds"]
        got = {v: {x: cut(y) for x, y in st.items()} for v, st in got.items()}
        real = None
        if s.get("musdb"):
            start = max(0, s["at"] - MARGIN)
            real = {x: cut(decode(s["file"], i + 1, start, margin + SECONDS + MARGIN)) for i, x in enumerate(ORDER)}
            got["real"] = real
        n = min(len(cut(mix)), *(len(x) for st in got.values() for x in st.values()))
        # one gain for the song, so that nothing clips, whichever stems are up
        gain = min(1.0, 0.98 / max(max(np.abs(x[:n]).max() for x in st.values()) for st in [*got.values(), {"mix": cut(mix)}]))
        os.makedirs(os.path.join(PAGE, k), exist_ok=True)
        for v, st in got.items():
            for x, y in st.items():
                sf.write(os.path.join(PAGE, k, f"{v}.{x}.flac"), y[:n] * gain, SR, subtype="PCM_24")
        scores = {v: {x: sdr(real[x][:n], st[x][:n]) for x in ORDER} for v, st in got.items() if v != "real"} if real else {}
        page.append({"key": k, "kind": s["kind"], "label": s["label"], "seconds": n / SR, "versions": [v for v in NAMES if v in got],
                     "real": bool(real), "sdr": scores, "x": {v: round(t / (len(mix) / SR), 2) for v, t in took.items()}})
    save(os.path.join(PAGE, "page.json"), {"names": NAMES, "songs": page})


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=PAGE, **k)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        files = {"/": os.path.join(ROOT, "stembench", "listen.html"), "/votes.json": VOTES}
        if self.path not in files:
            return super().do_GET()
        p = files[self.path]
        body = open(p, "rb").read() if os.path.exists(p) else b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8" if self.path == "/" else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        # only the page's own votes: another site's page can't send this type without asking first
        n = int(self.headers.get("Content-Length") or 0)
        if self.path != "/votes.json" or self.headers.get("Content-Type") != "application/json" or n > 1_000_000:
            return self.send_error(400)
        try:
            save(VOTES, json.loads(self.rfile.read(n)))
        except ValueError:
            return self.send_error(400)
        self.send_response(204)
        self.end_headers()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    m = sub.add_parser("make")
    m.add_argument("--versions", default="small,medium", help="of small, medium, highest")
    sub.add_parser("serve").add_argument("--port", type=int, default=8791)
    a = sub.add_parser("add")
    a.add_argument("kind")
    a.add_argument("file")
    a.add_argument("at", type=float)
    a.add_argument("--label")
    a.add_argument("--musdb", action="store_true")
    args = ap.parse_args()
    os.makedirs(PAGE, exist_ok=True)
    if args.do == "make":
        make([v for v in args.versions.split(",") if v])
    elif args.do == "add":
        f = os.path.abspath(args.file)
        if not os.path.isfile(f):
            sys.exit(f"no such file: {f}")
        label = args.label or os.path.basename(f).rsplit(".", 1)[0]
        save(SONGS, songs() + [{"kind": args.kind, "label": label, "file": f, "at": args.at, "musdb": args.musdb}])
    else:
        print(f"http://127.0.0.1:{args.port}", flush=True)
        http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
