#!/usr/bin/env python3
"""The stems benchmark: the two real-time engines (stems/live.py: BS-RoFormer, StemgenRT), Best (the saved stems,
stems/separate.py) and Demucs (Cipher's htdemucs_6s, and htdemucs_ft), on our music and on MUSDB18's real multitracks.
Everything lands in work/stem-bench/; stembench/stem_report.py turns it into a page.
Run from the project folder with the stems venv, on a quiet Mac (the timings are real time):

  stems/.venv/bin/python stembench/run_bench.py [--phase live,repeat,two,best,quality,full,demucs,musdb]

  live     livecheck (the real deck, in real time) on 5 songs, both engines: stems after a load / jump, coverage, render
  repeat   livecheck on one song, 8 times with BS-RoFormer and 4 with StemgenRT: how often a jump overruns a render
  two      livecheck with two decks at once, 2 pairs, both engines
  best     a 60 s clip of each song in CLIPS (7 kinds of music), separated by Best: the reference, and Best's speed
  quality  both live engines on each clip, as the app drives them (tools/check_live_stems.py): SDR against Best per
           second, how loud each stem is, speed; on the instrumentals, any vocals at all are a leak
  full     the same on the songs with saved Best stems in the library, whole
  demucs   Demucs (htdemucs_6s as Cipher runs it, and htdemucs_ft) on each clip, scored the same way
  musdb    every engine on MUSDB18's 50 test excerpts (7 s each, work/stem-bench/musdb/test), against the real stems
  variants ways to improve Best on the same: fewer vocal passes, other models' bass (stembench/msst_run.py)
  fission  Stem Fission (Meta) on the same against Best: Small, Large at medium and at highest, and Best with Large's bass
           (stembench/fission_run.py; needs uv and ~8 GB of disk, sets itself up; Large at highest can take all night)

Each phase skips what it has already done, so a run can be stopped and started again.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
OUT = os.path.join(ROOT, "work", "stem-bench")
LIVE_OUT = OUT       # the livecheck phases' results (--live-into: a subfolder, say for a run after a change)
ENGINE = ["both"]   # livecheck's engines (--engine)
LC_ROOT = [ROOT]    # the checkout livecheck is built and run in (--livecheck-root: say, the code before a change)
PY = os.path.join(ROOT, "stems", ".venv", "bin", "python")
LIB = os.path.expanduser("~/Dropbox/Music/spotify-rip/djing-playlists")
CIPHER = os.path.expanduser("~/dev/cipher")
SR = 44100
ORDER = ("drums", "bass", "other", "vocals")


def lib(folder, f):
    return os.path.join(LIB, folder, f)


def cipher(prefix):
    """A song Cipher downloaded (its media folder: '<title> [<id>].webm' or .mp4)."""
    import glob
    return next(p for p in sorted(glob.glob(os.path.join(CIPHER, "media", glob.escape(prefix) + "*")))
                if p.rsplit(".", 1)[-1] in ("webm", "mp4", "mp3", "m4a"))


# (kind of music, label, file). Instrumentals: no voice, so every vocal the stems have is a leak.
CLIPS = [
    ("Hip hop", "A Tribe Called Quest - Can I Kick It", lib("classic-hip-hop-mostly-90s", "A Tribe Called Quest - Can I Kick It.mp3")),
    ("Hip hop", "Snoop Dogg - Bitch Please", lib("classic-hip-hop-mostly-90s", "Snoop Dogg - Bitch Please.mp3")),
    ("Hip hop", "AAP Rocky - Fkin' Problems (feat Drake 2 Chainz  Kendrick Lamar)", lib("sotv", "AAP Rocky - Fkin' Problems (feat Drake 2 Chainz  Kendrick Lamar).mp3")),
    ("Hip hop", "Run The Jewels - Legend Has It", cipher("Run The Jewels - Legend Has It")),
    ("Pop", "Kelly Clarkson - Since U Been Gone", lib("16-years-of-music-from-a-funky-house-perspective-1990-2006", "Kelly Clarkson - Since U Been Gone.mp3")),
    ("Pop", "En Vogue - Free Your Mind", lib("sotv", "En Vogue - Free Your Mind.mp3")),
    ("Pop", "Lorde - Million Dollar Bills", cipher("Lorde - Million Dollar Bills")),
    ("Pop", "Seal - Kiss From A Rose", cipher("Seal - Kiss From A Rose")),
    ("Pop", "Nation of Language - Silhouette", cipher("Nation of Language - Silhouette")),
    ("Rock", "Green Day - Wake Me up When September Ends", lib("16-years-of-music-from-a-funky-house-perspective-1990-2006", "Green Day - Wake Me up When September Ends.mp3")),
    ("Rock", "Men At Work - Who Can It Be Now", lib("sotv", "Men At Work - Who Can It Be Now.mp3")),
    ("Rock", "Led Zeppelin - Whole Lotta Love", cipher("Led Zeppelin - Whole Lotta Love")),
    ("Rock", "Mitski - Washing Machine Heart", cipher("Mitski - Washing Machine Heart")),
    ("Soul, funk & older", "Bill Withers - Ain't No Sunshine", cipher("Bill Withers - Ain't No Sunshine")),
    ("Soul, funk & older", "Ann Peebles - I Can't Stand the Rain", cipher("Ann Peebles - I Can't Stand the Rain")),
    ("Soul, funk & older", "James Brown - Funky Drummer", cipher("James Brown - Funky Drummer")),
    ("Soul, funk & older", "Dolly Parton - Jolene", cipher("Dolly Parton - Jolene")),
    ("Soul, funk & older", "Bob Dylan - Lay, Lady, Lay", cipher("Bob Dylan - Lay, Lady, Lay")),
    ("Dance", "Basement Jaxx - Never Say Never", lib("vhx-house-party-5", "Basement Jaxx - Never Say Never.mp3")),
    ("Dance", "Calvin Harris - Stars Come Out", lib("vhx-house-party-5", "Calvin Harris - Stars Come Out.mp3")),
    ("Dance", "Junior Senior - Move Your Feet", lib("16-years-of-music-from-a-funky-house-perspective-1990-2006", "Junior Senior - Move Your Feet.mp3")),
    ("Dance", "Galcher Lustwerk - I Neva Seen", lib("ghostly-20-artists", "Galcher Lustwerk - I Neva Seen.mp3")),
    ("Dance", "Daft Punk - Around The World", cipher("Daft Punk - Around The World")),
    ("Dance", "Jamie xx - Baddy On The Floor", cipher("Jamie xx - Baddy On The Floor")),
    ("Drum & bass", "Congo Natty - Rebel", lib("jungledrum-n-bass-mix", "Congo Natty - Rebel.mp3")),
    ("Drum & bass", "Ed Solo - Bad Bwoy - Original Mix", lib("jungledrum-n-bass-mix", "Ed Solo - Bad Bwoy - Original Mix.mp3")),
    ("Drum & bass", "Nia Archives - Sober Feels", cipher("Nia Archives - Sober Feels")),
    # (these three are "instrumentals" with sung or rapped samples: every engine finds vocals 4-7 dB under the song)
    ("Dance", "Gold Panda - Transactional Relationship", lib("ghostly-20-artists", "Gold Panda - Transactional Relationship.mp3")),
    ("Hip hop", "Pete Rock - Fly Till I Die - Instrumental", lib("pete-rock-instrumentals", "Pete Rock - Fly Till I Die - Instrumental.mp3")),
    ("Hip hop", "Pete Rock - Questions - Instrumental", lib("pete-rock-instrumentals", "Pete Rock - Questions - Instrumental.mp3")),
    ("Instrumental", "The Meters - Cissy Strut", cipher("METERS  Cissy Strut")),
    ("Instrumental", "Miles Davis - So What", cipher("Miles Davis - So What")),
]
KIND = {label: kind for kind, label, _ in CLIPS}
LIVE_SONGS = [
    ("found", "Drake - 0 To 100 - The Catch Up.mp3"),
    ("vhx-house-party-5", "Basement Jaxx - Never Say Never.mp3"),
    ("jungledrum-n-bass-mix", "Congo Natty - Rebel.mp3"),
    ("16-years-of-music-from-a-funky-house-perspective-1990-2006", "Kelly Clarkson - Since U Been Gone.mp3"),
    ("ghostly-20-artists", "Gold Panda - Transactional Relationship.mp3"),
]
REPEAT_SONG = ("found", "Taylor Swift - Ready For It - BloodPop Remix.mp3")
PAIRS = [(LIVE_SONGS[0], LIVE_SONGS[1]), (LIVE_SONGS[2], LIVE_SONGS[3])]
EXAMPLES = ("A Tribe Called Quest - Can I Kick It", "The Meters - Cissy Strut")   # keep their WAVs
CLIP_S, CLIP_AT = 60, 0.4     # each clip: 60 s from 40 % into the song (past the intro)
DEMUCS = ("htdemucs_6s", "htdemucs_ft")   # Cipher's (6 stems: guitar and piano join OTHER here), and Demucs's best 4-stem
MUSDB_GAP = 3.0               # seconds of silence between MUSDB excerpts, run as one file (one model load per engine)


def slug(f):
    return os.path.basename(f).rsplit(".", 1)[0]


def song(p):
    return os.path.join(LIB, *p)


def log(*a):
    line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(os.path.join(OUT, "run.log"), "a") as f:
        f.write(line + "\n")


def livecheck_bin():
    """Builds the checks (release, arm64, as app/build.sh does) in LC_ROOT's app and returns livecheck's path."""
    app = os.path.join(LC_ROOT[0], "app")
    subprocess.run(["arch", "-arm64", "/usr/bin/swift", "build", "-c", "release", "--arch", "arm64", "--product", "livecheck"],
                   cwd=app, check=True, capture_output=True)
    bin_dir = subprocess.run(["arch", "-arm64", "/usr/bin/swift", "build", "-c", "release", "--arch", "arm64", "--show-bin-path"],
                             cwd=app, check=True, capture_output=True, text=True).stdout.strip()
    return os.path.join(bin_dir, "livecheck")


def livecheck(bin_, out_json, songs, engine=None):
    if os.path.exists(out_json):
        return
    args = [bin_, songs[0], "--engine", engine or ENGINE[0], "--json", out_json] + (["--two", songs[1]] if len(songs) > 1 else [])
    t0 = time.time()
    r = subprocess.run(args, cwd=LC_ROOT[0], capture_output=True, text=True, timeout=1200)
    with open(out_json.replace(".json", ".log"), "w") as f:
        f.write(r.stdout + r.stderr)
    log(f"livecheck {os.path.basename(out_json)}: {time.time() - t0:.0f} s, exit {r.returncode}",
        "; ".join(l for l in r.stdout.splitlines() if l.startswith("FAIL")))


def phase_live(bin_):
    os.makedirs(os.path.join(LIVE_OUT, "live"), exist_ok=True)
    for p in LIVE_SONGS:
        livecheck(bin_, os.path.join(LIVE_OUT, "live", slug(p[1]) + ".json"), [song(p)])


def phase_repeat(bin_, n_roformer=8, n_stemgen=4):
    os.makedirs(os.path.join(LIVE_OUT, "repeat"), exist_ok=True)
    for i in range(n_roformer):
        livecheck(bin_, os.path.join(LIVE_OUT, "repeat", f"roformer-{i + 1}.json"), [song(REPEAT_SONG)], "roformer")
    for i in range(n_stemgen):
        livecheck(bin_, os.path.join(LIVE_OUT, "repeat", f"stemgen-{i + 1}.json"), [song(REPEAT_SONG)], "stemgen")


def phase_two(bin_):
    os.makedirs(os.path.join(LIVE_OUT, "two"), exist_ok=True)
    for a, b in PAIRS:
        livecheck(bin_, os.path.join(LIVE_OUT, "two", f"{slug(a[1])} + {slug(b[1])}.json"), [song(a), song(b)])


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, check=True)
    return float(r.stdout)


def clip_path(label):
    return os.path.join(OUT, "clips", label + ".wav")


def best_path(label):
    return os.path.join(OUT, "best", label + ".stem.mp4")


def run_best(uuid, wav, dest, quality="best"):
    """Best (separate.py) on one file, written to work/ (it also keeps a small record under META-DATA/stems/<uuid>:
    removed again, so the library doesn't list stems that aren't there). Its meta, with the wall time. `quality`: one or
    two vocal passes instead of Best's three (stembench/best_variant.py)."""
    import config
    t0 = time.time()
    script = os.path.join(ROOT, "stems", "separate.py") if quality == "best" else os.path.join(ROOT, "stembench", "best_variant.py")
    r = subprocess.run([PY, script, uuid, "--src", wav, "--dest", dest, "--quality", quality],
                       cwd=ROOT, capture_output=True, text=True, timeout=3600)
    took = time.time() - t0
    shutil.rmtree(os.path.join(config.STEMS_META, uuid), ignore_errors=True)
    meta = next((json.loads(l) for l in reversed(r.stdout.splitlines()) if l.startswith("{")), {})
    meta.update(wall_s=round(took, 1), exit=r.returncode)
    with open(dest.replace(".stem.mp4", ".json"), "w") as fh:
        json.dump(meta, fh, indent=1)
    log(f"best {os.path.basename(dest)}: {took:.0f} s, exit {r.returncode}" + ("" if r.returncode == 0 else " " + r.stderr[-400:]))
    return meta


