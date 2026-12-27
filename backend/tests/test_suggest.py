"""GET /api/suggest: artist and album suggestions while typing."""

from __future__ import annotations

from app.db.models import Album, Artist


def _seed(client):
    async def go():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            s.add_all([
                Artist(name="Sophie Hunger", in_library=True),
                Artist(name="Sophie Ellis-Bextor", in_library=False),
                Artist(name="Lisa Sophia", in_library=True),  # a later word starts with "soph"
                Artist(name="Philosophy Band", in_library=True),  # "soph" inside a word
                Artist(name="Sophia Kennedy", in_library=True),
                Album(title="Halluzinationen", artist_credit="Sophie Hunger", in_library=True, lms_album_id=7),
                Album(title="Halluzinationen", artist_credit="Sophie Hunger", in_library=True, lms_album_id=8),
                Album(title="Hall of Fame", artist_credit="Someone", in_library=False),
            ])

    client.portal.call(go)


def test_suggest_artists_prefix_and_library_first(client):
    _seed(client)
    names = [a["name"] for a in client.get("/api/suggest", params={"q": "soph"}).json()["artists"]]
    assert names == ["Sophie Hunger", "Sophia Kennedy", "Sophie Ellis-Bextor", "Lisa Sophia", "Philosophy Band"]


def test_suggest_albums_library_only_and_deduped(client):
    _seed(client)
    albums = client.get("/api/suggest", params={"q": "hall"}).json()["albums"]
    assert [a["title"] for a in albums] == ["Halluzinationen"]


def test_suggest_escapes_wildcards(client):
    _seed(client)
    assert client.get("/api/suggest", params={"q": "%"}).json() == {"artists": [], "albums": []}


def test_suggest_tidal_artists(client):
    from app.lms.tidal import TidalItem

    class FakeTidal:
        async def installed(self):
            return True

        async def search(self, q, *, player_id=None, limit=20, kinds=()):
            assert kinds == ("artists",)
            return {"artists": [TidalItem(item_id="1", title="Britney Spears", image="/imageproxy/x/image.jpg")]}

    client.app.state.settings.tidal_enabled = True
    client.app.state.tidal = FakeTidal()
    body = client.get("/api/suggest/tidal", params={"q": "britney"}).json()
    assert body == {"status": "ok", "artists": [{"name": "Britney Spears", "image": "/imageproxy/x/image.jpg"}]}