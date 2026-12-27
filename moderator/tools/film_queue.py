"""Persistent JSONL queue and daily batch uploader for `film_to_shorts` clips."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import ROOT
from . import film_rules, youtube_upload

DEFAULT_QUEUE_PATH = ROOT / "history" / "film_queue.jsonl"
DEFAULT_FILM_STATE_PATH = ROOT / "history" / "film_state.json"
DEFAULT_DAILY_LIMIT = 6  # 6 * 1,600 = 9,600 of YouTube's default 10,000 daily quota units
MAX_RECOMMENDED_LIMIT = 10


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_film_state(path: Path | None = None) -> dict[str, Any]:
    target = path or DEFAULT_FILM_STATE_PATH
    if not target.exists():
        return {"active_film": None, "completed_source_ids": []}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("active_film", None)
            data.setdefault("completed_source_ids", [])
            return data
    except Exception:  # noqa: BLE001
        pass
    return {"active_film": None, "completed_source_ids": []}


def save_film_state(state: dict[str, Any], path: Path | None = None) -> None:
    target = path or DEFAULT_FILM_STATE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_active_film(path: Path | None = None) -> dict[str, Any] | None:
    af = load_film_state(path).get("active_film")
    if isinstance(af, dict) and not af.get("completed") and af.get("source"):
        return af
    return None


def get_completed_source_ids(path: Path | None = None) -> set[str]:
    return {str(x) for x in (load_film_state(path).get("completed_source_ids") or []) if x}


def abandon_active_film(reason: str, path: Path | None = None) -> None:
    """Stop splitting the active film (e.g. it breaks `film_rules`) and never pick it again."""
    state = load_film_state(path)
    af = state.get("active_film") if isinstance(state.get("active_film"), dict) else None
    if not af:
        return
    completed_ids = list(dict.fromkeys([*(state.get("completed_source_ids") or [])]))
    if af.get("source_id") and af["source_id"] not in completed_ids:
        completed_ids.append(af["source_id"])
    state["completed_source_ids"] = completed_ids
    state.setdefault("rejected", []).append({"source_id": af.get("source_id"), "reason": reason, "at": _now_iso()})
    state["active_film"] = None
    save_film_state(state, path)


def record_film_progress(
    *,
    source_id: str,
    source: str,
    title: str,
    lang: str,
    duration_s: float,
    next_start_s: float,
    clips_added: int,
    min_duration_s: float = 35.0,
    path: Path | None = None,
) -> dict[str, Any]:
    """Update persistent active-film cursor. Marks the film completed only when remaining
    duration is shorter than `min_duration_s`, so the next run finishes this film first."""
    state = load_film_state(path)
    completed_ids = list(dict.fromkeys([*(state.get("completed_source_ids") or [])]))
    prev = state.get("active_film") if isinstance(state.get("active_film"), dict) else {}
    prev_clips = int(prev.get("clips_created") or 0) if prev.get("source_id") == source_id else 0

    remaining = max(0.0, float(duration_s) - float(next_start_s))
    is_done = remaining < float(min_duration_s)
    record = {
        "source_id": source_id,
        "source": source,
        "title": title,
        "lang": lang,
        "duration_s": round(float(duration_s), 3),
        "next_start_s": round(float(next_start_s), 3),
        "remaining_s": round(remaining, 3),
        "clips_created": prev_clips + int(clips_added),
        "completed": is_done,
        "updated_at": _now_iso(),
    }
    if is_done:
        if source_id and source_id not in completed_ids:
            completed_ids.append(source_id)
        state["active_film"] = None
    else:
        state["active_film"] = record
    state["completed_source_ids"] = completed_ids
    save_film_state(state, path)
    return record


def load_queue(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or DEFAULT_QUEUE_PATH
    if not target.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def save_queue(rows: list[dict[str, Any]], path: Path | None = None) -> None:
    target = path or DEFAULT_QUEUE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    if text:
        text += "\n"
    target.write_text(text, encoding="utf-8")


def _dedup_key(row: dict[str, Any]) -> tuple[str, float, float]:
    return (
        str(row.get("source_id", "")),
        round(float(row.get("start_s", 0.0)), 1),
        round(float(row.get("end_s", 0.0)), 1),
    )


def enqueue_clips(clips: list[dict[str, Any]], path: Path | None = None) -> tuple[int, int]:
    """Append new clips to the queue, deduplicating by (source_id, start_s, end_s).
    Returns (added_count, skipped_count)."""
    rows = load_queue(path)
    seen = {_dedup_key(r) for r in rows}
    added = 0
    skipped = 0
    for clip in clips:
        key = _dedup_key(clip)
        if key in seen:
            skipped += 1
            continue
        entry = {
            "clip_id": clip["clip_id"],
            "source_id": clip["source_id"],
            "part": int(clip["part"]),
            "start_s": round(float(clip["start_s"]), 3),
            "end_s": round(float(clip["end_s"]), 3),
            "duration_s": round(float(clip["duration_s"]), 3),
            "video_path": str(clip["video_path"]),
            "metadata": clip.get("metadata") or {},
            "status": clip.get("status") or "pending",
            "uploaded_at": clip.get("uploaded_at"),
            "youtube_url": clip.get("youtube_url"),
        }
        rows.append(entry)
        seen.add(key)
        added += 1
    if added:
        save_queue(rows, path)
    return added, skipped


def pending_clips(path: Path | None = None) -> list[dict[str, Any]]:
    return [r for r in load_queue(path) if r.get("status") == "pending"]


def _resolve_video_path(raw: str) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    return ROOT / p


def upload_queue(
    *,
    limit: int | None = None,
    privacy: str = "private",
    lang: str = "en",
    dry_run: bool = False,
    path: Path | None = None,
) -> dict[str, Any]:
    """Upload up to `limit` pending clips from `history/film_queue.jsonl`.

    Stops gracefully on `UploadLimitExceededError`, leaving remaining clips `pending`.
    """
    env_limit = os.environ.get("DAILY_UPLOAD_LIMIT")
    if limit is None:
        limit = int(env_limit) if env_limit and env_limit.strip() else DEFAULT_DAILY_LIMIT
    limit = max(1, int(limit))

    rows = load_queue(path)
    targets = [r for r in rows if r.get("status") == "pending"][:limit]

    if dry_run:
        return {
            "dry_run": True,
            "limit": limit,
            "privacy": privacy,
            "pending_total": sum(1 for r in rows if r.get("status") == "pending"),
            "would_upload": [
                {
                    "clip_id": r["clip_id"],
                    "part": r["part"],
                    "duration_s": r["duration_s"],
                    "title": (r.get("metadata") or {}).get("title", r["clip_id"]),
                    "video_path": r["video_path"],
                }
                for r in targets
            ],
            "uploaded": [],
            "failed": [],
            "stopped_reason": None,
        }

    uploaded: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    stopped_reason: str | None = None

    for row in targets:
        meta_check = row.get("metadata") or {}
        reason = film_rules.blocked_reason(
            row.get("source_id"), meta_check.get("title"), meta_check.get("description"),
            meta_check.get("tags"), meta_check.get("hashtags"),
        )
        if reason:
            row["status"] = "blocked"
            row["error"] = f"Copyright-safety rule: {reason}"
            save_queue(rows, path)
            failed.append({"clip_id": row["clip_id"], "error": row["error"]})
            continue
        video = _resolve_video_path(row["video_path"])
        if not video.is_file():
            row["status"] = "failed"
            row["error"] = f"Video file not found: {video}"
            save_queue(rows, path)
            failed.append({"clip_id": row["clip_id"], "error": row["error"]})
            continue
        meta = dict(row.get("metadata") or {})
        meta.setdefault("title", row["clip_id"])
        meta.setdefault("description", "")
        meta.setdefault("hashtags", ["#Shorts"])
        meta.setdefault("tags", ["shorts"])
        meta["format"] = "short"
        clip_lang = str(meta.get("lang") or lang)
        try:
            res = youtube_upload.upload(clip_lang, video, meta, privacy, thumbnail=None)
            row["status"] = "uploaded"
            row["uploaded_at"] = _now_iso()
            row["youtube_url"] = res["url"]
            row.pop("error", None)
            save_queue(rows, path)
            uploaded.append({"clip_id": row["clip_id"], "url": res["url"], "privacy": res["privacy"], "channel": res["channel"]})
        except youtube_upload.UploadLimitExceededError as err:
            stopped_reason = str(err)
            # Keep this clip and all remaining clips pending for the next scheduled run
            break
        except Exception as err:  # noqa: BLE001
            row["status"] = "failed"
            row["error"] = str(err)
            save_queue(rows, path)
            failed.append({"clip_id": row["clip_id"], "error": str(err)})

    return {
        "dry_run": False,
        "limit": limit,
        "privacy": privacy,
        "pending_total": sum(1 for r in rows if r.get("status") == "pending"),
        "would_upload": [],
        "uploaded": uploaded,
        "failed": failed,
        "stopped_reason": stopped_reason,
    }
