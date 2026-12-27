"""One person, two artist rows: the library artist (named as tagged, no MBID) and a MusicBrainz
row (MBID, named as MusicBrainz or a credit spelled it – "Chan Marshall" for Cat Power,
"Antônio Carlos Jobim", "福居良"). Merging keeps the library row and its name, takes over the
MBID and everything that pointed at the other row."""

from __future__ import annotations

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Album, AlbumArtist, Artist, Base, FetchState
from app.providers.matching import normalize


def _artist_refs() -> list[tuple]:
    """(table, column) for every foreign key to artists.id."""
    return [
        (table, column)
        for table in Base.metadata.sorted_tables
        for column in table.columns
        for fk in column.foreign_keys
        if fk.column.table.name == "artists" and table.name != "artists"
    ]


async def merge_artists(session: AsyncSession, keep: Artist, drop: Artist) -> None:
    """Move everything from `drop` to `keep` and delete `drop`. Rows that would duplicate one
    `keep` already has (same tag, same album …) are dropped."""
    if keep.id == drop.id:
        return
    mbid = drop.mbid
    drop.mbid = None  # unique: free it before `keep` takes it
    await session.flush()
    for table, column in _artist_refs():
        await session.execute(
            update(table).where(column == drop.id).values({column.name: keep.id}).prefix_with("OR IGNORE")
        )
        await session.execute(delete(table).where(column == drop.id))
    keep.mbid = keep.mbid or mbid
    for field in ("sort_name", "disambiguation", "wikidata_id", "tidal_artist_id", "lms_contributor_id"):
        if getattr(keep, field) is None:
            setattr(keep, field, getattr(drop, field))
    keep.in_library = keep.in_library or drop.in_library
    # fetch again with the MBID (bio, similar artists …)
    await session.execute(
        delete(FetchState).where(FetchState.entity_type == "artist", FetchState.entity_id.in_([keep.id, drop.id]))
    )
    await session.flush()
    session.expunge(drop)
    await session.execute(delete(Artist).where(Artist.id == drop.id))


# MusicBrainz writes typographic hyphens and quotes ("Gil Scott‐Heron", "Bear’s Den")
_TYPOGRAPHY = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015"} | {"\u2018": "'", "\u2019": "'",
                                                                                         "\u201c": '"', "\u201d": '"'})


def _key(name: str) -> str:
    return normalize(name.translate(_TYPOGRAPHY))


def same_artist(library_name: str, *mb_names: str | None) -> bool:
    """The library's spelling matches the MusicBrainz name or the name the release is credited to."""
    lib = _key(library_name)
    return bool(lib) and any(n and _key(n) == lib for n in mb_names)


async def split_pairs(session: AsyncSession) -> list[tuple[Artist, Artist, Album]]:
    """(library row, MusicBrainz row, an album) where an owned album is linked to an MBID-only row
    while the library row of its tagged artist has no MBID. Whether they are one person is for the
    caller to decide (`same_artist`)."""
    rows = (
        await session.execute(
            select(Album, Artist)
            .join(AlbumArtist, (AlbumArtist.album_id == Album.id) & (AlbumArtist.position == 0))
            .join(Artist, Artist.id == AlbumArtist.artist_id)
            .where(Album.in_library.is_(True), Artist.mbid.is_not(None), Artist.lms_contributor_id.is_(None))
        )
    ).all()
    library = {
        a.name.lower(): a
        for a in (
            await session.scalars(select(Artist).where(Artist.mbid.is_(None), Artist.lms_contributor_id.is_not(None)))
        ).all()
    }
    seen: set[tuple[int, int]] = set()
    out = []
    for album, mb in rows:
        lib = library.get((album.artist_credit or "").lower())
        if lib is not None and lib.name.lower() != mb.name.lower() and (lib.id, mb.id) not in seen:
            seen.add((lib.id, mb.id))
            out.append((lib, mb, album))
    return out
