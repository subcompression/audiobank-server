"""Versions of one album: LMS lists the files on disk and the same album from the TIDAL collection
(extid "tidal:album:…") as two albums. Lists show them as one tile; the album page offers a switch.

Two LMS albums are versions of each other when artist and title match after normalisation
(case, punctuation, "The", accents) – "Hail To The Thief" and "Hail To the Thief" are one album,
"OK Computer" and "OK Computer OKNOTOK 1997 2017" are not.
"""

from __future__ import annotations

from app.lms.models import Album
from app.providers.matching import normalize
from app.services.artist_groups import artist_key

SOURCE_ORDER = {"local": 0, "tidal": 1}


def source_of(album: Album) -> str:
    """'local' for files, else the streaming service from the extid ('tidal', 'qobuz', …)."""
    if not album.extid:
        return "local"
    return album.extid.split(":", 1)[0].lower() or "stream"


def version_key(album: Album) -> str:
    return f"{artist_key(album.artist or '')}|{normalize(album.album)}"


def version_ref(album: Album) -> dict:
    return {"id": album.id, "source": source_of(album), "title": album.album, "year": album.year,
            "artwork_track_id": album.artwork_track_id}


def group_albums(albums: list[Album]) -> list[dict]:
    """One entry per album, in list order; the primary version (files before streams) carries the fields,
    `versions` lists all of them (primary first)."""
    groups: dict[str, list[Album]] = {}
    for album in albums:
        groups.setdefault(version_key(album), []).append(album)
    out = []
    for key, members in groups.items():
        members.sort(key=lambda a: SOURCE_ORDER.get(source_of(a), 9))
        primary = members[0]
        out.append(primary.model_dump() | {"source": source_of(primary), "group_key": key,
                                           "versions": [version_ref(a) for a in members]})
    return out


def format_label(track) -> str | None:
    """'FLAC 24/96', 'FLAC 16/44.1', 'MP3 320' … from an LMS track (None if unknown)."""
    if track is None or not track.type:
        return None
    codec = {"flc": "FLAC", "alc": "ALAC", "aif": "AIFF", "wav": "WAV", "mp3": "MP3", "aac": "AAC",
             "ogg": "Ogg", "ops": "Opus", "dsf": "DSD", "dff": "DSD", "wvp": "WavPack"}.get(track.type, track.type.upper())
    if track.samplesize and track.samplerate:
        rate = track.samplerate / 1000
        return f"{codec} {track.samplesize}/{rate:g}"
    if track.bitrate:
        kbps = "".join(ch for ch in str(track.bitrate) if ch.isdigit())
        return f"{codec} {kbps}" if kbps and int(kbps) > 0 else codec  # streams report bitrate 0
    return codec
