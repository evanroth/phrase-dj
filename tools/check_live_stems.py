#!/usr/bin/env python3
"""Checks stems/live.py (real-time stems) the way the app drives it: shared memory, JSON jobs, one at a time.
Run with the stems venv: stems/.venv/bin/python tools/check_live_stems.py [options]

  (no song)                 made-up music (40 s): the mechanics only, quick
  --song FILE               a real song (decoded with ffmpeg)
  --ref FILE.stem.mp4       its offline stems (separate.py): quality against them (median 1 s SDR per stem)
  --library N               the first N songs with offline stems in the data folder, each with its reference
  --engine stemgen|roformer|both (default both)
  --wav DIR                 the live stems as WAVs (to listen to, or tools/audio_report.py)
  --json FILE               every number, for comparing runs

What it checks, per engine (fails: exit 1):
- the stems add up to the mix (OTHER is the rest): within 1e-5
- jobs one after another give the same stems as one long job would (StemgenRT carries its state on): within 1e-4
- a jump (a job somewhere new) fades into stems already there: no step at the seam bigger than the music's own
- speed (x real time) and the time to the first stems, after a load and after a jump
"""
import argparse
import json
import os
import subprocess
import sys
import time
from multiprocessing.shared_memory import SharedMemory

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SR = 44100
BLOCK = 4096                      # the app's ready-map block (LiveStems.block)
ORDER = ("drums", "bass", "other", "vocals")


def decode(path, track=0):
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", f"0:a:{track}", "-ac", "2", "-ar", str(SR),
                        "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.float32).reshape(-1, 2)


def made_up(seconds=40):
    """Kick, bass line, a hat, a sung-ish tone with vibrato: enough for the models to split something."""
    t = np.arange(int(seconds * SR)) / SR
    beat = (t * 2) % 1
    kick = np.sin(2 * np.pi * 55 * t * (1 + 2 * np.exp(-beat * 30))) * np.exp(-beat * 12)
    bass = 0.4 * np.sign(np.sin(2 * np.pi * 41.2 * t)) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.25 * t))
    hat = 0.1 * np.random.default_rng(1).standard_normal(len(t)) * np.exp(-((t * 4) % 1) * 40)
    voice = 0.3 * np.sin(2 * np.pi * (330 + 6 * np.sin(2 * np.pi * 5 * t)) * t) * (np.sin(2 * np.pi * 0.1 * t) > 0)
    x = 0.5 * (kick + bass + hat + voice)
    return np.stack([x, 0.9 * x + 0.1 * np.roll(x, 300)], 1).astype(np.float32)


