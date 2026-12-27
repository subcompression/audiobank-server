#!/usr/bin/env bash
# Bringt Live auf den neuesten Stand von main: Datenbank sichern, Code holen, neu bauen, neu starten.
# Von Hand auf dem Server ausführen:  ./docker/aktualisieren.sh
set -euo pipefail
cd "$(dirname "$0")/.."

[ "$(git branch --show-current)" = main ] || { echo "Dieser Ordner steht nicht auf main. Abbruch." >&2; exit 1; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "Hier sind Dateien geändert. Abbruch." >&2; git status --short; exit 1; }

alt=$(git rev-parse --short HEAD)
sicherung="vor-$(date +%Y%m%d-%H%M%S)-$alt.db"
if docker compose ps --status running --services | grep -qx backend; then
    echo "Sichere die Datenbank ..."
    docker compose exec -T backend python - "$sicherung" <<'PY'
import sqlite3, sys
from pathlib import Path
ziel = Path("/data/backups")
ziel.mkdir(mode=0o700, exist_ok=True)
quelle, kopie = sqlite3.connect("/data/audiobank.db"), sqlite3.connect(ziel / sys.argv[1])
quelle.backup(kopie)
kopie.close()
for alt in sorted(ziel.glob("vor-*.db"))[:-5]:  # die letzten fünf bleiben
    alt.unlink()
PY
else
    echo "Audiobank läuft gerade nicht, deshalb keine Sicherung." >&2
    sicherung=
fi

git pull --ff-only
docker compose build backend
docker compose up -d --wait

echo "Fertig: $alt -> $(git rev-parse --short HEAD)"
if [ -n "$sicherung" ]; then
    echo "Zurück zum alten Stand: siehe docs/NUC.md, Sicherung: backups/$sicherung"
fi
