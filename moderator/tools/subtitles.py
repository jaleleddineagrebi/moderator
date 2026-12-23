"""SRT/VTT subtitle parsing, rebasing, and ASS/overlay generation for film-to-Shorts clips."""

from __future__ import annotations

import html
import re
from pathlib import Path

from .text import ASS_FONTS, _ass_escape, _ass_time, font, draw_block, RTL

_TIME_RE = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")
_CUE_LINE_RE = re.compile(r"^\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})")
_TAG_RE = re.compile(r"<[^>]+>")


def _parse_ts(raw: str) -> float:
    m = _TIME_RE.search(raw)
    if not m:
        return 0.0
    h = int(m.group(1) or 0)
    mn = int(m.group(2))
    s = int(m.group(3))
    ms = int(m.group(4).ljust(3, "0"))
    return round(h * 3600 + mn * 60 + s + ms / 1000.0, 3)


def _clean_text(raw: str) -> str:
    txt = html.unescape(_TAG_RE.sub("", raw))
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def parse_subtitles(content: str) -> list[dict]:
    """Parse SRT or WebVTT content into clean, deduplicated [{start, end, text}] segments."""
    text = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    segments: list[dict] = []
    i = 0
    while i < len(lines):
        m = _CUE_LINE_RE.match(lines[i])
        if not m:
            i += 1
            continue
        start = _parse_ts(m.group(1))
        end = _parse_ts(m.group(2))
        i += 1
        cue_lines: list[str] = []
        while i < len(lines) and lines[i].strip() != "":
            cleaned = _clean_text(lines[i])
            if cleaned:
                cue_lines.append(cleaned)
            i += 1
        if end <= start or not cue_lines:
            continue
        cue_text = " ".join(cue_lines)
        # Skip rolling VTT auto-caption duplicates that repeat the previous cue verbatim
        if segments and cue_text == segments[-1]["text"] and start <= segments[-1]["end"] + 0.5:
            segments[-1]["end"] = max(segments[-1]["end"], end)
            continue
        # If YouTube VTT rolls line 1 + line 2 where line 1 matches the previous segment tail, trim the overlap
        if segments and cue_lines and len(cue_lines) > 1 and cue_lines[0] == segments[-1]["text"]:
            cue_text = " ".join(cue_lines[1:]).strip()
            if not cue_text:
                continue
        segments.append({"start": start, "end": end, "text": cue_text})
    return segments


def parse_subtitle_file(path: Path) -> list[dict]:
    return parse_subtitles(path.read_text(encoding="utf-8", errors="replace"))


def rebase_segments(segments: list[dict], start_s: float, end_s: float) -> list[dict]:
    """Slice segments overlapping [start_s, end_s] and shift timestamps so the clip starts at 0.0."""
    out: list[dict] = []
    for seg in segments:
        s = float(seg["start"])
        e = float(seg["end"])
        if e <= start_s or s >= end_s:
            continue
        rel_s = round(max(0.0, s - start_s), 3)
        rel_e = round(min(end_s - start_s, e - start_s), 3)
        txt = str(seg.get("text", "")).strip()
        if rel_e > rel_s and txt:
            out.append({"start": rel_s, "end": rel_e, "text": txt})
    return out


def subtitle_pauses(segments: list[dict], min_gap_s: float = 0.25) -> list[float]:
    """Collect candidate dialogue boundary timestamps (segment ends and starts with pauses)."""
    pts: set[float] = set()
    for i, seg in enumerate(segments):
        pts.add(round(float(seg["start"]), 3))
        pts.add(round(float(seg["end"]), 3))
        if i + 1 < len(segments):
            gap = float(segments[i + 1]["start"]) - float(seg["end"])
            if gap >= min_gap_s:
                pts.add(round((float(seg["end"]) + float(segments[i + 1]["start"])) / 2.0, 3))
    return sorted(pts)


def chunk_segment_text(text: str, start: float, end: float, max_words: int = 7) -> list[dict]:
    """Split a long subtitle cue proportionally into readable short phrases."""
    words = text.split()
    if len(words) <= max_words or end <= start:
        return [{"start": start, "end": end, "text": text}]
    chunks = [words[i:i + max_words] for i in range(0, len(words), max_words)]
    total_words = len(words)
    dur = end - start
    out: list[dict] = []
    cursor = start
    for idx, ch in enumerate(chunks):
        piece_dur = dur * (len(ch) / total_words)
        piece_end = end if idx == len(chunks) - 1 else round(cursor + piece_dur, 3)
        out.append({"start": round(cursor, 3), "end": max(piece_end, round(cursor + 0.3, 3)), "text": " ".join(ch)})
        cursor = piece_end
    return out


