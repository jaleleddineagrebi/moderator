"""The viral scout: study Shorts that went viral on other channels, then make an ORIGINAL remake (never a copy)."""

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from moderator import ROOT
from moderator.engine import llm as llm_mod
from moderator.engine.orchestrator import Orchestrator
from moderator.engine.registry import Registry
from moderator.engine.state import StateStore, new_state
from moderator.tools import ffmpeg, history, stock, tts as tts_mod, youtube
from moderator.tools.pillars import active_pillar

NOW = datetime(2026, 12, 4, tzinfo=timezone.utc)


def _video(vid, channel, views, seconds=40, days_old=5, title="A title"):
    pub = datetime(2026, 11, 29, tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    return {"id": vid, "snippet": {"title": title, "channelId": channel, "channelTitle": channel.upper(), "publishedAt": pub,
                                   "description": "d" * 600, "tags": list("abcdefghij")},
            "statistics": {"viewCount": str(views)}, "contentDetails": {"duration": f"PT{seconds}S"}}


def test_rank_viral_prefers_small_channels_that_blew_up():
    videos = [
        _video("big_normal", "bigch", 2_000_000),     # 2M views on a 5M channel: normal
        _video("small_viral", "smallch", 300_000),    # 300k views on a 20k channel: an outlier
        _video("too_few", "smallch", 4_000),          # under the minimum
        _video("not_a_short", "smallch", 900_000, seconds=200),
        _video("ours", "ownch", 900_000),
    ]
    subs = {"bigch": 5_000_000, "smallch": 20_000, "ownch": 10}
    ranked = youtube.rank_viral(videos, subs, now=NOW, exclude_channel="ownch")
    assert [r["id"] for r in ranked] == ["small_viral", "big_normal"]
    assert ranked[0]["outlier"] == 15.0 and ranked[0]["url"].endswith("/shorts/small_viral")
    assert len(ranked[0]["description"]) == 400 and len(ranked[0]["tags"]) == 8


def test_active_pillar_rotates_and_respects_overrides():
    params = {"viral_pillars": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}, {"id": "c", "name": "C"}]}
    assert [active_pillar(params, None, n)["id"] for n in range(4)] == ["a", "b", "c", "a"]
    assert active_pillar({**params, "pillar": "B"}, None, 0)["id"] == "b"
    assert active_pillar(params, "a topic", 0) is None and active_pillar({}, None, 0) is None


