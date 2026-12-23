"""Select coherent ~45s (35-58s) standalone sequences using ffmpeg scene cuts + transcript + LLM."""

from __future__ import annotations

import json
from typing import Any

from moderator.engine.agent import Agent, StepContext
from moderator.tools import ffmpeg
from moderator.tools.film_queue import DEFAULT_QUEUE_PATH, load_queue
from moderator.tools.subtitles import subtitle_pauses

DEFAULT_TARGET_S = 45.0
DEFAULT_MIN_S = 35.0
DEFAULT_MAX_S = 58.0

CLIP_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["clips"],
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["start_s", "end_s", "title", "description", "hashtags", "tags", "hook_summary"],
                "properties": {
                    "start_s": {"type": "number", "description": "Start timestamp in seconds"},
                    "end_s": {"type": "number", "description": "End timestamp in seconds"},
                    "title": {"type": "string", "description": "Catchy YouTube Shorts title, max 60 characters"},
                    "description": {"type": "string", "description": "Concise 2-3 sentence description"},
                    "hashtags": {"type": "array", "items": {"type": "string"}, "description": "3-6 hashtags including #Shorts"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "6-12 search tags"},
                    "hook_summary": {"type": "string", "description": "One-sentence summary of why this sequence hooks viewers"},
                },
            },
        }
    },
}


def snap_timestamp(ts: float, candidates: list[float], max_delta: float = 2.0) -> float:
    """Snap `ts` to the nearest boundary in `candidates` if within `max_delta` seconds."""
    if not candidates:
        return round(ts, 3)
    nearest = min(candidates, key=lambda c: abs(c - ts))
    if abs(nearest - ts) <= max_delta:
        return round(float(nearest), 3)
    return round(ts, 3)


def validate_and_snap_sequences(
    raw_clips: list[dict[str, Any]],
    duration_s: float,
    scene_times: list[float],
    segments: list[dict[str, Any]],
    *,
    min_s: float = DEFAULT_MIN_S,
    max_s: float = DEFAULT_MAX_S,
    snap_delta: float = 2.0,
    max_clips: int | None = None,
    resume_from_s: float = 0.0,
    start_part: int = 1,
) -> list[dict[str, Any]]:
    """Snap clip boundaries to nearby scene cuts / subtitle pauses, drop invalid or overlapping clips,
    and number surviving clips sequentially starting at `start_part`."""
    boundaries = sorted({*scene_times, *subtitle_pauses(segments), round(resume_from_s, 3), 0.0, round(duration_s, 3)})
    candidates: list[dict[str, Any]] = []

    for raw in raw_clips:
        try:
            start_raw = float(raw["start_s"])
            end_raw = float(raw["end_s"])
        except (KeyError, TypeError, ValueError):
            continue
        if end_raw <= start_raw or start_raw < resume_from_s - 0.5 or end_raw > duration_s + 0.5:
            continue

        start_s = max(resume_from_s, min(duration_s, snap_timestamp(start_raw, boundaries, max_delta=snap_delta)))
        end_s = max(resume_from_s, min(duration_s, snap_timestamp(end_raw, boundaries, max_delta=snap_delta)))
        if end_s <= start_s:
            continue
        dur = round(end_s - start_s, 3)
        if dur < min_s or dur > max_s:
            continue

        hashtags = [str(h).strip() for h in (raw.get("hashtags") or []) if str(h).strip()]
        if not any(h.lower() == "#shorts" for h in hashtags):
            hashtags.append("#Shorts")
        candidates.append({
            "start_s": round(start_s, 3),
            "end_s": round(end_s, 3),
            "duration_s": dur,
            "title": str(raw.get("title") or "Clip").strip()[:100],
            "description": str(raw.get("description") or "").strip(),
            "hashtags": hashtags[:6],
            "tags": [str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()][:12],
            "hook_summary": str(raw.get("hook_summary") or "").strip(),
        })

    candidates.sort(key=lambda c: (c["start_s"], c["end_s"]))
    accepted: list[dict[str, Any]] = []
    for clip in candidates:
        if accepted and clip["start_s"] < accepted[-1]["end_s"] - 0.1:
            # Reject overlapping sequence
            continue
        clip["part"] = start_part + len(accepted)
        accepted.append(clip)
        if max_clips is not None and len(accepted) >= int(max_clips):
            break
    return accepted


def _format_transcript(segments: list[dict], max_chars: int = 24000) -> str:
    if not segments:
        return "(no transcript available; use visual scene boundaries evenly spaced)"
    lines = [f"[{s['start']:.1f}s - {s['end']:.1f}s] {s['text']}" for s in segments]
    joined = "\n".join(lines)
    if len(joined) > max_chars:
        return joined[:max_chars] + "\n... (transcript truncated)"
    return joined


