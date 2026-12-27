# LMS JSON-RPC Client-Spezifikation

Implementierung: `backend/app/lms/client.py`. Alle Befehle laufen über **einen** Endpunkt:

```http
POST http://<LMS_HOST>:9000/jsonrpc.js
Content-Type: application/json

{"id": 1, "method": "slim.request", "params": ["<playerid | "-">, ["<cmd>", "<arg>", "key:value", ...]]}
```

Antwort: `{"id": 1, "method": "slim.request", "params": [...], "result": {...}}`.
Fehlerhafte Befehle liefern meist **kein** HTTP-Fehler, sondern ein leeres `result` – der Client prüft deshalb erwartete Schlüssel statt nur Statuscodes.
Optional HTTP-Basic-Auth, falls in LMS "Password protection" aktiv ist (`LMS_USERNAME`/`LMS_PASSWORD`).

Player-IDs sind MAC-Adressen (`aa:bb:cc:dd:ee:ff`); `-` adressiert den Server.

> **Legende:** ✅ = im Skeleton implementiert · ⏭ = Schritt 2 · ⚠ = vor Implementierung gegen die eigene LMS-Version prüfen (*Settings → Help → Technical Information → Command Line Interface*).

---

## 1. Server & Zonen

| Zweck | Player | Befehl | Wichtige Felder im Ergebnis | |
|---|---|---|---|---|
| Health / Version / Player-Liste | `-` | `serverstatus 0 999` | `version`, `lastscan`, `rescan`, `player count`, `players_loop[]` (`playerid`, `name`, `model`, `modelname`, `ip`, `connected`, `power`, `isplaying`, `canpoweroff`) | ✅ |
| Nur Player | `-` | `players 0 999` | `count`, `players_loop[]` | ✅ |
| Sync-Gruppen | `-` | `syncgroups ?` | `syncgroups_loop[]` (`sync_members` = kommagetrennte IDs, `sync_member_names`) | ✅ |
| Player zu Gruppe hinzufügen | `<master>` | `sync <playerid>` – `<playerid>` folgt `<master>` | – | ✅ ⚠ Richtung prüfen |
| Player aus Gruppe lösen | `<player>` | `sync -` | – | ✅ |
| Power | `<player>` | `power 0\|1` | – | ✅ |
| Player umbenennen | `<player>` | `name <neuer Name>` | – | ⏭ |

## 2. Player-Status (Now Playing)

```
<player> status - 1 tags:aAlteysodrTIYXcKuxNJ
```

`-` als Start = "aktueller Track", `1` = nur dieser. Für die Queue: `status 0 200 tags:…`.

| Feld | Bedeutung |
|---|---|
| `mode` | `play` / `pause` / `stop` |
| `time`, `duration` | Position / Länge in s (Fließkomma) |
| `mixer volume` | 0–100 (negativ = gemutet) |
| `power`, `player_connected` | |
| `playlist_cur_index`, `playlist_tracks` | Queue-Position |
| `playlist repeat` (0/1/2), `playlist shuffle` (0/1/2) | |
| `sync_master`, `sync_slaves` | Gruppen-Info des Players |
| `remote` | 1 = Stream (TIDAL, Radio) |
| `playlist_loop[]` | Tracks mit den angefragten Tags |

Track-Tags (`playlist_loop`, auch für `titles`/`songinfo`):

| Tag | Feld | Verwendung |
|---|---|---|
| `a` / `A` | `artist` / rollenbasierte Künstler (`albumartist`, `composer`, …) | Anzeige, Credits-Fallback |
| `l` `e` | `album`, `album_id` | Link zur Album-Ansicht |
| `s` | `artist_id` | Link zur Artist-Ansicht |
| `t` `y` `d` | `tracknum`, `year`, `duration` | |
| `o` | `type` – Codec (`flc`, `mp3`, `aif`, `dsf` …) | **Signalpfad-Badge** |
| `r` | `bitrate` (z. B. `1411kbps`, `VBR`) | Signalpfad-Badge |
| `T` | `samplerate` (Hz) | Signalpfad-Badge |
| `I` | `samplesize` (Bit) | Signalpfad-Badge |
| `Y` / `X` | `replay_gain` / `album_replay_gain` (dB) | Volume-Leveling-Anzeige |
| `c` `K` `J` | `coverid`, `artwork_url` (Streams), `artwork_track_id` | Cover |
| `u` `x` `N` | `url`, `remote`, `remote_title` | TIDAL-Erkennung (`tidal://…`) |

