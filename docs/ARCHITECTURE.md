# Architektur & Verzeichnisstruktur

Name: **audiobank** (früher „Crate“, davor Arbeitstitel „Linernotes“) – redaktionelles Frontend + Multiroom-Steuerung auf Basis von Lyrion Music Server (LMS).

## Überblick

```
 Browser / PWA (Tablet, Smartphone)
        │  HTTPS (same origin)
        ▼
 ┌──────────────────────┐
 │ frontend (nginx)     │  statische PWA  +  Reverse-Proxy /api → backend
 └─────────┬────────────┘
           │ /api, /api/.../events (SSE)
           ▼
 ┌──────────────────────┐   JSON-RPC  :9000/jsonrpc.js   ┌──────────────────────┐
 │ backend (FastAPI)    │ ─────────────────────────────▶ │ Lyrion Music Server  │
 │  • LMS-Bridge        │   CLI :9090 (listen, Phase 2)  │  network_mode: host  │
 │  • Enrichment        │ ◀───────────────────────────── │  /music (NVMe, ro)   │
 │  • SQLite-Cache      │                                │  TIDAL-Plugin        │
 └─────────┬────────────┘                                └──────────┬───────────┘
           │ httpx (rate-limited, gecacht)                          │ SlimProto / UPnP
           ▼                                                        ▼
 Wikipedia · Wikidata · ListenBrainz · MusicBrainz · Pitchfork · Uncut   WiiM Pro, Squeezelite-Pis
```

Grundsätze:

- **LMS bleibt die einzige Quelle für Bibliothek & Wiedergabe.** Das Backend dupliziert keine Bibliothek, sondern speichert nur Verknüpfungen (LMS-IDs, TIDAL-IDs ↔ MusicBrainz-IDs) und redaktionelle Metadaten.
- **Same-Origin:** nginx im Frontend-Container proxyt `/api` ans Backend → kein CORS, SSE funktioniert, PWA-Service-Worker bleibt einfach.
- **Jeder externe Abruf läuft durch einen Provider** mit eigenem Rate-Limit, Timeout, TTL und Negativ-Cache (`fetch_state`-Tabelle). Kein Provider darf eine Seite des Frontends blockieren: Anreicherung ist "stale-while-revalidate".
- **LMS-Container im Host-Netz:** Squeezelite-Player finden LMS per UDP-Discovery (Port 3483); das klappt nur ohne Docker-NAT. Das Backend erreicht LMS über `host.docker.internal`.

## Verzeichnisstruktur

```
linernotes/
├── docker-compose.yml
├── .env.example
├── README.md
├── docs/
│   ├── ARCHITECTURE.md            ← dieses Dokument
│   ├── DB_SCHEMA.md               Cache-Schema & TTL-Strategie
│   └── LMS_JSONRPC_SPEC.md        benötigte LMS-Befehle
│
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py                App-Factory, Lifespan (DB, HTTP-Clients)
│   │   ├── config.py              Settings aus .env (pydantic-settings)
│   │   ├── deps.py                FastAPI-Dependencies
│   │   ├── api/                   HTTP-Schicht (dünn, nur Mapping)
│   │   │   ├── health.py          /api/health/live, /api/health
│   │   │   ├── players.py         Zonen, Transport, Lautstärke, Sync, SSE
│   │   │   ├── lms.py             Library-Suche + Read-only-RPC-Proxy
│   │   │   ├── library.py         Album-/Artist-Ansichten (gecacht), Sync-Status
│   │   │   └── editorial.py       Live-Vorschau der Provider (ohne Cache)
│   │   ├── lms/
│   │   │   ├── client.py          async JSON-RPC-Client (typed Methoden)
│   │   │   ├── models.py          Pydantic-Modelle für Player/Status/Track
│   │   │   └── events.py          CLI-Listener :9090 → Event-Bus
│   │   ├── providers/
│   │   │   ├── base.py            Interfaces + Ergebnis-DTOs + Fehler
│   │   │   ├── http.py            gemeinsamer httpx-Client, Rate-Limiter
│   │   │   ├── matching.py        Normalisierung, Fuzzy-Match, Slugs
│   │   │   ├── jsonld.py          schema.org/Review-Extraktion
│   │   │   ├── review_common.py   Feed → URL-Raten → Site-Suche, mit Match-Verifikation
│   │   │   ├── pitchfork.py
│   │   │   ├── uncut.py
│   │   │   ├── wikipedia.py
│   │   │   ├── listenbrainz.py
│   │   │   └── musicbrainz.py
│   │   ├── services/
│   │   │   ├── enrichment.py      Provider-Pipeline, TTL/fetch_state, Prioritäts-Worker
│   │   │   ├── library_sync.py    LMS-Alben spiegeln, IDs nach Rescan neu zuordnen, Album-Künstler per ALBUMARTIST-Mehrheit
│   │   │   ├── zones.py           feste Lautstärke / Max-Volume + Durchsetzung
│   │   │   └── events.py          interner Event-Bus (gespeist von lms/events.py)
│   │   ├── migrations/            Alembic (läuft beim Start automatisch)
│   │   └── db/
│   │       ├── models.py          SQLAlchemy-2.0-Modelle
│   │       ├── migrate.py         Alembic-Upgrade beim Start
│   │       └── session.py         async Engine (aiosqlite), WAL-Modus
│   └── tests/
│
├── frontend/                      (Schritt 3) Vite + React + TS + Tailwind
│   ├── Dockerfile                 Build → nginx
│   ├── nginx.conf                 SPA-Fallback + /api-Proxy (SSE ohne Buffering)
│   ├── public/manifest.webmanifest
│   └── src/
│       ├── views/                 NowPlaying, Album, Artist, ZoneSwitcher
│       ├── components/
│       └── lib/api.ts, lib/sse.ts
│
└── data/                          (gitignored) SQLite, LMS-Config
```

## Frontend-Entscheidung

**React + Vite + TypeScript + Tailwind + `vite-plugin-pwa` + TanStack Query.** Begründung: `vite-plugin-pwa` (Workbox) liefert Manifest/Service-Worker ohne Handarbeit, TanStack Query passt gut zu "stale-while-revalidate"-Metadaten, und das Ökosystem für Touch-Gesten/Virtualisierung großer Bibliotheken ist am breitesten. SvelteKit wäre schlanker, bringt aber für eine reine Client-PWA hinter nginx keinen echten Vorteil.

## Hinweis zum WiiM Pro

Der WiiM Pro spricht kein SlimProto. In LMS erscheint er über das **UPnP/DLNA-Bridge-Plugin** (philippe44) oder alternativ als AirPlay-Ziel. Für bitperfekte Hi-Res-Wiedergabe UPnP-Bridge mit `flc`/PCM-Durchreichung konfigurieren; das Signalpfad-Badge im Frontend zeigt dann Quell-Format **und** ob LMS transkodiert (siehe `LMS_JSONRPC_SPEC.md`, Abschnitt Signalpfad).

## Rechtliches zu Pressespiegel-Scrapern

Die Kritiken von den Seiten von Pitchfork und Uncut sind ab Werk **aus** (`PRESS_REVIEWS_ENABLED=false`). Wer sie einschaltet, prüft selbst, ob die Bedingungen der Seiten das erlauben. Dann gilt: nur kurzer Auszug (≤ 300 Zeichen) + Score + Link zum Original werden gespeichert, keine Volltexte. `robots.txt` wird respektiert, pro Host max. 1 Request / 5 s, eigener User-Agent mit Kontaktadresse. Bewertungen, die in Wikipedia-Artikeln stehen, kommen von Wikipedia und sind davon unabhängig.
