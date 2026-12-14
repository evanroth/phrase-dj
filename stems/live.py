#!/usr/bin/env python3
"""Real-time stems: separates the songs on the decks a little ahead of where they play.

The app starts this (DeckEngine/LiveStems.swift) and keeps it running. It decides what to separate next and sends one
job at a time; this separates it and answers. Both talk in JSON lines (stdin: jobs; stdout: answers; stderr: the log).

Audio goes through shared memory, not the pipe: per song, one POSIX shared-memory segment the app made, holding five
stereo float32 tracks of `frames` each, interleaved L R (as the app plays them): mix, drums, bass, other, vocals. The
app decodes the mix into it; this reads the mix and writes the four stems. OTHER is always the mix less the other
three, so the stems add up to the mix exactly and the app can switch between stems and mix without a seam.

Three engines (the app's Settings ▸ Stems picks one):
- stemgen: StemgenRT (https://github.com/sweetspotsoundsystem/stemgen-rt, v0.8.0 independent models), three small
  causal ONNX models on the CPU, ~5x real time on an M3 Max with one thread each. Its weights are CC BY-NC-SA 4.0
  (non-commercial), trained on MUSDB18-HQ and MoisesDB: stems/models/stemgenrt/ holds them, never the packaged app.
  It keeps state song to song: a job that carries on from the last one continues it; one elsewhere (a jump) starts
  afresh 1 s before (its quality settles within ~0.5-1 s: stems/LIVE.md).
- roformer: BS-RoFormer, the same 4-stem model as offline separation (separate.py: DRUMS_BASS_MODEL) on the GPU,
  ~5x real time on an M3 Max in 9 s pieces with 1 s of context each side; far cleaner, but a few seconds before the
  first stems of a song (or after a jump to somewhere not yet separated), and slower Macs may not keep up (an M2 Pro
  with 16 GPU cores: ~2x, and less beside the page's drawing: it fell behind, 2026-11-27).
- scnet: SCNet small (stems/scnet: MIT; the weights Best's bass uses, 42 MB), run the same way. On that M2 Pro, in
  4 s pieces with 1 s of context each side: 13-18x real time on the GPU (1.8-2.3x on the CPU), against BS-RoFormer's
  2.2x; a few dB less clean (against two songs' Best stems: vocals 13-15 dB to its 18-19, drums 15-19 to 20-22, bass
  14 to 16; BS-RoFormer's drums and bass are Best's own model, so those flatter it).

Jobs: {"op": "open", "id", "shm", "frames"}, {"op": "sep", "id", "start", "end", "engine", "fadeIn", "fadeOut"},
{"op": "close", "id"}, {"op": "load", "engine"}. Answers: {"op": "hello"}, {"op": "opened", "id"}, {"op": "loaded",
"engine", "seconds"}, {"op": "done", "id", "start", "end", "engine", "seconds"}, {"op": "error", "id"?, "message"}.
fadeIn / fadeOut: the stems just before `start` (after `end`) are already there, from another job: the new ones are
cross-faded into them over FADE frames, so no step where two jobs meet.
"""
import json
from multiprocessing.shared_memory import SharedMemory
import os
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor

import numpy as np

# Disable Microsoft diagnostics before ONNX Runtime loads.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # project root (config.py)

SR = 44100
FADE = 512                     # frames a job's stems are cross-faded into a neighbour's over
STEMS = ("drums", "bass", "other", "vocals")   # the shared memory's order after the mix (the app's stemNames)

# StemgenRT's three models, as released (stemgen-rt main, model/parallel; sha256 from its manifest.json)
STEMGEN_FILES = {
    "drums": "f2a3fc5dd90f45690536370f02d9b9377e6625ab08cb32b3e921371ad134d874",
    "bass": "1187b414f22344028035caba0a763d2211d13fe8bfce366c5f6b7ee4af77df40",
    "vocals": "f29a3d8fa596ce4672dd4dc77ccf224f2538389940264aad46ab8168311c2148",
}
HOP = 128
WARM = 44100                   # frames run before a cold start (a jump), discarded
TAIL = 4096                    # frames of a job's output kept for the next (> 2 FADE + HOP: what it reaches back for)
# for the checks: PHRASEDJ_LIVE_SLOW=2.5 makes every model run take that many times as long (a sleep after it), as on a
# slower Mac (the app and livecheck pass their environment on)
SLOW = max(1.0, float(os.environ.get("PHRASEDJ_LIVE_SLOW") or 1))


