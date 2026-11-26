"""Phrase fluid and the hybrid: the shift (measured on the train half), how much to smooth, and when the hybrid should
keep beatgrid's grid. Scored on the test half."""
from common import G, P, SHIFT, e, moves, shifted, table, test, train, truth  # (first: it puts the repo on the path)

import estimate_worker as ew  # noqa: E402
import numpy as np  # noqa: E402

print(f"Beat This!'s shift, the median song on the train half ({len(train)} songs): {SHIFT * 1000:+.1f} ms\n")
variants = {"Phrase today": lambda u: P[u], "beatgrid variable, folded": lambda u: G[u]}
for w in (0, 5, 9, 13, 17):
    variants[f"Phrase shifted, smoothed over {w} beats"] = (lambda w: lambda u: shifted(P[u], SHIFT, w))(w)
table(variants)

print("\nThe hybrid: beatgrid's grid when this share of beats agree within this tolerance, else Phrase fluid (smoothed over 9)")
fluid = {u: shifted(P[u], SHIFT, 9) for u in set(test) | set(train)}
steady = [u for u in test if u not in moves]
print("tolerance | share | beatgrid kept (test) | train ±15 | test all ±15 | test steady ±15 | test tempo moves ±15")
for tol in (.02, .025, .03, .04, .05):
    agree = {u: ew.agreement(fluid[u]["beats"], G[u]["beats"], tol) for u in fluid}
    for share in (.8, .85, .9, .95):
        def med(us):
            return np.median([e.score(truth[u], G[u] if agree[u] >= share else fluid[u])["beat15"] for u in us])
        print(f"{tol * 1000:.0f} ms | {share:.0%} | {sum(agree[u] >= share for u in test) / len(test):.0%} | {med(train):.1%} | "
              f"{med(test):.1%} | {med(steady):.1%} | {med(sorted(moves)):.1%}")
