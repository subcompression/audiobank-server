# Datenbank-Schema (Metadaten-Cache)

SQLite (WAL-Modus) über SQLAlchemy 2.0 async + aiosqlite. Implementierung: `backend/app/db/models.py`.
Migrationen mit Alembic (`backend/app/migrations/`), laufen automatisch beim Start.
Neue Migration nach Modelländerung: `cd backend && alembic revision --autogenerate -m "…"`.

## Leitideen

1. **MusicBrainz-IDs sind der Anker.** Künstler und Alben werden über MBIDs identifiziert; LMS- und TIDAL-IDs sind nur Verknüpfungen. So landen dieselben Personen aus Credits, ListenBrainz-"Similar" und der eigenen Bibliothek auf *einer* Zeile in `artists` – das ermöglicht "Klick auf Produzent → andere Alben in meiner Bibliothek".
2. **Alben = MusicBrainz *Release Groups*** (das "Werk"), nicht einzelne Pressungen. Die für Credits verwendete konkrete Release wird zusätzlich gespeichert.
3. **Jeder Provider-Abruf hinterlässt eine Zeile in `fetch_state`** – auch Fehlschläge. Das ist Scrape-Timestamp, TTL und Negativ-Cache in einem.
4. **Keine Volltexte fremder Artikel.** Reviews speichern nur Score, Kurz-Auszug und Link.

## ER-Übersicht

```
artists ─┬─< album_artists >── albums ─┬─< reviews
         ├─< artist_bios               ├─< credits >── artists (Person)
         ├─< artist_tags               └─< album_places
         ├─< artist_similar ──▶ artists (optional aufgelöst)
         └── artist_stats (1:1)

fetch_state (provider, entity_type, entity_id)   ← polymorph, für alle Entitäten
```

## Tabellen

### `artists`
| Spalte | Typ | Hinweis |
|---|---|---|
| id | INTEGER PK | |
| mbid | TEXT UNIQUE NULL | MusicBrainz Artist ID |
| name, sort_name | TEXT | |
| disambiguation | TEXT NULL | z. B. "US jazz drummer" |
| lms_contributor_id | INTEGER NULL, idx | `contributor_id` aus LMS |
| tidal_artist_id | TEXT NULL, idx | |
| wikidata_id | TEXT NULL | Q-Nummer, Brücke zu Wikipedia |
| in_library | BOOL | durch Library-Sync gesetzt |
| created_at, updated_at | DATETIME | |

Personen, die nur als Credit vorkommen (Toningenieur, Sessionmusiker), sind ebenfalls `artists`.

### `albums`
| Spalte | Typ | Hinweis |
|---|---|---|
| id | INTEGER PK | |
| mbid_release_group | TEXT NULL, idx | bewusst nicht UNIQUE: mehrere LMS-Alben (z. B. getrennte Discs) können auf dieselbe Release Group zeigen |
| mbid_release | TEXT NULL | gewählte Release für Credits |
| title | TEXT | |
| artist_credit | TEXT | Anzeigename ("Miles Davis Quintet") |
| primary_type | TEXT NULL | Album / EP / Live … |
| first_release_year | INTEGER NULL | |
| label, catalog_number | TEXT NULL | |
| lms_album_id | INTEGER NULL, idx | |
| tidal_album_id | TEXT NULL, idx | |
| in_library | BOOL | |
| created_at, updated_at | DATETIME | |

### `album_artists`
`(album_id, artist_id)` PK, `position`, `join_phrase` – bildet MusicBrainz-Artist-Credits ab ("A feat. B").

### `artist_bios`
| Spalte | Typ |
|---|---|
| id | PK |
| artist_id | FK → artists |
| source | TEXT (`musicbrainz` Genres) |
| lang | TEXT (`en`, `de`) |
| title | TEXT – Artikeltitel |
| summary | TEXT – Plaintext-Lead |
| content_html | TEXT NULL – bereinigtes HTML |
| source_url, license | TEXT |
| fetched_at | DATETIME |

UNIQUE `(artist_id, source, lang)`.

### `artist_tags`
`(artist_id, tag, source)` UNIQUE, `weight` INTEGER (MusicBrainz-Stimmen).

### `artist_similar`
| Spalte | Hinweis |
|---|---|
| artist_id | FK |
| similar_name, similar_mbid | wie von ListenBrainz geliefert (match 0–1, relativ zum Besten) |
| similar_artist_id | FK NULL – aufgelöst, falls bekannt |
| match | REAL 0..1 |
| source | `listenbrainz` |

UNIQUE `(artist_id, similar_name, source)`.

### `artist_stats`
1:1 zu `artists`: `listeners`, `playcount`, `source`, `fetched_at`.