def _render_markdown(source_meta: dict, clips: list[dict]) -> str:
    lines = [
        f"# Film Sequences: {source_meta.get('title', source_meta.get('source_id', 'film'))}",
        f"- Source ID: `{source_meta.get('source_id')}` · Duration: `{source_meta.get('duration_s')}s` · Clips: `{len(clips)}`",
        "",
    ]
    for c in clips:
        lines += [
            f"## Part {c['part']:02d}: {c['title']} ({c['start_s']:.1f}s → {c['end_s']:.1f}s, {c['duration_s']:.1f}s)",
            f"- Hook: {c['hook_summary']}",
            f"- Description: {c['description']}",
            f"- Hashtags: {' '.join(c['hashtags'])}",
            "",
        ]
    return "\n".join(lines)


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, str]:
        source_meta = ctx.read_json(ctx.upstream("fetch")["source_meta"])
        transcript = ctx.read_json(ctx.upstream("fetch")["transcript"])
        segments: list[dict] = transcript.get("segments") or []
        source_id = str(source_meta["source_id"])
        duration_s = float(source_meta["duration_s"])
        resume_from_s = float(source_meta.get("resume_from_s") or 0.0)
        video_file = ctx.run_dir / source_meta["video_path"]

        existing_parts = [
            int(r.get("part") or 0) for r in load_queue(DEFAULT_QUEUE_PATH) if r.get("source_id") == source_id
        ]
        start_part = (max(existing_parts) + 1) if existing_parts else 1

        target_s = float(ctx.params.get("target_duration_s") or DEFAULT_TARGET_S)
        min_s = float(ctx.params.get("min_duration_s") or DEFAULT_MIN_S)
        max_s = float(ctx.params.get("max_duration_s") or DEFAULT_MAX_S)
        max_clips_raw = ctx.params.get("max_clips")
        max_clips = int(max_clips_raw) if max_clips_raw is not None else None

        ctx.log(f"Detecting visual scene changes in {video_file.name} ({duration_s:.1f}s, resume_from={resume_from_s:.1f}s)...")
        ctx.progress(15)
        all_scene_times = await ffmpeg.detect_scene_changes(video_file, ctx.run_dir, threshold=0.35, min_gap_s=1.0)
        scene_times = [t for t in all_scene_times if t >= resume_from_s]
        active_segments = [s for s in segments if float(s["end"]) > resume_from_s]
        ctx.log(f"Detected {len(scene_times)} visual scene cut(s) after {resume_from_s:.1f}s (starting at Part {start_part:02d}).")
        ctx.progress(40)

        max_hint = f"Return at most {max_clips} consecutive sequences starting from {resume_from_s:.1f}s." if max_clips else f"Cover the film cleanly from {resume_from_s:.1f}s onward without skipping major complete beats."
        scenes_preview = ", ".join(f"{t:.1f}" for t in scene_times[:200]) or "none detected"
        prompt = f"""You are a senior film editor splitting a film into standalone vertical YouTube Shorts.

FILM TITLE: {source_meta.get('title')}
TOTAL DURATION: {duration_s:.1f} seconds
RESUME FROM: {resume_from_s:.1f} seconds (DO NOT pick anything before {resume_from_s:.1f}s; continue sequentially from here)
TARGET CLIP LENGTH: ~{target_s:.0f} seconds (acceptable range strictly {min_s:.0f}–{max_s:.0f} seconds)
{max_hint}

VISUAL SCENE CUT TIMESTAMPS (seconds):
{scenes_preview}

TRANSCRIPT (timestamped):
{_format_transcript(active_segments)}

Rules:
- Every clip MUST be a contiguous, complete, coherent sequence that starts and ends on a natural dialogue/narrative boundary (NEVER mid-sentence or mid-action).
- Each clip must make sense on its own as a standalone Short.
- Do NOT overlap clips (`next.start_s >= prev.end_s`).
- Keep every clip strictly between {min_s:.0f}s and {max_s:.0f}s, aiming close to {target_s:.0f}s.
- Prefer cutting right on or very near one of the visual scene cuts or pauses between dialogue lines.
- Provide a punchy `title` (<=60 chars), concise `description`, 3-6 `hashtags` (including `#Shorts`), 6-12 `tags`, and a 1-sentence `hook_summary`.

{ctx.revision_notes()}"""
        resp = await ctx.llm.ask(prompt, schema=CLIP_SCHEMA)
        ctx.progress(80)

        raw_clips = resp.get("clips") if isinstance(resp, dict) else []
        accepted = validate_and_snap_sequences(
            raw_clips,
            duration_s=duration_s,
            scene_times=scene_times,
            segments=active_segments,
            min_s=min_s,
            max_s=max_s,
            max_clips=max_clips,
            resume_from_s=resume_from_s,
            start_part=start_part,
        )
        if not accepted:
            raise RuntimeError(
                f"LLM returned {len(raw_clips)} clip(s), but none passed duration/boundary validation "
                f"({min_s:.0f}–{max_s:.0f}s, non-overlapping, within 0–{duration_s:.1f}s)."
            )

        ctx.log(f"Validated {len(accepted)} coherent sequence(s) snapped to scene/dialogue boundaries.")
        payload = {
            "source_id": source_meta["source_id"],
            "title": source_meta.get("title"),
            "duration_s": duration_s,
            "scene_changes": scene_times,
            "clips": accepted,
        }
        md_path = ctx.path("sequences.md")
        md_path.write_text(_render_markdown(source_meta, accepted), encoding="utf-8")
        ctx.progress(100)
        return {
            "sequences": ctx.write_json("sequences.json", payload),
            "sequences_md": "sequences.md",
        }
