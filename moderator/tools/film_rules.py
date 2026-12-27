"""Copyright-safety rules for `film_to_shorts` (the only place to edit them).

Why: an Archive.org user upload of leaked GTA 6 footage was picked as a "film" and its clips were
uploaded, which got the channel blocked. Archive.org's open collections accept anything, and films
from >= 2000 there are almost always pirated studio releases with fake Creative Commons labels.

Rules applied by the Film Fetcher (search, download, resume) and again by the queue uploader:
- Auto-search only the curated `feature_films` collection, never user-upload collections.
- Only release years inside the public-domain window (default 1920-1963).
- Reject video games, trailers, leaks, gameplay, studio/franchise brands and piracy rip tags
  in the title, identifier, subjects, description, creator, tags or uploader.
- Reject anything shorter than a real film (checked from metadata and after download).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

ALLOWED_ARCHIVE_COLLECTIONS = ("feature_films",)
PD_MIN_YEAR = 1920
PD_MAX_YEAR = 1963  # US films up to 1963 entered the public domain if their copyright was not renewed

BLOCKED_TERMS: tuple[str, ...] = (
    # video games, game footage & leaks
    "gta", "gta 5", "gta 6", "gta v", "gta vi", "gtav", "gtavi", "grand theft auto", "rockstar games",
    "vice city", "red dead", "video game", "videogame", "gameplay", "walkthrough", "playthrough",
    "let's play", "lets play", "speedrun", "game trailer", "gaming", "gamer", "playstation", "ps4",
    "ps5", "xbox", "nintendo", "switch 2", "steam deck", "fortnite", "minecraft", "roblox",
    "call of duty", "warzone", "battlefield", "fifa", "ea sports", "cyberpunk", "elden ring",
    "unreal engine", "leak", "leaked", "leaks", "trailer", "teaser", "sneak peek", "first look",
    # derivative / non-film uploads
    "reaction", "fan made", "fanmade", "fan film", "amv", "compilation", "recap", "edit",
    # studios, streamers & franchises (copyrighted catalogues, Content ID heavy)
    "marvel", "disney", "pixar", "dreamworks", "netflix", "hbo", "warner bros", "universal pictures",
    "paramount", "sony pictures", "columbia pictures", "20th century", "lionsgate", "amazon prime",
    "prime video", "apple tv", "star wars", "harry potter", "james bond", "007", "batman",
    "spider-man", "spiderman", "superman", "avengers", "toho", "godzilla", "bollywood", "tollywood",
    # piracy release tags
    "dvdrip", "dvd rip", "webrip", "web-dl", "web dl", "bdrip", "brrip", "bluray", "blu-ray",
    "hdrip", "hdcam", "camrip", "hdts", "x264", "x265", "h264", "hevc", "yify", "yts", "rarbg",
    "1080p", "2160p", "4k uhd", "z-flix", "colorization", "colorized",
)

_SEP = r"[\s_.\-]*"


def _term_pattern(term: str) -> str:
    # Treat spaces, dots, dashes and underscores as interchangeable (Archive identifiers use them).
    parts = [re.escape(p) for p in re.split(r"[\s_.\-]+", term.strip()) if p]
    return r"(?<![a-z0-9])" + _SEP.join(parts) + r"(?![a-z0-9])"


_BLOCK_RE = re.compile("|".join(_term_pattern(t) for t in BLOCKED_TERMS), re.IGNORECASE)


def _flatten(values: Iterable[object]) -> Iterable[str]:
    for v in values:
        if v is None:
            continue
        if isinstance(v, (list, tuple, set)):
            yield from _flatten(v)
        elif isinstance(v, dict):
            yield from _flatten(v.values())
        else:
            yield str(v)


def blocked_reason(*values: object) -> str | None:
    """Return the first blocked term found in any of the given texts/lists, else None."""
    for text in _flatten(values):
        m = _BLOCK_RE.search(text)
        if m:
            return f"blocked term {m.group(0)!r} in {text[:120]!r}"
    return None


def year_allowed(year: int | None, min_year: int = PD_MIN_YEAR, max_year: int = PD_MAX_YEAR) -> bool:
    return year is not None and min_year <= year <= max_year


def clamp_year_window(min_year: int | None, max_year: int | None) -> tuple[int, int]:
    """Keep the requested window inside the public-domain window; fall back to it when invalid."""
    lo = max(PD_MIN_YEAR, int(min_year)) if min_year else PD_MIN_YEAR
    hi = min(PD_MAX_YEAR, int(max_year)) if max_year else PD_MAX_YEAR
    if lo > hi:
        return PD_MIN_YEAR, PD_MAX_YEAR
    return lo, hi
