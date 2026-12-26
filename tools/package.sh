#!/bin/zsh
# Package Phrase DJ for beta testers: dist/Phrase DJ.app (everything inside: its own Python, ffmpeg, the stem
# models, the server's code) and dist/Phrase-DJ-<version>.dmg. Apple Silicon only.
#
#   tools/package.sh            build, sign (Developer ID if there's one in the keychain, else ad hoc), make the DMG,
#                               notarise and staple (only with a Developer ID and stored notarytool credentials)
#   PHRASEDJ_SIGN_ID="Developer ID Application: …"   pick the certificate
#   PHRASEDJ_NOTARY_PROFILE=phrasedj                  the notarytool keychain profile (default phrasedj)
#   PHRASEDJ_TEST_BUILD=1                             a test build from a clean tree too: no tag, no source zip
#
# The server's code is HEAD's (git archive): commit first. A release is built from a clean tree: it's tagged
# v<VERSION> (raise VERSION for each release) and its source goes beside the DMG, dist/Phrase-DJ-<version>-source.zip
# (Phrase DJ is GPL v3: whoever gets the app may get its source). With uncommitted changes it's a test build: no tag,
# no source zip. The tag stays local until you push it. Downloads (Python, ffmpeg) are pinned, checked against their
# SHA-256 and cached in ~/Library/Caches/PhraseDJ-build. See the packaging plan in NOTES/Phrase-DJ-changes.md.
set -euo pipefail
setopt NULL_GLOB   # (a pattern with no matches: nothing, not an error)
ROOT=${0:A:h:h}
cd "$ROOT"

VERSION=$(cat VERSION)
# the build number (CFBundleVersion), which Sparkle compares: it must only go up. The commit count plus 1000: the
# repo was unified on 2026-11-28 from one with more commits (beta 6 was 331; this repo had 115)
BUILD=$(( $(git rev-list --count HEAD) + 1000 ))
CACHE=~/Library/Caches/PhraseDJ-build
DIST=$ROOT/dist
APP="$DIST/Phrase DJ.app"
RES="$APP/Contents/Resources"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261026/cpython-3.14.10%2B20261026-aarch64-apple-darwin-install_only.tar.gz"
PY_SHA=30a18bcb9ab75e485b4bf4e5d783dde165571e7e42c56dff47a2d2c5345183a4
# the stem models the separation uses (stems/separate.py: VOCAL_MODEL, DRUMS_BASS_MODEL and its .yaml, SCNet's bass:
# stems/scnet), and the lists audio-separator would otherwise download on first use. No Demucs (htdemucs) since
# 2026-11-24: its weights aren't licensed for sale (NOTES/licence-audit-2026-11-23.md)
MODELS=(beat_this-final0.ckpt skey.onnx vocals_mel_band_roformer.ckpt vocals_mel_band_roformer.yaml
        model_bs_roformer_ep_17_sdr_9.6568.ckpt model_bs_roformer_ep_17_sdr_9.6568.yaml
        scnet_checkpoint_musdb18.ckpt scnet_checkpoint_musdb18.yaml
        download_checks.json vr_model_data.json mdx_model_data.json)

step() { print -P "%B==> $1%b"; }
fetch() {   # url sha256 file: downloaded once into the cache, checked every time
  local url=$1 sha=$2 out=$CACHE/$3
  mkdir -p $CACHE
  [[ -f $out ]] || curl -fsSL --retry 3 -o $out.part "$url" && { [[ -f $out ]] || mv $out.part $out; }
  [[ $(shasum -a 256 $out | cut -d' ' -f1) == $sha ]] || { print "Checksum mismatch: $out"; rm -f $out; exit 1; }
}

RELEASE=1
TAGGED=$(git rev-parse -q --verify "refs/tags/v$VERSION^{commit}" || true)
if [[ -n ${PHRASEDJ_TEST_BUILD:-} ]]; then
  RELEASE=0
  print "Note: PHRASEDJ_TEST_BUILD: a test build, no tag, no source zip."
elif [[ -n $(git status --porcelain --untracked-files=no) ]]; then
  RELEASE=0
  print "Note: uncommitted changes aren't packaged (the server's code is HEAD's). A test build: no tag, no source zip."
elif [[ -n $TAGGED && $TAGGED != $(git rev-parse HEAD) ]]; then
  print "v$VERSION is already tagged on another commit ($TAGGED): raise VERSION for a new release."; exit 1
fi

