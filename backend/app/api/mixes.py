"""Daily mixes and the daily pick, both from your own listening.

* A mix starts from an artist you played a lot lately and adds the artists in your library that
  are similar to it (ListenBrainz/MusicBrainz similarity, both directions). Which artists get a mix
  changes every day; the tracks are your own files, drawn per artist and interleaved, so the same
  day gives the same mix.
* The daily pick ("Weil du … gehört hast") takes one of those artists and shows what goes with it:
  its new releases, then similar artists – the ones you don't have yet first. Which artists were shown
  is kept, so that every day brings another one.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from typing import Literal, TypeVar

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AppState, Artist, ArtistSimilar, NewRelease, PlayHistory
from app.deps import LMS, PlayerId
from app.lms.models import Track
from app.providers.base import ProviderError
from app.services.artist_groups import artist_key
from app.services.audiobooks import not_in_albums
from app.services.enrichment import now_utc
from app.services.favorites import Hearts

router = APIRouter(tags=["mixes"])

RECENT_DAYS = 90
SEED_POOL = 15  # the most-played artists a day's mixes are drawn from
MIX_COUNT = 6
MIX_ARTISTS = 8  # the seed and up to seven similar ones
MIX_MIN_ARTISTS = 3
MIX_TRACKS = 50
PICK_ITEMS = 12
HUB_LISTED = 60  # named as similar by more of your artists than this: a mainstream hub, a poor start
PICK_POOL = 40  # fresh artists whose popularity is looked up before the final ranking
# ListenBrainz is used mostly by indie listeners: chart pop has only 20-30k users there, so the
# daily pick damps far earlier than "Entdecken" does
PICK_PIVOT = 5_000
CHART_WEIGHT = 0.5  # = 15k ListenBrainz users: above it a name is left out while enough others remain
PICK_MIN_SMALL = 6
NICHE_SHARE = 0.92  # the day's artist is drawn from those within this share of the least chart-like pick
PICK_REST_DAYS = 10  # an artist shown comes back after this many days, sooner only if no other is left
SHOWN_KEY = "daily_pick_shown"  # in app_state: {day: artist name}

Popularity = Callable[[list[str]], Awaitable[dict]]
log = logging.getLogger(__name__)

T = TypeVar("T")


def _today() -> str:
    return now_utc().date().isoformat()


async def _seed_pool(session: AsyncSession, *, library_only: bool = True,
                     books: set[int] = frozenset()) -> list[Artist]:
    """Artists you played most in the last months, most played first. Mixes need your own files
    (library_only); the daily pick works for anything you listened to, streamed ones included."""
    since = now_utc() - timedelta(days=RECENT_DAYS)
    names = Counter(
        n.strip().casefold()
        for n in (await session.scalars(
            select(PlayHistory.artist).where(PlayHistory.played_at >= since, PlayHistory.artist.is_not(None),
                                             not_in_albums(books))
        )).all()
        if n and n.strip()
    )
    if not names:
        return []
    top = [n for n, _ in names.most_common(SEED_POOL * 3)]
    query = select(Artist).where(func.lower(Artist.name).in_(top))
    if library_only:
        query = query.where(Artist.in_library.is_(True), Artist.lms_contributor_id.is_not(None))
    rows = (await session.scalars(query)).all()
    by_name: dict[str, Artist] = {}
    for a in sorted(rows, key=lambda a: (not a.in_library, a.mbid is None)):  # the enriched row first
        by_name.setdefault(a.name.casefold(), a)
    return [by_name[n] for n in top if n in by_name][:SEED_POOL]


async def _similar(session: AsyncSession, seed: Artist, *, in_library: bool | None) -> list[tuple[ArtistSimilar, Artist | None]]:
    """Similar artists of the seed, best match first (also those that name the seed as similar)."""
    rows = (await session.execute(
        select(ArtistSimilar, Artist)
        .outerjoin(Artist, Artist.id == ArtistSimilar.similar_artist_id)
        .where(ArtistSimilar.artist_id == seed.id)
        .order_by(ArtistSimilar.match.desc())
    )).all()
    back = (await session.execute(
        select(ArtistSimilar, Artist)
        .join(Artist, Artist.id == ArtistSimilar.artist_id)
        .where(ArtistSimilar.similar_artist_id == seed.id)
        .order_by(ArtistSimilar.match.desc())
    )).all()
    seen = {seed.id}
    seen_names = {seed.name.casefold()}
    out = []
    for sim, art in [*rows, *back]:
        name = (art.name if art else sim.similar_name).casefold()
        if (art and art.id in seen) or name in seen_names:
            continue
        if in_library is not None and bool(art and art.in_library and art.lms_contributor_id) != in_library:
            continue
        if art:
            seen.add(art.id)
        seen_names.add(name)
        out.append((sim, art))
    return out


async def mix_artists(session: AsyncSession, seed: Artist) -> list[Artist]:
    similar = await _similar(session, seed, in_library=True)
    return [seed, *(a for _, a in similar if a is not None)][:MIX_ARTISTS]


def _ref(a: Artist) -> dict:
    return {"id": a.id, "name": a.name, "mbid": a.mbid}


async def _todays_mixes(session: AsyncSession, day: str, books: set[int] = frozenset()) -> list[dict]:
    pool = await _seed_pool(session, books=books)
    rng = random.Random(f"mixes-{day}")
    order = sorted(pool, key=lambda a: rng.random() / (1 + pool.index(a) * 0.15), reverse=True)
    out: list[dict] = []
    for seed in order:
        members = await mix_artists(session, seed)
        if len(members) >= MIX_MIN_ARTISTS:
            out.append({"number": len(out) + 1, "seed": _ref(seed), "artists": [_ref(a) for a in members]})
        if len(out) >= MIX_COUNT:
            break
    return out


async def _shown(session: AsyncSession) -> dict[str, str]:
    """Which artist the daily pick showed on which of the last days."""
    row = await session.get(AppState, SHOWN_KEY)
    return json.loads(row.value) if row else {}


async def _remember_shown(session: AsyncSession, shown: dict[str, str]) -> None:
    value = json.dumps({d: shown[d] for d in sorted(shown)[-PICK_REST_DAYS - 1:]}, ensure_ascii=False)
    row = insert(AppState).values(key=SHOWN_KEY, value=value)  # two pages may open at the same moment
    await session.execute(row.on_conflict_do_update(index_elements=[AppState.key], set_={"value": value}))
    await session.commit()


@router.get("/api/mixes")
async def mixes(request: Request) -> dict:
    day = _today()
    books = await request.app.state.audiobooks.album_ids()
    async with request.app.state.db_sessionmaker() as session:
        out = await _todays_mixes(session, day, books)
        picked: dict[str, dict] | None = getattr(request.app.state, "daily_pick", None)
        if picked is None:
            picked = request.app.state.daily_pick = {}
        daily = picked.get(day)
        if daily is None:
            popularity = getattr(request.app.state.providers.context, "cached_popularity", None)
            pool = await _seed_pool(session, library_only=False, books=books)
            shown = await _shown(session)
            daily, complete = await _daily_pick(session, pool, day, popularity, shown)
            if daily is not None and shown.get(day) != daily["artist"]["name"]:
                await _remember_shown(session, {**shown, day: daily["artist"]["name"]})
            if complete and daily is not None:  # the day's pick stays; one made with gaps is made again
                picked.clear()
                picked[day] = daily
    return {"date": day, "mixes": out, "daily": daily}


async def draw_tracks(lms, members: list[Artist], rng: random.Random, books: set[int] = frozenset(),
                      hearts: Hearts | None = None, *, only: set[int] | None = None) -> list[Track]:
    """Tracks of these artists from the library, interleaved; no audiobooks. Music with a heart comes
    up more often; without hearts every artist gets the same share.
    `only`: nothing but these albums."""
    hearts = hearts or Hearts()
    per_artist = await asyncio.gather(*(lms.artist_tracks(a.lms_contributor_id) for a in members if a.lms_contributor_id))
    pools: list[list[tuple[Track, float]]] = []
    for tracks in per_artist:
        if pool := [(t, hearts.weight(t)) for t in tracks
                    if t.album_id not in books and (only is None or t.album_id in only)]:
            pools.append(pool)
    # an artist with many hearts gets up to twice the usual share
    shares = [min(2.0, sum(w for _, w in pool) / len(pool)) for pool in pools]
    picks = []
    for pool, share in zip(pools, shares, strict=True):
        quota = math.ceil(MIX_TRACKS * share / sum(shares))
        # weighted draw without repeats: the heavier a title, the closer its number is to 1
        order = sorted(((rng.random() ** (1 / w), i) for i, (_, w) in enumerate(pool)), reverse=True)
        picks.append([pool[i][0] for _, i in order[:quota]])
    return spread(picks)[:MIX_TRACKS]


async def _mix(request: Request, lms, seed_id: int) -> tuple[dict, list[Track]]:
    """One mix with its tracks: drawn per artist and interleaved; the same day gives the same mix."""
    day = _today()
    books = await request.app.state.audiobooks.album_ids()
    async with request.app.state.db_sessionmaker() as session:
        seed = await session.get(Artist, seed_id)
        if seed is None or not seed.lms_contributor_id:
            raise HTTPException(404, "Diesen Mix gibt es nicht")
        members = await mix_artists(session, seed)
        number = next((m["number"] for m in await _todays_mixes(session, day, books) if m["seed"]["id"] == seed.id), None)
    # the hearts of the day's first look: a heart given on the mix's own page must not reshuffle it
    kept_day, hearts = getattr(request.app.state, "mix_hearts", (None, None))
    if kept_day != day:
        hearts = await request.app.state.favorites.hearts()
    tracks = await draw_tracks(lms, members, random.Random(f"mix-{day}-{seed.id}"), books, hearts)
    request.app.state.mix_hearts = (day, hearts)
    info = {"date": day, "number": number, "seed": _ref(seed), "artists": [_ref(a) for a in members]}
    return info, tracks


@router.get("/api/mixes/{seed_id}")
async def mix_detail(seed_id: int, request: Request, lms: LMS) -> dict:
    info, tracks = await _mix(request, lms, seed_id)
    return {**info, "tracks": [t.model_dump() for t in tracks],
            "duration": sum(t.duration or 0 for t in tracks)}


class _Graph:
    """All similar-artist links at once (a few ten thousand rows), for the daily pick's ranking."""

    def __init__(self, links: list[tuple[int, str, str | None, int | None, float]], library: set[int],
                 names: dict[int, str]) -> None:
        self.library = library
        self.names = names
        self.forward: dict[int, list[tuple[str, str | None, int | None, float]]] = defaultdict(list)
        self.back: dict[int, list[tuple[int, float]]] = defaultdict(list)
        self.listed = Counter()  # how many artists name X as similar: high = a mainstream hub
        for artist_id, name, mbid, similar_id, match in links:
            self.forward[artist_id].append((name, mbid, similar_id, match))
            if similar_id is not None:
                self.back[similar_id].append((artist_id, match))
            self.listed[name.casefold()] += 1
        self.library_names = {names[i].casefold() for i in library if i in names}

    @classmethod
    async def load(cls, session: AsyncSession) -> _Graph:
        links = (await session.execute(select(
            ArtistSimilar.artist_id, ArtistSimilar.similar_name, ArtistSimilar.similar_mbid,
            ArtistSimilar.similar_artist_id, ArtistSimilar.match))).all()
        rows = (await session.execute(select(Artist.id, Artist.name, Artist.in_library, Artist.lms_contributor_id))).all()
        names = {i: n for i, n, _, _ in rows}
        library = {i for i, _, lib, lms in rows if lib and lms}
        return cls([tuple(r) for r in links], library, names)

    def is_hub(self, artist: Artist) -> bool:
        return self.listed[artist.name.casefold()] > HUB_LISTED

    def fresh(self, seed: Artist) -> list[dict]:
        """Artists you don't have, reached from the seed and from its neighbours in your library
        (ListenBrainz' list for one artist alone leans to the most popular names). Each path counts
        with its similarity; names that half your library points to are weighed down."""
        hood: dict[int, float] = {}
        for _, _, sid, m in self.forward[seed.id]:
            if sid in self.library:
                hood[sid] = max(hood.get(sid, 0.0), m)
        for aid, m in self.back[seed.id]:
            if aid in self.library:
                hood[aid] = max(hood.get(aid, 0.0), m)
        score: dict[str, float] = defaultdict(float)
        via: dict[str, list[str]] = defaultdict(list)
        info: dict[str, tuple[str, str | None, int | None]] = {}
        skip = self.library_names | {seed.name.casefold()}

        def add(name: str, mbid: str | None, sid: int | None, weight: float, through: str) -> None:
            key = name.casefold()
            if key in skip:
                return
            score[key] += weight / (1 + self.listed[key]) ** 0.7
            if through not in via[key]:
                via[key].append(through)
            info.setdefault(key, (name, mbid, sid))

        for name, mbid, sid, m in self.forward[seed.id]:
            add(name, mbid, sid, m, seed.name)
        for hid, hm in hood.items():
            for name, mbid, sid, m in self.forward[hid]:
                add(name, mbid, sid, m * hm * 0.8, self.names.get(hid, ""))
        best = sorted(score, key=lambda k: score[k], reverse=True)
        return [{"kind": "artist", "id": info[k][2], "name": info[k][0], "mbid": info[k][1],
                 "in_library": False, "via": via[k][:2], "score": score[k]} for k in best]


