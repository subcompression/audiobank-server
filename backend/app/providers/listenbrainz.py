"""ListenBrainz (MetaBrainz, open data, no account or key): similar artists and listener numbers.

Genres come from MusicBrainz (community-voted genres, falling back to free tags); when MusicBrainz
knows fewer than three, the genres of the artist's Wikidata item (P136) are added.
Everything is keyed by the MusicBrainz artist id: artists without one are skipped (not_found)
until the album matching has found their id.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.providers.base import (
    ArtistContext,
    ArtistContextProvider,
    ArtistQuery,
    ProviderError,
    SimilarArtistResult,
    TagResult,
)
from app.providers.http import ProviderHttp

SIMILAR_URL = "https://labs.api.listenbrainz.org/similar-artists/json"
# ListenBrainz' default for its own artist pages: listening sessions over ~20 years
SIMILAR_ALGORITHM = "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"
POPULARITY_URL = "https://api.listenbrainz.org/1/popularity/artist"
TOP_RELEASE_GROUPS_URL = "https://api.listenbrainz.org/1/popularity/top-release-groups-for-artist/{mbid}"
# only the artist's own records in the band: no compilations, live records or singles
SKIP_TYPES = {"compilation", "live", "single", "broadcast", "interview", "dj-mix", "mixtape/street", "remix"}


def parse_top_release_groups(rows: Any, artist_mbid: str) -> list[dict]:
    """ListenBrainz top release groups -> our album dicts, most listens first. Tolerant about the
    exact shape (fields at the top level or under "release_group")."""
    out: list[dict] = []
    seen: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        rg = row.get("release_group") if isinstance(row.get("release_group"), dict) else {}
        mbid = row.get("release_group_mbid") or rg.get("mbid") or rg.get("release_group_mbid")
        title = rg.get("name") or row.get("release_group_name") or row.get("name")
        if not mbid or not title or mbid in seen:
            continue
        kinds = {str(t).lower() for t in (rg.get("type"), rg.get("primary_type"), *(rg.get("secondary_types") or [])) if t}
        if kinds & SKIP_TYPES:
            continue
        artists = row.get("artist_mbids") or rg.get("artist_mbids") or []
        if artists and artist_mbid not in artists:
            continue
        date = str(rg.get("date") or row.get("date") or "")
        seen.add(mbid)
        out.append({
            "mbid": mbid,
            "title": title,
            "year": int(date[:4]) if date[:4].isdigit() else None,
            "artist_credit": row.get("artist_name") or rg.get("artist_credit_name") or "",
            "listens": row.get("total_listen_count") or 0,
            "listeners": row.get("total_user_count") or 0,
        })
    out.sort(key=lambda a: -a["listens"])
    return out


MB_ARTIST_URL = "https://musicbrainz.org/ws/2/artist/{mbid}"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WD_INTERVAL_S = 1.0
MIN_TAGS = 3  # fewer genres than this on MusicBrainz: Wikidata's genres are added


def genre_tag(label: str) -> str:
    """Wikidata genre label -> tag like MusicBrainz': lower case, without a trailing " music"."""
    name = label.strip().lower()
    if name.endswith(" music") and name != "world music":
        name = name[: -len(" music")]
    return name
MAX_SIMILAR = 25
MAX_TAGS = 12
LB_INTERVAL_S = 0.5
MB_INTERVAL_S = 1.1
TAG_RADIO_URL = "https://api.listenbrainz.org/1/lb-radio/tags"
ARTIST_METADATA_URL = "https://api.listenbrainz.org/1/metadata/artist/"
RECORDING_METADATA_URL = "https://api.listenbrainz.org/1/metadata/recording/"
METADATA_BATCH = 40  # ids per request: they go into the address, and 100 of them are answered with 502
TAG_RADIO_RECORDINGS = 200
POPULARITY_TTL_S = 7 * 24 * 3600


