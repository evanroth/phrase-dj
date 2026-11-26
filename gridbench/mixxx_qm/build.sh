#!/bin/sh
# Builds work/mixxx-qm/qm_beats from Mixxx 2.5's bundled qm-dsp (work/mixxx-src), with Xcode's clang.
# The Mixxx checkout: git clone --depth 1 --branch 2.5 --filter=blob:none --sparse https://github.com/mixxxdj/mixxx work/mixxx-src
#                     git -C work/mixxx-src sparse-checkout set src/analyzer src/track lib/qm-dsp
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
QM="$ROOT/work/mixxx-src/lib/qm-dsp"
OUT="$ROOT/work/mixxx-qm"
[ -d "$QM" ] || { echo "no Mixxx checkout at $ROOT/work/mixxx-src" >&2; exit 1; }
mkdir -p "$OUT/obj"
# The defines Mixxx's CMakeLists.txt gives its QueenMaryDsp target, and the optimisation flags of its
# release builds (OPTIMIZE=portable/native: -O3 -ffast-math -funroll-loops).
FLAGS="-O3 -ffast-math -funroll-loops -DNDEBUG -Dkiss_fft_scalar=double -DUSE_PTHREADS -I$QM -I$QM/include"
for f in ext/kissfft/kiss_fft.c ext/kissfft/tools/kiss_fftr.c; do
    clang -std=c99 $FLAGS -c "$QM/$f" -o "$OUT/obj/$(basename "$f" .c).o"
done
for f in dsp/onsets/DetectionFunction.cpp dsp/phasevocoder/PhaseVocoder.cpp dsp/transforms/FFT.cpp \
         dsp/tempotracking/TempoTrackV2.cpp maths/MathUtilities.cpp; do
    clang++ -std=c++17 -w $FLAGS -c "$QM/$f" -o "$OUT/obj/$(basename "$f" .cpp).o"
done
clang++ -std=c++17 $FLAGS "$HERE/qm_beats.cpp" "$OUT"/obj/*.o -o "$OUT/qm_beats"
echo "$OUT/qm_beats"
