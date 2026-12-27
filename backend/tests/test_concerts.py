"""Upcoming concerts: Ticketmaster/Bandsintown parsing and the near / Germany split."""

import asyncio
from datetime import date

import httpx

from app.config import Settings
from app.providers.concerts import BandsintownConcerts, TicketmasterConcerts, names_artist
from app.providers.http import ProviderHttp
from app.services.concerts import ConcertService, distance_km

TM_PAYLOAD = {"_embedded": {"events": [
    {"name": "Low – Live", "url": "https://tm/1",
     "dates": {"start": {"localDate": "2027-03-04", "localTime": "20:00:00"}, "status": {"code": "onsale"}},
     "_embedded": {"attractions": [{"name": "Low"}],
                   "venues": [{"name": "Gebäude 9", "city": {"name": "Köln"}, "country": {"countryCode": "DE"},
                               "location": {"latitude": "50.94", "longitude": "6.98"}}]}},
    # a keyword hit that is another band
    {"name": "Lower Than Atlantis", "url": "https://tm/2",
     "dates": {"start": {"localDate": "2027-03-05"}, "status": {"code": "onsale"}},
     "_embedded": {"attractions": [{"name": "Lower Than Atlantis"}], "venues": [{}]}},
    {"name": "Low", "url": "https://tm/3",
     "dates": {"start": {"localDate": "2027-04-01"}, "status": {"code": "cancelled"}},
     "_embedded": {"attractions": [{"name": "Low"}], "venues": [{}]}},
]}}

BIT_PAYLOAD = [
    {"datetime": "2027-03-04T20:00:00", "url": "https://bit/1", "lineup": ["Low"],
     "offers": [{"url": "https://bit/tickets/1"}],
     "venue": {"name": "Gebäude 9", "city": "Köln", "country": "Germany", "latitude": "50.94", "longitude": "6.98"}},
    {"datetime": "2027-05-10T19:30:00", "url": "https://bit/2", "lineup": ["Low", "Duster"],
     "venue": {"name": "Uebel & Gefährlich", "city": "Hamburg", "country": "Germany",
               "latitude": "53.55", "longitude": "9.97"}},
]


def _http(payload):
    return ProviderHttp("test", transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload)))


def test_names_artist():
    assert names_artist("Low", "low")
    assert not names_artist("Lower Than Atlantis", "Low")


def test_ticketmaster_keeps_only_the_artists_live_shows():
    events = asyncio.run(TicketmasterConcerts(_http(TM_PAYLOAD), "key").upcoming("Low"))
    assert [(e.date, e.time, e.city, e.country) for e in events] == [("2027-03-04", "20:00", "Köln", "DE")]
    assert events[0].lat == 50.94 and events[0].url == "https://tm/1"


def test_bandsintown_parses_and_maps_country():
    events = asyncio.run(BandsintownConcerts(_http(BIT_PAYLOAD), "app").upcoming("Low"))
    assert [(e.date, e.city, e.country) for e in events] == [("2027-03-04", "Köln", "DE"), ("2027-05-10", "Hamburg", "DE")]
    assert events[0].url == "https://bit/tickets/1"  # ticket link preferred


def test_bandsintown_unknown_artist_is_empty():
    events = asyncio.run(BandsintownConcerts(_http({"errorMessage": "[NotFound]"}), "app").upcoming("Nobody"))
    assert events == []


def test_view_splits_near_and_germany_and_merges_sources(tmp_path):
    settings = Settings(data_dir=str(tmp_path), concerts_city="Köln", concerts_radius_km=100,
                        bandsintown_app_id="app")
    service = ConcertService(None, _http([]), settings)
    tm = asyncio.run(TicketmasterConcerts(_http(TM_PAYLOAD), "k").upcoming("Low"))
    bit = asyncio.run(BandsintownConcerts(_http(BIT_PAYLOAD), "a").upcoming("Low"))
    service.state = {
        "geo": {"city": "Köln", "lat": 50.94, "lon": 6.96},
        "artists": {
            "Low": {"id": 7, "fetched": 0, "events": [e.as_dict() for e in tm + bit]},
            "Old": {"id": 8, "fetched": 0, "events": [{**bit[0].as_dict(), "artist": "Old", "date": "2020-01-01"}]},
            "Abroad": {"id": 9, "fetched": 0, "events": [{**bit[0].as_dict(), "artist": "Abroad", "city": "Wien",
                                                          "country": "AT", "lat": 48.2, "lon": 16.37}]},
        },
    }
    view = service.view(today=date(2027, 1, 1))
    assert [(c["artist"], c["city"]) for c in view["near"]] == [("Low", "Köln")]
    near = view["near"][0]
    assert {s["source"] for s in near["sources"]} == {"ticketmaster", "bandsintown"}  # same show counted once
    assert near["distance_km"] == 1 and near["artist_id"] == 7
    assert [(c["artist"], c["city"]) for c in view["germany"]] == [("Low", "Hamburg")]  # Wien is not Germany
    assert view["configured"] and view["located"]