Cover lokal: `GET /music/<coverid>/cover_600x600_o.jpg`; bei Streams `artwork_url` (ggf. relativ → mit LMS-Basis-URL auflösen, oder über `/imageproxy/<url>/image_600x600_o`).

### Signalpfad & Leveling

- Quellformat kommt aus `o`/`T`/`I`/`r`. **Ob LMS transkodiert, liefert `status` nicht direkt.** Heuristik für das Badge: Quellformat + Player-`model` (z. B. `squeezelite` → nativ FLAC; UPnP-Bridge → laut Bridge-Config). ⏭ Später ggf. aus `<player> playerpref …`/Bridge-Konfiguration lesen.
- ReplayGain-Modus pro Player: `<player> playerpref replayGainMode ?` → `0` aus, `1` Track, `2` Album, `3` smart. ✅ (im Status-Endpunkt mitgeliefert)

## 3. Transport & Lautstärke  ✅

| Aktion | Befehl |
|---|---|
| Play | `play` |
| Pause / Resume / Toggle | `pause 1` / `pause 0` / `pause` |
| Stop | `stop` |
| Nächster / Vorheriger | `playlist index +1` / `playlist index -1` |
| Seek | `time <sekunden>` (auch relativ `+10`/`-10`) |
| Lautstärke | `mixer volume <0-100>` bzw. `+5` / `-5` |
| Mute | `mixer muting 1\|0\|toggle` |
| Repeat / Shuffle | `playlist repeat 0\|1\|2`, `playlist shuffle 0\|1\|2` |

### Feste Lautstärke / Max-Volume pro Zone  ✅

`PUT /api/players/{id}/settings` mit `{"volume_mode": "fixed", "fixed_volume": 100}` (z. B. Streamer an einem Verstärker, an dem geregelt wird) oder `{"volume_mode": "variable", "max_volume": 60}`.

- Beim Umschalten auf `fixed` setzt das Backend `<player> playerpref syncVolume 0` (Gruppen-Lautstärke wird nicht auf diesen Player übertragen) und sofort `mixer volume <fixed_volume>`.
- `POST …/volume` antwortet bei festen Zonen mit **409**. Deltas werden in absolute Werte umgerechnet und auf `max_volume` begrenzt.
- **Durchsetzung:** Bei jedem `mixer`-, `client`-, `power`- oder `sync`-Event (z. B. eine andere LMS-App dreht am WiiM) wird die Lautstärke zurückgesetzt.
- Für bit-perfekte Ausgabe zusätzlich in der **UPnP-Bridge** für den WiiM die Lautstärkeregelung so einstellen, dass 100 % = keine digitale Abschwächung (Bridge-Einstellungen in LMS) ⚠ einmal am Gerät prüfen.

## 4. Queue-Management

| Aktion | Befehl | |
|---|---|---|
| Album/Track/Artist laden (ersetzt Queue) | `playlistcontrol cmd:load album_id:<id>` (oder `track_id:`, `artist_id:`, `playlist_id:`, `folder_id:`) | ✅ |
| Anhängen / als Nächstes | `playlistcontrol cmd:add …` / `cmd:insert …` | ✅ |
| Auf Index springen | `playlist index <n>` | ✅ |
| Eintrag löschen | `playlist delete <songindex>` | ✅ |
| Verschieben | `playlist move <from> <to>` | ✅ |
| Leeren | `playlist clear` | ✅ |
| URL abspielen (TIDAL, Radio) | `playlist play <url>` / `playlist add <url>` | ⏭ |

