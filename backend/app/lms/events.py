"""Persistent connection to the LMS command line interface (TCP 9090).

`subscribe <events>` makes LMS push one line per matching command, e.g.
    aa%3Abb%3Acc%3Add%3Aee%3Aff mixer volume 35
Tokens are URL-encoded. Lines are turned into LMSEvent and published on the bus.
"""

from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import quote, unquote

from app.services.events import EventBus, LMSEvent

log = logging.getLogger(__name__)

SUBSCRIBE = "mixer,playlist,pause,play,stop,power,sync,client,newmetadata,time"
_PLAYER_ID = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def parse_cli_line(line: str) -> LMSEvent | None:
    tokens = [unquote(t) for t in line.strip().split(" ") if t]
    if not tokens or tokens[0] in {"subscribe", "login", "listen"}:
        return None
    if _PLAYER_ID.match(tokens[0]):
        event = LMSEvent(player_id=tokens[0].lower(), command=tuple(tokens[1:]))
        return None if event.kind == "time" and event.command[1:2] in ((), ("?",)) else event  # only seeks
    return LMSEvent(player_id=None, command=tuple(tokens))


class LMSCliListener:
    def __init__(
        self,
        host: str,
        port: int,
        bus: EventBus,
        *,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self.host, self.port, self.bus = host, port, bus
        self.username, self.password = username, password

    @staticmethod
    async def _handshake(reader: asyncio.StreamReader) -> bool:
        """LMS echoes the subscribe command (after an optional 'login user ******' line)."""
        try:
            for _ in range(2):
                line = await asyncio.wait_for(reader.readline(), 5)
                if line.startswith(b"subscribe"):
                    return True
                if not line.startswith(b"login"):
                    return False
        except TimeoutError:
            return False
        return False

    async def run(self) -> None:
        backoff = 1.0
        while True:
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 10)
            except (OSError, TimeoutError) as exc:
                log.warning("LMS CLI %s:%s unreachable (%r), retry in %.0fs", self.host, self.port, exc, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue

            backoff = 1.0
            try:
                if self.username:
                    writer.write(f"login {quote(self.username)} {quote(self.password or '')}\n".encode())
                writer.write(f"subscribe {SUBSCRIBE}\n".encode())
                await writer.drain()
                if await self._handshake(reader):
                    log.info("LMS CLI subscribed (%s:%s)", self.host, self.port)
                    self.bus.connected = True
                    self.bus.publish(LMSEvent(None, ("listener", "connected")))
                    while line := await reader.readline():
                        event = parse_cli_line(line.decode("utf-8", "replace"))
                        if event:
                            self.bus.publish(event)
                    log.warning("LMS CLI connection closed by server")
                else:
                    log.warning("%s:%s did not answer like an LMS CLI (check LMS_CLI_PORT / password)",
                                self.host, self.port)
                    backoff = 60.0
            except (OSError, ConnectionError) as exc:
                log.warning("LMS CLI connection lost: %r", exc)
            finally:
                self.bus.connected = False
                writer.close()
            await asyncio.sleep(backoff)
