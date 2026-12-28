"""Free wishes: "Leg mal was Jazziges aus den Sechzigern auf".

A small language model on your own computer (Ollama) takes the sentence apart: artist, album, genres, mood.
It never decides what is played. Everything it names is checked against the sentence and the library, and
what it made up is dropped; decades, rooms and volumes are read by plain code. Without OLLAMA_URL all of this is off.

The library knows no moods. A mood is worked out from the artists' genre tags (MOODS below): good enough for
"ruhig" or "tanzbar", but it judges the artist, not the single title.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import httpx

from app.providers.matching import normalize, spoken_similarity

log = logging.getLogger(__name__)

NEWEST = "neuestes"
WISH_ARTISTS = 12  # how many artists a genre or mood is drawn from
GENRE_SHARE = 0.2  # so much of an artist's tags has to be of the genre
MOOD_SCORE = 0.4
MOOD_SCORE_WITH_GENRE = 0.25
RELOADED_S = 1.0  # the model was loaded again: it has forgotten the instructions


@dataclass(slots=True)
class Wish:
    """What was understood, checked."""

    artist: str | None = None
    similar: bool = False
    album: str | None = None  # a title or NEWEST
    genres: dict[str, set[str]] = field(default_factory=dict)  # as said -> tags in the library
    unknown_genres: list[str] = field(default_factory=list)
    mood: str | None = None
    decade: int | None = None

    @property
    def empty(self) -> bool:
        return not (self.artist or self.album or self.genres or self.unknown_genres or self.mood or self.decade)


# ---------------------------------------------------------------- moods


@dataclass(frozen=True, slots=True)
class Mood:
    music: str  # "ruhige" Musik
    said: str  # regular expression: words that mean it
    occasion: str  # weaker: words for an occasion it suits
    tags: dict[str, float]  # how well a tag fits; a tag not listed here counts as "does not fit"


def _tags(**by_value: str) -> dict[str, float]:
    """full/good/some/against = comma separated tags"""
    value = {"full": 1.0, "good": 0.75, "some": 0.45, "against": -1.0}
    return {t.strip(): value[k] for k, tags in by_value.items() for t in tags.split(",")}


_LOUD = ("metal, heavy metal, nu metal, alternative metal, black metal, death metal, doom metal, punk, punk rock, hardcore, "
         "hardcore punk, post-hardcore, noise rock, hard rock, grunge, techno, house, industrial, edm, drum and bass, rap rock")

MOODS: dict[str, Mood] = {
    "ruhig": Mood("ruhige", r"ruhig|leis|sanft|still|beruhig|unaufdringlich|dezent", r"schlaf|lesen|arbeit|konzentr|lernen", _tags(
        full="ambient, slowcore, sadcore, chamber folk, modern classical, contemporary classical, classical, neoclassical, "
             "minimalism, new age, ambient pop, ambient americana, acoustic, chillout",
        good="cool jazz, vocal jazz, folk, contemporary folk, indie folk, downtempo, dream pop, lounge, bossa nova, drone, "
             "easy listening, singer-songwriter",
        some="jazz, modal jazz, folktronica, trip hop, soft rock, folk pop, chamber pop, alternative folk, instrumental, americana",
        against=_LOUD)),
    "entspannt": Mood("entspannte", r"entspann|gemütlich|relax|chill|gelassen|locker", r"koch|abend|essen|frühstück|sofa|wein|baden|sonntag", _tags(
        full="downtempo, chillout, lounge, bossa nova, easy listening, smooth soul, smooth jazz",
        good="trip hop, cool jazz, vocal jazz, soul, neo soul, nu jazz, soul jazz, ambient, ambient pop, reggae, soft rock, "
             "acoustic, dream pop, indie folk, jazz pop",
        some="jazz, folk, contemporary folk, singer-songwriter, chamber folk, slowcore, folktronica, dub, r&b, americana, "
             "modal jazz, folk pop, indie pop, blue-eyed soul, alternative r&b, classical",
        against=_LOUD)),
    "fröhlich": Mood("fröhliche", r"fröhlich|froh|heiter|gute laune|gut gelaunt|lustig|sonnig|beschwingt", r"aufwach|aufsteh|sommer", _tags(
        full="funk, disco, ska, swing, afrobeat, samba, motown, northern soul, boogie",
        good="pop soul, soul, reggae, power pop, dance-pop, rock and roll, latin, jazz-funk, jangle pop, indie pop, bossa nova",
        some="pop, synth-pop, electropop, folk pop, britpop, pop rock, indietronica, alternative dance, dance",
        against="slowcore, sadcore, doom metal, black metal, death metal, metal, dark ambient, dark folk, gothic rock, drone, noise rock")),
    "melancholisch": Mood("melancholische", r"melanchol|traurig|wehmütig|nachdenklich|schwermütig", r"regen|regn|verregn|herbst|liebeskummer", _tags(
        full="slowcore, sadcore, dark folk",
        good="chamber folk, singer-songwriter, indie folk, dream pop, trip hop, modern classical, post-rock",
        some="folk, contemporary folk, alternative country, chamber pop, shoegaze, ambient, ambient pop, emo, cool jazz, americana, "
             "alternative folk, art rock, post-punk, gothic rock",
        against="disco, funk, dance, dance-pop, house, ska, edm, punk, punk rock, heavy metal, party")),
    "energisch": Mood("energische", r"energ|laut|wild|kräftig|schnell|mitreißend|rockig|power", r"sport|putz|lauf|joggen|training", _tags(
        full="punk, punk rock, hard rock, garage rock, metal, heavy metal, rap rock, dance-punk, hardcore punk, drum and bass",
        good="alternative metal, nu metal, post-hardcore, noise rock, grunge, rock and roll, techno, power pop, post-punk revival",
        some="alternative rock, indie rock, rock, post-punk, blues rock, funk rock, electronic, breakbeat, britpop",
        against="ambient, slowcore, sadcore, folk, contemporary folk, chamber folk, classical, modern classical, easy listening, "
                "drone, new age, cool jazz, vocal jazz")),
    "tanzbar": Mood("tanzbare", r"tanz|disco|groov", r"party|feier", _tags(
        full="dance, disco, house, deep house, tech house, dance-pop, alternative dance, dance-punk, edm, electro, nu disco, club, afrobeat",
        good="funk, techno, electropop, dance-rock, breakbeat, uk garage, trance, boogie, jazz-funk, progressive house",
        some="synth-pop, electronic, electronica, latin, indietronica, pop soul, new wave, contemporary r&b, soul, reggae",
        against="ambient, slowcore, sadcore, folk, contemporary folk, chamber folk, classical, modern classical, drone, post-rock")),
    "düster": Mood("düstere", r"düster|dunkel|finster|unheimlich", r"halloween", _tags(
        full="dark ambient, dark folk, gothic rock, darkwave, dark wave, doom metal, black metal, industrial, post-metal, sludge metal",
        good="post-punk, trip hop, drone, industrial rock, industrial metal, coldwave, witch house, dark jazz",
        some="ambient, noise rock, experimental rock, post-rock, shoegaze, slowcore, experimental",
        against="disco, funk, soul, pop soul, reggae, dance-pop, ska, indie pop, bossa nova, power pop, easy listening")),
}

_NOT = re.compile(r"\b(?:nicht|kein(?:e[nrms]?)?|ohne)\s+(?:(?:so|zu|allzu|ganz|sehr)\s+)*\w+", re.IGNORECASE)


def spoken_mood(text: str) -> str | None:
    """The mood that is named in the sentence; an adjective counts before an occasion."""
    text = _NOT.sub(" ", text.lower())  # "nicht so ruhig"
    for words in ("said", "occasion"):
        hits = [(m.start(), name) for name, mood in MOODS.items() if (m := re.search(rf"\b(?:{getattr(mood, words)})", text))]
        if hits:
            return min(hits)[1]
    return None


def mood_score(mood: str, tags: dict[str, int]) -> float:
    """-1 to 1: how well an artist's tags fit. One more vote against, so that a single tag does not decide."""
    fit = MOODS[mood].tags
    return sum(w * fit.get(t, 0.0) for t, w in tags.items()) / (sum(tags.values()) + 1)