def write_film_ass(
    path: Path,
    segments: list[dict],
    *,
    part_label: str = "",
    duration_s: float = 45.0,
    lang: str = "en",
    size: tuple[int, int] = (1080, 1920),
) -> None:
    """Write ASS captions styled for a 9:16 blurred-background film clip (libass)."""
    fam = ASS_FONTS.get(lang, ASS_FONTS["en"])
    res_x, res_y = size
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {res_x}
PlayResY: {res_y}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{fam},62,&H00FFFFFF,&H00FFFFFF,&H00000000,&H99000000,1,0,0,0,100,100,0,0,1,6,2,2,64,64,330,1
Style: PartTag,{fam},50,&H0000E5FF,&H0000E5FF,&H00000000,&H80000000,1,0,0,0,100,100,2,0,1,5,2,8,64,64,210,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    if part_label:
        events.append(
            f"Dialogue: 1,{_ass_time(0.0)},{_ass_time(duration_s)},PartTag,,0,0,0,,{{\\fad(120,120)}}{_ass_escape(part_label)}"
        )
    for seg in segments:
        for ch in chunk_segment_text(seg["text"], seg["start"], seg["end"]):
            events.append(
                f"Dialogue: 0,{_ass_time(ch['start'])},{_ass_time(ch['end'])},Caption,,0,0,0,,{_ass_escape(ch['text'])}"
            )
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def write_film_overlay_track(
    run_dir: Path,
    clip_key: str,
    segments: list[dict],
    *,
    part_label: str = "",
    duration_s: float = 45.0,
    lang: str = "en",
    size: tuple[int, int] = (1080, 1920),
) -> str:
    """Pillow PNG ffconcat fallback for ffmpeg builds without libass `subtitles` filter."""
    from PIL import Image

    res_x, res_y = size
    frames_dir = run_dir / f"film_cap_{clip_key}"
    frames_dir.mkdir(parents=True, exist_ok=True)

    chunks: list[dict] = []
    for seg in segments:
        chunks.extend(chunk_segment_text(seg["text"], seg["start"], seg["end"]))

    raw_pts = {0.0, round(max(duration_s, 0.1), 3)}
    for ch in chunks:
        raw_pts.add(round(min(max(float(ch["start"]), 0.0), duration_s), 3))
        raw_pts.add(round(min(max(float(ch["end"]), 0.0), duration_s), 3))
    pts = sorted(raw_pts)
    filtered = [pts[0]]
    for p in pts[1:]:
        if p - filtered[-1] >= 0.02:
            filtered.append(p)
    if len(filtered) < 2:
        filtered = [0.0, round(max(duration_s, 0.1), 3)]

    cache: dict[str, str] = {}

    def render_state(text: str) -> str:
        if text in cache:
            return cache[text]
        rel_png = f"film_cap_{clip_key}/ov_{len(cache):04d}.png"
        img = Image.new("RGBA", (res_x, res_y), (0, 0, 0, 0))
        if part_label:
            draw_block(
                img, part_label, lang, size=50, y_center=235, max_width=res_x - 140,
                fill=(255, 229, 0, 255), stroke=(0, 0, 0, 255), stroke_width=5,
            )
        if text:
            draw_block(
                img, text, lang, size=56, y_center=res_y - 360, max_width=res_x - 140,
                fill=(255, 255, 255, 255), stroke=(0, 0, 0, 255), stroke_width=6,
            )
        img.save(run_dir / rel_png)
        cache[text] = rel_png
        return rel_png

    lines = ["ffconcat version 1.0"]
    last_png = render_state("")
    for t0, t1 in zip(filtered[:-1], filtered[1:]):
        dur = max(round(t1 - t0, 3), 0.02)
        tm = (t0 + t1) / 2.0
        active = next((c["text"] for c in chunks if c["start"] <= tm <= c["end"]), "")
        png_rel = render_state(active)
        lines.append(f"file '{png_rel}'")
        lines.append(f"duration {dur:.3f}")
        last_png = png_rel
    lines.append(f"file '{last_png}'")
    concat_rel = f"film_cap_{clip_key}.ffconcat"
    (run_dir / concat_rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return concat_rel
