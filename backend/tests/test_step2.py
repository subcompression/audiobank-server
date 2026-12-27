"""Zones (fixed volume), CLI events, library sync, enrichment pipeline, editorial views."""

from __future__ import annotations

from datetime import UTC, datetime

from app.lms.events import parse_cli_line
from app.providers import Providers
from app.providers.base import (
    AlbumCredits,
    AlbumQuery,
    ArtistContext,
    ArtistContextProvider,
    ArtistInfo,
    ArtistQuery,
    BioProvider,
    BioResult,
    CreditResult,
    CreditsProvider,
    PlaceResult,
    ProviderError,
    ReleaseGroupMatch,
    ReviewProvider,
    ReviewResult,
    SimilarArtistResult,
    TagResult,
)
from app.services.enrichment import next_expiry, pick_release_group
from app.services.events import LMSEvent
from tests.conftest import KITCHEN, PLAYER

# ===================================================================== zones


def test_fixed_volume_zone(client, fake_lms):
    r = client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "fixed", "fixed_volume": 100})
    assert r.status_code == 200 and r.json()["volume_mode"] == "fixed"
    # LMS group-volume propagation is switched off and the volume is set immediately
    assert (PLAYER, ["playerpref", "syncVolume", "0"]) in fake_lms.calls
    assert fake_lms.calls[-1] == (PLAYER, ["mixer", "volume", "100"])

    status = client.get(f"/api/players/{PLAYER}/status").json()
    assert status["volume_fixed"] is True and status["volume_max"] == 100

    r = client.post(f"/api/players/{PLAYER}/volume", json={"volume": 30})
    assert r.status_code == 409 and "100" in r.json()["detail"]

    overview = client.get("/api/players").json()
    modes = {s["player_id"]: s["volume_mode"] for s in overview["settings"]}
    assert modes == {PLAYER: "fixed", KITCHEN: "variable"}


def test_fixed_volume_is_enforced_after_external_change(client, fake_lms):
    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "fixed", "fixed_volume": 90})
    # another app turns the WiiM down via LMS
    client.app.state.lms  # noqa: B018 - app is started
    from tests.conftest import STATUS_STATE

    STATUS_STATE["mixer volume"] = 20
    fake_lms.calls.clear()
    client.portal.call(client.app.state.zones.handle_event, LMSEvent(PLAYER, ("mixer", "volume", "20")))
    assert fake_lms.calls[-1] == (PLAYER, ["mixer", "volume", "90"])

    # variable zones are left alone
    fake_lms.calls.clear()
    client.portal.call(client.app.state.zones.handle_event, LMSEvent(KITCHEN, ("mixer", "volume", "5")))
    assert all(cmd[0] != "mixer" for _, cmd in fake_lms.calls)


def test_max_volume_clamps(client, fake_lms):
    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "variable", "max_volume": 50})
    r = client.post(f"/api/players/{PLAYER}/volume", json={"volume": 80})
    assert r.json()["volume"] == 50
    assert fake_lms.calls[-1] == (PLAYER, ["mixer", "volume", "50"])


def test_zone_settings_validation(client):
    r = client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "fixed", "fixed_volume": 120})
    assert r.status_code == 422


# ================================================================ CLI events


def test_parse_cli_line():
    ev = parse_cli_line("aa%3Abb%3Acc%3Add%3Aee%3A01 mixer volume 35\n")
    assert ev == LMSEvent("aa:bb:cc:dd:ee:01", ("mixer", "volume", "35"))
    assert parse_cli_line("subscribe mixer,playlist") is None
    ev = parse_cli_line("rescan done")
    assert ev.player_id is None and ev.kind == "rescan"
    ev = parse_cli_line("aa%3Abb%3Acc%3Add%3Aee%3A01 playlist newsong So%20What 0")
    assert ev.command == ("playlist", "newsong", "So What", "0")


def _run_listener_against(server_lines: list[bytes]):
    import asyncio

    from app.lms.events import LMSCliListener
    from app.services.events import EventBus

    async def scenario():
        received: list[bytes] = []

        async def handle(reader, writer):
            received.append(await reader.readline())
            for line in server_lines:
                writer.write(line)
            await writer.drain()
            await asyncio.sleep(0.3)
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        bus = EventBus()
        queue = bus.subscribe()
        task = asyncio.create_task(LMSCliListener("127.0.0.1", port, bus).run())
        events = []
        try:
            while True:
                events.append(await asyncio.wait_for(queue.get(), 1.0))
        except TimeoutError:
            pass
        task.cancel()
        server.close()
        return received, events

    return asyncio.run(scenario())