def phase_best():
    os.makedirs(os.path.join(OUT, "clips"), exist_ok=True)
    os.makedirs(os.path.join(OUT, "best"), exist_ok=True)
    for i, (_, label, src) in enumerate(CLIPS):
        wav = clip_path(label)
        if os.path.exists(best_path(label)):
            continue
        if not os.path.exists(wav):
            at = duration(src) * CLIP_AT
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{at:.2f}", "-t", str(CLIP_S), "-i", src,
                            "-ac", "2", "-ar", str(SR), "-c:a", "pcm_f32le", wav], check=True)
        run_best(f"stembench-{i + 1:02d}", wav, best_path(label))


def per_second_sdr(ref, est, w=SR):
    """SDR (dB) of each 1 s window where the reference isn't silent (as check_live_stems.median_sdr)."""
    out = []
    for i in range(0, len(ref) - w, w):
        r, e = ref[i:i + w], est[i:i + w]
        if (r ** 2).sum() > 1e-4:
            out.append(round(float(10 * np.log10(max(1e-12, (r ** 2).sum()) / max(1e-12, ((r - e) ** 2).sum()))), 2))
    return out


def level_db(x, mix):
    return round(float(10 * np.log10(max(1e-12, (x ** 2).sum()) / max(1e-12, (mix ** 2).sum()))), 2)


