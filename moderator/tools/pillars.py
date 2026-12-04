"""Which viral pillar (content theme) the next video belongs to. Shared by the viral scout and the trend researcher so both
look at the same pillar in the same run."""

from __future__ import annotations


def active_pillar(params: dict, topic: str | None, videos_made: int) -> dict | None:
    """The requested pillar (`-p pillar=...`), else the next one in rotation. None when a topic was given or no pillars exist.

    `videos_made` must be an uncapped counter (history.count()) so the rotation never freezes."""
    pillars = params.get("viral_pillars") or []
    if topic or not isinstance(pillars, list) or not pillars:
        return None
    requested = str(params.get("pillar") or "").strip().lower()
    if requested:
        found = next((pl for pl in pillars if requested in (str(pl.get("id", "")).lower(), str(pl.get("name", "")).lower())), None)
        if found:
            return found
    return pillars[videos_made % len(pillars)]