def models_dir():
    bundle = os.environ.get("PHRASEDJ_BUNDLE")
    return os.path.join(bundle, "models") if bundle else os.path.join(HERE, "models")


def drag(t0):
    if SLOW > 1:
        time.sleep((time.time() - t0) * (SLOW - 1))


def log(msg):   # (into the server's log, as its lines are: time-stamped)
    t = time.time()
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))}.{int(t % 1 * 1000):03d} live stems: {msg}", file=sys.stderr, flush=True)


def send(**kw):
    try:
        sys.stdout.write(json.dumps(kw) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:   # (the app has gone: so does this)
        os._exit(0)


class Song:
    """One song's shared memory: tracks[k] is a (frames, 2) float32 view (0 the mix, then STEMS)."""

    def __init__(self, shm, frames):
        # Swift owns the segment and unlinks it. SharedMemory adds the POSIX slash itself.
        self.map = SharedMemory(name=shm.removeprefix("/"), track=False)
        self.frames = frames
        self.tracks = np.ndarray((5, frames, 2), np.float32, buffer=self.map.buf)
        self.stemgen = None    # StemgenRT's state for this song (its models carry on job to job)

    def mix(self, a, b):
        """The mix from a to b, zeros outside the song: (2, b - a), channels first (as the models take it)."""
        x = np.zeros((2, b - a), np.float32)
        s, e = max(0, a), min(self.frames, b)
        if e > s:
            x[:, s - a:e - a] = self.tracks[0, s:e].T
        return x

    def write(self, est, a, b, fade_in, fade_out):
        """est: {drums, bass, vocals: (2, n)} covering [a - FADE, b + FADE) (outside the song: ignored). Writes [a, b)
        and the fades, then OTHER as the mix less the three."""
        n = self.frames
        lo, hi = (a - FADE if fade_in else a), (b + FADE if fade_out else b)
        lo, hi = max(0, lo), min(n, hi)
        # Only the seams overlap previously separated audio. Don't read or blend the whole job.
        if lo < a:
            left = np.linspace(0, 1, a - lo + 2, dtype=np.float32)[1:-1, None]
        if hi > b:
            right = np.linspace(1, 0, hi - b + 2, dtype=np.float32)[1:-1, None]
        t = self.tracks
        end = FADE + b - a
        for k, name in ((1, "drums"), (2, "bass"), (4, "vocals")):
            new = est[name].T
            t[k, a:b] = new[FADE:end]
            if lo < a:
                old = t[k, lo:a]
                old += (new[FADE - (a - lo):FADE] - old) * left
            if hi > b:
                old = t[k, b:hi]
                old += (new[end:end + hi - b] - old) * right
        other = t[0, lo:hi] - t[1, lo:hi]
        other -= t[2, lo:hi]
        other -= t[4, lo:hi]
        t[3, lo:hi] = other

    def close(self):
        del self.tracks
        self.map.close()


class StemgenRT:
    name = "stemgen"

    def __init__(self):
        import hashlib
        import onnxruntime as ort
        d = os.path.join(models_dir(), "stemgenrt")
        self.sessions = {}
        for k, sha in STEMGEN_FILES.items():
            path = os.path.join(d, f"{k}.onnx")
            if not os.path.isfile(path):
                raise FileNotFoundError(f"StemgenRT's {k}.onnx isn't in {d} (stems/LIVE.md says where it comes from)")
            with open(path, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() != sha:
                    raise ValueError(f"{path} isn't StemgenRT 0.8.0's {k} model (its checksum differs)")
            o = ort.SessionOptions()
            o.intra_op_num_threads = 1; o.inter_op_num_threads = 1
            o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            o.add_session_config_entry("session.intra_op.allow_spinning", "0")
            self.sessions[k] = ort.InferenceSession(path, o, providers=["CPUExecutionProvider"])
        self.pool = ThreadPoolExecutor(3)   # the three models at once (onnxruntime lets go of the GIL)
        # how fast it runs on this Mac: a second of noise through the three, timed (the app plans its jobs by it)
        x, st, t0 = np.zeros((2, SR // HOP * HOP), np.float32), self.fresh(), time.time()
        for f in [self.pool.submit(self._branch, k, st[k], x) for k in self.sessions]:
            f.result()
        drag(t0)
        self.per_second, self.device = (time.time() - t0) / (x.shape[1] / SR), "cpu"

    def fresh(self):
        out = {}
        for k, s in self.sessions.items():
            ins = s.get_inputs()
            out[k] = {i.name: np.zeros(i.shape, np.float32) for i in ins[1:]}
        return out

    def _branch(self, k, state, x):
        """Runs model k over x (2, hops * HOP) from its state (updated). Its output lags its input by one hop, so
        out[:, i] is the stem at frame (x's start - HOP + i): the first hop is the input before x (pre-roll after a reset)."""
        s = self.sessions[k]
        ins = s.get_inputs()
        audio, names = ins[0].name, [i.name for i in ins[1:]]
        feed = dict(state)
        out = np.empty_like(x)
        for h in range(x.shape[1] // HOP):
            feed[audio] = x[None, :, h * HOP:(h + 1) * HOP]
            r = s.run(None, feed)
            out[:, h * HOP:(h + 1) * HOP] = np.asarray(r[0])[0, 0]
            for nm, v in zip(names, r[1:]):
                feed[nm] = v
        state.clear(); state.update({nm: feed[nm] for nm in names})
        return out

    def separate(self, song, a, b, fade_in, fade_out):
        """Stems for [a - FADE, b + FADE). The models carry on from the last job when it ended close enough before (fed
        the mix in between); else they start afresh WARM before. `tail`: the last job's final output, for the frames
        before this one's first."""
        lo, hi = a - FADE, b + FADE
        st = song.stemgen
        if st and st["tail0"] <= lo and lo - st["fed"] <= WARM:
            start, first = st["fed"], st["fed"] - HOP        # (its first output hop: the last job's last input)
        else:
            st = song.stemgen = {"state": self.fresh()}
            start = max(0, (lo - WARM) // HOP * HOP)            # (hop-aligned with every other start: frame 0 is)
            first = start + HOP                                 # (before: pre-roll, not a stem)
        end = max(start + 2 * HOP, -(-(hi + HOP) // HOP) * HOP)
        x = song.mix(start, end)
        futs = {k: self.pool.submit(self._branch, k, st["state"][k], x) for k in self.sessions}
        res, tails = {}, {}
        for k, f in futs.items():
            o = f.result()[:, first - (start - HOP):]          # frames [first, end - HOP)
            if "tail" in st:
                base, o = st["tail0"], np.concatenate([st["tail"][k], o], axis=1)
            else:
                base = first
            y = np.zeros((2, hi - lo), np.float32)
            p, q = max(lo, base), min(hi, base + o.shape[1])
            y[:, p - lo:q - lo] = o[:, p - base:q - base]
            res[k] = y
            # A view would keep the entire job alive between requests for every deck.
            tails[k] = o[:, -TAIL:].copy()
        n = min(TAIL, end - HOP - base)
        st.update(fed=end, tail0=end - HOP - n, tail={k: t[:, -n:] for k, t in tails.items()})
        return res


class RoFormer:
    name = "roformer"
    CTX = SR                     # context each side of a piece

    def __init__(self):
        # (before torch: an MPS allocation over the cap raises an error rather than taking the Mac's memory; separate.py)
        os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.5")
        os.environ.setdefault("PYTORCH_MPS_LOW_WATERMARK_RATIO", "0.4")
        import torch
        torch.set_num_threads(2)   # (its CPU side: two threads, not every core; the decks' audio comes first)
        import yaml
        from audio_separator.separator.roformer.roformer_loader import RoformerLoader
        import separate
        name = os.path.splitext(separate.DRUMS_BASS_MODEL)[0]
        d = models_dir()
        with open(os.path.join(d, name + ".yaml")) as f:
            cfg = yaml.load(f, Loader=yaml.FullLoader)
        # audio-separator probes the FFT shape with random noise. Actual audio uses its own window.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", r"A window was not provided\. A rectangular window", UserWarning,
                                    r"torch\.functional$")
            r = RoformerLoader().load_model(model_path=os.path.join(d, name + ".ckpt"), config=cfg, device="cpu")
        if not r.success or r.model is None:
            raise RuntimeError(getattr(r, "error_message", "BS-RoFormer didn't load"))
        self.torch = torch
        self.device = "mps" if torch.backends.mps.is_available() else "cpu"
        self.model = r.model.to(self.device).eval()
        self.order = cfg["training"]["instruments"]          # drums, bass, other, vocals
        self.hop = cfg["model"]["stft_hop_length"]
        # small runs now, while it loads. The GPU's first run is ~0.7 s slower (the first song's stems came that late);
        # the next two are timed, and the quicker kept (the Mac is busy at launch): how fast this Mac runs it, which the
        # app plans its jobs by and tells you (Settings)
        n = 3 * SR + (-3 * SR) % self.hop + self.hop
        x = torch.from_numpy(np.random.default_rng(0).normal(0, .01, (1, 2, n)).astype(np.float32)).to(self.device)
        took = []
        with torch.inference_mode():
            self.model(x).cpu()
            for _ in range(2):
                t0 = time.time()
                self.model(x).cpu()
                drag(t0)
                took.append(time.time() - t0)
        self.per_second = min(took) / (n / SR)

    label = "BS-RoFormer"

    def separate(self, song, a, b, fade_in, fade_out):
        torch = self.torch
        lo, hi = a - FADE, b + FADE
        s, e = max(0, lo - self.CTX), min(song.frames, hi + self.CTX)
        # Pad to whole STFT hops plus one spare, without copying the context twice.
        size = e - s
        x = np.empty((2, size + (-size) % self.hop + self.hop), np.float32)
        x[:, :size] = song.tracks[0, s:e].T
        x[:, size:] = 0
        try:
            with torch.inference_mode():
                y = self.model(torch.from_numpy(x[None]).to(self.device))[0].float().cpu().numpy()
        except RuntimeError as err:   # (out of GPU memory under the cap: the CPU from now on, slower)
            if self.device == "cpu" or "out of memory" not in str(err).lower():
                raise
            log(f"not enough GPU memory ({err}); {self.label} on the CPU from now on")
            self.device = "cpu"; self.model = self.model.to("cpu")
            return self.separate(song, a, b, fade_in, fade_out)
        res = {}
        for k in ("drums", "bass", "vocals"):
            z = np.zeros((2, hi - lo), np.float32)
            p, q = max(lo, s), min(hi, e)
            z[:, p - lo:q - lo] = y[self.order.index(k), :, p - s:q - s]
            res[k] = z
        return res


class SCNetSmall(RoFormer):
    """SCNet small: BS-RoFormer's way of running (pieces with 1 s of context either side, the GPU, the CPU if it runs
    out of memory there), its own model."""
    name = "scnet"
    label = "SCNet small"

    def __init__(self):
        os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.5")
        os.environ.setdefault("PYTORCH_MPS_LOW_WATERMARK_RATIO", "0.4")
        import torch
        torch.set_num_threads(2)   # (its CPU side: two threads; the decks' audio comes first)
        import scnet
        self.torch = torch
        self.device = "mps" if torch.backends.mps.is_available() else "cpu"
        self.model, cfg = scnet.load(models_dir(), self.device)
        self.order = cfg["model"]["sources"]                  # drums, bass, other, vocals
        self.hop = cfg["model"]["hop_size"]
        # one run now (the GPU's first is slower), then two timed, the quicker kept: how fast this Mac runs it (as
        # BS-RoFormer's: the app plans its jobs by it and Settings says it)
        n = 4 * SR + (-4 * SR) % self.hop + self.hop
        x = torch.from_numpy(np.random.default_rng(0).normal(0, .01, (1, 2, n)).astype(np.float32)).to(self.device)
        took = []
        with torch.inference_mode():
            self.model(x).cpu()
            for _ in range(2):
                t0 = time.time()
                self.model(x).cpu()
                drag(t0)
                took.append(time.time() - t0)
        self.per_second = min(took) / (n / SR)
        self.last = n

    def separate(self, song, a, b, fade_in, fade_out):
        # (its GPU memory grows with a job's length: a job of another length first frees what the last one's cached, or
        # the cache's leftovers of each size pile up to the cap, ~5.9 GB, and it falls back to the CPU)
        n = b - a
        if n != self.last and self.device == "mps":
            self.torch.mps.empty_cache()
        self.last = n
        return super().separate(song, a, b, fade_in, fade_out)


ENGINES = {"stemgen": StemgenRT, "roformer": RoFormer, "scnet": SCNetSmall}
# the GPU engines: one loaded at a time (BS-RoFormer holds ~4 GB of the GPU's memory, which can't be swapped out)
GPU_ENGINES = ("roformer", "scnet")


def main():
    songs, engines = {}, {}

    def load(name):
        """The engine, made the first time (its error kept, if it can't be). Another GPU engine no open song uses goes
        first (Settings changed: only songs loaded from then on use the new one)."""
        if name not in engines:
            if name in GPU_ENGINES:
                used = {getattr(s, "engine", None) for s in songs.values()}
                for k in [k for k in engines if k in GPU_ENGINES and k != name and k not in used]:
                    del engines[k]
                    try:
                        import torch
                        if torch.backends.mps.is_available():
                            torch.mps.empty_cache()
                    except Exception:
                        pass
                    log(f"{k} unloaded (its memory freed for {name})")
            t0 = time.time()
            try:
                engines[name] = ENGINES[name]()
                e = engines[name]
                log(f"{name} loaded in {time.time() - t0:.2f} s: {e.per_second:.3f} s a second of music on the {e.device}")
            except Exception as e:
                engines[name] = e
                log(f"{name} didn't load: {type(e).__name__}: {e}")
        return engines[name]

    def engine(name):
        e = load(name)
        if isinstance(e, Exception):
            raise RuntimeError(f"{name} isn't available: {e}")
        return e

    send(op="hello", pid=os.getpid())
    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        op, sid = m.get("op"), m.get("id")
        try:
            if op == "open":
                songs[sid] = Song(m["shm"], int(m["frames"]))
                send(op="opened", id=sid)
            elif op == "close":
                s = songs.pop(sid, None)
                if s:
                    s.close()
            elif op == "load":   # (answers either way: loaded, or why not)
                t0 = time.time()
                e = load(m["engine"])
                ok = not isinstance(e, Exception)
                send(op="loaded", engine=m["engine"], ok=ok, seconds=round(time.time() - t0, 2),
                     **({"perSecond": round(e.per_second, 4), "device": "gpu" if e.device == "mps" else "cpu"} if ok
                        else {"message": f"{type(e).__name__}: {e}"}))
            elif op == "sep":
                s = songs[sid]
                a, b, name = int(m["start"]), int(m["end"]), m["engine"]
                e = engine(name)
                s.engine = name
                t0 = time.time()
                est = e.separate(s, a, b, bool(m.get("fadeIn")), bool(m.get("fadeOut")))
                s.write(est, a, b, bool(m.get("fadeIn")), bool(m.get("fadeOut")))
                drag(t0)
                send(op="done", id=sid, start=a, end=b, engine=name, seconds=round(time.time() - t0, 4))
        except Exception as e:   # (a job that fails says so; the app shows it and stops asking for that song)
            log(f"{op} {sid}: {type(e).__name__}: {e}")
            send(op="error", id=sid, job=op, message=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
