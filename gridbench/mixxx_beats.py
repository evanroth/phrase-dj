"""Mixxx 2.5's beat grid, as a bench method.

Mixxx's default analyser (AnalyzerQueenMaryBeats) runs qm-dsp's complex-spectral-difference onset function and
TempoTrackV2 over the whole track at its own sample rate; gridbench/mixxx_qm/qm_beats.cpp does exactly that, built
from Mixxx's bundled qm-dsp by gridbench/mixxx_qm/build.sh. This module ports what Mixxx then does with those raw
beats (src/track/beatfactory.cpp, beatutils.cpp, beats.cpp):
  constant=True   "Assume constant tempo" on (Mixxx's default): one BPM, rounded to a whole (or simple fractional)
                  BPM when that fits, and one phase, i.e. a BeatGrid;
  constant=False  the "ironed" BeatMap: the raw beats with each constant-tempo region evened out.
Positions are in frames at the file's sample rate, as in Mixxx, and turned into seconds at the end.
"""
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "phrasing"))

import audio  # noqa: E402

BIN = os.path.join(os.path.dirname(HERE), "work", "mixxx-qm", "qm_beats")

# beatutils.cpp
MAX_SECS_PHASE_ERROR = 0.025
MAX_SECS_PHASE_ERROR_SUM = 0.1
MAX_OUTLIERS_COUNT = 1
MIN_REGION_BEAT_COUNT = 16


def sample_rate(path):
    """The file's own rate: Mixxx analyses at the decoder's native sample rate, without resampling."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
                          "-of", "json", path], capture_output=True, check=True, text=True).stdout
    return int(json.loads(out)["streams"][0]["sample_rate"])


def qm_beats(y, sr):
    """AnalyzerQueenMaryBeats: raw beat positions in frames."""
    if not os.path.exists(BIN):
        raise RuntimeError(f"{BIN} missing: run gridbench/mixxx_qm/build.sh")
    out = subprocess.run([BIN, str(sr)], input=y.tobytes(), capture_output=True, check=True).stdout
    return [float(x) for x in out.split()]


def retrieve_const_regions(beats, sr):
    """BeatUtils::retrieveConstRegions: [(firstBeat, beatLength)], ending in a zero-length marker region."""
    if len(beats) < 2:
        return []
    max_err, max_err_sum = MAX_SECS_PHASE_ERROR * sr, MAX_SECS_PHASE_ERROR_SUM * sr
    left, right = 0, len(beats) - 1
    regions = []
    while left < len(beats) - 1:
        mean = (beats[right] - beats[left]) / (right - left)
        outliers, ironed, err_sum = 0, beats[left], 0.0
        i = left + 1
        while i <= right:
            ironed += mean
            err = ironed - beats[i]
            err_sum += err
            if abs(err) > max_err:
                outliers += 1
                if outliers > MAX_OUTLIERS_COUNT or i == left + 1:   # the first beat must not be an outlier
                    break
            if abs(err_sum) > max_err_sum:   # drifting away in one direction
                break
            i += 1
        if i > right:
            border = 0.0   # the first and last beat must not both be corrections in the same direction
            if right > left + 2:
                border = abs((beats[left + 1] - beats[left]) + (beats[right] - beats[right - 1]) - 2 * mean)
            if border < max_err / 2:
                regions.append((beats[left], mean))
                left, right = right, len(beats) - 1
                continue
        right -= 1
    regions.append((beats[-1], 0.0))
    return regions


def _c_round(x):
    return math.floor(x + 0.5) if x >= 0 else math.ceil(x - 0.5)


def round_bpm_within_range(lo, center, hi):
    """BeatUtils::roundBpmWithinRange: a whole BPM if it fits, else 1/2 (slow songs), 2/3 (fast), 1/3, 1/12."""
    def snap(fraction):
        s = _c_round(center * fraction) / fraction
        return s if lo < s < hi else None
    tries = [1.0] + ([2.0] if center < 85.0 else []) + ([2.0 / 3.0] if center > 127.0 else []) + [3.0, 12.0]
    for fraction in tries:
        s = snap(fraction)
        if s is not None:
            return s
    return center


def make_const_bpm(regions, sr):
    """BeatUtils::makeConstBpm: (bpm, firstBeat). Starts from the longest constant region and stretches it over
    earlier and later regions of the same tempo and phase, then rounds the BPM within the error that allows."""
    err = MAX_SECS_PHASE_ERROR * sr
    mid, longest_len, longest_beat = 0, 0.0, 0.0
    for i in range(len(regions) - 1):
        length = regions[i + 1][0] - regions[i][0]
        if length > longest_len:
            longest_len, longest_beat, mid = length, regions[i][1], i
    if longest_len == 0:
        raise ValueError("Mixxx could not infer a tempo")
    n_beats = int(longest_len / longest_beat + 0.5)
    bl_min, bl_max = longest_beat - err / n_beats, longest_beat + err / n_beats
    start = mid

    def stretch(i, first_index):
        """A region i of a similar tempo and phase: the new (length, beatLength, beats) of mid stretched to it."""
        length = regions[i + 1][0] - regions[i][0]
        n = int(length / regions[i][1] + 0.5)
        if n < MIN_REGION_BEAT_COUNT:   # short regions are too unstable
            return None
        this_min, this_max = regions[i][1] - err / n, regions[i][1] + err / n
        if not this_min < longest_beat < this_max:
            return None
        new_len = (regions[mid + 1][0] - regions[i][0]) if first_index is None else (regions[i + 1][0] - regions[first_index][0])
        most = int(_c_round(new_len / max(bl_min, this_min)))
        least = int(_c_round(new_len / min(bl_max, this_max)))
        if least != most:   # ambiguous number of beats
            return None
        new_beat = new_len / least
        return (new_len, new_beat, least) if bl_min < new_beat < bl_max else None

    for i in range(mid):   # a region near the start
        s = stretch(i, None)
        if s:
            longest_len, longest_beat, n_beats = s
            bl_min, bl_max = longest_beat - err / n_beats, longest_beat + err / n_beats
            start = i
            break
    for i in range(len(regions) - 2, mid, -1):   # a region near the end
        s = stretch(i, start)
        if s:
            longest_len, longest_beat, n_beats = s
            break
    bl_min, bl_max = longest_beat - err / n_beats, longest_beat + err / n_beats
    bpm = round_bpm_within_range(60.0 * sr / bl_max, 60.0 * sr / longest_beat, 60.0 * sr / bl_min)
    # "Move the first beat as close to the start of the track as we can": the grid's anchor
    first = math.fmod(regions[start][0], 60.0 * sr / bpm)
    return bpm, first


def adjust_phase(first, bpm, sr, beats):
    """BeatUtils::adjustPhase: shift the grid by the mean offset of the raw beats within 25 ms of it."""
    beat_len = 60.0 * sr / bpm
    start = math.fmod(first, beat_len)
    total, count = 0.0, 0
    for b in beats:
        off = math.fmod(b - start, beat_len)
        if off > beat_len / 2:
            off -= beat_len
        if abs(off) < MAX_SECS_PHASE_ERROR * sr:
            total += off
            count += 1
    return first + (total / count if count else float("nan"))


def ironed_beats(regions):
    """BeatUtils::getBeats: each constant region's beats evenly spaced."""
    out = []
    for (b, length), (nxt, _) in zip(regions, regions[1:]):
        while b < nxt - 100:   # epsilon: no tiny beats from rounding
            out.append(b)
            b += length
    if regions:
        out.append(regions[-1][0])
    return out


