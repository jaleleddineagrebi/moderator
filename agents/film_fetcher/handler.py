"""Downloads a film and transcript via yt-dlp, or loads a local MP4 and optional SRT/VTT file."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import httpx

from moderator.engine.agent import Agent, StepContext
from moderator.tools import ffmpeg
from moderator.tools.film_queue import (
    DEFAULT_QUEUE_PATH,
    abandon_active_film,
    get_active_film,
    get_completed_source_ids,
    load_queue,
)
from moderator.tools.film_rules import (
    ALLOWED_ARCHIVE_COLLECTIONS,
    PD_MAX_YEAR,
    PD_MIN_YEAR,
    blocked_reason,
    clamp_year_window,
    year_allowed,
)
from moderator.tools.subtitles import parse_subtitle_file

DEFAULT_FILM_QUERY = "full movie english public domain"
DEFAULT_MIN_YEAR = PD_MIN_YEAR
DEFAULT_MAX_YEAR = PD_MAX_YEAR
MAX_SEARCH_ATTEMPTS = 6


class FilmRejectedError(RuntimeError):
    """Raised when a candidate film fails the copyright-safety rules in `film_rules`."""
ARCHIVE_SEARCH_URL = "https://archive.org/advancedsearch.php"
ARCHIVE_META_URL = "https://archive.org/metadata"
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
        if blocked_reason(item.get("title"), item.get("channel"), item.get("uploader"), item.get("description")):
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


def _parse_year(raw: object) -> int | None:
    if raw is None:
        return None
    m = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(raw))
    return int(m.group(1)) if m else None


def select_archive_org_film(
    docs: list[dict],
    used_source_ids: set[str],
    *,
    min_year: int = DEFAULT_MIN_YEAR,
    max_year: int = DEFAULT_MAX_YEAR,
) -> dict | None:
    """Pick the first unqueued public-domain-era film from Archive.org docs that passes `film_rules`."""
    for doc in docs:
        ident = str(doc.get("identifier") or "").strip()
        if not ident or ident in used_source_ids:
            continue
        year = _parse_year(doc.get("year"))
        if not year_allowed(year, min_year, max_year):
            continue
        collections = doc.get("collection")
        if collections is not None:
            cols = {str(c) for c in (collections if isinstance(collections, list) else [collections])}
            if not cols & set(ALLOWED_ARCHIVE_COLLECTIONS):
                continue
        if blocked_reason(ident, doc.get("title"), doc.get("subject"), doc.get("description"), doc.get("creator")):
            continue
        title = str(doc.get("title") or ident).strip()
        return {
            "id": ident,
            "title": title,
            "year": year,
            "url": f"https://archive.org/details/{ident}",
        }
    return None


def _pick_archive_files(metadata: dict) -> tuple[str | None, str | None]:
    """Return (mp4_filename, subtitle_filename) from Archive.org item metadata."""
    files = metadata.get("files") or []
    mp4s: list[tuple[int, str]] = []
    subs: list[str] = []
    for f in files:
        name = str(f.get("name") or "")
        low = name.lower()
        if low.endswith(".srt") or low.endswith(".vtt"):
            subs.append(name)
        elif low.endswith(".mp4") and not low.endswith(".ia.mp4"):
            size = int(f.get("size") or 0)
            # Prefer moderately sized H.264 MP4s (fast CI download, great 9:16 quality)
            mp4s.append((size, name))
    if not mp4s:
        for f in files:
            name = str(f.get("name") or "")
            if name.lower().endswith(".mp4"):
                mp4s.append((int(f.get("size") or 0), name))
    mp4_name = None
    if mp4s:
        # Prefer smallest file >= 20 MB so CI downloads finish quickly; fallback to smallest overall
        reasonable = [m for m in mp4s if 20_000_000 <= m[0] <= 1_500_000_000]
        pool = reasonable or mp4s
        pool.sort(key=lambda x: x[0])
        mp4_name = pool[0][1]
    sub_name = sorted(subs, key=lambda n: (0 if n.lower().endswith(".srt") else 1, n))[0] if subs else None
    return mp4_name, sub_name


async def search_archive_org_film(
    query: str,
    used_source_ids: set[str],
    *,
    max_results: int = 100,
    min_year: int = DEFAULT_MIN_YEAR,
    max_year: int = DEFAULT_MAX_YEAR,
) -> dict:
    """Search Internet Archive's curated `feature_films` collection for a public-domain-era English film."""
    min_year, max_year = clamp_year_window(min_year, max_year)
    # Strip generic noise words from default YouTube query so Archive.org matches widely
    clean_terms = [
        w for w in re.findall(r"[A-Za-z0-9]+", query.lower())
        if w not in {"full", "movie", "english", "public", "domain", "film", "films", "youtube"}
    ]
    base_q = (
        f"collection:({' OR '.join(ALLOWED_ARCHIVE_COLLECTIONS)}) AND mediatype:(movies) "
        f"AND language:(eng OR english) AND year:[{int(min_year)} TO {int(max_year)}]"
    )
    if clean_terms:
        extra = " ".join(clean_terms[:5])
        full_q = f"({base_q}) AND ({extra})"
    else:
        full_q = base_q

    params = {
        "q": full_q,
        "fl[]": ["identifier", "title", "year", "downloads", "collection", "subject", "creator"],
        "sort[]": "week desc",
        "rows": str(max_results),
        "page": "1",
        "output": "json",
    }
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        resp = await client.get(ARCHIVE_SEARCH_URL, params=params)
        resp.raise_for_status()
        docs = (resp.json().get("response") or {}).get("docs") or []
    chosen = select_archive_org_film(docs, used_source_ids, min_year=min_year, max_year=max_year)
    if not chosen:
        raise RuntimeError(
            f"No unqueued Archive.org English film ({min_year}-{max_year}) found for query {query!r} "
            f"(checked {len(docs)} result(s))."
        )
    return chosen


