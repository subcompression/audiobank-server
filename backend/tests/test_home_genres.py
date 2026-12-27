from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import Artist, ArtistBio, ArtistTag, PlayHistory
from app.lms.tidal import TidalClient, TidalItem


def _db(c, fn):
    async def run():
        async with c.app.state.db_sessionmaker() as session, session.begin():
            return await fn(session)
    return c.portal.call(run)


def _library(c):
    """Twelve rock bands; three of them are shoegaze and played a lot, three are alt-country."""
    async def fill(session):
        artists = [Artist(name=f"Band {i}", in_library=True) for i in range(12)]
        session.add_all(artists)
        await session.flush()
        for a in artists:
            session.add(ArtistTag(artist_id=a.id, tag="rock", weight=5, source="lb"))
        for a in artists[:3]:
            session.add(ArtistTag(artist_id=a.id, tag="shoegaze", weight=4, source="lb"))
        for a in artists[3:6]:
            session.add(ArtistTag(artist_id=a.id, tag="alt-country", weight=4, source="lb"))
        for a in artists[:6]:
            session.add(ArtistBio(artist_id=a.id, source="wikipedia", lang="en", title=a.name, summary="",
                                  source_url="https://example.org", image_url=f"https://upload.wikimedia.org/{a.id}.jpg"))
        now = datetime.now(UTC)
        session.add_all([PlayHistory(played_at=now - timedelta(hours=i), player_id="p", artist=artists[i % 3].name,
                                     title=f"t{i}") for i in range(30)])
        return [a.id for a in artists]
    return _db(c, fill)


def test_genres_for_you_prefer_what_you_play_and_specific_genres(client):
    ids = _library(client)
    genres = client.get("/api/home/genres").json()
    tags = [g["tag"] for g in genres]
    assert tags[:2] == ["shoegaze", "alt-country"]  # played most; "rock" is on every artist, so it says little
    assert "rock" not in tags[:2]
    shoegaze, country = genres[0], genres[1]
    assert shoegaze["artists"] == 3 and shoegaze["image_artist_id"] in ids[:3]
    assert country["image_artist_id"] in ids[3:6]
    assert shoegaze["image_artist_id"] != country["image_artist_id"]


def test_tidal_mixes_come_from_the_personal_mixes_menu(client, monkeypatch):
    async def mixes(self, *, player_id=None):
        return [TidalItem(item_id="0.1.0", title="My Daily Discovery", type="playlist",
                          url="tidal://mix:01abc", image="/imageproxy/x/image.png", playable=True),
                TidalItem(item_id="0.1.1", title="My Mix 1", subtitle="Shaking Hand, Dry Cleaning",
                          type="playlist", url="tidal://mix:02def", playable=True)]

    async def installed(self):
        return True
    monkeypatch.setattr(TidalClient, "my_mixes", mixes)
    monkeypatch.setattr(TidalClient, "installed", installed)
    monkeypatch.setattr(client.app.state.settings, "tidal_enabled", True)
    data = client.get("/api/tidal/mixes").json()
    assert data["status"] == "ok"
    assert [m["title"] for m in data["items"]] == ["My Daily Discovery", "My Mix 1"]
    assert data["items"][1]["subtitle"] == "Shaking Hand, Dry Cleaning"