def score(ref, est, mix):
    """An estimate's stems against a reference's: median SDR per second, every second's, and each stem's level."""
    n = min(len(mix), len(ref["drums"]), len(est["drums"]))
    secs = {k: per_second_sdr(ref[k][:n], est[k][:n]) for k in ORDER}
    return {"sdr_vs_offline": {k: round(float(np.median(v)), 2) if v else None for k, v in secs.items()},
            "sdr_seconds": secs, "level_db": {k: level_db(est[k][:n], mix[:n]) for k in ORDER}}


def run_demucs(model, wavs, out_dir):
    """Demucs through Cipher's own wrapper and venv, on the GPU as Cipher runs it, with float output, unclipped (the
    stems as the model makes them). Seconds it took, for all the files at once (one model load)."""
    t0 = time.time()
    r = subprocess.run([os.path.join(CIPHER, ".venv", "bin", "python"), os.path.join(CIPHER, "demucs_compat.py"), "-n", model,
                        "-o", out_dir, "--float32", "--clip-mode", "none", "-d", "mps", *wavs],
                       capture_output=True, text=True, timeout=7200)
    if r.returncode:
        raise RuntimeError(f"demucs {model}: {r.stderr[-800:]}")
    return time.time() - t0


def demucs_stems(model, out_dir, name):
    """Its stems as ours: drums, bass, other (with htdemucs_6s's guitar and piano), vocals."""
    import soundfile as sf
    d = os.path.join(out_dir, model, name)
    rd = lambda s: sf.read(os.path.join(d, s + ".wav"), dtype="float32")[0]
    st = {k: rd(k) for k in ORDER}
    if model == "htdemucs_6s":
        st["other"] = st["other"] + rd("guitar") + rd("piano")
    return st


