"""One entry per artist, however the files spell the name."""

from __future__ import annotations

import pytest

from app.db.models import Artist, ArtistBio
from app.lms.models import Artist as LMSArtist
from app.services.artist_groups import Row, artist_key, build_groups, credit_parts


@pytest.mark.parametrize(("a", "b"), [
    ("ACETONE", "Acetone"), ("The Clash", "Clash, The"), ("Go-Betweens", "Go-Betweens, The"),
    ("Bjork", "Björk"), ("Dustin O’Halloran", "Dustin O'Halloran"), ("Ärzte, Die", "Die Ärzte"),
])
def test_spellings_of_one_name(a, b):
    assert artist_key(a) == artist_key(b)


def test_different_names_stay_different():
    assert len({artist_key(n) for n in ("!!!", "???", "The The", "MØ", "M", "Low")}) == 6


def test_credit_parts():
    assert credit_parts("A Winged Victory for the Sullen, Adam Wiltzie") == [
        "A Winged Victory for the Sullen", "Adam Wiltzie"]
    assert credit_parts("Black Sea Dahu featuring Amour sur Mars") == ["Black Sea Dahu", "Amour sur Mars"]
    for band in ("Clash, The", "Earth, Wind & Fire", "Crosby, Stills, Nash and Young", "Low"):
        assert credit_parts(band) == []


def _groups(names, rows=()):
    return build_groups([LMSArtist(id=i, artist=n) for i, n in enumerate(names, 1)], rows)


def test_joint_credits_go_to_artists_with_an_entry():
    groups = {g.main.artist: g.lms_ids for g in _groups(
        ["Earth", "Earth, Wind & Fire", "Bill Evans", "Jim Hall", "Bill Evans, Jim Hall", "Dish, Texas"])}
    assert groups == {"Earth": [1], "Earth, Wind & Fire": [2], "Bill Evans": [3, 5], "Jim Hall": [4, 5],
                      "Dish, Texas": [6]}


def test_namesakes_musicbrainz_tells_apart_stay_apart():
    rows = [Row(1, "Air", "m-1", 1, True), Row(2, "AIR", "m-2", 2, False)]
    assert len(_groups(["Air", "AIR"], rows)) == 2


def test_list_page_and_albums_across_spellings(client, fake_lms):
    fake_lms.contributors = [{"id": 1, "artist": "ACETONE"}, {"id": 2, "artist": "Acetone"},
                             {"id": 3, "artist": "Acetone, Guest"}]

    async def seed():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            s.add_all([Artist(name="ACETONE", lms_contributor_id=1, in_library=True),
                       Artist(name="Acetone", lms_contributor_id=2, in_library=True, mbid="m-1")])
            await s.flush()
            s.add(ArtistBio(artist_id=2, source="wikipedia", lang="de", title="Acetone", summary="", source_url="u", license="l",
                            image_url="https://upload.wikimedia.org/x.jpg"))

    client.portal.call(seed)
    (entry,) = client.get("/api/library/artists").json()
    assert (entry["name"], entry["lms_id"], entry["artist_id"], entry["image"]) == ("Acetone", 2, 2, True)
    assert entry["also"] == ["ACETONE", "Acetone, Guest"]
    for path in ("/api/artists/lms/1", "/api/artists/lms/2", "/api/artists/1"):
        page = client.get(path).json()
        assert (page["id"], page["lms_contributor_id"]) == (2, 2)
    fake_lms.calls.clear()
    client.get("/api/lms/albums", params={"artist_id": 1, "sort": "yearalbum"})
    asked = {a for _, c in fake_lms.calls if c[0] == "albums" for a in c if str(a).startswith("artist_id:")}
    assert asked == {"artist_id:1", "artist_id:2", "artist_id:3"}
    assert [a["name"] for a in client.get("/api/suggest", params={"q": "acet"}).json()["artists"]] == ["Acetone"]
