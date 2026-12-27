"""Packt die Daten einer vorhandenen Installation (z. B. vom Windows-PC) für den Umzug auf den Server.

    python docker/umzug_paket.py <Datenordner> <Datenbank im Datenordner> <Zielordner>
    .venv\\Scripts\\python.exe docker\\umzug_paket.py data live2.db data\\umzug

Der Zielordner entspricht danach data/backend auf dem Server. Die Quelle wird nur gelesen, audiobank darf
dabei laufen; für den endgültigen Umzug vorher beenden, damit nichts mehr dazukommt.
"""

import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

# offline-cache fehlt mit Absicht: Das sind umgewandelte Titel, sie entstehen bei Bedarf neu
ORDNER = ("artist-images", "covers", "podcast-images")
DATEIEN = (
    "concerts.json", "venues.json", "label_catalog.json", "pitchfork_sitemaps.json",
    "podcast-import.json", "podcast-played.json",
)


def packen(quelle: Path, datenbank: str, ziel: Path) -> None:
    if not (quelle / datenbank).is_file():
        raise SystemExit(f"Keine Datenbank: {quelle / datenbank}")
    if ziel.exists() and any(ziel.iterdir()):
        raise SystemExit(f"{ziel} ist nicht leer. Bitte einen neuen Ordner angeben.")
    ziel.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(quelle / datenbank)) as alt, closing(sqlite3.connect(ziel / "audiobank.db")) as neu:
        alt.backup(neu)
        if neu.execute("pragma quick_check").fetchone()[0] != "ok":
            raise SystemExit("Die kopierte Datenbank ist beschädigt. Bitte nicht verwenden.")
    for name in DATEIEN:
        if (quelle / name).is_file():
            shutil.copy2(quelle / name, ziel / name)
    for name in ORDNER:
        if (quelle / name).is_dir():
            shutil.copytree(quelle / name, ziel / name)
    groesse = sum(f.stat().st_size for f in ziel.rglob("*") if f.is_file())
    print(f"Fertig: {ziel} ({groesse / 1e9:.1f} GB)")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    packen(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
