# audiobank auf einem eigenen Server (NUC, Debian)

Geprüft auf einem Testrechner mit Lyrion 9.1.2; Player im Heimnetz und eine echte USB-Platte noch nicht.

| | Live | Entwicklung |
|---|---|---|
| Ordner | `/opt/audiobank` (Zweig `main`) | `/opt/audiobank-dev` (eigener Zweig) |
| audiobank | Port 8000, HTTPS 8443 (optional) | Port 8001 |
| Lyrion | Ports 9000, 9090, 3483 direkt im Heimnetz | nur Port 9001 |
| Player | alle Räume | nur der Browser |
| Daten | `data/` | `data/dev/` |

## 1. Grundlage

Debian ohne Desktop, dazu Git und Docker mit Compose nach <https://docs.docker.com/engine/install/debian/>.
Der eigene Benutzer kommt in die Gruppe `docker` (`sudo usermod -aG docker $USER`, dann neu anmelden).
Keinen Port im Router freigeben: audiobank hat noch keinen Zugriffsschutz.

## 2. Musikplatte einhängen

```bash
lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID      # UUID und Dateisystem der Musikplatte ablesen
sudo mkdir -p /mnt/musik
```

Eine Zeile in `/etc/fstab` (UUID einsetzen; als Typ `ext4`, `exfat` oder bei NTFS `ntfs3`):

```
UUID=XXXX  /mnt/musik  ext4  ro,nofail,x-systemd.device-timeout=30s,x-systemd.before=docker.service  0  0
```

`ro` = nur lesen, `nofail` = der Rechner startet auch ohne Platte, `before=docker` = Docker wartet auf sie.
Prüfen mit `sudo systemctl daemon-reload && sudo mount /mnt/musik && ls /mnt/musik`. Die Platte nicht formatieren.

## 3. audiobank holen und einstellen

```bash
sudo mkdir -p /opt/audiobank && sudo chown $USER: /opt/audiobank
git clone https://github.com/subcompression/audiobank-server.git /opt/audiobank
cd /opt/audiobank
./docker/einrichten.sh
sudo cp docker/90-audiobank.conf /etc/sysctl.d/ && sudo sysctl --system
nano .env
```

In `.env` eintragen:

- `MUSIC_DIR`: der Musikordner **auf** der Platte, z. B. `/mnt/musik/Musik`, nicht `/mnt/musik` selbst.
  Fehlt die Platte, starten Lyrion und audiobank dann nicht, statt eine leere Sammlung einzulesen. Nach dem Anstecken:
  `docker compose up -d`.
- `CONTACT`, `LISTENBRAINZ_USER`, `CONCERTS_CITY`, `CONCERTS_RADIUS_KM`, `SONGKICK_CALENDAR_URL`: beim Umzug
  aus `backend\.env` der alten Installation übernehmen. `.env` kommt nie ins Git.

## 4. Umziehen

Erst hier die alte Installation beenden: audiobank **und** Lyrion, sonst konkurrieren zwei Server um die Player.
Den Autostart des alten Lyrion ausschalten.

```powershell
# alter Windows-PC, im audiobank-Ordner; der Zielordner muss neu sein
.venv\Scripts\python.exe docker\umzug_paket.py data live2.db data\umzug
scp -r data\umzug <benutzer>@<server>:/opt/audiobank/data/
```

Das Paket enthält die Datenbank (Künstler, Alben, Texte, Kritiken, Podcasts, Merkliste, Verlauf), Konzerte und alle Bilder.
**Nicht** enthalten sind:

- `.env`: die Angaben aus Schritt 3
- alles aus Lyrion: Plugins, TIDAL-Anmeldung, Einstellungen der Player, Wiedergabelisten von Lyrion
- offline gespeicherte Alben: Sie liegen im Browser des Handys
- die Musik selbst: Auf der Platte am Server muss dieselbe Sammlung liegen, mit der bisher gearbeitet wurde

Die Bilder machen fast alles aus und dürfen schon vorher hinüber, solange die alte Installation läuft. Datenbank und
`.json`-Dateien danach frisch aus einem Paket nehmen, das nach dem Beenden entstanden ist.

