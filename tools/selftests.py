"""Runs the pages' self-tests (?selftest=… in twodeck.html, autodj.html, mashup.html) one after another in the real app,
silent and in the background, and says for each: did it run, page errors, hangs, explicit FAILs, and how the audio and
the page kept up (late audio callbacks, worst render, longest main-thread hold-up, peak memory).

Needs: a built app (app/build.sh), a server from this folder already running (it picks songs from your library), and
djay's library. Plays nothing aloud (--silent), leaves the controllers alone, touches no saved settings or playlists.
The app's windows open behind yours (open -g); expect it in the Dock while it runs.

    python3 phrasedj_server.py --port 8790 --no-open &       (then:)
    python3 tools/selftests.py [--only sync,flow] [--server http://127.0.0.1:8790] [--json out.json] [--list]

Exit status 1 when any test fails. --json writes every number, to compare two runs (e.g. main vs a branch).
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.expanduser("~/Library/Logs/PhraseDJ.log")
CRASHES = os.path.expanduser("~/Library/Logs/PhraseDJ/crashes")

# (name, page with {a} {b} {c} {d} {plain} filled in, seconds). Left out: tests that need a person, a device, a folder
# of clips or a radio server (cue, dragwhere, video, cast, videorec, layers), screenshot-only ones (snap, mutestem), and
# the ones that make and delete playlists or change exclusions (hidein, sidesel, hideadd, delpl, marks).
TESTS = [
    ("sync", "/twodeck?selftest=sync&a={a}&b={b}", 25),
    ("flow", "/twodeck?selftest=flow&a={a}&b={b}", 75),
    ("stems", "/twodeck?selftest=stems&a={a}&stems=4", 20),
    ("live", "/twodeck?selftest=live&a={plain}", 45),
    ("ph", "/twodeck?selftest=ph&a={a}&play=1", 20),
    ("vinyl", "/twodeck?selftest=vinyl&b={b}", 25),
    ("echo", "/twodeck?selftest=echo&a={a}&t=40&play=1&stems=4", 30),
    ("filter", "/twodeck?selftest=filter&a={a}&t=40&play=1", 25),
    ("fx", "/twodeck?selftest=fx&a={a}&play=1", 45),
    ("fxpost", "/twodeck?selftest=fxpost&a={a}&play=1", 25),
    ("autocues", "/twodeck?selftest=autocues&a={a}", 15),
    ("hotcue", "/twodeck?selftest=hotcue&a={a}", 25),
    ("pretrigger", "/twodeck?selftest=pretrigger&a={a}&b={b}&play=1", 45),
    ("syncpitch", "/twodeck?selftest=syncpitch&a={a}&b={b}", 20),
    ("autotohot", "/twodeck?selftest=autotohot&a={a}", 20),
    ("drag", "/twodeck?selftest=drag&b={b}&playb=1", 20),
    ("loop", "/twodeck?selftest=loop&a={a}&wave=scroll&n=16", 45),
    ("gradspin", "/twodeck?selftest=gradspin&a={a}&b={b}", 30),
    ("lead", "/twodeck?selftest=lead&a={a}&b={b}&c={c}", 45),
    ("keysync", "/twodeck?selftest=keysync&a={a}&b={b}", 25),
    ("perf", "/twodeck?selftest=perf&a={a}&b={b}&play=1&playb=1", 25),
    ("libperf", "/twodeck?selftest=libperf&a={a}&btest={b}&play=1", 18),
    ("fps", "/twodeck?selftest=fps&a={a}&b={b}&stems=4", 45),
    ("settings", "/twodeck?selftest=settings&a={a}&play=1", 25),
    ("rebuild", "/twodeck?selftest=rebuild&a={a}&play=1", 25),
    ("overlayclose", "/twodeck?selftest=overlayclose&a={a}&play=1", 25),
    ("videoover", "/twodeck?selftest=videoover&a={a}&play=1", 25),
    ("shiftsel", "/twodeck?selftest=shiftsel", 20),
    ("dragdeck", "/twodeck?selftest=dragdeck", 20),
    ("widest", "/twodeck?selftest=widest", 15),
    ("four", "/fourdeck?selftest=four&a={a}&b={b}&c={c}&d={d}", 45),
    ("adj-tx", "/autodj?selftest=tx&autostart=1&nohist=1", 90),
    ("adj-next", "/autodj?selftest=next&autostart=1&nohist=1", 60),
    ("adj-emerg", "/autodj?selftest=emerg&autostart=1&nohist=1", 60),
    ("adj-early", "/autodj?selftest=early&autostart=1&nohist=1", 75),
    ("adj-anytime", "/autodj?selftest=anytime&autostart=1&nohist=1", 90),
    ("adj-libown", "/autodj?selftest=libown&autostart=1&nohist=1", 60),
    ("adj-scratchdeck", "/autodj?selftest=scratchdeck&autostart=1&nohist=1", 75),
    ("adj-scratchstay", "/autodj?selftest=scratchstay&autostart=1&nohist=1", 45),
    ("adj-scratchthrow", "/autodj?selftest=scratchthrow&autostart=1&nohist=1", 45),
    ("adj-scratchplay", "/autodj?selftest=scratchplay&autostart=1&nohist=1", 45),
    ("adj-fps", "/autodj?selftest=fps&autostart=1&nohist=1", 60),
    ("adj-gotwostems", "/autodj?selftest=gotwostems&autostart=1&nohist=1", 45),
    ("adj-widest", "/autodj?selftest=widest", 15),
    ("mash-tx", "/mashup?selftest=tx&autostart=1&nohist=1&inst={allstems}&voc={allstems}", 90),
    ("mash-edit", "/mashup?selftest=edit&autostart=1&nohist=1&inst={allstems}&voc={allstems}", 60),
    ("mash-fx", "/mashup?selftest=fx&autostart=1&nohist=1&inst={allstems}&voc={allstems}", 60),
    ("mash-stems", "/mashup?selftest=stems&autostart=1&nohist=1&inst={allstems}&voc={allstems}", 90),
    ("mash-widest", "/mashup?selftest=widest", 15),
]

# the words a test's lines carry, where they aren't "selftest <tag>" (MASHUP's tests log through its own "mashup: …")
SAYS = {"mash-edit": "mashup: selftest:", "mash-fx": "mashup: fxcheck", "mash-stems": "mashup: stemtest:"}

PAGE_ERROR = re.compile(r"page: (?:page error |video page: |broadcast page: )(.*)")   # (Highlight.swift's hook, on every page)
HANG = re.compile(r"main thread: not answering|page: not answering|web process ended|main thread held up ~(\d+) ms")
FAILED = re.compile(r"\b(?:FAIL|WRONG|CHECK)\b|doesn't fit")   # (the self-tests' verdicts besides OK)
AUDIO = re.compile(r"audio worst render ([\d.]+) of ([\d.]+) ms, (\d+) of (\d+) callbacks late")
ENDED = re.compile(r"set: ended .* worst render ([\d.]+) ms · (\d+) late callbacks · live stems fell behind (\d+) times · peak memory (\d+) MB")


def get(server, path):
    with urllib.request.urlopen(server + path, timeout=30) as r:
        return json.load(r)


def pick_songs(server):
    """Four songs with stems (a–d) and one without (for real-time stems), from the library."""
    stems = get(server, "/api/library/stems")["items"]
    if len(stems) < 2:
        sys.exit("needs at least 2 songs with stems in the library")
    s = [t["uuid"] for t in stems]
    have = set(s)
    plain = next((t["uuid"] for t in get(server, "/api/search?q=" + urllib.parse.quote("e"))
                  if t["uuid"] not in have and t.get("duration", 0) > 120), s[0])
    return {"a": s[0], "b": s[1], "c": s[2 % len(s)], "d": s[3 % len(s)], "plain": plain,
            "allstems": "00000000-0000-0000-0000-000000000000"}   # (MASHUP's playlists: All Stems, phrasedj_server.ALL_STEMS)


def read_from(offset):
    """The app's log written since `offset` (across a rotation to PhraseDJ.1.log)."""
    size = os.path.getsize(LOG)
    if size < offset:   # rotated mid-run: the rest of the old file, then the new one
        with open(LOG.replace(".log", ".1.log"), "rb") as f:
            f.seek(offset)
            old = f.read()
        offset = 0
    else:
        old = b""
    with open(LOG, "rb") as f:
        f.seek(offset)
        return (old + f.read()).decode("utf8", "replace")