# ---------------------------------------------------------------- decades and genres


_DECADES = {"zwanzig": 1920, "dreißig": 1930, "vierzig": 1940, "fünfzig": 1950, "sechzig": 1960, "siebzig": 1970,
            "achtzig": 1980, "neunzig": 1990, "zweitausend": 2000, "nuller": 2000}
_DECADE_WORD = re.compile(rf"\b(?:neunzehnhundert)?({'|'.join(_DECADES)})er?n?\b(?!\s*(?:%|prozent))", re.IGNORECASE)
_DECADE_NUMBER = re.compile(r"\b((?:19|20)?\d0)\s?(?:er|ern|iger|igern)\b", re.IGNORECASE)


def spoken_decade(text: str) -> int | None:
    """'aus den Sechzigern', '80er', '2010er' -> 1960, 1980, 2010"""
    if m := _DECADE_NUMBER.search(text):
        n = int(m[1])
        return n if n >= 1900 else (1900 + n if n >= 20 else 2000 + n)
    for m in _DECADE_WORD.finditer(text):
        if m[0].lower().endswith(("er", "ern", "r")):
            return _DECADES[m[1].lower()]
    return None


def decade_name(decade: int) -> str:
    names = {v: k for k, v in _DECADES.items() if k not in ("zweitausend", "nuller")}
    if decade in names and decade >= 1930:  # "Zwanziger" could be either century
        return f"aus den {names[decade].capitalize()}ern"
    return f"aus den {decade}ern"


