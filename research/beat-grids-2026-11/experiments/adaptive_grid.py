"""The adaptive grid from Mixxx's wiki (Beat-and-Bar-Edit-Workflow, "New architecture"), applied to Phrase fluid's beats:
constant regions (Mixxx's own region finder: beats within 25 ms of a steady tempo, gridbench/mixxx_beats.py) or each bar
at one tempo between its downbeats. Scored on the test half. The constant bars are what estimate_worker.fluid ships."""
from common import G, P, SHIFT, shifted, table, test, truth  # (first: it puts the repo on the path)

import estimate_worker as ew  # noqa: E402
import grid_report as gr  # noqa: E402
import mixxx_beats as mb  # noqa: E402

SR = 44100   # (Mixxx's region finder works in frames)


def regions(r):
    out = mb.ironed_beats(mb.retrieve_const_regions([x * SR for x in r["beats"]], SR))
    return {**r, "beats": [x / SR for x in out]} if len(out) >= 8 else r


fluid = {u: shifted(P[u], SHIFT, 9) for u in test}
bars = {u: ew.fluid(P[u]) for u in test}   # (the shipped grid: shift, smoothing, then constant bars)
agree = {u: ew.agreement(fluid[u]["beats"], G[u]["beats"]) for u in test}
hybrid = lambda f: lambda u: G[u] if agree[u] >= ew.AGREE_SHARE else f(u)
dj = [u for u in test if gr.genre_of(truth[u]) in ("Hip hop", "Dance / electronic", "Drum & bass / jungle")]
live = [u for u in test if gr.genre_of(truth[u]) in ("Rock & live", "Soul, funk, jazz, disco")]
moving = [u for u in test if gr.drift(truth[u]["beats"]) > 1.03]
table({"Phrase fluid": lambda u: fluid[u], "Hybrid (fluid)": hybrid(lambda u: fluid[u]),
       "adaptive: constant regions (Mixxx, 25 ms)": lambda u: regions(fluid[u]),
       "adaptive: constant bars (shipped)": lambda u: bars[u], "Hybrid (constant bars, shipped)": hybrid(lambda u: bars[u]),
       "Hybrid (constant regions)": hybrid(lambda u: regions(fluid[u]))},
      {"all": test, "hip hop, dance, D&B": dj, "rock, soul": live, "tempo moves >3%": moving})
