"""Podcasts: search (Apple directory), subscribe (RSS / Apple link / OPML), episodes, play and resume."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, select

from app.api.offline import cache_dir
from app.db.models import PodcastEpisode, PodcastFeed
from app.deps import PlayerId, SettingsDep
from app.lms.client import LMSError
from app.providers.podcasts import ParsedEpisode, PodcastError, build_opml, is_web_url
from app.services.audiobook_files import FIRST_PHONE_ID, AudiobookFiles, phone_id
from app.services.audiobooks import Book
from app.services.podcasts import PodcastService, new_since

router = APIRouter(tags=["podcasts"])

URL_MAX = 2048
OPML_MAX = 3 * 1024 * 1024
PAGE = 50
AUDIO_TYPES = ("audio/", "video/")
IMAGE_HEADERS = {"Cache-Control": "public, max-age=604800"}


def get_podcasts(request: Request) -> PodcastService:
    return request.app.state.podcasts


Podcasts = Annotated[PodcastService, Depends(get_podcasts)]


def image(url: str | None) -> str | None:
    return f"/api/podcasts/image?{urlencode({'u': url})}" if url else None


def iso(t: datetime | None) -> str | None:
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).isoformat()


def feed_out(feed: PodcastFeed, **extra) -> dict:
    return {
        "id": feed.id, "title": feed.title, "author": feed.author, "image": image(feed.image_url),
        "feed_url": feed.feed_url, "link": feed.link, "error": feed.last_error, **extra,
    }


def episode_out(ep: PodcastEpisode, feed: PodcastFeed, *, notes: bool = False) -> dict:
    out = {
        "id": ep.id, "feed_id": feed.id, "feed_title": feed.title, "title": ep.title,
        "published": iso(ep.published), "duration_s": ep.duration_s, "position_s": ep.position_s,
        "played": ep.played, "later": ep.later_at is not None,
        "image": image(ep.image_url or feed.image_url),
        "has_chapters": bool(ep.chapters or ep.chapters_url),
    }
    if notes:
        out["description"] = ep.description
    return out


def preview_episode_out(ep: ParsedEpisode, feed_url: str, feed_title: str, feed_image: str | None) -> dict:
    return {
        "id": None, "guid": ep.guid, "feed_url": feed_url, "feed_id": None, "feed_title": feed_title,
        "title": ep.title, "published": iso(ep.published), "duration_s": ep.duration_s, "position_s": 0,
        "played": False, "later": False, "image": image(ep.image_url or feed_image), "description": ep.description,
        "has_chapters": bool(ep.chapters or ep.chapters_url),
    }


def _error(exc: PodcastError) -> HTTPException:
    return HTTPException(422, str(exc))


# ---------------------------------------------------------------- overview & search


@router.get("/api/podcasts")
async def overview(request: Request, pods: Podcasts) -> dict:
    """Subscriptions plus the episode lists of the podcasts page and the home page."""
    since = new_since()
    is_new = and_(PodcastEpisode.published >= since, PodcastEpisode.played.is_(False), PodcastEpisode.position_s == 0)
    async with request.app.state.db_sessionmaker() as session:
        stats = {
            fid: (new, latest) for fid, new, latest in (await session.execute(
                select(
                    PodcastEpisode.feed_id,
                    func.sum(case((is_new, 1), else_=0)),
                    func.max(PodcastEpisode.published),
                ).group_by(PodcastEpisode.feed_id)
            )).all()
        }
        feeds = (await session.scalars(select(PodcastFeed).order_by(func.lower(PodcastFeed.title)))).all()
        by_id = {f.id: f for f in feeds}

        async def episodes(where, order, limit: int) -> list[dict]:
            rows = (await session.scalars(select(PodcastEpisode).where(where).order_by(order).limit(limit))).all()
            return [episode_out(e, by_id[e.feed_id]) for e in rows if e.feed_id in by_id]

        out = {
            "feeds": [
                feed_out(f, new=int(stats.get(f.id, (0, None))[0] or 0), latest=iso(stats.get(f.id, (0, None))[1]))
                for f in feeds
            ],
            "continue": await episodes(
                and_(PodcastEpisode.position_s > 0, PodcastEpisode.played.is_(False)),
                PodcastEpisode.listened_at.desc(), 12,
            ),
            "later": await episodes(PodcastEpisode.later_at.is_not(None), PodcastEpisode.later_at.desc(), 50),
            "new": await episodes(is_new, PodcastEpisode.published.desc(), 40),
            "saved": [],  # pages still open from before the update read its length
        }
    out["import"] = pods.import_state
    return out


@router.delete("/api/podcasts/import")
async def dismiss_import(pods: Podcasts) -> dict:
    """Forget the result of a finished OPML import (the list of feeds that failed)."""
    pods.dismiss_import()
    return {"ok": True}


@router.get("/api/podcasts/recommendations")
async def recommendations(pods: Podcasts) -> dict:
    """Popular podcasts in the topics of your subscriptions (German Apple charts), not yet subscribed."""
    try:
        recs = await pods.recommendations()
    except PodcastError as exc:
        return {"status": "error", "detail": str(exc), "topics": [], "pending": 0, "items": []}
    return {"status": "ok", **recs, "items": [{**i, "image": image(i["image_url"])} for i in recs["items"]]}


class HideBody(BaseModel):
    feed_url: str = Field(min_length=8, max_length=URL_MAX)


@router.post("/api/podcasts/recommendations/hide")
async def hide_recommendation(body: HideBody, pods: Podcasts) -> dict:
    """Never recommend this podcast again."""
    await pods.hide_recommendation(body.feed_url)
    return {"ok": True}


@router.get("/api/podcasts/search")
async def search(request: Request, pods: Podcasts, q: str = Query(min_length=2, max_length=200)) -> dict:
    try:
        results = await pods.search(q)
    except PodcastError as exc:
        return {"status": "error", "detail": str(exc), "results": []}
    async with request.app.state.db_sessionmaker() as session:
        subscribed = dict((await session.execute(
            select(PodcastFeed.feed_url, PodcastFeed.id).where(PodcastFeed.feed_url.in_([r["feed_url"] for r in results]))
        )).all())
    return {"status": "ok", "results": [
        {**r, "image": image(r["image_url"]), "subscribed_id": subscribed.get(r["feed_url"])} for r in results
    ]}


@router.get("/api/podcasts/preview")
async def preview(request: Request, pods: Podcasts, url: str = Query(max_length=URL_MAX)) -> dict:
    """A podcast before subscribing to it: the feed as it is now (or the subscription, if there is one)."""
    try:
        url = await pods.resolve(url)
    except PodcastError as exc:
        raise _error(exc) from exc
    async with request.app.state.db_sessionmaker() as session:
        if fid := await session.scalar(select(PodcastFeed.id).where(PodcastFeed.feed_url == url)):
            return {"subscribed_id": fid}
    try:
        parsed = await pods.preview(url)
    except PodcastError as exc:
        raise _error(exc) from exc
    return {
        "subscribed_id": None,
        "feed": {"id": None, "title": parsed.title, "author": parsed.author, "image": image(parsed.image_url),
                 "feed_url": url, "link": parsed.link, "description": parsed.description, "error": None},
        "episodes": [preview_episode_out(e, url, parsed.title, parsed.image_url) for e in parsed.episodes[:200]],
        "total": len(parsed.episodes),
    }


@router.get("/api/podcasts/export.opml")
async def export_opml(request: Request) -> Response:
    async with request.app.state.db_sessionmaker() as session:
        feeds = (await session.execute(
            select(PodcastFeed.title, PodcastFeed.feed_url).order_by(func.lower(PodcastFeed.title))
        )).all()
    return Response(
        build_opml([(t, u) for t, u in feeds]), media_type="text/x-opml; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audiobank-podcasts.opml"'},
    )


@router.get("/api/podcasts/image")
async def podcast_image(pods: Podcasts, u: str = Query(max_length=URL_MAX)):
    """Podcast covers through the server (cached): the app never loads third-party images itself."""
    if not is_web_url(u) or not await pods.image_allowed(u):
        raise HTTPException(404, "unknown image")
    try:
        path = await pods.image(u)
    except PodcastError as exc:
        raise HTTPException(404, "no image") from exc
    if path is None:
        raise HTTPException(404, "no image")
    return FileResponse(path, headers=IMAGE_HEADERS)


@router.get("/api/podcasts/chapters")
async def chapters(
    pods: Podcasts, episode_id: int | None = None,
    feed_url: str | None = Query(None, max_length=URL_MAX), guid: str | None = Query(None, max_length=1024),
) -> dict:
    """Chapters of an episode, or (feed_url + guid) of one in a podcast that is only looked at."""
    try:
        if episode_id is not None:
            return {"chapters": await pods.chapters(episode_id)}
        if feed_url and guid:
            return {"chapters": await pods.preview_chapters(feed_url, guid)}
    except PodcastError as exc:
        raise HTTPException(404, str(exc)) from exc
    raise HTTPException(422, "episode_id oder feed_url + guid angeben")


@router.get("/api/podcasts/{feed_id}")
async def podcast(
    request: Request, feed_id: int, offset: int = Query(0, ge=0, le=100000), limit: int = Query(PAGE, ge=1, le=200),
) -> dict:
    async with request.app.state.db_sessionmaker() as session:
        feed = await session.get(PodcastFeed, feed_id)
        if feed is None:
            raise HTTPException(404, "Diesen Podcast gibt es nicht (mehr).")
        total = await session.scalar(select(func.count()).where(PodcastEpisode.feed_id == feed_id)) or 0
        rows = (await session.scalars(
            select(PodcastEpisode).where(PodcastEpisode.feed_id == feed_id)
            .order_by(PodcastEpisode.published.desc().nulls_last(), PodcastEpisode.id.desc())
            .offset(offset).limit(limit)
        )).all()
        return {
            "feed": feed_out(feed, description=feed.description, checked_at=iso(feed.checked_at)),
            "episodes": [episode_out(e, feed, notes=True) for e in rows],
            "total": total,
            "offset": offset,
        }


# ---------------------------------------------------------------- subscriptions


class SubscribeBody(BaseModel):
    url: str = Field(min_length=8, max_length=URL_MAX)
    image_url: str | None = Field(default=None, max_length=URL_MAX)


@router.post("/api/podcasts")
async def subscribe(body: SubscribeBody, pods: Podcasts) -> dict:
    try:
        return {"id": await pods.subscribe(body.url, body.image_url)}
    except PodcastError as exc:
        raise _error(exc) from exc


@router.delete("/api/podcasts/{feed_id}")
async def unsubscribe(feed_id: int, pods: Podcasts) -> dict:
    if not await pods.unsubscribe(feed_id):
        raise HTTPException(404, "Diesen Podcast gibt es nicht (mehr).")
    return {"ok": True}


class UnsubscribeBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=2000)


@router.post("/api/podcasts/unsubscribe")
async def unsubscribe_many(body: UnsubscribeBody, pods: Podcasts) -> dict:
    """End several subscriptions at once; ids that are already gone are skipped."""
    removed = 0
    for feed_id in dict.fromkeys(body.ids):
        removed += await pods.unsubscribe(feed_id)
    return {"removed": removed}


@router.post("/api/podcasts/{feed_id}/refresh")
async def refresh(feed_id: int, pods: Podcasts) -> dict:
    try:
        return await pods.refresh(feed_id, force=True)
    except PodcastError as exc:
        raise HTTPException(404, str(exc)) from exc


class ImportBody(BaseModel):
    opml: str = Field(min_length=10, max_length=OPML_MAX)


@router.post("/api/podcasts/import")
async def import_opml(body: ImportBody, pods: Podcasts) -> dict:
    """Subscriptions from another podcast app (its OPML export); runs in the background."""
    try:
        return {"total": pods.start_import(body.opml.encode("utf-8"))}
    except PodcastError as exc:
        raise _error(exc) from exc


# ---------------------------------------------------------------- episodes


class EpisodeState(BaseModel):
    played: bool | None = None
    later: bool | None = None


@router.patch("/api/podcasts/episodes/{episode_id}")
async def episode_state(episode_id: int, body: EpisodeState, pods: Podcasts) -> dict:
    if not await pods.mark(episode_id, played=body.played, later=body.later):
        raise HTTPException(404, "Diese Folge gibt es nicht (mehr).")
    return {"ok": True}


@router.api_route("/api/podcasts/episodes/{episode_id}/audio{suffix}", methods=["GET", "HEAD"])
async def episode_audio(request: Request, episode_id: int, suffix: str, pods: Podcasts, settings: SettingsDep):
    """The podcast's file, passed through for the Android app to keep: Android's downloads give up
    after a few redirects, and many podcasts have more. The app asks here for audiobooks, too."""
    if episode_id >= FIRST_PHONE_ID:
        book = (await _phone_books(request)).get(episode_id)
        file = AudiobookFiles.path(book, cache_dir(settings)) if book else None
        if file is None or not file.exists():
            raise HTTPException(404, "Dieses Hörbuch ist nicht mehr vorbereitet.")
        for f in (file, file.with_suffix(".json")):  # a long download may pause for hours
            f.touch()
        return FileResponse(file, media_type="audio/mp4")
    async with request.app.state.db_sessionmaker() as session:
        ep = await session.get(PodcastEpisode, episode_id)
    if ep is None:
        raise HTTPException(404, "Diese Folge gibt es nicht (mehr).")
    try:
        upstream = await pods.open_audio(ep.audio_url, {
            k: v for k in ("range", "if-range", "if-match") if (v := request.headers.get(k))})
    except PodcastError as exc:
        raise HTTPException(502, str(exc)) from exc

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()

    # what the feed calls an episode can be anything; it must never open as a page
    kind = upstream.headers.get("content-type", "").lower()
    kind = kind if kind.startswith(AUDIO_TYPES) else "application/octet-stream"
    if "content-encoding" in upstream.headers:  # unpacked here, so the length is another
        return StreamingResponse(body(), media_type=kind)
    passed = ("content-length", "content-range", "accept-ranges", "etag", "last-modified")
    return StreamingResponse(body(), upstream.status_code, media_type=kind,
                             headers={k: v for k in passed if (v := upstream.headers.get(k))})


async def _phone_books(request: Request) -> dict[int, Book]:
    try:
        return {phone_id(b): b for b in (await request.app.state.audiobooks.index()).books.values()}
    except LMSError:  # the phone asks again later
        return {}


class PhonePosition(BaseModel):
    id: int
    title: str = Field(max_length=1024)  # an id from another server must not hit some other episode here
    # what was heard on the phone since it last asked; without it the phone only wants to know
    position_s: int | None = Field(default=None, ge=0, le=360000)
    played: bool = False
    age_s: float = Field(default=0, ge=0)  # how long ago


@router.post("/api/podcasts/positions")
async def positions(request: Request, body: Annotated[list[PhonePosition], Field(max_length=500)], pods: Podcasts) -> dict:
    """Episodes and audiobooks kept on a phone: where it stopped without a connection, and what is true now.
    Whoever listened last is right."""
    heard = {p.id: (p.position_s, p.played, p.age_s) for p in body if p.position_s is not None}
    episodes = await pods.sync_positions({p.id: p.title for p in body if p.id < FIRST_PHONE_ID}, heard)
    if any(p.id >= FIRST_PHONE_ID for p in body):
        books = await _phone_books(request)
        for p in body:
            if book := books.get(p.id):
                seconds, finished = await request.app.state.audiobooks.sync_place(book, heard.get(p.id))
                episodes.append({"id": p.id, "position_s": 0 if finished else seconds, "played": finished})
    return {"episodes": episodes}


class PlayBody(BaseModel):
    cmd: Literal["play", "add", "insert"] = "play"
    start_s: int | None = Field(default=None, ge=0, le=360000)  # a chapter instead of where you stopped
    episode_id: int | None = None
    # an episode of a podcast that is only looked at, not subscribed
    feed_url: str | None = Field(default=None, max_length=URL_MAX)
    guid: str | None = Field(default=None, max_length=1024)


@router.post("/api/players/{player_id}/podcast")
async def play(request: Request, player_id: PlayerId, body: PlayBody, pods: Podcasts) -> dict:
    if body.episode_id is not None:
        async with request.app.state.db_sessionmaker() as session:
            ep = await session.get(PodcastEpisode, body.episode_id)
            if ep is None:
                raise HTTPException(404, "Diese Folge gibt es nicht (mehr).")
            url, title = ep.audio_url, ep.title
    elif body.feed_url and body.guid:
        try:
            parsed = await pods.preview(body.feed_url)
        except PodcastError as exc:
            raise _error(exc) from exc
        found = next((e for e in parsed.episodes if e.guid == body.guid), None)
        if found is None:
            raise HTTPException(404, "Diese Folge ist nicht mehr im Feed.")
        url, title = found.audio_url, found.title
        pods.remember_preview_play(url, body.feed_url, parsed.title, found.title, found.image_url or parsed.image_url)
    else:
        raise HTTPException(422, "episode_id oder feed_url + guid angeben")
    resume = await pods.play(player_id, url, title, body.cmd, episode_id=body.episode_id, start=body.start_s)
    return {"ok": True, "resume_s": resume}


@router.get("/api/players/{player_id}/podcast")
async def playing(request: Request, player_id: PlayerId, pods: Podcasts) -> dict:
    """The subscribed episode open in this zone, for its chapters on "Jetzt läuft"."""
    episode_id = await pods.now_playing(player_id)
    if episode_id is None:
        return {"episode": None}
    async with request.app.state.db_sessionmaker() as session:
        ep = await session.get(PodcastEpisode, episode_id)
        feed = await session.get(PodcastFeed, ep.feed_id) if ep else None
        return {"episode": episode_out(ep, feed) if ep and feed else None}
