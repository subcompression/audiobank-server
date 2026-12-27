"""MusicBrainz: identity resolution (release groups, artists) and detailed credits.

API rules: max 1 request/s per client and a descriptive User-Agent with contact.
https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

from app.providers.base import (
    AlbumCredits,
    AlbumQuery,
    ArtistInfo,
    CreditResult,
    CreditsProvider,
    PlaceResult,
    ProviderError,
    RateLimitedError,
    ReleaseGroupMatch,
)
from app.providers.http import ProviderHttp
from app.providers.matching import normalize

API = "https://musicbrainz.org/ws/2"
MIN_INTERVAL_S = 1.1

RELEASE_INC = (
    "artist-credits+labels+recordings+artist-rels+place-rels+work-rels+recording-level-rels+work-level-rels"
)

# MusicBrainz relationship type -> app role
ROLE_MAP = {
    "producer": "producer",
    "engineer": "engineer",
    "recording": "engineer",
    "sound": "engineer",
    "audio": "engineer",
    "mix": "mix",
    "mastering": "mastering",
    "instrument": "instrument",
    "vocal": "vocal",
    "performer": "performer",
    "performing orchestra": "performer",
    "conductor": "conductor",
    "chorus master": "conductor",
    "arranger": "arranger",
    "instrument arranger": "arranger",
    "vocal arranger": "arranger",
    "orchestrator": "arranger",
    "composer": "composer",
    "writer": "composer",
    "lyricist": "lyricist",
    "programming": "programming",
    "remixer": "remixer",
}


# "appears on": how many recordings / releases to resolve per artist (one search per batch)
APPEARANCE_MAX_RECORDINGS = 600
APPEARANCE_MAX_RELEASES = 200
SEARCH_BATCH = 40  # ids per Lucene "rid:(a OR b …)" query – keeps URLs well below limits
MAIN_TYPES = ("Album", "EP", "Single")
BUSY_PAUSES_S = (5.0, 15.0)
# release-group search: everything that is not a plain studio album
NOT_STUDIO = " ".join(
    f'NOT secondarytype:"{t}"' for t in (
        "live", "compilation", "demo", "soundtrack", "remix", "dj-mix", "mixtape/street", "interview",
        "spokenword", "audiobook", "audio drama", "field recording",
    )
)


@dataclass
class Appearance:
    """One release group a person contributed to, with all their roles on it."""

    release_group_mbid: str
    title: str
    artist_credit: str
    year: int | None
    primary_type: str | None
    secondary_types: list[str]
    roles: dict[str, set[str]] = field(default_factory=dict)  # role -> details (instruments …)
    recordings: set[str] = field(default_factory=set)
    release_wide: bool = False

    def add_role(self, role: str, detail: str | None) -> None:
        details = self.roles.setdefault(role, set())
        if detail:
            details.update(d.strip() for d in detail.split(",") if d.strip())


@dataclass
class AppearancesResult:
    artist_mbid: str
    resolved_mbid: bool  # True when the mbid came from a name search (store it)
    appearances: list[Appearance]
    complete: bool = True  # False: MusicBrainz was busy part-way – stored anyway, refetched soon


@dataclass
class RecentRelease:
    release_group_mbid: str
    title: str
    artist_credit: str
    artist_mbid: str  # first credited artist
    date: str
    primary_type: str | None
    secondary_types: list[str]


_DATED_SHOW = re.compile(r"^\d{4}-\d{2}-\d{2}\b")
# not "new music": radio sessions, interviews, re-packaged material
SKIP_SECONDARY = {"Compilation", "Interview", "Broadcast", "Demo", "DJ-mix", "Mixtape/Street", "Audiobook",
                  "Spokenword", "Audio drama", "Field recording"}


def _role_of(rel: dict) -> tuple[str, str | None] | None:
    """Musical roles only – photography, design, booking … are left out."""
    raw = rel.get("type", "")
    role = ROLE_MAP.get(raw)
    if role is None:
        return None
    attrs = rel.get("attributes") or []
    return role, (", ".join(attrs) if attrs else None)


def _release_rank(release: dict) -> tuple:
    """Original studio release first: official, no secondary type (live/compilation), album/EP/single, earliest."""
    rg = release.get("release-group") or {}
    return (
        release.get("status") not in (None, "Official"),
        bool(rg.get("secondary-types")),
        rg.get("primary-type") not in MAIN_TYPES,
        release.get("date") or "9999",
    )


def _lucene(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _year(date: str | None) -> int | None:
    return int(date[:4]) if date and date[:4].isdigit() else None


def _artist_credit(credit: list[dict]) -> tuple[str, list[ArtistInfo]]:
    text = "".join(c.get("name", "") + c.get("joinphrase", "") for c in credit)
    artists = [
        ArtistInfo(
            mbid=c["artist"]["id"],
            name=c["artist"].get("name", ""),
            sort_name=c["artist"].get("sort-name"),
            disambiguation=c["artist"].get("disambiguation") or None,
            credited_as=c.get("name") or None,
        )
        for c in credit
        if "artist" in c
    ]
    return text, artists


def _credit_from_rel(rel: dict, **ctx: Any) -> CreditResult | None:
    if rel.get("target-type") != "artist" or "artist" not in rel:
        return None
    raw = rel.get("type", "")
    role = ROLE_MAP.get(raw, raw)
    attrs = rel.get("attributes") or []
    detail = ", ".join(attrs) if attrs else (raw if role != raw else None)
    return CreditResult(
        artist_name=rel["artist"].get("name") or rel.get("target-credit") or "",
        artist_mbid=rel["artist"].get("id"),
        role=role,
        role_detail=detail,
        **ctx,
    )


def _place_from_rel(rel: dict) -> PlaceResult | None:
    if rel.get("target-type") != "place" or "place" not in rel:
        return None
    return PlaceResult(
        name=rel["place"].get("name", ""),
        mbid=rel["place"].get("id"),
        role=rel.get("type", ""),
        begin_date=rel.get("begin"),
        end_date=rel.get("end"),
    )


def parse_release_credits(release_group_mbid: str, release: dict) -> AlbumCredits:
    credits: list[CreditResult] = []
    places: list[PlaceResult] = []
    seen: set[tuple] = set()

    def add(c: CreditResult | None) -> None:
        if c is None:
            return
        key = (c.artist_mbid, c.role, c.role_detail, c.recording_mbid)
        if key not in seen:
            seen.add(key)
            credits.append(c)

    def add_place(p: PlaceResult | None) -> None:
        if p and all((p.mbid, p.role) != (q.mbid, q.role) for q in places):
            places.append(p)

    for rel in release.get("relations", []):
        add(_credit_from_rel(rel, scope="release"))
        add_place(_place_from_rel(rel))

    for medium in release.get("media", []):
        disc = medium.get("position")
        for track in medium.get("tracks", []):
            rec = track.get("recording", {})
            ctx = {
                "scope": "recording",
                "recording_mbid": rec.get("id"),
                "recording_title": rec.get("title") or track.get("title"),
                "disc_number": disc,
                "track_number": track.get("position"),
            }
            for rel in rec.get("relations", []):
                add(_credit_from_rel(rel, **ctx))
                add_place(_place_from_rel(rel))
                if rel.get("target-type") == "work":
                    for wrel in rel.get("work", {}).get("relations", []):
                        add(_credit_from_rel(wrel, **ctx))

    label_info = (release.get("label-info") or [{}])[0]
    return AlbumCredits(
        release_group_mbid=release_group_mbid,
        release_mbid=release["id"],
        label=(label_info.get("label") or {}).get("name"),
        catalog_number=label_info.get("catalog-number"),
        credits=credits,
        places=places,
    )


class MusicBrainzProvider(CreditsProvider):
    name = "musicbrainz"

    def __init__(self, http: ProviderHttp) -> None:
        self.http = http

    async def _get(self, path: str, **params: Any) -> dict | None:
        resp = await self.http.get(
            self.name, f"{API}/{path}", params={"fmt": "json", **params}, min_interval_s=MIN_INTERVAL_S
        )
        if resp.status_code == 404:
            return None
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code} for {path}")
        return resp.json()

    async def _get_patiently(self, path: str, **params: Any) -> dict | None:
        """For multi-request jobs: MusicBrainz answers 503 "server busy" (x-ratelimit-zone: global) when
        it is overloaded as a whole – pause and retry instead of losing the work done so far."""
        for pause in (*BUSY_PAUSES_S, None):
            try:
                return await self._get(path, **params)
            except RateLimitedError:
                if pause is None:
                    raise
                await asyncio.sleep(pause)
        return None  # pragma: no cover

    async def best_known_albums(self, artist_mbid: str, limit: int = 3) -> list[str]:
        """Release-group ids of the artist's own studio albums, most-released first
        (number of editions/reissues is a good proxy for the album everyone knows)."""
        return [a["mbid"] for a in await self.popular_albums(artist_mbid, limit)]

    async def popular_albums(self, artist_mbid: str, limit: int = 10) -> list[dict]:
        """The artist's own studio albums, best known first: most editions/reissues, then oldest.
        Each: mbid, title, year, artist_credit, editions."""
        # big names have hundreds of live bootlegs and compilations: left in, they fill all 50 places
        # and no studio album is among them (Red Hot Chili Peppers, The Cure – seen live)
        data = await self._get_patiently(
            "release-group", query=f"arid:{artist_mbid} AND primarytype:album {NOT_STUDIO}", limit=50
        ) or {}
        albums = [
            rg for rg in data.get("release-groups", [])
            if not rg.get("secondary-types")
            and (rg.get("artist-credit") or [{}])[0].get("artist", {}).get("id") == artist_mbid
        ]
        albums.sort(key=lambda rg: (-(rg.get("count") or 0), rg.get("first-release-date") or "9"))
        return [
            {
                "mbid": rg["id"],
                "title": rg.get("title", ""),
                "year": _year(rg.get("first-release-date")),
                "artist_credit": _artist_credit(rg.get("artist-credit", []))[0],
                "editions": rg.get("count") or 0,
            }
            for rg in albums[:limit]
        ]

    async def search_release_groups(self, query: AlbumQuery, limit: int = 5) -> list[ReleaseGroupMatch]:
        lucene = f"releasegroup:{_lucene(query.title)} AND artist:{_lucene(query.artist)}"
        data = await self._get("release-group", query=lucene, limit=limit) or {}
        matches = []
        for rg in data.get("release-groups", []):
            credit, artists = _artist_credit(rg.get("artist-credit", []))
            matches.append(
                ReleaseGroupMatch(
                    mbid=rg["id"],
                    title=rg.get("title", ""),
                    artist_credit=credit,
                    artists=artists,
                    primary_type=rg.get("primary-type"),
                    first_release_year=_year(rg.get("first-release-date")),
                    score=int(rg.get("score", 0)),
                )
            )
        return matches

    async def _pick_release(self, release_group_mbid: str) -> str | None:
        data = await self._get("release", **{"release-group": release_group_mbid, "limit": 100})
        releases = (data or {}).get("releases", [])
        if not releases:
            return None
        # Prefer the earliest official release – closest to the original credits.
        releases.sort(key=lambda r: (r.get("status") != "Official", r.get("date") or "9999"))
        return releases[0]["id"]

    async def get_album_credits(self, release_group_mbid: str) -> AlbumCredits | None:
        release_id = await self._pick_release(release_group_mbid)
        if not release_id:
            return None
        release = await self._get(f"release/{release_id}", inc=RELEASE_INC)
        if not release:
            return None
        return parse_release_credits(release_group_mbid, release)

    async def lookup_artist(self, mbid: str) -> ArtistInfo | None:
        data = await self._get(f"artist/{mbid}", inc="url-rels")
        if not data:
            return None
        wikidata = next(
            (
                r["url"]["resource"].rsplit("/", 1)[-1]
                for r in data.get("relations", [])
                if r.get("type") == "wikidata" and "url" in r
            ),
            None,
        )
        return ArtistInfo(
            mbid=data["id"],
            name=data.get("name", ""),
            sort_name=data.get("sort-name"),
            disambiguation=data.get("disambiguation") or None,
            wikidata_id=wikidata,
        )

    # -------------------------------------------------------- new releases

    async def recent_release_groups(self, artist_mbids: list[str], since: str) -> list[RecentRelease]:
        """Albums / EPs / singles first released on or after `since` (YYYY-MM-DD, upcoming ones
        included) whose first credited artist is one of `artist_mbids` – one search per batch."""
        wanted = set(artist_mbids)
        found: dict[str, RecentRelease] = {}
        for i in range(0, len(artist_mbids), SEARCH_BATCH):
            batch = artist_mbids[i:i + SEARCH_BATCH]
            query = f"arid:({' OR '.join(batch)}) AND firstreleasedate:[{since} TO 2999-12-31]"
            data = await self._get_patiently("release-group", query=query, limit=100) or {}
            for rg in data.get("release-groups", []):
                credit = rg.get("artist-credit") or []
                first = ((credit[0] if credit else {}).get("artist") or {}).get("id")
                secondary = list(rg.get("secondary-types") or [])
                date = rg.get("first-release-date") or ""
                if (
                    first not in wanted or not date or date < since[: len(date)]
                    or rg.get("primary-type") not in MAIN_TYPES or SKIP_SECONDARY.intersection(secondary)
                    # "2026-11-27: Utilita Arena, Sheffield" – official bootleg series (Dylan, Pearl Jam …)
                    or ("Live" in secondary and _DATED_SHOW.match(rg.get("title", "")))
                ):
                    continue
                found[rg["id"]] = RecentRelease(
                    rg["id"], rg.get("title", ""), _artist_credit(credit)[0], first, date,
                    rg.get("primary-type"), secondary,
                )
        return list(found.values())

    # ---------------------------------------------------------- appears on

    async def search_artist(self, name: str) -> str | None:
        """MBID for a name – only when exactly one artist carries that exact name (no guessing
        between namesakes; most mbids arrive through album credits anyway)."""
        data = await self._get_patiently("artist", query=f"artist:{_lucene(name)}", limit=10) or {}
        exact = [
            a for a in data.get("artists", [])
            if normalize(a.get("name", "")) == normalize(name) and int(a.get("score", 0)) >= 90
        ]
        return exact[0]["id"] if len(exact) == 1 else None

    async def artist_appearances(self, mbid: str | None, name: str) -> AppearancesResult | None:
        """Everything a person played on, produced, wrote … across MusicBrainz – not just the own library.

        1. artist lookup with recording/release/release-group relationships (one request)
        2. recordings -> their releases via batched search  "rid:(… OR …)"
        3. releases   -> release groups via batched search  "reid:(… OR …)"
        Each recording counts for its original release (official studio album first), so a song
        that sits on twenty compilations shows up once."""
        resolved = False
        if not mbid:
            mbid = await self.search_artist(name)
            if not mbid:
                return None
            resolved = True
        data = await self._get_patiently(f"artist/{mbid}", inc="recording-rels+release-rels+release-group-rels")
        if not data:
            return None

        by_rg: dict[str, Appearance] = {}
        rec_roles: dict[str, list[tuple[str, str | None]]] = {}
        rel_roles: dict[str, list[tuple[str, str | None]]] = {}

        def appearance(rg: dict, credit: list[dict] | None, date: str | None) -> Appearance:
            app = by_rg.get(rg["id"])
            year = _year(date) or _year(rg.get("first-release-date"))
            if app is None:
                app = by_rg[rg["id"]] = Appearance(
                    release_group_mbid=rg["id"],
                    title=rg.get("title", ""),
                    artist_credit=_artist_credit(credit or rg.get("artist-credit") or [])[0],
                    year=year,
                    primary_type=rg.get("primary-type"),
                    secondary_types=list(rg.get("secondary-types") or []),
                )
            elif year and (app.year is None or year < app.year):
                app.year = year
            return app

        for rel in data.get("relations", []):
            role = _role_of(rel)
            if role is None:
                continue
            target = rel.get("target-type")
            if target == "recording" and "recording" in rel:
                rec_roles.setdefault(rel["recording"]["id"], []).append(role)
            elif target == "release" and "release" in rel:
                rel_roles.setdefault(rel["release"]["id"], []).append(role)
            elif target == "release_group" and "release_group" in rel:
                app = appearance(rel["release_group"], None, None)
                app.add_role(*role)
                app.release_wide = True

        def take_releases(found: dict) -> None:
            for release in found.get("releases", []):
                if release["id"] not in rel_roles or not release.get("release-group"):
                    continue
                app = appearance(release["release-group"], release.get("artist-credit"), release.get("date"))
                app.release_wide = True
                for role in rel_roles[release["id"]]:
                    app.add_role(*role)

        def take_recordings(found: dict) -> None:
            for rec in found.get("recordings", []):
                releases = [r for r in rec.get("releases", []) if r.get("release-group")]
                if rec["id"] not in rec_roles or not releases:
                    continue
                best = min(releases, key=_release_rank)
                app = appearance(best["release-group"], best.get("artist-credit") or rec.get("artist-credit"),
                                 best.get("date"))
                app.recordings.add(rec["id"])
                for role in rec_roles[rec["id"]]:
                    app.add_role(*role)

        # release-level credits first (producer, engineer, "whole album" performers – usually few and
        # the most telling), then recording-level ones
        jobs: list[tuple[str, str, list[str], Any]] = []
        rel_ids = list(rel_roles)[:APPEARANCE_MAX_RELEASES]
        jobs += [("release", "reid", rel_ids[i:i + SEARCH_BATCH], take_releases)
                 for i in range(0, len(rel_ids), SEARCH_BATCH)]
        rec_ids = list(rec_roles)[:APPEARANCE_MAX_RECORDINGS]
        jobs += [("recording", "rid", rec_ids[i:i + SEARCH_BATCH], take_recordings)
                 for i in range(0, len(rec_ids), SEARCH_BATCH)]

        complete = True
        for entity, field_name, batch, take in jobs:
            try:
                found = await self._get_patiently(
                    entity, query=f"{field_name}:(" + " OR ".join(batch) + ")", limit=100
                )
            except RateLimitedError:
                if not by_rg:
                    raise  # nothing to keep – let the caller retry later
                complete = False  # keep what we have, fetch the rest on the next run
                break
            take(found or {})

        return AppearancesResult(
            artist_mbid=mbid, resolved_mbid=resolved, appearances=list(by_rg.values()), complete=complete
        )