def _extract_archive_id(url: str) -> str | None:
    parsed = urlparse(url)
    if "archive.org" not in parsed.netloc.lower():
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("details", "download"):
        return parts[1]
    return None


async def _download_stream(url: str, dest: Path) -> None:
    async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=30.0), follow_redirects=True) as client:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with dest.open("wb") as fh:
                async for chunk in resp.aiter_bytes(chunk_size=1 << 20):
                    fh.write(chunk)


def _parse_length(raw: object) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    try:
        if ":" in text:
            secs = 0.0
            for part in text.split(":"):
                secs = secs * 60 + float(part)
            return secs
        return float(text)
    except ValueError:
        return None


def check_archive_item(
    ident: str,
    meta: dict,
    mp4_name: str | None,
    *,
    auto_discovered: bool,
    min_year: int = DEFAULT_MIN_YEAR,
    max_year: int = DEFAULT_MAX_YEAR,
) -> None:
    """Raise `FilmRejectedError` when the item's full metadata breaks the copyright-safety rules."""
    md = meta.get("metadata") or {}
    reason = blocked_reason(ident, md.get("title"), md.get("subject"), md.get("description"), md.get("creator"), mp4_name)
    if reason:
        raise FilmRejectedError(f"Archive.org item '{ident}' rejected: {reason}.")
    if auto_discovered:
        cols = md.get("collection") or []
        cols = {str(c) for c in (cols if isinstance(cols, list) else [cols])}
        if not cols & set(ALLOWED_ARCHIVE_COLLECTIONS):
            raise FilmRejectedError(f"Archive.org item '{ident}' rejected: not in {ALLOWED_ARCHIVE_COLLECTIONS} (collections: {sorted(cols)}).")
        year = _parse_year(md.get("year") or md.get("date"))
        if not year_allowed(year, min_year, max_year):
            raise FilmRejectedError(f"Archive.org item '{ident}' rejected: year {year} outside {min_year}-{max_year}.")
    if mp4_name:
        for f in meta.get("files") or []:
            if f.get("name") == mp4_name:
                length = _parse_length(f.get("length"))
                if length is not None and length < MIN_FILM_DURATION_S:
                    raise FilmRejectedError(
                        f"Archive.org item '{ident}' rejected: {length:.0f}s is shorter than a film ({MIN_FILM_DURATION_S:.0f}s)."
                    )


