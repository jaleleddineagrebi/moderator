"""Persist rendered film clips to `history/film_queue.jsonl` (deduplicated)."""

from __future__ import annotations

from moderator.engine.agent import Agent, StepContext
from moderator.tools.film_queue import DEFAULT_QUEUE_PATH, enqueue_clips, record_film_progress


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, str]:
        data = ctx.read_json(ctx.upstream("render")["rendered"])
        source_meta = ctx.read_json(ctx.upstream("fetch")["source_meta"])
        clips = data.get("clips") or []
        added, skipped = enqueue_clips(clips, path=DEFAULT_QUEUE_PATH)
        ctx.log(f"Enqueued {added} clip(s) into {DEFAULT_QUEUE_PATH.name} ({skipped} duplicate(s) skipped).")

        last_end = max((float(c["end_s"]) for c in clips), default=float(source_meta.get("resume_from_s") or 0.0))
        min_s = float(ctx.params.get("min_duration_s") or 35.0)
        film_state = record_film_progress(
            source_id=str(source_meta["source_id"]),
            source=str(source_meta["source"]),
            title=str(source_meta.get("title") or source_meta["source_id"]),
            lang=str(source_meta.get("lang") or "en"),
            duration_s=float(source_meta["duration_s"]),
            next_start_s=last_end,
            clips_added=added,
            min_duration_s=min_s,
        )
        if film_state["completed"]:
            ctx.log(f"Film '{film_state['title']}' is fully split! Next run will search for a new English film.")
        else:
            ctx.log(
                f"Film '{film_state['title']}' has {film_state['remaining_s']:.1f}s remaining; "
                f"next run will continue from {film_state['next_start_s']:.1f}s."
            )

        receipt = {
            "queue_path": str(DEFAULT_QUEUE_PATH),
            "total_received": len(clips),
            "added": added,
            "skipped_duplicates": skipped,
            "clip_ids": [c["clip_id"] for c in clips],
            "film_progress": film_state,
        }
        ctx.progress(100)
        return {"receipt": ctx.write_json("queue_receipt.json", receipt)}
