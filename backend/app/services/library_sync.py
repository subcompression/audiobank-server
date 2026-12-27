"""Mirror the LMS album list into the cache DB and queue enrichment.

LMS album/contributor ids are not stable across a "clear library and rescan" or a move
to another LMS, so albums are matched by normalised (artist, title), artists by name, and
only re-keyed to the current LMS ids. A sync runs when serverstatus.lastscan changed (or forced).
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Album, AlbumArtist, AppState, Artist, FetchState, PlayHistory
from app.lms.client import LMSClient, LMSError
from app.lms.models import Album as LMSAlbum
from app.lms.models import Artist as LMSArtist
from app.providers.matching import normalize
from app.services.artist_groups import artist_key
from app.services.enrichment import PRIO_BACKGROUND, EnrichmentService, now_utc

log = logging.getLogger(__name__)

PAGE = 500
STATE_LASTSCAN = "lms_lastscan"
REQUIRED_PROVIDERS = {"artist": ["wikipedia", "listenbrainz"], "album": []}


def _key(artist: str | None, title: str) -> tuple[str, str]:
    return normalize(artist or ""), normalize(title)


def correct_album_artist(info: LMSAlbum, votes: Counter[tuple[str, str]] | None) -> LMSAlbum:
    """Use the ALBUMARTIST most of the album's tracks agree on (>50 %) instead of LMS' pick –
    but only if LMS' pick is not one of those artists. With several album artists
    ("Neil Young & Crazy Horse") LMS shows one of them, which is right for matching."""
    if not votes or info.compilation:
        return info
    (ids, name), count = votes.most_common(1)[0]
    if count * 2 <= sum(votes.values()) or normalize(name) == normalize(info.artist or ""):
        return info
    majority_ids = {i.strip() for i in ids.split(",") if i.strip()}
    lms_ids = {i.strip() for i in (info.artist_id or "").split(",") if i.strip()}
    if majority_ids & lms_ids or (not majority_ids and normalize(info.artist or "") in normalize(name)):
        return info
    log.info("album %s %r: artist %r -> %r (%d/%d tracks)", info.id, info.album, info.artist, name, count,
             sum(votes.values()))
    return info.model_copy(update={"artist": name, "artist_id": ids or info.artist_id})


def _first_id(value: str | None) -> int | None:
    if not value:
        return None
    head = value.split(",")[0].strip()
    return int(head) if head.isdigit() else None


def _name_key(name: str) -> str:
    return normalize(name) or name.strip().casefold()  # names without latin letters normalise to nothing


def rekey_artists(rows: list[Artist], contributors: list[LMSArtist], albums: Counter[int | None] | None = None) -> int:
    """Give the rows the current LMS id of the contributor with their name; returns how many changed.

    A row whose name differs from LMS' spelling keeps its id as long as LMS did not renumber
    its contributors (a few moved ids are only retagged files). Once it did, such an id may belong to
    anybody and is dropped (the album sync fills it in again through the artist's albums)."""
    names = {c.id: _name_key(c.artist) for c in contributors}
    by_exact: dict[str, int] = {}
    by_key: dict[str, int] = {}
    for c in sorted(contributors, key=lambda c: -albums[c.id]):
        by_exact.setdefault(c.artist.strip().casefold(), c.id)
        by_key.setdefault(_name_key(c.artist), c.id)

    before = {a.id: a.lms_contributor_id for a in rows}
    taken: set[int] = set()
    unmatched: list[Artist] = []
    moved = 0
    # of several rows with one name (namesakes) the one that already had an id goes first
    for a in sorted(rows, key=lambda a: (a.lms_contributor_id is None, not a.in_library, a.mbid is None, a.id)):
        old, key = a.lms_contributor_id, _name_key(a.name)
        if old is not None and names.get(old) == key and old not in taken:
            new = old
        else:
            new = by_exact.get(a.name.strip().casefold()) or by_key.get(key)
            if new is None or new in taken:
                if old is not None:
                    unmatched.append(a)
                continue
            moved += old is not None
        a.lms_contributor_id = new
        taken.add(new)
    renumbered = moved * 20 >= max(1, sum(i is not None for i in before.values()))
    for a in unmatched:
        if renumbered or a.lms_contributor_id in taken:
            a.lms_contributor_id = None
    return sum(a.lms_contributor_id != before[a.id] for a in rows)


@dataclass(slots=True)
class StaleArtist:
    id: int
    name: str
    albums: list[str]  # titles that used to be in the library


async def _stale_artists(session: AsyncSession, contributors: list[LMSArtist]) -> list[StaleArtist]:
    ids = {c.id for c in contributors}
    names = {artist_key(c.artist) for c in contributors}
    # credited by MusicBrainz on an owned album, perhaps under a name Lyrion does not know
    credited = select(AlbumArtist.artist_id).join(Album, Album.id == AlbumArtist.album_id).where(
        Album.in_library.is_(True))
    rows = (await session.scalars(
        select(Artist).where(Artist.in_library.is_(True), Artist.id.not_in(credited)).order_by(Artist.name)
    )).all()
    stale = {a.id: StaleArtist(a.id, a.name, []) for a in rows
             if a.lms_contributor_id not in ids and artist_key(a.name) not in names}
    for artist_id, title in (await session.execute(
        select(AlbumArtist.artist_id, Album.title).join(Album, Album.id == AlbumArtist.album_id).order_by(Album.title)
    )).all():
        if artist_id in stale:
            stale[artist_id].albums.append(title)
    return list(stale.values())


class LibrarySync:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        lms: LMSClient,
        enrichment: EnrichmentService,
        settings: Settings,
    ) -> None:
        self.sm = sessionmaker
        self.lms = lms
        self.enrichment = enrichment
        self.settings = settings
        self.last_result: dict | None = None
        self.last_run: datetime | None = None
        self._lock = asyncio.Lock()
        self._lost: set[int] = set()  # artists without an id after rekey_artists, during a sync

    # ---------------------------------------------------------- single album

    async def ensure_album(self, lms_album_id: int) -> Album | None:
        """Album row for an LMS album id; creates it on the fly if the sync hasn't seen it yet."""
        async with self.sm() as session:
            album = await session.scalar(select(Album).where(Album.lms_album_id == lms_album_id))
            if album:
                return album
        lms_info = await self.lms.album(lms_album_id)
        if lms_info is None:
            return None
        votes = await self.lms.album_artist_votes(album_id=lms_album_id)
        info = correct_album_artist(lms_info, votes.get(lms_album_id))
        async with self.sm() as session, session.begin():
            album = await self._upsert(session, info, None)
        return album

    async def ensure_album_by_name(self, artist: str, title: str) -> Album:
        """Album row for a streamed album (TIDAL tracks have no LMS album id).

        Reuses the local album if it is in the library (same editorial data), otherwise
        creates a row with in_library=False so it can be enriched like any other."""
        artist, title = artist.strip(), title.strip()
        key = _key(artist, title)
        async with self.sm() as session, session.begin():
            rows = (await session.scalars(
                select(Album).where(func.lower(Album.title) == title.lower())
            )).all()
            matches = [a for a in rows if _key(a.artist_credit, a.title) == key]
            if matches:
                return max(matches, key=lambda a: (a.in_library, -a.id))
            album = Album(title=title, artist_credit=artist, in_library=False)
            session.add(album)
            await session.flush()
            artist_row = await EnrichmentService.upsert_artist(session, mbid=None, name=artist)
            session.add(AlbumArtist(album_id=album.id, artist_id=artist_row.id, position=0))
            return album

    # --------------------------------------------------------- single artist

    async def ensure_artist_by_lms(self, contributor_id: int) -> Artist | None:
        """Artist row for any LMS contributor – also track artists and guests the album sync never sees."""
        async with self.sm() as session:
            artist = await session.scalar(select(Artist).where(Artist.lms_contributor_id == contributor_id))
            if artist:
                return artist
        info = await self.lms.artist(contributor_id)
        if info is None:
            return None
        async with self.sm() as session, session.begin():
            artist = await EnrichmentService.upsert_artist(session, mbid=None, name=info.artist)
            artist.lms_contributor_id = contributor_id
            artist.in_library = True
            return artist

    async def ensure_artist_by_name(self, name: str, mbid: str | None = None) -> Artist:
        """Artist row for a plain name (TIDAL subtitles, track artists without ids).

        Prefers a known row of that name; otherwise asks LMS whether the library has the
        contributor (so "own albums" work); otherwise creates a row to enrich from MusicBrainz.
        With an mbid (links in Wikipedia bios carry one) namesakes are kept apart."""
        name = name.strip()
        if mbid:
            async with self.sm() as session:
                known = await session.scalar(select(Artist).where(Artist.mbid == mbid))
            if known is not None:
                return known
            artist = await self.ensure_artist_by_name(name)
            async with self.sm() as session, session.begin():
                if artist.mbid is None:
                    row = await session.get(Artist, artist.id)
                    row.mbid = mbid
                    return row
                return await EnrichmentService.upsert_artist(session, mbid=mbid, name=name)  # a namesake
        async with self.sm() as session:
            rows = (await session.scalars(select(Artist).where(func.lower(Artist.name) == name.lower()))).all()
        if rows:
            return max(rows, key=lambda a: (a.in_library, a.lms_contributor_id is not None, a.mbid is not None, -a.id))
        contributor_id = None
        try:
            hits = await self.lms.artists(query=name, limit=20)
            exact = [a for a in hits if normalize(a.artist) == normalize(name)]
            contributor_id = exact[0].id if exact else None
        except LMSError:
            pass
        async with self.sm() as session, session.begin():
            artist = await EnrichmentService.upsert_artist(session, mbid=None, name=name)
            if contributor_id is not None:
                artist.lms_contributor_id = contributor_id
                artist.in_library = True
            return artist

    async def _upsert(
        self,
        session: AsyncSession,
        info: LMSAlbum,
        by_key: dict[tuple[str, str], list[Album]] | None,
        lms_artist: str | None = None,
    ) -> Album:
        """lms_artist: LMS' own (uncorrected) album artist, to find rows stored before a correction."""
        album = None
        if by_key is not None:
            candidates = by_key.get(_key(info.artist, info.album)) or (
                by_key.get(_key(lms_artist, info.album)) if lms_artist is not None else None
            ) or []
            album = candidates.pop(0) if candidates else None
        else:
            album = await session.scalar(
                select(Album)
                .where(or_(Album.lms_album_id == info.id, Album.lms_album_id.is_(None)))
                .where(Album.title == info.album, Album.artist_credit == (info.artist or ""))
                .limit(1)
            )
        if album is None:
            album = Album(title=info.album, artist_credit=info.artist or "", first_release_year=info.year or None)
            session.add(album)
        album.lms_album_id = info.id
        album.in_library = True
        album.title = info.album
        album.artist_credit = info.artist or album.artist_credit
        if not album.first_release_year and info.year:
            album.first_release_year = info.year
        await session.flush()

        contributor_id = _first_id(info.artist_id)
        if info.artist:
            artist = None
            if contributor_id is not None:
                artist = await session.scalar(select(Artist).where(Artist.lms_contributor_id == contributor_id))
            if artist is None and by_key is not None:
                # known under another spelling: the album's own artist, if it lost its id in rekey_artists
                artist = await session.scalar(
                    select(Artist).join(AlbumArtist, AlbumArtist.artist_id == Artist.id)
                    .where(AlbumArtist.album_id == album.id, AlbumArtist.position == 0, Artist.id.in_(self._lost))
                )
            if artist is None:
                artist = await EnrichmentService.upsert_artist(session, mbid=None, name=info.artist)
            artist.lms_contributor_id = contributor_id
            artist.in_library = True
            link = await session.get(AlbumArtist, (album.id, artist.id))
            has_any = await session.scalar(select(AlbumArtist).where(AlbumArtist.album_id == album.id).limit(1))
            if link is None and has_any is None:
                session.add(AlbumArtist(album_id=album.id, artist_id=artist.id, position=0))
        return album

    async def _contributors(self) -> list[LMSArtist]:
        contributors: list[LMSArtist] = []
        while True:
            found = await self.lms.artists(start=len(contributors), limit=PAGE)
            contributors.extend(found)
            if len(found) < PAGE:
                return contributors

    # ---------------------------------------------------------------- cleanup

    async def stale_artists(self) -> list[StaleArtist]:
        """Artists still marked as owned although Lyrion no longer has them. Reliable after a sync."""
        contributors = await self._contributors()
        if not contributors:
            return []  # nothing to compare with: rather no answer than "everything"
        async with self.sm() as session:
            return await _stale_artists(session, contributors)

    async def forget_artists(self, artist_ids: set[int]) -> int:
        """Take the owned mark off these artists, as far as they are (still) stale. The row stays, with bio
        and picture: play history and "similar artists" use it, and the artist may come back."""
        async with self._lock:
            contributors = await self._contributors()
            if not contributors:
                return 0
            async with self.sm() as session, session.begin():
                ids = [a.id for a in await _stale_artists(session, contributors) if a.id in artist_ids]
                for artist_id in ids:
                    artist = await session.get(Artist, artist_id)
                    artist.in_library = False
                    artist.lms_contributor_id = None
        log.info("library cleanup: %d artists no longer in the library", len(ids))
        return len(ids)

    # -------------------------------------------------------------- full sync

    async def sync(self, *, force: bool = False) -> dict:
        async with self._lock:
            status = await self.lms.server_status()
            lastscan = str(status.lastscan or "")
            async with self.sm() as session:
                stored = await session.get(AppState, STATE_LASTSCAN)
            if not force and stored and stored.value == lastscan:
                result = {"skipped": True, "reason": "library unchanged", "lastscan": lastscan}
                self.last_result, self.last_run = result, now_utc()
                return result

            lms_albums: list[LMSAlbum] = []
            start = 0
            while True:
                page = await self.lms.albums(start=start, limit=PAGE, sort="artistalbum")
                lms_albums.extend(page)
                if len(page) < PAGE:
                    break
                start += PAGE
            if not lms_albums and stored:
                # a freshly set up LMS or a missing music disk, not a library somebody emptied:
                # keep what is known and look again next time
                result = {"skipped": True, "reason": "library empty", "lastscan": lastscan}
                self.last_result, self.last_run = result, now_utc()
                return result
            contributors = await self._contributors()
            votes = await self.lms.album_artist_votes()
            corrected = 0

            async with self.sm() as session, session.begin():
                existing = (await session.scalars(select(Album))).all()
                existing_ids = {a.id for a in existing}
                by_key: dict[tuple[str, str], list[Album]] = defaultdict(list)
                old_ids = {a.lms_album_id: a for a in existing if a.lms_album_id is not None}
                artists = (await session.scalars(
                    select(Artist).where(or_(Artist.lms_contributor_id.is_not(None), Artist.in_library.is_(True)))
                )).all()
                had_id = {a.id for a in artists if a.lms_contributor_id is not None}
                artists_rekeyed = rekey_artists(
                    list(artists), contributors, Counter(_first_id(a.artist_id) for a in lms_albums)
                ) if contributors else 0
                self._lost = {a.id for a in artists if a.id in had_id and a.lms_contributor_id is None}
                for album in existing:
                    by_key[_key(album.artist_credit, album.title)].append(album)
                    album.lms_album_id = None  # re-keyed below
                await session.flush()
                seen: set[int] = set()
                for lms_info in lms_albums:
                    info = correct_album_artist(lms_info, votes.get(lms_info.id))
                    corrected += info is not lms_info
                    album = await self._upsert(session, info, by_key, lms_artist=lms_info.artist)
                    seen.add(album.id)
                await self._rekey_history(session, old_ids)
                created = len(seen - existing_ids)
                removed = 0
                for album in existing:
                    if album.id not in seen and album.in_library:
                        album.in_library = False
                        removed += 1
                state = await session.get(AppState, STATE_LASTSCAN)
                if state is None:
                    session.add(AppState(key=STATE_LASTSCAN, value=lastscan))
                else:
                    state.value = lastscan

            queued = await self.enqueue_stale()
            result = {
                "skipped": False, "albums": len(lms_albums), "new_rows": created,
                "removed": removed, "artist_corrected": corrected,
                "artists_rekeyed": artists_rekeyed, "queued": queued, "lastscan": lastscan,
            }
            self.last_result, self.last_run = result, now_utc()
            log.info("library sync: %s", result)
            return result

    @staticmethod
    async def _rekey_history(session: AsyncSession, old_ids: dict[int, Album]) -> None:
        """The play history links to LMS album ids too: follow the albums to their new ones."""
        if all(a.lms_album_id == old for old, a in old_ids.items()):
            return
        plays = (await session.scalars(select(PlayHistory).where(PlayHistory.lms_album_id.is_not(None)))).all()
        for play in plays:
            album = old_ids.get(play.lms_album_id)
            if play.album_id is not None:
                album = await session.get(Album, play.album_id) or album
            play.lms_album_id = album.lms_album_id if album else None

    async def enqueue_stale(self, limit: int = 2000) -> int:
        """Queue library albums/artists that were never enriched or whose data expired.

        Artists first: a bio is one quick Wikipedia request, while each album costs several
        rate-limited MusicBrainz calls – otherwise artist pages stay empty for hours."""
        now = now_utc()
        required = dict(REQUIRED_PROVIDERS)
        if self.settings.background_reviews:
            # albums identified before reviews ran in the background still need their reviews
            # (switched-off sources excluded, or every album would be queued again on each run)
            disabled = self.enrichment.disabled_providers()
            required["album"] = [
                *required["album"],
                *(p.name for p in self.enrichment.providers.reviews
                  if getattr(p, "enabled", True) and p.name not in disabled),
            ]
        async with self.sm() as session:
            queued = 0
            for kind, model in (("artist", Artist), ("album", Album)):
                fresh = select(FetchState.entity_id).where(
                    FetchState.entity_type == kind, FetchState.expires_at > now
                )
                expired = select(FetchState.entity_id).where(
                    FetchState.entity_type == kind, FetchState.expires_at <= now
                )
                # a provider added later (ListenBrainz) must reach entities enriched before it existed
                missing = [
                    model.id.not_in(
                        select(FetchState.entity_id).where(FetchState.entity_type == kind, FetchState.provider == p)
                    )
                    for p in required[kind]
                ]
                ids = (
                    await session.scalars(
                        select(model.id)
                        .where(model.in_library.is_(True))
                        .where(or_(model.id.not_in(fresh), model.id.in_(expired), *missing))
                        .limit(limit)
                    )
                ).all()
                for entity_id in ids:
                    queued += self.enrichment.request(kind, entity_id, PRIO_BACKGROUND)
        return queued

    async def run_loop(self) -> None:
        await asyncio.sleep(10)  # let the app start first
        while True:
            try:
                await self.sync()
                await self.enqueue_stale()
            except LMSError as exc:
                log.warning("library sync skipped: %s", exc)
            except Exception:
                log.exception("library sync failed")
            await asyncio.sleep(self.settings.library_sync_interval_s)