async def fetch_archive_org_item(
    ident: str,
    source_dir: Path,
    *,
    auto_discovered: bool = False,
    min_year: int = DEFAULT_MIN_YEAR,
    max_year: int = DEFAULT_MAX_YEAR,
) -> tuple[Path, Path | None, str]:
    """Check an Archive.org item against `film_rules`, then download its MP4 (and optional SRT/VTT)."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        resp = await client.get(f"{ARCHIVE_META_URL}/{quote(ident)}")
        resp.raise_for_status()
        meta = resp.json()
    mp4_name, sub_name = _pick_archive_files(meta)
    if not mp4_name:
        raise FilmRejectedError(f"Archive.org item '{ident}' has no downloadable MP4 file.")
    check_archive_item(ident, meta, mp4_name, auto_discovered=auto_discovered, min_year=min_year, max_year=max_year)
    title = str((meta.get("metadata") or {}).get("title") or ident)
    video_dest = source_dir / "film.mp4"
    mp4_url = f"https://archive.org/download/{quote(ident)}/{quote(mp4_name)}"
    await _download_stream(mp4_url, video_dest)

    sub_dest: Path | None = None
    if sub_name:
        cand_dest = source_dir / Path(sub_name).name
        sub_url = f"https://archive.org/download/{quote(ident)}/{quote(sub_name)}"
        try:
            await _download_stream(sub_url, cand_dest)
            sub_dest = cand_dest
        except Exception:  # noqa: BLE001 - subtitles are optional
            sub_dest = None
    return video_dest, sub_dest, title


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
        req_min, req_max = ctx.params.get("min_year"), ctx.params.get("max_year")
        min_year, max_year = clamp_year_window(req_min, req_max)
        if (req_min and int(req_min) != min_year) or (req_max and int(req_max) != max_year):
            ctx.log(
                f"Requested years {req_min}-{req_max} are outside the public-domain window; "
                f"using {min_year}-{max_year} (see moderator/tools/film_rules.py).",
                "warning",
            )
        allow_yt_search = str(ctx.params.get("allow_youtube_search") or "").strip().lower() in ("1", "true", "yes")

        source_dir = ctx.path("source")
        source_dir.mkdir(parents=True, exist_ok=True)
        prefetched: tuple[Path, Path | None, str, str] | None = None

        discovered_from_query: str | None = None
        resume_from_s = 0.0
        if not source:
            active = get_active_film()
            if active:
                reason = blocked_reason(active.get("title"), active.get("source_id"), active.get("source"))
                if reason:
                    abandon_active_film(reason)
                    ctx.log(f"Dropping active film '{active.get('title')}' ({reason}); searching a new one.", "warning")
                    active = None
            if active:
                source = str(active["source"])
                resume_from_s = float(active.get("next_start_s") or 0.0)
                ctx.log(
                    f"Continuing active film '{active.get('title', active.get('source_id'))}' "
                    f"from {resume_from_s:.1f}s / {float(active.get('duration_s') or 0.0):.1f}s "
                    "(finish splitting before searching a new film)."
                )
            else:
                used_ids = get_completed_source_ids() | {
                    str(r.get("source_id")) for r in load_queue(DEFAULT_QUEUE_PATH) if r.get("source_id")
                }
                ctx.log(
                    f"No active unfinished film; searching Internet Archive {ALLOWED_ARCHIVE_COLLECTIONS} "
                    f"for an English film from {min_year}-{max_year}: {query!r}..."
                )
                ctx.progress(5)
                arch_err: Exception | None = None
                for _ in range(MAX_SEARCH_ATTEMPTS):
                    try:
                        chosen = await search_archive_org_film(query, used_ids, min_year=min_year, max_year=max_year)
                    except Exception as err:  # noqa: BLE001
                        arch_err = err
                        break
                    ctx.log(f"Candidate Archive.org film: {chosen['title']} ({chosen.get('year')}) ({chosen['url']})")
                    ctx.progress(10)
                    try:
                        video_p, sub_p, title_p = await fetch_archive_org_item(
                            chosen["id"], source_dir, auto_discovered=True, min_year=min_year, max_year=max_year,
                        )
                    except FilmRejectedError as rej:
                        ctx.log(str(rej), "warning")
                        used_ids.add(chosen["id"])
                        arch_err = rej
                        continue
                    source = chosen["url"]
                    discovered_from_query = query
                    prefetched = (video_p, sub_p, title_p, chosen["id"])
                    ctx.log(f"Selected Archive.org film: {title_p} ({chosen.get('year')}) ({source})")
                    break
                if not source:
                    if not allow_yt_search:
                        raise RuntimeError(
                            f"No safe Archive.org film found ({arch_err}). YouTube search fallback is disabled "
                            "because arbitrary YouTube uploads are not reliably licensed; pass an explicit "
                            "`source` you have rights to, or `-p allow_youtube_search=true` to opt in."
                        ) from arch_err
                    ctx.log(f"Archive.org search failed ({arch_err}); falling back to YouTube yt-dlp search (opt-in)...", "warning")
                    ytdlp = shutil.which("yt-dlp")
                    if not ytdlp:
                        raise RuntimeError(
                            "Archive.org search failed and yt-dlp is not installed on PATH."
                        ) from arch_err
                    chosen = await search_english_film(ytdlp, query, ctx.run_dir, used_ids)
                    source = chosen["url"]
                    discovered_from_query = query
                    ctx.log(f"Selected new YouTube film: {chosen['title']} ({source})")
        else:
            active = get_active_film()
            if active and (active.get("source") == source or active.get("source_id") in (_extract_yt_id(source), _extract_archive_id(source))):
                resume_from_s = float(active.get("next_start_s") or 0.0)
                ctx.log(f"Resuming specified active film from {resume_from_s:.1f}s.")

        ctx.set_inputs(source=source, query=discovered_from_query or raw_query, lang=lang)

        video_path: Path | None = None
        sub_path: Path | None = None
        title = ""
        source_id = ""

        archive_id = _extract_archive_id(source) if _is_url(source) else None
        if prefetched:
            video_path, sub_path, title, source_id = prefetched
            ctx.progress(75)
        elif archive_id:
            ctx.log(f"Downloading public-domain film '{archive_id}' from Internet Archive...")
            ctx.progress(10)
            video_path, sub_path, title = await fetch_archive_org_item(archive_id, source_dir)
            source_id = archive_id
            ctx.progress(75)
        elif _is_url(source):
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
            cookie_file: Path | None = None
            raw_cookies = os.environ.get("YOUTUBE_COOKIES", "").strip()
            if raw_cookies:
                cookie_file = source_dir / "yt_cookies.txt"
                cookie_file.write_text(raw_cookies + "\n", encoding="utf-8")
                extra_args = ["--cookies", str(cookie_file), *extra_args]
            try:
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
            finally:
                if cookie_file is not None:
                    cookie_file.unlink(missing_ok=True)

            mp4s = sorted(source_dir.glob("film*.mp4"))
            if not mp4s:
                others = sorted(p for p in source_dir.glob("film.*") if p.suffix.lower() in {".mkv", ".webm", ".mov"})
                if not others:
                    raise RuntimeError("yt-dlp finished but no video file was found in the run folder.")
                video_path = others[0]
            else:
                video_path = mp4s[0]

            info_files = sorted(source_dir.glob("*.info.json"))
            info: dict = {}
            if info_files:
                try:
                    info = json.loads(info_files[0].read_text(encoding="utf-8"))
                    title = str(info.get("title") or "")
                    source_id = str(info.get("id") or "")
                except Exception:  # noqa: BLE001
                    pass
            reason = blocked_reason(
                title, info.get("description"), info.get("tags"), info.get("categories"),
                info.get("channel"), info.get("uploader"),
            )
            if reason:
                raise FilmRejectedError(f"YouTube video {source} rejected: {reason}.")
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
        if discovered_from_query and duration_s < MIN_FILM_DURATION_S:
            raise FilmRejectedError(
                f"'{title or source}' is only {duration_s:.0f}s long; auto-discovered films must be >= {MIN_FILM_DURATION_S:.0f}s."
            )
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