class Worker:
    """stems/live.py as the app runs it."""

    def __init__(self):
        py = os.path.join(ROOT, "stems", ".venv", "bin", "python")
        self.p = subprocess.Popen([py if os.path.exists(py) else sys.executable, os.path.join(ROOT, "stems", "live.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        assert self.p.stdin is not None and self.p.stdout is not None
        self.stdin, self.stdout = self.p.stdin, self.p.stdout
        assert self.read()["op"] == "hello"

    def send(self, **m):
        self.stdin.write(json.dumps(m) + "\n")
        self.stdin.flush()

    def read(self):
        line = self.stdout.readline()
        if not line:
            raise RuntimeError("the worker ended")
        return json.loads(line)

    def ask(self, want, **m):
        self.send(**m)
        while True:
            r = self.read()
            if r["op"] == "error":
                raise RuntimeError(r["message"])
            if r["op"] == want:
                return r

    def close(self):
        self.stdin.close()
        self.p.wait(10)
        self.stdout.close()


class Song:
    """A shared-memory segment laid out as the app makes it (LiveStems.swift): mix, then the four stems."""
    n = 0

    def __init__(self, mix):
        Song.n += 1
        self.name = f"/pdj-check-{os.getpid()}-{Song.n}"
        self.frames = len(mix)
        size = 5 * self.frames * 2 * 4
        self.map = SharedMemory(name=self.name.removeprefix("/"), create=True, size=size, track=False)
        self.t = np.ndarray((5, self.frames, 2), np.float32, buffer=self.map.buf)
        self.t[0] = mix
        self.ready = np.zeros(-(-self.frames // BLOCK), bool)

    def unlink(self):
        self.map.unlink()
        del self.t
        self.map.close()


def job(w, song, sid, engine, b0, b1):
    """Blocks b0..b1 as the app asks for them (fading into stems already there either side)."""
    a, b = b0 * BLOCK, min(song.frames, b1 * BLOCK)
    fin = b0 > 0 and song.ready[b0 - 1]
    fout = b1 < len(song.ready) and song.ready[b1]
    t0 = time.time()
    r = w.ask("done", op="sep", id=sid, start=a, end=b, engine=engine, fadeIn=bool(fin), fadeOut=bool(fout))
    song.ready[b0:b1] = True
    return time.time() - t0, r["seconds"]


def sdr(r, e):
    return 10 * np.log10(max(1e-12, (r ** 2).sum()) / max(1e-12, ((r - e) ** 2).sum()))


def median_sdr(ref, est, w=SR):
    v = [sdr(ref[i:i + w], est[i:i + w]) for i in range(0, len(ref) - w, w) if (ref[i:i + w] ** 2).sum() > 1e-4]
    return float(np.median(v)) if v else None


def seam_steps(x, seams):
    """At each seam: the biggest sample-to-sample step there over the biggest just before (1: as the music itself)."""
    out = []
    for s in seams:
        if 300 < s < len(x) - 1:
            step = np.abs(x[s] - x[s - 1]).max()
            typ = np.abs(np.diff(x[s - 300:s - 1], axis=0)).max()
            if typ > 1e-4:
                out.append(step / typ)
    return out


def run_engine(w, engine, mix, ref, sid, wav_dir, label):
    res = {"engine": engine, "song": label, "seconds": len(mix) / SR}
    t0 = time.time()
    w.ask("loaded", op="load", engine=engine)
    res["load_s"] = round(time.time() - t0, 2)
    piece = {"stemgen": 22, "scnet": 43}.get(engine, 97)   # blocks a job (~2 s, ~4 s, ~9 s) while catching up, as the app asks (LiveStems.swift jobBlocks)
    first = 22   # the first job after a load or jump: ~2 s

    song = Song(mix)
    try:
        w.ask("opened", op="open", id=sid, shm=song.name, frames=song.frames)
        nb = len(song.ready)
        # a load, then play from the start: the first job, then pieces on; halfway, a jump to 70 % and on to the end;
        # then back to fill the gap (as the app does once the decks are covered)
        jump = int(nb * 0.7)
        seams, compute = [], 0.0
        dt, c = job(w, song, sid, engine, 0, min(nb, first)); res["first_stems_s"] = round(dt, 3); compute += c
        b = min(nb, first); seams.append(b * BLOCK)
        while b < nb // 2:
            e = min(nb, b + piece); dt, c = job(w, song, sid, engine, b, e); compute += c; b = e; seams.append(b * BLOCK)
        gap_start = b
        dt, c = job(w, song, sid, engine, jump, min(nb, jump + first)); res["after_jump_s"] = round(dt, 3); compute += c
        seams.append(jump * BLOCK); b = min(nb, jump + first); seams.append(b * BLOCK)
        while b < nb:
            e = min(nb, b + piece); dt, c = job(w, song, sid, engine, b, e); compute += c; b = e; seams.append(b * BLOCK)
        b = gap_start
        while b < jump:
            e = min(jump, b + piece); dt, c = job(w, song, sid, engine, b, e); compute += c; b = e; seams.append(b * BLOCK)
        res["x_realtime"] = round(len(mix) / SR / compute, 2)
        stems = {k: song.t[i + 1].copy() for i, k in enumerate(ORDER)}
        res["sum_error"] = float(np.abs(sum(stems.values()) - mix).max())
        steps = {k: seam_steps(stems[k], sorted(set(seams))) for k in ("drums", "bass", "vocals")}
        allsteps = [s for v in steps.values() for s in v]
        res["seam_step_max"] = round(float(max(allsteps)), 2) if allsteps else 0
        res["seam_step_p95"] = round(float(np.percentile(allsteps, 95)), 2) if allsteps else 0
        if engine == "stemgen":   # carrying on, job by job == one long job: the first half, against a fresh song
            one = Song(mix)
            try:
                w.ask("opened", op="open", id=sid + 1000, shm=one.name, frames=one.frames)
                job(w, one, sid + 1000, engine, 0, gap_start)
                res["continuity_error"] = float(np.abs(one.t[1:, :gap_start * BLOCK - 2 * BLOCK] - song.t[1:, :gap_start * BLOCK - 2 * BLOCK]).max())
                w.send(op="close", id=sid + 1000)
            finally:
                one.unlink()
        if ref is not None:
            n = min(len(ref["drums"]), len(mix))
            res["sdr_vs_offline"] = {k: round(median_sdr(ref[k][:n], stems[k][:n]), 2) for k in ORDER}
        if wav_dir:
            import soundfile as sf
            os.makedirs(wav_dir, exist_ok=True)
            for k, x in stems.items():
                sf.write(os.path.join(wav_dir, f"{label}.{engine}.{k}.wav"), x, SR, subtype="FLOAT")
        w.send(op="close", id=sid)
    finally:
        song.unlink()
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--song"); ap.add_argument("--ref"); ap.add_argument("--library", type=int, default=0)
    ap.add_argument("--engine", default="both", choices=("stemgen", "roformer", "scnet", "both"))
    ap.add_argument("--wav"); ap.add_argument("--json")
    a = ap.parse_args()
    songs = []
    if a.library:
        import config
        d = config.STEMS_META
        for u in sorted(os.listdir(d)):
            try:
                m = json.load(open(os.path.join(d, u, "meta.json")))
            except (OSError, ValueError):
                continue
            if m.get("file") and os.path.exists(m["file"]) and os.path.exists(m.get("source", "")):
                songs.append((os.path.basename(m["source"]).rsplit(".", 1)[0][:40], m["source"], m["file"]))
            if len(songs) >= a.library:
                break
    elif a.song:
        songs.append((os.path.basename(a.song).rsplit(".", 1)[0][:40], a.song, a.ref))
    else:
        songs.append(("made-up", None, None))
    engines = ("stemgen", "roformer") if a.engine == "both" else (a.engine,)
    w = Worker()
    results, failed = [], []
    try:
        for i, (label, src, refpath) in enumerate(songs):
            mix = decode(src) if src else made_up()
            ref = {k: decode(refpath, t) for t, k in zip((1, 2, 3, 4), ORDER)} if refpath else None
            for e in engines:
                r = run_engine(w, e, mix, ref, 10 * i + engines.index(e) + 1, a.wav, label)
                results.append(r)
                bad = []
                if r["sum_error"] > 1e-5: bad.append(f"stems don't add up to the mix ({r['sum_error']:.2g})")
                if r.get("continuity_error", 0) > 1e-4: bad.append(f"job by job differs from one job ({r['continuity_error']:.2g})")
                if r["seam_step_max"] > 8: bad.append(f"a step at a seam {r['seam_step_max']}x the music's own")
                print(f"{label} / {e}: " + ", ".join(f"{k} {v}" for k, v in r.items() if k not in ("engine", "song")))
                if bad:
                    failed.append(f"{label} / {e}: " + "; ".join(bad)); print("  FAIL: " + "; ".join(bad))
    finally:
        w.close()
    if a.json:
        with open(a.json, "w") as f:
            json.dump(results, f, indent=1)
    if failed:
        sys.exit(1)
    print("ok")


if __name__ == "__main__":
    main()