step "App $VERSION ($BUILD)"
app/build.sh --package >/dev/null
rm -rf $DIST; mkdir -p $DIST
ditto app/build/PhraseDJ.app "$APP"
PB=/usr/libexec/PlistBuddy
$PB -c "Set :CFBundleShortVersionString $VERSION" "$APP/Contents/Info.plist"
$PB -c "Add :CFBundleVersion string $BUILD" "$APP/Contents/Info.plist" 2>/dev/null || $PB -c "Set :CFBundleVersion $BUILD" "$APP/Contents/Info.plist"
$PB -c "Add :LSArchitecturePriority array" -c "Add :LSArchitecturePriority:0 string arm64" "$APP/Contents/Info.plist"
# updates (Sparkle, app/Sources/PhraseDJ/Updates.swift): the Sparkle key's public half, read from this Mac's Keychain
# (Sparkle's generate_keys made the key; -p only prints it). With no key the app never checks for updates.
GEN=app/.build/artifacts/sparkle/Sparkle/bin/generate_keys
if SUKEY=$($GEN -p 2>/dev/null) && [[ -n $SUKEY ]]; then
  $PB -c "Add :SUPublicEDKey string $SUKEY" "$APP/Contents/Info.plist"; print "  updates: on (Sparkle key $SUKEY)"
else print "  updates: off, no Sparkle key in the Keychain (make one: $GEN; then back it up: $GEN -x <file>)"; fi

step "Python"
fetch $PY_URL $PY_SHA python.tar.gz
tar -xzf $CACHE/python.tar.gz -C "$RES"   # (→ Resources/python)
PY="$RES/python/bin/python3"
# Same explicit pins as development, without Spotify sync or report tools. Codesigning must not change uv's cache.
if (( $+commands[uv] )); then
  uv pip install --python "$PY" --quiet --link-mode clone --no-deps -r packaging/requirements.txt
else
  arch -arm64 "$PY" -m pip install --quiet --no-cache-dir --no-deps --disable-pip-version-check -r packaging/requirements.txt
fi
# not needed at run time: tests, headers, pip itself, the GUI toolkits
rm -rf "$RES/python/include" "$RES/python/share" "$RES/python/lib/python3.14/"{test,idlelib,tkinter,turtledemo,ensurepip} \
       "$RES/python/lib/python3.14/site-packages/"{pip,pip-*} "$RES/python/lib/python3.14/site-packages/torch/include"
find "$RES/python" -type d \( -name __pycache__ -o -name tests \) -prune -exec rm -rf {} +
rm -f "$RES/python/lib/"libtcl* "$RES/python/lib/"libtk*

step "Server code (HEAD)"
mkdir -p "$RES/server"
git archive HEAD | tar -x -C "$RES/server"
rm -rf "$RES/server/"{app,NOTES,packaging,dist,VERSION} "$RES/server/tools/package.sh"
# Spotify sync stays in the source only (decided 2026-11-27, to look at again before launch): a paid app that downloads
# from YouTube runs into YouTube's terms, German law on tools that get around copy protection, and the shop's payment
# rules. Without spotify_sync.py the server and pages leave it out (phrasedj_server.py: window.FEATURES); no yt-dlp either
# (packaging/requirements.txt)
rm -f "$RES/server/spotify_sync.py"
# compiled once here (the bundle is read-only and signed: nothing is written into it at run time)
arch -arm64 $PY -m compileall -q -j 0 --invalidation-mode unchecked-hash "$RES/python/lib" "$RES/server" >/dev/null || true

step "Analysis models"
tools/skey.sh
mkdir -p "$RES/models"
for m in $MODELS; do cp stems/models/$m "$RES/models/"; done

step "Demo songs"
# the two songs a new copy starts with (demo_songs.py), made by tools/make_demo.py: demo/songs.json and its files
[[ -f demo/songs.json && -d demo/files ]] || { echo "no demo songs: run python3 tools/make_demo.py first" >&2; exit 1; }
mkdir -p "$RES/demo"
cp demo/songs.json "$RES/demo/"
cp -R demo/files "$RES/demo/"

step "ffmpeg"
# our own LGPL build (tools/build_ffmpeg.sh: FFmpeg + LAME, no GPL parts, no video encoders), built once and cached.
# Its source (ffmpeg-lgpl-source.zip) goes next to the DMG, to be offered wherever the DMG is.
FFL=$CACHE/ffmpeg-lgpl
# (built again when the cached one was made for another macOS than build_ffmpeg.sh's MACOS_MIN)
FF_MIN=$(sed -n 's/^MACOS_MIN=\([0-9.]*\).*/\1/p' tools/build_ffmpeg.sh)
FF_HAS=$(otool -l $FFL/ffmpeg 2>/dev/null | awk '/LC_BUILD_VERSION/{f=1} f&&/minos/{print $2; exit}' || true)   # (none cached yet: empty, not an exit)
[[ -x $FFL/ffmpeg && -x $FFL/ffprobe && -f $CACHE/ffmpeg-lgpl-source.zip && $FF_HAS == $FF_MIN ]] || tools/build_ffmpeg.sh
mkdir -p "$RES/bin"
cp $FFL/ffmpeg $FFL/ffprobe $FFL/COPYING.LGPLv2.1 $FFL/COPYING.LAME "$RES/bin/"
cp $FFL/SOURCE.txt "$RES/bin/README.txt"
cp $CACHE/ffmpeg-lgpl-source.zip $DIST/