async def _ranked(graph: _Graph, seed: Artist, popularity: Popularity | None) -> tuple[list[dict], float, bool]:
    """The seed's fresh artists with very popular names damped (as in "Entdecken"), and how
    far from the charts the result is (mean damping; 1 = only small artists)."""
    pool = graph.fresh(seed)[:PICK_POOL]
    listeners: dict = {}
    known = True
    if popularity and pool:
        try:
            listeners = await popularity([c["mbid"] for c in pool if c["mbid"]])
        except ProviderError as exc:  # popularity is a refinement; the links alone still work
            log.info("popularity lookup failed: %r", exc)
            known = False
    for c in pool:
        users = (listeners.get(c["mbid"]) or (None, None))[0] if c["mbid"] else None
        c["weight"] = math.sqrt(PICK_PIVOT / (users + PICK_PIVOT)) if users else 1.0
    pool.sort(key=lambda c: c["score"] * c["weight"] ** 2, reverse=True)
    smaller = [c for c in pool if c["weight"] >= CHART_WEIGHT]
    top = (smaller if len(smaller) >= PICK_MIN_SMALL else pool)[:PICK_ITEMS]
    # without numbers nothing is known about the charts: such a pick only comes when no other has them
    niche = sum(c["weight"] for c in top) / len(top) if top and known else 0.0
    for c in pool:
        c.pop("score", None)
        c.pop("weight", None)
    return top, niche, known


