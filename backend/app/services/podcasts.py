"""Podcatcher: subscriptions, new episodes, playing in a zone and resuming where you stopped.

Feeds are fetched with an own HTTP client and a neutral User-Agent (the provider client's contact
address is meant for Wikimedia/MusicBrainz only). Each feed is checked once an hour with
If-None-Match / If-Modified-Since, so unchanged feeds cost almost nothing.

Listening position: while an episode is in a zone (its audio URL is the current track), the zone is
looked at every few seconds and the position is stored; close to the end it counts as played.
Many hosts redirect to an address made for this one play, and LMS then only knows that one – see
`episode_for`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import APP_NAME, APP_VERSION
from app.db.models import PodcastEpisode, PodcastFeed, PodcastHiddenRec
from app.lms.client import LMSClient, LMSError
from app.lms.models import PlayerStatus, Track
from app.providers.podcasts import (
    APPLE_CHART,
    APPLE_GENRES,
    APPLE_LOOKUP,
    APPLE_SEARCH,
    ParsedFeed,
    PodcastError,
    apple_id,
    apple_results,
    chart_ids,
    genre_of,
    is_web_url,
    json_chapters,
    parse_feed,
    parse_opml,
)
from app.services.enrichment import now_utc
from app.services.events import LMSEvent

log = logging.getLogger(__name__)

USER_AGENT = f"{APP_NAME}/{APP_VERSION} (podcast client)"
MAX_FEED_BYTES = 30 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
REFRESH_INTERVAL_S = 3600
START_DELAY_S = 90
TRACK_INTERVAL_S = 15
PREVIEW_TTL_S = 900
END_MARGIN_S = 60  # this close to the end an episode counts as played
RESUME_MIN_S = 30  # positions below this start from the beginning
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
PLAYER_EVENTS = {"playlist", "pause", "play", "stop"}
BAD_IMAGE_RETRY_S = 6 * 3600
CHART_TTL_S = 24 * 3600
CHART_SIZE = 50
REC_GENRES = 6  # charts of this many of your strongest topics
REC_MAX = 30


def image_key(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()


def sniff_image(body: bytes) -> str | None:
    """The image type by its first bytes, for servers that send a wrong content type."""
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG"):
        return "image/png"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if body.startswith(b"GIF8"):
        return "image/gif"
    return None


def match_key(text: str, *, strip_extra: bool = False) -> str:
    """Letters and digits only, lower case – for telling whether two names mean the same thing.
    strip_extra drops what editions add: "(Deluxe)", "[Remastered]", " - EP", " - Single"."""
    text = text.casefold()
    if strip_extra:
        text = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", text)
        text = re.sub(r"\s+-\s+(ep|single)$", "", text)
    return "".join(ch for ch in text if ch.isalnum())


def name_head(title: str) -> str:
    """The name part of a podcast title, before a dash or colon: "punktEU – Der …" -> "punkteu"."""
    return match_key(re.split(r"\s[-–—:|]\s|:\s", title, maxsplit=1)[0])


def same_feed_key(url: str) -> str:
    """Feed URLs that differ only in scheme, "www." or a trailing slash are the same feed."""
    u = httpx.URL(url)
    host = (u.host or "").lower().removeprefix("www.")
    return f"{host}{u.raw_path.decode('ascii', 'replace').rstrip('/')}"


def file_name(url: str) -> str:
    """The last part of an audio address, which survives the redirects of trackers and hosts –
    if it says something (not "audio.mp3" or "media.mp3")."""
    name = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    stem = name.rsplit(".", 1)[0]
    return name if len(stem) >= 8 and any(ch.isdigit() for ch in stem) else ""


class PodcastService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        lms: LMSClient,
        data_dir: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.sm = sessionmaker
        self.lms = lms
        self.image_dir = Path(data_dir) / "podcast-images"
        self.aliases: dict[str, int] = {}  # address after redirects -> episode
        self.client = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True, transport=transport
        )
        self.active: dict[str, int] = {}  # player -> episode being listened to
        self.resumed: dict[str, int] = {}  # player -> episode whose start was already moved to its stored place
        self.seeking: set[str] = set()  # players waiting for that jump (positions are not stored meanwhile)
        self.previews: dict[str, tuple[float, ParsedFeed]] = {}  # feed url -> not subscribed, just looked at
        self.known_images: set[str] = set()  # image urls from search results and previews (proxy allow-list)
        self.import_file = Path(data_dir) / "podcast-import.json"  # result of the last OPML import
        self.import_state: dict | None = self._load_import()
        self._image_locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self._starts: dict[str, asyncio.Task] = {}  # player -> waiting for its episode to start
        self.charts: dict[int, tuple[float, list[str]]] = {}  # genre -> (fetched, podcast ids best first)
        self.apple_info: dict[str, tuple[float, dict | None]] = {}  # podcast id -> lookup result
        self._rec_lock = asyncio.Lock()
        self.bad_images: dict[str, float] = {}  # cover url -> when it last failed to load
        # episodes played from the preview of a podcast you don't subscribe to, for "Zuletzt gehört"
        self.played_file = Path(data_dir) / "podcast-played.json"
        self.preview_plays: dict[str, dict] = self._load_preview_plays()
        self.known_images.update(i["image_url"] for i in self.preview_plays.values() if i.get("image_url"))
        self.by_name: dict[str, tuple[float, dict | None]] = {}  # podcast name -> Apple result (or none)

    async def aclose(self) -> None:
        tasks = list(self._starts.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.client.aclose()

    def spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------ fetching

    async def _fetch(self, url: str, *, headers: dict | None = None, limit: int = MAX_FEED_BYTES):
        """(response, body); body is b"" for 304. Errors become PodcastError with a German message."""
        if not is_web_url(url):
            raise PodcastError("Bitte eine http- oder https-Adresse angeben.")
        try:
            async with self.client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 304:
                    return resp, b""
                if resp.status_code >= 400:
                    raise PodcastError(f"Der Server antwortet mit Fehler {resp.status_code}.")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > limit:
                        raise PodcastError("Die Datei ist zu groß.")
                return resp, bytes(body)
        except httpx.HTTPError as exc:
            raise PodcastError("Die Adresse ist nicht erreichbar.") from exc

    async def search(self, term: str, limit: int = 24) -> list[dict]:
        _, body = await self._fetch(
            str(httpx.URL(APPLE_SEARCH, params={
                "term": term, "media": "podcast", "entity": "podcast", "country": "DE", "limit": limit,
            })),
            limit=2 * 1024 * 1024,
        )
        try:
            results = apple_results(httpx.Response(200, content=body).json())
        except ValueError as exc:
            raise PodcastError("Das Podcast-Verzeichnis hat unerwartet geantwortet.") from exc
        self.known_images.update(r["image_url"] for r in results if r["image_url"])
        return results

    async def resolve(self, url: str) -> str:
        """A feed URL for what the user pasted: the feed itself or an Apple Podcasts link."""
        url = url.strip()
        if (pid := apple_id(url)) is None:
            return url
        _, body = await self._fetch(str(httpx.URL(APPLE_LOOKUP, params={"id": pid, "entity": "podcast"})))
        try:
            found = apple_results(httpx.Response(200, content=body).json())
        except ValueError:
            found = []
        if not found:
            raise PodcastError("Zu diesem Apple-Podcasts-Link ist kein öffentlicher Feed bekannt.")
        return found[0]["feed_url"]

    # ------------------------------------------------------------------ artwork for things without one

    async def album_artwork(self, artist: str, album: str) -> str | None:
        """Apple's cover (600 px) for an album that has none in Lyrion or the Cover Art Archive –
        only when artist and title match, so a tile never shows someone else's record."""
        _, body = await self._fetch(
            str(httpx.URL(APPLE_SEARCH, params={
                "term": f"{artist} {album}"[:200], "media": "music", "entity": "album", "country": "DE", "limit": 15,
            })),
            limit=2 * 1024 * 1024,
        )
        try:
            results = json.loads(body).get("results") or []
        except (ValueError, AttributeError):
            return None
        want_artist, want_title = match_key(artist), match_key(album, strip_extra=True)
        if not want_artist or not want_title:
            return None
        for r in results:
            art = r.get("artworkUrl100") if isinstance(r, dict) else None
            if not isinstance(art, str) or not art.startswith("https://"):
                continue
            got_artist = match_key(r.get("artistName") or "")
            if match_key(r.get("collectionName") or "", strip_extra=True) != want_title or not got_artist:
                continue
            if want_artist in got_artist or got_artist in want_artist:
                url = art.replace("100x100bb", "600x600bb")
                self.known_images.add(url)
                return url
        return None

    async def podcast_by_name(self, name: str) -> dict | None:
        """The directory entry of a podcast known only by its name (old plays of feeds you no longer
        subscribe to); remembered for a day, a failed lookup for an hour."""
        key = match_key(name)
        if not key:
            return None
        if (hit := self.by_name.get(key)) and time.monotonic() < hit[0]:
            return hit[1]
        try:
            results = await self.search(name[:200], limit=10)
        except PodcastError:
            self.by_name[key] = (time.monotonic() + 3600, None)
            return None
        found = next((r for r in results if match_key(r["title"]) == key), None)
        if found is None and len(head := name_head(name)) >= 5:  # renamed since: "punktEU – Der …"
            found = next((r for r in results if name_head(r["title"]) == head), None)
        self.by_name[key] = (time.monotonic() + CHART_TTL_S, found)
        return found

    async def preview(self, url: str) -> ParsedFeed:
        """A feed looked at before subscribing (cached for a while, so paging and playing are cheap)."""
        cached = self.previews.get(url)
        if cached and time.monotonic() - cached[0] < PREVIEW_TTL_S:
            return cached[1]
        _, body = await self._fetch(url)
        parsed = await asyncio.to_thread(parse_feed, body)  # big feeds take a moment
        if len(self.previews) > 50:
            self.previews.clear()
        self.previews[url] = (time.monotonic(), parsed)
        self.known_images.update(i for i in [parsed.image_url, *(e.image_url for e in parsed.episodes)] if i)
        return parsed

    # ------------------------------------------------------------------ subscriptions

    async def subscribe(self, url: str, image_url: str | None = None) -> int:
        url = await self.resolve(url)
        async with self.sm() as session:
            existing = await session.scalar(select(PodcastFeed.id).where(PodcastFeed.feed_url == url))
            if existing:
                return existing
        resp, body = await self._fetch(url)
        parsed = await asyncio.to_thread(parse_feed, body)  # big feeds take a moment
        async with self.sm() as session, session.begin():
            feed = PodcastFeed(feed_url=url[:2048], title=parsed.title, subscribed_at=now_utc())
            session.add(feed)
            self._apply(feed, parsed, resp)
            if image_url and image_url in self.known_images:
                feed.image_url = image_url  # Apple's 600 px artwork: lighter than many feed images
            await session.flush()
            await self._upsert(session, feed, parsed)
            feed_id = feed.id
        self.previews.pop(url, None)
        log.info("podcast subscribed: %s (%d episodes)", parsed.title, len(parsed.episodes))
        return feed_id

    async def unsubscribe(self, feed_id: int) -> bool:
        async with self.sm() as session, session.begin():
            feed = await session.get(PodcastFeed, feed_id)
            if feed is None:
                return False
            await session.delete(feed)
        return True

    def _apply(self, feed: PodcastFeed, parsed: ParsedFeed, resp) -> None:
        feed.title = parsed.title
        feed.author = parsed.author
        feed.description = parsed.description
        keep = feed.image_url and ("mzstatic.com" in feed.image_url or parsed.image_url in self.bad_images)
        if parsed.image_url and not keep:  # Apple's artwork or a replacement for a broken cover stays
            feed.image_url = parsed.image_url
        feed.link = parsed.link
        feed.categories = json.dumps(parsed.categories, ensure_ascii=False)
        feed.checked_at = now_utc()
        feed.last_error = None
        feed.etag = (resp.headers.get("etag") or "")[:256] or None
        feed.last_modified = (resp.headers.get("last-modified") or "")[:64] or None

    @staticmethod
    async def _upsert(session: AsyncSession, feed: PodcastFeed, parsed: ParsedFeed) -> int:
        """Insert new episodes, update known ones; listening state is kept. Returns the number added."""
        known = {
            e.guid: e for e in (await session.scalars(
                select(PodcastEpisode).where(PodcastEpisode.feed_id == feed.id)
            )).all()
        }
        added = 0
        for p in parsed.episodes:
            ep = known.get(p.guid)
            if ep is None:
                ep = PodcastEpisode(feed_id=feed.id, guid=p.guid)
                session.add(ep)
                added += 1
            ep.title = p.title
            ep.description = p.description
            ep.published = p.published
            ep.duration_s = p.duration_s
            ep.audio_url = p.audio_url[:2048]
            ep.mime = p.mime
            ep.image_url = p.image_url[:2048] if p.image_url else None
            ep.chapters_url = p.chapters_url[:2048] if p.chapters_url else None
            if p.chapters or not p.chapters_url:  # else: what the chapter file said stays
                ep.chapters = json.dumps(p.chapters, ensure_ascii=False) if p.chapters else None
        return added

    async def refresh(self, feed_id: int, *, force: bool = False) -> dict:
        async with self.sm() as session:
            feed = await session.get(PodcastFeed, feed_id)
            if feed is None:
                raise PodcastError("Diesen Podcast gibt es nicht (mehr).")
            url, etag, modified = feed.feed_url, feed.etag, feed.last_modified
            unknown_topics = feed.categories is None  # subscribed before categories were kept: read it whole
        headers = {}
        if not force and not unknown_topics:
            if etag:
                headers["If-None-Match"] = etag
            if modified:
                headers["If-Modified-Since"] = modified
        try:
            resp, body = await self._fetch(url, headers=headers)
            parsed = None if resp.status_code == 304 else await asyncio.to_thread(parse_feed, body)
        except PodcastError as exc:
            async with self.sm() as session, session.begin():
                if feed := await session.get(PodcastFeed, feed_id):
                    feed.checked_at, feed.last_error = now_utc(), str(exc)[:512]
            return {"error": str(exc)}
        async with self.sm() as session, session.begin():
            feed = await session.get(PodcastFeed, feed_id)
            if feed is None:
                return {"added": 0}
            if parsed is None:
                feed.checked_at, feed.last_error = now_utc(), None
                return {"added": 0, "unchanged": True}
            self._apply(feed, parsed, resp)
            added = await self._upsert(session, feed, parsed)
        return {"added": added}

    async def refresh_all(self) -> dict:
        async with self.sm() as session:
            ids = list((await session.scalars(select(PodcastFeed.id))).all())
        added = errors = 0
        for feed_id in ids:
            try:
                result = await self.refresh(feed_id)
            except PodcastError:
                continue  # unsubscribed while this round was running
            except Exception:  # one broken feed must not stop the round
                log.exception("podcast refresh of feed %s failed", feed_id)
                errors += 1
                continue
            added += result.get("added", 0)
            errors += "error" in result
            await asyncio.sleep(0.5)
        log.info("podcasts: %d feeds checked, %d new episodes, %d errors", len(ids), added, errors)
        return {"feeds": len(ids), "added": added, "errors": errors}

    async def run_loop(self) -> None:
        await asyncio.sleep(START_DELAY_S)
        while True:
            try:
                await self.refresh_all()
                await self.repair_covers()
            except Exception:  # keep checking next hour
                log.exception("podcast refresh failed")
            await asyncio.sleep(REFRESH_INTERVAL_S)

    # ------------------------------------------------------------------ recommendations

    async def _chart(self, genre: int) -> list[str]:
        cached = self.charts.get(genre)
        if cached and time.monotonic() - cached[0] < CHART_TTL_S:
            return cached[1]
        _, body = await self._fetch(APPLE_CHART.format(limit=CHART_SIZE, genre=genre), limit=4 * 1024 * 1024)
        try:
            ids = chart_ids(json.loads(body))
        except ValueError as exc:
            raise PodcastError("Die Podcast-Charts haben unerwartet geantwortet.") from exc
        self.charts[genre] = (time.monotonic(), ids)
        return ids

    async def _lookup(self, ids: list[str]) -> None:
        """Feed address, artwork and author of chart podcasts (Apple lookup, 100 at a time, cached)."""
        now = time.monotonic()
        missing = [i for i in ids if i not in self.apple_info or now - self.apple_info[i][0] > CHART_TTL_S]
        for start in range(0, len(missing), 100):
            chunk = missing[start:start + 100]
            _, body = await self._fetch(
                str(httpx.URL(APPLE_LOOKUP, params={"id": ",".join(chunk), "entity": "podcast", "country": "DE"})),
                limit=4 * 1024 * 1024,
            )
            try:
                found = {r["apple_id"]: r for r in apple_results(json.loads(body))}
            except ValueError:
                found = {}
            for pid in chunk:
                self.apple_info[pid] = (now, found.get(pid))  # None: no public feed

    async def recommendations(self) -> dict:
        """Popular podcasts (German Apple charts) in the topics of your subscriptions, best match first."""
        async with self.sm() as session:
            feeds = (await session.execute(select(PodcastFeed.feed_url, PodcastFeed.title, PodcastFeed.categories))).all()
            hidden = set((await session.scalars(select(PodcastHiddenRec.feed_url))).all())
        weights: dict[int, int] = {}
        for _, _, categories in feeds:
            for genre in {g for c in json.loads(categories or "[]") if (g := genre_of(c))}:
                weights[genre] = weights.get(genre, 0) + 1
        topics = sorted(weights.items(), key=lambda kv: -kv[1])
        out = {
            "topics": [{"name": APPLE_GENRES[g], "count": n} for g, n in topics],
            "pending": sum(c is None for *_, c in feeds),  # feeds whose topics are not read yet
            "items": [],
        }
        if not topics:
            return out
        known = {same_feed_key(u) for u, *_ in feeds} | {same_feed_key(u) for u in hidden}
        titles = {t.strip().casefold() for _, t, _ in feeds}
        async with self._rec_lock:
            charts = {}
            for genre, _ in topics[:REC_GENRES]:
                try:
                    charts[genre] = await self._chart(genre)
                except PodcastError as exc:
                    log.info("podcast chart %s: %s", genre, exc)
            await self._lookup(list(dict.fromkeys(i for ids in charts.values() for i in ids)))
        candidates: dict[str, dict] = {}  # podcast id -> info with all your topics it is popular in
        lanes: dict[int, list[str]] = {}  # topic -> its chart without what you have, best first
        for genre, ids in charts.items():
            for pid in ids:
                info = (self.apple_info.get(pid) or (0, None))[1]
                if not info or same_feed_key(info["feed_url"]) in known or info["title"].strip().casefold() in titles:
                    continue
                candidates.setdefault(pid, {**info, "topics": []})["topics"].append(APPLE_GENRES[genre])
                lanes.setdefault(genre, []).append(pid)
        # Zip the topics: each round every topic adds its next podcasts – a topic with 4x the
        # subscriptions adds 2 (square root), so a big topic like news does not crowd out the rest.
        smallest = min(weights[g] for g in lanes) if lanes else 1
        per_round = {g: max(1, round(math.sqrt(weights[g] / smallest))) for g in lanes}
        picked: list[str] = []
        while len(picked) < REC_MAX and any(lanes.values()):
            for genre in sorted(lanes, key=lambda g: -weights[g]):
                taken = 0
                while lanes[genre] and taken < per_round[genre] and len(picked) < REC_MAX:
                    pid = lanes[genre].pop(0)
                    if pid not in picked:
                        picked.append(pid)
                        taken += 1
        items = [candidates[p] for p in picked]
        self.known_images.update(i["image_url"] for i in items if i["image_url"])
        out["items"] = [{k: i[k] for k in ("title", "author", "feed_url", "image_url", "topics")} for i in items]
        return out

    async def hide_recommendation(self, feed_url: str) -> None:
        async with self.sm() as session, session.begin():
            if not await session.scalar(select(PodcastHiddenRec.id).where(PodcastHiddenRec.feed_url == feed_url)):
                session.add(PodcastHiddenRec(feed_url=feed_url[:2048], hidden_at=now_utc()))

    # ------------------------------------------------------------------ OPML

    def start_import(self, content: bytes) -> int:
        feeds = parse_opml(content)
        if self.import_state and self.import_state.get("running"):
            raise PodcastError("Ein Import läuft bereits.")
        self.import_state = {"running": True, "total": len(feeds), "done": 0, "failed": [], "started": time.time()}
        self.spawn(self._import(feeds))
        return len(feeds)

    async def _import(self, feeds: list[tuple[str, str]]) -> None:
        state = self.import_state
        assert state is not None
        for title, url in feeds:
            try:
                await self.subscribe(url)
            except PodcastError as exc:
                state["failed"].append({"title": title, "error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - one broken feed must not stop the import
                log.warning("opml import %s: %r", url, exc)
                state["failed"].append({"title": title, "error": "Unbekannter Fehler"})
            state["done"] += 1
        state["running"] = False
        try:
            self.import_file.parent.mkdir(parents=True, exist_ok=True)
            self.import_file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            log.warning("could not keep the import result: %r", exc)

    def _load_import(self) -> dict | None:
        try:
            state = json.loads(self.import_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return state if isinstance(state, dict) and not state.get("running") else None

    def _load_preview_plays(self) -> dict[str, dict]:
        try:
            data = json.loads(self.played_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}

    def remember_preview_play(self, audio_url: str, feed_url: str, feed_title: str, episode: str,
                              image_url: str | None) -> None:
        """An episode of a podcast you only looked at: kept (newest 300) so "Zuletzt gehört" can show
        it as that podcast instead of an anonymous stream."""
        self.preview_plays.pop(audio_url, None)
        self.preview_plays[audio_url] = {"feed_url": feed_url, "feed_title": feed_title, "episode": episode,
                                         "image_url": image_url}
        while len(self.preview_plays) > 300:
            self.preview_plays.pop(next(iter(self.preview_plays)))
        if image_url:
            self.known_images.add(image_url)
        try:
            self.played_file.parent.mkdir(parents=True, exist_ok=True)
            self.played_file.write_text(json.dumps(self.preview_plays, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            log.warning("could not keep the played preview episode: %r", exc)

    def dismiss_import(self) -> None:
        """Forget the result of a finished import (the list of feeds that failed)."""
        if self.import_state and self.import_state.get("running"):
            return
        self.import_state = None
        self.import_file.unlink(missing_ok=True)

    # ------------------------------------------------------------------ images

    def image_path(self, url: str) -> Path | None:
        key = image_key(url)
        for suffix in IMAGE_TYPES.values():
            if (p := self.image_dir / f"{key}{suffix}").exists():
                return p
        return None

    async def image_allowed(self, url: str) -> bool:
        if url in self.known_images:
            return True
        async with self.sm() as session:
            if await session.scalar(select(PodcastFeed.id).where(PodcastFeed.image_url == url).limit(1)):
                return True
            return bool(await session.scalar(
                select(PodcastEpisode.id).where(PodcastEpisode.image_url == url).limit(1)
            ))

    async def image(self, url: str) -> Path | None:
        """The cached image for a podcast cover URL, downloaded on first use."""
        if path := self.image_path(url):
            return path
        lock = self._image_locks.setdefault(url, asyncio.Lock())
        try:
            async with lock:
                if path := self.image_path(url):
                    return path
                failed = self.bad_images.get(url)
                if failed and time.monotonic() - failed < BAD_IMAGE_RETRY_S:
                    return None
                try:
                    resp, body = await self._fetch(url, limit=MAX_IMAGE_BYTES)
                except PodcastError:
                    self.bad_images[url] = time.monotonic()
                    return None
                ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                if ctype not in IMAGE_TYPES:  # some CDNs say application/octet-stream: look at the bytes
                    ctype = sniff_image(body)
                if ctype is None:
                    self.bad_images[url] = time.monotonic()
                    return None
                self.image_dir.mkdir(parents=True, exist_ok=True)
                path = self.image_dir / f"{image_key(url)}{IMAGE_TYPES[ctype]}"
                tmp = path.with_suffix(".part")
                tmp.write_bytes(body)
                tmp.replace(path)
                return path
        finally:
            self._image_locks.pop(url, None)

    async def repair_covers(self) -> int:
        """Feeds whose cover does not load (gone, blocked, far too big) get another one: the newest
        episode picture, else Apple's artwork of the same feed (search by title). Returns how many."""
        async with self.sm() as session:
            feeds = (await session.execute(select(PodcastFeed.id, PodcastFeed.title, PodcastFeed.feed_url,
                                                  PodcastFeed.image_url))).all()
        repaired = 0
        for feed_id, title, feed_url, image_url in feeds:
            if image_url and await self.image(image_url):
                continue
            async with self.sm() as session:
                candidates = list((await session.scalars(
                    select(PodcastEpisode.image_url)
                    .where(PodcastEpisode.feed_id == feed_id, PodcastEpisode.image_url.is_not(None),
                           PodcastEpisode.image_url != (image_url or ""))
                    .order_by(PodcastEpisode.published.desc()).limit(3)
                )).all())
            found = None
            for url in dict.fromkeys(candidates):
                if await self.image(url):
                    found = url
                    break
            if found is None and title:
                try:
                    results = await self.search(title[:200], limit=10)
                except PodcastError:
                    results = []
                key = same_feed_key(feed_url)
                apple = next((r["image_url"] for r in results
                              if r["image_url"] and same_feed_key(r["feed_url"]) == key), None)
                if apple and await self.image(apple):
                    found = apple
            if found:
                async with self.sm() as session, session.begin():
                    if feed := await session.get(PodcastFeed, feed_id):
                        feed.image_url = found
                repaired += 1
        if repaired:
            log.info("podcasts: %d covers replaced", repaired)
        return repaired

    # ------------------------------------------------------------------ chapters

    async def chapters(self, episode_id: int) -> list[dict]:
        """An episode's chapters; the feed's chapter file is read once and then kept."""
        async with self.sm() as session:
            ep = await session.get(PodcastEpisode, episode_id)
            if ep is None:
                raise PodcastError("Diese Folge gibt es nicht (mehr).")
            stored, url = json.loads(ep.chapters or "[]"), ep.chapters_url
        if url and (found := await self._chapter_file(url)):
            stored = found
            async with self.sm() as session, session.begin():
                if ep := await session.get(PodcastEpisode, episode_id):
                    ep.chapters, ep.chapters_url = json.dumps(found, ensure_ascii=False), None
        return [{"start": s, "title": t} for s, t in stored]

    async def preview_chapters(self, feed_url: str, guid: str) -> list[dict]:
        parsed = await self.preview(feed_url)
        ep = next((e for e in parsed.episodes if e.guid == guid), None)
        if ep is None:
            return []
        if ep.chapters_url and (found := await self._chapter_file(ep.chapters_url)):
            ep.chapters, ep.chapters_url = found, None
        return [{"start": s, "title": t} for s, t in ep.chapters]

    async def _chapter_file(self, url: str) -> list[tuple[int, str]]:
        """Empty when it cannot be read: the timecodes of the show notes stand in, if there are any."""
        try:
            _, body = await self._fetch(url, limit=2 * 1024 * 1024)
            return json_chapters(body)
        except PodcastError as exc:
            log.info("podcast chapters %s: %s", url, exc)
            return []

    async def open_audio(self, url: str, headers: dict[str, str]) -> httpx.Response:
        """The podcast's own file, to be passed on; the caller closes it."""
        request = self.client.build_request("GET", url, headers={"Accept-Encoding": "identity", **headers})
        try:
            resp = await self.client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise PodcastError("Der Server des Podcasts ist nicht erreichbar.") from exc
        if resp.status_code >= 400:
            await resp.aclose()
            raise PodcastError(f"Der Server des Podcasts antwortet mit Fehler {resp.status_code}.")
        return resp

    # ------------------------------------------------------------------ playing & position

    async def episode_for(self, session: AsyncSession, track: Track | None) -> PodcastEpisode | None:
        """The subscribed episode a zone is playing. LMS replaces the address by the one it was
        redirected to, so besides the address the file name and the title are compared."""
        url = track.url if track else None
        if not track or not url or not url.startswith(("http://", "https://")):
            return None
        if ep := await session.scalar(select(PodcastEpisode).where(PodcastEpisode.audio_url == url).limit(1)):
            return ep
        if known := self.aliases.get(url):
            return await session.get(PodcastEpisode, known)
        found: list[PodcastEpisode] = []
        if name := file_name(url):
            found = list((await session.scalars(
                select(PodcastEpisode).where(PodcastEpisode.audio_url.contains(name, autoescape=True)).limit(2)
            )).all())
        if len(found) != 1 and track.title and track.duration:  # LMS shows "Folge aus Podcast"; radio has no length
            titles = {track.title, track.title.rsplit(" aus ", 1)[0]}
            found = list((await session.scalars(
                select(PodcastEpisode).where(PodcastEpisode.title.in_(titles)).limit(2)
            )).all())
        if len(found) != 1:
            return None
        self._alias(url, found[0].id)
        return found[0]

    def _alias(self, url: str, episode_id: int) -> None:
        self.aliases[url] = episode_id
        while len(self.aliases) > 500:
            self.aliases.pop(next(iter(self.aliases)))

    async def play(self, player_id: str, audio_url: str, title: str, cmd: str = "play",
                   episode_id: int | None = None, start: int | None = None) -> int:
        """Into the zone; a started episode continues where it was left, unless `start` (a chapter)
        is given. If it is playing there already, the zone only jumps. Returns the start position."""
        resume = start or 0
        if start is not None and cmd == "play" and await self._jump(player_id, audio_url, episode_id, start):
            return start
        if episode_id is not None:
            async with self.sm() as session, session.begin():
                ep = await session.get(PodcastEpisode, episode_id)
                if ep is not None:
                    if start is None and cmd == "play" and not ep.played and ep.position_s >= RESUME_MIN_S:
                        resume = ep.position_s
                    ep.later_at = None if cmd == "play" else ep.later_at
        await self.lms.request(player_id, ["playlist", cmd, audio_url, title])
        if cmd == "play":
            if episode_id is not None:
                self.active[player_id] = episode_id
                self.resumed[player_id] = episode_id
            else:
                self.active.pop(player_id, None)
            self._follow_start(player_id, resume, audio_url, episode_id=episode_id, new_queue=True)
        return resume

    async def _jump(self, player_id: str, audio_url: str, episode_id: int | None, seconds: int) -> bool:
        """To a place in the episode this zone has open; False if it plays something else."""
        try:
            status = await self.lms.player_status(player_id)
        except LMSError:
            return False
        track = status.current
        if track is None or status.mode not in ("play", "pause"):
            return False
        if episode_id is None:
            if track.url != audio_url and not (file_name(audio_url) and file_name(audio_url) == file_name(track.url or "")):
                return False
        else:
            async with self.sm() as session:
                ep = await self.episode_for(session, track)
            if ep is None or ep.id != episode_id:
                return False
        await self.lms.request(player_id, ["time", seconds])
        if status.mode == "pause":
            await self.lms.request(player_id, ["pause", 0])
        return True

    def _follow_start(self, player_id: str, seconds: int, url: str, *, episode_id: int | None = None,
                      new_queue: bool = False) -> None:
        if old := self._starts.pop(player_id, None):
            old.cancel()
        if seconds:
            self.seeking.add(player_id)
        task = asyncio.create_task(self._when_playing(player_id, seconds, url, episode_id, new_queue))
        self._starts[player_id] = task
        task.add_done_callback(lambda t: self._start_done(player_id, t))

    def _start_done(self, player_id: str, task: asyncio.Task) -> None:
        if self._starts.get(player_id) is task:
            del self._starts[player_id]
            self.seeking.discard(player_id)

    async def _when_playing(self, player_id: str, seconds: int, url: str, episode_id: int | None,
                            new_queue: bool) -> None:
        """Wait until the zone plays what was just started, note the address LMS ended up with, and
        jump to `seconds`. In a new queue the only track is the one meant, whatever its address now is."""

        def started(status: PlayerStatus) -> bool:
            track = status.current
            if track is None or status.mode != "play" or not (status.time or 0) > 0:
                return False
            return track.url == url or (
                new_queue and track.remote and status.playlist_tracks == 1 and (track.url or "").startswith("http"))

        for _ in range(20):
            await asyncio.sleep(0.5)
            try:
                status = await self.lms.player_status(player_id)
            except LMSError:
                return
            if not started(status):
                continue
            if episode_id is not None and status.current and status.current.url:
                self._alias(status.current.url, episode_id)
            if seconds:
                try:
                    await self.lms.request(player_id, ["time", seconds])
                except LMSError as exc:
                    log.info("podcast start on %s failed: %s", player_id, exc)
            return

    async def now_playing(self, player_id: str) -> int | None:
        """The subscribed episode open in this zone."""
        status = await self.lms.player_status(player_id)
        async with self.sm() as session:
            ep = await self.episode_for(session, status.current)
            return ep.id if ep else None

    async def handle_event(self, event: LMSEvent) -> None:
        if event.player_id and event.command and event.command[0] in PLAYER_EVENTS:
            await self.check(event.player_id)

    async def check(self, player_id: str) -> None:
        """Store the position of the episode playing in this zone (if one is)."""
        try:
            status = await self.lms.player_status(player_id)
        except LMSError:
            return
        track = status.current
        url = track.url if track else None
        async with self.sm() as session, session.begin():
            ep = await self.episode_for(session, track)
            previous = self.active.get(player_id)
            if previous is not None and (ep is None or ep.id != previous):
                await self._finish(session, previous)
            if ep is None:
                self.active.pop(player_id, None)
                self.resumed.pop(player_id, None)
                return
            self.active[player_id] = ep.id
            pos = status.time or 0
            # A started episode that began from the front some other way (queue, LMS, another app):
            # move it to where it was left, once, before its new position could overwrite that place.
            if self.resumed.get(player_id) != ep.id and status.mode == "play":
                self.resumed[player_id] = ep.id
                if not ep.played and ep.position_s >= RESUME_MIN_S and pos + RESUME_MIN_S < ep.position_s:
                    self._follow_start(player_id, ep.position_s, url)
                    return
            if player_id in self.seeking:
                return
            if status.mode in ("play", "pause") and pos > 0:
                duration = ep.duration_s or (int(status.duration) if status.duration else None)
                if ep.duration_s is None and duration:
                    ep.duration_s = duration
                ep.listened_at = now_utc()
                ep.later_at = None
                if duration and pos >= duration - END_MARGIN_S:
                    ep.played, ep.position_s = True, 0
                else:
                    ep.position_s = int(pos)
                    ep.played = False

    @staticmethod
    async def _finish(session: AsyncSession, episode_id: int) -> None:
        """An episode left the zone: if its last known position was close to the end, it was heard."""
        ep = await session.get(PodcastEpisode, episode_id)
        if ep and ep.duration_s and ep.position_s >= ep.duration_s - END_MARGIN_S - TRACK_INTERVAL_S:
            ep.played, ep.position_s = True, 0

    async def track_loop(self) -> None:
        """Positions also move without LMS events (they only report changes, not time)."""
        while True:
            await asyncio.sleep(TRACK_INTERVAL_S)
            for player_id in list(self.active):
                try:
                    await self.check(player_id)
                except Exception:  # never stop tracking
                    log.exception("podcast position check for %s failed", player_id)

    # ------------------------------------------------------------------ listener state

    async def mark(self, episode_id: int, *, played: bool | None = None, later: bool | None = None) -> bool:
        async with self.sm() as session, session.begin():
            ep = await session.get(PodcastEpisode, episode_id)
            if ep is None:
                return False
            if played is not None:
                ep.played, ep.position_s = played, 0
            if later is not None:
                ep.later_at = now_utc() if later else None
        return True

    async def sync_positions(self, titles: dict[int, str], heard: dict[int, tuple[int, bool, float]]) -> list[dict]:
        """Take over what a phone played by itself unless the episode was heard elsewhere since."""
        async with self.sm() as session, session.begin():
            rows = (await session.scalars(select(PodcastEpisode).where(PodcastEpisode.id.in_(titles)))).all()
            found = [ep for ep in rows if ep.title == titles[ep.id]]
            for ep in found:
                if ep.id not in heard:
                    continue
                position, played, age = heard[ep.id]
                at = now_utc() - timedelta(seconds=min(age, 10 * 365 * 86400))
                last = ep.listened_at
                if last is not None and last.tzinfo is None:
                    last = last.replace(tzinfo=at.tzinfo)
                if last is None or at >= last:
                    ep.position_s, ep.played, ep.listened_at = 0 if played else position, played, at
                    ep.later_at = None
            return [{"id": e.id, "position_s": e.position_s, "played": e.played} for e in found]


def new_since() -> object:
    """Episodes newer than this count as new (unless heard or started)."""
    return now_utc() - timedelta(days=14)