def test_cli_listener_publishes_events():
    received, events = _run_listener_against(
        [b"subscribe mixer%2Cplaylist\n", b"aa%3Abb%3Acc%3Add%3Aee%3A01 mixer volume 42\n"]
    )
    assert received[0].startswith(b"subscribe ")
    assert events[0].kind == "listener"
    assert LMSEvent("aa:bb:cc:dd:ee:01", ("mixer", "volume", "42")) in events


def test_cli_listener_rejects_non_lms_service():
    _, events = _run_listener_against([b"SSH-2.0-OpenSSH_9.6\n", b"aa%3Abb%3Acc%3Add%3Aee%3A01 mixer volume 1\n"])
    assert events == []


# ======================================================== enrichment basics


def test_next_expiry_backoff():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert (next_expiry("listenbrainz", "ok", 0, now) - now).days == 14
    assert (next_expiry("pitchfork", "not_found", 0, now) - now).days == 14
    assert (next_expiry("wikipedia", "error", 1, now) - now).total_seconds() == 3600
    assert (next_expiry("wikipedia", "error", 3, now) - now).total_seconds() == 4 * 3600
    assert (next_expiry("wikipedia", "error", 20, now) - now).days == 7
    # MusicBrainz "server busy": retry within minutes, not hours
    assert (next_expiry("musicbrainz", "rate_limited", 1, now) - now).total_seconds() == 5 * 60
    assert (next_expiry("musicbrainz", "rate_limited", 3, now) - now).total_seconds() == 20 * 60
    assert (next_expiry("musicbrainz", "rate_limited", 30, now) - now).days == 1


def test_pick_release_group():
    q = AlbumQuery("Miles Davis", "Kind of Blue", 1959)
    matches = [
        ReleaseGroupMatch("rg-live", "Kind of Blue Live", "Miles Davis", score=95, primary_type="Album"),
        ReleaseGroupMatch("rg-1", "Kind of Blue", "Miles Davis", score=100, primary_type="Album",
                          first_release_year=1959),
        ReleaseGroupMatch("rg-x", "Kind of Blue", "Some Tribute Band", score=90),
    ]
    assert pick_release_group(q, matches).mbid == "rg-1"
    assert pick_release_group(q, [matches[2]]) is None


# ===================================================== fake providers + e2e


class FakeCredits(CreditsProvider):
    name = "musicbrainz"

    def __init__(self):
        self.calls = 0

    async def search_release_groups(self, query, limit=5):
        self.calls += 1
        if query.title != "Kind of Blue":
            return []
        return [ReleaseGroupMatch(
            "rg-kob", "Kind of Blue", "Miles Davis", score=100, primary_type="Album", first_release_year=1959,
            artists=[ArtistInfo("mb-miles", "Miles Davis", "Davis, Miles")],
        )]

    async def get_album_credits(self, release_group_mbid):
        return AlbumCredits(
            release_group_mbid, "rel-1", label="Columbia", catalog_number="CL 1355",
            credits=[
                CreditResult("Teo Macero", "mb-teo", "producer"),
                CreditResult("John Coltrane", "mb-trane", "instrument", "tenor saxophone", "recording",
                             "rec-1", "So What", 1, 1),
                CreditResult("John Coltrane", "mb-trane", "instrument", "tenor saxophone", "recording",
                             "rec-2", "Freddie Freeloader", 1, 2),
                CreditResult("Miles Davis", "mb-miles", "composer", None, "recording", "rec-1", "So What", 1, 1),
            ],
            places=[PlaceResult("CBS 30th Street Studio", "pl-1", "recorded at", "1959-03-02", "1959-04-22")],
        )

    async def lookup_artist(self, mbid):
        return ArtistInfo(mbid, "x", wikidata_id="Q93341") if mbid == "mb-miles" else None


class FakeReviews(ReviewProvider):
    name = "pitchfork"

    async def find_review(self, query):
        if query.title == "Kind of Blue":
            return ReviewResult("pitchfork", "https://pf.test/kob", "Kind of Blue", score=10.0, score_max=10.0,
                                accolade="Best New Reissue", excerpt="Essential.", match_confidence=0.95)
        return None