async def _daily_pick(session: AsyncSession, pool: list[Artist], day: str,
                      popularity: Popularity | None = None,
                      shown: dict[str, str] | None = None) -> tuple[dict | None, bool]:
    """The day's pick, and whether all popularity numbers were there for it. `shown`: the artists of
    the last days; the one already shown today stays, the others rest."""
    if not pool:
        return None, True
    candidates = list(pool)
    random.Random(f"pick-{day}").shuffle(candidates)
    graph = await _Graph.load(session)
    # artists everybody's lists point to (Radiohead, Coldplay …) only give mainstream names: last
    candidates.sort(key=graph.is_hub)
    since = (now_utc().date() - timedelta(days=120)).isoformat()
    picks: list[tuple[float, bool, dict]] = []
    complete = True
    for seed in candidates:
        items: list[dict] = []
        releases = (await session.scalars(
            select(NewRelease).where(NewRelease.artist_id == seed.id, NewRelease.release_date >= since[:4])
            .order_by(NewRelease.release_date.desc()).limit(3)
        )).all()
        for r in releases:
            if r.release_date >= since[: len(r.release_date)]:
                items.append({"kind": "release", "title": r.title, "artist": r.artist_credit or seed.name,
                              "mbid": r.release_group_mbid, "date": r.release_date, "type": r.primary_type})
        fresh, niche, known = await _ranked(graph, seed, popularity)
        complete = complete and known
        items.extend(fresh[: PICK_ITEMS - len(items)])
        if len(items) < 4:
            continue
        picks.append((niche, graph.is_hub(seed), {"artist": _ref(seed), "items": items}))
    if not picks:
        return None, complete
    shown = shown or {}
    today = [p for p in picks if p[2]["artist"]["name"] == shown.get(day)]
    if today:
        return today[0][2], complete
    picks = _rested(picks, shown, day)
    # the day's artist: one of those whose suggestions are furthest from the charts
    if any(not hub for _, hub, _ in picks):
        picks = [p for p in picks if not p[1]]
    best = max(n for n, _, _ in picks)
    good = [p for n, _, p in picks if n >= best * NICHE_SHARE]
    return random.Random(f"pick-{day}").choice(good), complete


