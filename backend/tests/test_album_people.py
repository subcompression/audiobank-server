"""POST /api/albums/{id}/people: photos for the "Mitwirkende" tab, missing bios queued."""

from __future__ import annotations

from datetime import timedelta

from app.db.models import Album, Artist, ArtistBio, Credit, FetchState
from app.services.enrichment import PRIO_CREDITS, now_utc


def _seed(client) -> dict[str, int]:
    async def go():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            album = Album(title="OK Computer", artist_credit="Radiohead", in_library=True)
            with_photo = Artist(name="Thom Yorke")
            looked_up = Artist(name="Nick Ingman")
            unknown = Artist(name="Jon Bailey")
            s.add_all([album, with_photo, looked_up, unknown])
            await s.flush()
            for a, role in ((with_photo, "vocal"), (with_photo, "composer"), (looked_up, "conductor"), (unknown, "engineer")):
                s.add(Credit(album_id=album.id, artist_id=a.id, role=role))
            s.add(ArtistBio(artist_id=with_photo.id, source="wikipedia", lang="en", title="Thom Yorke", summary="…",
                            source_url="https://en.wikipedia.org/wiki/Thom_Yorke",
                            image_url="https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/T.jpg/960px-T.jpg"))
            s.add(FetchState(provider="wikipedia", entity_type="artist", entity_id=looked_up.id, status="not_found",
                             expires_at=now_utc() + timedelta(days=30)))
            return {"album": album.id, "photo": with_photo.id, "done": looked_up.id, "new": unknown.id}

    return client.portal.call(go)


def test_people_photos_queue_only_unknown(client):
    ids = _seed(client)
    queued: list[tuple] = []
    enrichment = client.app.state.enrichment
    enrichment.request = lambda kind, entity_id, prio=5: queued.append((kind, entity_id, prio)) or True

    body = client.post(f"/api/albums/{ids['album']}/people").json()
    assert body["with_image"] == [ids["photo"]]
    assert body["pending"] == [ids["new"]]
    assert queued == [("artist", ids["new"], PRIO_CREDITS)]


def test_people_photos_empty_album(client):
    assert client.post("/api/albums/999999/people").json() == {"with_image": [], "pending": []}


def test_popular_albums_linked_to_known_album(client):
    async def go():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            artist = Artist(name="Kevin Morby", mbid="mb-km")
            album = Album(title="Singing Saw", artist_credit="Kevin Morby", in_library=True, mbid_release_group="rg-saw")
            s.add_all([artist, album])
            await s.flush()
            return artist.id

    artist_id = client.portal.call(go)

    class FakeMB:
        async def popular_albums(self, mbid, limit):
            assert mbid == "mb-km"
            return [{"mbid": "rg-saw", "title": "Singing Saw", "year": 2016, "artist_credit": "Kevin Morby", "editions": 9},
                    {"mbid": "rg-city", "title": "City Music", "year": 2017, "artist_credit": "Kevin Morby", "editions": 5}]

    client.app.state.providers.credits = FakeMB()
    client.app.state.providers.context.token = None  # no ListenBrainz token: MusicBrainz
    body = client.get(f"/api/artists/{artist_id}/popular").json()
    assert body["status"] == "ok" and body["source"] == "musicbrainz"
    assert [a["title"] for a in body["albums"]] == ["Singing Saw", "City Music"]
    assert body["albums"][0]["album"]["in_library"] is True and body["albums"][1]["album"] is None


def test_listenbrainz_top_release_groups_parsing():
    from app.providers.listenbrainz import parse_top_release_groups

    rows = [
        {"artist_mbids": ["mb-km"], "artist_name": "Kevin Morby", "release_group_mbid": "rg-city",
         "release_group": {"name": "City Music", "date": "2017-06-16", "type": "Album"},
         "total_listen_count": 900, "total_user_count": 80},
        {"artist_mbids": ["mb-km"], "artist_name": "Kevin Morby", "release_group_mbid": "rg-live",
         "release_group": {"name": "Live at X", "date": "2020", "type": "Live"}, "total_listen_count": 5000},
        {"artist_mbids": ["mb-other"], "release_group_mbid": "rg-other",
         "release_group": {"name": "Not his"}, "total_listen_count": 9999},
        {"artist_mbids": ["mb-km"], "release_group": {"mbid": "rg-saw", "name": "Singing Saw", "date": "2016"},
         "total_listen_count": 1200},
    ]
    albums = parse_top_release_groups(rows, "mb-km")
    assert [a["title"] for a in albums] == ["Singing Saw", "City Music"]
    assert albums[1]["year"] == 2017 and albums[1]["listeners"] == 80


def test_listenbrainz_preferred_when_it_answers(client):
    async def go():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            artist = Artist(name="Waxahatchee", mbid="mb-wax")
            s.add(artist)
            await s.flush()
            return artist.id

    artist_id = client.portal.call(go)

    class FakeLB:
        async def top_albums(self, mbid, limit):
            return [{"mbid": "rg-a", "title": "Saint Cloud", "year": 2020, "artist_credit": "Waxahatchee", "listens": 9},
                    {"mbid": "rg-b", "title": "Tigers Blood", "year": 2024, "artist_credit": "Waxahatchee", "listens": 5}]

    client.app.state.providers.context = FakeLB()
    body = client.get(f"/api/artists/{artist_id}/popular").json()
    assert body["source"] == "listenbrainz" and body["albums"][0]["title"] == "Saint Cloud"