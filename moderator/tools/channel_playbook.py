"""Closed-loop weekly YouTube channel optimizer.

Reads the channel's real last-7-day performance via the YouTube Data API (using the existing
read-only OAuth scope in `YOUTUBE_TOKEN`), extracts winning vs underperforming patterns,
writes `history/channel_playbook.json` + `history/weekly_report.md`, and tunes `channel.yaml`.

The creative agents (`trend_researcher`, `scriptwriter`, `packaging`) automatically load
`history/channel_playbook.json` on every run so weekly insights continuously improve the pipeline.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

import yaml

from .. import ROOT
from . import youtube_upload

PLAYBOOK_PATH = ROOT / "history" / "channel_playbook.json"
REPORT_PATH = ROOT / "history" / "weekly_report.md"
CHANNEL_PATH = ROOT / "channel.yaml"

_PILLAR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "mind_hacks": ("brain", "mind", "psychology", "lie", "lying", "number", "test", "silence", "bias", "trick", "eyes"),
    "ai_future": ("ai", "phone", "chatgpt", "app", "setting", "track", "tech", "code", "character", "voice", "algorithm"),
    "body_science": ("body", "sleep", "heart", "wrist", "breath", "jerk", "awake", "survival", "health", "pain", "blink"),
    "money_power": ("money", "supermarket", "rich", "vip", "buy", "price", "trap", "auction", "power", "boss", "salary", "pay"),
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_iso_duration(raw: str) -> int:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", raw or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def load_playbook(path: Path | None = None) -> dict[str, Any]:
    target = path or PLAYBOOK_PATH
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def format_playbook_prompt(section: str = "all", path: Path | None = None) -> str:
    """Return a concise prompt block injecting the latest weekly channel learnings into an agent."""
    pb = load_playbook(path)
    if not pb:
        return ""
    lines = ["WEEKLY CHANNEL PERFORMANCE LEARNINGS (from real YouTube analytics — APPLY THESE):"]
    metrics = pb.get("metrics") or {}
    if metrics:
        lines.append(
            f"- Last report ({pb.get('report_date', 'recent')}): "
            f"{metrics.get('subscribers', 0)} subscribers, "
            f"{metrics.get('total_views_window', 0)} views across {metrics.get('videos_analyzed', 0)} videos "
            f"(avg {metrics.get('avg_views', 0)} views/video)."
        )
    if section in ("all", "research"):
        if pb.get("winning_pillar"):
            lines.append(f"- Winning pillar to prioritize: `{pb['winning_pillar']}`.")
        for item in (pb.get("topic_rules") or [])[:4]:
            lines.append(f"- DO: {item}")
        for item in (pb.get("avoid_patterns") or [])[:4]:
            lines.append(f"- AVOID: {item}")
    if section in ("all", "script"):
        if pb.get("target_duration_s"):
            lines.append(f"- Target high-retention duration: ~{pb['target_duration_s']}s.")
        for item in (pb.get("hook_rules") or [])[:4]:
            lines.append(f"- HOOK RULE: {item}")
    if section in ("all", "packaging"):
        for item in (pb.get("title_rules") or [])[:4]:
            lines.append(f"- TITLE RULE: {item}")
    return "\n".join(lines) if len(lines) > 1 else ""


def fetch_weekly_channel_report(lang: str = "en", days: int = 7, max_videos: int = 30) -> dict[str, Any]:
    """Fetch real channel + recent video stats from the YouTube Data API using YOUTUBE_TOKEN."""
    from googleapiclient.discovery import build

    creds = youtube_upload.credentials(lang)
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)

    ch_resp = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
    items = ch_resp.get("items") or []
    if not items:
        raise RuntimeError("No YouTube channel found on the authenticated account.")
    ch = items[0]
    stats = ch.get("statistics") or {}
    uploads_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]

    pl_resp = yt.playlistItems().list(
        part="snippet,contentDetails",
        playlistId=uploads_pl,
        maxResults=min(max_videos, 50),
    ).execute()
    video_ids = [
        it["contentDetails"]["videoId"]
        for it in (pl_resp.get("items") or [])
        if it.get("contentDetails", {}).get("videoId")
    ]
    videos: list[dict[str, Any]] = []
    if video_ids:
        v_resp = yt.videos().list(
            part="snippet,statistics,contentDetails",
            id=",".join(video_ids[:50]),
        ).execute()
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        all_vids: list[dict[str, Any]] = []
        recent_vids: list[dict[str, Any]] = []
        for v in (v_resp.get("items") or []):
            sn = v.get("snippet") or {}
            st = v.get("statistics") or {}
            cd = v.get("contentDetails") or {}
            pub_raw = sn.get("publishedAt") or ""
            try:
                pub_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
            except ValueError:
                pub_dt = None
            row = {
                "id": v["id"],
                "title": sn.get("title", ""),
                "published_at": pub_raw,
                "duration_s": _parse_iso_duration(cd.get("duration", "")),
                "views": int(st.get("viewCount", 0) or 0),
                "likes": int(st.get("likeCount", 0) or 0),
                "comments": int(st.get("commentCount", 0) or 0),
                "tags": list(sn.get("tags") or [])[:15],
                "url": f"https://youtube.com/shorts/{v['id']}",
            }
            all_vids.append(row)
            if pub_dt and pub_dt >= cutoff:
                recent_vids.append(row)
        # Prefer last `days` window if we have at least 3 videos; else fall back to most recent uploads
        videos = recent_vids if len(recent_vids) >= 3 else all_vids

    return {
        "generated_at": _now_iso(),
        "window_days": days,
        "channel": {
            "id": ch["id"],
            "title": (ch.get("snippet") or {}).get("title", ""),
            "subscribers": int(stats.get("subscriberCount", 0) or 0),
            "total_views": int(stats.get("viewCount", 0) or 0),
            "video_count": int(stats.get("videoCount", 0) or 0),
        },
        "videos": videos,
    }


def _classify_pillar(title: str, tags: list[str]) -> str | None:
    haystack = f"{title} {' '.join(tags)}".lower()
    scores = {
        pid: sum(1 for kw in kws if kw in haystack)
        for pid, kws in _PILLAR_KEYWORDS.items()
    }
    best_pid, best_score = max(scores.items(), key=lambda x: x[1])
    return best_pid if best_score > 0 else None


def analyze_report_stats(report: dict[str, Any]) -> dict[str, Any]:
    """Deterministic analysis of channel videos to extract actionable pipeline upgrades."""
    videos = list(report.get("videos") or [])
    ch = report.get("channel") or {}
    report_date = (report.get("generated_at") or _now_iso())[:10]

    for v in videos:
        views = int(v.get("views") or 0)
        likes = int(v.get("likes") or 0)
        comments = int(v.get("comments") or 0)
        v["engagement_rate"] = round((likes + 2 * comments) / max(views, 1), 4)
        v["pillar"] = v.get("pillar") or _classify_pillar(v.get("title", ""), v.get("tags") or [])

    ranked = sorted(videos, key=lambda v: (v["views"], v["engagement_rate"]), reverse=True)
    top_count = max(1, len(ranked) // 2) if ranked else 0
    top = ranked[:min(3, len(ranked))]
    bottom = list(reversed(ranked[-3:])) if len(ranked) >= 3 else []

    views_list = [int(v.get("views") or 0) for v in videos]
    total_views_window = sum(views_list)
    avg_views = round(total_views_window / len(videos), 1) if videos else 0.0
    med_views = round(float(median(views_list)), 1) if videos else 0.0

    pillar_totals: dict[str, list[int]] = {}
    for v in videos:
        if v.get("pillar"):
            pillar_totals.setdefault(v["pillar"], []).append(int(v.get("views") or 0))
    winning_pillar = None
    if pillar_totals:
        winning_pillar = max(
            pillar_totals.items(),
            key=lambda kv: sum(kv[1]) / len(kv[1]),
        )[0]

    # Measure ideal duration from videos performing at/above the median (avoiding low-view outliers)
    winners = [v for v in ranked if int(v.get("views") or 0) >= med_views][:max(top_count, 2)]
    short_top_durs = [int(v.get("duration_s") or 0) for v in winners if 10 <= int(v.get("duration_s") or 0) <= 65]
    target_duration_s = round(sum(short_top_durs) / len(short_top_durs)) if short_top_durs else 38
    target_duration_s = max(28, min(46, target_duration_s))

    topic_rules = [
        "Double down on interactive tests, direct 'You...' callouts, and concrete numbers in the hook."
    ]
    if winning_pillar:
        topic_rules.insert(0, f"Prioritize '{winning_pillar}' topics — highest average views in the last report.")
    if top:
        topic_rules.append(f"Model structure after top performer: \"{top[0]['title'][:70]}\" ({top[0]['views']} views).")

    avoid_patterns = [
        "Avoid generic textbook definitions or slow intros in the first 3 seconds.",
        "Avoid repeating low-view angles without a fresh curiosity gap.",
    ]
    if bottom and bottom[0]["views"] < avg_views:
        avoid_patterns.append(f"Avoid weak framing like \"{bottom[0]['title'][:70]}\" ({bottom[0]['views']} views).")

    hook_rules = [
        "Open with <= 7 words creating immediate curiosity or a live viewer test (0-2.2s).",
        f"Aim for ~{target_duration_s}s tight pacing with a re-hook around the midpoint.",
        "End with an explicit binary comment prompt ('YES or NO') + quick Subscribe ask to convert viewers into subscribers.",
    ]
    title_rules = [
        "Keep Shorts titles <= 50 characters with a strong curiosity gap and zero filler.",
        "Test concrete numbers or direct second-person stakes ('Your Brain...', 'If Someone...').",
    ]

    return {
        "report_date": report_date,
        "window_days": int(report.get("window_days") or 7),
        "channel_title": ch.get("title", ""),
        "metrics": {
            "subscribers": int(ch.get("subscribers") or 0),
            "channel_total_views": int(ch.get("total_views") or 0),
            "channel_video_count": int(ch.get("video_count") or 0),
            "videos_analyzed": len(videos),
            "total_views_window": total_views_window,
            "avg_views": avg_views,
            "median_views": med_views,
        },
        "winning_pillar": winning_pillar,
        "target_duration_s": target_duration_s,
        "top_videos": [{"id": v["id"], "title": v["title"], "views": v["views"], "likes": v["likes"], "comments": v["comments"], "duration_s": v["duration_s"]} for v in top],
        "bottom_videos": [{"id": v["id"], "title": v["title"], "views": v["views"], "likes": v["likes"], "comments": v["comments"], "duration_s": v["duration_s"]} for v in bottom],
        "topic_rules": topic_rules,
        "avoid_patterns": avoid_patterns,
        "hook_rules": hook_rules,
        "title_rules": title_rules,
        "recommended_cta": "Comment YES or NO & subscribe for tomorrow's test",
    }


def apply_playbook_to_channel(channel_path: Path, playbook: dict[str, Any]) -> bool:
    """Apply safe, reversible tuning to `channel.yaml` (reorder winning pillar first + refresh CTA)."""
    if not channel_path.exists():
        return False
    raw = channel_path.read_text(encoding="utf-8")
    cfg = yaml.safe_load(raw) or {}
    changed = False

    winning = playbook.get("winning_pillar")
    pillars = cfg.get("viral_pillars")
    if winning and isinstance(pillars, list) and len(pillars) > 1:
        idx = next((i for i, p in enumerate(pillars) if p.get("id") == winning), None)
        if idx is not None and idx != 0:
            pillars.insert(0, pillars.pop(idx))
            cfg["viral_pillars"] = pillars
            changed = True

    rec_cta = playbook.get("recommended_cta")
    if rec_cta and cfg.get("cta") != rec_cta:
        cfg["cta"] = rec_cta
        changed = True

    if changed:
        channel_path.write_text(
            yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    return changed


def render_weekly_report_md(playbook: dict[str, Any], channel_updated: bool) -> str:
    m = playbook["metrics"]
    lines = [
        f"# Weekly YouTube Growth Report ({playbook['report_date']})",
        "",
        f"- **Channel:** {playbook.get('channel_title') or 'Unknown'}",
        f"- **Subscribers:** `{m['subscribers']}`",
        f"- **Window:** last `{playbook['window_days']}` day(s) (`{m['videos_analyzed']}` video(s) analyzed)",
        f"- **Window Views:** `{m['total_views_window']}` (avg `{m['avg_views']}`, median `{m['median_views']}`)",
        f"- **Winning Pillar:** `{playbook.get('winning_pillar') or 'not enough signal yet'}`",
        f"- **Target Duration:** `~{playbook['target_duration_s']}s`",
        f"- **`channel.yaml` Updated:** `{'yes' if channel_updated else 'no'}`",
        "",
        "## Top Performers",
    ]
    for v in playbook.get("top_videos") or []:
        lines.append(f"- **{v['title']}** — {v['views']} views, {v['likes']} likes, {v['comments']} comments ({v['duration_s']}s)")
    if not playbook.get("top_videos"):
        lines.append("- (No videos found in this window.)")

    lines += ["", "## Needs Improvement"]
    for v in playbook.get("bottom_videos") or []:
        lines.append(f"- {v['title']} — {v['views']} views, {v['likes']} likes, {v['comments']} comments ({v['duration_s']}s)")
    if not playbook.get("bottom_videos"):
        lines.append("- (Not enough videos to compare.)")

    lines += ["", "## Pipeline Improvements Applied"]
    for r in playbook.get("topic_rules") or []:
        lines.append(f"- **Topic:** {r}")
    for r in playbook.get("hook_rules") or []:
        lines.append(f"- **Hook:** {r}")
    for r in playbook.get("title_rules") or []:
        lines.append(f"- **Title:** {r}")
    for r in playbook.get("avoid_patterns") or []:
        lines.append(f"- **Avoid:** {r}")
    lines.append("")
    return "\n".join(lines)


def run_weekly_optimization(
    *,
    days: int = 7,
    lang: str = "en",
    report_json: Path | None = None,
    dry_run: bool = False,
    playbook_path: Path | None = None,
    report_path: Path | None = None,
    channel_path: Path | None = None,
) -> dict[str, Any]:
    if report_json is not None:
        report = json.loads(Path(report_json).read_text(encoding="utf-8"))
    else:
        report = fetch_weekly_channel_report(lang=lang, days=days)

    playbook = analyze_report_stats(report)
    pb_target = playbook_path or PLAYBOOK_PATH
    rp_target = report_path or REPORT_PATH
    ch_target = channel_path or CHANNEL_PATH

    channel_updated = False
    if not dry_run:
        pb_target.parent.mkdir(parents=True, exist_ok=True)
        pb_target.write_text(json.dumps(playbook, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        channel_updated = apply_playbook_to_channel(ch_target, playbook)
        rp_target.parent.mkdir(parents=True, exist_ok=True)
        rp_target.write_text(render_weekly_report_md(playbook, channel_updated), encoding="utf-8")

    return {
        "dry_run": dry_run,
        "playbook_path": str(pb_target),
        "report_path": str(rp_target),
        "channel_updated": channel_updated,
        "playbook": playbook,
    }