### `reviews`
| Spalte | Typ | Hinweis |
|---|---|---|
| id | PK | |
| album_id | FK → albums | |
| source | TEXT | `pitchfork`, `uncut`, … |
| url | TEXT | Link zum Original (UNIQUE ist `(album_id, source)`) |
| headline, author | TEXT NULL | |
| published_at | DATETIME NULL | |
| score | REAL NULL | Originalwert (z. B. 8.4) |
| score_max | REAL NULL | 10 bei Pitchfork |
| score_normalized | INTEGER NULL | 0–100, für Vergleich/Sortierung |
| accolade | TEXT NULL | "Best New Music" |
| excerpt | TEXT NULL | ≤ 300 Zeichen Fazit/Teaser |
| match_confidence | REAL | 0..1 aus Fuzzy-Matching |
| fetched_at | DATETIME | |

### `credits`
| Spalte | Typ | Hinweis |
|---|---|---|
| id | PK | |
| album_id | FK | |
| artist_id | FK → artists | die Person |
| role | TEXT, idx | normalisiert: `producer`, `engineer`, `mix`, `mastering`, `instrument`, `vocal`, `composer`, `arranger`, … |
| role_detail | TEXT NULL | Instrument / Attribute ("tenor saxophone", "co") |
| scope | TEXT | `release` oder `recording` |
| recording_mbid, recording_title | TEXT NULL | bei Track-Credits |
| disc_number, track_number | INTEGER NULL | |
| source | TEXT | `musicbrainz` |

UNIQUE `(album_id, artist_id, role, role_detail, recording_mbid)`. Index auf `(artist_id, role)` für die Rückwärtssuche "alle Alben mit Produzent X".

### `album_places`
Aufnahmestudios: `album_id`, `place_name`, `place_mbid`, `role` (`recorded at`, `mixed at`, `mastered at`), `begin_date`, `end_date` (Aufnahmedaten aus MB-Relationen).

### `zone_settings`
Verhalten pro Player, das der App gehört (nicht LMS):

| Spalte | Typ | Hinweis |
|---|---|---|
| player_id | TEXT PK | MAC-Adresse aus LMS |
| volume_mode | TEXT | `variable` (Standard) oder `fixed` |
| fixed_volume | INTEGER | Zielwert bei `fixed` (z. B. 100 für WiiM → DAC → passiver Preamp) |
| max_volume | INTEGER NULL | Obergrenze bei `variable` |

### `favorites`
Herzen für Alben und Titel, gelten für Dateien und TIDAL-Fassung zugleich. Sie stehen nur hier, nie in den Musikdateien.

| Spalte | Typ | Hinweis |
|---|---|---|
| key | TEXT PK | `album:` oder `title:`, dazu Künstler und Titel normalisiert (Lyrions ids wechseln bei einem vollen Scan) |
| kind | TEXT | `album` / `title` |
| artist, title, album | TEXT | wie beim Setzen angezeigt |
| url | TEXT NULL | Adresse eines Titels, damit wird er abgespielt |
| href, image, duration | NULL | Seite, Bild und Länge für die Ansicht „Lieblinge“ |
| tracks | JSON NULL | Adressen der Titel eines TIDAL-Albums außerhalb der Bibliothek |
| added_at | DATETIME | |

### `app_state`
Key/Value, z. B. `lms_lastscan` für den Library-Sync.

### `fetch_state`
| Spalte | Typ | Hinweis |
|---|---|---|
| id | PK | |
| provider | TEXT | `pitchfork`, `wikipedia`, … |
| entity_type | TEXT | `artist` / `album` |
| entity_id | INTEGER | id der jeweiligen Tabelle |
| status | TEXT | `ok`, `not_found`, `error`, `rate_limited` |
| http_status | INTEGER NULL | |
| attempts | INTEGER | aufeinanderfolgende Fehlschläge |
| last_error | TEXT NULL | |
| etag, last_modified | TEXT NULL | für Conditional Requests |
| fetched_at | DATETIME | letzter Versuch |
| expires_at | DATETIME, idx | nächster fälliger Refresh |

UNIQUE `(provider, entity_type, entity_id)`.

## TTL-Strategie (`expires_at`)

Provider-Schlüssel: `musicbrainz` (Album identifizieren), `musicbrainz_credits`, `musicbrainz_artist` (Wikidata-ID), `wikipedia`, `listenbrainz`, `pitchfork`, `uncut`. Implementierung: `app/services/enrichment.py`.

| Provider | ok | not_found | error / rate_limited |
|---|---|---|---|
| musicbrainz (identify) | 180 Tage | 14 Tage | 1 h · 2^(attempts-1) (max 7 Tage) |
| musicbrainz_credits / _artist | 90 Tage | 14 / 30 Tage | wie oben |
| wikipedia | 30 Tage | 30 Tage | wie oben |
| listenbrainz | 14 Tage | 3 Tage (noch keine MBID) | wie oben |
| pitchfork / uncut | 365 Tage | 14 Tage (neue Alben werden erst später rezensiert) | wie oben |

Der Background-Job (Schritt 2) arbeitet `fetch_state WHERE expires_at < now()` in Prioritätsreihenfolge ab: aktuell spielendes Album > zuletzt angesehen > Rest der Bibliothek.