def run(app, server, name, page, secs):
    offset = os.path.getsize(LOG) if os.path.exists(LOG) else 0
    crashes = set(glob.glob(os.path.join(CRASHES, "*")))
    t0 = time.time()
    # open -g: behind the windows in front; -W: wait for it to quit; -n: a new instance even if one is open
    subprocess.run(["open", "-g", "-W", "-n", "--env", f"PHRASEDJ_SERVER={server}", app, "--args", "--silent",
                    "--always-draw", "--no-controllers", "--log-main-stalls", "--quit-after", str(secs), "--page", page],
                   timeout=secs + 120, check=False)
    took = time.time() - t0
    text = read_from(offset)
    lines = text.splitlines()
    tag = name.split("-", 1)[-1]
    said = [ln for ln in lines if "page: selftest" in ln or f"selftest {tag}" in ln or f"{tag}test:" in ln
            or (name in SAYS and SAYS[name] in ln)]   # (one test a run)
    errors = [m.group(1)[:160] for ln in lines if (m := PAGE_ERROR.search(ln))]
    fails = [ln.split(" ", 1)[-1][:600] for ln in said if FAILED.search(ln)]
    holdups = [int(m.group(1)) for ln in lines if (m := HANG.search(ln)) and m.group(1)]
    frozen = [ln.split(" ", 1)[-1][:120] for ln in lines if (m := HANG.search(ln)) and not m.group(1)]
    audio = [m.groups() for ln in lines if (m := AUDIO.search(ln))]
    ended = next((m.groups() for ln in lines if (m := ENDED.search(ln))), None)
    late = max([int(a[2]) for a in audio] + ([int(ended[1])] if ended else []), default=0)
    worst = max([float(a[0]) for a in audio] + ([float(ended[0])] if ended else []), default=0.0)
    budget = max([float(a[1]) for a in audio], default=0.0)
    crashed = sorted(set(glob.glob(os.path.join(CRASHES, "*"))) - crashes)
    quit_ok = "==== quit" in text
    problems = []
    if not quit_ok or crashed:
        problems.append("crashed" if crashed else "didn't quit cleanly")
    if not said:
        problems.append("the test never logged")
    metrics = {}
    for line in said:
        if m := re.search(r"selftest libperf: (\d+) songs, controller step ([\d.]+) ms, eject ([\d.]+) ms", line):
            metrics.update(songs=int(m[1]), controllerStepMs=float(m[2]), ejectMs=float(m[3]))
        if m := re.search(r"selftest perf: \d+ frames .* \((\d+)/s\) · drawing ([\d.]+) ms a frame on average, worst ([\d.]+) ms", line):
            metrics.update(fps=int(m[1]), meanDrawMs=float(m[2]), worstDrawMs=float(m[3]))
    if name in ("perf", "libperf") and not metrics:
        problems.append("missing performance results")
    if errors:
        problems.append(f"{len(errors)} page error(s)")
    if fails:
        problems.append(f"{len(fails)} FAIL line(s)")
    if frozen:
        problems.append("froze")
    if late:
        problems.append(f"{late} late audio callback(s)")
    return {"name": name, "page": page, "ok": not problems, "problems": problems, "seconds": round(took, 1),
            "lines": len(said), "errors": errors, "fails": fails, "frozen": frozen, "crashes": crashed,
            **metrics,
            "lateCallbacks": late, "worstRenderMs": worst, "renderBudgetMs": budget,
            "longestHoldupMs": max(holdups, default=0), "holdups": len(holdups),
            "peakMemoryMB": int(ended[3]) if ended else None, "liveStemsBehind": int(ended[2]) if ended else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--server", default="http://127.0.0.1:8790")
    ap.add_argument("--app", default=os.path.join(ROOT, "app/build/PhraseDJ.app"))
    ap.add_argument("--only", help="comma-separated test names")
    ap.add_argument("--json", help="write the results here")
    ap.add_argument("--list", action="store_true")
    o = ap.parse_args()
    tests = [t for t in TESTS if not o.only or t[0] in o.only.split(",")]
    if o.list:
        for n, p, s in tests:
            print(f"{n:18} {s:3} s  {p}")
        return
    if not os.path.isdir(o.app):
        sys.exit(f"no app at {o.app}: run app/build.sh")
    songs = pick_songs(o.server)
    print(f"songs: {songs}  ·  {len(tests)} tests, about {sum(t[2] + 8 for t in tests) // 60} min", flush=True)
    results = []
    for name, page, secs in tests:
        r = run(o.app, o.server, name, page.format(**songs), secs)
        results.append(r)
        perf = f"render {r['worstRenderMs']:.2f}/{r['renderBudgetMs']:.1f} ms · hold-up {r['longestHoldupMs']} ms"
        if r["peakMemoryMB"]:
            perf += f" · {r['peakMemoryMB']} MB"
        print(f"{'ok  ' if r['ok'] else 'FAIL'} {name:18} {r['seconds']:5.0f} s · {perf}"
              + ("" if r["ok"] else "  ← " + ", ".join(r["problems"])), flush=True)
        for e in (r["errors"] + r["fails"] + r["frozen"])[:3]:
            print(f"       {e}")
    bad = [r for r in results if not r["ok"]]
    print(f"\n{len(results) - len(bad)} of {len(results)} passed"
          + (f"; failed: {', '.join(r['name'] for r in bad)}" if bad else ""))
    if o.json:
        with open(o.json, "w") as f:
            json.dump({"songs": songs, "results": results}, f, indent=1)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
