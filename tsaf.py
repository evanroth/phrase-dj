"""Decoder for djay Pro's TSAF binary serialization (MediaLibrary.db blobs).

Format (reverse-engineered):
  header: b'TSAF' u16 u16 u32 u32 u32(string-table count)
  then a stream of tagged values. Objects store fields as VALUE then KEY.
  Every new string (tag 0x08) is appended to a table; tag 0x05 <idx> refers back.
  Numeric payloads are aligned to their own size, relative to blob start.
"""
import struct
import zlib


class TSAF:
    def __init__(self, buf):
        assert buf[:4] == b"TSAF", "not a TSAF blob"
        self.b = buf
        self.p = 20
        self.strings = []

    def align(self, n):
        self.p = (self.p + n - 1) // n * n

    def num(self, fmt, size):
        self.align(size)
        v = struct.unpack_from("<" + fmt, self.b, self.p)[0]
        self.p += size
        return v

    def cstr(self):
        end = self.b.index(b"\0", self.p)
        s = self.b[self.p:end].decode("utf-8", "replace")
        self.p = end + 1
        self.strings.append(s)
        return s

    def varint(self):
        # string refs: 1 byte observed; treat high bit as continuation to be safe
        shift = v = 0
        while True:
            c = self.b[self.p]; self.p += 1
            v |= (c & 0x7F) << shift
            if not c & 0x80:
                return v
            shift += 7

    def value(self):
        t = self.b[self.p]; self.p += 1
        if t == 0x00: return _END
        if t == 0x08: return self.cstr()
        if t == 0x05: return self.strings[self.varint()]
        if t == 0x0F: return self.num("B", 1)
        if t == 0x02: return self.num("b", 1)
        if t == 0x21:                            # NSURL: string + nil base
            u = self.value(); self.value()
            return u
        if t == 0x10: return self.num("H", 2)
        if t == 0x11: return self.num("I", 4)
        if t == 0x12: return self.num("Q", 8)
        if t == 0x13: return self.num("f", 4)
        if t == 0x14: return self.num("d", 8)
        if t == 0x30: return self.num("d", 8)   # NSDate (seconds since 2001-01-01)
        if t == 0x0D: return True
        if t == 0x0E: return False
        if t == 0x18:                            # dictionary: count, then value/key pairs
            n = self.num("I", 4)
            out = {}
            for _ in range(n):
                v = self.value(); out[self.value()] = v
            return out
        if t == 0x2D: return 1
        if t == 0x2E: return 0
        if t in (0x0A, 0x0B, 0x0C, 0x1A):        # array / set variants
            n = self.num("I", 4)
            return [self.value() for _ in range(n)]
        if t == 0x15:                            # data blob
            n = self.num("I", 4)
            d = self.b[self.p:self.p + n]; self.p += n
            self.align(4)
            if d[:2] == b"\x78\x9c":
                try: d = zlib.decompress(d)
                except zlib.error: pass
            return {"__bytes__": len(d), "data": d}
        if t == 0x2B:                            # object
            cls = self.value()
            obj = {"__class__": cls}
            while True:
                v = self.value()
                if v is _END:
                    return obj
                k = self.value()
                while k in obj: k = f"{k}#2"
                obj[k] = v
        raise ValueError(f"unknown tag 0x{t:02x} at offset {self.p - 1}")

    def parse(self):
        return self.value()


_END = object()


def decode(blob):
    return TSAF(blob).parse()