## 5. Bibliothek (lokale SSD)

| Zweck | Befehl | |
|---|---|---|
| Schnellsuche | `search 0 20 term:<q>` → `contributors_loop`, `albums_loop`, `tracks_loop` (+ `*_count`) | ✅ |
| Künstler | `artists 0 100 [search:<q>] [role_id:…] tags:s` | ✅ |
| Alben | `albums 0 100 [artist_id:<id>] [search:<q>] [sort:yearalbum\|new\|artistalbum] tags:alySjX` | ✅ ⚠ Tags |
| Tracks eines Albums | `titles 0 200 album_id:<id> sort:tracknum tags:…` | ✅ |
| Track-Details | `songinfo 0 100 track_id:<id> tags:…` | ⏭ |
| Bibliotheksgröße | `info total albums ?`, `info total artists ?`, `info total songs ?` | ⏭ |
| Scan-Status | `rescan ?`, `rescanprogress` | ⏭ |

⚠ **MusicBrainz-IDs aus LMS:** LMS liest MB-Tags aus den Dateien; ob/unter welchem Tag-Buchstaben `musicbrainz_id` für Alben/Tracks per JSON-RPC geliefert wird, hängt von der Version ab. Beim ersten Library-Sync prüfen; Fallback ist MusicBrainz-Suche über Artist + Albumtitel + Trackanzahl.

⚠ **LMS-IDs sind nicht stabil** über einen "Clear library and rescan". Der Library-Sync (⏭) merkt sich `serverstatus.lastscan` und löst bei Änderung alle `lms_*_id`-Verknüpfungen über MBID bzw. Artist+Titel neu auf.

## 6. TIDAL (über LMS-Plugin)  ✅ live verifiziert (LMS 9.1.1 Windows, 2026-12-17)

Implementiert in `app/lms/tidal.py`. Grundlage: Quellcode von `michaelherger/lms-plugin-tidal` (`main`) und LMS `public/9.2` (`Slim/Plugin/OPMLBased.pm`, `Slim/Control/XMLBrowser.pm`), gelesen 2026-12.

```
<player> tidal items <start> <count> [item_id:<id>] [search:<q>] [want_url:1] [menu:1]
<player> tidal playlist <play|add|insert|load> item_id:<id>
```

- **Player ist Pflicht** (`needsClient=1`); das TIDAL-Konto ist eine Player-Pref. Das Backend nimmt `TIDAL_PLAYER_ID` oder den ersten verbundenen Player.
- **item_id** = `<8-hex-Session>.<idx>.<idx>…`, 0-basiert; ein Suchbegriff hängt als `_<uri-escaped>` am Segment des Suchknotens. Sessions leben 1 h, `search:` startet immer eine neue.
- **Top-Menü:** Start, Features, Mein Mix, Playlists, Alben, Titel, Interpreten, **Suche** (einziges `type=search`), Genres, Stimmungen [, Konto wählen]. Ohne Konto: nur ein `textarea`.
- **Suchknoten mit `search:`** → Ordner in fester Reihenfolge: Alles, Playlists, Interpreten, Alben, Titel. Das Backend wählt per (lokalisiertem) Namen, Fallback Position.
- **Interpret öffnen** → Top-Titel, Alben, EPs & Singles, Compilations, Mixes, Ähnliche.
- **Ausgabe ohne `menu:1`** (`loop_loop`): `id name type title image isaudio hasitems`, `url` nur mit `want_url:1` **und nur bei Tracks** (Alben haben Code-Refs). Künstlername (`line2`) fehlt.
- **Ausgabe mit `menu:1`** (`item_loop`): `text = "Titel\nKünstler"`; Album-URL aus `presetParams.favorites_url` (live bestätigt, siehe unten); bei leerem Ergebnis fällt das Backend auf Plain-Mode zurück.
- **Abspielbare URLs:** `tidal://<trackid>.flc|mp4` (Endung je Qualitäts-Pref; Default HIGH = `mp4`), `tidal://album:<id>`, `tidal://playlist:<uuid>`, `tidal://mix:<id>`, `tidal://artist:<id>` (= Top-Titel). Abspielen per `playlist play <url>` – stabil, anders als item_ids.

