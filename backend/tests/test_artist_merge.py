"""Cat Power was shown as "Chan Marshall": a songwriting credit under her real name created a
second artist row, and identifying her albums linked them to it instead of the library artist."""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.db.models import Album, AlbumArtist, Artist, ArtistTag, Credit, FetchState
from app.providers.base import ArtistInfo, ReleaseGroupMatch
from app.providers.musicbrainz import _credit_from_rel
from app.services.artist_merge import merge_artists, same_artist, split_pairs
from app.services.enrichment import EnrichmentService

MBID = "05755bf1-380c-487f-983f-d1a02401fa28"


def _run(client, fn):
    async def go():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            return await fn(session)

    return asyncio.run(go())


async def _seed(session):
    lib = Artist(name="Cat Power", lms_contributor_id=7586, in_library=True)
    mb = Artist(name="Chan Marshall", mbid=MBID)
    album = Album(title="The Greatest", artist_credit="Cat Power", lms_album_id=2320, in_library=True)
    session.add_all([lib, mb, album])
    await session.flush()
    session.add_all([
        AlbumArtist(album_id=album.id, artist_id=mb.id, position=0),
        Credit(album_id=album.id, artist_id=mb.id, role="composer"),
        ArtistTag(artist_id=mb.id, tag="indie", weight=3, source="listenbrainz"),
        ArtistTag(artist_id=lib.id, tag="indie", weight=1, source="listenbrainz"),  # would duplicate
        FetchState(provider="wikipedia", entity_type="artist", entity_id=lib.id, status="not_found",
                   expires_at=album.created_at or __import__("datetime").datetime.now()),
    ])
    await session.flush()
    return lib.id, mb.id, album.id


def test_names_match_across_spellings():
    assert same_artist("Cat Power", "Cat Power")
    assert same_artist("Antonio Carlos Jobim", "Antônio Carlos Jobim")
    assert same_artist("Gil Scott-Heron", "Gil Scott‐Heron")  # MusicBrainz hyphen U+2010
    assert same_artist("Ryo Fukui", "福居良", "Ryo Fukui")  # credited name on the release
    assert not same_artist("Frank Tovey", "Frank Tovey & the Pyros")
    assert not same_artist("Muddy Waters", "McKinley Morganfield", None)


def test_merge_keeps_library_row_and_name(client):
    lib_id, mb_id, album_id = _run(client, _seed)

    async def check_pairs(session):
        return [(lib.name, mb.name) for lib, mb, _ in await split_pairs(session)]

    assert _run(client, check_pairs) == [("Cat Power", "Chan Marshall")]

    async def merge(session):
        lib, mb = await session.get(Artist, lib_id), await session.get(Artist, mb_id)
        await merge_artists(session, keep=lib, drop=mb)

    _run(client, merge)

    async def state(session):
        lib = await session.get(Artist, lib_id)
        return {
            "name": lib.name, "mbid": lib.mbid,
            "gone": await session.get(Artist, mb_id) is None,
            "album_artist": await session.scalar(select(AlbumArtist.artist_id).where(AlbumArtist.album_id == album_id)),
            "credit": await session.scalar(select(Credit.artist_id)),
            "tags": len((await session.scalars(select(ArtistTag).where(ArtistTag.artist_id == lib_id))).all()),
            "fetch": len((await session.scalars(select(FetchState))).all()),
        }

    assert _run(client, state) == {"name": "Cat Power", "mbid": MBID, "gone": True, "album_artist": lib_id,
                                   "credit": lib_id, "tags": 1, "fetch": 0}


def test_identify_links_library_artist_by_credited_name(client):
    lib_id, _, album_id = _run(client, _seed)

    async def relink(session):  # as after library sync: album linked to the library artist
        link = await session.scalar(select(AlbumArtist).where(AlbumArtist.album_id == album_id))
        link.artist_id = lib_id
        match = ReleaseGroupMatch("rg-greatest", "The Greatest", "Cat Power", artists=[
            ArtistInfo(MBID, "Cat Power", "Cat Power", credited_as="Cat Power")])
        await EnrichmentService._apply_identify(EnrichmentService, session, album_id, match)
        artists = (await session.scalars(select(Artist).order_by(Artist.id))).all()
        linked = await session.scalar(select(AlbumArtist.artist_id).where(AlbumArtist.album_id == album_id))
        return [(a.name, a.mbid) for a in artists], linked

    artists, linked = _run(client, relink)
    assert artists == [("Cat Power", MBID)] and linked == lib_id


def test_credit_rows_use_the_musicbrainz_name():
    rel = {"target-type": "artist", "type": "composer", "target-credit": "Chan Marshall",
           "artist": {"id": MBID, "name": "Cat Power"}}
    assert _credit_from_rel(rel).artist_name == "Cat Power"
