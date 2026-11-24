"""Lossless reader/writer for djay Pro's TSAF records (MediaLibrary.db blobs).

tsaf.py decodes records into plain Python values for reading, and loses detail on the way (number
tag widths, string back-references, alignment padding). This module keeps every token so a record
can be written back byte for byte, with one part swapped out: patch_cue_points() replaces only the
cuePoints array of an ADCMediaItemUserData record and re-emits everything else as it was.

Encoding rules (as in tsaf.py): a 20-byte header (b"TSAF", u16, u16, u32, u32, u32 = string count);
tagged values; objects store VALUE then KEY; the first use of a string is written inline (0x08) and
later uses refer back to its index (0x05 varint); numbers are aligned to their size from blob start.
roundtrip_ok() checks a blob survives parse -> emit unchanged; nothing is written unless it does.
"""
import struct

NUM = {0x0F: ("B", 1), 0x02: ("b", 1), 0x10: ("H", 2), 0x11: ("I", 4), 0x12: ("Q", 8),
       0x13: ("f", 4), 0x14: ("d", 8), 0x30: ("d", 8)}
ARRAYS = (0x0A, 0x0B, 0x0C, 0x1A)
BARE = (0x0D, 0x0E, 0x2D, 0x2E, 0x00)


class Str:
    __slots__ = ("s",)
    def __init__(self, s): self.s = s


class Node:
    """tag + payload: number value, Str, list of child Nodes, raw bytes, or None."""
    __slots__ = ("tag", "val")
    def __init__(self, tag, val=None): self.tag, self.val = tag, val


class Reader:
    def __init__(self, b):
        assert b[:4] == b"TSAF", "not a TSAF blob"
        self.b, self.p, self.strings = b, 20, []

    def align(self, n): self.p = (self.p + n - 1) // n * n

    def u32(self):
        self.align(4); v = struct.unpack_from("<I", self.b, self.p)[0]; self.p += 4; return v

    def node(self):
        t = self.b[self.p]; self.p += 1
        if t in BARE: return Node(t)
        if t == 0x08:
            end = self.b.index(b"\0", self.p)
            s = self.b[self.p:end].decode("utf-8", "surrogateescape"); self.p = end + 1
            self.strings.append(s); return Node(0x08, Str(s))
        if t == 0x05:
            shift = v = 0
            while True:
                c = self.b[self.p]; self.p += 1; v |= (c & 0x7F) << shift
                if not c & 0x80: break
                shift += 7
            return Node(0x08, Str(self.strings[v]))  # a back-reference is just a repeated string
        if t in NUM:
            fmt, n = NUM[t]; self.align(n)
            v = struct.unpack_from("<" + fmt, self.b, self.p)[0]; self.p += n; return Node(t, v)
        if t == 0x21: return Node(t, [self.node(), self.node()])
        if t == 0x18:
            n = self.u32(); return Node(t, [self.node() for _ in range(2 * n)])
        if t in ARRAYS:
            n = self.u32(); return Node(t, [self.node() for _ in range(n)])
        if t == 0x15:
            n = self.u32(); d = self.b[self.p:self.p + n]; self.p += n; self.align(4); return Node(t, d)
        if t == 0x2B:
            kids = [self.node()]
            while True:
                v = self.node(); kids.append(v)
                if v.tag == 0x00: return Node(t, kids)
                kids.append(self.node())
        raise ValueError(f"unknown tag 0x{t:02x} at offset {self.p - 1}")


