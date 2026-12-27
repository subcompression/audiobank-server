from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db.models import PlayHistory, PodcastEpisode, PodcastFeed
from app.main import create_app
from app.providers.podcasts import (
    PodcastError,
    apple_id,
    build_opml,
    json_chapters,
    parse_duration,
    parse_feed,
    parse_opml,
    text_chapters,
)
from app.services.podcasts import USER_AGENT
from tests.conftest import PLAYER, STATUS, STATUS_STATE

FEED_URL = "https://feeds.example.com/show.xml"
OTHER_URL = "https://feeds.example.com/other.xml"
IMAGE = "https://img.example.com/show.jpg"


def rss(episodes: list[dict], title: str = "Zeitzeichen", categories: str = '<itunes:category text="History"/>') -> bytes:
    items = "".join(
        f"""<item><title>{e['title']}</title><guid>{e['guid']}</guid>
        <pubDate>{format_datetime(e['date'])}</pubDate>
        <itunes:duration>{e.get('duration', '30:00')}</itunes:duration>
        <description><![CDATA[<p>Notiz {e['title']}</p><p>Zweiter Absatz</p>]]></description>
        {e.get('extra', '')}
        <enclosure url="{e.get('audio') or f"https://cdn.example.com/{e['guid']}.mp3"}" type="audio/mpeg" length="1"/></item>"""
        for e in episodes
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
 xmlns:podcast="https://podcastindex.org/namespace/1.0" xmlns:psc="http://podlove.org/simple-chapters">
<channel><title>{title}</title><link>https://example.com</link>
<itunes:author>WDR</itunes:author><description>Was an diesem Tag geschah</description>
<itunes:image href="{IMAGE}"/>{categories}
<item><title>Nur Text</title><guid>text-1</guid></item>
{items}
</channel></rss>""".encode()


def _chart_podcast(pid: str, title: str, feed: str | None) -> dict:
    return {"collectionId": int(pid), "collectionName": title, "artistName": "Sender", "feedUrl": feed,
            "artworkUrl600": f"https://is1-ssl.mzstatic.com/{pid}.jpg"}


# Apple charts by genre: History (1487) and Society & Culture (1324)
CHARTS = {"1487": ["9001", "9002", "9003", "9004"], "1324": ["9002", "9005"]}
CHART_PODCASTS = {str(p["collectionId"]): p for p in [
    _chart_podcast("9001", "Zeitzeichen (Apple)", "http://www.feeds.example.com/show.xml/"),  # = FEED_URL
    _chart_podcast("9002", "Geschichte und Gesellschaft", "https://feeds.example.com/gg.xml"),
    _chart_podcast("9003", "Nur bei Apple", None),
    _chart_podcast("9004", "Alte Kriege", "https://feeds.example.com/kriege.xml"),
    _chart_podcast("9005", "Stadtgespräch", "https://feeds.example.com/stadt.xml"),
]}


class FeedServer:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.episodes = [
            {"title": "Folge 2", "guid": "ep-2", "date": now - timedelta(days=1), "duration": "1:00:00"},
            {"title": "Folge 1", "guid": "ep-1", "date": now - timedelta(days=40)},
        ]
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.startswith(FEED_URL):
            if request.headers.get("if-none-match") == '"v1"' and len(self.episodes) == 2:
                return httpx.Response(304)
            return httpx.Response(200, content=rss(self.episodes), headers={"etag": '"v1"'})
        if url.startswith(OTHER_URL):
            cats = '<itunes:category text="History"/><itunes:category text="Society &amp; Culture"><itunes:category text="Philosophy"/></itunes:category>'
            return httpx.Response(200, content=rss([self.episodes[0]], title="Anderer", categories=cats))
        if url.startswith("https://itunes.apple.com/de/rss/toppodcasts/"):
            genre = url.removesuffix("/json").rsplit("genre=", 1)[1]
            ids = CHARTS.get(genre, [])
            return httpx.Response(200, json={"feed": {"entry": [{"id": {"attributes": {"im:id": i}}} for i in ids]}})
        if url.startswith("https://itunes.apple.com/lookup") and any(i in url for i in CHART_PODCASTS):
            wanted = request.url.params["id"].split(",")
            return httpx.Response(200, json={"results": [CHART_PODCASTS[i] for i in wanted if i in CHART_PODCASTS]})
        if url == IMAGE:
            return httpx.Response(200, content=b"\xff\xd8jpeg", headers={"content-type": "image/jpeg"})
        if url.startswith("https://is1-ssl.mzstatic.com/"):  # a CDN with a vague content type
            return httpx.Response(200, content=b"\xff\xd8\xffjpeg", headers={"content-type": "application/octet-stream"})
        if url.startswith("https://itunes.apple.com/search") and request.url.params.get("media") == "music":
            return httpx.Response(200, json={"results": [
                {"collectionName": "Doom Country", "artistName": "Somebody Else",
                 "artworkUrl100": "https://is1-ssl.mzstatic.com/other/100x100bb.jpg"},
                {"collectionName": "Doom Country (Deluxe Edition)", "artistName": "Hudson Freeman",
                 "artworkUrl100": "https://is1-ssl.mzstatic.com/doom/100x100bb.jpg"},
            ]})
        if url.startswith("https://itunes.apple.com/search"):
            return httpx.Response(200, json={"results": [
                {"collectionName": "Zeitzeichen", "artistName": "WDR", "feedUrl": FEED_URL,
                 "artworkUrl600": "https://is1-ssl.mzstatic.com/a.jpg", "trackCount": 900},
                {"collectionName": "Ohne Feed"},
            ]})
        if url.startswith("https://itunes.apple.com/lookup"):
            return httpx.Response(200, json={"results": [{"collectionName": "Zeitzeichen", "feedUrl": FEED_URL}]})
        if url == "https://feeds.example.com/chapters.json":
            return httpx.Response(200, json={"version": "1.2.0", "chapters": [
                {"startTime": 0, "title": "Anfang"}, {"startTime": 90.5, "title": "Mitte"},
                {"startTime": 100, "title": "Bild", "toc": False}]})
        if url == "https://cdn.example.com/ep-2.mp3":
            return httpx.Response(200, content=b"ID3" + b"x" * 5000, headers={"content-type": "audio/mpeg"})
        return httpx.Response(404)


@pytest.fixture
def feeds() -> FeedServer:
    return FeedServer()


@pytest.fixture
def pc(tmp_path, fake_lms, feeds):
    settings = Settings(
        _env_file=None, lms_url="http://lms.test:9000",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}", data_dir=str(tmp_path),
        background_enabled=False, lms_events_enabled=False,
    )
    app = create_app(settings, lms_transport=httpx.MockTransport(fake_lms), provider_transport=httpx.MockTransport(feeds))
    with TestClient(app) as c:
        yield c


def _db(pc, fn):
    async def run():
        async with pc.app.state.db_sessionmaker() as session, session.begin():
            return await fn(session)
    return pc.portal.call(run)


# ---------------------------------------------------------------- parsing


def test_parse_feed_reads_episodes_and_skips_text_posts():
    now = datetime.now(UTC)
    feed = parse_feed(rss([
        {"title": "Alt", "guid": "a", "date": now - timedelta(days=9)},
        {"title": "Neu", "guid": "b", "date": now, "duration": "1:02:03"},
    ]))
    assert feed.title == "Zeitzeichen" and feed.author == "WDR" and feed.image_url == IMAGE
    assert [e.title for e in feed.episodes] == ["Neu", "Alt"]  # newest first, "Nur Text" left out
    assert feed.episodes[0].duration_s == 3723
    assert feed.episodes[0].audio_url == "https://cdn.example.com/b.mp3"
    assert feed.episodes[0].description == "Notiz Neu\n\nZweiter Absatz"


def test_parse_feed_rejects_html():
    with pytest.raises(PodcastError):
        parse_feed(b"<html><body>Hallo</body></html>")


@pytest.mark.parametrize(("value", "seconds"), [("1:02:03", 3723), ("62:03", 3723), ("3723", 3723),
                                                 ("3723.6", 3723), ("", None), ("abc", None), (None, None)])
def test_parse_duration(value, seconds):
    assert parse_duration(value) == seconds


def test_opml_round_trip_and_refuses_entities():
    text = build_opml([("A & B", FEED_URL), ("Other", OTHER_URL)])
    assert parse_opml(text.encode()) == [("A & B", FEED_URL), ("Other", OTHER_URL)]
    with pytest.raises(PodcastError):
        parse_opml(b'<!DOCTYPE x [<!ENTITY a "b">]><opml><body><outline xmlUrl="https://x.y/f"/></body></opml>')
    with pytest.raises(PodcastError):
        parse_opml(b"<opml><body><outline text='kein feed'/></body></opml>")


def test_apple_link():
    assert apple_id("https://podcasts.apple.com/de/podcast/zeitzeichen/id152342468") == "152342468"
    assert apple_id("https://podcasts.apple.com/de/podcast/zeitzeichen/id152342468?i=1000") == "152342468"
    assert apple_id(FEED_URL) is None


# ---------------------------------------------------------------- API


def test_search_marks_subscribed_and_proxies_artwork(pc, feeds):
    res = pc.get("/api/podcasts/search", params={"q": "zeitzeichen"}).json()
    assert res["status"] == "ok" and len(res["results"]) == 1  # the one without feed is left out
    assert res["results"][0]["subscribed_id"] is None
    assert res["results"][0]["image"].startswith("/api/podcasts/image?u=")
    pc.post("/api/podcasts", json={"url": FEED_URL})
    res = pc.get("/api/podcasts/search", params={"q": "zeitzeichen"}).json()
    assert res["results"][0]["subscribed_id"] == 1
    # neutral client: the contact address of the provider client is not sent to podcast hosts
    assert all(r.headers["user-agent"] == USER_AGENT for r in feeds.requests)


def test_subscribe_lists_new_episodes_and_refresh_uses_etag(pc, feeds):
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    assert pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"] == feed_id  # no duplicate

    overview = pc.get("/api/podcasts").json()
    assert [(f["title"], f["new"]) for f in overview["feeds"]] == [("Zeitzeichen", 1)]
    assert [e["title"] for e in overview["new"]] == ["Folge 2"]  # Folge 1 is older than two weeks

    page = pc.get(f"/api/podcasts/{feed_id}").json()
    assert page["total"] == 2 and page["episodes"][0]["description"].startswith("Notiz Folge 2")

    assert pc.post(f"/api/podcasts/{feed_id}/refresh").json() == {"added": 0}
    feeds.episodes.insert(0, {"title": "Folge 3", "guid": "ep-3", "date": datetime.now(UTC)})
    assert pc.post(f"/api/podcasts/{feed_id}/refresh").json() == {"added": 1}

    # hourly check: unchanged feed answers 304
    feeds.episodes.pop(0)
    result = pc.portal.call(pc.app.state.podcasts.refresh, feed_id)
    assert result.get("unchanged") is True

    assert pc.delete(f"/api/podcasts/{feed_id}").json() == {"ok": True}
    assert pc.get("/api/podcasts").json()["feeds"] == []


def test_subscribe_by_apple_link_and_bad_url(pc):
    res = pc.post("/api/podcasts", json={"url": "https://podcasts.apple.com/de/podcast/x/id152342468"})
    assert res.status_code == 200
    assert pc.get("/api/podcasts").json()["feeds"][0]["feed_url"] == FEED_URL
    res = pc.post("/api/podcasts", json={"url": "https://feeds.example.com/missing.xml"})
    assert res.status_code == 422 and "404" in res.json()["detail"]
    assert pc.post("/api/podcasts", json={"url": "file:///etc/passwd"}).status_code == 422


def test_image_proxy_only_for_known_images(pc):
    assert pc.get("/api/podcasts/image", params={"u": IMAGE}).status_code == 404
    pc.post("/api/podcasts", json={"url": FEED_URL})
    res = pc.get("/api/podcasts/image", params={"u": IMAGE})
    assert res.status_code == 200 and res.content == b"\xff\xd8jpeg"
    assert pc.get("/api/podcasts/image", params={"u": "https://evil.example.com/x.jpg"}).status_code == 404


def test_preview_and_play_episode_not_subscribed(pc, fake_lms):
    res = pc.get("/api/podcasts/preview", params={"url": OTHER_URL}).json()
    assert res["subscribed_id"] is None and res["feed"]["title"] == "Anderer"
    ep = res["episodes"][0]
    out = pc.post(f"/api/players/{PLAYER}/podcast", json={"feed_url": OTHER_URL, "guid": ep["guid"], "cmd": "add"})
    assert out.json() == {"ok": True, "resume_s": 0}
    assert (PLAYER, ["playlist", "add", "https://cdn.example.com/ep-2.mp3", "Folge 2"]) in fake_lms.calls


def test_play_resumes_and_position_is_tracked(pc, fake_lms):
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    ep = pc.get(f"/api/podcasts/{feed_id}").json()["episodes"][0]
    url = "https://cdn.example.com/ep-2.mp3"

    # the zone plays the episode: position is stored
    STATUS_STATE.update({"mode": "play", "time": 1200.0, "duration": 3600.0,
                         "playlist_loop": [{**STATUS["playlist_loop"][0], "url": url, "remote": 1}]})
    pc.portal.call(pc.app.state.podcasts.check, PLAYER)
    overview = pc.get("/api/podcasts").json()
    assert [(e["title"], e["position_s"]) for e in overview["continue"]] == [("Folge 2", 1200)]
    assert overview["new"] == []  # started episodes are no longer "new"

    # playing it again continues there
    res = pc.post(f"/api/players/{PLAYER}/podcast", json={"episode_id": ep["id"]}).json()
    assert res["resume_s"] == 1200
    assert (PLAYER, ["playlist", "play", url, "Folge 2"]) in fake_lms.calls
    for _ in range(40):
        if (PLAYER, ["time", "1200"]) in fake_lms.calls:
            break
        time.sleep(0.1)
    assert (PLAYER, ["time", "1200"]) in fake_lms.calls

    # near the end: heard
    STATUS_STATE["time"] = 3570.0
    pc.portal.call(pc.app.state.podcasts.check, PLAYER)
    state = _db(pc, lambda s: s.scalar(select(PodcastEpisode).where(PodcastEpisode.id == ep["id"])))
    assert state.played is True and state.position_s == 0
    assert pc.get("/api/podcasts").json()["continue"] == []


def test_episode_started_elsewhere_still_continues_where_it_was(pc, fake_lms):
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    ep = pc.get(f"/api/podcasts/{feed_id}").json()["episodes"][0]
    url = "https://cdn.example.com/ep-2.mp3"
    pods = pc.app.state.podcasts
    playing = {**STATUS["playlist_loop"][0], "url": url, "remote": 1}

    STATUS_STATE.update({"mode": "play", "time": 1200.0, "duration": 3600.0, "playlist_loop": [playing]})
    pc.portal.call(pods.check, PLAYER)
    # music in between, then the episode starts from the front out of the queue
    STATUS_STATE.update({"time": 30.0, "playlist_loop": [STATUS["playlist_loop"][0]]})
    pc.portal.call(pods.check, PLAYER)
    STATUS_STATE.update({"time": 3.0, "playlist_loop": [playing]})
    pc.portal.call(pods.check, PLAYER)
    for _ in range(40):
        if (PLAYER, ["time", "1200"]) in fake_lms.calls:
            break
        time.sleep(0.1)
    assert (PLAYER, ["time", "1200"]) in fake_lms.calls
    stored = _db(pc, lambda s: s.scalar(select(PodcastEpisode.position_s).where(PodcastEpisode.id == ep["id"])))
    assert stored == 1200  # the 3 s from the front did not overwrite it

    # after the jump, positions are stored again; going back on purpose is respected
    for _ in range(40):
        if PLAYER not in pods.seeking:
            break
        time.sleep(0.1)
    calls = len(fake_lms.calls)
    STATUS_STATE["time"] = 100.0
    pc.portal.call(pods.check, PLAYER)
    assert ["time", "1200"] not in [c for _, c in fake_lms.calls[calls:]]
    stored = _db(pc, lambda s: s.scalar(select(PodcastEpisode.position_s).where(PodcastEpisode.id == ep["id"])))
    assert stored == 100


def test_mark_played_and_later(pc):
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    ep = pc.get(f"/api/podcasts/{feed_id}").json()["episodes"][0]
    pc.patch(f"/api/podcasts/episodes/{ep['id']}", json={"later": True})
    assert [e["id"] for e in pc.get("/api/podcasts").json()["later"]] == [ep["id"]]
    pc.patch(f"/api/podcasts/episodes/{ep['id']}", json={"played": True, "later": False})
    overview = pc.get("/api/podcasts").json()
    assert overview["later"] == [] and overview["new"] == []
    assert pc.patch("/api/podcasts/episodes/999", json={"played": True}).status_code == 404


def test_opml_import_and_export(pc):
    opml = build_opml([("Zeitzeichen", FEED_URL), ("Kaputt", "https://feeds.example.com/missing.xml"),
                       ("Anderer", OTHER_URL)])
    assert pc.post("/api/podcasts/import", json={"opml": opml}).json() == {"total": 3}
    for _ in range(50):
        state = pc.get("/api/podcasts").json()["import"]
        if not state["running"]:
            break
        time.sleep(0.1)
    assert state["done"] == 3 and [f["title"] for f in state["failed"]] == ["Kaputt"]
    # the result outlives a restart until it is dismissed
    pods = pc.app.state.podcasts
    assert pods._load_import()["failed"] == state["failed"]
    assert pc.delete("/api/podcasts/import").json() == {"ok": True}
    assert pc.get("/api/podcasts").json()["import"] is None and pods._load_import() is None
    exported = pc.get("/api/podcasts/export.opml")
    assert exported.headers["content-disposition"].startswith("attachment")
    assert sorted(u for _, u in parse_opml(exported.content)) == [OTHER_URL, FEED_URL]
    assert pc.post("/api/podcasts/import", json={"opml": "<opml>kaputt"}).status_code == 422


def test_unsubscribe_several_at_once(pc):
    a = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    b = pc.post("/api/podcasts", json={"url": OTHER_URL}).json()["id"]
    assert pc.post("/api/podcasts/unsubscribe", json={"ids": [a, b, b, 999]}).json() == {"removed": 2}
    assert pc.get("/api/podcasts").json()["feeds"] == []
    assert pc.post("/api/podcasts/unsubscribe", json={"ids": []}).status_code == 422


def test_recently_played_tells_podcasts_from_tidal(pc):
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]

    async def add_plays(session):
        eps = (await session.scalars(select(PodcastEpisode).order_by(PodcastEpisode.title))).all()
        now = datetime.now(UTC)
        session.add_all([
            PlayHistory(played_at=now, player_id="p", title="whatever the stream says", remote=True, url=eps[1].audio_url),
            PlayHistory(played_at=now - timedelta(minutes=1), player_id="p", title=f"{eps[0].title} aus Zeitzeichen",
                        remote=True),  # recorded before plays kept their URL
            PlayHistory(played_at=now - timedelta(minutes=2), player_id="p", title="Song", album="Platte",
                        artist="Band", remote=True, url="tidal://123.flc"),
            PlayHistory(played_at=now - timedelta(minutes=3), player_id="p", title="Live", remote=True,
                        url="http://radio.example.com/stream"),
            PlayHistory(played_at=now - timedelta(minutes=4), player_id="p", title="Datei", album="Eigene", remote=False),
            PlayHistory(played_at=now - timedelta(minutes=5), player_id="p", title="ID3-Titel", remote=True,
                        url="https://cdn.example.com/preview-ep.mp3"),
        ])
    _db(pc, add_plays)
    pc.app.state.podcasts.remember_preview_play(
        "https://cdn.example.com/preview-ep.mp3", OTHER_URL, "Anderer", "Nur angeschaut", None)
    recent = pc.get("/api/home").json()["recent"]
    assert [r["source"] for r in recent] == ["podcast", "podcast", "tidal", "radio", "local", "podcast"]
    assert recent[5]["podcast"]["feed_id"] is None and recent[5]["podcast"]["feed_url"] == OTHER_URL
    assert recent[5]["podcast"]["episode"] == "Nur angeschaut"
    assert recent[0]["podcast"]["feed_id"] == feed_id and recent[0]["podcast"]["episode"] == "Folge 2"
    assert recent[1]["podcast"]["episode"] == "Folge 1" and recent[1]["podcast"]["feed_title"] == "Zeitzeichen"
    assert recent[0]["podcast"]["image"].startswith("/api/podcasts/image?u=")
    assert recent[2]["podcast"] is None


def test_old_play_of_an_unsubscribed_podcast_gets_its_cover(pc, feeds):
    async def add_play(session):
        session.add(PlayHistory(played_at=datetime.now(UTC), player_id="p", remote=True,
                                title="Eine alte Folge aus Zeitzeichen - Was an diesem Tag geschah"))  # renamed since
    _db(pc, add_play)
    recent = pc.get("/api/home").json()["recent"]
    assert recent[0]["source"] == "podcast"
    pod = recent[0]["podcast"]
    assert pod["feed_url"] == FEED_URL and pod["feed_id"] is None and pod["episode"] == "Eine alte Folge"
    assert pc.get(pod["image"]).status_code == 200
    searches = [r for r in feeds.requests if str(r.url).startswith("https://itunes.apple.com/search")]
    pc.get("/api/home")
    assert len([r for r in feeds.requests if str(r.url).startswith("https://itunes.apple.com/search")]) == len(searches)


def test_album_without_cover_gets_apple_artwork_of_the_same_album(pc, feeds):
    res = pc.get("/api/covers/search", params={"artist": "Hudson Freeman", "album": "Doom Country"})
    assert res.status_code == 200 and res.headers["content-type"] == "image/jpeg"
    got = [str(r.url) for r in feeds.requests if "mzstatic" in str(r.url)]
    assert got == ["https://is1-ssl.mzstatic.com/doom/600x600bb.jpg"]  # not the other artist's record
    assert all(r.headers["user-agent"] == USER_AGENT for r in feeds.requests)
    assert pc.get("/api/covers/search", params={"artist": "Hudson Freeman", "album": "Doom Country"}).status_code == 200
    assert len([r for r in feeds.requests if "mzstatic" in str(r.url)]) == 1  # served from the cache
    assert pc.get("/api/covers/search", params={"artist": "Hudson Freeman", "album": "Anderes"}).status_code == 404


def test_broken_cover_is_replaced_by_apple_artwork(pc):
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    gone = "https://img.example.com/gone.jpg"

    async def break_cover(session):
        (await session.get(PodcastFeed, feed_id)).image_url = gone
    _db(pc, break_cover)
    pods = pc.app.state.podcasts
    assert pc.portal.call(pods.repair_covers) == 1
    feed = pc.get(f"/api/podcasts/{feed_id}").json()["feed"]
    assert "mzstatic.com" in feed["image"]
    res = pc.get(feed["image"])  # served although the CDN called it application/octet-stream
    assert res.status_code == 200 and res.headers["content-type"] == "image/jpeg"
    assert pc.portal.call(pods.repair_covers) == 0  # working covers stay as they are


def test_refresh_round_survives_an_unsubscribe_during_it(pc):
    a = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    pc.post("/api/podcasts", json={"url": OTHER_URL})
    pods = pc.app.state.podcasts
    original = pods.refresh

    async def gone_first(feed_id, **kw):
        if feed_id == a:
            await pods.unsubscribe(a)
        return await original(feed_id, **kw)

    pods.refresh = gone_first
    assert pc.portal.call(pods.refresh_all)["feeds"] == 2  # did not stop at the vanished feed


def test_feed_categories_are_read():
    assert parse_feed(rss([{"title": "A", "guid": "a", "date": datetime.now(UTC)}])).categories == ["History"]


def test_recommendations_from_the_topics_of_your_subscriptions(pc, feeds):
    assert pc.get("/api/podcasts/recommendations").json()["items"] == []  # no subscriptions, no topics
    pc.post("/api/podcasts", json={"url": FEED_URL})
    pc.post("/api/podcasts", json={"url": OTHER_URL})
    recs = pc.get("/api/podcasts/recommendations").json()
    assert recs["status"] == "ok" and recs["pending"] == 0
    assert recs["topics"] == [{"name": "Geschichte", "count": 2}, {"name": "Gesellschaft & Kultur", "count": 1}]
    # already subscribed (other spelling of the same URL) and podcasts without a feed are left out;
    # the topics take turns, so the smaller one shows up early too
    assert [(i["title"], i["topics"]) for i in recs["items"]] == [
        ("Geschichte und Gesellschaft", ["Geschichte", "Gesellschaft & Kultur"]),
        ("Stadtgespräch", ["Gesellschaft & Kultur"]),
        ("Alte Kriege", ["Geschichte"]),
    ]
    first = recs["items"][0]
    assert first["image"].startswith("/api/podcasts/image?u=") and first["feed_url"] == "https://feeds.example.com/gg.xml"
    # Apple only ever sees genre charts and chart ids – never which podcasts you subscribed
    apple = [str(r.url) for r in feeds.requests if r.url.host == "itunes.apple.com"]
    assert apple and not any("show.xml" in u or "other.xml" in u for u in apple)

    assert pc.post("/api/podcasts/recommendations/hide", json={"feed_url": "https://feeds.example.com/kriege.xml"}).json() == {"ok": True}
    titles = [i["title"] for i in pc.get("/api/podcasts/recommendations").json()["items"]]
    assert titles == ["Geschichte und Gesellschaft", "Stadtgespräch"]


def test_unknown_podcast(pc):
    assert pc.get("/api/podcasts/42").status_code == 404
    assert pc.delete("/api/podcasts/42").status_code == 404
    assert json.loads(pc.get("/api/podcasts").content)["feeds"] == []


def test_show_notes_with_unclosed_tags_stay_flat():
    from app.providers.podcasts import plain_text

    nested = "<p>Intro</p>" + "<b><i><span>" * 3000 + "Tief" + "<br>Ende<script>x()</script>"
    assert plain_text(nested) == "Intro\nTief\nEnde"
    assert plain_text("A &amp; B<br/>C<ul><li>eins</li><li>zwei</li></ul>") == "A & B\nC\n\neins\n\nzwei"

# ---------------------------------------------------------------- chapters


@pytest.mark.parametrize("notes, expected", [
    ("Text\n00:00:00 Kaltstart und Intro\nNeue Euroscheine.\n\n00:02:25 Vögel, Drohnen",
     [(0, "Kaltstart und Intro"), (145, "Vögel, Drohnen")]),
    ("(00:00) Intro\n(01:53) Neuer Streit \n(16:22) Beirut", [(0, "Intro"), (113, "Neuer Streit"), (982, "Beirut")]),
    ("00:00 - Introduction\n1:02:03 – Ende", [(0, "Introduction"), (3723, "Ende")]),
    ("beginnt bei ca. 41:20.\n(00:00:05) - Harte Zeiten\n(00:04:24) - Entlastung", [(5, "Harte Zeiten"), (264, "Entlastung")]),
    ("Intro (00:00)\nMesserschärfer (04:51)", [(0, "Intro"), (291, "Messerschärfer")]),
    ("(00:55)\n(06:04)", [(55, "Kapitel 1"), (364, "Kapitel 2")]),
    ("Sendung um 20:15 Uhr im Ersten", []),
    ("10:30 Uhr geht es los", []),
])
def test_chapters_from_show_notes(notes, expected):
    assert text_chapters(notes) == expected


def test_text_chapters_stay_in_order_and_inside_the_episode():
    assert text_chapters("00:10 A\n05:00 B\n02:00 C\n99:00 D", duration_s=3600) == [(10, "A"), (300, "B")]


def test_broken_chapter_file():
    with pytest.raises(PodcastError):
        json_chapters(b"<html>")


def _playing(url: str, **extra) -> dict:
    return {"mode": "play", "time": 1200.0, "duration": 3600.0, "playlist_tracks": 1,
            "playlist_loop": [{**STATUS["playlist_loop"][0], "url": url, "remote": 1, **extra}]}


def _wait(fn):
    for _ in range(40):
        if fn():
            return True
        time.sleep(0.1)
    return False


def _subscribe(pc) -> dict:
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    return pc.get(f"/api/podcasts/{feed_id}").json()["episodes"][0]


def test_chapters_from_the_feed(pc, feeds):
    feeds.episodes[0]["extra"] = '<podcast:chapters url="https://feeds.example.com/chapters.json" type="application/json+chapters"/>'
    feeds.episodes[1]["extra"] = ('<psc:chapters version="1.2"><psc:chapter start="00:00:00.000" title="Los"/>'
                                  '<psc:chapter start="0:01:05" title="Weiter"/></psc:chapters>')
    feed_id = pc.post("/api/podcasts", json={"url": FEED_URL}).json()["id"]
    first, second = pc.get(f"/api/podcasts/{feed_id}").json()["episodes"]
    assert first["has_chapters"] and second["has_chapters"]
    for _ in range(2):
        out = pc.get("/api/podcasts/chapters", params={"episode_id": first["id"]}).json()["chapters"]
        assert out == [{"start": 0, "title": "Anfang"}, {"start": 90, "title": "Mitte"}]
    assert sum("chapters.json" in str(r.url) for r in feeds.requests) == 1  # kept after the first time
    out = pc.get("/api/podcasts/chapters", params={"episode_id": second["id"]}).json()["chapters"]
    assert out == [{"start": 0, "title": "Los"}, {"start": 65, "title": "Weiter"}]


def test_chapter_starts_or_jumps(pc, fake_lms):
    ep = _subscribe(pc)
    body = {"episode_id": ep["id"], "start_s": 90}
    # something else is playing: start the episode, then jump
    assert pc.post(f"/api/players/{PLAYER}/podcast", json=body).json()["resume_s"] == 90
    assert (PLAYER, ["playlist", "play", "https://cdn.example.com/ep-2.mp3", "Folge 2"]) in fake_lms.calls
    STATUS_STATE.update(_playing("https://cdn.example.com/ep-2.mp3"))
    assert _wait(lambda: (PLAYER, ["time", "90"]) in fake_lms.calls)
    # it plays already: only jump
    fake_lms.calls.clear()
    pc.post(f"/api/players/{PLAYER}/podcast", json={**body, "start_s": 0})
    assert (PLAYER, ["time", "0"]) in fake_lms.calls
    assert not any(c[0] == "playlist" for _, c in fake_lms.calls)


# ---------------------------------------------------------------- redirected addresses


def test_position_is_kept_after_a_redirect(pc, fake_lms, feeds):
    feeds.episodes[0]["audio"] = "https://track.example.com/r/host.example.com/APO3569551532.mp3?src=feed"
    ep = _subscribe(pc)
    STATUS_STATE.update(_playing("https://cdn7.example.net/APO3569551532.mp3?key=abc&session=1", title="Anderer Titel"))
    pc.portal.call(pc.app.state.podcasts.check, PLAYER)
    assert [e["position_s"] for e in pc.get("/api/podcasts").json()["continue"]] == [1200]
    assert pc.get(f"/api/players/{PLAYER}/podcast").json()["episode"]["id"] == ep["id"]
    # and it continues there, at yet another address without any likeness
    pc.post(f"/api/players/{PLAYER}/podcast", json={"episode_id": ep["id"]})
    STATUS_STATE.update(_playing("https://cdn8.example.net/x?token=2", title="?") | {"time": 2.0})
    assert _wait(lambda: (PLAYER, ["time", "1200"]) in fake_lms.calls)
    assert _wait(lambda: PLAYER not in pc.app.state.podcasts.seeking)
    STATUS_STATE["time"] = 1300.0
    pc.portal.call(pc.app.state.podcasts.check, PLAYER)
    assert [e["position_s"] for e in pc.get("/api/podcasts").json()["continue"]] == [1300]


def test_radio_is_not_taken_for_an_episode(pc):
    _subscribe(pc)
    STATUS_STATE.update(_playing("https://radio.example.com/live", title="Folge 2", duration=None))
    pc.portal.call(pc.app.state.podcasts.check, PLAYER)
    assert pc.get("/api/podcasts").json()["continue"] == []


# ---------------------------------------------------------------- episodes on a phone


def test_phone_gets_the_file_through_the_server(pc):
    ep = _subscribe(pc)
    out = pc.get(f"/api/podcasts/episodes/{ep['id']}/audio.mp3", params={"relay": True}, follow_redirects=False)
    assert out.status_code == 200 and out.content.startswith(b"ID3") and out.headers["content-length"] == "5003"


def test_phone_and_server_agree_on_the_position(pc):
    ep = _subscribe(pc)
    ask = lambda **k: pc.post("/api/podcasts/positions", json=[{"id": ep["id"], "title": k.pop("title", "Folge 2"), **k},
                                                             {"id": 99999, "title": "x"}]).json()["episodes"]  # noqa: E731
    assert ask() == [{"id": ep["id"], "position_s": 0, "played": False}]
    assert ask(position_s=600, age_s=60)[0]["position_s"] == 600
    assert ask(position_s=5, title="Folge eines anderen Servers") == []
    # heard in a room since: the older news from the phone does not count
    STATUS_STATE.update(_playing("https://cdn.example.com/ep-2.mp3"))
    pc.portal.call(pc.app.state.podcasts.check, PLAYER)
    assert ask(position_s=700, age_s=3600)[0]["position_s"] == 1200
    assert ask(position_s=3590, played=True)[0] == {"id": ep["id"], "position_s": 0, "played": True}
