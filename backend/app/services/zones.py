"""Zone settings: fixed volume (e.g. WiiM -> DAC -> passive preamp) and max-volume limits.

A fixed zone is enforced, not just hidden in the UI: whenever LMS reports a
volume change (other apps, sync-group volume propagation, reconnects), the
volume is set back to the configured value.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import ZoneSettings
from app.lms.client import LMSClient, LMSError
from app.services.events import LMSEvent

log = logging.getLogger(__name__)

VolumeMode = Literal["variable", "fixed"]
ENFORCE_ON = {"mixer", "client", "power", "sync", "listener"}


class VolumeLockedError(Exception):
    def __init__(self, fixed_volume: int) -> None:
        super().__init__(f"Lautstärke dieser Zone ist fest auf {fixed_volume} eingestellt")
        self.fixed_volume = fixed_volume


@dataclass(slots=True)
class ZoneConfig:
    player_id: str
    volume_mode: VolumeMode = "variable"
    fixed_volume: int = 100
    max_volume: int | None = None
    hidden: bool = False  # left out of the zone list (e.g. duplicate AirPlay bridges)
    icon: str | None = None  # zone symbol in the app (streamer, speaker, headphones …)

    @property
    def fixed(self) -> bool:
        return self.volume_mode == "fixed"

    def as_dict(self) -> dict:
        return asdict(self)


class ZoneSettingsService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], lms: LMSClient) -> None:
        self.sessionmaker = sessionmaker
        self.lms = lms
        self._cache: dict[str, ZoneConfig] = {}
        self._enforcing: set[str] = set()

    async def load(self) -> None:
        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(ZoneSettings))).all()
        self._cache = {
            r.player_id: ZoneConfig(r.player_id, r.volume_mode, r.fixed_volume, r.max_volume, bool(r.hidden), r.icon)  # type: ignore[arg-type]
            for r in rows
        }

    def get(self, player_id: str) -> ZoneConfig:
        return self._cache.get(player_id) or ZoneConfig(player_id)

    def all(self) -> list[ZoneConfig]:
        return list(self._cache.values())

    async def set_hidden(self, player_id: str, hidden: bool) -> ZoneConfig:
        cfg = self.get(player_id)
        cfg = ZoneConfig(cfg.player_id, cfg.volume_mode, cfg.fixed_volume, cfg.max_volume, hidden, cfg.icon)
        await self._save(cfg)
        return cfg

    async def set_icon(self, player_id: str, icon: str | None) -> ZoneConfig:
        cfg = self.get(player_id)
        cfg = ZoneConfig(cfg.player_id, cfg.volume_mode, cfg.fixed_volume, cfg.max_volume, cfg.hidden, icon)
        await self._save(cfg)
        return cfg

    async def update(self, cfg: ZoneConfig) -> ZoneConfig:
        """Volume settings; whether the zone is hidden and its symbol stay as they are."""
        cfg.hidden = self.get(cfg.player_id).hidden
        cfg.icon = self.get(cfg.player_id).icon
        await self._save(cfg)
        if cfg.fixed:
            await self._prepare_fixed_player(cfg.player_id)
            await self.enforce(cfg.player_id)
        return cfg

    async def _save(self, cfg: ZoneConfig) -> None:
        async with self.sessionmaker() as session, session.begin():
            row = await session.get(ZoneSettings, cfg.player_id)
            if row is None:
                row = ZoneSettings(player_id=cfg.player_id)
                session.add(row)
            row.volume_mode = cfg.volume_mode
            row.fixed_volume = cfg.fixed_volume
            row.max_volume = cfg.max_volume
            row.hidden = cfg.hidden
            row.icon = cfg.icon
        self._cache[cfg.player_id] = cfg

    # ------------------------------------------------------------ volume API

    async def target_volume(self, player_id: str, *, volume: int | None, delta: int | None) -> int:
        """Absolute target for a volume request, respecting fixed mode and max volume."""
        cfg = self.get(player_id)
        if cfg.fixed:
            raise VolumeLockedError(cfg.fixed_volume)
        if delta is not None:
            current = (await self.lms.player_status(player_id)).volume or 0
            volume = abs(current) + delta
        target = max(0, min(100, volume or 0))
        if cfg.max_volume is not None:
            target = min(target, cfg.max_volume)
        return target

    # ----------------------------------------------------------- enforcement

    async def _prepare_fixed_player(self, player_id: str) -> None:
        # Stop LMS from copying group volume changes onto this player.
        try:
            await self.lms.request(player_id, ["playerpref", "syncVolume", 0])
        except LMSError as exc:
            log.warning("could not disable syncVolume for %s: %s", player_id, exc)

    async def enforce(self, player_id: str) -> bool:
        """Reset volume of a fixed zone if it drifted. Returns True if it was changed."""
        cfg = self.get(player_id)
        if not cfg.fixed or player_id in self._enforcing:
            return False
        self._enforcing.add(player_id)
        try:
            status = await self.lms.player_status(player_id)
            if status.volume is None or abs(status.volume) == cfg.fixed_volume:
                return False
            log.info("zone %s: volume %s -> fixed %s", player_id, status.volume, cfg.fixed_volume)
            await self.lms.set_volume(player_id, cfg.fixed_volume)
            return True
        except LMSError as exc:
            log.debug("enforce %s failed: %s", player_id, exc)
            return False
        finally:
            self._enforcing.discard(player_id)

    async def enforce_all(self) -> None:
        for cfg in self.all():
            if cfg.fixed:
                await self.enforce(cfg.player_id)

    async def handle_event(self, event: LMSEvent) -> None:
        if event.kind not in ENFORCE_ON:
            return
        if event.player_id is None or event.kind in {"sync", "listener"}:
            await self.enforce_all()
        elif self.get(event.player_id).fixed:
            await asyncio.sleep(0.2)  # let LMS settle (bridges report volume asynchronously)
            await self.enforce(event.player_id)
