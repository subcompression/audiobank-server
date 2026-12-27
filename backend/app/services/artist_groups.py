"""One entry per artist, however the files spell the name.

Lyrion lists every spelling in the tags as an artist of its own: "Acetone" and "ACETONE", "The Clash"
and "Clash, The", and joint credits like "A Winged Victory for the Sullen, Adam Wiltzie, Dustin
O'Halloran". Here they are put together for display; neither Lyrion's library nor the files change.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select

from app.db.models import Artist, ArtistBio
from app.lms.client import LMSError
from app.lms.models import Artist as LMSArtist

CACHE_S = 300.0

_SUFFIX_ARTICLE = re.compile(r"^(.*), (the|die|der|das|les|la|le)$", re.IGNORECASE)
_FEATURING = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+", re.IGNORECASE)
_BAND_LIST = re.compile(r"&|\+|\b(?:and|und|y|et)\b", re.IGNORECASE)


def artist_key(name: str) -> str:
    """Equal for spellings of one name: case, accents, punctuation and "The" don't count."""
    text = name.strip()
    if m := _SUFFIX_ARTICLE.match(text):
        text = f"{m.group(2)} {m.group(1)}"
    text = unicodedata.normalize("NFKD", text).casefold().replace("&", " and ")
    text = "".join(c for c in text if not unicodedata.combining(c))
    # an apostrophe or dot joins nothing: "Jr." = "Jr", "O’Halloran" = "O'Halloran"
    words = re.sub(r"[^\w]+", " ", text).split()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return " ".join(words) or name.strip().casefold()  # "!!!" has nothing but punctuation


def credit_parts(name: str) -> list[str]:
    """The artists of a joint credit ("A, B, C", "A feat. B"), or [] when it is a single name.
    "Earth, Wind & Fire" and "Crosby, Stills, Nash & Young" are bands, "Clash, The" one name."""
    if _SUFFIX_ARTICLE.match(name):
        return []
    head, *guests = _FEATURING.split(name)
    parts = head.split(", ")
    if len(parts) > 1 and _BAND_LIST.search(parts[-1]):
        parts = [head]
    out = [p.strip() for p in (*parts, *guests) if p.strip()]
    return out if len(out) > 1 else []


def one_per_name(items: Iterable, name, mbid=lambda _: None) -> list:
    """The first item of every artist name, spellings aside; put the preferred ones first.
    Artists MusicBrainz tells apart both stay."""
    kept: dict[str, list] = {}
    out = []
    for item in items:
        same = kept.setdefault(artist_key(name(item)), [])
        if any(not mbid(item) or not mbid(k) or mbid(item) == mbid(k) for k in same):
            continue
        same.append(item)
        out.append(item)
    return out


@dataclass(slots=True)
class ArtistGroup:
    main: LMSArtist
    members: list[LMSArtist]  # spellings of the name
    joint: list[LMSArtist] = field(default_factory=list)  # credits together with others
    artist_id: int | None = None  # the app's row for `main`
    row_ids: list[int] = field(default_factory=list)  # the app's rows for all spellings
    image_id: int | None = None  # a row that has a photo

    @property
    def lms_ids(self) -> list[int]:
        return [a.id for a in (*self.members, *self.joint)]


@dataclass(slots=True)
class Row:
    """What the app's database knows about an artist."""

    id: int
    name: str
    mbid: str | None
    lms_id: int | None
    image: bool


def _shouting(name: str) -> bool:
    return name == name.upper() or name == name.lower()


def build_groups(found: Iterable[LMSArtist], rows: Iterable[Row]) -> list[ArtistGroup]:
    found = [a for a in found if a.artist]
    by_lms: dict[int, Row] = {}
    by_name: dict[str, Row] = {}
    for r in rows:
        if r.lms_id is not None:
            by_lms[r.lms_id] = r
        prev = by_name.get(r.name.lower())
        if prev is None or (r.image and not prev.image):
            by_name[r.name.lower()] = r

    def row_of(a: LMSArtist) -> Row | None:
        return by_lms.get(a.id) or by_name.get(a.artist.lower())

    by_key: dict[str, list[list[LMSArtist]]] = {}
    for a in found:
        row = row_of(a)
        mbid = row.mbid if row else None
        for members in (buckets := by_key.setdefault(artist_key(a.artist), [])):
            known = {r.mbid for m in members if (r := row_of(m)) and r.mbid}
            if not mbid or not known or mbid in known:
                members.append(a)
                break
        else:  # MusicBrainz knows them as different artists: namesakes stay apart
            buckets.append([a])

    groups: list[ArtistGroup] = []
    index: dict[str, ArtistGroup] = {}
    for key, buckets in by_key.items():
        for members in buckets:
            def rank(a: LMSArtist) -> tuple:
                r = row_of(a)
                return (not (r and r.mbid), not (r and r.image), _shouting(a.artist), a.id)

            ordered = sorted(members, key=rank)
            own = [r for a in ordered if (r := row_of(a))]
            photo = next((r.id for r in own if r.image), None)
            main_row = row_of(ordered[0])
            group = ArtistGroup(ordered[0], ordered, artist_id=main_row.id if main_row else None,
                                row_ids=list(dict.fromkeys(r.id for r in own)), image_id=photo)
            groups.append(group)
            index.setdefault(key, group)

    # a joint credit goes to its artists when the first of them has an entry of their own
    folded: set[int] = set()
    for group in groups:
        parts = [index.get(artist_key(p)) for p in credit_parts(group.main.artist)]
        if parts and parts[0] is not None and parts[0] is not group:
            for target in {id(p): p for p in parts if p is not None and p is not group}.values():
                target.joint.extend(group.members)
            folded.add(id(group))
    position = {a.id: i for i, a in enumerate(found)}
    return sorted((g for g in groups if id(g) not in folded), key=lambda g: position[g.main.id])


class ArtistGroups:
    """The grouped album artists of the library, kept for a few minutes."""

    def __init__(self, sessionmaker, lms) -> None:
        self.sm = sessionmaker
        self.lms = lms
        self._at = 0.0
        self._groups: list[ArtistGroup] = []
        self._by_lms: dict[int, ArtistGroup] = {}
        self._by_row: dict[int, ArtistGroup] = {}

    async def all(self, *, fresh: bool = False) -> list[ArtistGroup]:
        if fresh or not self._at or time.monotonic() - self._at > CACHE_S:
            found = await self.lms.artists(album_artists=True, limit=10000)
            async with self.sm() as session:
                photos = set((await session.scalars(
                    select(ArtistBio.artist_id).where(ArtistBio.image_url.is_not(None))
                )).all())
                rows = [Row(i, n, m, c, i in photos) for i, n, m, c in (await session.execute(
                    select(Artist.id, Artist.name, Artist.mbid, Artist.lms_contributor_id).order_by(Artist.id)
                )).all()]
            self._groups = build_groups(found, rows)
            self._by_lms = {a.id: g for g in self._groups for a in g.members}
            self._by_row = {i: g for g in self._groups for i in g.row_ids}
            self._at = time.monotonic()
        return self._groups

    async def _ready(self) -> None:
        try:
            await self.all()
        except LMSError:  # artist pages also work without Lyrion, with what was known last
            pass

    async def of_lms(self, contributor_id: int) -> ArtistGroup | None:
        await self._ready()
        return self._by_lms.get(contributor_id)

    async def of_row(self, artist_id: int) -> ArtistGroup | None:
        await self._ready()
        return self._by_row.get(artist_id)
