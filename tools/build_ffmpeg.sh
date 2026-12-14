#!/bin/zsh
# Build the ffmpeg and ffprobe that Phrase DJ ships: FFmpeg 9.0.2 under the LGPL (v2.1 or later), Apple Silicon,
# static, with LAME for MP3. No GPL parts (no --enable-gpl), nothing "nonfree", and no video encoders except
# JPEG and PNG (the album art thumbnails), so no H.264/HEVC encoders either.
#
#   tools/build_ffmpeg.sh       → ~/Library/Caches/PhraseDJ-build/ffmpeg-lgpl/{ffmpeg,ffprobe,SOURCE.txt}
#                                 and ffmpeg-lgpl-source.zip (what the LGPL asks us to offer: both source tarballs,
#                                 this script, the configure line). tools/package.sh runs this when they're missing.
#
# What Phrase DJ asks of ffmpeg (keep this list in step with the code):
#   - decode any audio file (all of FFmpeg's own decoders and demuxers are in)
#   - aac and aac_at (AudioToolbox) into .m4a: phrasedj_server.py playable copies, stems/stemfile.py
#   - libmp3lame 320k with ID3v2.3: Export.swift (AUTO-MODE export), SessionRecorder.swift (RECORD)
#   - pcm (f32le, s32le, wav): analysis, separation, DJSON hashing
#   - album art: the embedded picture (mjpeg/png/bmp…) → scale,crop → a JPEG
#   - Twitch: flv in → -c copy → flv over rtmp:// (plain; RTMPSRelay.swift adds the TLS)
#   - ffprobe: codec names, packets, streams
set -euo pipefail
ROOT=${0:A:h:h}
CACHE=~/Library/Caches/PhraseDJ-build
OUT=$CACHE/ffmpeg-lgpl
FF_VER=9.0.2
FF_URL=https://ffmpeg.org/releases/ffmpeg-$FF_VER.tar.xz
FF_SRC_SHA=8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e
LAME_VER=3.100
LAME_URL=https://downloads.sourceforge.net/project/lame/lame/$LAME_VER/lame-$LAME_VER.tar.gz
LAME_SHA=ddfe36cab873794038ae2c1210557ad34857a4b6bdc515785d1da9e175b1da1e
MACOS_MIN=14.0   # as the app (app/Package.swift, LSMinimumSystemVersion in app/build.sh)

fetch() {   # url sha256 file: downloaded once into the cache, checked every time
  local url=$1 sha=$2 out=$CACHE/$3
  mkdir -p $CACHE
  [[ -f $out ]] || { curl -fsSL --retry 5 --retry-all-errors -o $out.part "$url" && mv $out.part $out; }
  [[ $(shasum -a 256 $out | cut -d' ' -f1) == $sha ]] || { print "Checksum mismatch: $out"; rm -f $out; exit 1; }
}
fetch $FF_URL $FF_SRC_SHA ffmpeg-$FF_VER.tar.xz
fetch $LAME_URL $LAME_SHA lame-$LAME_VER.tar.gz

B=$(mktemp -d /tmp/phrasedj-ffmpeg.XXXXXX)
trap 'rm -rf $B' EXIT
J=$(sysctl -n hw.ncpu)
export MACOSX_DEPLOYMENT_TARGET=$MACOS_MIN
FLAGS="-arch arm64 -mmacosx-version-min=$MACOS_MIN -O2"

print "==> LAME $LAME_VER"
tar -xzf $CACHE/lame-$LAME_VER.tar.gz -C $B
cd $B/lame-$LAME_VER
# (3.100's export list names a symbol that no longer exists; clang's linker refuses it)
sed -i '' '/lame_init_old/d' include/libmp3lame.sym
CC=clang CFLAGS=$FLAGS LDFLAGS="-arch arm64" ./configure --quiet --host=aarch64-apple-darwin --prefix=$B/deps \
  --enable-static --disable-shared --disable-frontend --disable-decoder --disable-dependency-tracking >/dev/null
make -s -j$J >/dev/null 2>&1 || make   # (on an error: again, with the output)
make -s install >/dev/null

print "==> FFmpeg $FF_VER"
tar -xJf $CACHE/ffmpeg-$FF_VER.tar.xz -C $B
cd $B/ffmpeg-$FF_VER
CONF=(
  --prefix=$B/ff --cc=clang --arch=arm64 --target-os=darwin
  --enable-static --disable-shared --pkg-config-flags=--static
  --disable-autodetect          # nothing picked up from Homebrew or elsewhere by accident
  --enable-audiotoolbox --enable-zlib --enable-libmp3lame
  --disable-ffplay --disable-doc --disable-debug
  --disable-encoders
  --enable-encoder=aac,aac_at,libmp3lame,flac,alac,pcm_f32le,pcm_s16le,pcm_s24le,pcm_s32le,mjpeg,png,wrapped_avframe
  --extra-cflags="$FLAGS -I$B/deps/include" --extra-ldflags="-arch arm64 -mmacosx-version-min=$MACOS_MIN -L$B/deps/lib"
)
./configure $CONF >/dev/null || { tail -30 ffbuild/config.log; exit 1; }
make -j$J >/dev/null 2>&1 || make   # (on an error: again, with the output)
make -s install >/dev/null

rm -rf $OUT; mkdir -p $OUT
cp $B/ff/bin/ffmpeg $B/ff/bin/ffprobe $OUT/
strip $OUT/ffmpeg $OUT/ffprobe
cp COPYING.LGPLv2.1 $OUT/
cp $B/lame-$LAME_VER/COPYING $OUT/COPYING.LAME
CONFLINE=$($OUT/ffmpeg -hide_banner -buildconf | sed -n 's/^ *--/--/p' | sed "s#$B#<build>#g" | tr '\n' ' ')
LIC=$($OUT/ffmpeg -hide_banner -L | tr '\n' ' ')
[[ $LIC == *"GNU Lesser General Public License"*"version 2.1"* ]] || { print "Not an LGPL build: $LIC"; exit 1; }
cat > $OUT/SOURCE.txt <<EOF
ffmpeg and ffprobe $FF_VER, built for Phrase DJ on $(date +%Y-%m-%d) by tools/build_ffmpeg.sh. Phrase DJ runs them
as separate programs.

FFmpeg is licensed under the GNU Lesser General Public License version 2.1 or later (COPYING.LGPLv2.1). This build
links LAME $LAME_VER (LGPL, COPYING.LAME) and uses macOS's AudioToolbox and zlib. It contains no GPL or nonfree parts.

Source code: ffmpeg-lgpl-source.zip, offered next to the Phrase DJ download. It holds the unmodified source tarballs
($FF_URL, SHA-256 $FF_SRC_SHA;
$LAME_URL, SHA-256 $LAME_SHA), the build script and this file. The only change to
the sources: the build script deletes the line "lame_init_old" from LAME's include/libmp3lame.sym.

Configuration:
$CONFLINE
EOF
rm -f $CACHE/ffmpeg-lgpl-source.zip
S=$B/ffmpeg-lgpl-source; mkdir -p $S
cp $CACHE/ffmpeg-$FF_VER.tar.xz $CACHE/lame-$LAME_VER.tar.gz $ROOT/tools/build_ffmpeg.sh $OUT/SOURCE.txt $OUT/COPYING.LGPLv2.1 $S/
(cd $B && ditto -c -k --norsrc --noextattr --keepParent ffmpeg-lgpl-source $CACHE/ffmpeg-lgpl-source.zip)
print "==> $OUT"
ls -la $OUT
