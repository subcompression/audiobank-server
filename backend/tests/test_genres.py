"""/api/genres: artists by tag, and tag search."""

from __future__ import annotations

from app.db.models import Artist, ArtistTag


def _seed(client):
    async def go():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            mine = Artist(name="Julien Baker", in_library=True)
            other = Artist(name="Phoebe Bridgers", in_library=False)
            third = Artist(name="Lucy Dacus", in_library=True)
            s.add_all([mine, other, third])
            await s.flush()
            for a, tag in ((mine, "Indie Folk"), (other, "indie folk"), (mine, "emo"), (other, "emo"), (third, "indie rock")):
                s.add(ArtistTag(artist_id=a.id, tag=tag, weight=3, source="listenbrainz"))

    client.portal.call(go)


def test_genre_lists_artists_yours_first(client):
    _seed(client)
    body = client.get("/api/genres", params={"tag": "indie folk"}).json()
    assert [a["name"] for a in body["artists"]] == ["Julien Baker", "Phoebe Bridgers"]
    assert body["count"] == 2 and body["in_library"] == 1
    assert body["related"] == ["emo"]


def test_genre_search_matches_part_of_the_name(client):
    _seed(client)
    tags = [g["tag"] for g in client.get("/api/genres/search", params={"q": "indie"}).json()["genres"]]
    assert tags[0] == "indie folk" and "indie rock" in tags
