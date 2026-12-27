"""The access key of the voice interface: made once, kept in a file only its owner can read.

It is never shown by the app, which itself has no login. Delete the file and restart for a new key.
"""

from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

FILE_NAME = "voice_key.txt"

log = logging.getLogger(__name__)


def load_or_create(data_dir: str) -> str | None:
    """The key, or None when it can neither be read nor written (the interface then stays closed)."""
    path = Path(data_dir) / FILE_NAME
    try:
        if path.exists():
            return path.read_text(encoding="ascii").strip() or None
        path.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_urlsafe(32)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(key + "\n")
    except (OSError, UnicodeDecodeError) as exc:
        log.warning("voice interface is off, no access key in %s: %r", path, exc)
        return None
    log.info("new access key for the voice interface in %s", path)
    return key


def matches(expected: str | None, given: str) -> bool:
    return bool(expected) and secrets.compare_digest(expected.encode(), given.encode())
