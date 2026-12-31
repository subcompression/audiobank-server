"""Home page: recently played (own history), new releases by library artists and
recommendations (ListenBrainz similar artists you don't have yet).

"Recently added" and "rediscover" come straight from LMS (/api/lms/albums?sort=new|random).
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import timedelta

from fastapi import APIRouter, Query, Request
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.podcasts import image as podcast_image
from app.db.models import (
    Album,
    Artist,
    ArtistBio,
    ArtistSimilar,
    ArtistTag,
    NewRelease,
    PlayHistory,
    PodcastEpisode,
    PodcastFeed,
)
from app.providers.base import ProviderError
from app.providers.matching import normalize
from app.services.audiobooks import not_in_albums
from app.services.enrichment import as_utc, now_utc

router = APIRouter(tags=["home"])
log = logging.getLogger(__name__)
DISCOVER_POOL = 300  # candidates whose popularity is looked up before the final ranking
# ListenBrainz users at which a recommendation starts to count noticeably less. ListenBrainz is
# mostly indie listeners (chart pop has 20-30k users there, Radiohead 460k), hence low.
POPULARITY_PIVOT = 5_000
DISCOVER_MAX_USERS = 60_000  # above this a name is left out entirely while enough others remain
PLAYED_DAYS = 365  # your artists' plays in this window make their recommendations count more

HISTORY_SCAN = 400  # titles read at once from the history …
HISTORY_PAGES = 20  # … at most this many times, until enough different albums are found
RELEASE_WINDOW_DAYS = 61  # released in the last two months, plus everything announced
DISCOVER_MIN_LINKS = 2  # recommended by at least two of your artists


_ARTICLE_SUFFIX = re.compile(r"^(.*) (the|die)$")


def name_key(name: str) -> str:
    """"Rolling Stones, The" (LMS sort style) and "The Rolling Stones" are the same band."""
    key = normalize(name)
    if m := _ARTICLE_SUFFIX.match(key):
        key = m.group(1)
    return key.removeprefix("the ").removeprefix("die ")


def popularity_weight(listeners: int | None) -> float:
    """Damp household names: half of any library points to The Beatles, which is no discovery.
    ListenBrainz listeners 1k -> 0.91, 5k -> 0.71, 25k -> 0.41, 100k -> 0.22, 500k -> 0.10 (tiny
    artists are not boosted, so two weak links to an unknown never beat a strong shared neighbour)."""
    if not listeners:
        return 1.0
    return math.sqrt(POPULARITY_PIVOT / (listeners + POPULARITY_PIVOT))


async def discover_artists(
    session: AsyncSession, limit: int, popularity: Callable[[list[str]], Awaitable[dict]] | None = None,
    books: set[int] = frozenset(),
) -> tuple[list[dict], int]:
    """Artists you don't have yet, ranked by how many of your artists point to them (ListenBrainz).

    Each library artist contributes its similar-artist scores (0..1); summing them favours
    names that several of your artists share over the one-off famous neighbour of a single band.
    Very popular names are damped (popularity_weight). Returns (items, library artists analysed).
    """
    library = (
        await session.execute(select(Artist.id, Artist.name, Artist.mbid).where(Artist.in_library.is_(True)))
    ).all()
    own_names = {name_key(name) for _, name, _ in library}
    own_mbids = {mbid for _, _, mbid in library if mbid}
    names_by_id = {aid: name for aid, name, _ in library}

    rows = (
        await session.execute(
            select(ArtistSimilar.artist_id, ArtistSimilar.similar_name, ArtistSimilar.similar_mbid,
                   ArtistSimilar.match)
            .join(Artist, Artist.id == ArtistSimilar.artist_id)
            .where(Artist.in_library.is_(True), ArtistSimilar.source == "listenbrainz")
        )
    ).all()
    based_on = len({r.artist_id for r in rows})
    # what you actually listen to says more about your taste than what merely sits in the library
    since = now_utc() - timedelta(days=PLAYED_DAYS)
    plays = Counter(
        name_key(n) for n in (await session.scalars(
            select(PlayHistory.artist).where(PlayHistory.played_at >= since, PlayHistory.artist.is_not(None),
                                             not_in_albums(books))
        )).all() if n
    )
    taste = {aid: 1.0 + math.log1p(plays.get(name_key(name), 0)) for aid, name, _ in library}
    candidates: dict[str, dict] = {}
    for source_id, name, mbid, match in rows:
        if (mbid and mbid in own_mbids) or name_key(name) in own_names:
            continue
        c = candidates.setdefault(mbid or name_key(name),
                                  {"name": name, "mbid": mbid, "score": 0.0, "taste": 0.0, "because": []})
        c["score"] += match
        c["taste"] += match * taste.get(source_id, 1.0)
        c["because"].append((match * taste.get(source_id, 1.0), source_id))

    pool = sorted(
        (c for c in candidates.values() if len(c["because"]) >= DISCOVER_MIN_LINKS),
        key=lambda c: (-c["taste"], c["name"].lower()),
    )[:DISCOVER_POOL]
    listeners: dict = {}
    if popularity and pool:
        try:
            listeners = await popularity([c["mbid"] for c in pool if c["mbid"]])
        except ProviderError as exc:  # rank without damping rather than show nothing
            log.info("popularity lookup failed: %r", exc)
    for c in pool:
        c["listeners"] = (listeners.get(c["mbid"]) or (None, None))[0]
        c["rank"] = c["taste"] * popularity_weight(c["listeners"]) ** 2
    smaller = [c for c in pool if (c["listeners"] or 0) <= DISCOVER_MAX_USERS]
    if len(smaller) >= min(limit, len(pool)):
        pool = smaller
    ranked = sorted(pool, key=lambda c: (-c["rank"], c["name"].lower()))[:limit]
    items = []
    for c in ranked:
        because = sorted(c["because"], key=lambda b: -b[0])
        items.append({
            "name": c["name"], "mbid": c["mbid"], "score": round(c["score"], 3),
            "listeners": c["listeners"], "links": len(because),
            "because": [{"id": aid, "name": names_by_id[aid]} for _, aid in because[:3]],
        })
    return items, based_on


GENRE_MIN_ARTISTS = 3  # a genre stands for at least this many of your artists
GENRE_LIBRARY_WEIGHT = 0.25  # an artist you own but haven't played lately still says something
GENRE_OVERLAP = 0.6  # a genre whose top artists are mostly those of one already shown is left out
GENRE_TOP_ARTISTS = 5
GENRE_MAX_SHARE = 0.06  # a tag on more than this share of the library is an umbrella, not a genre of yours


async def genres_for_you(session: AsyncSession, limit: int, books: set[int] = frozenset()) -> list[dict]:
    """The genres you listen to most, specific ones first: each of your artists' tags counts by
    how much you played the artist this year (owning it counts a little), and tags that half the
    library carries ("rock", "singer-songwriter") are weighed down by how common they are.
    Each genre comes with a photo of its most-played artist (each photo used once)."""
    library = (await session.execute(
        select(Artist.id, Artist.name).where(Artist.in_library.is_(True))
    )).all()
    if not library:
        return []
    since = now_utc() - timedelta(days=PLAYED_DAYS)
    plays = Counter(
        name_key(n) for n in (await session.scalars(
            select(PlayHistory.artist).where(PlayHistory.played_at >= since, PlayHistory.artist.is_not(None),
                                             not_in_albums(books))
        )).all() if n
    )
    tags: dict[int, list[tuple[str, int]]] = {}
    for aid, tag, weight in (await session.execute(
        select(ArtistTag.artist_id, ArtistTag.tag, ArtistTag.weight)
        .join(Artist, Artist.id == ArtistTag.artist_id).where(Artist.in_library.is_(True))
    )).all():
        tags.setdefault(aid, []).append((tag.strip().lower(), weight or 0))
    with_image = set((await session.scalars(
        select(ArtistBio.artist_id).where(ArtistBio.image_url.is_not(None))
    )).all())

    df: Counter[str] = Counter()
    score: Counter[str] = Counter()
    members: dict[str, list[tuple[float, int, str]]] = {}
    for aid, name in library:
        own = tags.get(aid)
        if not own:
            continue
        played = plays.get(name_key(name), 0)
        strength = GENRE_LIBRARY_WEIGHT + math.log1p(played)
        top = max(w for _, w in own) or 1
        for tag in {t for t, _ in own}:
            df[tag] += 1
        for tag, weight in own:
            share = strength * max(weight, 1) / top
            score[tag] += share
            members.setdefault(tag, []).append((share, aid, name))

    n = len(library)
    usable = [t for t in score if df[t] >= GENRE_MIN_ARTISTS and df[t] < n]
    # umbrella tags ("rock", "jazz", "singer-songwriter") say nothing about you: left out while enough remain
    narrow = [t for t in usable if df[t] <= n * GENRE_MAX_SHARE]
    if len(narrow) >= limit:
        usable = narrow
    ranked = sorted(usable, key=lambda t: (-score[t] * math.log(n / df[t]) ** 2, t))
    out: list[dict] = []
    used_images: set[int] = set()
    shown_sets: list[set[int]] = []
    for tag in ranked:
        best = sorted(members[tag], key=lambda m: (-m[0], m[2].lower()))
        top_ids = {aid for _, aid, _ in best[:GENRE_TOP_ARTISTS]}
        if any(len(top_ids & s) >= GENRE_OVERLAP * len(top_ids) for s in shown_sets):
            continue
        image = next((aid for _, aid, _ in best if aid in with_image and aid not in used_images), None)
        if image is not None:
            used_images.add(image)
        shown_sets.append(top_ids)
        out.append({
            "tag": tag, "artists": df[tag], "image_artist_id": image,
            "top": [{"id": aid, "name": name} for _, aid, name in best[:3]],
        })
        if len(out) >= limit:
            break
    return out


@router.get("/api/home/genres")
async def home_genres(request: Request, limit: int = Query(8, ge=1, le=24)) -> list[dict]:
    books = await request.app.state.audiobooks.album_ids()
    async with request.app.state.db_sessionmaker() as session:
        return await genres_for_you(session, limit, books)


STREAM_SCHEMES = {"tidal": "tidal", "qobuz": "qobuz", "spotify": "spotify", "deezer": "deezer"}


def play_source(p: PlayHistory) -> str:
    """Where a play came from: local file, a streaming service (by the track URL's scheme), or a
    web stream – podcast or radio (told apart in _mark_podcasts). Old plays have no URL: a stream
    with an album was TIDAL, one without is a web stream."""
    if not p.remote:
        return "local"
    if p.url:
        scheme = p.url.split(":", 1)[0].lower()
        if scheme in STREAM_SCHEMES:
            return STREAM_SCHEMES[scheme]
        return "radio" if scheme in ("http", "https") else "stream"
    return "tidal" if p.album else "radio"


async def _mark_podcasts(session: AsyncSession, items: list[dict], preview_plays: dict[str, dict]) -> None:
    """Web streams that are podcast episodes: shown as the episode with its podcast's cover and link.
    Matched by the stream URL (subscribed episodes, then episodes played from a preview); older plays
    (no URL yet) by title – LMS shows "Folge aus Podcast"."""
    streams = [i for i in items if i["source"] == "radio"]
    urls = {i["_url"] for i in streams if i["_url"]}
    titles = {t for i in streams if not i["_url"] and i["title"] for t in (i["title"], i["title"].rsplit(" aus ", 1)[0])}
    if urls or titles:
        rows = (await session.execute(
            select(PodcastEpisode, PodcastFeed).join(PodcastFeed, PodcastFeed.id == PodcastEpisode.feed_id)
            .where(PodcastEpisode.audio_url.in_(urls) | PodcastEpisode.title.in_(titles))
        )).all()
        by_url = {ep.audio_url: (ep, feed) for ep, feed in rows}
        by_title = {ep.title: (ep, feed) for ep, feed in rows}
        for i in streams:
            hit = by_url.get(i["_url"]) if i["_url"] else (
                by_title.get(i["title"] or "") or by_title.get((i["title"] or "").rsplit(" aus ", 1)[0]))
            if hit:
                ep, feed = hit
                i["source"] = "podcast"
                i["podcast"] = {"feed_id": feed.id, "feed_url": feed.feed_url, "feed_title": feed.title,
                                "episode": ep.title, "image": podcast_image(ep.image_url or feed.image_url),
                                "image_url": ep.image_url or feed.image_url}
            elif seen := preview_plays.get(i["_url"] or ""):
                i["source"] = "podcast"
                i["podcast"] = {"feed_id": None, "feed_url": seen["feed_url"], "feed_title": seen["feed_title"],
                                "episode": seen["episode"], "image": podcast_image(seen.get("image_url")),
                                "image_url": seen.get("image_url")}
    for i in items:
        del i["_url"]


GONE_LOOKUP_S = 4.0


async def _mark_gone_podcasts(items: list[dict], pods) -> None:
    """Old plays of podcasts you no longer subscribe to: LMS called them "Folge aus Podcast" and
    their picture is gone from its cache. The podcast is looked up by name in the directory
    (remembered, so this costs a request only the first time)."""
    gone = [i for i in items if i["source"] == "radio" and " aus " in (i["title"] or "")]

    async def lookup(i: dict) -> None:
        episode, name = i["title"].rsplit(" aus ", 1)
        try:
            found = await asyncio.wait_for(pods.podcast_by_name(name.strip()), GONE_LOOKUP_S)
        except TimeoutError:
            return
        if found:
            i["source"] = "podcast"
            i["podcast"] = {"feed_id": None, "feed_url": found["feed_url"], "feed_title": found["title"],
                            "episode": episode.strip(), "image": podcast_image(found["image_url"]),
                            "image_url": found["image_url"]}

    await asyncio.gather(*(lookup(i) for i in gone))


async def _recent_plays(session: AsyncSession, request: Request, limit: int) -> list[dict]:
    """The last `limit` different albums (or titles without one) that were played, newest first."""
    seen: set = set()
    items: list[dict] = []
    for page in range(HISTORY_PAGES):
        plays = (
            await session.scalars(
                select(PlayHistory).order_by(PlayHistory.played_at.desc(), PlayHistory.id.desc())
                .offset(page * HISTORY_SCAN).limit(HISTORY_SCAN)
            )
        ).all()
        for p in plays:
            key = p.album_id or (p.album or p.title or "", p.artist or "")
            if key in seen:
                continue
            seen.add(key)
            items.append({
                "album": p.album, "artist": p.artist, "title": p.title,
                "played_at": as_utc(p.played_at).isoformat(), "player_id": p.player_id,
                "album_id": p.album_id, "lms_album_id": p.lms_album_id,
                "coverid": p.coverid, "artwork_url": p.artwork_url, "remote": p.remote,
                "source": play_source(p), "podcast": None, "_url": p.url,
            })
            if len(items) >= limit:
                break
        if len(items) >= limit or len(plays) < HISTORY_SCAN:
            break
    pods = getattr(request.app.state, "podcasts", None)
    await _mark_podcasts(session, items, pods.preview_plays if pods else {})
    if pods:
        await _mark_gone_podcasts(items, pods)
    return items


@router.get("/api/home/recent")
async def recent_plays(request: Request, limit: int = Query(80, ge=1, le=200)) -> list[dict]:
    """"Letzte Aktivität" in full: what was played last, one entry per album."""
    async with request.app.state.db_sessionmaker() as session:
        return await _recent_plays(session, request, limit)


@router.get("/api/home")
async def home(
    request: Request,
    recent: int = Query(16, ge=1, le=60),
    releases: int = Query(150, ge=1, le=300),
    discover: int = Query(24, ge=1, le=100),
) -> dict:
    books = await request.app.state.audiobooks.album_ids()
    async with request.app.state.db_sessionmaker() as session:
        recent_items = await _recent_plays(session, request, recent)

        today = now_utc().date()
        since = (today - timedelta(days=RELEASE_WINDOW_DAYS)).isoformat()
        owned = exists().where(
            Album.mbid_release_group == NewRelease.release_group_mbid, Album.in_library.is_(True)
        )
        rows = (
            await session.execute(
                select(NewRelease, Artist)
                .join(Artist, Artist.id == NewRelease.artist_id)
                .where(NewRelease.release_date >= since[:4], ~owned)
                .order_by(NewRelease.release_date.desc())
            )
        ).all()
        release_items = [
            {
                "release_group_mbid": r.release_group_mbid, "title": r.title, "artist_credit": r.artist_credit,
                "artist": {"id": a.id, "name": a.name}, "date": r.release_date,
                "primary_type": r.primary_type,
                "secondary_types": [t for t in r.secondary_types.split(",") if t],
                "upcoming": r.release_date > today.isoformat(),
            }
            for r, a in rows
            if r.release_date >= since[: len(r.release_date)]
        ]
        # announced ones first (soonest first), then what came out, newest first
        release_items = (
            sorted((r for r in release_items if r["upcoming"]), key=lambda r: r["date"])
            + [r for r in release_items if not r["upcoming"]]
        )[:releases]
        tracked = await session.scalar(
            select(func.count(Artist.id)).where(Artist.in_library.is_(True), Artist.mbid.is_not(None))
        )

        context = request.app.state.providers.context
        discover_items, based_on = await discover_artists(
            session, discover, getattr(context, "cached_popularity", None), books
        )

    svc = getattr(request.app.state, "releases", None)
    return {
        "recent": recent_items,
        "releases": release_items,
        "discover": discover_items,
        "discover_info": {"artists_analysed": based_on},
        "releases_info": {
            "artists_tracked": tracked,
            "last_run": svc.last_run.isoformat() if svc and svc.last_run else None,
        },
    }


@router.get("/api/home/concerts")
async def concerts(request: Request) -> dict:
    """Upcoming concerts of your artists: near you first, then elsewhere in Germany."""
    service = getattr(request.app.state, "concerts", None)
    if service is None:
        return {"configured": False, "near": [], "germany": []}
    return service.view()


@router.get("/api/home/bandcamp")
async def bandcamp(request: Request) -> dict:
    """New releases of the artists and labels you follow on Bandcamp (off: no account in the Lyrion plugin)."""
    try:
        return await request.app.state.bandcamp.view()
    except Exception:  # an extra row must not trouble the home page
        log.info("bandcamp: not readable", exc_info=True)
        return {"status": "off", "items": []}
