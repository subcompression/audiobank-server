# Fremde Bestandteile und Daten

## Software

| | Lizenz |
|---|---|
| React, Vite, FastAPI, Pydantic, SQLAlchemy, aiosqlite, Alembic, Beautiful Soup | MIT |
| Uvicorn, HTTPX | BSD-3-Clause |
| feedparser | BSD-2-Clause |
| TypeScript | Apache-2.0 |
| Schrift Inter (`@fontsource-variable/inter`) | SIL Open Font License 1.1 |

Alle Pakete der Oberfläche mit Fassung und Lizenz stehen in `frontend/package-lock.json`. Das Docker-Image installiert
zusätzlich ffmpeg aus Debian (LGPL/GPL). Lyrion Music Server (GPL-2.0) läuft als eigenes Programm daneben.

## Daten, die audiobank beim Betrieb abruft

Sie liegen nicht im Repository, ausgenommen die Screenshots ([Nachweise](bilder/README.md)). Es gelten die Bedingungen der Anbieter.

| Quelle | Hinweis |
|---|---|
| Wikipedia | Texte unter CC BY-SA 4.0, gekürzt, mit Link zum Artikel |
| Wikimedia Commons | Fotos mit Link zur Dateiseite, dort stehen Urheber und Lizenz |
| OpenStreetMap (Nominatim, Overpass) | © OpenStreetMap-Mitwirkende, ODbL |
| MusicBrainz, ListenBrainz | höchstens eine Abfrage pro Sekunde; geschäftliche Nutzung mit MetaBrainz klären |
| TIDAL | über das Plugin in Lyrion und das eigene Konto, nur privat |
| Songkick | nur der eigene Kalender, nur privat |
| Apple-Podcast-Verzeichnis | nur die Suche nach Podcasts |
| Seiten der Konzerthäuser | nur Termine, `robots.txt` wird beachtet |
| Pitchfork, Uncut | ab Werk aus (`PRESS_REVIEWS_ENABLED`) |
