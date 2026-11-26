"""The odds behind Grids to check (djay_server.grid_check_of): how often an estimate's downbeats match djay's, by whose
grid the hybrid kept and by phaseShare (how much Beat This!'s own downbeats agree with each other). All songs."""
import common  # noqa: F401 (first: it puts the repo on the path)

import grid_report as gr  # noqa: E402
import numpy as np  # noqa: E402

truth, res = gr.load_results(["final0"])
songs, scores = gr.score_all(truth, res)
songs = [u for u in songs if gr.genre_of(truth[u]) != "A cappella / spoken" and "error" not in res["phrase"][u]]
print("whose grid | phaseShare | songs | downbeats right (hybrid) | (Phrase today)")
for picked in ("beatgrid", "fluid", None):
    for lo, hi in ((0, .5), (.5, .7), (.7, 1.01)):
        us = [u for u in songs if (picked is None or res["hybrid"][u].get("picked") == picked) and lo <= (res["phrase"][u].get("phaseShare") or 0) < hi]
        if us:
            right = lambda m: np.mean([bool(scores[m][u].get("phaseOK")) for u in us])
            print(f"{picked or 'any'} | {lo}-{min(hi, 1)} | {len(us)} | {right('hybrid'):.0%} | {right('phrase'):.0%}")
