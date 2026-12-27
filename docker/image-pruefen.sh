#!/usr/bin/env bash
# Startet ein gebautes Image ohne Lyrion und prüft: Server, Oberfläche, Umwandeln mit ffmpeg, Lizenzlisten.
#   ./docker/image-pruefen.sh <Image> [Plattform, z. B. linux/arm64]
set -euo pipefail

image=${1:?Aufruf: $0 <Image> [Plattform]}
plattform=(${2:+--platform "$2"})
name=audiobank-pruefung-$$
trap 'docker rm -fv "$name" >/dev/null 2>&1 || true' EXIT

docker run -d --name "$name" ${plattform[@]+"${plattform[@]}"} -v /data \
    -e DATABASE_URL=sqlite+aiosqlite:////data/audiobank.db -e DATA_DIR=/data \
    -e BACKGROUND_ENABLED=false -e LMS_EVENTS_ENABLED=false "$image" >/dev/null

for _ in $(seq 60); do
    zustand=$(docker inspect -f '{{.State.Health.Status}}' "$name")
    [ "$zustand" = healthy ] && break
    sleep 3
done
[ "$zustand" = healthy ] || { docker logs "$name"; echo "Der Server startet nicht ($zustand)." >&2; exit 1; }

docker exec -i "$name" python - <<'PY'
import subprocess
import urllib.request
from pathlib import Path

from app.api.offline import transcode

with urllib.request.urlopen("http://127.0.0.1:8000/") as antwort:
    assert b'<div id="root"' in antwort.read(), "Die Oberfläche fehlt"

quelle, ziel = Path("/data/test.flac"), Path("/data/test.opus")
subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=2", str(quelle)], check=True)
transcode("ffmpeg", quelle, ziel)
codec = subprocess.run(["ffprobe", "-loglevel", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(ziel)],
                       check=True, capture_output=True, text=True).stdout.strip()
assert codec == "opus", codec

doku = Path("/usr/share/doc/audiobank")
assert "\nffmpeg " in (doku / "debian-pakete.txt").read_text(), "ffmpeg fehlt in der Paketliste"
assert "fastapi " in (doku / "python-pakete.txt").read_text(), "FastAPI fehlt in der Paketliste"
assert (doku / "LICENSE").is_file() and "react" in Path("/app/static/lizenzen.txt").read_text()
PY
echo "In Ordnung: $image ${2:-}"
