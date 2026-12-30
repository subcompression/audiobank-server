"""In-process event bus fed by the LMS CLI listener."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class LMSEvent:
    player_id: str | None
    command: tuple[str, ...]
    at: float = field(default_factory=time.monotonic, compare=False)

    @property
    def kind(self) -> str:
        return self.command[0] if self.command else ""


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[LMSEvent]] = set()
        self.connected = False  # True while the CLI listener has a live connection

    def subscribe(self, maxsize: int = 200) -> asyncio.Queue[LMSEvent]:
        q: asyncio.Queue[LMSEvent] = asyncio.Queue(maxsize=maxsize)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[LMSEvent]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: LMSEvent) -> None:
        for q in list(self._subscribers):
            if q.full():  # slow consumer: drop the oldest event
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(event)
