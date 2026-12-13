#!/usr/bin/env python3
"""One-time migration (safe to re-run):
  1. FLAC stem folders -> one NI STEM file each (.stem.mp4), verified, then the FLACs are deleted
  2. project records (stems_cache/, phrasing/edits/) -> META-DATA in the data folder, hash-checked, then removed locally

Run: arch -arm64 stems/.venv/bin/python stems/migrate.py [--dry-run]
"""
import argparse
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import config  # noqa: E402
import paths  # noqa: E402
import stemfile  # noqa: E402

OLD_STEMS = os.path.join(config.PROJECT, "stems_cache")
OLD_EDITS = os.path.join(config.PROJECT, "phrasing", "edits")
FLAC_NAMES = ("vocals.flac", "drums.flac", "bass.flac", "other.flac")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def mono(path, stream=None, seconds=90):
    args = ["ffmpeg", "-nostdin", "-v", "error", "-i", path]
    if stream is not None:
        args += ["-map", f"0:a:{stream}"]
    args += ["-t", str(seconds), "-ac", "1", "-ar", "11025", "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(args, capture_output=True, check=True).stdout, np.float32)


def envelope_corr(a, b, hop=110):
    n = min(len(a), len(b)) // hop
    if n < 10:
        return 0.0
    ea = np.sqrt((a[:n * hop].reshape(n, hop) ** 2).mean(1))
    eb = np.sqrt((b[:n * hop].reshape(n, hop) ** 2).mean(1))
    return float(np.corrcoef(ea, eb)[0, 1])


def copy_verified(src, dst):
    config.makedirs_on_drive(os.path.dirname(dst))
    shutil.copyfile(src, dst + ".part")
    os.replace(dst + ".part", dst)
    if sha(src) != sha(dst):
        raise RuntimeError(f"copy mismatch: {dst}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    config.require_drive()
    report = []

    # ---- 1. FLAC folders -> .stem.mp4
    for mp in sorted(glob.glob(os.path.join(OLD_STEMS, "*", "meta.json"))):
        uuid = os.path.basename(os.path.dirname(mp))
        with open(mp) as f:
            meta = json.load(f)
        folder, files = meta.get("folder"), meta.get("files") or {}
        if not folder or not files:
            continue  # analysis-only record: nothing to convert
        src = meta["source"]
        out = paths.default_dest(src) or (folder.rstrip("/") + paths.STEM_EXT)
        before = os.stat(src)
        if not all(os.path.isfile(f) for f in files.values()):
            report.append(f"SKIP {uuid}: FLAC stems missing in {folder}")
            continue
        if os.path.exists(out):
            report.append(f"SKIP {uuid}: {out} already exists (not overwriting)")
            continue
        if a.dry_run:
            report.append(f"would convert {folder} -> {out}")
            continue
        config.makedirs_on_drive(os.path.dirname(out))
        stemfile.write_stem(src, files, out, tag_src=src, work_dir=config.WORK_DIR if os.path.isdir(config.WORK_DIR) else None)
        info = stemfile.verify(out)
        corr = envelope_corr(mono(files["vocals"]), mono(out, stream=4))
        if corr < 0.95:
            raise RuntimeError(f"{out}: vocals track doesn't match vocals.flac (envelope correlation {corr:.3f})")
        after = os.stat(src)
        assert (before.st_size, before.st_mtime) == (after.st_size, after.st_mtime), f"source changed?! {src}"
        flac_bytes = sum(os.path.getsize(f) for f in files.values())
        # delete only the four FLACs this tool wrote, then the folder if nothing else is in it
        for f in files.values():
            os.remove(f)
        ds = os.path.join(folder, ".DS_Store")
        if os.path.exists(ds):
            os.remove(ds)
        left = os.listdir(folder)
        if not left:
            os.rmdir(folder)
        meta.pop("files", None); meta.pop("folder", None)
        meta.update(file=out, bytes=info["bytes"], format="NI STEM (.stem.mp4), AAC 256 kbps",
                    tracks=["mix", *paths.STEM_ORDER], analysisOnly=False, migratedFrom="FLAC folder")
        with open(mp, "w") as f:
            json.dump(meta, f, indent=1)
        report.append(f"converted {os.path.basename(out)}: {info['tracks']} tracks, {info['bytes'] / 1e6:.0f} MB "
                      f"(was {flac_bytes / 1e6:.0f} MB of FLAC), vocals match {corr:.3f}; FLACs deleted"
                      + (f"; kept folder (other files: {left})" if left else "; folder removed"))

    # ---- 2. move records to META-DATA
    moved = 0
    for d in sorted(glob.glob(os.path.join(OLD_STEMS, "*"))):
        uuid = os.path.basename(d)
        if not os.path.isdir(d) or len(uuid) != 32:
            continue
        for name in ("meta.json", "peaks.json", "bars.npz"):
            s = os.path.join(d, name)
            if os.path.exists(s):
                if a.dry_run:
                    report.append(f"would move {s}")
                    continue
                copy_verified(s, os.path.join(config.STEMS_META, uuid, name))
                os.remove(s)
                moved += 1
        if not a.dry_run and not os.listdir(d):
            os.rmdir(d)
    for s in sorted(glob.glob(os.path.join(OLD_EDITS, "*.json"))):
        if a.dry_run:
            report.append(f"would move {s}")
            continue
        copy_verified(s, os.path.join(config.EDITS_DIR, os.path.basename(s)))
        os.remove(s)
        moved += 1
        report.append(f"moved your edits {os.path.basename(s)} -> {config.EDITS_DIR}")
    if not a.dry_run:
        for leftover in glob.glob(os.path.join(OLD_STEMS, "sep-*")):  # scratch dirs from interrupted runs
            shutil.rmtree(leftover, ignore_errors=True)
        for d in (OLD_STEMS, OLD_EDITS):
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
        report.append(f"moved {moved} record files to {config.META_ROOT}")
    print("\n".join(report))


if __name__ == "__main__":
    main()
