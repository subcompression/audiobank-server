"""Saved concerts and their calendar files."""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.api.saved_concerts import to_ics, upcoming

SHOW = {
    "artist": "The Notwist", "artist_id": 500, "date": "2099-01-16", "time": None,
    "venue": "Bahnhof Langendreer", "city": "Bochum", "country": "DE", "title": None, "distance_km": 21,
    "sources": [{"source": "songkick", "url": "https://www.songkick.com/concerts/1"}],
}


def test_save_list_ics_and_remove(client):
    res = client.post("/api/concerts/saved", json=SHOW)
    cid = res.json()["id"]
    client.post("/api/concerts/saved", json=SHOW)  # saving twice keeps one
    items = client.get("/api/concerts/saved").json()["items"]
    assert [i["id"] for i in items] == [cid]
    assert items[0]["venue"] == "Bahnhof Langendreer"

    ics = client.get(f"/api/concerts/saved/{cid}/ics")
    assert ics.status_code == 200
    assert ics.headers["content-type"].startswith("text/calendar")
    assert "attachment" in ics.headers["content-disposition"]
    body = ics.text
    assert "DTSTART;VALUE=DATE:20990116" in body and "DTEND;VALUE=DATE:20990117" in body
    assert "SUMMARY:Konzert: The Notwist" in body
    assert "LOCATION:Bahnhof Langendreer\\, Bochum" in body

    client.delete(f"/api/concerts/saved/{cid}")
    assert client.get("/api/concerts/saved").json()["items"] == []
    assert client.get(f"/api/concerts/saved/{cid}/ics").status_code == 404


def test_rejects_bad_dates(client):
    assert client.post("/api/concerts/saved", json={**SHOW, "date": "16.01.2099"}).status_code == 422


def test_timed_show_and_folding():
    item = {**SHOW, "id": "x", "time": "19:30", "title": "mit " + "Vorband " * 20}
    body = to_ics(item, now=datetime(2026, 12, 19, tzinfo=UTC))
    assert "DTSTART:20990116T193000" in body and "DTEND:20990116T223000" in body
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    assert "\r\n " in body  # the long summary was folded


def test_past_shows_fall_off():
    items = [{**SHOW, "date": "2026-12-18"}, {**SHOW, "date": "2026-12-19"}]
    assert [i["date"] for i in upcoming(items, date(2026, 12, 19))] == ["2026-12-19"]