_GENRE_ALIASES = {  # German word (its beginning) -> tag
    "klassi": "classical", "elektro": "electronic", "electro": "electronic", "hiphop": "hip hop", "hip hop": "hip hop",
    "rap": "hip hop", "liedermacher": "singer-songwriter", "singer": "singer-songwriter",
    "rhythm and blues": "r&b", "rnb": "r&b", "r and b": "r&b", "filmmusik": "soundtrack", "weltmusik": "world",
    "jazz": "jazz", "rock": "rock", "pop": "pop", "folk": "folk", "funk": "funk", "soul": "soul", "blues": "blues",
    "punk": "punk", "metal": "metal", "country": "country", "reggae": "reggae", "ambient": "ambient",
}


_GENRE_NAMES = {"classical": "Klassik", "electronic": "elektronische Musik"}  # to be spoken


def plain_tag(tag: str) -> str:
    return " ".join(tag.lower().replace("-", " ").replace("/", " ").split())


def genre_tags(name: str, known: Iterable[str]) -> set[str]:
    """The library's tags meant by a genre name, with its kinds: 'Jazz' -> jazz, cool jazz, jazz fusion …"""
    plain = {t: plain_tag(t) for t in known}

    def find(want: str) -> set[str]:
        exact = {t for t, p in plain.items() if p == want}
        return exact | {t for t, p in plain.items() if f" {want} " in f" {p} "} if want else set()

    said = re.sub(r"\s*(?:musik|musique)$", "", plain_tag(name)).strip()
    if tags := find(said):
        return tags
    # "deutscher Hip-Hop", "Jazziges": the genre is one of the words, the last ones first
    words = said.split()
    for part in [said, *(" ".join(words[i:]) for i in range(1, len(words))), *reversed(words)]:
        for start, tag in _GENRE_ALIASES.items():
            if part.startswith(start) and (tags := find(plain_tag(tag))):
                return tags
        if len(part) >= 3 and (tags := find(part)):
            return tags
    return set()


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_][\w&'’-]*", text.lower())


def _genre_name(name: str) -> str:
    """'elektronisch' -> 'elektronische Musik'"""
    first = plain_tag(name)
    return next((_GENRE_NAMES[t] for a, t in _GENRE_ALIASES.items() if t in _GENRE_NAMES and first.startswith(a)), name.strip())


def genre_is_said(name: str, tags: set[str], text: str, known: Iterable[str]) -> bool:
    """Did the sentence name this genre, or did the model add it ("OK Computer" -> "Alternative Rock")?"""
    said = _words(text)
    for word in plain_tag(name).split():
        if len(word) >= 3 and word != "musik" and any(w[:4] == word[:4] for w in said if len(w) >= 3):
            return True
    return any(genre_tags(w, known) & tags for w in said if len(w) >= 3)


def name_is_said(name: str, text: str) -> bool:
    """Is the name in the sentence, give or take the model's spelling of it?"""
    want = normalize(name).split()
    said = normalize(text).split()
    if not want:
        return False
    for size in {len(want), len(want) + 1, max(1, len(want) - 1)}:
        for i in range(len(said) - size + 1):
            if spoken_similarity(" ".join(said[i:i + size]), " ".join(want)) >= 0.85:
                return True
    return False


# ---------------------------------------------------------------- the sentence, by plain code


_FILL = r"(?:(?:mir|uns|bitte|mal|doch|jetzt|gerne?|einfach|wieder)\s+)*"
_FRAMES = [re.compile(p, re.IGNORECASE) for p in (
    rf"^(?:mach|mache|dreh|drehe|schalte?)\s+{_FILL}(?P<x>.+?)(?:\s+(?:an|auf|ein))?$",
    rf"^(?:leg|lege)\s+{_FILL}(?P<x>.+?)(?:\s+auf)?$",
    rf"^ich\s+(?:möchte|will|würde|hätte|mag)\s+{_FILL}(?P<x>.+?)(?:\s+(?:hören|haben))?$",
    rf"^(?:kannst|könntest|würdest)\s+du\s+{_FILL}(?P<x>.+?)(?:\s+(?:spielen|auflegen|anmachen|abspielen))?$",
    rf"^wie\s+(?:wäre?\s+es|wär['’]?s|ist\s+es)\s+(?:mit\s+)?{_FILL}(?P<x>.+)$",
    rf"^(?:spiel|spiele|starte|gib)\s+{_FILL}(?P<x>.+?)(?:\s+ab)?$",
)]
_OF_ARTIST = re.compile(r"^(?:et)?(?:was|musik|songs?|lieder|titel|stücke)\s+von\s+(.+)$", re.IGNORECASE)
_NEWEST_OF = re.compile(
    r"^(?:(?:das|die|vom|dem)\s+)?(?:(?:neue|neueste|neuste|letzte|aktuelle)[ns]?\s+(?:album|platte|werk)|(?:et)?was\s+neues|neueste|neuste)"
    r"\s+von\s+(.+)$", re.IGNORECASE)
_NEW = re.compile(r"\b(?:neue[ns]?|neueste[ns]?|neuste[ns]?|letzte[ns]?|aktuelle[ns]?)\b", re.IGNORECASE)
_ALBUM_BY = re.compile(r"^(?:(?:das|die)\s+)?(?:(?:album|platte)\s+)?(.+)\s+von\s+(.+)$", re.IGNORECASE)
_PLACE = re.compile(r"[\s,]*\b(?:im|in der|in die|ins|in dem|für die|für das|fürs|für den|auf dem)\s+([\w-]+)", re.IGNORECASE)


def bare_wish(text: str) -> str:
    """'Leg mal bitte Kind of Blue auf' -> 'Kind of Blue'"""
    text = " ".join(text.strip().strip(".!?„“\"").split())
    text = re.sub(r"(?:^bitte\s+|[\s,]+bitte$)", "", text, flags=re.IGNORECASE)
    for frame in _FRAMES:
        if m := frame.match(text):
            text = m["x"]
            break
    return re.sub(r"(?:^bitte\s+|[\s,]+(?:bitte|und)$|^[\s,]+|[\s,]+$)", "", text, flags=re.IGNORECASE)


def places(text: str) -> Iterable[tuple[str, str]]:
    """Every (possible room, the sentence without it): 'im Bad bitte Björk' -> ('Bad', 'bitte Björk')"""
    if m := re.search(r"\s*,\s*([\w-]+)(?:\s+bitte)?[.!?]*$", text, re.IGNORECASE):  # "…, Küche bitte"
        yield m[1], text[:m.start()]
    for m in reversed(list(_PLACE.finditer(text))):
        yield m[1], " ".join(f"{text[:m.start()]} {text[m.end():]}".split())


_LIKE = [re.compile(p, re.IGNORECASE) for p in (
    r"\bin (?:die |der )?(?:richtung|art)(?: von)?\s+(?P<x>.+)$", r"\b(?:nach|wie) (?P<x>.+?) (?:klingen|klingt|klingend)\b",
    r"^(?:hast du |gibt es |kennst du )?(?:so )?(?:et)?(?:was|musik|ähnliches)\s+(?:ähnliches\s+)?wie\s+(?P<x>.+)$")]


def like_whom(text: str) -> str | None:
    """'so was in Richtung Portishead' -> 'Portishead'"""
    for pattern in _LIKE:
        if m := pattern.search(text):
            return re.sub(r"(?:\s+(?:und|bitte))+$", "", name_before_more(m["x"]), flags=re.IGNORECASE)
    return None


def has_more(name: str) -> bool:
    """'Slint, aber ruhiger': more than a name"""
    return bool(re.search(r",|\baber\b|\bnur\b|\bnicht\b", name, re.IGNORECASE))


def name_before_more(name: str) -> str:
    """'Slint, aber ruhiger' -> 'Slint'"""
    return re.split(r"\s*,|\s+(?:aber|nur|nicht)\b", name, maxsplit=1, flags=re.IGNORECASE)[0].strip()


def newest_of(text: str) -> str | None:
    """'das neue Album von Nick Drake' -> 'Nick Drake'"""
    return m[1] if (m := _NEWEST_OF.match(text)) else None


def album_by(text: str) -> tuple[str, str] | None:
    """'Kind of Blue von Miles Davis' -> ('Kind of Blue', 'Miles Davis')"""
    return (m[1], m[2]) if (m := _ALBUM_BY.match(text)) else None


def music_of(text: str) -> str:
    """'was von Radiohead' -> 'Radiohead'"""
    return m[1] if (m := _OF_ARTIST.match(text)) else text


def names_genre_or_mood(text: str, known_tags: Iterable[str]) -> bool:
    """'Soul', 'was Ruhiges': no artist or album is meant, even if one is called that."""
    plain = {plain_tag(t) for t in known_tags}
    return bool(plain_tag(text) in plain or spoken_mood(text) or spoken_decade(text)
                or any(plain_tag(w) in plain or any(w.startswith(a) for a in _GENRE_ALIASES if len(a) >= 4) for w in _words(text)))


# ---------------------------------------------------------------- the model


class WishReaderError(Exception):
    pass


NO_MOOD = "keine"  # asked for every time: left optional, the model forgets it
_SCHEMA = {
    "type": "object",
    "properties": {  # in the order the model writes them, as in the examples
        "art": {"type": "string", "enum": ["aehnlich", "kuenstler", "album", "genre", "stimmung"]},
        "stimmung": {"type": "string", "enum": [*MOODS, NO_MOOD]},
        "kuenstler": {"type": "string"}, "album": {"type": "string"},
        "genres": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
    },
    "required": ["art", "stimmung"],
}
_INSTRUCTIONS = f"""Du wandelst deutsche Musikwünsche in JSON um. Trage nur ein, was gesagt wurde; andere Felder ohne Angabe lässt du weg.
art: "aehnlich" = Musik, die einem genannten Künstler ähnelt (wie X, so was wie X); "kuenstler" = Musik von einem Künstler; "album" = ein bestimmtes oder das neue Album; "genre" = Musikrichtung genannt; "stimmung" = nur eine Stimmung oder ein Anlass genannt.
genres: Musikrichtungen als Hauptwort, z. B. "Jazz".
stimmung: das Wort, das am besten passt, auch zu einem Anlass: {", ".join(MOODS)}; sonst "{NO_MOOD}".
album: Titel, oder "{NEWEST}" beim neuen Album."""
_EXAMPLES: list[tuple[str, dict]] = [
    ("Spiel Abba", {"art": "kuenstler", "stimmung": NO_MOOD, "kuenstler": "Abba"}),
    ("Leg Abbey Road von den Beatles auf", {"art": "album", "stimmung": NO_MOOD, "kuenstler": "The Beatles", "album": "Abbey Road"}),
    ("Gibt es ein neues Album von Adele", {"art": "album", "stimmung": NO_MOOD, "kuenstler": "Adele", "album": NEWEST}),
    ("Mach was Rockiges aus den Siebzigern an", {"art": "genre", "stimmung": NO_MOOD, "genres": ["Rock"]}),
    ("Was für einen Abend allein", {"art": "stimmung", "stimmung": "melancholisch"}),
    ("Lauten Punk", {"art": "genre", "stimmung": "energisch", "genres": ["Punk"]}),
    ("Etwas in der Art von Coldplay, nur fröhlicher", {"art": "aehnlich", "stimmung": "fröhlich", "kuenstler": "Coldplay"}),
]
_MARK = "@@wunsch@@"


class WishReader:
    """Asks the model. The instructions are the same every time and come first: once read, Ollama keeps
    them, and only the few words of the wish are new (about 2 s instead of 9 s on a small computer)."""

    def __init__(self, url: str, model: str, timeout_s: float, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.model = model
        self.timeout_s = timeout_s
        self._http = httpx.AsyncClient(base_url=url, timeout=httpx.Timeout(120, connect=5), transport=transport)
        self._warming: asyncio.Task | None = None

    async def aclose(self) -> None:
        if self._warming:
            self._warming.cancel()
        await self._http.aclose()

    async def _post(self, path: str, body: dict) -> dict:
        try:
            res = await self._http.post(path, json={
                "model": self.model, "stream": False, "keep_alive": -1,
                "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 150}, **body})
            res.raise_for_status()
            data = res.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise WishReaderError(f"{exc!r}") from exc
        if not isinstance(data, dict):
            raise WishReaderError("unexpected answer")
        return data

    def _chat(self, text: str) -> dict:
        messages = [{"role": "system", "content": _INSTRUCTIONS}]
        for said, meant in _EXAMPLES:
            messages += [{"role": "user", "content": said},
                         {"role": "assistant", "content": json.dumps(meant, ensure_ascii=False)}]
        return {"messages": [*messages, {"role": "user", "content": text}], "think": False}

    async def warm(self) -> None:
        """Load the model and let it read the instructions, up to where the wish begins. Ollama can only go back
        to where an earlier prompt ended, so that has to happen without a wish behind them."""
        try:
            shown = await self._post("/api/chat", self._chat(_MARK) | {"_debug_render_only": True})
            prompt = (shown.get("_debug_info") or {}).get("rendered_template") or ""
            if _MARK in prompt:
                # Ollama remembers a few tokens before the end: put some there
                await self._post("/api/generate", {"prompt": prompt.split(_MARK)[0] + "a b c d", "raw": True,
                                                   "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 1}})
            else:  # an Ollama that doesn't show the prompt: the model is loaded, wishes take longer
                await self._post("/api/chat", self._chat("Spiel Musik"))
            log.info("wishes: %s is ready", self.model)
        except WishReaderError as exc:
            log.warning("wishes: the language model does not answer: %s", exc)

    def warm_soon(self) -> None:
        if self._warming is None or self._warming.done():
            self._warming = asyncio.create_task(self.warm(), name="wishes-warm")

    async def read(self, text: str) -> dict:
        try:
            data = await asyncio.wait_for(self._post("/api/chat", self._chat(text) | {"format": _SCHEMA}), self.timeout_s)
        except TimeoutError as exc:
            self.warm_soon()
            raise WishReaderError(f"no answer within {self.timeout_s:g} s") from exc
        if (data.get("load_duration") or 0) / 1e9 > RELOADED_S:
            self.warm_soon()
        try:
            out = json.loads(data["message"]["content"])
        except (KeyError, TypeError, ValueError) as exc:
            raise WishReaderError("the answer is not JSON") from exc
        if not isinstance(out, dict):
            raise WishReaderError("the answer is not an object")
        return out


def checked(raw: dict, text: str, known_tags: Iterable[str]) -> Wish:
    """The model's answer, without what the sentence does not say."""
    known = list(known_tags)
    wish = Wish(decade=spoken_decade(text))
    artist = raw.get("kuenstler")
    if isinstance(artist, str) and name_is_said(artist, text):
        wish.artist = artist.strip()
        wish.similar = raw.get("art") == "aehnlich"
    album = raw.get("album")
    if isinstance(album, str) and album.strip():
        if normalize(album) == NEWEST or (raw.get("art") == "album" and wish.artist and _NEW.search(text)):
            wish.album = NEWEST if wish.artist and re.search(r"\b(?:neu|letzt|aktuell)", text, re.IGNORECASE) else None
        elif name_is_said(album, text) and normalize(album) != normalize(wish.artist or ""):
            wish.album = album.strip()
    elif raw.get("art") == "album" and wish.artist and _NEW.search(text):
        wish.album = NEWEST
    genres = raw.get("genres")
    for name in genres if isinstance(genres, list) else []:
        if not isinstance(name, str) or not name.strip():
            continue
        tags = genre_tags(name, known)
        if not genre_is_said(name, tags, text, known) or (wish.artist and name_is_said(name, wish.artist)):
            continue
        if tags:
            wish.genres[_genre_name(name)] = tags
        elif spoken_mood(name) is None:
            wish.unknown_genres.append(name.strip())
    if wish.unknown_genres and not wish.genres:  # "klassische Klaviermusik": the other word helps
        for word in _words(text):
            if any(word.startswith(a) for a in _GENRE_ALIASES if len(a) >= 4) and (tags := genre_tags(word, known)):
                wish.genres[_genre_name(word)] = tags
    if raw.get("art") == "aehnlich" and not wish.artist:
        return Wish()  # like whom? Better ask than play just anything
    mood = raw.get("stimmung")
    wish.mood = spoken_mood(text) or (mood if isinstance(mood, str) and mood in MOODS else None)
    return wish


# ---------------------------------------------------------------- the choice


@dataclass(slots=True)
class Candidate:
    """An artist with music in the library."""

    id: int
    name: str
    tags: dict[str, int]
    albums: dict[int, int | None]  # Lyrion album id -> year of its first release


def choose(candidates: Iterable[Candidate], wish: Wish, by_file_genre: dict[int, set[int]], rng: random.Random,
           ) -> tuple[list[Candidate], set[int] | None]:
    """Artists for genre, mood and decade, the better they fit the more likely, and the albums that count
    (None: all). `by_file_genre`: artist id -> albums whose files carry the genre; it only counts for artists without tags."""
    tags = set().union(*wish.genres.values()) if wish.genres else set()
    scored: list[tuple[float, Candidate]] = []
    allowed: set[int] = set()
    limited = wish.decade is not None
    for c in candidates:
        albums = set(c.albums)
        score = 1.0
        if tags:
            if c.tags:
                score = sum(w for t, w in c.tags.items() if t in tags) / sum(c.tags.values())
                if score < GENRE_SHARE:
                    continue
            else:
                albums &= by_file_genre.get(c.id, set())
                limited = limited or bool(albums)
                score = GENRE_SHARE * 2
        if wish.mood:
            fit = mood_score(wish.mood, c.tags)
            if fit < (MOOD_SCORE_WITH_GENRE if tags else MOOD_SCORE):
                continue
            score *= fit
        if wish.decade is not None:
            albums = {a for a in albums if (y := c.albums[a]) is not None and wish.decade <= y < wish.decade + 10}
        if albums:
            scored.append((score, c))
            allowed |= albums
    # weighted draw without repeats
    scored.sort(key=lambda s: rng.random() ** (1 / s[0]), reverse=True)
    picked = [c for _, c in scored[:WISH_ARTISTS]]
    return picked, allowed if limited else None


def described(wish: Wish) -> str:
    """'ruhige Musik', 'Jazz aus den Sechzigern', 'Folk, eher ruhig'"""
    if wish.genres:
        out = " und ".join(wish.genres)
        if wish.mood:
            return f"{out}{f' {decade_name(wish.decade)}' if wish.decade else ''}, eher {wish.mood},"
    else:
        out = f"{MOODS[wish.mood].music} Musik" if wish.mood else "Musik"
    return f"{out} {decade_name(wish.decade)}" if wish.decade else out