**Live-Befunde (weichen teils vom Quellcode-Lesen ab):**

- Kein Session-Präfix in den IDs: Top-Menü `0…9`, Suche `7`, Ergebnisse `7_radiohead.3.0` (das Plugin-Feed besteht aus Code-Refs → keine gecachte Session).
- Menü-Modus: Alben/Titel/Playlists haben `params.item_id`, `text` = `"Titel\nKünstler"`, `presetParams.favorites_url` (`tidal://album:58990510`, `tidal://58990486.flc`, `tidal://playlist:<uuid>`). **Interpreten** haben die item_id nur in `actions.go.params.item_id` und die TIDAL-ID nur in `actions.more.params.id`.
- Explizite Titel bekommen vom Plugin ` [E]` angehängt → wird entfernt und als `explicit: true` geliefert (sonst schlägt der Bibliotheksabgleich fehl, z. B. *Pablo Honey*).
- Nicht übersetzte Strings kommen als Roh-Token (`PLUGIN_TIDAL_EP_SINGLES`, `PLUGIN_TIDAL_FEATURES`) → werden mit erkannt, Fallback per Position.
- Künstler-„Compilations“ sind TIDALs *Erscheint auf* (Sampler, Mood-Playlists) – im UI so benennen.
- Funktioniert auch über einen **getrennten** Player (`connected: 0`, WiiM im Standby).
- Ohne Plugin beendet LMS bei `tidal …` die Verbindung **ohne Antwort** → vorher `can tidal items ?` prüfen.
- Cover: `/imageproxy/<url>/image.jpg` ist nur ein 301 auf das 1280-px-Original; `image_600x600_o.jpg` skaliert LMS selbst (80 KB statt 285 KB).
- Tempo: Unified Search ≈ 50 ms, Künstler-Diskografie 0,2–2 s (1 h gepuffert).

Unified Search: lokale `search` und TIDAL parallel (`asyncio.gather`), getrennt nach Quelle; TIDAL-Fehler machen die lokale Suche nicht kaputt. `GET /api/tidal/browse?raw=true` zeigt die rohen Plugin-Antworten zum Nachprüfen.

## 7. Echtzeit-Updates

| Mechanismus | |
|---|---|
| Persistente Verbindung zur **CLI (TCP 9090)**: `subscribe mixer,playlist,pause,play,stop,power,sync,client,newmetadata`. Handshake prüft das Echo der `subscribe`-Zeile, damit ein fremder Dienst auf 9090 nicht als LMS gilt. Events landen auf einem internen Event-Bus (`app/lms/events.py`, `app/services/events.py`). | ✅ |
| SSE `/api/players/{id}/events` (Now Playing) und `/api/players/events` (Zone-Switcher) laden `status` nur nach passenden Events neu, plus Resend alle 10 s. Ist die CLI nicht verbunden, wird jede Sekunde gepollt. | ✅ |
| `playlist newsong` → das laufende Album wird mit höchster Priorität angereichert. | ✅ |

Cometd (`/cometd`) wäre die Alternative, ist aber für einen Python-Client deutlich aufwendiger als die zeilenbasierte CLI.

## 8. Sicherheit des Proxys

Das Backend reicht **keine** beliebigen Befehle durch. `POST /api/lms/query` erlaubt nur eine Allowlist lesender Befehle (`serverstatus`, `players`, `status`, `syncgroups`, `search`, `artists`, `albums`, `titles`, `songinfo`, `info`, `rescanprogress`). Schreibende Befehle gibt es nur über die typisierten Endpunkte. Gefährliche Befehle (`wipecache`, `rescan`, `pref`, `restartserver`) sind nie erreichbar.
