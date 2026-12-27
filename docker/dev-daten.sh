#!/usr/bin/env bash
# Kopiert die Live-Datenbank in die Entwicklungsversion (deren Datenbank wird ersetzt). Live wird nur gelesen.
#   ./docker/dev-daten.sh /pfad/zum/live-ordner
set -euo pipefail
cd "$(dirname "$0")/.."

live=${1:?Aufruf: $0 /pfad/zum/live-ordner}
dev=(docker compose -f docker-compose.dev.yml --env-file .env.dev)
ziel=data/dev/backend
[ -d "$ziel" ] || { echo "Erst ./docker/einrichten.sh dev ausführen." >&2; exit 1; }

(cd "$live" && docker compose exec -T backend python -c '
import os, sqlite3, sys, tempfile
with tempfile.TemporaryDirectory(dir="/data") as d:
    kopie = sqlite3.connect(os.path.join(d, "k.db"))
    sqlite3.connect("/data/audiobank.db").backup(kopie)
    kopie.close()
    with open(os.path.join(d, "k.db"), "rb") as f:
        while block := f.read(1 << 20):
            sys.stdout.buffer.write(block)
') > "$ziel/neu.db"

"${dev[@]}" stop backend
rm -f "$ziel"/audiobank.db "$ziel"/audiobank.db-wal "$ziel"/audiobank.db-shm
mv "$ziel/neu.db" "$ziel/audiobank.db"
"${dev[@]}" up -d backend
echo "Die Entwicklungsversion hat jetzt den Stand der Live-Datenbank."
