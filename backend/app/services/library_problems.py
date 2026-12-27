"""What is wrong with the music itself: unfinished or empty files, empty folders, and artist names that
differ by a typo. Only looks; nothing here changes the music folder."""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from app.services.artist_groups import ArtistGroup

UNFINISHED = (".tmp", ".part", ".partial", ".crdownload")  # broken-off copies and downloads
AUDIO = (".flac", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".aif", ".aiff", ".ape", ".wv", ".wma",
         ".dsf", ".dff", ".alac", ".mpc")
CLUTTER = {"thumbs.db", "desktop.ini"}  # left behind by Windows; a folder with nothing else is empty
SYSTEM_DIRS = {"$recycle.bin", "system volume information", "lost+found"}
MIN_NAME = 6  # shorter names are one letter apart too often ("Can", "Cam")


@dataclass(slots=True)
class FileProblems:
    unfinished: dict[str, list[str]] = field(default_factory=dict)  # folder -> file names
    empty_files: dict[str, list[str]] = field(default_factory=dict)
    empty_folders: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)


def scan_files(root: Path) -> FileProblems | None:
    """None when the folder is missing or empty, i.e. the disk is not there. Paths are relative to `root`."""
    out = FileProblems()
    music = 0  # audio files seen so far, unfinished ones included

    def visit(path: Path, rel: str) -> bool:
        """Whether the folder holds anything, at any depth."""
        nonlocal music
        try:
            with os.scandir(path) as it:
                entries = sorted(it, key=lambda e: e.name.casefold())
        except OSError:
            out.unreadable.append(rel or ".")
            return True
        filled = False
        empty_below: list[str] = []
        for entry in entries:
            low, here = entry.name.casefold(), f"{rel}/{entry.name}" if rel else entry.name
            if low.startswith(".") or low in CLUTTER or low in SYSTEM_DIRS:
                continue
            if entry.is_dir(follow_symlinks=False):
                music_before, known = music, len(out.empty_folders)
                if visit(path / entry.name, here):
                    filled = True
                    if not rel and music == music_before:
                        # files, but no music: a backup or the like beside the collection. Its empty folders
                        # are none of our business (a Roon backup has thousands).
                        del out.empty_folders[known:]
                else:
                    empty_below.append(here)
                continue
            filled = True
            music += low.endswith(UNFINISHED + AUDIO)
            if low.endswith(UNFINISHED):
                out.unfinished.setdefault(rel, []).append(entry.name)
            elif low.endswith(AUDIO):
                try:
                    if entry.stat().st_size == 0:
                        out.empty_files.setdefault(rel, []).append(entry.name)
                except OSError:
                    out.unreadable.append(here)
        if filled or not rel:  # otherwise the folder above reports itself, once
            out.empty_folders.extend(empty_below)
        return filled

    if not root.is_dir() or not visit(root, ""):
        return None
    out.empty_folders.sort(key=str.casefold)
    return out


def _digits(name: str) -> str:
    return "".join(c for c in name if c.isdigit())


def similar_names(groups: list[ArtistGroup], keys: dict[int, str], mbids: dict[int, str]) -> list[list[ArtistGroup]]:
    """Pairs of artists whose names are a typo apart: one letter missing, added, wrong, or two swapped,
    or the same words in another order ("Davis Miles").
    `keys`: compared spelling per Lyrion id; `mbids`: MusicBrainz id per artist row."""
    # names a typo apart become equal when one letter is left out of each (or of only one of them)
    buckets: dict[str, list[ArtistGroup]] = defaultdict(list)
    for g in groups:
        key = keys[g.main.id]
        if len(key) >= MIN_NAME:
            for variant in {key, _word_order(key), *(key[:i] + key[i + 1:] for i in range(len(key)))}:
                buckets[variant].append(g)
    pairs: dict[tuple[int, int], list[ArtistGroup]] = {}
    for bucket in buckets.values():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1:]:
                ka, kb = keys[a.main.id], keys[b.main.id]
                ma, mb = mbids.get(a.artist_id), mbids.get(b.artist_id)
                if ka == kb or _digits(ka) != _digits(kb) or (ma and mb and ma != mb):
                    continue  # namesakes, "Vol 1" and "Vol 2", or two artists MusicBrainz knows
                if _word_order(ka) == _word_order(kb) or _typo_apart(ka, kb):
                    pairs[min(a.main.id, b.main.id), max(a.main.id, b.main.id)] = [a, b]
    return sorted(pairs.values(), key=lambda p: keys[p[0].main.id])


def _word_order(key: str) -> str:
    return " ".join(sorted(key.split()))


def _typo_apart(a: str, b: str) -> bool:
    if len(a) > len(b):
        a, b = b, a
    i = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(a))
    if len(a) < len(b):
        return a[i:] == b[i + 1:]
    return a[i + 1:] == b[i + 1:] or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])
