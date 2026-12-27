#!/usr/bin/env bash
# Legt Einstellungsdatei und Datenordner an. Vorhandenes bleibt unverändert.
#   ./docker/einrichten.sh        für Live (.env)
#   ./docker/einrichten.sh dev    für die Entwicklungsversion (.env.dev)
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$(id -u)" = 0 ]; then
    echo "Bitte als normaler Benutzer ausführen, nicht mit sudo." >&2
    exit 1
fi

case "${1:-live}" in
    live) env_file=.env; ordner=(data/backend data/lms data/playlists) ;;
    dev)  env_file=.env.dev; ordner=(data/dev/backend data/dev/lms data/dev/playlists) ;;
    *)    echo "Aufruf: $0 [dev]" >&2; exit 1 ;;
esac

mkdir -p "${ordner[@]}"
if [ -e "$env_file" ]; then
    echo "$env_file gibt es schon, sie bleibt unverändert."
else
    sed -e "s/^PUID=.*/PUID=$(id -u)/" -e "s/^PGID=.*/PGID=$(id -g)/" "$env_file.example" > "$env_file"
    chmod 600 "$env_file"
    echo "$env_file angelegt. Bitte MUSIC_DIR und CONTACT eintragen."
fi
