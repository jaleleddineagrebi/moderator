"""Render each approved sequence as a 9:16 vertical Short with blurred background & burned captions."""

from __future__ import annotations

from moderator.engine.agent import Agent, StepContext
from moderator.tools import ffmpeg
from moderator.tools.subtitles import rebase_segments, write_film_ass, write_film_overlay_track
from moderator.tools.text import FONTS_DIR, escape_filter_arg


def _blur_frame_filter(w: int = ffmpeg.W, h: int = ffmpeg.H, fps: int = ffmpeg.FPS) -> str:
    """Landscape frame centered sharp on top of a blurred, darkened 9:16 fill."""
    return (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
        f"gblur=sigma=32,eq=brightness=-0.15:saturation=0.9[bg2];"
        f"[fg]scale={w}:-2:force_original_aspect_ratio=decrease[fg2];"
        f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2,fps={fps},setsar=1[base]"
    )


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, object]:
        source_meta = ctx.read_json(ctx.upstream("fetch")["source_meta"])
        transcript = ctx.read_json(ctx.upstream("fetch")["transcript"])
        seq_data = ctx.read_json(ctx.upstream("split")["sequences"])

        source_id = source_meta["source_id"]
        lang = str(source_meta.get("lang") or ctx.params.get("lang") or "en").lower()
        video_file = ctx.run_dir / source_meta["video_path"]
        all_segments: list[dict] = transcript.get("segments") or []
        clips: list[dict] = seq_data.get("clips") or []

        use_libass = ctx.strategy != "overlay_fallback" and ffmpeg.has_filter("subtitles")
        clips_dir = ctx.path("clips")
        clips_dir.mkdir(parents=True, exist_ok=True)
        rendered_items: list[dict] = []
        rel_videos: list[str] = []

        for idx, clip in enumerate(clips, start=1):
            part = int(clip["part"])
            start_s = float(clip["start_s"])
            end_s = float(clip["end_s"])
            clip_dur = round(end_s - start_s, 3)
            clip_id = f"{source_id}_p{part:02d}_{int(round(start_s))}_{int(round(end_s))}"
            out_rel = f"clips/part_{part:02d}.mp4"
            out_path = ctx.path(out_rel)
            part_label = f"Part {part:02d}"

            rebased = rebase_segments(all_segments, start_s, end_s)
            ass_rel = f"clips/part_{part:02d}.ass"
            write_film_ass(ctx.path(ass_rel), rebased, part_label=part_label, duration_s=clip_dur, lang=lang)

            base_chain = _blur_frame_filter()
            if use_libass:
                fonts_arg = escape_filter_arg(str(FONTS_DIR))
                ass_arg = escape_filter_arg(ass_rel)
                fc = f"{base_chain};[base]subtitles='{ass_arg}':fontsdir='{fonts_arg}'[v]"
                args = [
                    "-ss", f"{start_s:.3f}",
                    "-t", f"{clip_dur:.3f}",
                    "-i", str(video_file),
                    "-filter_complex", fc,
                    "-map", "[v]",
                    "-map", "0:a?",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
                    "-movflags", "+faststart",
                    str(out_path),
                ]
            else:
                concat_rel = write_film_overlay_track(
                    ctx.run_dir, f"p{part:02d}", rebased, part_label=part_label, duration_s=clip_dur, lang=lang
                )
                fc = f"{base_chain};[base][1:v]overlay=0:0:shortest=1[v]"
                args = [
                    "-ss", f"{start_s:.3f}",
                    "-t", f"{clip_dur:.3f}",
                    "-i", str(video_file),
                    "-f", "concat", "-safe", "0", "-i", concat_rel,
                    "-filter_complex", fc,
                    "-map", "[v]",
                    "-map", "0:a?",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
                    "-movflags", "+faststart",
                    str(out_path),
                ]

            ctx.log(f"Rendering {part_label} ({start_s:.1f}s–{end_s:.1f}s -> {out_rel}, captions={'libass' if use_libass else 'pillow-overlay'})...")
            await ffmpeg.run(args, cwd=ctx.run_dir, timeout=1800)

            actual_dur = round(await ffmpeg.duration(out_path), 3)
            loud_info: dict = {}
            try:
                loud_info = await ffmpeg.loudness(out_path, cwd=ctx.run_dir)
                ctx.log(f"Verified {part_label}: duration={actual_dur:.2f}s, loudness={loud_info.get('lufs')} LUFS, peak={loud_info.get('true_peak_db')} dBFS")
            except Exception as err:  # noqa: BLE001 - silent clips have no measurable ebur128 integrated LUFS
                ctx.log(f"Verified {part_label}: duration={actual_dur:.2f}s (loudness skipped: {err})", "warning")

            rendered_items.append({
                "clip_id": clip_id,
                "source_id": source_id,
                "part": part,
                "start_s": start_s,
                "end_s": end_s,
                "duration_s": actual_dur,
                "video_path": out_path.relative_to(ctx.run_dir.parent.parent).as_posix()
                if ctx.run_dir.parent.name == "runs" else str(out_path),
                "run_video_rel": out_rel,
                "loudness": loud_info,
                "metadata": {
                    "title": clip["title"],
                    "description": clip["description"],
                    "hashtags": clip["hashtags"],
                    "tags": clip["tags"],
                    "hook_summary": clip["hook_summary"],
                    "format": "short",
                    "lang": lang,
                },
            })
            rel_videos.append(out_rel)
            ctx.progress(round(100 * idx / max(len(clips), 1)))

        return {
            "rendered": ctx.write_json("rendered_clips.json", {"clips": rendered_items}),
            "clips": rel_videos,
        }