def test_not_configured_without_keys(tmp_path):
    service = ConcertService(None, _http([]), Settings(_env_file=None, data_dir=str(tmp_path)))
    assert not service.configured
    assert asyncio.run(service.refresh_batch()) == 0


MB_EVENTS = {"events": [
    {"id": "ev1", "type": "Concert", "name": "30 Jahre – Köln", "time": "20:00",
     "life-span": {"begin": "2027-04-09", "end": "2027-04-09"},
     "relations": [{"type": "held in", "area": {"id": "koeln", "name": "Köln"}},
                   {"type": "main performer", "artist": {"id": "art", "name": "Band"}},
                   {"type": "held at", "place": {"id": "kulturkirche", "name": "Kulturkirche Köln"}}]},
    {"id": "ev2", "type": "Concert", "cancelled": True, "life-span": {"begin": "2027-05-01"}, "relations": []},
    {"id": "ev3", "type": "Concert", "life-span": {"begin": "2027-06"}, "relations": []},  # month only
    {"id": "ev4", "type": "Concert", "life-span": {"begin": "2026-01-01"}, "relations": []},  # past
]}
MB_AREAS = {  # Köln -> NRW (carries the ISO 3166-2 code)
    "koeln": {"id": "koeln", "relations": [{"type": "part of", "direction": "backward", "area": {"id": "nrw"}}]},
    "nrw": {"id": "nrw", "iso-3166-2-codes": ["DE-NW"]},
}


def test_musicbrainz_events_with_place_and_country():
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        path = req.url.path.removeprefix("/ws/2/")
        if path == "event":
            assert req.url.params["query"] == "arid:art AND begin:[2027-01-01 TO 2100-01-01]"
            return httpx.Response(200, json=MB_EVENTS)
        if path == "place/kulturkirche":
            return httpx.Response(200, json={"name": "Kulturkirche Köln", "area": {"id": "koeln", "name": "Köln"},
                                             "coordinates": {"latitude": 50.961709, "longitude": 6.949441}})
        if path.startswith("area/"):
            return httpx.Response(200, json=MB_AREAS[path.split("/")[1]])
        return httpx.Response(404)

    from app.providers.concerts import MusicBrainzConcerts

    cache: dict = {}
    mb = MusicBrainzConcerts(ProviderHttp("test", transport=httpx.MockTransport(handler)), cache)
    mb.MIN_INTERVAL_S = 0
    events = asyncio.run(mb.upcoming("Band", "art", today="2027-01-01"))
    assert [(e.date, e.time, e.venue, e.city, e.country, e.lat) for e in events] == [
        ("2027-04-09", "20:00", "Kulturkirche Köln", "Köln", "DE", 50.961709)]
    assert events[0].url == "https://musicbrainz.org/event/ev1"
    assert cache["areas"] == {"koeln": "DE", "nrw": "DE"}
    before = len(seen)
    asyncio.run(mb.upcoming("Band", "art", today="2027-01-01"))
    assert len(seen) == before + 1  # place and areas come from the cache, only the search is repeated
    assert asyncio.run(mb.upcoming("No mbid", None)) == []


