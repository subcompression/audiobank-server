"""Saved concerts ("Gemerkt"): shows put aside from the home page's concert list.

The list lives as JSON in app_state (key "saved_concerts"), soonest first. Each show is stored
as it was when saved, so it stays even if a source drops it later; shows in the past fall off.
Every saved show can be downloaded as an .ics file for the phone's calendar.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator

from app.db.models import AppState
from app.providers.matching import normalize

router = APIRouter(prefix="/api/concerts/saved", tags=["concerts"])

KEY = "saved_concerts"
MAX_ITEMS = 300
WEB = re.compile(r"^https?://[^\s\x00-\x1f\x7f]+$")
SHOW_HOURS = 3  # assumed length of a show with a start time


class Source(BaseModel):
    source: str = Field(max_length=40)
    url: str | None = Field(default=None, max_length=1000)

    @field_validator("url")
    @classmethod
    def _web_only(cls, v: str | None) -> str | None:
        return v if v and WEB.match(v) else None


class SavedConcert(BaseModel):
    artist: str = Field(min_length=1, max_length=300)
    artist_id: int | None = None
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str | None = Field(default=None, pattern=r"^\d{1,2}:\d{2}$")
    venue: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=200)
    country: str | None = Field(default=None, max_length=10)
    title: str | None = Field(default=None, max_length=300)
    distance_km: int | None = None
    sources: list[Source] = Field(default_factory=list, max_length=6)


def concert_id(artist: str, day: str, city: str | None) -> str:
    raw = f"{normalize(artist)}|{day}|{normalize(city or '')}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


async def _load(session) -> list[dict]:
    row = await session.get(AppState, KEY)
    try:
        return json.loads(row.value) if row else []
    except ValueError:
        return []


async def _store(session, items: list[dict]) -> None:
    items = sorted(items, key=lambda i: (i["date"], i.get("time") or ""))[:MAX_ITEMS]
    row = await session.get(AppState, KEY)
    value = json.dumps(items, ensure_ascii=False)
    if row:
        row.value = value
    else:
        session.add(AppState(key=KEY, value=value))
    await session.commit()


def upcoming(items: list[dict], today: date) -> list[dict]:
    return [i for i in items if i["date"] >= today.isoformat()]


@router.get("")
async def saved(request: Request) -> dict:
    async with request.app.state.db_sessionmaker() as session:
        items = await _load(session)
        keep = upcoming(items, date.today())
        if len(keep) != len(items):
            await _store(session, keep)
    return {"items": keep}


@router.post("")
async def save(request: Request, body: SavedConcert) -> dict:
    cid = concert_id(body.artist, body.date, body.city)
    async with request.app.state.db_sessionmaker() as session:
        items = [i for i in await _load(session) if i["id"] != cid]
        items.append({**body.model_dump(), "id": cid, "saved_at": datetime.now(UTC).isoformat()})
        await _store(session, items)
    return {"saved": True, "id": cid}


@router.delete("/{cid}")
async def unsave(request: Request, cid: str) -> dict:
    async with request.app.state.db_sessionmaker() as session:
        items = await _load(session)
        await _store(session, [i for i in items if i["id"] != cid])
    return {"saved": False}


def _esc(text: str) -> str:
    text = " ".join(text.splitlines())
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def _fold(line: str) -> str:
    """RFC 5545: lines longer than 75 octets continue on the next line after a space."""
    out, chunk = [], b""
    for ch in line:
        b = ch.encode()
        if len(chunk) + len(b) > 74:
            out.append(chunk.decode())
            chunk = b" "
        chunk += b
    out.append(chunk.decode())
    return "\r\n".join(out)


def to_ics(item: dict, now: datetime | None = None) -> str:
    """One VEVENT. With a start time: floating local time (the phone's zone), 3 h long;
    without: an all-day event."""
    now = now or datetime.now(UTC)
    day = date.fromisoformat(item["date"])
    if item.get("time"):
        h, m = (int(x) for x in item["time"].split(":"))
        start = datetime(day.year, day.month, day.day, h, m)
        end = start + timedelta(hours=SHOW_HOURS)
        when = [f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}"]
    else:
        when = [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
    title = item["artist"] + (f" – {item['title']}" if item.get("title") else "")
    location = ", ".join(x for x in (item.get("venue"), item.get("city")) if x)
    url = next((s["url"] for s in item.get("sources", []) if s.get("url")), None)
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//audiobank//Konzerte//DE", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{item['id']}@crate",
        f"DTSTAMP:{now:%Y%m%dT%H%M%SZ}",
        *when,
        f"SUMMARY:{_esc('Konzert: ' + title)}",
    ]
    if location:
        lines.append(f"LOCATION:{_esc(location)}")
    if url:
        lines += [f"URL:{url}", f"DESCRIPTION:{_esc(url)}"]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


@router.get("/{cid}/ics")
async def ics(request: Request, cid: str) -> Response:
    async with request.app.state.db_sessionmaker() as session:
        item = next((i for i in await _load(session) if i["id"] == cid), None)
    if item is None:
        raise HTTPException(404, "Konzert nicht gemerkt")
    name = "".join(c if c.isascii() and c.isalnum() else "-" for c in f"{item['artist']}-{item['date']}")[:60]
    return Response(
        to_ics(item), media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.ics"'},
    )
