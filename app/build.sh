#!/bin/zsh
# Build Phrase DJ as a native arm64 app (this Terminal runs under Rosetta, so force arm64),
# wrap it in an .app bundle and sign it ad hoc for running on this Mac.
set -e
cd "$(dirname "$0")"
# The standalone package installs its own Python and models.
if [[ $1 != --package ]]; then ../tools/setup.sh; fi
arch -arm64 /usr/bin/swift build -c release --arch arm64
BIN=$(arch -arm64 /usr/bin/swift build -c release --arch arm64 --show-bin-path)   # (where depends on the Swift version)
NAME=PhraseDJ   # Keep the existing bundle ID so permissions carry over.
APP=build/$NAME.app
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN/$NAME" "$APP/Contents/MacOS/$NAME"
cp AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"   # (the icon: tools/make_icon.swift draws it)
mkdir -p "$APP/Contents/Frameworks"
ditto "$BIN/Sparkle.framework" "$APP/Contents/Frameworks/Sparkle.framework"   # (updates: Updates.swift; ditto keeps its links)
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Phrase DJ</string>
  <key>CFBundleDisplayName</key><string>Phrase DJ</string>
  <key>CFBundleIdentifier</key><string>local.djaypro.djdeck</string>
  <key>CFBundleExecutable</key><string>$NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>NSHumanReadableCopyright</key><string>© 2026 Evan Roth. Free software under the GNU GPL v3 or later.</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>SUFeedURL</key><string>https://phrasedj.evan-roth.com/updates/appcast.xml</string>
  <key>NSMicrophoneUsageDescription</key><string>Recording a DJ session from the Rane ONE MKII reads its master mix from its audio inputs.</string>
  <key>NSCameraUsageDescription</key><string>VIDEO mode's camera layer shows you on the video output (and in a Twitch broadcast).</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/><key>NSAllowsArbitraryLoadsInWebContent</key><true/></dict>
</dict></plist>
PLIST
# the version (VERSION; tools/package.sh sets it too, with the build number), and the commit it was built from,
# "-dirty" with uncommitted changes (the log's first line on each launch says both)
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $(cat ../VERSION 2>/dev/null || echo 0.1)" "$APP/Contents/Info.plist"
if COMMIT=$(git rev-parse --short HEAD 2>/dev/null); then
  git diff --quiet HEAD 2>/dev/null || COMMIT="$COMMIT-dirty"
  /usr/libexec/PlistBuddy -c "Add :PhraseDJCommit string $COMMIT" "$APP/Contents/Info.plist"
fi
# Signed with this Mac's Apple Development certificate when there is one: the app then has a team, which macOS needs
# to remember "Allow" for reading another app's data (djay's analysis files; it asked again on every read when signed
# ad hoc), and it keeps every permission across rebuilds (the requirement: this bundle id, signed by this team).
# PHRASEDJ_SIGN picks another identity; with none, ad hoc as before (the requirement by bundle id, which keeps Screen
# Recording and Keychain access across rebuilds, but not the other-app's-data answer).
ID="${PHRASEDJ_SIGN:-$(security find-identity -v -p codesigning 2>/dev/null | awk -F'"' '/Apple Development/ {print $2; exit}')}"
if [[ -n "$ID" ]] && codesign --force --sign "$ID" "$APP" 2>/dev/null; then
  echo "Signed with $ID"
else
  codesign --force --sign - -r='designated => identifier "local.djaypro.djdeck"' "$APP" >/dev/null
  echo "Signed ad hoc (no Apple Development certificate found)"
fi
echo "Built $PWD/$APP"