class Writer:
    def __init__(self):
        self.out, self.index = bytearray(20), {}

    def pad(self, n):
        while len(self.out) % n: self.out.append(0)

    def node(self, x):
        t, o = x.tag, self.out
        if t in BARE: o.append(t); return
        if t == 0x08:
            s = x.val.s
            if s in self.index:
                o.append(0x05); v = self.index[s]
                while True:
                    c = v & 0x7F; v >>= 7
                    o.append(c | (0x80 if v else 0))
                    if not v: break
            else:
                self.index[s] = len(self.index)
                o.append(0x08); o += s.encode("utf-8", "surrogateescape") + b"\0"
            return
        o.append(t)
        if t in NUM:
            fmt, n = NUM[t]; self.pad(n); o += struct.pack("<" + fmt, x.val); return
        if t == 0x21:
            for k in x.val: self.node(k)
            return
        if t == 0x18 or t in ARRAYS:
            self.pad(4); o += struct.pack("<I", len(x.val) // (2 if t == 0x18 else 1))
            for k in x.val: self.node(k)
            return
        if t == 0x15:
            self.pad(4); o += struct.pack("<I", len(x.val)); o += x.val; self.pad(4); return
        if t == 0x2B:
            for k in x.val: self.node(k)
            return
        raise ValueError(f"can't write tag 0x{t:02x}")

    def finish(self, header):
        self.out[0:20] = header[:16] + struct.pack("<I", len(self.index))
        return bytes(self.out)


def parse(blob):
    r = Reader(blob)
    root = r.node()
    return blob[:20], root, r.p


def emit(header, root):
    w = Writer(); w.node(root)
    return w.finish(header)


def roundtrip_ok(blob):
    try:
        header, root, end = parse(blob)
        return emit(header, root) == blob
    except Exception:
        return False


# ---- cue points ----

def _fields(obj):
    """(key, value node) pairs of an object node."""
    k = obj.val[1:-1]
    return [(k[i + 1].val.s, k[i]) for i in range(0, len(k), 2)]


def _int_node(n):
    """Small integers the way djay writes them: 1 and 0 as bare tags, others as one byte."""
    return Node(0x2D) if n == 1 else Node(0x2E) if n == 0 else Node(0x0F, n)


def _int_val(x):
    return 1 if x.tag == 0x2D else 0 if x.tag == 0x2E else x.val if x.tag in NUM else None


def _cue_node(template, number, time, name, own=True):
    """A cue object shaped like `template` (an existing ADCCuePoint node): same class and field order,
    with number / time / comment set and endTime -1 (a plain cue, not a loop). own=False (the template is
    another slot's cue) drops its colour, so a new cue gets djay's default colour for its slot."""
    kids = [template.val[0]]
    fields = _fields(template)
    keys = [k for k, _ in fields]
    for k, v in fields:
        if k in ("color", "colorIndex") and not own: continue
        if k == "time": v = Node(v.tag if v.tag in (0x13, 0x14) else 0x13, float(time))
        elif k == "endTime": v = Node(v.tag if v.tag in (0x13, 0x14) else 0x13, -1.0)
        elif k == "number": v = _int_node(int(number))
        elif k == "comment":
            if not name: continue
            v = Node(0x08, Str(name))
        kids += [v, Node(0x08, Str(k))]
    if name and "comment" not in keys:  # template had no label: add it before number, as djay does
        at = next((i for i in range(1, len(kids), 2) if kids[i + 1].val.s == "number"), len(kids))
        kids[at:at] = [Node(0x08, Str(name)), Node(0x08, Str("comment"))]
    kids.append(Node(0x00))
    return Node(0x2B, kids)


def read_cues(blob):
    """[(number, time, name, node)] from a user-data record, in record order."""
    _, root, _ = parse(blob)
    arr = dict(_fields(root)).get("cuePoints")
    out = []
    for c in (arr.val if arr else []):
        f = dict(_fields(c))
        out.append((_int_val(f["number"]) if "number" in f else None, f["time"].val if "time" in f else -1.0,
                    f["comment"].val.s if "comment" in f and f["comment"].tag == 0x08 else "", c))
    return out


def ref_count(root):
    """The header's u32 at offset 8: how many reference-type values the record holds (objects, arrays,
    dictionaries, dates, data, URLs). True for every user-data record in the library; checked per record."""
    n, stack = 0, [root]
    while stack:
        x = stack.pop()
        if x.tag in (0x2B, 0x18, 0x30, 0x15, 0x21) or x.tag in ARRAYS: n += 1
        if isinstance(x.val, list): stack += x.val
    return n


def patch_cue_points(blob, cues, template=None):
    """New record bytes with hot cues 1-8 set to `cues` ([{hotcue, time, name}]); everything else in the
    record is re-emitted as it was. A cue that's unchanged (same number, time and label) keeps its original
    bytes, so its colour, loop end and anything else djay stores survive; slots outside 1-8 are left alone;
    the list keeps djay's order. Cleared cues are written the way djay writes them: kept, with time -1."""
    header, root, end = parse(blob)
    if end != len(blob):
        raise ValueError("record has trailing bytes; not touching it")
    if struct.unpack_from("<I", header, 8)[0] != ref_count(root):
        raise ValueError("record header doesn't match the known layout; not touching it")
    arr = dict(_fields(root)).get("cuePoints")
    if arr is None or arr.tag not in ARRAYS:
        raise ValueError("this track has no hot cue list in djay yet (set one hot cue in djay first)")
    info = lambda c: dict(_fields(c))
    num = lambda c: _int_val(info(c)["number"]) if "number" in info(c) else None
    template = template or next((c for c in arr.val if num(c) is not None), None)
    if template is None:
        raise ValueError("no existing cue to copy the format from")
    want = {int(c["hotcue"]): c for c in cues if 1 <= int(c["hotcue"]) <= 8}
    seen, kids = set(), []
    for c in arr.val:
        n = num(c)
        if n is None or not 1 <= n <= 8 or n in seen:
            kids.append(c); continue
        seen.add(n)
        f, w = info(c), want.get(n)
        label = f["comment"].val.s if "comment" in f and f["comment"].tag == 0x08 else ""
        if w is not None:
            same = "time" in f and abs(f["time"].val - float(w["time"])) < 0.0005 and label == (w.get("name") or "")
            kids.append(c if same else _cue_node(c, n, float(w["time"]), w.get("name") or ""))
        elif "time" in f and f["time"].val >= 0:
            kids.append(_cue_node(c, n, -1.0, ""))  # deleted
        else:
            kids.append(c)                           # already an empty slot
    for n in sorted(set(want) - seen):               # new slots, after the existing ones in number order
        kids.append(_cue_node(template, n, float(want[n]["time"]), want[n].get("name") or "", own=False))
    arr.val = kids
    out = emit(header, root)
    return out[:8] + struct.pack("<I", ref_count(root)) + out[12:]
