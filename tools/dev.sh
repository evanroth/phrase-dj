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

# ---- set up, once
venv() {   # venv <dir> <requirements>
  [[ -x $1/.venv/bin/python ]] && return
  say "making $1/.venv (once)…"
  if (( $+commands[uv] )); then
    uv venv -q --python 3.14 $1/.venv
    VIRTUAL_ENV=$ROOT/$1/.venv uv pip install -q -r $2
  else
    arch -arm64 python3 -m venv $1/.venv
    arch -arm64 $1/.venv/bin/python -m pip install -q -r $2
  fi
  # what the requirements file says to install by hand (its "#   arch -arm64 stems/.venv/bin/python -m pip install …"
  # lines). One that fails (beatgrid needs a Rust toolchain) is reported, not fatal: the app manages without it
  sed -n 's/^#   arch -arm64 [a-z]*\/.venv\/bin\/python -m pip install //p' $2 | while read -r line; do
    if (( $+commands[uv] )); then eval "VIRTUAL_ENV=$ROOT/$1/.venv uv pip install -q $line"
    else eval "arch -arm64 $1/.venv/bin/python -m pip install -q $line"; fi || say "couldn't install, skipped: $line (see $2)"
  done
}
venv phrasing phrasing/requirements.txt
venv stems stems/requirements.txt

# the stem models (gitignored): linked from the main checkout, or a packaged app, where this folder has none
MAIN=$(git worktree list --porcelain | sed -n '1s/^worktree //p')
mkdir -p stems/models
for src in "$MAIN/stems/models" "$MAIN"/dist/*.app/Contents/Resources/models(N) "/Applications/Phrase DJ.app/Contents/Resources/models"; do
  [[ -d $src && ${src:A} != ${ROOT}/stems/models ]] || continue
  for f in $src/*(N); do [[ -e stems/models/${f:t} ]] || { ln -sfh $f stems/models/${f:t}; say "linked stems/models/${f:t}"; }; done   # (-f: over a link whose target has gone)
done

# SCNet's bass model (Best, since 2026-11-26: stems/scnet), downloaded if no copy above had it (via .part: never half a file)
m=stems/models/scnet_checkpoint_musdb18
if [[ ! -e $m.ckpt || ! -e $m.yaml ]]; then
  r=https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v.1.0.6
  { curl -fsSL -o $m.ckpt.part $r/scnet_checkpoint_musdb18.ckpt && curl -fsSL -o $m.yaml.part $r/config_musdb18_scnet.yaml &&
    mv -f $m.ckpt.part $m.ckpt && mv -f $m.yaml.part $m.yaml && say "downloaded SCNet's bass model"; } ||
    say "%F{yellow}couldn't download SCNet's bass model (Best stems need it)%f"
fi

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
phrasing/.venv/bin/python djay_server.py --no-open --port $PORT --reload >$LOG 2>&1 &
SERVER=$!
tail -n 0 -F $LOG 2>/dev/null | sed -l 's/^/[server] /' &
TAILS=($!)
tail -n 0 -F ~/Library/Logs/DJDeck.log 2>/dev/null | sed -l 's/^/[app] /' &
TAILS+=($!)
cleanup() { kill $SERVER $TAILS 2>/dev/null; wait $SERVER 2>/dev/null; say "server stopped"; }
trap cleanup EXIT
trap 'exit 130' INT TERM
for i in {1..60}; do curl -s -m 1 http://127.0.0.1:$PORT/api/status >/dev/null && break; sleep 0.5; done
say "server on http://127.0.0.1:$PORT (log: $ROOT/$LOG)"

# ---- the app: built, opened; again after each quit
while true; do
  say "building the app…"
  if app/build.sh >work/dev-build.log 2>&1; then
    say "opening Phrase DJ ($ROOT)"
    PHRASEDJ_SERVER=http://127.0.0.1:$PORT app/build/PhraseDJ.app/Contents/MacOS/DJDeck --dev "$@" >/dev/null 2>&1 || true
    say "the app quit. Enter: build and open it again · Ctrl-C: stop"
  else
    grep -E "error:" work/dev-build.log | head -20
    say "%F{red}the build failed (work/dev-build.log).%f Fix it, then Enter to try again · Ctrl-C: stop"
  fi
  read -r
done
