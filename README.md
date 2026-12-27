# audiobank

Selbstgehostetes, redaktionelles Frontend + Multiroom-Steuerung für **Lyrion Music Server**.
Architektur: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · Cache-Schema: [docs/DB_SCHEMA.md](docs/DB_SCHEMA.md) · LMS-API: [docs/LMS_JSONRPC_SPEC.md](docs/LMS_JSONRPC_SPEC.md)

> ⚠ **Nicht ins Internet stellen.** audiobank hat keine Anmeldung: Wer die Adresse erreicht, kann alles bedienen. Betreibe es
> nur im Heimnetz und gib keinen Port im Router frei. Für unterwegs eignet sich ein privates Netz wie Tailscale.

audiobank ist ein privates Projekt ohne Verbindung zu Lyrion, TIDAL, Songkick, Pitchfork, Uncut oder anderen genannten Diensten.
Konten und Zugänge bringt jeder selbst mit; es gelten die Bedingungen des jeweiligen Dienstes.

## So sieht es aus

<img src="docs/bilder/tablet-start.jpg" alt="Startseite auf dem Tablet" width="49%">
<img src="docs/bilder/tablet-hoert.jpg" alt="Läuft gerade auf dem Tablet" width="49%">
<img src="docs/bilder/tablet-bibliothek.jpg" alt="Albumraster der Bibliothek" width="49%">
<img src="docs/bilder/tablet-album.jpg" alt="Albumseite mit Kritiken" width="49%">

<img src="docs/bilder/handy-start.jpg" alt="Startseite auf dem Handy" width="19%">
<img src="docs/bilder/handy-hoert.jpg" alt="Läuft gerade auf dem Handy" width="19%">
<img src="docs/bilder/handy-hoert-dunkel.jpg" alt="Läuft gerade, dunkle Ansicht" width="19%">
<img src="docs/bilder/handy-album.jpg" alt="Albumseite auf dem Handy" width="19%">
<img src="docs/bilder/handy-kuenstler.jpg" alt="Künstlerseite auf dem Handy" width="19%">

