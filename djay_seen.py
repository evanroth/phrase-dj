"""djay Pro 6's beat grid as djay draws it: learned by watching djay. Standard library only.

djay 6 encrypts each song's analysis. What it shows on screen isn't: the app (DjayLearn.swift) drives djay through a
MIDI mapping you open in djay once ("Phrase DJ Remote"). It loads each song of a playlist, seeks it while paused, and
captures djay's window. It reads every beat and bar line in the deck's waveform and sends the readings here, one song
at a time. This works the grid out from them and saves it beside the song's estimate (phrase_grids.set_seen). It's a
djay 6 grid like djay_hints' ("djay6", how "seen"), but djay's own, line for line. grid_edits.grid_source gives it to a
song with no djay 5 grid, before djay_hints' grid.

A song's readings (the app's, kept in META-DATA/djay-seen so a song can be worked out again):
  {uuid, session, djayBPM, clock0, shots: [{v, clock, playhead, width, songStart, songEnd, lines: [[x, bar], ...]}]}
- v: djay's seek (its "scrubbing" control, 0-127). The playhead is at clock0 * v / 127 s, where clock0 is djay's
  length: its clock at v 0, give or take about 5 ms.
- x: a line's centre in pixels; bar: a bar line (djay's beat 1), not a beat line. Only the lines over the song.
- The time of a line is clock0 * v / 127 + (x - playhead) * zoom. zoom (s per pixel) comes from seek 0 and 1: the
  song's start moves by clock0 / 127 between them. One song's pair gives it to about 0.4% (lines snap to whole
  pixels), so a session's songs share the median of all their pairs.
"""
import bisect
import datetime
import json
import math
import os
import re
import threading
import unicodedata

import config

VERSION = 1   # (bump when a rule changes: every learned song is worked out again from its readings)
DIR = os.path.join(config.META_ROOT, "djay-seen")
SAME = 0.030      # s: lines from two shots this close are one beat
STEADY_MS = 3.0   # a straight grid within this (median, ms) of every line: djay's grid is straight
STEADY_WORST = 15.0
_LOCK = threading.Lock()


def _path(uuid):
    return os.path.join(DIR, f"{uuid}.json")


def save_readings(r):
    config.makedirs_on_drive(DIR)
    tmp = _path(r["uuid"]) + f".{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(r, f)
    os.replace(tmp, _path(r["uuid"]))