class FailingReviews(ReviewProvider):
    name = "uncut"

    async def find_review(self, query):
        raise ProviderError("uncut", "HTTP 500")


class FakeBio(BioProvider):
    name = "wikipedia"

    async def get_bio(self, query: ArtistQuery):
        if query.name == "Miles Davis":
            assert query.wikidata_id == "Q93341"
            return BioResult("wikipedia", "en", "Miles Davis", "Miles Dewey Davis III was ...", "https://w.test/md")
        return None


class FakeContext(ArtistContextProvider):
    name = "listenbrainz"

    async def get_artist_context(self, query):
        return ArtistContext(
            "listenbrainz", query.name, tags=[TagResult("jazz", 100), TagResult("cool jazz", 60)],
            similar=[SimilarArtistResult("John Coltrane", "mb-trane", 0.9), SimilarArtistResult("Nobody", None, 0.1)],
            listeners=1000,
        )


def _install_fakes(client) -> FakeCredits:
    credits = FakeCredits()
    providers = Providers(reviews=[FakeReviews(), FailingReviews()], bio=FakeBio(), context=FakeContext(),
                          credits=credits)
    client.app.state.providers = providers
    client.app.state.enrichment.providers = providers
    client.app.state.releases.providers = providers
    return credits


def test_library_sync_and_rekey(client, fake_lms):
    sync = client.app.state.library_sync
    result = client.portal.call(sync.sync)
    assert result["albums"] == 2 and result["new_rows"] == 2 and result["queued"] >= 2
    assert client.portal.call(sync.sync)["skipped"] is True

    # "clear library and rescan": LMS hands out new ids – rows are kept and re-keyed
    for a in fake_lms.albums:
        a["id"] += 100
    fake_lms.lastscan += 1
    result = client.portal.call(sync.sync)
    assert result["new_rows"] == 0 and result["removed"] == 0
    body = client.get("/api/albums/lms/177").json()
    assert body["title"] == "Kind of Blue" and body["lms_album_id"] == 177


def _track(album_id: str, albumartist: str, ids: str) -> dict:
    return {"album_id": album_id, "albumartist": albumartist, "albumartist_ids": ids}


def test_library_sync_uses_majority_album_artist(client, fake_lms):
    # live case: 18 tracks "Max Richter", 1 remix tagged "Dinah Washington" -> LMS picked Dinah
    fake_lms.albums.append({"id": 79, "album": "The Blue Notebooks", "artist": "Dinah Washington",
                            "artist_id": "9", "compilation": 0})
    fake_lms.albums.append({"id": 80, "album": "Jazz Hits", "artist": "Various Artists",
                            "artist_id": "1", "compilation": 1})
    # live case 2: "Neil Young & Crazy Horse" – LMS shows one of several album artists: keep it
    fake_lms.albums.append({"id": 81, "album": "Ragged Glory", "artist": "Neil Young", "artist_id": "20"})
    fake_lms.tracks = (
        [_track("79", "Max Richter", "8")] * 18 + [_track("79", "Dinah Washington", "9")]
        + [_track("80", "Miles Davis", "5")] * 3 + [_track("77", "Miles Davis", "5")] * 5
        + [_track("81", "Crazy Horse, Neil Young", "21,20")] * 10
    )
    sync = client.app.state.library_sync
    result = client.portal.call(sync.sync)
    assert result["artist_corrected"] == 1
    assert client.get("/api/albums/lms/79").json()["artist_credit"] == "Max Richter"
    assert client.get("/api/albums/lms/80").json()["artist_credit"] == "Various Artists"  # compilations untouched
    assert client.get("/api/albums/lms/81").json()["artist_credit"] == "Neil Young"
    # a row stored under the old (wrong) artist is found again, not duplicated
    fake_lms.lastscan += 1
    assert client.portal.call(sync.sync)["new_rows"] == 0


