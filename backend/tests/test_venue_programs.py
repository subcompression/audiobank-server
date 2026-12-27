"""Concerts from venue programmes: recognising artists in titles, reading the pages, the whole search."""

import asyncio
from datetime import date, timedelta

import httpx
import pytest

from app.config import Settings
from app.db.migrate import upgrade
from app.db.models import Artist
from app.db.session import create_engine, create_sessionmaker
from app.providers.http import ProviderHttp
from app.providers.venue_pages import (
    calendar_feed,
    parse_feed,
    parse_programme,
    parse_venues,
    programme_links,
    public_page,
)
from app.services import venue_programs
from app.services.concerts import ConcertService
from app.services.show_titles import ArtistIndex

SOON = (date.today() + timedelta(days=60)).isoformat()
NAMES = ["Bill Frisell", "Robert Forster", "Get Well Soon", "Notwist, The", "Spain", "Low", "Holmes", "Kruder & Dorfmeister",
         "Coldplay", "Earth, Wind & Fire", "Editors", "Genesis", "Live", "AC/DC", "Queen", "Florence + The Machine",
         "Go-Betweens, The", "Ludwig van Beethoven", "Various", "Giant Sand", "Love", "The Smile", "Freundeskreis"]


# ----------------------------------------------------------------- titles

@pytest.mark.parametrize("title, sure", [
    ("Vol - A | B | Bill Frisell Trio", ["Bill Frisell"]),
    ("Robert Forster plays The Go-Betweens", ["Robert Forster"]),
    ("Get Well Soon Séance Tour 2027", ["Get Well Soon"]),
    ("The Notwist + Support", ["Notwist, The"]),
    ("Spain", ["Spain"]),
    ("Low + Spain", ["Low", "Spain"]),
    ("Kruder und Dorfmeister - Inside", ["Kruder & Dorfmeister"]),
    ("Earth, Wind & Fire", ["Earth, Wind & Fire"]),
    ("Editors Live 2027", ["Editors"]),
    ("Giant Sand & The DeSoto Caucus", ["Giant Sand"]),
    ("AC/DC", ["AC/DC"]),
    ("Florence + The Machine", ["Florence + The Machine"]),
    # not the artists themselves, or just words
    ("Coldplace - Tribute to Coldplay", []),
    ("Genesis performed by The Musical Box", []),
    ("Queen Revival Band", []),
    ("Ludwig van Beethoven: Neunte", []),
    ("Party Live", []),
    ("Holmes & Watson", []),
    ("Weihnachten in Spain", []),
    ("Love & Peace", []),
    ("SMILE + DIE ANSTALT", []),
    ("Assane Badiane • Freundeskreis", []),
    ("Robert Forster [The Go-Betweens]", ["Robert Forster"]),
    ("The Smile", ["The Smile"]),
])
def test_artists_in_titles(title, sure):
    found = ArtistIndex(enumerate(NAMES)).find(title)
    assert sorted(m.artist for m in found if m.sure) == sorted(sure)


# ------------------------------------------------------------------ pages

TODAY = date(2026, 12, 26)


def test_programme_from_headings_next_to_a_date():
    html = """<title>Club</title><nav><a href="/x">Kontakt 1.1.2027</a></nav><main><h2>Programm</h2>
      <div class="list">
      <article><time>Fr, 05.03.2027</time><h3><a href="/low">Low</a></h3></article>
      <article><span>12</span> <span>März</span><h3>Giant Sand</h3><a href="/gs">Tickets</a></article>
      <article><time datetime="2027-04-01T20:00">Do</time><h3>Editors</h3></article>
      <article><p>07/05/2027</p><h3>Spain</h3></article>
      <article><p>08.05.2027 ABGESAGT</p><h3>Genesis</h3></article>
      <article><p>08.05.2026</p><h3>Queen</h3></article></div></main>"""
    shows = {s.title: (s.date, s.url) for s in parse_programme(html, "https://club.example/programm", TODAY).shows}
    assert shows["Low"] == ("2027-03-05", "https://club.example/low")
    assert shows["Giant Sand"] == ("2027-03-12", "https://club.example/gs")
    assert shows["Editors"][0] == "2027-04-01" and shows["Spain"][0] == "2027-05-07"
    assert not {"Genesis", "Queen", "Programm", "Kontakt"} & set(shows)


def test_programme_from_structured_data():
    html = """<script type="application/ld+json">[{"@type": "MusicEvent", "name": "Low<br>Live", "startDate": "2027-03-04T20:00:00+01:00",
      "url": "/low"}, {"@type": "Event", "name": "Editors", "startDate": "2027-03-05", "eventStatus": "https://schema.org/EventCancelled"}]
      </script><article>05.03.2027 <h3>Editors</h3></article>"""
    shows = parse_programme(html, "https://club.example/", TODAY).shows
    assert [(s.title, s.date, s.time, s.url) for s in shows] == [("Low Live", "2027-03-04", "20:00", "https://club.example/low")]