SK_FEED = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
    "BEGIN:VEVENT\r\nUID:1@songkick.com\r\nDTSTART;VALUE=DATE:20270116\r\n"
    "LOCATION:Bahnhof Langendreer\\, Wallbaumweg 108\\, 44894\\, Bochum\\, Germany\r\n"
    "SUMMARY:The Notwist at Bahnhof Langendreer (16 Jan 27)\r\n"
    "URL;VALUE=URI:https://www.songkick.com/concerts/1-notwist-at-bahnhof-l\r\n angendreer\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nUID:2@songkick.com\r\nDTSTART;VALUE=DATE:20270317\r\n"
    "LOCATION:Theater im Delphi\\, Gustav-Adolf-Str. 2\\, 13086\\, Berlin\\, Germany\r\n"
    "SUMMARY:Mark Eitzel at Theater im Delphi (16 Mar 27) with Our Man In The Field\r\nEND:VEVENT\r\n"
    "BEGIN:VEVENT\r\nUID:3@songkick.com\r\nDTSTART;VALUE=DATE:20270430\r\n"
    "LOCATION:Columbiahalle\\, Columbiadamm 13-21\\, 10965\\, Berlin\\, Germany\r\n"
    "SUMMARY:Desertfest Berlin 2027\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
)


def test_songkick_feed_parsing():
    from app.providers.concerts import SongkickCalendar

    shows = asyncio.run(SongkickCalendar(ProviderHttp(
        "test", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=SK_FEED))), "https://x").fetch())
    assert [(s.artist, s.date, s.venue, s.city, s.country, s.place, s.title) for s in shows] == [
        ("The Notwist", "2027-01-16", "Bahnhof Langendreer", "Bochum", "DE", "44894 Bochum", None),
        ("Mark Eitzel", "2027-03-17", "Theater im Delphi", "Berlin", "DE", "13086 Berlin", "mit Our Man In The Field"),
        ("Desertfest Berlin 2027", "2027-04-30", "Columbiahalle", "Berlin", "DE", "10965 Berlin", None),
    ]
    assert shows[0].url == "https://www.songkick.com/concerts/1-notwist-at-bahnhof-langendreer"  # unfolded


def test_songkick_url_checked():
    from app.services.concerts import songkick_feed_url

    assert songkick_feed_url("webcal://www.songkick.com/users/x/calendars.ics?filter=tracked_artist") == \
        "https://www.songkick.com/users/x/calendars.ics?filter=tracked_artist"
    assert songkick_feed_url("http://www.songkick.com/users/x/calendars.ics") == "https://www.songkick.com/users/x/calendars.ics"
    assert songkick_feed_url("https://evil.example/songkick.com.ics") is None
    assert songkick_feed_url("") is None


def test_feed_merges_with_musicbrainz_and_geocodes(tmp_path):
    settings = Settings(data_dir=str(tmp_path), concerts_city="Köln", songkick_calendar_url="https://www.songkick.com/u.ics")
    service = ConcertService(None, _http([]), settings)
    service.state = {
        "geo": {"city": "Köln", "lat": 50.94, "lon": 6.96},
        "geocode": {"44894 Bochum": [51.47, 7.30], "13086 Berlin": [52.55, 13.45]},
        "artists": {"The Notwist": {"id": 3, "fetched": 0, "events": [
            {"artist": "The Notwist", "date": "2027-01-16", "city": "Bochum", "country": "DE", "source": "musicbrainz",
             "url": "https://musicbrainz.org/event/x", "venue": None, "lat": None, "lon": None, "time": None}]}},
        "feeds": {"songkick": {"fetched": 0, "events": [
            {"artist": "The Notwist", "artist_id": None, "date": "2027-01-16", "venue": "Bahnhof Langendreer",
             "city": "Bochum", "country": "DE", "place": "44894 Bochum", "source": "songkick", "url": "https://sk/1",
             "lat": None, "lon": None, "time": None, "title": None},
            {"artist": "Mark Eitzel", "artist_id": None, "date": "2027-03-17", "venue": "Theater im Delphi",
             "city": "Berlin", "country": "DE", "place": "13086 Berlin", "source": "songkick", "url": "https://sk/2",
             "lat": None, "lon": None, "time": None, "title": "mit Our Man In The Field"}]}},
    }
    view = service.view(today=date(2027, 1, 1))
    assert [(c["artist"], c["venue"], c["distance_km"], c["artist_id"]) for c in view["near"]] == [
        ("The Notwist", "Bahnhof Langendreer", 64, 3)]
    assert {s["source"] for s in view["near"][0]["sources"]} == {"musicbrainz", "songkick"}
    assert [c["artist"] for c in view["germany"]] == ["Mark Eitzel"]
    assert "songkick" in view["sources"] and view["songkick_shows"] == 2


def test_distance():
    assert round(distance_km(50.94, 6.96, 53.55, 9.99)) in range(350, 365)  # Köln – Hamburg
