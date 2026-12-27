"""A record label's whole catalogue (official albums and EPs) from MusicBrainz, for the label page.

The label is identified through an owned album: its release's label-info names the label with its
MBID. Only if no owned release names it, a label search by exact name is used. The catalogue is
browsed as releases of that label (`release?label=…&type=album|ep&status=official`), grouped into
release groups, and cached in DATA_DIR/label_catalog.json for CACHE_DAYS.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

from app.providers.base import ProviderError
from app.providers.http import ProviderHttp
from app.providers.matching import normalize

log = logging.getLogger(__name__)

API = "https://musicbrainz.org/ws/2"
CACHE_DAYS = 14
PAGE = 100
MAX_PAGES = 15  # 1500 releases: enough for all but the biggest labels
MIN_INTERVAL_S = 1.1
MAX_LABELS_CACHED = 200


def credit_name(credits: list[dict] | None) -> str:
    return "".join(f"{c.get('name') or (c.get('artist') or {}).get('name', '')}{c.get('joinphrase', '')}"
                   for c in credits or []).strip()


def group_releases(releases: list[dict]) -> list[dict]:
    """Releases (with release-group and artist-credit) -> one entry per release group, newest first."""
    groups: dict[str, dict] = {}
    for rel in releases:
        rg = rel.get("release-group") or {}
        rg_id = rg.get("id")
        if not rg_id or rg.get("primary-type") not in ("Album", "EP"):
            continue
        credits = rg.get("artist-credit") or rel.get("artist-credit") or []
        date = rg.get("first-release-date") or rel.get("date") or ""
        entry = groups.get(rg_id)
        if entry is None:
            first = (credits[0].get("artist") or {}) if credits else {}
            groups[rg_id] = {
                "release_group_mbid": rg_id,
                "title": rg.get("title") or rel.get("title") or "",
                "artist_credit": credit_name(credits),
                "artist_mbid": first.get("id"),
                "artist_name": first.get("name") or credit_name(credits),
                "date": date,
                "primary_type": rg.get("primary-type"),
                "secondary_types": rg.get("secondary-types") or [],
            }
        elif date and (not entry["date"] or date < entry["date"]):
            entry["date"] = date
    out = list(groups.values())
    out.sort(key=lambda e: (e["date"] or "0000"), reverse=True)
    return out


class LabelCatalog:
    def __init__(self, http: ProviderHttp, data_dir: str) -> None:
        self.http = http
        self.path = Path(data_dir) / "label_catalog.json"
        self.state: dict = self._load()
        self._locks: dict[str, asyncio.Lock] = {}

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        if len(self.state) > MAX_LABELS_CACHED:
            for key, _ in sorted(self.state.items(), key=lambda kv: kv[1].get("fetched", 0))[:-MAX_LABELS_CACHED]:
                self.state.pop(key, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    async def _get(self, path: str, **params) -> dict | None:
        resp = await self.http.get("musicbrainz", f"{API}/{path}", params={"fmt": "json", **params},
                                   min_interval_s=MIN_INTERVAL_S)
        if resp.status_code in (400, 404):
            return None
        if resp.is_error:
            raise ProviderError("musicbrainz", f"HTTP {resp.status_code}")
        return resp.json()

    async def label_mbid(self, name: str, release_mbids: list[str]) -> str | None:
        """The label's MBID: from an owned release's label-info, else an exact-name label search."""
        want = normalize(name)
        for release in release_mbids[:3]:
            data = await self._get(f"release/{release}", inc="labels")
            for info in (data or {}).get("label-info") or []:
                label = info.get("label") or {}
                if label.get("id") and normalize(label.get("name") or "") == want:
                    return label["id"]
        data = await self._get("label", query=f'label:"{name}"', limit=5)
        for label in (data or {}).get("labels") or []:
            if normalize(label.get("name") or "") == want:
                return label.get("id")
        return None

    async def _browse(self, mbid: str) -> list[dict]:
        releases: list[dict] = []
        for page in range(MAX_PAGES):
            data = await self._get("release", label=mbid, type="album|ep", status="official",
                                   inc="release-groups+artist-credits", limit=PAGE, offset=page * PAGE)
            batch = (data or {}).get("releases") or []
            releases.extend(batch)
            total = (data or {}).get("release-count") or 0
            if not batch or len(releases) >= total:
                break
        return releases

    async def catalog(self, name: str, release_mbids: list[str]) -> dict | None:
        """{"mbid", "items", "fetched"} for the label, from cache when fresh; None if MusicBrainz
        does not know it. Raises ProviderError when MusicBrainz cannot be reached."""
        key = normalize(name)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self.state.get(key)
            if cached and time.time() - cached.get("fetched", 0) < CACHE_DAYS * 86400:
                return cached if cached.get("mbid") else None
            mbid = await self.label_mbid(name, release_mbids)
            entry = {"name": name, "mbid": mbid, "fetched": time.time(), "items": []}
            if mbid:
                entry["items"] = group_releases(await self._browse(mbid))
                log.info("label catalogue %s: %d albums", name, len(entry["items"]))
            self.state[key] = entry
            self._save()
            return entry if mbid else None