class ListenBrainzProvider(ArtistContextProvider):
    name = "listenbrainz"

    def __init__(self, http: ProviderHttp, token: str | None = None) -> None:
        self.http = http
        self.token = token
        self._popularity_cache: dict[str, tuple[float, tuple[int | None, int | None]]] = {}

    async def top_albums(self, artist_mbid: str, limit: int = 10) -> list[dict] | None:
        """The artist's most-listened release groups across all ListenBrainz users. Needs a user token
        (LISTENBRAINZ_TOKEN); None without one or when ListenBrainz refuses, so the caller can fall back.
        Each: mbid, title, year, artist_credit, listens, listeners, type."""
        if not self.token:
            return None
        resp = await self.http.get(
            self.name, TOP_RELEASE_GROUPS_URL.format(mbid=artist_mbid),
            headers={"Authorization": f"Token {self.token}"}, min_interval_s=LB_INTERVAL_S,
        )
        if resp.status_code in (401, 403, 404):
            return None
        rows = _json(self.name, resp)
        if isinstance(rows, dict):
            rows = rows.get("payload") or rows.get("release_groups") or rows.get("data") or []
        return parse_top_release_groups(rows, artist_mbid)[:limit]

    async def cached_popularity(self, mbids: list[str]) -> dict[str, tuple[int | None, int | None]]:
        """popularity() with a week-long memory cache (the home page asks for the same names often)."""
        now = time.monotonic()
        missing = [m for m in mbids if m not in self._popularity_cache
                   or now - self._popularity_cache[m][0] > POPULARITY_TTL_S]
        if missing:
            fetched = await self.popularity(missing)
            for m in missing:
                self._popularity_cache[m] = (now, fetched.get(m, (None, None)))
        return {m: self._popularity_cache[m][1] for m in mbids if m in self._popularity_cache}

    async def get_artist_context(self, query: ArtistQuery) -> ArtistContext | None:
        if not query.mbid:
            return None
        similar, popularity, tags = await asyncio.gather(
            self._similar(query.mbid), self.popularity([query.mbid]), self._tags(query.mbid)
        )
        users, listens = popularity.get(query.mbid, (None, None))
        return ArtistContext(
            source=self.name,
            name=query.name,
            mbid=query.mbid,
            url=f"https://listenbrainz.org/artist/{query.mbid}/",
            listeners=users,
            playcount=listens,
            tags=tags,
            similar=similar,
        )

    async def _similar(self, mbid: str) -> list[SimilarArtistResult]:
        resp = await self.http.get(
            self.name, SIMILAR_URL, params={"artist_mbids": mbid, "algorithm": SIMILAR_ALGORITHM},
            min_interval_s=LB_INTERVAL_S,
        )
        if resp.status_code == 404:
            return []
        rows = _json(self.name, resp)
        if isinstance(rows, dict):  # older response shape: {"data": [...]}
            rows = rows.get("data") or []
        rows = [r for r in rows if isinstance(r, dict) and r.get("name") and r.get("artist_mbid") != mbid]
        top = max((float(r.get("score") or 0) for r in rows), default=0.0) or 1.0
        return [
            # match normalised to 0..1 per reference artist, like Last.fm's "match"
            SimilarArtistResult(name=r["name"], mbid=r.get("artist_mbid"), match=round(float(r.get("score") or 0) / top, 4))
            for r in rows[:MAX_SIMILAR]
        ]

    async def popularity(self, mbids: list[str]) -> dict[str, tuple[int | None, int | None]]:
        """mbid -> (listeners, listens) across all ListenBrainz users; batched, up to a few hundred ids."""
        out: dict[str, tuple[int | None, int | None]] = {}
        for i in range(0, len(mbids), 200):
            resp = await self.http.post(
                self.name, POPULARITY_URL, json={"artist_mbids": mbids[i:i + 200]}, min_interval_s=LB_INTERVAL_S
            )
            for row in _json(self.name, resp) or []:
                if isinstance(row, dict) and row.get("artist_mbid"):
                    out[row["artist_mbid"]] = (row.get("total_user_count"), row.get("total_listen_count"))
        return out

    async def _ask(self, url: str, **params: Any) -> Any:
        """The answer of a lookup. Now and then ListenBrainz says 200 with something unreadable: once more."""
        for last in (False, True):
            resp = await self.http.get(self.name, url, params=params, min_interval_s=LB_INTERVAL_S)
            try:
                return _json(self.name, resp)
            except ProviderError:
                if last or resp.is_error:
                    raise
        return None  # pragma: no cover

    async def artists_with_tag(self, tag: str, mbids: list[str]) -> list[dict]:
        """Which of these artists carry the genre. Each: mbid, name, share (votes for this tag
        relative to the artist's strongest tag, 0..1)."""
        out = []
        for i in range(0, len(mbids), METADATA_BATCH):
            for a in await self._ask(
                ARTIST_METADATA_URL, artist_mbids=",".join(mbids[i:i + METADATA_BATCH]), inc="tag"
            ) or []:
                votes = {t["tag"].lower(): t.get("count") or 0 for t in (a.get("tag") or {}).get("artist") or []}
                if votes.get(tag, 0) > 0:
                    out.append({"mbid": a["artist_mbid"], "name": a["name"], "share": votes[tag] / max(votes.values())})
        return out

    async def tag_radio_artists(self, tag: str) -> list[str]:
        """Artist ids behind a selection of recordings with this tag, obscure to well known. The tag may
        belong to a single song or album, so check the artists with artists_with_tag()."""
        songs = await self._ask(
            TAG_RADIO_URL, tag=tag, operator="OR", pop_begin=10, pop_end=100, count=TAG_RADIO_RECORDINGS)
        ids = [r["recording_mbid"] for r in songs or [] if r.get("recording_mbid")]
        found: dict[str, None] = {}
        answers = await asyncio.gather(*(
            self._ask(RECORDING_METADATA_URL, recording_mbids=",".join(ids[i:i + METADATA_BATCH]), inc="artist")
            for i in range(0, len(ids), METADATA_BATCH)))
        for answer in answers:
            for rec in (answer or {}).values():
                for a in ((rec.get("artist") or {}).get("artists") or [])[:1]:
                    found[a["artist_mbid"]] = None
        return list(found)

    async def _tags(self, mbid: str) -> list[TagResult]:
        resp = await self.http.get(
            "musicbrainz", MB_ARTIST_URL.format(mbid=mbid), params={"inc": "genres+tags+url-rels", "fmt": "json"},
            min_interval_s=MB_INTERVAL_S,
        )
        if resp.status_code == 404:
            return []
        data = _json("musicbrainz", resp)
        # genres are a curated subset of tags; free tags only when nobody voted for a genre
        votes = data.get("genres") or data.get("tags") or []
        votes = sorted((v for v in votes if (v.get("count") or 0) > 0), key=lambda v: -v["count"])
        tags = [TagResult(name=v["name"].lower(), weight=int(v["count"])) for v in votes[:MAX_TAGS]]
        if len(tags) < MIN_TAGS:
            # few votes on MusicBrainz (Sophie Hunger: just "pop"): add the genres Wikidata lists
            qid = next((
                r["url"]["resource"].rstrip("/").rsplit("/", 1)[-1]
                for r in data.get("relations") or []
                if r.get("type") == "wikidata" and isinstance(r.get("url"), dict) and r["url"].get("resource")
            ), None)
            if qid:
                try:
                    extra = await self._wikidata_genres(qid)
                except ProviderError:
                    extra = []
                known = {t.name for t in tags}
                tags += [TagResult(name=g, weight=1) for g in extra if g not in known][:MAX_TAGS - len(tags)]
        return tags

    async def _wikidata_genres(self, qid: str) -> list[str]:
        """Genres (P136) of a Wikidata item, English labels in our tag style ("folk music" -> "folk")."""
        resp = await self.http.get(
            "wikidata", WIKIDATA_API, params={"action": "wbgetentities", "ids": qid, "props": "claims", "format": "json"},
            min_interval_s=WD_INTERVAL_S,
        )
        claims = (_json("wikidata", resp).get("entities", {}).get(qid) or {}).get("claims") or {}
        ids = [
            c["mainsnak"]["datavalue"]["value"]["id"]
            for c in claims.get("P136") or []
            if (c.get("mainsnak") or {}).get("datavalue", {}).get("value", {}).get("id")
        ][:MAX_TAGS]
        if not ids:
            return []
        resp = await self.http.get(
            "wikidata", WIKIDATA_API,
            params={"action": "wbgetentities", "ids": "|".join(ids), "props": "labels", "languages": "en", "format": "json"},
            min_interval_s=WD_INTERVAL_S,
        )
        entities = _json("wikidata", resp).get("entities", {})
        out: list[str] = []
        for i in ids:
            label = ((entities.get(i) or {}).get("labels", {}).get("en") or {}).get("value")
            if label:
                name = genre_tag(label)
                if name and name not in out:
                    out.append(name)
        return out


def _json(provider: str, resp: Any) -> Any:
    if resp.is_error:
        raise ProviderError(provider, f"HTTP {resp.status_code} for {resp.request.url}")
    try:
        return resp.json()
    except ValueError as exc:
        raise ProviderError(provider, f"non-JSON response (HTTP {resp.status_code})") from exc
