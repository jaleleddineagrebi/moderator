"""Read-only YouTube Data API v3 lookups (free key, 10,000 quota units/day; a search costs 100).
Used as evidence for niche and trend research. Nothing here uploads anything."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import httpx

API = "https://www.googleapis.com/youtube/v3"


def available() -> bool:
    return bool(os.environ.get("YOUTUBE_API_KEY"))


async def top_recent_shorts(query: str, language: str, days: int = 30, limit: int = 10) -> list[dict]:
    """Most viewed short videos for a query over the last `days`, with view counts."""
    key = os.environ["YOUTUBE_API_KEY"]
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # key in a header, not the URL, so it never shows up in error messages
    async with httpx.AsyncClient(timeout=30, headers={"x-goog-api-key": key}) as client:
        r = await client.get(f"{API}/search", params={
            "part": "snippet", "q": query, "type": "video", "videoDuration": "short",
            "order": "viewCount", "publishedAfter": after, "relevanceLanguage": language, "maxResults": limit,
        })
        r.raise_for_status()
        items = r.json().get("items", [])
        ids = [i["id"]["videoId"] for i in items]
        if not ids:
            return []
        r = await client.get(f"{API}/videos", params={"part": "statistics,snippet", "id": ",".join(ids)})
        r.raise_for_status()
        return [{
            "title": v["snippet"]["title"],
            "channel": v["snippet"]["channelTitle"],
            "published": v["snippet"]["publishedAt"][:10],
            "views": int(v["statistics"].get("viewCount", 0)),
            "url": f"https://www.youtube.com/shorts/{v['id']}",
        } for v in r.json().get("items", [])]


async def top_recent_long(query: str, language: str, days: int = 120, limit: int = 10) -> list[dict]:
    """Most viewed 4-20 minute videos for a query over the last `days`, with views per day (what long-form viewers watch)."""
    key = os.environ["YOUTUBE_API_KEY"]
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with httpx.AsyncClient(timeout=30, headers={"x-goog-api-key": key}) as client:
        r = await client.get(f"{API}/search", params={
            "part": "snippet", "q": query, "type": "video", "videoDuration": "medium",
            "order": "viewCount", "publishedAfter": after, "relevanceLanguage": language, "maxResults": limit,
        })
        r.raise_for_status()
        ids = [i["id"]["videoId"] for i in r.json().get("items", [])]
        if not ids:
            return []
        r = await client.get(f"{API}/videos", params={"part": "statistics,snippet", "id": ",".join(ids)})
        r.raise_for_status()
        now = datetime.now(timezone.utc)
        out = []
        for v in r.json().get("items", []):
            published = datetime.fromisoformat(v["snippet"]["publishedAt"].replace("Z", "+00:00"))
            views = int(v["statistics"].get("viewCount", 0))
            age = max(1.0, (now - published).total_seconds() / 86400)
            out.append({
                "title": v["snippet"]["title"], "channel": v["snippet"]["channelTitle"],
                "published": v["snippet"]["publishedAt"][:10], "views": views, "views_per_day": round(views / age, 1),
                "url": f"https://www.youtube.com/watch?v={v['id']}",
            })
        return sorted(out, key=lambda x: x["views_per_day"], reverse=True)


async def search_suggestions(query: str, language: str = "en", limit: int = 10) -> list[str]:
    """What people type into YouTube search after `query` (public autocomplete, no API key, no quota)."""
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get("https://suggestqueries.google.com/complete/search",
                             params={"client": "firefox", "ds": "yt", "hl": language, "q": query})
        r.raise_for_status()
        data = r.json()
    return [str(s) for s in (data[1] if len(data) > 1 else [])][:limit]


MAX_SHORT_SECONDS = 61  # a real Short; the search filter "short" also returns videos up to 4 minutes


def rank_viral(videos: list[dict], subscribers: dict[str, int], *, now: datetime | None = None, min_views: int = 10_000,
               exclude_channel: str | None = None, limit: int = 12) -> list[dict]:
    """Shorts that got far more views than their channel's size predicts (the ones worth learning from).

    videos: items of the videos.list API (snippet, statistics, contentDetails). subscribers: channel id -> count."""
    from .channel_stats import parse_duration

    now = now or datetime.now(timezone.utc)
    out = []
    for v in videos:
        seconds = parse_duration(v.get("contentDetails", {}).get("duration", ""))
        sn, st = v["snippet"], v.get("statistics", {})
        views = int(st.get("viewCount", 0))
        if not 5 <= seconds <= MAX_SHORT_SECONDS or views < min_views or sn["channelId"] == exclude_channel:
            continue
        published = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
        age = max(1.0, (now - published).total_seconds() / 86400)
        subs = subscribers.get(sn["channelId"], 0)
        out.append({
            "id": v["id"], "title": sn["title"], "channel": sn["channelTitle"], "channel_id": sn["channelId"],
            "subscribers": subs, "views": views, "views_per_day": round(views / age, 1),
            "outlier": round(views / max(subs, 1000), 2), "seconds": seconds, "published": sn["publishedAt"][:10],
            "description": (sn.get("description") or "")[:400], "tags": (sn.get("tags") or [])[:8],
            "url": f"https://www.youtube.com/shorts/{v['id']}",
        })
    # a small channel that blew up beats a huge channel with normal numbers; views break ties
    out.sort(key=lambda x: (x["outlier"], x["views"]), reverse=True)
    return out[:limit]


async def viral_shorts(query: str, language: str, days: int = 21, limit: int = 12, min_views: int = 10_000) -> list[dict]:
    """Recent Shorts of OTHER channels that outperformed their channel size. Public data; about 102 quota units."""
    key = os.environ["YOUTUBE_API_KEY"]
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with httpx.AsyncClient(timeout=30, headers={"x-goog-api-key": key}) as client:
        r = await client.get(f"{API}/search", params={
            "part": "snippet", "q": query, "type": "video", "videoDuration": "short", "order": "viewCount",
            "publishedAfter": after, "relevanceLanguage": language, "maxResults": 50,
        })
        r.raise_for_status()
        ids = [i["id"]["videoId"] for i in r.json().get("items", [])]
        if not ids:
            return []
        r = await client.get(f"{API}/videos", params={"part": "snippet,statistics,contentDetails", "id": ",".join(ids)})
        r.raise_for_status()
        videos = r.json().get("items", [])
        channel_ids = sorted({v["snippet"]["channelId"] for v in videos})
        subscribers: dict[str, int] = {}
        for k in range(0, len(channel_ids), 50):
            r = await client.get(f"{API}/channels", params={"part": "statistics", "id": ",".join(channel_ids[k:k + 50])})
            r.raise_for_status()
            for c in r.json().get("items", []):
                st = c.get("statistics", {})
                subscribers[c["id"]] = 0 if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0))
    own = os.environ.get("YOUTUBE_CHANNEL_ID") or "UCzjz2ArvjE4RgR_2k2o53mg"
    return rank_viral(videos, subscribers, min_views=min_views, exclude_channel=own, limit=limit)
