#!/bin/zsh
# Double-click to start Phrase DJ in your browser. Close this window to stop it.
cd "$(dirname "$0")"
if curl -s -m 1 http://127.0.0.1:8777/api/status >/dev/null; then
  echo "Already running."; open http://127.0.0.1:8777/; exit 0
fi
exec phrasing/.venv/bin/python phrasedj_server.py
