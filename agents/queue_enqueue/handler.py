"""Persist rendered film clips to `history/film_queue.jsonl` (deduplicated)."""

from __future__ import annotations

from moderator.engine.agent import Agent, StepContext
from moderator.tools.film_queue import DEFAULT_QUEUE_PATH, enqueue_clips


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, str]:
        data = ctx.read_json(ctx.upstream("render")["rendered"])
        clips = data.get("clips") or []
        added, skipped = enqueue_clips(clips, path=DEFAULT_QUEUE_PATH)
        ctx.log(f"Enqueued {added} clip(s) into {DEFAULT_QUEUE_PATH.name} ({skipped} duplicate(s) skipped).")
        receipt = {
            "queue_path": str(DEFAULT_QUEUE_PATH),
            "total_received": len(clips),
            "added": added,
            "skipped_duplicates": skipped,
            "clip_ids": [c["clip_id"] for c in clips],
        }
        ctx.progress(100)
        return {"receipt": ctx.write_json("queue_receipt.json", receipt)}
