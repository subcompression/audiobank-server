"""Which of your artists play a show, judging by its title on a venue's programme.

Titles are free text: "Giant Sand + The DeSoto Caucus", "Vol. 1 - A | B | Bill Frisell Trio",
"Editors - Live 2027". A title is cut at its separators and every run of neighbouring pieces is
looked up among the library's artists, so names that contain a separator themselves ("Earth, Wind &
Fire") are found as well. Tribute shows are left out. A match that could just as well be an ordinary
word ("Low", "Spain") or somebody else ("Holmes & Watson", "Smile" for The Smile) is `sure=False`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.providers.matching import normalize

_LINEUP = r"\s+[|•·/×]\s+|\s*[+•|]\s*|\s*,\s+|\s+&\s+|/|\s+(?:und|and|x|vs\.?|mit|with|w/)\s+" \
          r"|\s*\b(?:special guests?|support(?:ed by)?|feat\.?|featuring)(?=[\s:]):?\s*"
_TITLE = r"\s+[-–—]+\s+|\s*:\s+|\s*[()\[\]\"„“”»«]\s*"
_SEPARATOR = re.compile(f"(?P<title>{_TITLE})|(?P<lineup>{_LINEUP})", re.IGNORECASE)
_JOINS = re.compile(r"^\s*(?:&|und|and|,|x|/)\s*$", re.IGNORECASE)  # may just as well belong to a name
MAX_RUN = 5

_TRIBUTE = re.compile(
    r"tribute|cover[- ]?(?:band|show|abend)|performed by|gespielt von|celebration of|hommage|homage|revival"
    r"|\b(?:music|songs|sounds?|best|story|world|magic|legacy) of\b|\b(?:musik|lieder|songs|werke|hits) von\b"
    r"|in memory|in memoriam|memorial|candlelight|\bthe .* (?:show|story)\b|musical\b", re.IGNORECASE)
# "Robert Forster plays The Go-Betweens": who stands in front of the verb is really there
_PLAYS = re.compile(r"\b(?:plays?|playing|performs?|performing|spielt|spielen|sings?|singt|singen|celebrates?|feiert)\b",
                    re.IGNORECASE)

_PREFIX = re.compile(r"^(?:an evening with|a night with|ein abend mit|konzert mit|live|jazz|concert|konzert)\s+")
_SUFFIX = re.compile(
    r"\s+(?:solo|duo|trio|quartett?|quintett?|sextett?|septett?|(?:and|und) (?:his |her |ihre |seine )?(?:band|friends)"
    r"|live|in concert|unplugged|acoustic|akustik|live in concert|(?:live )?tour|(?:live |tour )?20\d\d)$")
_BAND = re.compile(r"\s+band$")

# names that are also everyday words on a programme: only the complete title counts
_GENERIC = {"live", "party", "jazz", "concert", "konzert", "festival", "tour", "solo", "band", "trio", "guest", "guests",
            "special guest", "support", "friends", "orchestra", "orchester", "chor", "choir", "ensemble", "club", "open air",
            "dj", "rock", "pop", "soul", "blues", "folk", "metal", "punk", "the", "das", "die", "der", "studio", "winter", "sommer", "summer", "weihnachten"}
_NOBODY = {"various", "various artists", "verschiedene", "verschiedene interpreten", "verschiedene kunstler", "unknown artist",
           "unbekannt", "soundtrack", "diverse", "original soundtrack"}
# operas, characters, programmes of others: never sure that it is the band
_AMBIGUOUS = {"tosca", "tamino", "carmen", "aida", "norma", "salome", "elektra", "medea", "alcina", "orlando", "macbeth", "otello",
          "faust", "hamlet", "nabucco", "fidelio", "lulu", "wozzeck", "rusalka", "turandot", "manon", "figaro", "parsifal",
          "tristan", "siegfried", "lohengrin", "evita", "cats", "hair", "chicago", "cinderella", "momo", "pinocchio",
              "freundeskreis"}
# their works are played, they don't
_COMPOSERS = {"johann sebastian bach", "ludwig van beethoven", "wolfgang amadeus mozart", "johannes brahms", "franz schubert",
              "robert schumann", "clara schumann", "frederic chopin", "franz liszt", "richard wagner", "giuseppe verdi",
              "antonio vivaldi", "georg friedrich handel", "georg friedrich haendel", "joseph haydn", "gustav mahler",
              "anton bruckner", "claude debussy", "maurice ravel", "erik satie", "igor strawinsky", "igor stravinsky",
              "dmitri schostakowitsch", "dmitri shostakovich", "pjotr iljitsch tschaikowsky", "pyotr ilyich tchaikovsky",
              "antonin dvorak", "felix mendelssohn bartholdy", "richard strauss", "johann strauss", "edvard grieg",
              "jean sibelius", "bela bartok", "arnold schonberg", "bach", "beethoven", "mozart", "brahms", "schubert",
              "schumann", "chopin", "liszt", "wagner", "verdi", "vivaldi", "handel", "haydn", "mahler", "bruckner", "debussy",
              "ravel", "satie", "tschaikowsky", "strauss", "george gershwin", "giacomo puccini", "georges bizet"}


@dataclass(frozen=True, slots=True)
class Match:
    artist_id: int
    artist: str
    sure: bool


def artist_key(name: str) -> str:
    """'Notwist, The' and 'The Notwist' -> 'notwist'; 'Kruder und Dorfmeister' = 'Kruder & Dorfmeister'"""
    name = re.sub(r"^(.*),\s*(the|die|der|das)$", r"\2 \1", name.strip(), flags=re.IGNORECASE)
    return re.sub(r"\bund\b", "and", normalize(name))


class ArtistIndex:
    def __init__(self, artists: Iterable[tuple[int, str]]) -> None:
        self.by_key: dict[str, tuple[int, str]] = {}
        for artist_id, name in artists:
            key = artist_key(name or "")
            if len(key) >= 2 and key not in _NOBODY and key not in _COMPOSERS:
                self.by_key.setdefault(key, (artist_id, name))

    def _lookup(self, text: str) -> tuple[str, bool] | None:
        """(key, is it surely this artist) for one piece of a title"""
        key = artist_key(text)
        if key in self.by_key:
            return key, True
        for _ in range(3):  # "Bill Frisell Trio Live 2027"
            shorter = _PREFIX.sub("", _SUFFIX.sub("", key)).strip()
            if shorter == key:
                break
            key = shorter
            if key in self.by_key:
                return key, True
        key = _BAND.sub("", key)
        return (key, False) if key in self.by_key else None

    def find(self, title: str) -> list[Match]:
        if _TRIBUTE.search(title) or title.rstrip().endswith("?"):
            return []
        many = title.count(",") >= 4  # "Queen, Pink Floyd, AC/DC, …": whose songs are played
        verb = _PLAYS.search(title)
        if verb and verb.start() > 0:
            title = title[: verb.start()]

        # pieces with their position, and the separator in front of each
        pieces: list[tuple[int, int]] = []
        before: list[re.Match | None] = []
        pos, sep = 0, None
        for m in _SEPARATOR.finditer(title):
            if title[pos: m.start()].strip():
                pieces.append((pos, m.start()))
                before.append(sep)
                sep = m
            elif sep is None or m["title"]:
                sep = m
            pos = m.end()
        if title[pos:].strip():
            pieces.append((pos, len(title)))
            before.append(sep)
            sep = None

        found: dict[str, bool] = {}
        taken: set[int] = set()
        n = len(pieces)
        for length in range(min(n, MAX_RUN), 0, -1):  # longest names first
            for i in range(n - length + 1):
                run = range(i, i + length)
                if taken.intersection(run):
                    continue
                hit = self._lookup(title[pieces[i][0]: pieces[i + length - 1][1]])
                if hit is None:
                    continue
                key, sure = hit
                piece = title[pieces[i][0]: pieces[i + length - 1][1]].strip()
                name = self.by_key[key][1]
                if " " not in key and len(key) < 7 and re.search(r"^the |, the$", name, re.IGNORECASE) \
                        and not re.search(r"^the |, the$", piece, re.IGNORECASE):
                    sure = False  # "Smile" need not be The Smile
                if i > 0 and before[i] is not None and before[i].group().strip()[:1] in ("(", "["):
                    sure = False  # "Robert Forster [The Go-Betweens]": where somebody is from
                whole = length == n
                if key in _GENERIC and (not whole or key in ("the", "das", "die", "der")):
                    continue
                if key in _AMBIGUOUS or (many and not whole):
                    sure = False
                if " " not in key and not whole:
                    # a single word is only sure at the start of the title or in a clear line-up
                    left = before[i]
                    right = before[i + length] if i + length < n else None
                    joined = any(s is not None and _JOINS.match(s.group()) for s in (left, right))
                    sure = sure and not joined and (left is None or left["lineup"] is not None)
                taken.update(run)
                found[key] = found.get(key, False) or sure
        if pieces and 0 not in taken:  # "Get Well Soon Séance Tour": the name, then more words
            words = artist_key(title[pieces[0][0]: pieces[0][1]]).split()
            for k in range(min(len(words) - 1, 6), 1, -1):
                key = " ".join(words[:k])
                if key in self.by_key:
                    rest = " ".join(words[k:])
                    found.setdefault(key, bool(re.search(r"\b(?:tour|live|20\d\d)\b", rest)))
                    break
        return [Match(*self.by_key[key], sure=sure) for key, sure in found.items()]
