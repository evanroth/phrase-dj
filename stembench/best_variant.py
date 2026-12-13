#!/usr/bin/env python3
"""stems/separate.py as it was, or with fewer vocal passes, for the bench (run_bench.py variants). Same arguments as
separate.py, with --quality:
  old    Best before 2026-11-26: three vocal passes, BS-RoFormer's bass alone
  one    one vocal pass (the first Mel-Band RoFormer run only), bass as Best
  three  three vocal passes, bass as Best
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "stems"), ROOT]
import separate  # noqa: E402

separate.QUALITIES.update(old=["pass", "pass"], one=[], three=["pass", "pass"])
if "old" in sys.argv:
    separate.main(bass_fn=lambda bass, inst: bass)
else:
    separate.main()
