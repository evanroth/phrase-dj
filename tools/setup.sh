#!/bin/zsh
# Prepare this checkout without starting the server or opening a window.
set -e
cd "${0:A:h:h}"
say() { print -P "%F{cyan}setup:%f $*"; }

install_requirements() {
  if (( $+commands[uv] )); then
    uv pip install --python "$1" --no-deps -q -r "$2"
  else
    arch -arm64 "$1" -m pip install --no-deps -q -r "$2"
  fi
}

prepare() {
  local dir=$1 py=$1/.venv/bin/python stamp=$1/.venv/.phrasedj-requirements
  local files=($dir/requirements*.txt)
  if [[ $dir == stems ]]; then files+=(phrasing/requirements.txt); fi
  local digest=$(shasum -a 256 $files)
  if [[ -x $py && -f $stamp && $(<$stamp) == "$digest" ]]; then return; fi
  say "Preparing $dir/.venv…"
  if [[ ! -x $py ]]; then
    if (( $+commands[uv] )); then
      uv venv -q --python 3.14 $dir/.venv
    else
      arch -arm64 python3.14 -m venv $dir/.venv
    fi
  fi
  "$py" -c 'import platform, sys
if sys.version_info[:2] != (3, 14) or platform.machine() != "arm64":
    sys.exit(f"{sys.prefix} needs native Python 3.14. Move that environment aside and rebuild.")'
  install_requirements "$py" "$dir/requirements.txt"
  if [[ $dir == stems ]] && ! install_requirements "$py" stems/requirements-beatgrid.txt; then
    say "Optional beatgrid unavailable. Using Beat This! alone."
    return 0
  fi
  # Only record a successful install. An interrupted setup must retry next time.
  print -r -- "$digest" > "$stamp"
}
prepare phrasing
phrasing/.venv/bin/python -c 'import phrasedj_server'
prepare stems

# the stem models (gitignored): linked from the main checkout, or a packaged app, where this folder has none
MAIN=$(git worktree list --porcelain | sed -n '1s/^worktree //p')
mkdir -p stems/models
for src in "$MAIN/stems/models" "$MAIN"/dist/*.app/Contents/Resources/models(N) "/Applications/Phrase DJ.app/Contents/Resources/models"; do
  [[ -d $src && ${src:A} != ${PWD}/stems/models ]] || continue
  for f in $src/*(N); do [[ -e stems/models/${f:t} ]] || { ln -sfh $f stems/models/${f:t}; say "linked stems/models/${f:t}"; }; done   # (-f: over a link whose target has gone)
done

tools/skey.sh || say "%F{yellow}couldn't download S-KEY. Using the built-in key profiles.%f"

# SCNet's bass model (Best, since 2026-11-26: stems/scnet), downloaded if no copy above had it (via .part: never half a file)
m=stems/models/scnet_checkpoint_musdb18
if [[ ! -e $m.ckpt || ! -e $m.yaml ]]; then
  r=https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v.1.0.6
  { curl -fsSL -o $m.ckpt.part $r/scnet_checkpoint_musdb18.ckpt && curl -fsSL -o $m.yaml.part $r/config_musdb18_scnet.yaml &&
    mv -f $m.ckpt.part $m.ckpt && mv -f $m.yaml.part $m.yaml && say "downloaded SCNet's bass model"; } ||
    say "%F{yellow}couldn't download SCNet's bass model (Best stems need it)%f"
fi

