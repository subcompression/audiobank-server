"""Spoken commands for the music that is already there: stop, go on, skip, louder, softer.

Fixed rules, no language model. A sentence counts only when nothing is left over: "Spiel weiter" is a command,
"Spiel Weiter von Slint" and "Spiel Stop Making Sense" are wishes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

from app.services import voice
from app.services.wishes import places

Action = Literal["pause", "resume", "next", "previous", "change", "volume"]

SOFTER, LOUDER = 10, 5  # percentage points; louder in small steps, nobody should be startled
MAX_LOUDER = 10
NEVER_SILENT = 3  # "leiser" stops here, silence is "Stopp"


@dataclass(slots=True)
class Control:
    action: Action
    room: str = ""  # as spoken; empty: where the music plays
    volume: int | None = None  # "auf 20 Prozent"
    change: int = 0  # -10: softer
    exact: bool = False  # "um 10 Prozent": exactly that much

    def step(self, now: int) -> int:
        """A quiet room needs smaller steps: 15 -> 10, but 60 -> 50."""
        if self.exact:
            return self.change
        by = min(abs(self.change), max(2, round(now * abs(self.change) / 30)))
        return by if self.change > 0 else -by


_FILLER = re.compile(r"\b(?:bitte|mal|jetzt|doch|einfach|sofort|endlich|blöde|doofe|nervige|laute|ganze|kannst du|könntest du|okay|ok|hey|jarvis|überall|(?:in )?allen? räumen?)\b")
_SONG = r"(?:lied|titel|song|stück|track)"
_IT = r"(?:(?:(?:die|den|das|der) )?(?:musik|wiedergabe|ton|radio|playlist|podcast|hörbuch|lied|song|album)|es|das|alles)"
_MAKE = r"(?:mache?|schalte?|drehe?|stelle?|setze?)"
_HOW = r"(?:(?:(?:noch )?(?P<little>etwas|ein bisschen|bisschen|ein wenig|ein klein wenig)|(?P<much>viel|deutlich|sehr viel)|noch|wieder) )?"


def _rules(*patterns: str) -> list[re.Pattern]:
    # a speech recognition glues words together ("Musikstoppen"): every space may be missing
    return [re.compile(p.replace(" ", " ?")) for p in patterns]


_STOP = r"(?:stopp?|stoppen?|stoppe|anhalten|pausieren|pause|ausschalten|ausmachen|abschalten|beenden|aus)"
_ACTIONS: list[tuple[Action, list[re.Pattern]]] = [
    ("pause", _rules(
        rf"(?:{_IT} )?(?:stopp?|stoppen|anhalten|pausieren|pause|ausschalten|ausmachen|abschalten|beenden)",
        rf"{_IT} (?:aus|ab)",
        rf"(?:stopp?e?|stoppen|pausiere?|beende?|unterbrich) {_IT}",
        rf"{_MAKE} {_IT} {_STOP}", rf"{_MAKE} {_IT} ab", r"mache? (?:eine )?(?:kurze )?pause", r"mache? stopp?",
        rf"halte? (?:{_IT} )?an", rf"stopp {_IT} {_STOP}", rf"höre? auf(?: (?:mit )?{_IT}| zu spielen| musik zu spielen)?",
        r"(?:gib )?ruhe", r"sei (?:still|leise|ruhig)", r"stille", r"(?:genug|schluss)(?: (?:mit (?:der )?)?musik)?",
        r"(?:spiele? )?(?:nichts|keine musik|nicht) (?:mehr|weiter)", r"keine musik",
        r"ich (?:möchte|will) (?:nichts|keine musik)(?: mehr)? hören")),
    ("resume", _rules(
        r"weiter", r"weiter ?(?:spielen|machen|hören)", rf"spiele? (?:{_IT} )?weiter", rf"mache? (?:{_IT} )?weiter", rf"{_IT} weiter",
        rf"(?:{_MAKE} )?{_IT} (?:wieder )?(?:an|ein)", rf"setze? {_IT} fort", rf"(?:{_IT} )?fortsetzen",
        r"spiele? wieder", rf"spiele? (?:{_IT} )?(?:wieder )?ab", r"(?:mach|spiel) (?:da|dort) weiter(?: wo [\w ]{1,40})?",
        # "Spiel das ab, was in der Küche läuft"
        r"spiele? (?:(?:das|die musik) )?(?:ab )?(?:was|die) (?:da |dort |gerade |eben |zuletzt |vorhin )*"
        r"(?:läuft|lief|spielt|gespielt hat|gelaufen ist|an ?(?:war|ist)|war|pausiert ist|angehalten (?:ist|wurde))(?: (?:ab|weiter))?",
        rf"{_IT} wieder (?:anmachen|anschalten|einschalten)")),
    ("next", _rules(
        rf"(?:(?:spiele?|mache?) )?(?:(?:das|den|die|zum|ein) )?nächste[rsnm]? {_SONG}(?: (?:an|spielen))?", r"nächste[rs]",
        rf"überspringe?n?(?: (?:(?:das|dieses|den|diesen) )?{_SONG})?", rf"(?:(?:das|dieses|den|diesen) )?{_SONG} überspringen",
        rf"(?:ein(?:en)? )?{_SONG} (?:weiter|vor)", r"ein(?:en|s)? weiter")),
    ("previous", _rules(
        rf"(?:(?:spiele?|mache?) )?(?:(?:das|den|die|zum|noch ?mal das) )?(?:vorherige|vorige|letzte)[rsnm]? {_SONG}(?: (?:an|spielen|noch ?mal))?",
        rf"(?:ein(?:en)? )?{_SONG} zurück", r"(?:ein(?:en|s)? )?zurück")),
]
_LEVEL = rf"(?:{_MAKE} )?(?:(?:{_IT}|(?:die )?lautstärke) )?"
_LOUDER = _rules(rf"{_LEVEL}{_HOW}lauter(?: (?:machen|drehen|stellen|spielen))?", rf"spiele? {_HOW}lauter",
                 rf"(?:{_IT} (?:ist )?)?{_HOW}zu leise", r"nicht so leise", rf"(?:{_MAKE} )?(?:die )?lautstärke {_HOW}(?:hoch|höher|rauf)")
_SOFTER = _rules(rf"{_LEVEL}{_HOW}leiser(?: (?:machen|drehen|stellen|spielen))?", rf"spiele? {_HOW}leiser",
                 rf"(?:{_IT} (?:ist )?)?{_HOW}zu laut", r"nicht so laut", rf"(?:{_MAKE} )?(?:die )?lautstärke {_HOW}(?:runter|niedriger|herunter)")
_BY = re.compile(rf"\bum {voice._NUMBER}\s*(?:%|prozent(?:punkte)?\b)?")
_TO = _rules(rf"(?:{_MAKE} )?(?:{_IT}|(?:die )?lautstärke)?(?: (?:leiser|lauter))?", rf"{_MAKE} die")
# begins like a command but says more than the rules know: better ask again than play music
_NEARLY = re.compile(r"^(?:mach|dreh|stell|schalt)e?\b.*\b(?:leiser|lauter|aus|ab)$|^(?:stopp?|pause|halte?|höre? auf)\b", re.IGNORECASE)


def _plain(text: str) -> str:
    text = re.sub(r"[.,;:!?„“”\"'…–-]+", " ", text.lower())
    return " ".join(_FILLER.sub(" ", text).split())


def _command(text: str) -> Control | None:
    """`text` without a room"""
    text = _plain(text)
    step = None
    if m := _BY.search(text):
        word = m["n"]
        step = int(word) if word.isdigit() else voice.NUMBERS[word]
        text = " ".join(f"{text[:m.start()]} {text[m.end():]}".split())
    for action, rules in _ACTIONS:
        if step is None and any(r.fullmatch(text) for r in rules):
            return Control(action)
    for rules, usual, sign in ((_SOFTER, SOFTER, -1), (_LOUDER, LOUDER, 1)):
        if m := next((m for r in rules if (m := r.fullmatch(text))), None):
            how = m.groupdict()  # not every rule has room for it
            by = step if step is not None else usual // 2 if how.get("little") else usual * 2 if how.get("much") else usual
            return Control("change", change=sign * (min(by, MAX_LOUDER) if sign > 0 else by), exact=step is not None)
    if step is None:
        rest, volume = voice.split_volume(text)
        if volume is not None and any(r.fullmatch(rest) for r in _TO):
            return Control("volume", volume=volume)
    return None


def read(text: str, is_room: Callable[[str], bool]) -> Control | None:
    """The command in a sentence, None when it is something else (a wish)."""
    text = voice.plain_verb(text)
    for room, rest in _with_room(text):
        if is_room(room) and (found := _command(rest)):
            found.room = room
            return found
    return _command(text)


def _with_room(text: str) -> Iterable[tuple[str, str]]:
    yield from places(text)
    words = text.split()
    if len(words) > 1:  # "Küche leiser", "Musik aus Küche"
        yield words[0].strip(".,!?"), " ".join(words[1:])
        yield words[-1].strip(".,!?"), " ".join(words[:-1])
        if words[0].lower().rstrip("e") in ("mach", "dreh", "stell") and len(words) > 3:  # "Mach die Küche leiser"
            yield words[2].strip(".,!?"), " ".join([words[0], *words[3:]])


def nearly(text: str) -> bool:
    """Sounds like a command the rules do not know."""
    return bool(_NEARLY.search(_plain(voice.plain_verb(text))))