def test_streamed_album_gets_editorial_row(client, fake_lms):
    """TIDAL tracks have no LMS album_id (live: 'tidal://61799590.flc', year 0)."""
    import tests.conftest as c

    sync = client.app.state.library_sync
    client.portal.call(sync.sync)
    enrichment = client.app.state.enrichment
    tidal_track = {"playlist index": 0, "id": "-348489440", "title": "15 Step", "artist": "Radiohead",
                   "album": "In Rainbows", "year": "0", "type": "flc", "url": "tidal://61799590.flc", "remote": 1}
    c.STATUS_STATE["playlist_loop"] = [tidal_track]

    status = client.get(f"/api/players/{PLAYER}/status").json()
    assert status["current"]["year"] is None and status["current"]["source"] == "tidal"

    # owned locally -> the library album (same editorial data) is enriched with top priority
    local_id = client.get("/api/albums/lms/78").json()["id"]
    client.portal.call(enrichment.handle_event, LMSEvent(PLAYER, ("playlist", "newsong", "15 Step", "0")))
    by_name = client.get("/api/albums/by-name", params={"artist": "Radiohead", "title": "In Rainbows"}).json()
    assert by_name["id"] == local_id and by_name["in_library"] is True

    # not owned -> a new row outside the library, found again on the next call
    c.STATUS_STATE["playlist_loop"] = [tidal_track | {"album": "The King Of Limbs", "title": "Bloom"}]
    client.portal.call(enrichment.handle_event, LMSEvent(PLAYER, ("playlist", "newsong", "Bloom", "0")))
    first = client.get("/api/albums/by-name", params={"artist": "Radiohead", "title": "The King Of Limbs"}).json()
    again = client.get("/api/albums/by-name", params={"artist": "radiohead", "title": "the king of limbs"}).json()
    assert first["in_library"] is False and first["id"] == again["id"]
    assert first["artists"][0]["name"] == "Radiohead"


def test_album_and_artist_editorial_end_to_end(client):
    credits_provider = _install_fakes(client)

    body = client.get("/api/albums/lms/77", params={"wait": True}).json()
    assert body["year"] == 1959 and body["label"] == "Columbia"
    assert body["sources"]["musicbrainz"]["status"] == "ok"
    assert body["sources"]["uncut"]["status"] == "error"
    assert body["reviews"] == [{
        "source": "pitchfork", "url": "https://pf.test/kob", "headline": "Kind of Blue", "author": None,
        "published_at": None, "score": 10.0, "score_max": 10.0, "score_normalized": 100,
        "accolade": "Best New Reissue", "excerpt": "Essential.", "ratings": None,
    }]
    trane = next(c for c in body["credits"] if c["artist"]["name"] == "John Coltrane")
    assert trane["tracks"] == [{"disc": 1, "track": 1}, {"disc": 1, "track": 2}]
    assert body["credits"][0]["role"] == "producer"
    assert body["studios"][0]["begin"] == "1959-03-02"
    # library artist was adopted by the MusicBrainz artist (no duplicate row)
    miles = body["artists"][0]
    assert miles["name"] == "Miles Davis" and miles["mbid"] == "mb-miles" and miles["in_library"] is True

    # cached: a second read does not call MusicBrainz again
    calls = credits_provider.calls
    client.get("/api/albums/lms/77", params={"wait": True})
    assert credits_provider.calls == calls

    artist = client.get(f"/api/artists/{miles['id']}", params={"wait": True}).json()
    assert artist["bio"]["summary"].startswith("Miles Dewey")
    assert artist["tags"] == ["jazz", "cool jazz"]
    coltrane = next(s for s in artist["similar"] if s["name"] == "John Coltrane")
    assert coltrane["artist"] is not None  # resolved to the credit person row
    composer = next(c for c in artist["credits"] if c["role"] == "composer")
    assert composer["albums"][0]["title"] == "Kind of Blue"
    assert [a["title"] for a in artist["albums_in_library"]] == ["Kind of Blue"]

    # credit person page: "click on the producer"
    teo = client.get(f"/api/artists/{next(c for c in body['credits'] if c['role'] == 'producer')['artist']['id']}")
    assert teo.json()["credits"][0]["albums"][0]["title"] == "Kind of Blue"


def test_unidentified_album_skips_credits(client):
    _install_fakes(client)
    body = client.get("/api/albums/lms/78", params={"wait": True}).json()
    assert body["sources"]["musicbrainz"]["status"] == "not_found"
    assert body["sources"]["musicbrainz_credits"]["status"] == "skipped"
    assert body["reviews"] == []


def test_album_without_wait_queues(client):
    body = client.get("/api/albums/lms/77").json()
    assert body["sources"]["musicbrainz"]["status"] == "pending"
    assert client.get("/api/library/status").json()["enrichment_queue"] >= 1


def _artists(client) -> dict[str, tuple[int, int | None]]:
    from sqlalchemy import select

    from app.db.models import Artist

    async def load():
        async with client.app.state.db_sessionmaker() as session:
            return {a.name: (a.id, a.lms_contributor_id) for a in (await session.scalars(select(Artist))).all()}
    return client.portal.call(load)


