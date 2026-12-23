"""Downloads a film and transcript via yt-dlp, or loads a local MP4 and optional SRT/VTT file."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from moderator.engine.agent import Agent, StepContext
from moderator.tools import ffmpeg
from moderator.tools.film_queue import (
    DEFAULT_QUEUE_PATH,
    get_active_film,
    get_completed_source_ids,
    load_queue,
)
from moderator.tools.subtitles import parse_subtitle_file

DEFAULT_FILM_QUERY = "full movie english public domain"
MIN_FILM_DURATION_S = 600.0     # >= 10 minutes
MAX_FILM_DURATION_S = 10800.0   # <= 3 hours


def _slugify(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_")
    return (slug[:48] or "film").lower()


def _is_url(source: str) -> bool:
    return source.startswith("http://") or source.startswith("https://")


def _extract_yt_id(url: str) -> str | None:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "youtu.be" in host:
        vid = parsed.path.strip("/").split("/")[0]
        return vid or None
    if "youtube.com" in host:
        qs = parse_qs(parsed.query)
        if qs.get("v"):
            return qs["v"][0]
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed"):
            return parts[1]
    return None


def _pick_subtitle_file(folder: Path, lang: str = "en") -> Path | None:
    cands = sorted(
        [*folder.glob("*.vtt"), *folder.glob("*.srt")],
        key=lambda p: (
            0 if f".{lang}." in p.name.lower() or f".{lang}-" in p.name.lower() else 1,
            0 if p.suffix.lower() == ".srt" else 1,
            p.name,
        ),
    )
    return cands[0] if cands else None


def select_film_candidate(
    candidates: list[dict],
    used_source_ids: set[str],
    *,
    min_duration_s: float = MIN_FILM_DURATION_S,
    max_duration_s: float = MAX_FILM_DURATION_S,
) -> dict | None:
    """Pick the first unqueued, non-live feature/short film within duration bounds."""
    for item in candidates:
        vid = str(item.get("id") or "").strip()
        if not vid or vid in used_source_ids:
            continue
        if item.get("is_live") or item.get("live_status") in ("is_live", "is_upcoming"):
            continue
        dur = item.get("duration")
        if dur is not None:
            try:
                dur_f = float(dur)
            except (TypeError, ValueError):
                dur_f = 0.0
            if dur_f < min_duration_s or dur_f > max_duration_s:
                continue
        url = str(item.get("webpage_url") or item.get("url") or f"https://www.youtube.com/watch?v={vid}").strip()
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid}"
        return {
            "id": vid,
            "title": str(item.get("title") or vid),
            "url": url,
            "duration": dur,
        }
    return None


async def search_english_film(
    ytdlp: str,
    query: str,
    cwd: Path,
    used_source_ids: set[str],
    *,
    max_results: int = 15,
) -> dict:
    """Search YouTube via yt-dlp and pick the first unqueued English film candidate."""
    search_spec = f"ytsearch{max_results}:{query}"
    cmd = [
        ytdlp,
        "--flat-playlist",
        "--dump-json",
        "--no-warnings",
        search_spec,
    ]
    proc = await asyncio.to_thread(
        subprocess.run, cmd, cwd=cwd, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp search failed: {proc.stderr.strip()[-1000:]}")
    candidates: list[dict] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            candidates.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    chosen = select_film_candidate(candidates, used_source_ids)
    if not chosen:
        raise RuntimeError(
            f"No unqueued English film found for query {query!r} "
            f"(checked {len(candidates)} result(s), excluded {len(used_source_ids)} already queued ID(s))."
        )
    return chosen


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, str]:
        raw_source = ctx.params.get("source")
        raw_query = ctx.params.get("query")
        lang = str(ctx.params.get("lang") or "en").lower()
        source = str(raw_source).strip() if raw_source and str(raw_source).strip() else ""
        # Treat literal placeholder URLs as unset so auto-search can kick in cleanly
        if source.endswith("v=...") or source == "...":
            source = ""
        query = str(raw_query).strip() if raw_query and str(raw_query).strip() else DEFAULT_FILM_QUERY

        discovered_from_query: str | None = None
        resume_from_s = 0.0
        if not source:
            active = get_active_film()
            if active:
                source = str(active["source"])
                resume_from_s = float(active.get("next_start_s") or 0.0)
                ctx.log(
                    f"Continuing active film '{active.get('title', active.get('source_id'))}' "
                    f"from {resume_from_s:.1f}s / {float(active.get('duration_s') or 0.0):.1f}s "
                    "(finish splitting before searching a new film)."
                )
            else:
                ytdlp = shutil.which("yt-dlp")
                if not ytdlp:
                    raise RuntimeError(
                        "yt-dlp is required to search/download English films from YouTube, but it was not found on PATH.\n"
                        "Install it with one of:\n"
                        "  pip install yt-dlp\n"
                        "  brew install yt-dlp\n"
                        "  uv tool install yt-dlp"
                    )
                used_ids = get_completed_source_ids() | {
                    str(r.get("source_id")) for r in load_queue(DEFAULT_QUEUE_PATH) if r.get("source_id")
                }
                ctx.log(f"No active unfinished film; searching YouTube for English film: {query!r}...")
                ctx.progress(5)
                chosen = await search_english_film(ytdlp, query, ctx.run_dir, used_ids)
                source = chosen["url"]
                discovered_from_query = query
                ctx.log(f"Selected new film: {chosen['title']} ({source})")
        else:
            active = get_active_film()
            if active and (active.get("source") == source or active.get("source_id") == _extract_yt_id(source)):
                resume_from_s = float(active.get("next_start_s") or 0.0)
                ctx.log(f"Resuming specified active film from {resume_from_s:.1f}s.")

        ctx.set_inputs(source=source, query=discovered_from_query or raw_query, lang=lang)

        source_dir = ctx.path("source")
        source_dir.mkdir(parents=True, exist_ok=True)
        video_path: Path | None = None
        sub_path: Path | None = None
        title = ""
        source_id = ""

        if _is_url(source):
            ytdlp = shutil.which("yt-dlp")
            if not ytdlp:
                raise RuntimeError(
                    "yt-dlp is required to download films from YouTube URLs, but it was not found on PATH.\n"
                    "Install it with one of:\n"
                    "  pip install yt-dlp\n"
                    "  brew install yt-dlp\n"
                    "  uv tool install yt-dlp"
                )
            ctx.log(f"Downloading video and subtitles from {source} via yt-dlp...")
            ctx.progress(10)
            out_tmpl = str(source_dir / "film.%(ext)s")
            extra_args = ["--extractor-args", "youtube:player_client=android,web"] if ctx.strategy == "auto_captions" else []
            cmd = [
                ytdlp,
                "--no-playlist",
                "--no-warnings",
                *extra_args,
                "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b[height<=1080]/best",
                "--merge-output-format", "mp4",
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs", f"{lang}.*,{lang}",
                "--sub-format", "srt/vtt/best",
                "--write-info-json",
                "-o", out_tmpl,
                source,
            ]
            proc = await asyncio.to_thread(
                subprocess.run, cmd, cwd=ctx.run_dir, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=3600,
            )
            # If captions failed (e.g., HTTP 429 on timedtext) but the video can be fetched without them, retry video-only
            if proc.returncode != 0 and not sorted(source_dir.glob("film*.mp4")):
                ctx.log(
                    f"yt-dlp with subtitles failed ({proc.stderr.strip()[-300:]}); retrying video download without subtitles...",
                    "warning",
                )
                cmd_no_subs = [
                    ytdlp,
                    "--no-playlist",
                    "--no-warnings",
                    *extra_args,
                    "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b[height<=1080]/best",
                    "--merge-output-format", "mp4",
                    "--write-info-json",
                    "-o", out_tmpl,
                    source,
                ]
                proc = await asyncio.to_thread(
                    subprocess.run, cmd_no_subs, cwd=ctx.run_dir, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=3600,
                )
            if proc.returncode != 0 and not sorted(source_dir.glob("film*.mp4")):
                raise RuntimeError(f"yt-dlp failed: {proc.stderr.strip()[-1500:]}")

            mp4s = sorted(source_dir.glob("film*.mp4"))
            if not mp4s:
                others = sorted(p for p in source_dir.glob("film.*") if p.suffix.lower() in {".mkv", ".webm", ".mov"})
                if not others:
                    raise RuntimeError("yt-dlp finished but no video file was found in the run folder.")
                video_path = others[0]
            else:
                video_path = mp4s[0]

            info_files = sorted(source_dir.glob("*.info.json"))
            if info_files:
                try:
                    info = json.loads(info_files[0].read_text(encoding="utf-8"))
                    title = str(info.get("title") or "")
                    source_id = str(info.get("id") or "")
                except Exception:  # noqa: BLE001
                    pass
            source_id = source_id or _extract_yt_id(source) or _slugify(video_path.stem)
            sub_path = _pick_subtitle_file(source_dir, lang=lang)
            ctx.progress(75)
        else:
            local = Path(source).expanduser().resolve()
            if not local.is_file():
                raise FileNotFoundError(f"Local film file not found: {local}")
            dest = source_dir / f"film{local.suffix.lower() or '.mp4'}"
            ctx.log(f"Using local film: {local}")
            try:
                if dest.exists():
                    dest.unlink()
                dest.symlink_to(local)
                video_path = dest
            except OSError:
                shutil.copy2(local, dest)
                video_path = dest
            source_id = _slugify(local.stem)
            title = local.stem
            # Look for sibling subtitle file (.srt or .vtt) next to the local video
            for cand in (
                local.with_suffix(".srt"),
                local.with_suffix(".vtt"),
                local.with_name(f"{local.stem}.{lang}.srt"),
                local.with_name(f"{local.stem}.{lang}.vtt"),
            ):
                if cand.is_file():
                    sub_dest = source_dir / cand.name
                    shutil.copy2(cand, sub_dest)
                    sub_path = sub_dest
                    break
            ctx.progress(75)

        duration_s = await ffmpeg.duration(video_path)
        segments = parse_subtitle_file(sub_path) if sub_path else []
        if not segments:
            ctx.log("No subtitle/transcript file found; sequence_splitter will rely primarily on visual scene cuts.", "warning")
        else:
            ctx.log(f"Extracted {len(segments)} clean transcript segment(s) from {sub_path.name}.")

        meta = {
            "source": source,
            "source_id": source_id,
            "title": title or source_id,
            "lang": lang,
            "video_path": video_path.relative_to(ctx.run_dir).as_posix(),
            "subtitle_path": sub_path.relative_to(ctx.run_dir).as_posix() if sub_path else None,
            "duration_s": round(duration_s, 3),
            "resume_from_s": round(resume_from_s, 3),
            "segment_count": len(segments),
        }
        ctx.progress(100)
        return {
            "source_meta": ctx.write_json("source.json", meta),
            "transcript": ctx.write_json("transcript.json", {"segments": segments}),
        }