def test_programme_links():
    html = """<a href="/programm/">Programm</a><a href="/events/party">Eventlocation mieten</a><a href="/termine/archiv">Archiv</a>
      <a href="https://other.example/programm">Programm</a><a href="/konzerte/2027">Alle Konzerte 2027</a><a href="/news">News</a>"""
    assert programme_links(html, "https://club.example/") == ["https://club.example/programm/", "https://club.example/konzerte/2027"]


def test_venues_from_openstreetmap():
    def node(name, lat, lon, **tags):
        return {"lat": lat, "lon": lon, "tags": {"name": name, **tags}}
    venues = parse_venues([
        node("Köln", 50.94, 6.96, place="city"), node("Hürth", 50.87, 6.87, place="town"),
        node("Luxor", 50.925, 6.945, amenity="pub", website="www.luxor-koeln.de"),
        {"center": {"lat": 50.9, "lon": 6.9}, "tags": {"name": "Saal", "website": "https://saal.example/", "addr:city": "Brühl"}},
        node("Ohne Seite", 50.9, 6.9, amenity="theatre"),
        node("Nur Facebook", 50.9, 6.9, website="https://www.facebook.com/club"),
        node("Doppelt", 50.9, 6.9, website="https://luxor-koeln.de/")])
    assert [(v.name, v.city, v.site) for v in venues] == [
        ("Luxor", "Köln", "https://www.luxor-koeln.de"), ("Saal", "Brühl", "https://saal.example/")]


def test_addresses():
    assert public_page("www.club.example/programm#x") == "https://www.club.example/programm"
    for bad in ("", "http://192.168.1.4/", "http://localhost:9000", "http://nas.local/", "ftp://club.example", "http://u:p@club.example"):
        assert public_page(bad) is None


# ----------------------------------------------------------------- search

def _programme(*titles: str) -> str:
    fill = [f"Lesung {i}" for i in range(3)]
    return "".join(f"<article><p>{SOON}</p><h3><a href='/{n}'>{t}</a></h3></article>" for n, t in enumerate([*titles, *fill]))


