#!/usr/bin/env bash
# Commit + push automáticos. Si hay cambios: sube la versión de parche (VERSION,
# pyproject.toml, electron/package.json), hace commit y push a origin.
#   scripts/autocommit.sh ["mensaje"]   ·   BUMP=minor|major|none para otro salto
set -euo pipefail
cd "$(dirname "$0")/.."
[ -n "$(git status --porcelain)" ] || { echo "sin cambios"; exit 0; }
old=$(cat VERSION); IFS=. read -r MA MI PA <<<"$old"
case "${BUMP:-patch}" in
  major) new="$((MA+1)).0.0" ;; minor) new="$MA.$((MI+1)).0" ;; none) new="$old" ;; *) new="$MA.$MI.$((PA+1))" ;;
esac
if [ "$new" != "$old" ]; then
  echo "$new" > VERSION
  sed -i '' "s/^version = \"$old\"/version = \"$new\"/" pyproject.toml
  sed -i '' "s/\"version\": \"$old\"/\"version\": \"$new\"/" electron/package.json
fi
# la versión va escrita en el HTML: se ve aunque el backend o el IPC no hayan arrancado
sed -i '' "s|<small id=\"ver\">[^<]*</small>|<small id=\"ver\">v$new</small>|; s|<title>[^<]*</title>|<title>PolyBrain // Trading System · v$new</title>|" electron/renderer/index.html
git add -A
git commit -q -m "${1:-chore: auto-commit v$new}" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git tag -f "v$new" >/dev/null
git push -q --follow-tags origin HEAD 2>&1 || echo "push falló (¿sin red/remoto?)"
echo "v$new"