step "Third-party notices"
# packaging/THIRD-PARTY-NOTICES.txt and the licence texts it names (packaging/licenses). The notices also go in the
# disk image, beside the app.
sed "s/<version>/$VERSION/g" packaging/THIRD-PARTY-NOTICES.txt > "$RES/THIRD-PARTY-NOTICES.txt"
ditto packaging/licenses "$RES/licenses"
cp LICENSE "$RES/LICENSE.txt"   # Phrase DJ's own: GPL v3 or later, and NOTICE (copyright, other licences, the name)
cp NOTICE.md "$RES/NOTICE.txt"

step "Signing"
ID=${PHRASEDJ_SIGN_ID:-$(security find-identity -v -p codesigning 2>/dev/null | sed -n 's/.*"\(Developer ID Application: .*\)"/\1/p' | head -1)}
if [[ -n $ID ]]; then OPTS=(--force --timestamp --options runtime --sign "$ID"); print "  with $ID"
else OPTS=(--force --sign -); print "  ad hoc (no Developer ID in the keychain): fine on this Mac, other Macs will block it"; fi
# every Mach-O inside first (libraries, then executables), the app last
find "$RES" -type f \( -name "*.so" -o -name "*.dylib" \) -print0 | xargs -0 -n 50 -P 8 codesign $OPTS 2>/dev/null ||
  { print "Signing the libraries failed (codesign's errors are hidden here: run it on one for them)"; exit 1; }
find "$RES" -type f -perm +111 ! -name "*.so" ! -name "*.dylib" -print0 | while IFS= read -r -d '' f; do
  file -b "$f" | grep -q "Mach-O" || continue
  case "$f" in */python/bin/python3*) codesign $OPTS --entitlements packaging/python.entitlements "$f" ;; *) codesign $OPTS "$f" ;; esac
done
# Sparkle's framework, inside out (its helpers, then the framework; the Downloader keeps its entitlements)
SPK="$APP/Contents/Frameworks/Sparkle.framework/Versions/B"
for x in "$SPK/XPCServices/Installer.xpc" "$SPK/XPCServices/Downloader.xpc" "$SPK/Autoupdate" "$SPK/Updater.app"; do
  [[ -e $x ]] || continue
  case "$x" in *Downloader.xpc) codesign $OPTS --preserve-metadata=entitlements "$x" ;; *) codesign $OPTS "$x" ;; esac
done
[[ -d $SPK ]] && codesign $OPTS "$APP/Contents/Frameworks/Sparkle.framework"
codesign $OPTS --entitlements packaging/app.entitlements "$APP"
codesign --verify --deep --strict "$APP"; print "  verified"

step "Disk image"
DMG="$DIST/Phrase-DJ-$VERSION.dmg"
STAGE=$(mktemp -d); ditto "$APP" "$STAGE/Phrase DJ.app"; ln -s /Applications "$STAGE/Applications"
cp "$RES/THIRD-PARTY-NOTICES.txt" "$STAGE/"
cp packaging/Licence.txt "$STAGE/"   # the installer licence, in plain words (GPL, the request not to share, the name)
hdiutil create -quiet -volname "Phrase DJ $VERSION" -srcfolder "$STAGE" -format UDZO -fs APFS "$DMG"
rm -rf "$STAGE"
[[ -n $ID ]] && codesign --force --timestamp --sign "$ID" "$DMG"

if [[ -n $ID ]]; then
  step "Notarising"
  PROFILE=${PHRASEDJ_NOTARY_PROFILE:-phrasedj}
  if xcrun notarytool history --keychain-profile $PROFILE >/dev/null 2>&1; then
    xcrun notarytool submit "$DMG" --keychain-profile $PROFILE --wait
    xcrun stapler staple "$DMG"
  else print "  skipped: no notarytool credentials (xcrun notarytool store-credentials $PROFILE)"; fi
fi
if (( RELEASE )); then
  step "Release v$VERSION"
  [[ -n $TAGGED ]] || git tag -a "v$VERSION" -m "Phrase DJ $VERSION"
  git archive --format=zip --prefix="Phrase-DJ-$VERSION-source/" -o "$DIST/Phrase-DJ-$VERSION-source.zip" "v$VERSION"
  print "  tagged v$VERSION (push it with: git push origin v$VERSION); source: $DIST/Phrase-DJ-$VERSION-source.zip"
fi
print "\n$(du -sh "$APP" | cut -f1) app, $(du -sh "$DMG" | cut -f1) disk image: $DMG"