class Web:
    """OpenStreetMap, the map search and three venues; `asked` are the pages requested."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.pages = {
            "carl.example/": "<title>Carl</title><a href='/programm'>Programm</a>",
            "carl.example/programm": _programme("JOE Festival - Bill Frisell Trio", "Holmes & Watson"),
            "langendreer.example/": _programme("The Notwist"),
            "leer.example/": "<title>Leer</title>",
        }
        self.status: dict[str, int] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host == "nominatim.openstreetmap.org":
            known = request.url.params["q"] != "Nirgendwo"
            return httpx.Response(200, json=[{"lat": "51.456", "lon": "7.012"}] if known else [])
        assert "contact@" not in request.headers["user-agent"]
        if host == "overpass-api.de":
            self.asked.append("osm")
            sites = {"Zeche Carl": ("carl", 51.49, 7.01), "Bahnhof Langendreer": ("langendreer", 51.47, 7.30),
                     "Leer": ("leer", 51.4, 7.0), "Zu": ("zu", 51.4, 7.0)}
            return httpx.Response(self.status.get("osm", 200), json={"elements": [
                {"lat": 51.456, "lon": 7.012, "tags": {"place": "city", "name": "Essen"}},
                {"lat": 51.48, "lon": 7.22, "tags": {"place": "city", "name": "Bochum"}},
                *({"lat": lat, "lon": lon, "tags": {"name": n, "amenity": "arts_centre", "website": f"https://{s}.example/"}}
                  for n, (s, lat, lon) in sites.items())]})
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        self.asked.append(host + path)
        if host == "zu.example":
            return httpx.Response(403, headers={"cf-mitigated": "challenge"})
        page = self.pages.get(host + path)
        code = self.status.get(host + path, self.status.get(host, 200 if page else 404))
        return httpx.Response(code, html=page or "")


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(venue_programs, "_seeds", list)
    monkeypatch.setattr(venue_programs, "RETRY_S", 0)
    return Web()


def _run(tmp_path, web, scenario):
    async def main():
        settings = Settings(_env_file=None, data_dir=str(tmp_path), concerts_city="Essen", contact="contact@me.example",
                            scraper_min_interval_s=0, database_url=f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
        engine = create_engine(settings.database_url)
        await upgrade(engine)
        sm = create_sessionmaker(engine)
        async with sm() as session:
            session.add_all(Artist(name=n, in_library=True) for n in NAMES)
            await session.commit()
        http = ProviderHttp(settings.user_agent, transport=httpx.MockTransport(web))
        http.limiter.wait = _no_wait
        try:
            await scenario(ConcertService(sm, http, settings))
        finally:
            await http.aclose()
            await engine.dispose()
    asyncio.run(main())


async def _no_wait(host, min_interval_s):
    return None


def _near(service) -> set:
    return {(c["artist"], c["venue"], c["city"]) for c in service.view()["near"]}


CARL, NOTWIST = ("Bill Frisell", "Zeche Carl", "Essen"), ("Notwist, The", "Bahnhof Langendreer", "Bochum")


def test_search_reads_the_venues_around(tmp_path, web):
    async def scenario(service):
        assert await service.venues.refresh()
        assert _near(service) == {CARL, NOTWIST}  # Holmes & Watson is somebody else
        view = service.venues.view()
        assert [v["name"] for v in view["venues"]] == ["Zeche Carl", "Bahnhof Langendreer"]
        assert (view["known"], view["read"], view["found"], view["problem"]) == (4, 4, 2, None)
        assert web.asked.count("zu.example/") == 1  # a refusal is respected

        web.asked.clear()  # nothing is due: no request
        await service.venues.refresh()
        assert web.asked == []

        for venue in service.venues.state["venues"].values():  # two days later: only the programme pages
            venue["read"] -= 2.1 * 86400
        await service.venues.refresh()
        assert sorted(web.asked) == ["carl.example/programm", "langendreer.example/"]

        off = next(v["id"] for v in view["venues"] if v["name"] == "Bahnhof Langendreer")
        assert await service.venues.set_enabled(off, False)
        assert _near(service) == {CARL}
        assert _near(ConcertService(service.sm, service.http, service.settings)) == {CARL}  # survives a restart
    _run(tmp_path, web, scenario)


def test_the_programme_page_is_looked_for_again_when_it_did_not_answer(tmp_path, web):
    async def scenario(service):
        web.pages["carl.example/"] += _programme()  # the start page alone names a few shows, too
        web.pages["carl.example/programm"] += "<article><p>31.12.2099</p><h3>Silvester</h3></article>"
        web.status["carl.example/programm"] = 500

        async def two_days_later():
            for venue in service.venues.state["venues"].values():
                venue["read"] -= 2.1 * 86400
            await service.venues.refresh()

        await service.venues.refresh()
        assert web.asked.count("carl.example/programm") == 2  # tried twice
        assert _near(service) == {NOTWIST}
        web.status.clear()
        await two_days_later()
        assert _near(service) == {CARL, NOTWIST}
        web.status["carl.example/programm"] = 500
        await two_days_later()
        assert _near(service) == {CARL, NOTWIST}  # the start page says less than what is known
    _run(tmp_path, web, scenario)


def test_known_shows_stay_when_a_site_is_down(tmp_path, web):
    async def scenario(service):
        await service.venues.refresh()
        web.status["carl.example"] = 500
        for venue in service.venues.state["venues"].values():
            venue["read"] -= 3 * 86400
        await service.venues.refresh()
        assert CARL in _near(service)
    _run(tmp_path, web, scenario)


def test_no_list_of_venues_is_not_no_concerts(tmp_path, web):
    async def scenario(service):
        web.status["osm"] = 504
        await service.venues.refresh()
        view = service.venues.view()
        assert view["problem"] == "list" and view["updated"] is None
        web.status.clear()  # asked again in the next round
        await service.venues.refresh()
        assert service.venues.view()["problem"] is None and _near(service) == {CARL, NOTWIST}
    _run(tmp_path, web, scenario)


def test_same_show_from_another_source_counts_once(tmp_path, web):
    async def scenario(service):
        await service.venues.refresh()
        service.state["artists"] = {"The Notwist": {"id": 4, "fetched": 0, "events": [
            {"artist": "The Notwist", "date": SOON, "city": "Bochum (Germany)", "country": "DE", "source": "musicbrainz",
             "url": "https://mb/1", "venue": "Langendreer", "lat": 51.47, "lon": 7.31, "time": None, "title": None}]}}
        shows = [c for c in service.view()["near"] if "Notwist" in c["artist"]]
        assert len(shows) == 1 and {s["source"] for s in shows[0]["sources"]} == {"musicbrainz", "venue"}
    _run(tmp_path, web, scenario)


def test_own_venue_and_place(tmp_path, web):
    web.pages["club.example/programm"] = "<title>Club</title>" + _programme("Giant Sand")

    async def scenario(service):
        await service.ensure_geo()
        added = await service.venues.add("club.example/programm", None, None)
        assert (added["name"], added["days"], added["error"], added["own"]) == ("Club", 1, None, True)
        assert ("Giant Sand", "Club", "Essen") in _near(service)
        with pytest.raises(ValueError):
            await service.venues.add("http://192.168.1.2/", None, None)
        assert await service.venues.remove(added["id"]) and service.venues.hits == []

        assert not await service.set_prefs("Nirgendwo", 50, True)
        assert (service.city, service.radius_km) == ("Essen", 100)
        assert await service.set_prefs("Bochum", 50, False)
        assert (service.city, service.radius_km, service.venues.active) == ("Bochum", 50, False)
    _run(tmp_path, web, scenario)


def test_settings_api(client):
    view = client.get("/api/concerts/search").json()
    assert view["city"] is None and view["active"] is False and view["venues"] == []
    assert client.put("/api/concerts/search", json={"city": "Essen", "radius_km": 1000}).status_code == 422
    assert client.put("/api/concerts/search/venues", json={"id": "x", "enabled": False}).status_code == 404


def test_titles_in_plain_boxes_and_dates_above_them():
    html = """<div><div class="event__date"><span>Sa - 16. Jan</span></div><div class="event__title"><span>Giant Sand</span></div></div>
      <div><p>25.02.2027, 20:00 Uhr</p><h2>Bill Laurance</h2><p>Text</p><p>26.02.2027, 20:00 Uhr</p><h2>Slow Pulp</h2></div>"""
    shows = {(s.title, s.date) for s in parse_programme(html, "https://club.example/", date(2026, 12, 26)).shows}
    assert {("Giant Sand", "2027-01-16"), ("Bill Laurance", "2027-02-25"), ("Slow Pulp", "2027-02-26")} <= shows
    assert not {("Slow Pulp", "2027-02-25"), ("Bill Laurance", "2027-02-26")} & shows


def test_marked_start_beats_dates_in_a_long_description():
    html = f"""<article><div itemprop="startDate" content="2027-01-27T20:00:00+0100">27 01</div><h3>Get Well Soon</h3>
      <p>{"Album am 3.2.2027. " * 300}</p></article>"""
    shows = parse_programme(html, "https://club.example/", date(2026, 12, 26)).shows
    assert ("Get Well Soon", "2027-01-27") in {(s.title, s.date) for s in shows}


def test_calendar_feed():
    page = '<script>var x = "https:\\/\\/www.club.example\\/wp-json\\/tribe\\/events\\/v1\\/"</script>'
    assert calendar_feed(page, "https://club.example/") == "https://www.club.example/wp-json/tribe/events/v1/events?per_page=50"
    assert calendar_feed(page, "https://other.example/") is None
    shows, following = parse_feed('{"events": [{"title": "Cake &#8211; Live", "start_date": "2027-06-08 20:00:00", "url": "https://club.example/c"}],'
                                  ' "next_rest_url": "https://club.example/2"}')
    assert [(s.title, s.date, s.time) for s in shows] == [("Cake – Live", "2027-06-08", "20:00")]
    assert following == "https://club.example/2"


@pytest.mark.parametrize("title", ["Tosca", "The/Das", "Keith Jarrett live im o-ton?", "Queen, Led Zeppelin, Pink Floyd, AC/DC, Aerosmith, Bon Jovi"])
def test_not_sure_that_it_is_the_band(title):
    index = ArtistIndex(enumerate(["Tosca", "Das", "Keith Jarrett", "Pink Floyd"]))
    assert not any(m.sure for m in index.find(title))


def test_wrappers_around_a_title_and_what_is_no_title():
    title = "<div>" * 8 + '<div id="evename">Slow Pulp</div>' + "</div>" * 8
    html = f"<section><div>16.01.2027</div><div>{title}<b>2027</b><a href='/t'>Tickets</a></div></section>"
    shows = parse_programme(html, "https://club.example/", date(2026, 12, 26)).shows
    assert [(s.title, s.date) for s in shows] == [("Slow Pulp", "2027-01-16")]


def test_composers_in_a_list_of_works_do_not_play():
    html = """<ul><li><p>30.04.2027</p><p class="h2">Happy Hour</p><strong>Mitwirkende</strong><strong>WDR Sinfonieorchester</strong>
      <a href="#">Programm <i></i></a><ul><li>Programm</li><li><strong>Keith Jarrett</strong> Elegy</li></ul></li><li><p>01.05.2027</p><strong>Tindersticks</strong></li></ul>"""
    titles = {s.title for s in parse_programme(html, "https://hall.example/", date(2026, 12, 26)).shows}
    assert {"Happy Hour", "WDR Sinfonieorchester", "Tindersticks"} <= titles
    assert "Keith Jarrett" not in titles
