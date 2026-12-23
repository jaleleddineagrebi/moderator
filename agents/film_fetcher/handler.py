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
from moderator.tools.subtitles import parse_subtitle_file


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


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, str]:
        raw_source = ctx.params.get("source")
        if not raw_source or not str(raw_source).strip():
            raise ValueError("Missing required parameter: -p source=\"<youtube_url_or_local_path>\"")
        source = str(raw_source).strip()
        lang = str(ctx.params.get("lang") or "en").lower()
        ctx.set_inputs(source=source, lang=lang)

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
            cmd = [
                ytdlp,
                "--no-playlist",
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
            if proc.returncode != 0:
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
            "segment_count": len(segments),
        }
        ctx.progress(100)
        return {
            "source_meta": ctx.write_json("source.json", meta),
            "transcript": ctx.write_json("transcript.json", {"segments": segments}),
        }