def _rested(picks: list[tuple[float, bool, dict]], shown: dict[str, str], day: str) -> list[tuple[float, bool, dict]]:
    """Without the artists of the last days. When all were shown lately: the one longest ago."""
    first = (date.fromisoformat(day) - timedelta(days=PICK_REST_DAYS)).isoformat()
    last_shown = {shown[d]: d for d in sorted(shown) if first <= d < day}
    fresh = [p for p in picks if p[2]["artist"]["name"] not in last_shown]
    return fresh or [min(picks, key=lambda p: last_shown[p[2]["artist"]["name"]])]


class MixPlayBody(BaseModel):
    seed_id: int
    cmd: Literal["load", "add", "insert"] = "load"
    index: int = 0  # with load: start at this track of the mix


def interleave(per_artist: list[list[T]]) -> list[T]:
    """Round robin over the artists, so the same artist rarely plays twice in a row."""
    out: list[T] = []
    queues = [list(t) for t in per_artist if t]
    while queues:
        for q in list(queues):
            out.append(q.pop(0))
            if not q:
                queues.remove(q)
    return out


def spread(per_artist: list[list[T]]) -> list[T]:
    """Like `interleave`, but an artist with more tracks is spread over the whole length instead of
    being left over at the end. Starts with the first artist."""
    placed = [((i + 0.5) / len(tracks), n, t) for n, tracks in enumerate(per_artist) for i, t in enumerate(tracks)]
    placed.sort(key=lambda p: p[:2])
    first = next((i for i, p in enumerate(placed) if p[1] == 0), None)
    if first:
        placed.insert(0, placed.pop(first))
    return [t for _, _, t in placed]


