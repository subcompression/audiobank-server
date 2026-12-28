"""Understanding a spoken wish: which artist and which room are meant.

The text comes from a speech recognition, which writes English names the way they sound in German.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.lms.models import Player
from app.providers.matching import normalize, spoken_similarity
from app.services.artist_groups import artist_key, credit_parts

SURE = 0.85  # play it
ALONE = 0.8  # also enough when no other name comes near ("Nik Dreik")
ALONE_LEAD = 0.15
SURE_FOREIGN = 0.9  # an artist you don't own, known only as similar to others
MAYBE = 0.7  # ask "Meintest du …?"
CLOSE = 0.03  # two names this close together: ask instead of guessing
ROOM_SURE = 0.8

_LEAD_IN = re.compile(
    r"^(?:spiele?\s+)?(?:(?:mir\s+)?(?:bitte\s+)?)"
    r"(?:(?:so\s*|irgend)?(?:et)?was|musik|songs?|lieder|titel)?\s*(?:ähnlich(?:es|e)?\s*)?(?:so\s+)?wie\s+",
    re.IGNORECASE,
)
_ROOM_AT_END = re.compile(r"^(.+)\s+(?:im|in|auf|am)\s+((?:der|dem|den|die|das)\s+)?(.+)$", re.IGNORECASE)
_ROOM_ARTICLES = re.compile(r"^(?:(?:im|in|auf|am)\s+)?(?:(?:der|dem|den|die|das)\s+)?", re.IGNORECASE)
_ARTICLE_LAST = re.compile(r"^(.*), (the|die|der|das|les|la|le)$", re.IGNORECASE)
_IN_THE = re.compile(r"(zimmer|büro|flur|bad|keller|garten|studio|wintergarten|schuppen)$", re.IGNORECASE)
_IN_DER = re.compile(r"(küche|diele|werkstatt|garage|stube|bibliothek)$", re.IGNORECASE)


@dataclass(slots=True)
class Known:
    """An artist the app knows, one per name."""

    id: int
    name: str
    in_library: bool
    links: int = 0  # similar artists stored for it
    spellings: list[int] = field(default_factory=list)  # ids of all entries with this name

    @property
    def spoken(self) -> str:
        """'Clash, The' -> 'The Clash'"""
        return _ARTICLE_LAST.sub(r"\2 \1", self.name)


@dataclass(slots=True)
class Match:
    sure: Known | None = None
    maybe: list[Known] = field(default_factory=list)


def clean_wish(text: str) -> str:
    """'was wie Nick Drake' -> 'Nick Drake'"""
    text = text.strip().strip(".!?„“\"").strip()
    return _LEAD_IN.sub("", text).strip() or text


def _spoken_numbers() -> dict[str, int]:
    """'null' … 'hundert': a speech recognition may write numbers as words."""
    ones = ["", "ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun"]
    tens = ["", "zehn", "zwanzig", "dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig"]
    out = {"null": 0, "elf": 11, "zwölf": 12, "sechzehn": 16, "siebzehn": 17, "hundert": 100, "einhundert": 100, "eins": 1}
    for i, one in enumerate(ones[1:], 1):
        out[one] = i
        out.setdefault(f"{one}zehn", 10 + i)
        for t, ten in enumerate(tens[2:], 2):
            out[f"{one}und{ten}"] = 10 * t + i
    out.update({ten: 10 * t for t, ten in enumerate(tens) if t})
    return out


NUMBERS = _spoken_numbers()
_NUMBER = r"(?P<n>\d{1,3}|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + ")"
_LOUD = r"(?:(?:einer\s+|der\s+)?lautstärke\s+(?:von\s+|auf\s+)?)"
_VOLUMES = [re.compile(p, re.IGNORECASE) for p in (
    # "auf 20 % Lautstärke", "bei 20 Prozent", "mit einer Lautstärke von 20", "Lautstärke 20"
    rf"[\s,]*(?:\b(?:und\s+)?(?:auf|bei|mit)\s+)?{_LOUD}?\b{_NUMBER}\s*(?:%|prozent\b)(?:\s*(?:der\s+)?lautstärke\b)?",
    rf"[\s,]*(?:\b(?:und\s+)?(?:auf|bei|mit)\s+)?\b{_LOUD}{_NUMBER}\b",
    rf"[\s,]*\b(?:auf|bei|mit)\s+{_NUMBER}\s+lautstärke\b",
    rf"[\s,]*\b(?:auf|bei)\s+{_NUMBER}$",  # nothing says it is a volume: only at the very end
)]


def split_volume(text: str) -> tuple[str, int | None]:
    """'Nick Drake in der Küche auf 20 % Lautstärke' -> ('Nick Drake in der Küche', 20)"""
    text = text.strip().rstrip(".!? ")
    for pattern in _VOLUMES:
        if m := pattern.search(text):
            word = m["n"].lower()
            rest = " ".join(f"{text[:m.start()]} {text[m.end():]}".split())
            if not rest and pattern is _VOLUMES[-1]:
                break
            return rest, min(100, int(word) if word.isdigit() else NUMBERS[word])
    return text, None


def split_room(text: str) -> tuple[str, str] | None:
    """'Nick Drake in der Küche' -> ('Nick Drake', 'Küche'): the end of a wish sent as one piece."""
    m = _ROOM_AT_END.match(text)
    return (m.group(1), m.group(3)) if m else None


def match_artist(heard: str, known: Iterable[Known]) -> Match:
    best: dict[str, tuple[float, Known]] = {}
    spellings: dict[str, list[int]] = {}
    for a in known:
        if credit_parts(a.name):
            continue  # "A, B": a joint credit, not an artist
        score = spoken_similarity(heard, a.spoken)
        if score < MAYBE:
            continue
        key = artist_key(a.name)
        spellings.setdefault(key, []).append(a.id)
        # several spellings of a name: the one that leads to the most music
        if key not in best or (a.in_library, a.links, score) > (best[key][1].in_library, best[key][1].links, best[key][0]):
            best[key] = (max(score, best[key][0]) if key in best else score, a)
    for key, (_, a) in best.items():
        a.spellings = spellings[key]
    ranked = sorted(best.values(), key=lambda x: (x[0], x[1].in_library, x[1].links), reverse=True)
    own = [r for r in ranked if r[1].in_library]
    for pool, limit in ((own, SURE), (ranked, SURE_FOREIGN)):
        if not pool or pool[0][0] < limit:
            continue
        exact_elsewhere = pool is own and pool[0][0] < 1.0 and ranked[0][0] == 1.0
        if exact_elsewhere:
            continue  # said exactly like an artist you don't own
        top = pool[0][0]
        rivals = [a for s, a in pool if top - s < CLOSE] if top < 1.0 else pool[0][1:]
        return Match(sure=pool[0][1]) if len(rivals) == 1 else Match(maybe=list(rivals[:2]))
    if own and own[0][0] >= ALONE and all(own[0][0] - s >= ALONE_LEAD for s, a in ranked if a is not own[0][1]):
        return Match(sure=own[0][1])
    return Match(maybe=[a for _, a in (own or ranked)[:2]])


def room_name(name: str) -> str:
    """'Wohnzimmer (Streamer)' -> 'Wohnzimmer'"""
    return re.sub(r"\s*\([^)]*\)", "", name).strip() or name


def _room_score(want: str, name: str) -> float:
    w, n = normalize(want), normalize(room_name(name))
    if not w or not n:
        return 0.0
    if w == n:
        return 1.0
    if f" {w} " in f" {n} ":
        return 0.95
    if len(w) >= 3 and n.startswith(w):  # "Bad" = "Badezimmer"
        return 0.9
    return spoken_similarity(want, room_name(name))


def match_rooms(want: str, players: list[Player]) -> list[Player]:
    """The players meant: one, several that fit equally well, or none."""
    want = _ROOM_ARTICLES.sub("", want.strip()).strip() or want
    scored = [(s, p) for p in players if (s := _room_score(want, p.name)) >= ROOM_SURE]
    if not scored:
        return []
    top = max(s for s, _ in scored)
    best = [p for s, p in scored if s == top]
    return [p for p in best if p.connected] or best[:1]


_VERB = re.compile(  # "Macht", "Mache", "Machst", "Machen": one small sound, and a speech recognition writes any of them
    r"^((?:(?:hey |okay )?jarvis[\s,]+)?(?:(?:bitte|kannst du|könntest du)\s+)?)"
    r"(?:(mach|dreh|stell|spiel|leg|hör|stopp|pausier|setz|beend|überspring)(?:e|t|et|st|est|en)?|(schalt|halt)(?:e|et|est|en)?|(hält)(?:st)?|(stop))"
    r"(?=[\s,.!?]|$)", re.IGNORECASE)


def plain_verb(text: str) -> str:
    """'Macht die Musik aus' -> 'Mach die Musik aus'; only the verb the sentence begins with"""
    def stem(m: re.Match) -> str:
        verb = (m[2] or m[3] or ("halt" if m[4] else "stopp")).lower()
        return m[1] + verb.capitalize()
    return _VERB.sub(stem, text.strip(), count=1)


def listed(parts: Iterable[str]) -> str:
    """'in der Küche, im Bad und im Wohnzimmer'"""
    *first, last = dict.fromkeys(parts)
    return f"{', '.join(first)} und {last}" if first else last


def _without_model(player: Player) -> str:
    """'Küche AB12' -> 'Küche': what follows the room and is a device, not a word"""
    words = room_name(player.name).split()
    models = {normalize(m) for m in (player.model, player.modelname) if m}
    while len(words) > 1 and (normalize(words[-1]) in models or re.fullmatch(r"(?=.*\d)(?=.*[^\W\d]).+", words[-1])):
        words.pop()
    return " ".join(words)


def spoken_names(players: Iterable[Player]) -> dict[str, str]:
    """How to call each player: without its device name, unless two would be called the same then."""
    players = list(players)
    short = {p.playerid: _without_model(p) for p in players}
    count = Counter(normalize(n) for n in short.values())
    return {p.playerid: short[p.playerid] if count[normalize(short[p.playerid])] == 1 else room_name(p.name) for p in players}


def in_room(name: str) -> str:
    """'im Wohnzimmer', 'in der Küche', 'auf Handy'"""
    name = room_name(name)
    first = name.split()[0]
    if _IN_THE.search(first):
        return f"im {name}"
    if _IN_DER.search(first):
        return f"in der {name}"
    return f"auf {name}"