def phase_demucs():
    import check_live_stems as clc
    os.makedirs(os.path.join(OUT, "offline"), exist_ok=True)
    out_dir = os.path.join(OUT, "demucs")
    speed_path = os.path.join(OUT, "offline", "_speed.json")
    speed = json.load(open(speed_path)) if os.path.exists(speed_path) else {}
    for model in DEMUCS:
        todo = [label for _, label, _ in CLIPS if os.path.exists(best_path(label))
                and model not in (json.load(open(p)) if os.path.exists(p := os.path.join(OUT, "offline", label + ".json")) else {})]
        if not todo:
            continue
        took = run_demucs(model, [clip_path(l) for l in todo], out_dir)
        speed[model] = {"seconds": round(took, 1), "audio_s": CLIP_S * len(todo), "x_realtime": round(CLIP_S * len(todo) / took, 2)}
        log(f"demucs {model}: {len(todo)} clips in {took:.0f} s")
        for label in todo:
            mix = clc.decode(clip_path(label))
            ref = {k: clc.decode(best_path(label), t) for t, k in zip((1, 2, 3, 4), ORDER)}
            p = os.path.join(OUT, "offline", label + ".json")
            res = json.load(open(p)) if os.path.exists(p) else {"song": label}
            res[model] = score(ref, demucs_stems(model, out_dir, label), mix)
            with open(p, "w") as f:
                json.dump(res, f, indent=1)
            if label not in EXAMPLES:
                shutil.rmtree(os.path.join(out_dir, model, label), ignore_errors=True)
    with open(speed_path, "w") as f:
        json.dump(speed, f, indent=1)


