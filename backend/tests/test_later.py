from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.api.later import item_key, played


def _play(album, artist, minutes):
    return SimpleNamespace(album=album, artist=artist, played_at=datetime(2026, 12, 19, 12, tzinfo=UTC) + timedelta(minutes=minutes))


ITEM = {"artist": "Big Harp", "title": "Runs to Blue", "added_at": "2026-12-19T12:00:00+00:00"}


def test_played_only_after_it_was_added():
    assert not played(ITEM, [_play("Runs to Blue", "Big Harp", -5)])
    assert played(ITEM, [_play("Runs To Blue", "Big Harp", 5)])


def test_played_needs_same_album_and_artist():
    assert not played(ITEM, [_play("Chain Letters", "Big Harp", 5)])
    assert not played(ITEM, [_play("Runs to Blue", "Someone Else", 5)])
    assert played(ITEM, [_play("Runs to Blue", "Big Harp feat. Friends", 5)])


def test_key_ignores_case_and_punctuation():
    assert item_key("Big Harp", "Runs to Blue") == item_key("big harp", "Runs To Blue!")


def test_remembered_artist_stays_and_has_its_own_key():
    artist = {"kind": "artist", "artist": "Big Harp", "title": "", "added_at": "2026-12-19T12:00:00+00:00"}
    assert not played(artist, [_play("Runs to Blue", "Big Harp", 5)])
    assert item_key("Big Harp", "", "artist") != item_key("Big Harp", "")


def test_remember_artist_roundtrip(client):
    body = {"kind": "artist", "artist": "Kevin Morby", "href": "#/artist/42", "cover": "/api/artists/42/image"}
    assert client.post("/api/later", json=body).json() == {"saved": True}
    assert client.get("/api/later/status", params={"artist": "Kevin Morby", "kind": "artist"}).json() == {"saved": True}
    assert client.get("/api/later/status", params={"artist": "Kevin Morby", "title": "x"}).json() == {"saved": False}
    item = client.get("/api/later").json()["items"][0]
    assert item["kind"] == "artist" and item["cover"] == "/api/artists/42/image"
    assert client.delete("/api/later", params={"artist": "Kevin Morby", "kind": "artist"}).json() == {"saved": False}
    assert client.get("/api/later").json()["items"] == []


def test_album_still_needs_a_title(client):
    assert client.post("/api/later", json={"artist": "Kevin Morby", "href": "#/album/1"}).status_code == 422

def test_tidal_cover_is_kept(client):
    cover = "/api/lms/image?path=%2Fimageproxy%2Fhttp%253A%252F%252Fx%252Fa.jpg%2Fimage.jpg&size=300"
    body = {"artist": "Julien Baker", "title": "Little Oblivions", "href": "#/album/tidal?x=1", "cover": cover}
    client.post("/api/later", json=body)
    assert client.get("/api/later").json()["items"][0]["cover"] == cover
    client.delete("/api/later", params={"artist": "Julien Baker", "title": "Little Oblivions"})


def test_missing_cover_taken_from_tidal_link(client):
    href = "#/album/tidal?title=Little+Oblivions&image=%2Fimageproxy%2Fhttp%253A%252F%252Fx%252Fa.jpg%2Fimage.jpg"
    client.post("/api/later", json={"artist": "Julien Baker", "title": "Little Oblivions", "href": href})
    cover = client.get("/api/later").json()["items"][0]["cover"]
    assert cover == "/api/lms/image?path=%2Fimageproxy%2Fhttp%253A%252F%252Fx%252Fa.jpg%2Fimage.jpg&size=300"
    client.delete("/api/later", params={"artist": "Julien Baker", "title": "Little Oblivions"})


def test_unknown_album_stays_without_cover(client):
    client.post("/api/later", json={"artist": "Nobody", "title": "Nothing", "href": "#/album/by-name?artist=Nobody"})
    assert client.get("/api/later").json()["items"][0]["cover"] is None
    client.delete("/api/later", params={"artist": "Nobody", "title": "Nothing"})

def test_artist_saved_without_photo_gets_it_later(client):
    from app.db.models import Artist, ArtistBio

    async def add_artist():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            s.add_all([Artist(id=70, name="Chat Pile"), Artist(id=71, name="Namesake", mbid="other")])

    async def add_photos():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            s.add_all([ArtistBio(artist_id=i, source="tidal", lang="", title="x", summary="", source_url="",
                                 image_url="/imageproxy/x/image.jpg") for i in (70, 71)])

    def covers():
        return {i["artist"]: i["cover"] for i in client.get("/api/later").json()["items"]}

    client.portal.call(add_artist)
    for name, href in (("Chat Pile", "#/artist/70"), ("chat pile live", "#/artist/70"),
                       ("Namesake", "#/artist/by-name?name=Namesake&mbid=mine"), ("wifiskeleton", "#/artist/99")):
        client.post("/api/later", json={"kind": "artist", "artist": name, "href": href})
    assert set(covers().values()) == {None}
    client.portal.call(add_photos)
    assert covers() == {"Chat Pile": "/api/artists/70/image", "chat pile live": "/api/artists/70/image",
                        "Namesake": None, "wifiskeleton": None}