@router.post("/api/players/{player_id}/mix")
async def play_mix(player_id: PlayerId, body: MixPlayBody, request: Request, lms: LMS) -> dict:
    _, tracks = await _mix(request, lms, body.seed_id)
    if not tracks:
        raise HTTPException(404, "Für diesen Mix sind keine Titel in deiner Bibliothek")
    start = body.index if body.cmd == "load" and 0 < body.index < len(tracks) else 0
    await lms.queue_control(player_id, body.cmd, start=start, track_id=",".join(str(t.id) for t in tracks))
    return {"ok": True, "tracks": len(tracks)}


async def radio_artists(session: AsyncSession, name: str) -> list[Artist]:
    """The artist and similar ones that have music in the library. All entries of the name count: the
    similar artists may be stored with another spelling than the music ("The Clash", "Clash, The")."""
    rows = (await session.execute(select(Artist.id, Artist.name))).all()

    def same_name() -> list[int]:  # takes a moment for some thousand names: not in the event loop
        want = artist_key(name)
        return [i for i, n in rows if artist_key(n) == want]

    out: dict[str, Artist] = {}
    seeds = [await session.get(Artist, i) for i in await asyncio.to_thread(same_name)]
    seeds.sort(key=lambda a: not (a.in_library and a.lms_contributor_id))
    for seed in seeds:
        for a in await mix_artists(session, seed):
            if a.in_library and a.lms_contributor_id:
                out.setdefault(artist_key(a.name), a)
    return list(out.values())[:MIX_ARTISTS]


class CollectionRadioBody(BaseModel):
    name: str = Field(min_length=1, max_length=512)


@router.post("/api/players/{player_id}/collection-radio")
async def collection_radio(player_id: PlayerId, body: CollectionRadioBody, request: Request, lms: LMS) -> dict:
    """Artist radio from your own collection: this artist and similar ones, your hearts more often, new each time."""
    async with request.app.state.db_sessionmaker() as session:
        members = await radio_artists(session, body.name)
    tracks = await draw_tracks(lms, members, random.Random(), await request.app.state.audiobooks.album_ids(),
                               await request.app.state.favorites.hearts())
    if not tracks:
        raise HTTPException(404, f"In deiner Sammlung ist nichts Passendes zu „{body.name}“")
    await lms.queue_control(player_id, "load", track_id=",".join(str(t.id) for t in tracks))
    return {"ok": True, "tracks": len(tracks)}