def musdb_setup():
    """MUSDB18's test excerpts, one after another with silence between, as one file (mix.wav): (folder, names, their
    tracks [mix, drums, bass, other, vocals], where each is in the file (start, frames), the mix, genres)."""
    import csv
    import check_live_stems as clc
    import soundfile as sf
    d = os.path.join(OUT, "musdb")
    if not os.path.exists(os.path.join(d, "test")):   # MUSDB18-7: 7 s of each song (Zenodo, ~150 MB), and its genres
        os.makedirs(d, exist_ok=True)
        subprocess.run(["curl", "-sSL", "-o", os.path.join(d, "m7.zip"), "https://zenodo.org/record/3270814/files/MUSDB18-7-STEMS.zip"], check=True)
        subprocess.run(["unzip", "-q", "-o", "m7.zip"], cwd=d, check=True)
        os.remove(os.path.join(d, "m7.zip"))
        subprocess.run(["curl", "-sSL", "-o", os.path.join(d, "tracklist.csv"),
                        "https://raw.githubusercontent.com/sigsep/website/master/content/datasets/assets/tracklist.csv"], check=True)
    genre = {r["Track Name"]: r["Genre"] for r in csv.DictReader(open(os.path.join(d, "tracklist.csv")))}
    names = sorted(f[:-len(".stem.mp4")] for f in os.listdir(os.path.join(d, "test")) if f.endswith(".stem.mp4"))
    tracks = {n: [clc.decode(os.path.join(d, "test", n + ".stem.mp4"), t) for t in range(5)] for n in names}
    gap = np.zeros((int(MUSDB_GAP * SR), 2), np.float32)
    index, parts, at = {}, [], 0
    for n in names:
        k = min(len(x) for x in tracks[n])
        index[n] = (at, k)
        parts += [tracks[n][0][:k], gap]
        at += k + len(gap)
    mix = np.concatenate(parts)
    if not os.path.exists(os.path.join(d, "mix.wav")):
        sf.write(os.path.join(d, "mix.wav"), mix, SR, subtype="FLOAT")
    return d, names, tracks, index, mix, genre


def musdb_score(est, names, tracks, index, tag=""):
    """Each estimate's SDR per excerpt and stem against the real stems, and its vocals where nobody sings."""
    scores, leak = {}, {}
    for e, st in est.items():
        scores[e], leak[e] = {}, {}
        for n in names:
            a, k = index[n]
            s = {}
            for j, stem in enumerate(ORDER):
                r, x = tracks[n][j + 1][:k], st[stem][a:a + k]
                if (r ** 2).sum() > 1e-2:   # (a stem that's silent in this excerpt has no SDR)
                    s[stem] = round(float(10 * np.log10((r ** 2).sum() / max(1e-12, ((r - x) ** 2).sum()))), 2)
                elif stem == "vocals":     # no voice here: any vocals the engine finds are a leak (dB under the mix)
                    leak[e][n] = level_db(x, tracks[n][0][:k])
            scores[e][n] = s
        log(f"musdb{tag} {e}: " + ", ".join(f"{stem} {np.median([v[stem] for v in scores[e].values() if stem in v]):.1f}" for stem in ORDER))
    return scores, leak


def phase_musdb():
    """Every engine on MUSDB18's test excerpts (7 s, real multitracks), as one file; each excerpt's SDR against its
    real stems."""
    import check_live_stems as clc
    import soundfile as sf
    d, names, tracks, index, mix, genre = musdb_setup()
    mix_wav = os.path.join(d, "mix.wav")
    audio_s = sum(k for _, k in index.values()) / SR
    est, speed = {}, {}
    # Best
    bp = os.path.join(d, "best.stem.mp4")
    meta = run_best("stembench-musdb", mix_wav, bp) if not os.path.exists(bp) else json.load(open(bp.replace(".stem.mp4", ".json")))
    est["best"] = {k: clc.decode(bp, t) for t, k in zip((1, 2, 3, 4), ORDER)}
    speed["best"] = round(len(mix) / SR / best_seconds(meta), 2)
    # Demucs
    for model in DEMUCS:
        if not os.path.exists(os.path.join(d, model, "mix", "vocals.wav")):
            took = run_demucs(model, [mix_wav], d)
            json.dump({"seconds": took}, open(os.path.join(d, model + ".json"), "w"))
        est[model] = demucs_stems(model, d, "mix")
        speed[model] = round(len(mix) / SR / json.load(open(os.path.join(d, model + ".json")))["seconds"], 2)
    # the live engines, as the app drives them (a load, a jump, filling in)
    w = clc.Worker()
    try:
        for i, e in enumerate(("stemgen", "roformer")):
            if not os.path.exists(os.path.join(d, f"musdb.{e}.vocals.wav")):
                r = clc.run_engine(w, e, mix, None, 900 + i, d, "musdb")
                json.dump(r, open(os.path.join(d, e + ".json"), "w"))
            est[e] = {k: sf.read(os.path.join(d, f"musdb.{e}.{k}.wav"), dtype="float32")[0] for k in ORDER}
            speed[e] = json.load(open(os.path.join(d, e + ".json")))["x_realtime"]
    finally:
        w.close()
    scores, leak = musdb_score(est, names, tracks, index)
    with open(os.path.join(d, "scores.json"), "w") as f:
        json.dump({"scores": scores, "vocal_leak": leak, "genre": {n: genre.get(n) for n in names}, "speed": speed, "audio_s": audio_s}, f, indent=1)


