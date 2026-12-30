<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/bilder/logo-dunkel.svg">
    <img src="docs/bilder/logo-hell.svg" alt="audiobank" width="320">
  </picture>
</h1>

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

## Systemvoraussetzungen

| | |
|---|---|
| Rechner | läuft im Heimnetz durch, 64 Bit: PC oder NUC (amd64) oder Raspberry Pi (arm64), siehe unten |
| Raspberry Pi | Pi 4 oder Pi 5 mit mindestens 4 GB und einem 64-Bit-System. Bisher nur simuliert geprüft, nicht auf einem echten Gerät |
| System | Linux mit [Docker](https://docs.docker.com/engine/install/) und Compose. Docker Desktop unter Windows und macOS ist nicht geprüft |
| Arbeitsspeicher | 4 GB empfohlen |
| Speicherplatz | 10 GB frei, dazu die Musik |
| Musik | ein Ordner auf dem Rechner, auch eine USB-Platte. Er wird nur gelesen |
| Lautsprecher | alles, was Lyrion ansteuert, zum Beispiel Squeezebox, Squeezelite und mit Plugins UPnP-Geräte. Oder der Browser selbst |
| Lyrion | ist dabei. Ein vorhandenes geht auch, geprüft mit 9.1.2 |
| Browser | Chrome oder Edge ab 111, Safari ab 16.4, Firefox ab 121 |
| Android-App | ab Android 8, freiwillig |
| Freie Ports | 8000 (audiobank), 9000, 9090 und 3483 (Lyrion) |
| Internet | für Texte, Bilder, Konzerte, Podcasts und TIDAL. Die eigene Musik spielt ohne |

Gemessen auf einem NUC mit rund 2900 Alben: audiobank belegt im Leerlauf etwa 250 MB Arbeitsspeicher, Lyrion etwa 650 MB; beim
Einlesen der Musik ist es mehr. Die Images brauchen 1,3 GB Platz, Datenbank, Bilder und Zwischenspeicher zusammen knapp 4 GB.
Die 4 GB sind daraus mit Reserve geschätzt. Für Home Assistant und Sprache kommt etwas dazu: [Was du dafür brauchst](#was-du-dafür-brauchst).

## Installieren

Läuft auf dem Rechner schon ein Lyrion, lies erst den letzten Punkt.

```bash
mkdir audiobank && cd audiobank
curl -fLO https://raw.githubusercontent.com/subcompression/audiobank-server/main/docker/fertig/docker-compose.yml
nano docker-compose.yml       # Musikordner eintragen, am besten auch CONTACT
docker compose up -d
```

1. `http://<IP des Rechners>:9000` öffnen und Lyrion einrichten: Musikordner `/music`, Wiedergabelisten `/playlist`.
2. Wenn Lyrion die Musik eingelesen hat, `http://<IP des Rechners>:8000` öffnen. Das ist audiobank.

- **Neue Fassung:** `docker compose pull && docker compose up -d`. Deine Daten bleiben erhalten.
- **Daten:** liegen in Docker-Volumes. `docker compose down` lässt sie stehen, `docker compose down -v` löscht sie.
- **Der Browser als Lautsprecher spielt erst nach langer Pause:**
  `echo 'net.ipv4.tcp_wmem = 4096 16384 65536' | sudo tee /etc/sysctl.d/90-audiobank.conf && sudo sysctl --system`
- **Lyrion läuft schon:** in der Datei den Block `lms` löschen und `LMS_URL` anpassen.

### Selbst bauen

Für eigene Änderungen, HTTPS oder eine Entwicklungsversion daneben. Ausführlich, mit Musikplatte und Umzug: [docs/NUC.md](docs/NUC.md)

```bash
git clone https://github.com/subcompression/audiobank-server.git && cd audiobank-server
./docker/einrichten.sh        # legt .env und die Datenordner an
nano .env                     # MUSIC_DIR und CONTACT eintragen
docker compose up -d --build  # audiobank und Lyrion (Host-Netz, Musik nur lesend)
```

Läuft Lyrion schon woanders: in `.env` `COMPOSE_PROFILES=` leeren und `LMS_URL` eintragen.

### Neue Fassung veröffentlichen

`APP_VERSION` in `backend/app/config.py` erhöhen und auf GitHub ein Tag mit derselben Nummer anlegen, zum Beispiel `v1.2.3`.
[GitHub](.github/workflows/image.yml) baut und prüft dann das Image für amd64 und arm64 und stellt es bereit.

## Benutzen

Im Browser (Handy, Tablet, Laptop – egal welches Gerät im LAN):

- **`http://<NUC-IP>:8000/`** – die App (Now Playing, Bibliothek, Suche, Zonen).
- **`http://<NUC-IP>:8000/docs`** – interaktive API-Oberfläche: Endpunkt aufklappen → *Try it out* → Werte eintragen → *Execute*.
- Oder eine URL direkt in die Adresszeile, z. B.
  `http://<NUC-IP>:8000/api/editorial/preview/album?artist=Radiohead&title=In%20Rainbows&credits=true`

## Wichtige Endpunkte

| | |
|---|---|
| `GET /api/health` | DB, LMS-Erreichbarkeit/Version, Provider-Konfiguration |
| `GET /api/players` · `GET /api/players/events` (SSE) | Zonen, Sync-Gruppen, Zonen-Einstellungen |
| `GET /api/live?zones=&zone=&phone=` (SSE) | Alles, was die Oberfläche laufend verfolgt, in einem einzigen Strom (mehrere bremsen in Chrome den Ton auf dem Handy) |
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
2. Optional in `.env` (beim fertigen Image in der `docker-compose.yml`): `TIDAL_PLAYER_ID=<MAC des Players>` – dessen TIDAL-Konto wird für die Suche benutzt (sonst der erste verbundene Player).
3. `GET /api/tidal/status` muss `"status": "ok"` liefern. Sonst steht im `detail`, was fehlt (`not_installed`, `not_configured`, `no_player`).
4. Für Hi-Res: im Plugin Qualität *Lossless/HiRes* wählen (Standard *High* = AAC).

### Lieblinge

Ein Herz an Alben und Titeln markiert, was dir besonders gefällt. Tagesmixe (ab dem nächsten Tag), das Radio aus der eigenen Sammlung
und Musikwünsche per Sprache spielen Musik mit Herz öfter. Unter „Lieblinge“ stehen alle Herzen und lassen sich gemischt abspielen.
Sie stehen nur in der Datenbank von audiobank, nie in den Musikdateien.

### Konzerte

In den Einstellungen unter „Konzerte“ Stadt und Umkreis eintragen. audiobank sucht dann die Konzerthäuser im
Umkreis bei OpenStreetMap, liest regelmäßig die Programme auf ihren eigenen Internetseiten und zeigt die Termine
der Künstler deiner Sammlung auf der Startseite. Häuser lassen sich abwählen; fehlende kommen über die Adresse ihrer
Programmseite dazu. `CONCERTS_CITY` und `CONCERTS_RADIUS_KM` in der `.env` sind nur noch die Startwerte.
Zusätzlich möglich: MusicBrainz (`CONTACT`) und der eigene Songkick-Kalender (`SONGKICK_CALENDAR_URL`).

## App aufs Handy

**Android-App:** eigene App mit Lautstärketasten für den gewählten Lautsprecher, auch über einfaches HTTP und Tailscale, und mit Android Auto fürs Auto. Die APK liegt unter
[Releases](https://github.com/subcompression/audiobank-server/releases) (`app-v…`). Installieren und Bauen: [android/README.md](android/README.md).

### Als Web-App (PWA)

Die App läuft in jedem Browser unter `http://<NUC-IP>:8000/`. **Installieren** (Startbildschirm-Icon, Vollbild, Offline-Shell) erlaubt Android-Chrome aber nur über **HTTPS**:

1. Geht nur, wenn du [selbst baust](#selbst-bauen): in `.env` `COMPOSE_PROFILES=lms,https` setzen, dann `docker compose up -d` – Caddy vor dem Backend, `https://<NUC-IP>:8443`.
2. Caddys lokale Root-CA `data/caddy/caddy/pki/authorities/local/root.crt` aufs Handy kopieren → *Einstellungen › Sicherheit › Verschlüsselung › Zertifikat installieren › CA-Zertifikat*.
3. `https://<NUC-IP>:8443` in Chrome öffnen → Menü › *App installieren*.

Ohne HTTPS funktioniert alles genauso, nur eben als Browser-Tab.

## Home Assistant

audiobank lässt sich mit [Home Assistant](https://www.home-assistant.io/) verbinden und spielt dann auf Zuruf:

> „Spiel was wie Nick Drake im Wohnzimmer“

audiobank stellt dazu bis zu 50 Titel vom Künstler und von ähnlichen aus deiner Sammlung zusammen und startet sie im
genannten Raum. Reicht die Sammlung nicht, nimmt es das TIDAL-Radio. Auch ungenau verstandene Namen werden erkannt, und die
Antwort kommt als Satz zum Vorlesen zurück. Es geht eingetippt in Assist oder gesprochen, wenn Home Assistant dafür eingerichtet ist.

| Satz | Sprachmodell nötig? |
|---|---|
| „Spiel was wie Nick Drake“ | nein |
| „Mach die Musik aus“, „Weiter“, „Nächstes Lied“, „Etwas leiser“ | nein |
| „Leg mal was Jazziges aus den Sechzigern auf“, „Spiel entspannte Musik zum Kochen“, „Spiel das neue Album von Low“ | ja, siehe [Freie Wünsche](#freie-wünsche) |

Die Schnittstelle ist mit einem eigenen Schlüssel geschützt und lässt sich auch aus Automationen aufrufen. Fertige Konfiguration
zum Übernehmen, geprüft mit Home Assistant 2026.12.3: [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md).

### Was du dafür brauchst

| | Zusätzlich nötig |
|---|---|
| Satz eintippen | Home Assistant im selben Netz. Es [empfiehlt](https://www.home-assistant.io/installation/raspberrypi/) einen Raspberry Pi 4 oder 5 mit mindestens 2 GB |
| Satz sprechen | dazu ein Mikrofon, zum Beispiel die Home-Assistant-App auf dem Handy, und eine Spracherkennung für beliebige Wörter wie Whisper |

- **Whisper** braucht laut [Home Assistant](https://www.home-assistant.io/voice_control/voice_remote_local_assistant/) auf einem Raspberry Pi 4
  rund 8 Sekunden je Satz, auf einem Intel NUC unter einer Sekunde. Fürs Sprechen ist deshalb ein PC oder NUC besser.
- **Speech-to-Phrase**, die schnelle Erkennung für den Raspberry Pi, reicht nicht. Sie kennt nur
  [vorgegebene Sätze](https://www.home-assistant.io/blog/2025/02/13/voice-chapter-9-speech-to-phrase/), hier kann aber jeder Künstlername vorkommen.
- **Alles auf einem Rechner** (audiobank, Lyrion, Home Assistant, Whisper): 8 GB Arbeitsspeicher, mit Sprachmodell 16 GB.
  Das ist geschätzt, nicht gemessen.

### Freie Wünsche

Freie Wünsche nach Musikrichtung, Stimmung, Anlass oder Album brauchen ein kleines Sprachmodell, das bei dir zu Hause läuft
([Ollama](https://ollama.com) mit `qwen3.5:4b`). **Das ist freiwillig und ab Werk aus.** Ohne Modell geht alles andere aus der Tabelle genauso.

- Es braucht rund 4 GB Arbeitsspeicher zusätzlich, solange es geladen ist, und 3,5 GB Platz.
- Auf einem NUC mit Core i7-1260P dauert ein Wunsch ohne Grafikkarte etwa zwei Sekunden. Auf einem Raspberry Pi ist es nicht geprüft
  und voraussichtlich zu langsam.
- Stimmungen sind aus den Musikrichtungen der Künstler geschätzt.

Einrichten: [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md#sprachmodell-einrichten).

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
