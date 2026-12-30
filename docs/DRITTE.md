# Fremde Bestandteile und Daten

## Software

| | Lizenz |
|---|---|
| React, Vite, FastAPI, Pydantic, SQLAlchemy, aiosqlite, Alembic, Beautiful Soup | MIT |
| Uvicorn, HTTPX | BSD-3-Clause |
| feedparser | BSD-2-Clause |
| TypeScript | Apache-2.0 |
| Schrift Inter (`@fontsource-variable/inter`) | SIL Open Font License 1.1 |
| Umrisse der Buchstaben im Logo aus [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) (die Schrift selbst liegt nicht bei) | SIL Open Font License 1.1 |

Alle Pakete der Oberfläche mit Fassung und Lizenz stehen in `frontend/package-lock.json`. Lyrion Music Server (GPL-2.0) und Caddy
(Apache-2.0) laufen als eigene Programme daneben. Ihre Images kommen direkt von deren Anbietern.

### Im fertigen Docker-Image

`ghcr.io/subcompression/audiobank-server` enthält neben audiobank auch Debian, Python und ffmpeg aus Debian
(mit x264 und x265 unter der GPL). Diese Programme sind unverändert. Im Image liegen:

| | |
|---|---|
| `/usr/share/doc/audiobank/LICENSE` | Lizenz von audiobank |
| `/usr/share/doc/audiobank/debian-pakete.txt` | alle Debian-Quellpakete mit Fassung und Adresse des Quellcodes |
| `/usr/share/doc/audiobank/python-pakete.txt` | alle Python-Pakete mit Fassung und Adresse des Quellcodes |
| `/usr/share/doc/<Paket>/copyright` | Lizenzen der Debian-Pakete |
| `/app/static/lizenzen.txt` | Lizenzen von React und der Schrift Inter |

Der Quellcode von audiobank zu einer Fassung `1.2.3` ist der Stand `v1.2.3` in diesem Repository. Anzeigen lässt sich eine Liste mit
`docker run --rm ghcr.io/subcompression/audiobank-server cat /usr/share/doc/audiobank/debian-pakete.txt`.

## Daten, die audiobank beim Betrieb abruft

Sie liegen nicht im Repository, ausgenommen die Screenshots ([Nachweise](bilder/README.md)). Es gelten die Bedingungen der Anbieter.

| Quelle | Hinweis |
|---|---|
| Wikipedia | Texte unter CC BY-SA 4.0, gekürzt, mit Link zum Artikel |
| Wikimedia Commons | Fotos mit Link zur Dateiseite, dort stehen Urheber und Lizenz |
| OpenStreetMap (Nominatim, Overpass) | © OpenStreetMap-Mitwirkende, ODbL |
| MusicBrainz, ListenBrainz | höchstens eine Abfrage pro Sekunde; geschäftliche Nutzung mit MetaBrainz klären. Gehörtes wird nur gemeldet, wenn in den Einstellungen ein eigenes ListenBrainz-Konto verbunden ist |
| TIDAL | über das Plugin in Lyrion und das eigene Konto, nur privat |
| Songkick | nur der eigene Kalender, nur privat |
| Apple-Podcast-Verzeichnis | nur die Suche nach Podcasts |
| Seiten der Konzerthäuser | nur Termine, `robots.txt` wird beachtet |
| Pitchfork, Uncut | ab Werk aus (`PRESS_REVIEWS_ENABLED`) |