# bass for Best: models from ZFTurbo's Music-Source-Separation-Training (MIT), trained on MUSDB18's 100 training songs
# only (so not on its test songs), run on Best's instrumental as Best runs BS-RoFormer; stembench/msst_run.py
BASS_MODELS = {"scnet_large": ("scnet", "config_musdb18_scnet_large_starrytong.yaml", "SCNet-large_starrytong_fixed.ckpt"),
               "scnet_small": ("scnet", "config_musdb18_scnet.yaml", "scnet_checkpoint_musdb18.ckpt")}


def best_seconds(meta):
    """Best's model time (no decoding or writing): vocal passes, drums + bass, SCNet's bass."""
    t = meta["seconds"]
    return t["vocals"] + t["drums_bass"] + t.get("bass", 0)


def phase_variants():
    """Best as it was (three vocal passes, BS-RoFormer's bass) against what it is now (two passes, bass averaged with
    SCNet small's) and the other ways tried, on MUSDB's real stems: one or three vocal passes; SCNet small or large's bass
    in place of BS-RoFormer's, or averaged with it (on the old Best's instrumental; OTHER stays the rest, so the four still
    add up). Also the vocals found on the two songs where nobody sings."""
    import check_live_stems as clc
    import soundfile as sf
    d, names, tracks, index, mix, _ = musdb_setup()
    mix_wav, mix_s = os.path.join(d, "mix.wav"), len(mix) / SR
    stems_of = lambda p: {k: clc.decode(p, t) for t, k in zip((1, 2, 3, 4), ORDER)}
    est, speed, extra = {}, {}, {}
    est["best"] = stems_of(os.path.join(d, "best.stem.mp4"))
    speed["best"] = mix_s / best_seconds(json.load(open(os.path.join(d, "best.json"))))
    for q in ("old", "one"):   # (three passes: the old Best's; its vocals don't depend on the bass)
        p = os.path.join(d, f"best-{q}.stem.mp4")
        meta = json.load(open(p.replace(".stem.mp4", ".json"))) if os.path.exists(p) else run_best(f"stembench-musdb-{q}", mix_wav, p, q)
        est[f"best_{q}"] = stems_of(p)
        speed[f"best_{q}"] = mix_s / best_seconds(meta)
    old = est["best_old"]
    inst = os.path.join(d, "instrumental-old.wav")
    if not os.path.exists(inst):
        n = min(len(mix), len(old["vocals"]))
        sf.write(inst, mix[:n] - old["vocals"][:n], SR, subtype="FLOAT")
    venv = os.path.join(ROOT, "work", "msst-venv", "bin", "python")
    for name, (mtype, cfg, ckpt) in BASS_MODELS.items():
        od = os.path.join(d, name)
        if not os.path.exists(os.path.join(od, "run.json")):
            c = os.path.join(ROOT, "work", "msst", "ckpt")
            r = subprocess.run([venv, os.path.join(ROOT, "stembench", "msst_run.py"), mtype, os.path.join(c, cfg), os.path.join(c, ckpt), od, inst],
                               capture_output=True, text=True, timeout=7200)
            if r.returncode:
                log(f"variants {name}: failed: {r.stderr[-600:]}"); continue
        run = json.load(open(os.path.join(od, "run.json")))
        bass = sf.read(os.path.join(od, "instrumental-old", "bass.wav"), dtype="float32")[0]
        n = min(len(bass), len(old["bass"]))
        for tag, b in ((name, bass[:n]), (f"{name}_avg", (bass[:n] + old["bass"][:n]) / 2)):
            v = {k: old[k][:n] for k in ("vocals", "drums")}
            v["bass"] = b
            v["other"] = mix[:n] - v["vocals"] - v["drums"] - b
            est[tag] = v
        speed[name] = speed[f"{name}_avg"] = mix_s / (mix_s / speed["best_old"] + run["seconds"])   # (the old Best, plus this)
        extra[name] = run
    scores, _ = musdb_score(est, names, tracks, index, " variants")
    # the vocal passes where nobody sings: our two instrumentals
    leak = {"best": {}, "best_old": {}, "best_one": {}}
    for _, label, _ in CLIPS:
        if KIND[label] != "Instrumental":
            continue
        m = clc.decode(clip_path(label))
        leak["best"][label] = level_db(clc.decode(best_path(label), 4), m)
        for q in ("old", "one"):
            p = os.path.join(d, f"clip-{q}-{label}.stem.mp4")
            if not os.path.exists(p):
                run_best(f"stembench-clip-{q}", clip_path(label), p, q)
            leak[f"best_{q}"][label] = level_db(clc.decode(p, 4), m)
    with open(os.path.join(d, "variants.json"), "w") as f:
        json.dump({"scores": scores, "speed": {k: round(v, 2) for k, v in speed.items()}, "models": extra, "leak": leak}, f, indent=1)


