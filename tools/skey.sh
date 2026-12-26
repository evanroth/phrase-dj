#!/bin/zsh
# Run from the project root during development setup and packaging, never on song load.
set -e
model=stems/models/skey.onnx
url=https://huggingface.co/musetric/skey-onnx/resolve/9d90d2a9ff6679df1d64000f4fa750643f247643/skey.onnx
sha=5113c1378c1007c8559fcb767593366ba9794397b060535eb80a113db50530fc
valid() { [[ -f $1 && $(shasum -a 256 "$1" | cut -d' ' -f1) == $sha ]]; }
if valid "$model"; then exit 0; fi
part=$(mktemp "$model.XXXXXX")
trap 'rm -f "$part"' EXIT
curl -fsSL --connect-timeout 10 --max-time 60 -o "$part" "$url"
valid "$part" || { print -u2 'S-KEY checksum mismatch'; exit 1; }
mv -f "$part" "$model"