def test_library_sync_rekeys_artists_after_a_move(client, fake_lms):
    sync = client.app.state.library_sync
    client.portal.call(sync.sync)
    client.portal.call(sync.ensure_artist_by_lms, 9)  # a guest without albums
    before = _artists(client)
    assert before["John Coltrane"][1] == 9

    # another LMS: the same numbers now belong to other artists
    new = {"Miles Davis": 6, "Radiohead": 9, "John Coltrane": 5}
    fake_lms.contributors = [{"id": i, "artist": n} for n, i in new.items()]
    for a in fake_lms.albums:
        a["id"], a["artist_id"] = 155 - a["id"], str(new[a["artist"]])  # 77 <-> 78
    fake_lms.lastscan += 1
    result = client.portal.call(sync.sync)
    assert result["new_rows"] == 0 and result["artists_rekeyed"] == 3
    assert _artists(client) == {n: (before[n][0], i) for n, i in new.items()}
    # and a plain rescan changes nothing
    fake_lms.lastscan += 1
    assert client.portal.call(sync.sync)["artists_rekeyed"] == 0


def test_library_sync_keeps_artists_known_under_another_spelling(client, fake_lms):
    from app.db.models import Artist

    sync = client.app.state.library_sync
    client.portal.call(sync.sync)
    row_id = _artists(client)["Radiohead"][0]

    async def rename():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            (await session.get(Artist, row_id)).name = "On a Friday"
    client.portal.call(rename)

    fake_lms.lastscan += 1  # same numbers: keeps its id although the names differ
    assert client.portal.call(sync.sync)["artists_rekeyed"] == 0
    assert _artists(client)["On a Friday"] == (row_id, 6)

    # renumbered: found again through its album, no second row
    fake_lms.contributors = [{"id": 6, "artist": "Miles Davis"}, {"id": 5, "artist": "Radiohead"}]
    for a in fake_lms.albums:
        a["artist_id"] = {"Miles Davis": "6", "Radiohead": "5"}[a["artist"]]
    fake_lms.lastscan += 1
    client.portal.call(sync.sync)
    artists = _artists(client)
    assert artists["On a Friday"] == (row_id, 5) and "Radiohead" not in artists


def test_library_sync_ignores_an_empty_lms(client, fake_lms):
    sync = client.app.state.library_sync
    client.portal.call(sync.sync)
    albums, fake_lms.albums = fake_lms.albums, []
    fake_lms.lastscan += 1
    assert client.portal.call(sync.sync)["reason"] == "library empty"
    assert client.get("/api/albums/lms/77").json()["in_library"] is True
    fake_lms.albums = albums
    assert client.portal.call(sync.sync)["albums"] == 2


def test_library_sync_rekeys_play_history(client, fake_lms):
    from sqlalchemy import select

    from app.db.models import PlayHistory

    sync = client.app.state.library_sync
    client.portal.call(sync.sync)

    async def add():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            session.add_all([PlayHistory(player_id="p", title="a", lms_album_id=77),
                             PlayHistory(player_id="p", title="b", lms_album_id=999)])

    async def load():
        async with client.app.state.db_sessionmaker() as session:
            rows = (await session.scalars(select(PlayHistory).where(PlayHistory.player_id == "p"))).all()
            return {p.title: p.lms_album_id for p in rows}
    client.portal.call(add)
    for a in fake_lms.albums:
        a["id"] += 100
    fake_lms.lastscan += 1
    client.portal.call(sync.sync)
    assert client.portal.call(load) == {"a": 177, "b": None}


def test_rekey_prefers_the_contributor_with_more_albums():
    from collections import Counter

    from app.db.models import Artist
    from app.lms.models import Artist as LMSArtist
    from app.services.library_sync import rekey_artists

    twice = [LMSArtist(id=1, artist="Yo la Tengo"), LMSArtist(id=2, artist="Yo La Tengo")]
    row = Artist(id=1, name="Yo La Tengo", in_library=True, lms_contributor_id=50)
    rekey_artists([row], twice, Counter({1: 6, 2: 15}))
    assert row.lms_contributor_id == 2
    # an id that still fits stays, whatever the numbers say
    rekey_artists([row], twice, Counter({1: 20, 2: 15}))
    assert row.lms_contributor_id == 2