FISSION_COMMIT = "68b464ecb92f6d6b60747e52a46279b77e401db5"
# (name, model, quality), quickest first
FISSION = (("fission_small", "v1-Small", "medium"), ("fission_large_medium", "v1-Large", "medium"),
           ("fission_large_highest", "v1-Large", "highest"))


def fission_venv():
    """Stem Fission's own venv in work/ (made once): its Python. Without torchcodec, which WAVs don't need."""
    venv = os.path.join(ROOT, "work", "fission-venv")
    py = os.path.join(venv, "bin", "python")
    if subprocess.run([py, "-c", "import stem_fission, soundfile"], capture_output=True).returncode if os.path.exists(py) else True:
        log("fission: making work/fission-venv")
        subprocess.run(["uv", "venv", "-q", "--clear", "--python", "cpython-3.12-macos-aarch64", venv], check=True)
        pip = ["uv", "pip", "install", "-q", "--python", py]
        subprocess.run([*pip, "torch==2.11.0", "torchaudio==2.11.0", "numpy", "soundfile"], check=True)
        subprocess.run([*pip, "--no-deps", f"git+https://github.com/facebookresearch/stem-fission@{FISSION_COMMIT}"], check=True)
    return py


def phase_fission():
    """Stem Fission against Best on MUSDB's real stems, each run on the mix; OTHER is the rest, as in the app. Also Best
    with only its bass from Large at medium, and the vocals found on the two songs where nobody sings. The scores are
    saved after each model, so Large at highest can be stopped and carried on later."""
    import check_live_stems as clc
    import soundfile as sf
    d, names, tracks, index, mix, _ = musdb_setup()
    mix_wav, mix_s = os.path.join(d, "mix.wav"), len(mix) / SR
    bp = os.path.join(d, "best.stem.mp4")
    meta = json.load(open(bp.replace(".stem.mp4", ".json"))) if os.path.exists(bp) else run_best("stembench-musdb", mix_wav, bp)
    best = {k: clc.decode(bp, t) for t, k in zip((1, 2, 3, 4), ORDER)}
    est, speed, models, leak = {"best": best}, {"best": mix_s / best_seconds(meta)}, {}, {}

    def with_rest(v):
        n = min(len(mix), *(len(x) for x in v.values()))
        v = {k: x[:n] for k, x in v.items()}
        v["other"] = mix[:n] - v["vocals"] - v["drums"] - v["bass"]
        return v

    quiet = [l for _, l, _ in CLIPS if KIND[l] == "Instrumental" and os.path.exists(clip_path(l)) and os.path.exists(best_path(l))]
    if quiet:
        leak["best"] = {l: level_db(clc.decode(best_path(l), 4), clc.decode(clip_path(l))) for l in quiet}
    else:
        log("fission: no instrumental clips here (--phase best makes them), so no vocal leak")
    py = fission_venv()
    for name, model, quality in FISSION:
        od = os.path.join(d, name)
        run = [py, os.path.join(ROOT, "stembench", "fission_run.py"), model, quality, od]
        if subprocess.run([*run, "vocals,drums,bass", mix_wav]).returncode:   # (its progress goes to the terminal)
            log(f"fission {name}: failed (its error is above)")
            continue
        rd = lambda song, stem: sf.read(os.path.join(od, song, stem + ".wav"), dtype="float32")[0]
        took = json.load(open(os.path.join(od, "mix", "run.json")))
        est[name] = with_rest({k: rd("mix", k) for k in ("vocals", "drums", "bass")})
        speed[name] = mix_s / sum(r["seconds"] for r in took.values())
        models[name] = {"seconds": {k: r["seconds"] for k, r in took.items()}, "gpu_peak_gb": max(r["gpu_peak_gb"] for r in took.values())}
        if name == "fission_large_medium":
            est["best_fission_bass"] = with_rest({"vocals": best["vocals"], "drums": best["drums"], "bass": est[name]["bass"]})
            speed["best_fission_bass"] = mix_s / (best_seconds(meta) + took["bass"]["seconds"])
        if quiet and quality == "medium":
            stems = "vocals,drums,bass" if model == "v1-Small" else "vocals"
            if subprocess.run([*run, stems, *(clip_path(l) for l in quiet)]).returncode == 0:
                leak[name] = {l: level_db(rd(l, "vocals"), clc.decode(clip_path(l))) for l in quiet}
        scores, _ = musdb_score(est, names, tracks, index, " fission")
        closer = {e: {k: [sum(v[k] > scores["best"][n][k] for n, v in s.items() if k in v), sum(k in v for v in s.values())] for k in ORDER}
                  for e, s in scores.items() if e != "best"}
        for e, c in closer.items():
            log(f"fission {e}: x{speed[e]:.2f} real time; closer than Best on " + ", ".join(f"{k} {a}/{b}" for k, (a, b) in c.items()))
        with open(os.path.join(d, "fission.json"), "w") as f:
            json.dump({"scores": scores, "closer": closer, "speed": {k: round(v, 3) for k, v in speed.items()}, "models": models, "leak": leak}, f, indent=1)
    if len(est) == 1:
        raise SystemExit("fission: every model failed")


