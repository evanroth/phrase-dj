#!/bin/zsh
# This folder's Phrase DJ, running, in one command: tools/dev.sh [app options, e.g. --no-controllers]
#
# - Sets up what's missing, once: the two venvs (uv, or python3 -m venv), and the stem models (linked from the main
#   checkout's stems/models or a packaged Phrase DJ.app)
# - Starts this folder's server on its own port (the same each time for this folder; PHRASEDJ_PORT to choose), with
#   --reload: it starts again when its Python changes, and the app reloads its page when a page changes
# - Builds the app and opens it on that server. Quit it (⌘Q) and press Enter here: rebuilt (Swift changes) and opened again
# - Ctrl-C: stops it all (the app quits as with ⌘Q, the server after it)
# The server's and the app's logs follow here, as [server] and [app] lines. djay Pro can run beside it: Phrase DJ only
# reads its library (pass --no-controllers if djay has the controller).
set -e
ROOT=${0:A:h:h}
cd "$ROOT"
say() { print -P "%F{cyan}dev:%f $*"; }

tools/setup.sh

# djay's analysis lives in another app's folder: without access to it (System Settings ▸ Privacy & Security ▸ Full Disk
# Access for this terminal), songs say "djay hasn't analysed this song yet"
META=$(phrasing/.venv/bin/python -c 'import config; print(config.SETTINGS["djay"].get("metadata") or config.DJAY_METADATA)' 2>/dev/null || true)
[[ -z $META ]] || ls "$META" >/dev/null 2>&1 || say "%F{yellow}this terminal can't read djay's analysis ($META): give it Full Disk Access%f"

# ---- the server: its own port, starting again on Python changes
PORT=${PHRASEDJ_PORT:-$(( 8800 + $(print -rn -- $ROOT | cksum | cut -d' ' -f1) % 100 ))}
mkdir -p work
LOG=work/dev-server.log
if curl -s -m 1 http://127.0.0.1:$PORT/api/status >/dev/null; then
  say "%F{yellow}a server already answers on $PORT: stop it, or PHRASEDJ_PORT=… for another port%f"; exit 1
fi
phrasing/.venv/bin/python phrasedj_server.py --no-open --port $PORT --reload >$LOG 2>&1 &
SERVER=$!
tail -n 0 -F $LOG 2>/dev/null | sed -l 's/^/[server] /' &
TAILS=($!)
tail -n 0 -F ~/Library/Logs/PhraseDJ.log 2>/dev/null | sed -l 's/^/[app] /' &
TAILS+=($!)
cleanup() { kill $SERVER $TAILS 2>/dev/null || true; wait $SERVER 2>/dev/null || true; say "server stopped"; }
trap cleanup EXIT
trap 'exit 130' INT TERM
for i in {1..180}; do
  if curl -fs -m 1 http://127.0.0.1:$PORT/api/status >/dev/null; then break; fi
  if ! kill -0 $SERVER 2>/dev/null || (( i == 180 )); then
    say "The library server didn't start. See $ROOT/$LOG"
    tail -20 "$LOG" >&2
    exit 1
  fi
  sleep 0.5
done
say "server on http://127.0.0.1:$PORT (log: $ROOT/$LOG)"

# ---- the app: built, opened; again after each quit
while true; do
  say "building the app…"
  if app/build.sh >work/dev-build.log 2>&1; then
    say "opening Phrase DJ ($ROOT)"
    PHRASEDJ_SERVER=http://127.0.0.1:$PORT app/build/PhraseDJ.app/Contents/MacOS/PhraseDJ --dev "$@" >/dev/null 2>&1 || true
    say "the app quit. Enter: build and open it again · Ctrl-C: stop"
  else
    grep -E "error:" work/dev-build.log | head -20
    say "%F{red}the build failed (work/dev-build.log).%f Fix it, then Enter to try again · Ctrl-C: stop"
  fi
  read -r
done
