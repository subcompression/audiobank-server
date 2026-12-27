"""Artist pictures from TIDAL where Wikipedia has none."""

from __future__ import annotations

import httpx
import pytest

from app.db.models import Artist, ArtistBio
from app.lms.tidal import TidalItem
from app.services import tidal_photos
from app.services.artist_groups import ArtistGroups
from app.services.tidal_photos import TidalPhotos


def _pic(n: str) -> str:
    return f"/imageproxy/http%3A%2F%2Fresources.tidal.com%2Fimages%2F{n}%2F750x750.jpg/image.jpg"


ON_TIDAL = {
    "Acetone": [("Yo La Tengo", _pic("wrong")), ("ACETONE", _pic("acetone"))],
    "Savoy Grand": [("Savoy Grand", "plugins/TIDAL/html/logo.png"), ("Savoy", _pic("savoy"))],
    "Crazy Horse": [("Crazy Horse", _pic("horse"))],
    "Ella Fitzgerald": [("Ella Fitzgerald", _pic("ella"))],
}


class FakeTidal:
    def __init__(self):
        self.asked = []

    async def search(self, query, *, limit, kinds):
        self.asked.append(query)
        return {"artists": [TidalItem(item_id="1", title=t, image=i) for t, i in ON_TIDAL.get(query, [])]}


@pytest.fixture
def seeded(client, fake_lms, monkeypatch):
    monkeypatch.setattr(tidal_photos, "PAUSE_S", 0)
    names = ["Acetone", "Savoy Grand", "Ella Fitzgerald, Joe Pass", "Various Artists", "Adele"]
    fake_lms.contributors = [{"id": i, "artist": n} for i, n in enumerate(names, 1)]
    fake_lms.contributors.append({"id": 9, "artist": "Crazy Horse"})  # not in the database yet

    async def seed():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            s.add_all([Artist(name=n, lms_contributor_id=i, in_library=True) for i, n in enumerate(names, 1)])
            await s.flush()
            s.add(ArtistBio(artist_id=5, source="wikipedia", lang="de", title="Adele", summary="Sängerin",
                            source_url="u", image_url="https://upload.wikimedia.org/a.jpg"))

    client.portal.call(seed)
    return client


def test_pictures_for_artists_without_photo(seeded, fake_lms):
    state = seeded.app.state
    tidal = FakeTidal()
    photos = TidalPhotos(state.db_sessionmaker, tidal, ArtistGroups(state.db_sessionmaker, state.lms),
                         state.library_sync)
    assert seeded.portal.call(photos.run) == 3
    assert "Adele" not in tidal.asked and "Various Artists" not in tidal.asked
    images = {a["name"]: a["image"] for a in seeded.get("/api/library/artists").json()}
    assert images == {"Acetone": True, "Savoy Grand": False, "Ella Fitzgerald, Joe Pass": True,
                      "Various Artists": False, "Adele": True, "Crazy Horse": True}
    page = seeded.get("/api/artists/lms/1").json()
    assert page["bio"] is None and page["image"] == {"url": "/api/artists/1/image", "credit_url": None}

    tidal.asked.clear()
    assert seeded.portal.call(photos.run) == 0
    assert tidal.asked == []  # what TIDAL doesn't have is not asked for again right away


def test_picture_is_served_through_lyrion(seeded, monkeypatch):
    async def add():
        async with seeded.app.state.db_sessionmaker() as s, s.begin():
            s.add(ArtistBio(artist_id=1, source="tidal", lang="", title="Acetone", summary="", source_url="",
                            image_url=_pic("acetone")))

    seeded.portal.call(add)
    asked = []

    async def get_path(path):
        asked.append(path)
        return httpx.Response(200, content=b"img", headers={"content-type": "image/jpeg"})

    monkeypatch.setattr(seeded.app.state.lms, "get_path", get_path)
    r = seeded.get("/api/artists/1/image")
    assert (r.status_code, r.content) == (200, b"img")
    assert asked == [_pic("acetone").replace("/image.jpg", "/image_600x600_o.jpg")]
