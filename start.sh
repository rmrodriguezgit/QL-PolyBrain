#!/usr/bin/env bash
# Arranque en un paso: instala Electron la primera vez y abre la app.
# La app crea/actualiza .venv automáticamente (bootstrap.py).
set -euo pipefail
cd "$(dirname "$0")/electron"
[ -d node_modules ] || npm install --no-fund --no-audit
exec npm start