def test_scout_to_remake_flow_end_to_end(tmp_path, monkeypatch):
    from agents.viral_scout import handler as scout_mod

    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(history, "PATH", tmp_path / "topics.jsonl")
    monkeypatch.setattr(scout_mod, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(stock, "available", lambda: {"pexels": False, "pixabay": False})
    monkeypatch.setattr(youtube, "available", lambda: True)
    searches = []

    async def fake_viral(query, language, **kw):
        searches.append(query)
        return [{"id": vid, "title": f"Viral {vid}", "channel": "SmallCh", "channel_id": "x", "subscribers": 20000, "views": 300000,
                 "views_per_day": 60000.0, "outlier": 15.0, "seconds": 40, "published": "2026-11-29", "description": "desc",
                 "tags": ["t"], "url": f"https://www.youtube.com/shorts/{vid}"} for vid in ("vid_AAAAAAA", "vid_BBBBBBB")]

    async def must_not_be_called(*a, **k):
        raise AssertionError("the old generic Shorts search must not run when references exist")

    monkeypatch.setattr(youtube, "viral_shorts", fake_viral)
    monkeypatch.setattr(youtube, "top_recent_shorts", must_not_be_called)
    prompts: dict[str, str] = {}

    class FakeGemini:
        def __init__(self, ctx, cfg):
            self.ctx = ctx

        async def ask(self, prompt, *, system=None, schema=None, tools=None, model=None, complexity=None, images=None):
            props = (schema or {}).get("properties", {})
            if "references" in props:
                prompts["scout"] = prompt
                return {"references": [
                    {"video_id": "vid_AAAAAAA", "topic": "7 illusion", "hook_pattern": "live test on the viewer",
                     "structure": ["challenge", "pause", "reveal", "why", "cta"], "why_it_works": "15x its channel size",
                     "original_angle": "use a colour instead", "must_avoid": "their wording"},
                    {"video_id": "INVENTED_BY_MODEL", "topic": "x", "hook_pattern": "x", "structure": ["x"], "why_it_works": "x",
                     "original_angle": "x", "must_avoid": "x"}]}
            if "ideas" in props:
                prompts["research"] = prompt
                ideas = [{"id": f"idea_{k}", "title": f"Colour test {k}", "angle": "Pick a colour.", "hook": {"en": "Pick a colour now."},
                          "keywords": ["test"], "reason": "outlier", "sources": ["https://example.com"]} for k in range(1, 4)]
                ideas[0].update(inspired_by="vid_AAAAAAA", blueprint="challenge, pause, reveal, why, cta")
                return {"ideas": ideas}
            if "scenes" in props:
                prompts["script"] = prompt
                line = ("Have you ever tripped in public and felt every eye lock onto you immediately "
                        "when in reality almost nobody in the room even noticed you at all.")
                scenes = [{"vo": {"en": "Nobody remembers your most embarrassing moment." if i == 0 else line}, "on_screen": {"en": f"BEAT {i + 1}"},
                           "visual": {"description": "crowded street", "search_terms": ["crowd walking"], "prefer": "video"}} for i in range(5)]
                return {"title": "The Colour Test", "scenes": scenes}
            if "en" in props:
                return {"en": {"title": "Pick A Colour", "description": "Test.\nMore.", "hashtags": ["#Psychology"], "tags": ["test"],
                               "thumbnail_text": "PICK ONE"}}
            if "issues" in props:
                return {"issues": []}
            if "violations" in props:
                return {"violations": []}
            return ""

        async def generate_image(self, prompt, dest, *, aspect_ratio="9:16", size=(1080, 1920), model=None):
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", size or (1080, 1920), (30, 50, 90)).save(dest)
            return "fake-image-model"

    monkeypatch.setattr(llm_mod, "create_llm", lambda ctx, cfg: FakeGemini(ctx, cfg))

    async def fake_still(src, dst, cwd, seconds=8, zoom_in=True, size=None):
        Path(dst).write_bytes(b"fake-mp4")

    async def fake_frame(src, dst, cwd, at=1.0):
        Image.new("RGB", (540, 960), (40, 60, 90)).save(dst)

    async def fake_run(args, cwd, timeout=900):
        out = Path(cwd) / args[-1]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"fake-media-output")
        return ""

    async def fake_duration(path):
        return 2.4 if "scene_01" in str(path) else (48.0 if "voiceover" in str(path) else 10.0)

    async def fake_probe(path):
        return {"format": {"duration": "49.5"}, "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920}, {"codec_type": "audio", "codec_name": "aac"}]}

    async def fake_loudness(path, cwd):
        return {"lufs": -14.1, "true_peak_db": -1.4}

    async def fake_synth(txt, voice, out, rate="+0%"):
        Path(out).write_bytes(b"fake-mp3")
        return []

    monkeypatch.setattr(ffmpeg, "still_to_clip", fake_still)
    monkeypatch.setattr(ffmpeg, "frame_at", fake_frame)
    monkeypatch.setattr(ffmpeg, "run", fake_run)
    monkeypatch.setattr(ffmpeg, "duration", fake_duration)
    monkeypatch.setattr(ffmpeg, "probe", fake_probe)
    monkeypatch.setattr(ffmpeg, "loudness", fake_loudness)
    monkeypatch.setattr(tts_mod, "synthesize", fake_synth)

    registry = Registry(ROOT, {})
    wf = registry.workflow("youtube_short")
    assert [s.id for s in wf.steps][:2] == ["scout", "research"]
    wf.settings["retry_backoff_s"] = 0.0
    params = {**wf.params, "niche": "Psychology", "languages": ["en"], "auto_approve": ["A", "B"]}
    agents = {s.agent: registry.specs[s.agent].public() for s in wf.steps}
    run_dir = tmp_path / "runs" / "scout_test"
    store = StateStore.create(run_dir, new_state("scout_test", wf, params, agents))
    outcome = asyncio.run(asyncio.wait_for(Orchestrator(store, wf, registry).run(headless=True), 60))
    assert outcome == "waiting", store.data["steps"]

    refs = json.loads((run_dir / "references.json").read_text(encoding="utf-8"))["references"]
    assert [r["video_id"] for r in refs] == ["vid_AAAAAAA"]  # an id the model invented is dropped
    assert refs[0]["views"] == 300000 and refs[0]["url"].endswith("vid_AAAAAAA")
    assert "never quote" in prompts["scout"].lower() and "Never quote or paraphrase" in prompts["scout"]
    assert "PROVEN VIRAL SHORTS FROM OTHER CHANNELS" in prompts["research"] and "REMAKE RULE" in prompts["research"]
    assert "REFERENCE BLUEPRINT" in prompts["script"] and "challenge, pause, reveal, why, cta" in prompts["script"]
    assert "EVERY sentence must be your own words" in prompts["script"]
    rows = history.recent(path=tmp_path / "topics.jsonl")
    assert rows[-1].get("reference") == "vid_AAAAAAA"  # remembered, so it is not remade twice
    assert len(searches) == 1

    # the search result is cached for the day: a second run does not spend quota again
    searches.clear()
    run_dir2 = tmp_path / "runs" / "scout_test2"
    store2 = StateStore.create(run_dir2, new_state("scout_test2", wf, params, agents))
    asyncio.run(asyncio.wait_for(Orchestrator(store2, wf, registry).run(headless=True), 60))
    assert searches == []
    refs2 = json.loads((run_dir2 / "references.json").read_text(encoding="utf-8"))["references"]
    assert refs2 == []  # vid_AAAAAAA was used by the first run; vid_BBBBBBB was not picked by the model