def readings(uuid):
    try:
        with open(_path(uuid)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def all_readings():
    try:
        names = [n for n in os.listdir(DIR) if n.endswith(".json")]
    except OSError:
        return []
    return [r for r in (readings(n[:-5]) for n in names) if r]


# ---- the zoom

def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return None if not n else xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def spacing(xs):
    """Pixels per beat: a straight line through one shot's lines (their median spacing sets each one's number)."""
    xs = sorted(xs)
    if len(xs) < 3:
        return None
    d = _median([b - a for a, b in zip(xs, xs[1:])])
    if not d:
        return None
    k = [round((x - xs[0]) / d) for x in xs]
    n, sk, sx = len(xs), sum(k), sum(xs)
    skk, skx = sum(a * a for a in k), sum(a * b for a, b in zip(k, xs))
    den = n * skk - sk * sk
    return (n * skx - sk * sx) / den if den else None


def pair_zoom(r):
    """s per pixel from the song's seek 0 and 1 shots, or None. The song's start edge moves by clock0 / 127: that says
    the shift to a pixel and which line of one shot is which in the other (lines repeat every beat); the matched lines
    then say it to a fraction of a pixel."""
    by_v = {s["v"]: s for s in r.get("shots") or []}
    s0, s1 = by_v.get(0), by_v.get(1)
    if not s0 or not s1 or s0.get("songStart") is None or s1.get("songStart") is None or not r.get("clock0"):
        return None
    dx = s0["songStart"] - s1["songStart"]
    if dx < 20:
        return None
    x0 = [x for x, _ in s0["lines"]]
    ppb = spacing(x0) or 1e9
    shifts = []
    for x, _ in s1["lines"]:
        if x0:
            near = min(x0, key=lambda a: abs(a - (x + dx)))
            if abs(near - (x + dx)) < min(ppb / 3, 6):
                shifts.append(near - x)
    if len(shifts) >= 3:
        dx = _median(shifts)
    return r["clock0"] / 127 / dx


def session_zoom(session):
    """djay's zoom for the session's songs (s per pixel), or None. A steady song fits its own to about 0.01% (songZoom,
    saved with its readings once it's worked out): their median, from one song on. Otherwise the median of the songs'
    seek 0/1 pairs (each to about 0.4%), once there are 5. Values more than 1% off the median are left out (djay's zoom
    changed during the session). With neither: earlier sessions' steady songs at the same window width (the session
    "<run>-<width>"), if the session's pairs agree with them to 0.5% (djay keeps its zoom from one day to the next, unless
    you zoom)."""
    rs = [r for r in all_readings() if r.get("session") == session]
    for zs, least in (([r["songZoom"] for r in rs if r.get("songZoom")], 1), ([z for z in map(pair_zoom, rs) if z], 5)):
        if len(zs) >= least:
            m = _median(zs)
            near = [z for z in zs if abs(z / m - 1) < 0.01]
            if len(near) >= least:
                return _median(near)
    width = str(session or "").rpartition("-")[2]
    pairs = [z for z in map(pair_zoom, rs) if z]
    if not width.isdigit() or not pairs:
        return None
    before = [r["songZoom"] for r in all_readings() if r.get("songZoom") and r.get("session") != session
              and str(r.get("session") or "").rpartition("-")[2] == width]
    if not before:
        return None
    m, p = _median(before), _median(pairs)
    before = [z for z in before if abs(z / m - 1) < 0.002]   # (the zoom most of them had)
    return _median(before) if before and abs(p / _median(before) - 1) < 0.005 else None


# ---- the grid

def _fit_line(ks, ts):
    """t = t0 + beat * k: (t0, beat)."""
    n = len(ks)
    sk, st = sum(ks), sum(ts)
    skk, skt = sum(k * k for k in ks), sum(k * t for k, t in zip(ks, ts))
    den = n * skk - sk * sk
    beat = (n * skt - sk * st) / den
    return (st - beat * sk) / n, beat


def lines_in_time(r, zoom):
    """Every line over the song, as (time, bar), sorted, a line seen in two shots once (their times averaged). Two lines
    from different shots are the same beat when closer than a quarter of a beat: with the zoom a little off, a line at
    one shot's edge and the same line at the next one's can be tens of ms apart, but never near a beat."""
    D = r["clock0"]
    pb = [spacing([x for x, _ in s["lines"]]) for s in r["shots"]]
    pb = _median([p for p in pb if p]) or 1e9
    same = max(SAME, 0.25 * pb * zoom)
    pts = sorted((D * s["v"] / 127 + (x - s["playhead"]) * zoom, bool(bar), i) for i, s in enumerate(r["shots"]) for x, bar in s["lines"])
    out = []
    for t, bar, shot in pts:
        if out and t - out[-1][0] < same and shot not in out[-1][3]:
            n = out[-1][2] + 1
            out[-1] = ((out[-1][0] * (n - 1) + t) / n, out[-1][1] or bar, n, out[-1][3] | {shot})
        else:
            out.append((t, bar, 1, {shot}))
    return [(t, bar) for t, bar, _, _ in out]


def _strays(pts):
    """pts [(t, bar)] without lines that split a beat in two: closer than 0.65 of a beat to both neighbours, which are
    themselves a beat apart. djay draws one now and then (at a song's end, a marker), and as a beat it would shift every
    beat number after it."""
    ts = [t for t, _ in pts]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    out = []
    for i, p in enumerate(pts):
        if 0 < i < len(pts) - 1:
            local = _median(gaps[max(0, i - 6):i - 1] + gaps[i + 1:i + 6]) or 0
            a, b = ts[i] - ts[i - 1], ts[i + 1] - ts[i]
            if local and a < 0.65 * local and b < 0.65 * local and abs((a + b) / local - 1) < 0.15:
                continue
        out.append(p)
    return out


def _holes(r, zoom, D, beat):
    """Spans of the song no shot saw ([[from, to]] s), over two beats long: a shot the learner couldn't read. The grid
    there is a guess (the lines either side, filled evenly)."""
    spans = sorted((D * s["v"] / 127 - s["playhead"] * zoom, D * s["v"] / 127 + (s["width"] - s["playhead"]) * zoom)
                   for s in r["shots"])
    out, reach = [], 0.0
    for a, b in spans:
        if a - reach > 2 * beat:
            out.append([round(reach, 2), round(min(a, D), 2)])
        reach = max(reach, b)
    if D - reach > 2 * beat:
        out.append([round(reach, 2), round(D, 2)])
    return out


def _number(ts):
    """Each line's beat number: a gap of several beats (between shots, or a missed line) counts as that many."""
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    beat = _median(gaps)
    ks = [0]
    for i, g in enumerate(gaps):
        local = _median(gaps[max(0, i - 4):i + 5]) or beat
        ks.append(ks[-1] + max(1, round(g / local)))
    return ks


def _lstsq(rows, rhs):
    """Least squares (normal equations, Gauss-Jordan), or None."""
    n = len(rows[0])
    m = [[sum(r[i] * r[j] for r in rows) for j in range(n)] + [sum(r[i] * y for r, y in zip(rows, rhs))] for i in range(n)]
    for c in range(n):
        p = max(range(c, n), key=lambda i: abs(m[i][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-12:
            return None
        for i in range(n):
            if i != c:
                f = m[i][c] / m[c][c]
                m[i] = [a - f * b for a, b in zip(m[i], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def solve(r, zoom=None):
    """The song's grid from its readings: {how "seen", beats, firstDownBeatIndex, beatsPerBar, bpm, steady, ...}, or
    None (too few lines: djay has no grid for the song)."""
    how_zoom = "session" if zoom else "pair"
    zoom = zoom or pair_zoom(r)
    D = r.get("clock0")
    if not zoom or not D:
        return None
    # every line of every shot (v, its distance from the playhead in s), numbered by the beat it's on
    raw = sorted((D * s["v"] / 127 + (x - s["playhead"]) * zoom, s["v"], (x - s["playhead"]) * zoom, bool(bar))
                 for s in r["shots"] for x, bar in s["lines"])
    raw = [q for q in raw if -0.05 <= q[0] <= D + 0.05]
    pts = _strays([(t, bar) for t, bar in lines_in_time(r, zoom) if -0.05 <= t <= D + 0.05])
    if len(pts) < 8:
        return None
    ts = [t for t, _ in pts]
    ks = _number(ts)
    kof = [ks[min(range(len(ts)), key=lambda i: abs(ts[i] - q[0]))] for q in raw]   # (each line: its beat's number)
    # a straight grid through every line, fitting djay's length too (its clock is to the hundredth, each seek ~5 ms):
    # D * v/127 + dx = t0 + beat * k. Lines far off it (djay's filler past its last analysed beat) are left out
    t0, beat = _fit_line(ks, ts)
    keep, c = [True] * len(raw), 1.0
    for it in range(6):
        # unknowns D, t0, beat and the zoom's scale c (dx * c): D * v/127 + dx * c - t0 - beat * k = 0, each line
        # weighted 1/1.5 ms; its clock D * (1 - v/127) = the time left (1/3 ms); the song's end in view at D (1/3 ms)
        rows = [[q[1] / 127 / 1.5, -1 / 1.5, -k / 1.5, q[2] / 1.5] for q, k, ok in zip(raw, kof, keep) if ok]
        rhs = [0.0] * len(rows)
        for sh in r["shots"]:
            if sh.get("clock") is not None and sh["v"] < 127:
                rows.append([(1 - sh["v"] / 127) / 3, 0.0, 0.0, 0.0])
                rhs.append(sh["clock"] / 3)
            if sh.get("songEnd") is not None:
                rows.append([(sh["v"] / 127 - 1) / 3, 0.0, 0.0, (sh["songEnd"] - sh["playhead"]) * zoom / 3])
                rhs.append(0.0)
        sol = _lstsq(rows, rhs)
        if not sol:
            break
        Dfit, t0, beat, c = sol
        res_all = [abs(Dfit * q[1] / 127 + q[2] * c - (t0 + beat * k)) * 1000 for q, k in zip(raw, kof)]
        if it >= 2:
            keep = [e < 25 for e in res_all]
    res = sorted(e for e, ok in zip(res_all, keep) if ok)
    steady = bool(res) and _median(res) < STEADY_MS and res[int(0.95 * (len(res) - 1))] < STEADY_WORST and \
        sum(keep) > 0.9 * len(raw) and abs(Dfit - D) < 0.05
    steady = steady and abs(c - 1) < 0.01
    if steady:   # (djay's grid is straight: one beat length through every line, over the whole song)
        D, zoom, how_zoom = Dfit, zoom * c, "song"
        first = -math.floor(t0 / beat)
        beats = [t0 + beat * k for k in range(first, int((D - t0) / beat) + 1)]
        ks = [k - first for k in ks]
    else:   # (djay's grid bends: its own lines, a gap between them filled evenly, the ends at the nearest beat's length)
        beat = _median([b - a for a, b in zip(ts, ts[1:])])
        beats = []
        for (a, ka), (b, kb) in zip(zip(ts, ks), zip(ts[1:], ks[1:])):
            beats += [a + (b - a) * j / (kb - ka) for j in range(kb - ka)]
        beats.append(ts[-1])
        head = ts[1] - ts[0] if ks[1] - ks[0] == 1 else beat
        tail = ts[-1] - ts[-2] if ks[-1] - ks[-2] == 1 else beat
        pre = int(ts[0] / head)
        beats = [ts[0] - head * j for j in range(pre, 0, -1)] + beats
        beats += [ts[-1] + tail * j for j in range(1, int((D - ts[-1]) / tail) + 1)]
        ks = [k + pre for k in ks]
    bpb = 4
    phases = [k % bpb for (_, bar), k in zip(pts, ks) if bar]
    if not phases:
        fd, shifts = 0, 0
    else:
        fd = max(range(bpb), key=phases.count)
        runs = [p for i, p in enumerate(phases) if i == 0 or p != phases[i - 1]]
        shifts = len(runs) - 1   # (djay moves beat 1 within the song: a downbeat marker)
    seen = sum(min(s["width"], 1e9) for s in r["shots"]) * zoom
    holes = _holes(r, zoom, D, beat)
    spread = [b - a for a, b in zip(ts, ts[1:]) if b - a < 1.5 * beat]
    return {"how": "seen", "version": VERSION, "beats": [round(b, 5) for b in beats], "firstDownBeatIndex": fd,
            "beatsPerBar": bpb, "bpm": round(r.get("djayBPM") or 60 / beat, 3), "steady": steady,
            "resMs": round(_median(res), 2) if res else None, "worstMs": round(max(res), 1) if steady else None,
            "length": round(D, 3),
            "bpmRange": [round(60 / max(spread), 2), round(60 / min(spread), 2)] if spread else None,
            "bars": [round(t, 4) for t, bar in pts if bar], "barShifts": shifts, "lines": len(pts),
            "coverage": round(min(1.0, seen / D), 2), "holes": holes, "zoom": round(zoom * 1000, 5), "zoomFrom": how_zoom,
            "learned": r.get("learned"), "session": r.get("session")}


def describe(block):
    if not block:
        return ""
    s = (f"seen in djay: straight at {block['bpm']:g} BPM" if block.get("steady") else
         f"seen in djay: {block['lines']} beat lines, the tempo moving" +
         (f" {block['bpmRange'][0]:g}-{block['bpmRange'][1]:g} BPM" if block.get("bpmRange") else ""))
    if block.get("barShifts"):
        s += f"; beat 1 moves {block['barShifts']} time{'s' if block['barShifts'] > 1 else ''}"
    if block.get("holes"):
        s += f"; {sum(b - a for a, b in block['holes']):.0f} s of it unseen: it's learned again next time"
    elif block.get("again"):
        s += "; it's learned again next time"
    return s


def summary(block):
    if not block:
        return None
    return {"how": "seen", "bpm": block.get("bpm"), "worstMs": block.get("worstMs"), "points": block.get("lines"),
            "steady": block.get("steady"), "barShifts": block.get("barShifts"), "about": describe(block),
            "again": again(block)}


def again(block):
    """Whether the next run learns the song again: a part of it unseen (a shot the learner couldn't read), or asked for
    (a song's menu: Learn djay 6 Grid Again)."""
    return bool(block and (block.get("holes") or block.get("again")))


def usable(block):
    return bool(block) and block.get("version") == VERSION and len(block.get("beats") or []) >= 2


# ---- which song djay shows

def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").replace("|", "I")).lower()
    return re.sub(r"[^a-z0-9]", "", s)


def _script(s):
    """Whether s has letters outside the Latin alphabet (Arabic, Cyrillic, CJK…): OCR reads those as Latin garbage, and
    norm() leaves only the Latin part of the name."""
    return any(c.isalpha() and not ("a" <= c <= "z") for c in unicodedata.normalize("NFKD", s or "").lower()
               if not unicodedata.combining(c))


def _ratio(a, b):
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


def identify(title, artist, songs):
    """The song djay shows, from its title and artist as read off the screen (OCR: a word cut short, I read as 1, a
    stylised title not read at all), among songs [{uuid, title, artist}]. Returns its uuid or None."""
    key, art = norm((title or "").rstrip(".…")), norm(artist)
    if len(key) < 2 and not art:
        return None
    by_title = [s for s in songs if norm(s.get("title")) == key] if key else []
    if len(by_title) > 1 and art:
        by_title = [s for s in by_title if norm(s.get("artist")) == art] or by_title
    if by_title:
        return by_title[0]["uuid"]
    if len(key) >= 10:   # (cut short on screen, or a long title's end read wrong)
        pre = [s for s in songs if norm(s.get("title")).startswith(key[:max(10, len(key) - 2)]) or key.startswith(norm(s.get("title"))[:12] or "\0")]
        if len(pre) == 1:
            return pre[0]["uuid"]
    # a name partly in another script ("Ouda = عودة"): its Latin part, read first, then garbage
    part = [s for s in songs if _script(s.get("title")) and len(norm(s.get("title"))) >= 3 and key.startswith(norm(s.get("title")))
            and (not art or not _script(s.get("artist")) and norm(s.get("artist")) == art or art.startswith(norm(s.get("artist")) or "\0"))]
    if len(part) == 1:
        return part[0]["uuid"]
    scored = sorted(((_ratio(key, norm(s.get("title"))) + (0.1 if art and norm(s.get("artist")) == art else 0), s["uuid"])
                     for s in songs), reverse=True)
    if scored and scored[0][0] >= 0.8 and (len(scored) < 2 or scored[0][0] - scored[1][0] >= 0.1):
        return scored[0][1]
    if art:   # (a title OCR can't read: the artist, if only one of the songs is theirs)
        hits = [s for s in songs if norm(s.get("artist")) == art]
        if len(hits) == 1:
            return hits[0]["uuid"]
    return None


# ---- djay 6's sections: the bar under djay's overview waveform, song start to end, one block a section

SECTION_NAMES = ["Intro", "Verse", "Pre-Chorus", "Chorus", "Bridge", "Breakdown", "Break", "Buildup", "Drop", "Groove",
                 "Instrumental", "Outro", "Trim"]   # (as djay 6 names them; Trim: silence djay trims at either end)
# each kind of section has its own colour on djay's dark theme, brighter for the one under the playhead, so a block too
# narrow for its name still has one (measured on 107 captures; Buildup and Groove estimated). "Intro/Outro": one colour
# for both, told apart by where in the song. Matched within 6 of each channel.
SECTION_COLOURS = {(14, 33, 53): "Intro/Outro", (10, 59, 111): "Intro/Outro", (17, 38, 44): "Instrumental",
                   (19, 74, 87): "Instrumental", (45, 25, 32): "Chorus", (93, 39, 54): "Chorus", (14, 37, 32): "Verse",
                   (10, 71, 56): "Verse", (31, 34, 38): "Breakdown", (55, 62, 70): "Breakdown", (36, 30, 43): "Bridge",
                   (69, 52, 86): "Bridge", (43, 29, 15): "Pre-Chorus", (87, 50, 11): "Pre-Chorus", (30, 26, 54): "Drop",
                   (47, 32, 21): "Buildup", (14, 42, 42): "Groove", (32, 34, 35): "Trim", (60, 61, 64): "Trim"}


def colour_name(rgb):
    near = [(max(abs(a - b) for a, b in zip(rgb, c)), n) for c, n in SECTION_COLOURS.items()]
    d, n = min(near)
    return n if d <= 6 else None


def section_name(text):
    """A section's name from its label as read off the screen: cut short when the block is narrow ("Instrumenta",
    "Ins"), its last letter often misread ("Chorr", "Drol", "Buildi"). None: not a section name."""
    t = "".join(c for c in str(text or "").lower() if c.isalpha())
    if len(t) < 2:
        return None
    keys = [(n, n.lower().replace("-", "")) for n in SECTION_NAMES]
    for n, k in keys:   # (whole, or its start)
        if t == k or (len(t) >= 3 and k.startswith(t)):
            return n
    for n, k in keys:   # (its last letter misread)
        if len(t) >= 4 and k.startswith(t[:-1]):
            return n
    return None


def sections(bar, length, beats=None):
    """djay 6's sections from the app's reading of djay's section bar: {span: [x0, x1] (the song's start and end),
    segments: [[x0, x1, [r, g, b]]...], texts: [[x, text]...] (Vision on the bar)}. length: the song's length in djay
    (s). beats: the song's beats, to put each start on its beat (a pixel is 40-140 ms of a song). Returns {how "seen",
    version, length, sections: [{start, end, name (None: not known), read (the name was read, not taken from its
    colour)}], learned}, or None."""
    span, segs = bar.get("span") or [], bar.get("segments") or []
    if len(span) != 2 or span[1] - span[0] < 100 or not segs or not length:
        return None
    x0, x1 = span
    texts = [(float(x), str(t)) for x, t in bar.get("texts") or []]
    rows = []
    for a, b, rgb in segs:
        words = " ".join(t for x, t in texts if a <= x < b)
        rows.append({"a": a, "b": b, "rgb": tuple(int(v) for v in rgb), "name": section_name(words) if words else None})
    seen = {}
    for r in rows:   # (this song's own colours first: djay's theme may differ)
        if r["name"]:
            seen.setdefault(r["rgb"], r["name"])
    starts, names = [], []
    for i, r in enumerate(rows):
        name = r["name"]
        if not name:
            name = seen.get(r["rgb"]) or colour_name(r["rgb"])
            if name in ("Intro", "Outro", "Intro/Outro"):
                name = "Intro" if i < len(rows) / 2 else "Outro"
        t = 0.0 if i == 0 else (r["a"] - x0) / (x1 - x0) * length
        if beats and i:
            j = bisect.bisect_left(beats, t)
            t = min((beats[k] for k in (j - 1, j) if 0 <= k < len(beats)), key=lambda v: abs(v - t))
        starts.append(round(t, 4))
        names.append(name)
    ends = starts[1:] + [round(length, 4)]
    out = [{"start": a, "end": b, "name": n, "read": bool(r["name"])}
           for a, b, n, r in zip(starts, ends, names, rows) if b > a]
    if not out:
        return None
    if all(z["name"] == "Trim" for z in out):   # (one grey block: djay hasn't found sections in it; kept, so it isn't read again)
        out = []
    return {"how": "seen", "version": VERSION, "length": round(length, 4), "sections": out, "learned": stamp()}


def describe_sections(block):
    """In a few words: "djay 6's sections: Intro, Verse, Chorus, Verse, Chorus, Outro"."""
    names = [z["name"] or "?" for z in (block or {}).get("sections", []) if z["name"] != "Trim"]
    if not names:
        return "djay shows no sections for it"
    out, last, n = [], None, 0
    for x in names + [None]:   # (repeats run together: "Chorus x3")
        if x == last:
            n += 1
            continue
        if last:
            out.append(last if n == 1 else f"{last} x{n}")
        last, n = x, 1
    return "djay 6's sections: " + ", ".join(out)


def stamp():
    return datetime.datetime.now().isoformat(timespec="seconds")