def beat_map(positions, sr):
    """Beats::fromBeatPositions: markers [(frame, beatsTillNextMarker)], then the last marker and its BPM.
    Runs of beats whose lengths agree within a frame share a marker; marker positions are floored to frames."""
    markers = []
    marker = prev = positions[0]
    prev_len = positions[1] - prev
    n = 0
    for p in positions[1:]:
        length = p - prev
        if abs(prev_len - length) < 1.0:
            prev, n = p, n + 1
            continue
        markers.append((math.floor(marker), n))
        marker, prev_len, n, prev = prev, length, 1, p
    if markers:
        markers.append((math.floor(marker), n))
        marker = positions[-1]
    return markers, math.floor(marker), 60.0 * sr / prev_len


def grid_beats(markers, last, bpm, sr, end):
    """The beats a Beats object yields in [0, end): between markers evenly, and before the first and after the last
    marker extended at the edge beat length, as Beats::ConstIterator does."""
    pts = [(p, n) for p, n in markers] + [(last, None)]
    lens = [((pts[k + 1][0] - p) / n) for k, (p, n) in enumerate(pts[:-1])] + [60.0 * sr / bpm]
    out = []
    first, first_len = pts[0][0], lens[0]
    k = math.ceil(-first / first_len)   # back to frame 0 at the first section's beat length
    while first + k * first_len < first:
        b = first + k * first_len
        if 0 <= b < end:
            out.append(b)
        k += 1
    for (p, n), length in zip(pts, lens):
        if n is None:   # after the last marker: on to the end of the track
            j = 0
            while p + j * length < end:
                if p + j * length >= 0:
                    out.append(p + j * length)
                j += 1
        else:
            out += [p + j * length for j in range(n) if 0 <= p + j * length < end]
    return out


def dominant_bpm(markers, last, bpm, sr, end):
    """Beats::getBpmInRange(0, end): the BPM (to 0.01) that covers the most of the track."""
    if not markers:
        return bpm
    cover = {}
    if end > last:
        cover[_c_round(bpm * 100)] = end - last
    pts = [p for p, _ in markers] + [last]
    for k, (p, n) in enumerate(markers):
        key = _c_round(100 * 60.0 * sr / ((pts[k + 1] - p) / n))
        span = min(pts[k + 1], end) - max(p, 0) if k else min(pts[k + 1], end) - 0
        cover[key] = cover.get(key, 0) + max(span, 0)
    return max(cover.items(), key=lambda kv: kv[1])[0] / 100


def mixxx_grid(path, constant=True):
    sr = sample_rate(path)
    y = audio.load(path, sr)
    end = len(y)
    raw = qm_beats(y, sr)
    regions = retrieve_const_regions(raw, sr)
    if not regions:
        raise ValueError("Mixxx found fewer than 2 beats")
    if constant:   # BeatFactory::makePreferredBeats, BEAT_GRID_2_VERSION
        bpm, first = make_const_bpm(regions, sr)
        first = adjust_phase(first, bpm, sr, raw)
        if math.isnan(first):
            raise ValueError("Mixxx found no beat near its grid")
        markers, last = [], _c_round(first)   # Beats::fromConstTempo(firstBeat.toNearestFrameBoundary())
        shown = bpm
    else:   # BEAT_MAP_VERSION
        markers, last, bpm = beat_map(ironed_beats(regions), sr)
        shown = dominant_bpm(markers, last, bpm, sr, end)
    beats = grid_beats(markers, last, bpm, sr, end)
    # Mixxx 2.5 detects no downbeats or bars: beat 0 of the grid stands in for the first downbeat.
    return {"beats": [round(b / sr, 4) for b in beats], "firstDownBeatIndex": 0, "beatsPerBar": 4,
            "bpm": round(shown, 4), "rawBeats": len(raw), "regions": len(regions) - 1, "sampleRate": sr}
