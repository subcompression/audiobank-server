"""String normalisation and fuzzy matching for artist/album titles."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_EDITION = re.compile(
    r"[\(\[][^\)\]]*(deluxe|remaster|edition|expanded|anniversary|bonus|mono|stereo|reissue)[^\)\]]*[\)\]]"
    r"|\s+-\s+.*(remaster|edition|version).*$",
    re.IGNORECASE,
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def strip_edition(s: str) -> str:
    """'Kind of Blue (Legacy Edition)' -> 'Kind of Blue'"""
    return _EDITION.sub("", s).strip()


def normalize(s: str) -> str:
    """'The Köln Concert (Deluxe Edition)' -> 'koln concert'"""
    s = _EDITION.sub("", s)
    s = _ascii(s).casefold().replace("&", " and ")
    return _NON_ALNUM.sub(" ", s).strip().removeprefix("the ")


def slugify(s: str) -> str:
    """URL slug as used by most music sites: 'Sigur Rós' -> 'sigur-ros'."""
    s = _ascii(s).casefold().replace("'", "").replace("’", "")
    return _NON_ALNUM.sub("-", s).strip("-")


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def sound_code(s: str) -> str:
    """Kölner Phonetik: names a German speech recognition confuses get the same digits ('Can' = 'Kann')."""
    w = re.sub("[^a-z]", "", normalize(s))
    out: list[str] = []
    for i, c in enumerate(w):
        prev, following = w[i - 1 : i], w[i + 1 : i + 2]
        if c in "aeiouyj":
            code = "0"
        elif c == "h":
            continue
        elif c == "p":
            code = "3" if following == "h" else "1"
        elif c == "b":
            code = "1"
        elif c in "dt":
            code = "8" if following and following in "csz" else "2"
        elif c in "fvw":
            code = "3"
        elif c in "gkq":
            code = "4"
        elif c == "c":
            hard = not following or following in ("ahkloqrux" if i == 0 else "ahkoqux")
            code = "4" if hard and (not prev or prev not in "sz") else "8"
        elif c == "x":
            code = "8" if prev and prev in "ckq" else "48"
        elif c == "l":
            code = "5"
        elif c in "mn":
            code = "6"
        elif c == "r":
            code = "7"
        else:  # s, z
            code = "8"
        out.append(code)
    digits = re.sub(r"(.)\1+", r"\1", "".join(out))
    return digits[:1] + digits[1:].replace("0", "")


def spoken_similarity(heard: str, name: str) -> float:
    """Like similarity(), for text from a speech recognition: the sound counts too, and the
    beginning of a longer name is enough ('Godspeed')."""
    h, n = normalize(heard), normalize(name)
    if not h or not n:
        return 0.0
    if h == n:
        return 1.0
    score = SequenceMatcher(None, h, n).ratio()
    a, b = sound_code(heard), sound_code(name)
    if a and b:
        score = max(score, 0.6 * score + 0.4 * SequenceMatcher(None, a, b).ratio())
    if len(h) >= 5 and n.startswith(h + " "):
        score = max(score, 0.9)
    return score


_VARIANT_WORDS = {
    "box", "boxset", "discbox", "deluxe", "reissue", "remaster", "remastered", "anniversary",
    "expanded", "edition", "sessions", "bootleg", "live", "demos", "outtakes", "anthology",
}


def album_match_confidence(artist: str, album: str, candidate: str) -> float:
    """How well does a free-text title (feed entry, article headline) refer to artist+album?

    Words that mark a different product (box set, deluxe, live ...) and that do not
    occur in the album title itself lower the score, so the review of the original
    album wins over a later reissue review.
    """
    cand = normalize(candidate)
    na, nt = normalize(artist), normalize(album)
    if not cand or not nt:
        return 0.0
    if na and na in cand and nt in cand:
        score = 0.95
    else:
        score = SequenceMatcher(None, f"{na} {nt}".strip(), cand).ratio()
    extra = (set(cand.split()) & _VARIANT_WORDS) - set(nt.split())
    return max(0.0, score - 0.1 * min(len(extra), 3))


def truncate(text: str | None, limit: int = 300) -> str | None:
    if not text:
        return None
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + " …"