<sub>Foto auf der Künstlerseite: [„Slowdive Primavera“](https://commons.wikimedia.org/wiki/File:Slowdive_Primavera.jpg) von
[Bene Riobó](https://commons.wikimedia.org/wiki/User:Beninho), [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0),
zugeschnitten. Alle Nachweise: [docs/bilder](docs/bilder/README.md).</sub>

## Schnellstart (NUC / Linux)

Ausführlich, mit Musikplatte, Umzug und Entwicklungsversion: [docs/NUC.md](docs/NUC.md)

```bash
./docker/einrichten.sh        # legt .env und die Datenordner an
nano .env                     # MUSIC_DIR und CONTACT eintragen
docker compose up -d --build  # audiobank und Lyrion (Host-Netz, Musik nur lesend)
```

Läuft Lyrion schon woanders: in `.env` `COMPOSE_PROFILES=` leeren und `LMS_URL` eintragen.

Danach im Browser (Handy, Tablet, Laptop – egal welches Gerät im LAN):

- **`http://<NUC-IP>:8000/`** – die App (Now Playing, Bibliothek, Suche, Zonen).
- **`http://<NUC-IP>:8000/docs`** – interaktive API-Oberfläche: Endpunkt aufklappen → *Try it out* → Werte eintragen → *Execute*.
- Oder eine URL direkt in die Adresszeile, z. B.
  `http://<NUC-IP>:8000/api/editorial/preview/album?artist=Radiohead&title=In%20Rainbows&credits=true`

## Wichtige Endpunkte

| | |
|---|---|
| `GET /api/health` | DB, LMS-Erreichbarkeit/Version, Provider-Konfiguration |
| `GET /api/players` · `GET /api/players/events` (SSE) | Zonen, Sync-Gruppen, Zonen-Einstellungen |
| `GET /api/players/{id}/status` · `…/events` (SSE) | Now Playing inkl. Signalpfad, ReplayGain, `volume_fixed` |
| `PUT /api/players/{id}/settings` | **Feste Lautstärke** (`fixed`) oder Max-Volume (`variable`) |
| `POST /api/players/{id}/transport\|seek\|volume\|mute\|power\|sync\|queue…` | Steuerung |
| `GET /api/albums/lms/{lms_album_id}` · `GET /api/albums/{id}` | Album-Ansicht: Reviews, Credits, Studios (gecacht; `?wait=true` lädt Fehlendes sofort) |
| `GET /api/albums/by-name?artist=&title=` | Album-Ansicht für Streams (TIDAL-Titel haben keine LMS-Album-ID); nutzt das lokale Album, wenn vorhanden |
| `GET /api/artists/{id}` · `GET /api/artists/lms/{contributor_id}` | Bio, Tags, ähnliche Künstler, Diskografie, „wirkte mit an“ |
| `POST /api/albums/{id}/refresh` · `POST /api/artists/{id}/refresh` | Neu laden erzwingen |
| `POST /api/library/sync` · `GET /api/library/status` | Library-Sync, Warteschlange, CLI-Verbindung |
| `GET /api/search?q=` | **Unified Search**: lokal + TIDAL (Interpreten, Alben, Titel, Playlists); TIDAL-Alben mit `in_library` |
| `POST /api/players/{id}/tidal` | TIDAL abspielen: `{"url": "tidal://album:…"}` oder `{"item_id": …}`, `cmd` play/add/insert |
| `GET /api/artists/{id}/tidal` | „Auf TIDAL“: Alben, EPs & Singles, Compilations; lokal vorhandene markiert |
| `GET /api/tidal/status` · `GET /api/tidal/browse` | TIDAL-Plugin prüfen / Menü durchklicken (`raw=true` zeigt LMS-Rohdaten) |
| `GET /api/lms/image?path=/imageproxy/…` | Cover-Proxy für TIDAL-Bilder |
| `GET /api/editorial/preview/album?artist=&title=&credits=true` | Provider live testen, ohne Cache |

### Feste Lautstärke für eine Anlage mit eigenem Regler

Player-ID aus `GET /api/players` nehmen, dann in `/docs` bei `PUT /api/players/{player_id}/settings`:

```json
{ "volume_mode": "fixed", "fixed_volume": 100 }
```

⚠ Der Wert wird **sofort** gesetzt – vorher den Verstärker herunterdrehen. Alle anderen Zonen bleiben `variable`.

### TIDAL einrichten

1. In LMS: *Einstellungen → Plugins* → **TIDAL** installieren, im Plugin-Einstellungsdialog das Konto verbinden.
2. Optional in `.env`: `TIDAL_PLAYER_ID=<MAC des Players>` – dessen TIDAL-Konto wird für die Suche benutzt (sonst der erste verbundene Player).
3. `GET /api/tidal/status` muss `"status": "ok"` liefern. Sonst steht im `detail`, was fehlt (`not_installed`, `not_configured`, `no_player`).
4. Für Hi-Res: im Plugin Qualität *Lossless/HiRes* wählen (Standard *High* = AAC).

### Konzerte

In den Einstellungen unter „Konzerte“ Stadt und Umkreis eintragen. audiobank sucht dann die Konzerthäuser im
Umkreis bei OpenStreetMap, liest regelmäßig die Programme auf ihren eigenen Internetseiten und zeigt die Termine
der Künstler deiner Sammlung auf der Startseite. Häuser lassen sich abwählen; fehlende kommen über die Adresse ihrer
Programmseite dazu. `CONCERTS_CITY` und `CONCERTS_RADIUS_KM` in der `.env` sind nur noch die Startwerte.
Zusätzlich möglich: MusicBrainz (`CONTACT`) und der eigene Songkick-Kalender (`SONGKICK_CALENDAR_URL`).

## App aufs Handy

**Android-App:** eigene App mit Lautstärketasten für den gewählten Lautsprecher, auch über einfaches HTTP und Tailscale. Installieren und Bauen: [android/README.md](android/README.md).

### Als Web-App (PWA)

Die App läuft in jedem Browser unter `http://<NUC-IP>:8000/`. **Installieren** (Startbildschirm-Icon, Vollbild, Offline-Shell) erlaubt Android-Chrome aber nur über **HTTPS**:

1. In `.env` `COMPOSE_PROFILES=lms,https` setzen, dann `docker compose up -d` – Caddy vor dem Backend, `https://<NUC-IP>:8443`.
2. Caddys lokale Root-CA `data/caddy/caddy/pki/authorities/local/root.crt` aufs Handy kopieren → *Einstellungen › Sicherheit › Verschlüsselung › Zertifikat installieren › CA-Zertifikat*.
3. `https://<NUC-IP>:8443` in Chrome öffnen → Menü › *App installieren*.

Ohne HTTPS funktioniert alles genauso, nur eben als Browser-Tab.

## Sprachsteuerung

Home Assistant kann Musik anfordern („Spiel was wie Nick Drake im Wohnzimmer“): [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md).

## Entwicklung

```bash
cd frontend
npm install
npm run dev            # http://localhost:5173, /api wird an BACKEND_URL (Standard 127.0.0.1:8000) weitergereicht
npm run build          # → frontend/dist; das Backend liefert dist/ automatisch unter / aus
```

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check app tests
LMS_URL=http://<lms-ip>:9000 uvicorn app.main:app --reload
alembic revision --autogenerate -m "…"   # nach Modelländerungen
```

## Lizenz

Copyright (C) 2026 Joscha

audiobank ist freie Software unter der [GNU Affero General Public License](LICENSE), Version 3 oder (nach deiner Wahl) jeder
späteren. Du darfst es nutzen, ändern und weitergeben. Wer eine geänderte Fassung weitergibt oder anderen über ein Netz anbietet,
muss ihnen deren Quellcode unter derselben Lizenz geben. Es gibt keine Gewährleistung.

Fremde Bestandteile und Daten: [docs/DRITTE.md](docs/DRITTE.md).
