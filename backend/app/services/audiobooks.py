"""Audiobooks: albums set apart from the music, and going on where each was left.

An album is an audiobook if most of its tracks carry a genre like "Hörbuch" or "Lesung" (one reading
on a sampler does not make the sampler one), or if the listener says so. That word is kept here,
never in the files. The CDs of one book are one book, even where Lyrion lists them as single albums.

The place is noted while a book plays in any zone, whatever started it: the track's address tells
which book it is. A book started from the front in another way (queue, another app) only replaces
the noted place once it has been listened to for a while.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Album as DbAlbum
from app.db.models import AudiobookMark, AudiobookPlace, PlayHistory
from app.lms.client import SERVER, LMSClient, LMSError
from app.lms.models import Album, Track
from app.services.album_versions import source_of
from app.services.artist_groups import artist_key
from app.services.enrichment import as_utc, now_utc
from app.services.events import LMSEvent

log = logging.getLogger(__name__)

GENRE = re.compile(r"\b(h(ö|oe)rb(u|ü|ue)ch|h(ö|oe)rspiel|audio[ -]?book|audio[ -]?drama|lesung)", re.IGNORECASE)
# "Mr. Nice, Disc 1", "Der Prozess (CD 2/5)" – not "Teil 2" or "Folge 7", which are books of their own
DISC = re.compile(r"[\s,;:\-–(\[]*\b(?:cd|disc|disk)\s*(\d{1,3})(?:\s*(?:/|of|von)\s*\d{1,3})?\s*[)\]]?\s*$", re.IGNORECASE)
BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")
NARRATED = re.compile(r"\b(gelesen|gesprochen|erzählt|read|narrated) (von|by)\b", re.IGNORECASE)
CHECK_SCAN_S = 60  # how often Lyrion is asked whether its library changed
TRACK_INTERVAL_S = 15
RESUME_MIN_S = 10  # places below this start from the beginning
END_MARGIN_S = 60  # this close to the end a book counts as finished
NEAR_S = 60  # a book met this close to its noted place is being continued
SETTLED_S = 120  # …otherwise it takes this long until the new place replaces the noted one
START_TRIES = 60
START_WAIT_S = 0.5
QUEUE_CHUNK = 400  # tracks per command
PLAYER_EVENTS = {"playlist", "pause", "play", "stop", "time"}


def split_disc(title: str) -> tuple[str, int | None]:
    """"Mr. Nice, Disc 2" -> ("Mr. Nice", 2)"""
    m = DISC.search(title)
    if m is None or not title[: m.start()].strip():
        return title.strip(), None
    return title[: m.start()].strip(), int(m.group(1))


def bare_title(title: str) -> str:
    """"(Rs)Mr. Nice, Disc 2" -> "mr nice": what stands in brackets is spelled differently everywhere."""
    title = split_disc(title)[0]
    return artist_key(BRACKETS.sub(" ", title).strip() or title)


def is_named(names: Iterable[tuple[str, str]], artist: str | None, album: str | None) -> bool:
    """Is this one of the books, or plainly some other audiobook? ListenBrainz credits "Howard Marks gelesen von Alan Bangs" where the
    files say "Alan Bangs": one name has to be in the other."""
    if NARRATED.search(artist or "") or GENRE.search(album or ""):  # heard in another app, not in the library
        return True
    if not artist or not album:
        return False
    who, title = f" {artist_key(artist)} ", bare_title(album)
    return any(title == t and a and (f" {a} " in who or who in f" {a} ") for a, t in names)


def album_key(album: Album) -> str:
    return f"{artist_key(album.artist or '')}|{artist_key(album.album)}"


def book_key(album: Album) -> str:
    """The same for all CDs of a book; files and a streamed copy are two books with a place each."""
    source = source_of(album)
    key = f"{artist_key(album.artist or '')}|{artist_key(split_disc(album.album)[0])}"
    return key if source == "local" else f"{source}|{key}"


def not_in_albums(lms_album_ids: Iterable[int]):
    """Plays that do not belong to these albums (for the music statistics)."""
    return or_(PlayHistory.lms_album_id.is_(None), PlayHistory.lms_album_id.not_in(list(lms_album_ids)))


@dataclass
class Book:
    key: str
    title: str
    author: str | None
    albums: list[Album]
    tracks: list[Track]
    discs: list[int]  # CD number of each track
    source: str = "local"

    @property
    def id(self) -> str:
        return hashlib.sha1(self.key.encode()).hexdigest()[:16]

    @property
    def duration(self) -> float:
        return sum(t.duration or 0 for t in self.tracks)

    def before(self, index: int) -> float:
        return sum(t.duration or 0 for t in self.tracks[:index])


@dataclass
class Index:
    lastscan: int | None
    books: dict[str, Book]  # by id
    by_url: dict[str, tuple[Book, int]] = field(default_factory=dict)
    by_album: dict[int, Book] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for book in self.books.values():
            self.by_album.update({a.id: book for a in book.albums})
            for i, t in enumerate(book.tracks):
                if t.url:
                    self.by_url[t.url] = (book, i)


@dataclass
class _Listening:
    book_id: str
    since: float
    settled: bool  # its place may be stored


class AudiobookService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], lms: LMSClient) -> None:
        self.sm = sessionmaker
        self.lms = lms
        self._index: Index | None = None
        self._checked = 0.0
        self._lock = asyncio.Lock()
        self.active: dict[str, _Listening] = {}  # player -> book it has open
        self._starts: dict[str, asyncio.Task] = {}  # player -> on its way to a place; nothing is stored meanwhile
        self._loading: set[str] = set()
        self._places_lock = asyncio.Lock()  # Lyrion's events come in bursts: one writes at a time

    async def aclose(self) -> None:
        tasks = list(self._starts.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # ------------------------------------------------------------------ which albums

    async def index(self) -> Index:
        """All audiobooks, read anew when Lyrion's library or a mark changed."""
        async with self._lock:
            if self._index and time.monotonic() - self._checked < CHECK_SCAN_S:
                return self._index
            try:
                lastscan = (await self.lms.server_status()).lastscan
                if self._index is None or self._index.lastscan != lastscan:
                    self._index = await self._read(lastscan)
            except LMSError:
                if self._index is None:
                    raise
            self._checked = time.monotonic()
            return self._index

    async def album_ids(self) -> set[int]:
        """Lyrion ids of the albums that are no music; none while Lyrion does not answer."""
        try:
            return set((await self.index()).by_album)
        except LMSError:
            return set()

    async def names(self) -> list[tuple[str, str]]:
        """(author, title) of the audiobooks, for lists that know no Lyrion ids (see `is_named`)."""
        try:
            books = (await self.index()).books.values()
        except LMSError:
            return []
        return [(artist_key(b.author or ""), bare_title(b.title)) for b in books]

    async def _genre_tracks(self) -> Counter[int]:
        """Tracks with an audiobook genre, per album."""
        found: dict[int, set] = {}
        genres = (await self.lms.request(SERVER, ["genres", 0, 5000])).get("genres_loop") or []
        for g in genres:
            if not GENRE.search(str(g.get("genre") or "")):
                continue
            start = 0
            while True:
                res = await self.lms.request(SERVER, ["titles", start, 1000, f"genre_id:{g['id']}", "tags:e"])
                rows = res.get("titles_loop") or []
                for t in rows:
                    if t.get("album_id"):
                        found.setdefault(int(t["album_id"]), set()).add(t.get("id"))
                if len(rows) < 1000:
                    break
                start += len(rows)
        return Counter({album: len(tracks) for album, tracks in found.items()})

    async def _marked(self, session: AsyncSession, mark: AudiobookMark) -> list[Album]:
        """The albums a mark is about."""
        hits = [a for a in await self.lms.albums(query=mark.title, limit=200) if album_key(a) == mark.album_key]
        if hits:
            return hits
        ids = (await session.scalars(select(DbAlbum.lms_album_id).where(  # Lyrion's search trips over some titles
            DbAlbum.title == mark.title, DbAlbum.lms_album_id.is_not(None)))).all()
        albums = [await self.lms.album(i) for i in ids]
        return [a for a in albums if a and album_key(a) == mark.album_key]

    async def _read(self, lastscan: int | None) -> Index:
        albums: dict[int, tuple[Album, list[Track]]] = {}
        async with self.sm() as session:
            marks = {m.album_key: m for m in (await session.scalars(select(AudiobookMark))).all()}
            for album_id, count in (await self._genre_tracks()).items():
                album = await self.lms.album(album_id)
                if album is None or album_key(album) in marks:
                    continue
                tracks = await self.lms.album_tracks(album_id, discs=True)
                if count * 2 > len(tracks):
                    albums[album_id] = (album, tracks)
            for mark in marks.values():
                if mark.is_book:
                    for album in await self._marked(session, mark):
                        albums[album.id] = (album, await self.lms.album_tracks(album.id, discs=True))

        groups: dict[str, list[tuple[Album, list[Track]]]] = {}
        for entry in albums.values():
            if entry[1]:
                groups.setdefault(book_key(entry[0]), []).append(entry)
        books = [self._book(key, members) for key, members in groups.items()]
        log.info("audiobooks: %d (%d albums)", len(books), len(albums))
        return Index(lastscan, {b.id: b for b in books})

    @staticmethod
    def _book(key: str, members: list[tuple[Album, list[Track]]]) -> Book:
        def disc(entry: tuple[Album, list[Track]]) -> int:
            return split_disc(entry[0].album)[1] or entry[1][0].disc or 1

        members = sorted(members, key=lambda m: (disc(m), m[1][0].url or ""))
        tracks: list[Track] = []
        discs: list[int] = []
        # single albums without a CD number of their own are counted
        count = len(members) > 1 and len({disc(m) for m in members}) < len(members)
        for number, (album, own) in enumerate(members, start=1):
            named = number if count else split_disc(album.album)[1]
            tracks.extend(own)
            discs.extend(named or t.disc or 1 for t in own)
        first = members[0][0]
        return Book(key, split_disc(first.album)[0], first.artist, [m[0] for m in members], tracks, discs, source_of(first))

    async def mark(self, lms_album_id: int, is_book: bool) -> Book | None:
        """Take an album into the audiobooks or out of them, with all its CDs. Returns its book."""
        album = await self.lms.album(lms_album_id)
        if album is None:
            raise LookupError(lms_album_id)
        discs = [album]
        first_artist = (album.artist_id or "").split(",")[0].strip()
        if first_artist.isdigit():
            same_artist = await self.lms.albums(artist_id=int(first_artist), limit=500)
            discs = [a for a in same_artist if book_key(a) == book_key(album)] or discs
        if not is_book and (book := (await self.index()).by_album.get(lms_album_id)):
            discs = [*discs, *book.albums]
        async with self.sm() as session, session.begin():
            for a in {album_key(a): a for a in discs}.values():
                await session.merge(AudiobookMark(
                    album_key=album_key(a), title=a.album, is_book=is_book, marked_at=now_utc()))
        async with self._lock:
            self._index = None
        return (await self.index()).by_album.get(lms_album_id)

    # ------------------------------------------------------------------ the place in a book

    @staticmethod
    def where(book: Book, place: AudiobookPlace | None) -> tuple[int, int]:
        """(track, second) to go on at; the beginning for a new or finished book."""
        if place is None or place.finished:
            return 0, 0
        index = next((i for i, t in enumerate(book.tracks) if t.url == place.track_url), place.track_index)
        return (index, place.position_s) if index < len(book.tracks) else (0, 0)

    async def places(self) -> dict[str, AudiobookPlace]:
        async with self.sm() as session:
            return {p.book_key: p for p in (await session.scalars(select(AudiobookPlace))).all()}

    async def set_finished(self, book: Book, finished: bool) -> None:
        """Heard to the end, or back to the beginning."""
        async with self._places_lock, self.sm() as session, session.begin():
            place = await session.get(AudiobookPlace, book.key)
            if finished:
                await session.merge(AudiobookPlace(
                    book_key=book.key, track_url=book.tracks[0].url or "", track_index=0, position_s=0,
                    finished=True, listened_at=now_utc()))
            elif place is not None:
                await session.delete(place)

    def at(self, book: Book, seconds: float) -> tuple[int, int]:
        """(track, second) of a place counted from the book's start."""
        index = next((i for i in reversed(range(len(book.tracks))) if book.before(i) <= seconds), 0)
        return index, round(seconds - book.before(index))

    async def sync_place(self, book: Book, heard: tuple[int, bool, float] | None) -> tuple[int, bool]:
        """Take over (seconds, finished, how long ago) from a phone that played the book by itself, unless
        the book was heard elsewhere since. Returns what is true now."""
        async with self._places_lock, self.sm() as session, session.begin():
            place = await session.get(AudiobookPlace, book.key)
            if heard is not None:
                seconds, finished, age = heard
                when = now_utc() - timedelta(seconds=min(age, 10 * 365 * 86400))
                if place is None or when >= as_utc(place.listened_at):
                    index, second = (0, 0) if finished else self.at(book, seconds)
                    place = await session.merge(AudiobookPlace(
                        book_key=book.key, track_url=book.tracks[index].url or "", track_index=index,
                        position_s=second, finished=finished, listened_at=when))
            index, second = self.where(book, place)
            return round(book.before(index) + second), bool(place and place.finished)

    # ------------------------------------------------------------------ playing

    async def queue(self, player_id: str, book: Book, cmd: str) -> None:
        ids = [str(t.id) for t in book.tracks]
        chunks = [",".join(ids[i:i + QUEUE_CHUNK]) for i in range(0, len(ids), QUEUE_CHUNK)]
        if cmd == "insert":  # each lands right after the current track: last one first
            chunks.reverse()
        for i, chunk in enumerate(chunks):
            await self.lms.queue_control(player_id, "add" if cmd == "load" and i else cmd, track_id=chunk)  # type: ignore[arg-type]

    async def play(self, player_id: str, book: Book, index: int | None = None, seconds: int = 0) -> tuple[int, int]:
        """The whole book into the zone, going on where it was left – or at the given place."""
        status = await self.lms.player_status(player_id)
        if index is None:
            here, listening = await self._open(status.current), self.active.get(player_id)
            if (here and here[0].id == book.id and listening and listening.settled
                    and status.mode in ("play", "pause")):  # open here already
                if status.mode == "pause":
                    await self.lms.pause(player_id, False)
                return here[1], int(status.time or 0)
            async with self.sm() as session:
                index, seconds = self.where(book, await session.get(AudiobookPlace, book.key))
            if index == 0 and seconds < RESUME_MIN_S:
                seconds = 0
        if old := self._starts.pop(player_id, None):
            old.cancel()
        self._loading.add(player_id)
        self.active[player_id] = _Listening(book.id, time.monotonic(), settled=False)
        try:
            if status.shuffle:
                await self.lms.request(player_id, ["playlist", "shuffle", 0])
            await self.queue(player_id, book, "load")
            if index:
                await self.lms.queue_jump(player_id, index)
            task = asyncio.create_task(self._go_to(player_id, book, index, seconds))
            self._starts[player_id] = task
            task.add_done_callback(lambda t: self._starts.pop(player_id) if self._starts.get(player_id) is t else None)
        finally:
            self._loading.discard(player_id)
        return index, seconds

    async def _go_to(self, player_id: str, book: Book, index: int, seconds: int) -> None:
        """Wait until the zone plays the wanted track, then jump to the second. If it never does,
        the noted place stays protected."""
        for _ in range(START_TRIES):
            await asyncio.sleep(START_WAIT_S)
            try:
                status = await self.lms.player_status(player_id)
                here = await self._open(status.current)
                if not here or here[1] != index or status.mode != "play" or not (status.time or 0) > 0:
                    continue
                if seconds:
                    await self.lms.seek(player_id, seconds)
                    await asyncio.sleep(START_WAIT_S)  # until Lyrion reports the new position
            except LMSError as exc:
                log.info("audiobook start on %s failed: %s", player_id, exc)
                return
            self.active[player_id] = _Listening(book.id, time.monotonic(), settled=True)
            return

    async def _open(self, track: Track | None) -> tuple[Book, int] | None:
        return (await self.index()).by_url.get(track.url) if track and track.url else None

    # ------------------------------------------------------------------ noting the place

    async def handle_event(self, event: LMSEvent) -> None:
        if event.player_id and event.command and event.command[0] in PLAYER_EVENTS:
            await self.check(event.player_id)

    async def check(self, player_id: str) -> None:
        """Note the place of the book playing in this zone (if one is)."""
        if player_id in self._loading or player_id in self._starts:
            return
        try:
            status = await self.lms.player_status(player_id)
            here = await self._open(status.current)
        except LMSError:
            return
        if player_id in self._loading or player_id in self._starts:  # started while we asked
            return
        if here is None:
            self.active.pop(player_id, None)
            return
        book, index = here
        position = int(status.time or 0)
        if status.mode not in ("play", "pause") or position <= 0:
            return
        listening = self.active.get(player_id)
        if listening is None or listening.book_id != book.id:
            listening = self.active[player_id] = _Listening(book.id, time.monotonic(), settled=False)
        elapsed = book.before(index) + position
        async with self._places_lock, self.sm() as session, session.begin():
            place = await session.get(AudiobookPlace, book.key)
            if not listening.settled:
                left_at, second = self.where(book, place)
                listening.settled = (
                    place is None or place.finished
                    or abs(book.before(left_at) + second - elapsed) < NEAR_S
                    or time.monotonic() - listening.since >= SETTLED_S)
                if not listening.settled:
                    return
            finished = book.duration > 0 and elapsed >= book.duration - END_MARGIN_S
            await session.merge(AudiobookPlace(
                book_key=book.key, track_url=book.tracks[index].url or "", track_index=index,
                position_s=position, finished=finished, listened_at=now_utc()))

    async def track_loop(self) -> None:
        """Positions also move without LMS events (they only report changes, not time)."""
        while True:
            await asyncio.sleep(TRACK_INTERVAL_S)
            for player_id in list(self.active):
                try:
                    await self.check(player_id)
                except Exception:  # never stop tracking
                    log.exception("audiobook position check for %s failed", player_id)

    # ------------------------------------------------------------------ for the pages

    def summary(self, book: Book, place: AudiobookPlace | None) -> dict:
        index, second = self.where(book, place)
        total = round(book.duration)
        finished = bool(place and place.finished)
        elapsed = total if finished else min(total, round(book.before(index)) + second)
        return {
            "id": book.id, "title": book.title, "author": book.author, "source": book.source,
            "artist_id": book.albums[0].artist_id, "year": book.albums[0].year,
            "coverid": next((a.artwork_track_id for a in book.albums if a.artwork_track_id), None),
            "album_ids": [a.id for a in book.albums], "track_count": len(book.tracks),
            "duration_s": total, "elapsed_s": elapsed, "finished": finished,
            "track_index": index, "position_s": second,
            "listened_at": as_utc(place.listened_at).isoformat() if place else None,
        }