Dann auf dem Server zuerst nur Lyrion starten:

```bash
rmdir data/backend && mv data/umzug data/backend      # rmdir klappt nur, solange data/backend leer ist
docker compose up -d lms
```

1. Lyrion einrichten: `http://<server>:9000`. Musikordner `/music`, Wiedergabelisten `/playlist`.
2. Dieselben Plugins wie bisher installieren, TIDAL neu anmelden. Warten, bis das Einlesen fertig ist.
3. audiobank starten:

   ```bash
   docker compose up -d --build
   docker compose ps                      # backend muss "healthy" zeigen
   docker compose logs backend | grep "library sync"
   ```

   Das neue Lyrion vergibt eigene Nummern. audiobank ordnet Alben über Künstler und Titel und Künstler über den Namen
   neu zu. In der Zeile `library sync` sollte `new_rows` klein sein. Eine große Zahl heißt: Die Sammlung ist eine andere.
4. In jedem Raum testen: eigener Titel, TIDAL, Gruppe, Lautstärke. **Bei Zonen mit fester Lautstärke vorher den
   Verstärker herunterdrehen**, dort spielt Lyrion mit 100 %.

Zurück zur alten Installation: `docker compose down`, dann dort Lyrion und audiobank starten.

Die App hat jetzt eine neue Adresse. Auf Handy und Tablet neu öffnen; offline gespeicherte Alben neu laden.
Zum Installieren auf Android ist HTTPS nötig, siehe README („App aufs Handy“).

## 5. Live aktualisieren

```bash
cd /opt/audiobank && ./docker/aktualisieren.sh
```

Sichert die Datenbank nach `data/backend/backups` (die letzten fünf bleiben), holt `main`, baut und startet neu.
Zurück zum vorherigen Stand (Nummer und Datei nennt das Skript am Ende):

```bash
git switch --detach <alter-stand>
docker compose stop backend
rm -f data/backend/audiobank.db-wal data/backend/audiobank.db-shm
cp data/backend/backups/<sicherung>.db data/backend/audiobank.db
docker compose up -d --build
```

Danach zeigt `git switch main` wieder auf den neuesten Stand.

## 6. Entwicklungsversion

```bash
sudo mkdir -p /opt/audiobank-dev && sudo chown $USER: /opt/audiobank-dev
git clone /opt/audiobank /opt/audiobank-dev && cd /opt/audiobank-dev
git remote set-url origin "$(git -C /opt/audiobank remote get-url origin)"
git switch -c entwicklung
./docker/einrichten.sh dev && nano .env.dev      # MUSIC_DIR, CONTACT
docker compose -f docker-compose.dev.yml --env-file .env.dev up -d --build
./docker/dev-daten.sh /opt/audiobank             # optional: Kopie der Live-Datenbank
```

- Lyrion für die Entwicklung unter `http://<server>:9001` einrichten (`/music`). Echte Player melden sich dort nicht
  an, weil Port 3483 nicht freigegeben ist. Zum Anhören in audiobank den Browser als Player einschalten.
- Änderungen an Python wirken sofort, für die Oberfläche `up -d --build` wiederholen.
- Hintergrund-Abfragen sind aus (`BACKGROUND_ENABLED=false`).
- Ausschalten: `docker compose -f docker-compose.dev.yml --env-file .env.dev down`
- In Live kommt eine Änderung nur über `main` und `aktualisieren.sh`, von Hand gestartet.

## Kurzfassung für einen Assistenten auf dem Server

> Richte audiobank nach `docs/NUC.md` ein, Schritte 1 bis 3. Formatiere keine Platte und ändere nur die eine Zeile in
> `/etc/fstab`; zeig sie mir vorher. Trag in `.env` nichts ein, was du nicht sicher weißt, und gib ihren Inhalt nie aus.
> Starte Lyrion und audiobank noch nicht: Vorher muss der alte Server beendet sein (Schritt 4), das sage ich dir.
> Nicht anfassen: andere Docker-Projekte wie Home Assistant. Port 8000, 8001, 8443, 9000, 9001, 9090 und 3483 gehören audiobank.
