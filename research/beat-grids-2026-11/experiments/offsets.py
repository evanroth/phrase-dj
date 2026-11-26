"""Does a method put its beats consistently early or late against djay's? The median song's signed offset (ms; + is
after djay's beat), over all songs, counting beats within 35 ms. Beat This!'s ~+8 ms is what Phrase fluid corrects."""
import numpy as np
from common import common, load, offsets

for m in ("phrase", "beatgrid-variable", "mixxx", "mixxx-variable", "essentia-degara"):
    rs = load(m)
    meds = [np.median(o) * 1000 for o in (offsets(u, rs[u]["beats"]) for u in common if u in rs) if len(o) > 50]
    print(f"{m:18} songs {len(meds):4}  median offset {np.median(meds):+.1f} ms  middle half {np.percentile(meds, 25):+.1f} to {np.percentile(meds, 75):+.1f} ms")