def quality_one(w, clc, label, kind, src, ref_path, sid, out_json, keep_wavs):
    import soundfile as sf
    mix = clc.decode(src)
    ref = {k: clc.decode(ref_path, t) for t, k in zip((1, 2, 3, 4), ORDER)}
    n = min(len(mix), len(ref["drums"]))
    res = {"song": label, "kind": kind, "seconds": len(mix) / SR,
           "best": {"level_db": {k: level_db(ref[k][:n], mix[:n]) for k in ORDER}}}
    wav_dir = os.path.join(OUT, "wav")
    for e in ("stemgen", "roformer"):
        r = clc.run_engine(w, e, mix, ref, sid + (e == "roformer"), wav_dir, label)
        stems = {k: sf.read(os.path.join(wav_dir, f"{label}.{e}.{k}.wav"), dtype="float32")[0] for k in ORDER}
        r["sdr_seconds"] = {k: per_second_sdr(ref[k][:n], stems[k][:n]) for k in ORDER}
        r["level_db"] = {k: level_db(stems[k][:n], mix[:n]) for k in ORDER}
        res[e] = r
        if not keep_wavs:
            for k in ORDER:
                os.remove(os.path.join(wav_dir, f"{label}.{e}.{k}.wav"))
        log(f"quality {label} / {e}: " + ", ".join(f"{k} {v}" for k, v in r["sdr_vs_offline"].items()), f"x{r['x_realtime']}")
    with open(out_json, "w") as f:
        json.dump(res, f, indent=1)


def phase_quality(full=False):
    import check_live_stems as clc
    sub = "full" if full else "quality"
    os.makedirs(os.path.join(OUT, sub), exist_ok=True)
    if full:
        import config
        items = []
        for u in sorted(os.listdir(config.STEMS_META)):
            try:
                m = json.load(open(os.path.join(config.STEMS_META, u, "meta.json")))
            except (OSError, ValueError):
                continue
            if m.get("file") and os.path.exists(m["file"]) and os.path.exists(m.get("source", "")) and not u.startswith("stembench-"):
                items.append((slug(m["source"]), "Whole song", m["source"], m["file"]))
    else:
        items = [(label, kind, clip_path(label), best_path(label)) for kind, label, _ in CLIPS]
    w = clc.Worker()
    try:
        for i, (label, kind, src, ref) in enumerate(items):
            out = os.path.join(OUT, sub, label + ".json")
            if os.path.exists(out) or not os.path.exists(ref):
                continue
            quality_one(w, clc, label, kind, src, ref, 100 + 10 * i, out, label in EXAMPLES and not full)
    finally:
        w.close()


def main():
    global LIVE_OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", default="live,repeat,two,best,quality,full,demucs,musdb")
    ap.add_argument("--live-into", default="", help="the livecheck phases' results in this subfolder (say, after a change)")
    ap.add_argument("--repeat", default="8,4", help="repeat runs: BS-RoFormer, StemgenRT")
    ap.add_argument("--engine", default="both", help="livecheck's engines: roformer, stemgen or both")
    ap.add_argument("--livecheck-root", default=ROOT, help="the checkout to build and run livecheck in (the code before a change)")
    a = ap.parse_args()
    phases = a.phase.split(",")
    LIVE_OUT = os.path.join(OUT, a.live_into)
    ENGINE[0] = a.engine
    LC_ROOT[0] = os.path.abspath(a.livecheck_root)
    nr, ns = (int(x) for x in a.repeat.split(","))
    os.makedirs(OUT, exist_ok=True)
    log("start", phases, a.live_into)
    bin_ = livecheck_bin() if {"live", "repeat", "two"} & set(phases) else None
    for p in phases:
        t0 = time.time()
        {"live": lambda: phase_live(bin_), "repeat": lambda: phase_repeat(bin_, nr, ns), "two": lambda: phase_two(bin_),
         "best": phase_best, "quality": phase_quality, "full": lambda: phase_quality(full=True), "demucs": phase_demucs,
         "musdb": phase_musdb, "variants": phase_variants, "fission": phase_fission}[p]()
        log(f"phase {p} done in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
