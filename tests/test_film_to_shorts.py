"""Offline unit tests for the `film_to_shorts` workflow, sequence splitting, subtitles, and queue uploader."""

from __future__ import annotations

from pathlib import Path

from agents.sequence_splitter.handler import snap_timestamp, validate_and_snap_sequences
from moderator import ROOT
from moderator.config import load_config
from moderator.engine.registry import Registry
from moderator.tools import film_queue, youtube_upload
from moderator.tools.subtitles import parse_subtitles, rebase_segments, subtitle_pauses


def test_parse_srt_and_vtt_rolling_dedup_and_rebase():
    vtt = """WEBVTT

00:00:01.000 --> 00:00:03.500
<c>Hello</c> world.

00:00:03.500 --> 00:00:06.000
Hello world.

00:00:07.200 --> 00:00:11.000
Second line of dialogue.
"""
    segs = parse_subtitles(vtt)
    assert len(segs) == 2
    assert segs[0] == {"start": 1.0, "end": 6.0, "text": "Hello world."}
    assert segs[1]["text"] == "Second line of dialogue."

    srt = """1
00:00:40,000 --> 00:00:44,500
Clip start line

2
00:00:45,000 --> 00:00:50,000
Clip middle line
"""
    srt_segs = parse_subtitles(srt)
    rebased = rebase_segments(srt_segs, 42.0, 48.0)
    assert rebased == [
        {"start": 0.0, "end": 2.5, "text": "Clip start line"},
        {"start": 3.0, "end": 6.0, "text": "Clip middle line"},
    ]

    pauses = subtitle_pauses(segs)
    assert 6.6 in pauses  # midpoint of gap between 6.0s and 7.2s


def test_snap_timestamp_and_sequence_validation():
    assert snap_timestamp(44.6, [10.0, 45.2, 90.0], max_delta=2.0) == 45.2
    assert snap_timestamp(44.6, [10.0, 50.0], max_delta=2.0) == 44.6

    raw = [
        # Valid, snaps start 10.4 -> 10.0 and end 54.5 -> 55.0 (45.0s)
        {"start_s": 10.4, "end_s": 54.5, "title": "Part One", "description": "d", "hashtags": ["#film"], "tags": ["t"], "hook_summary": "h"},
        # Too short (20s) -> rejected
        {"start_s": 60.0, "end_s": 80.0, "title": "Too Short"},
        # Too long (75s) -> rejected
        {"start_s": 60.0, "end_s": 135.0, "title": "Too Long"},
        # Out of bounds -> rejected
        {"start_s": 190.0, "end_s": 240.0, "title": "Past End"},
        # Overlaps Part One (50.0 < 55.0) -> rejected
        {"start_s": 50.0, "end_s": 95.0, "title": "Overlaps"},
        # Valid non-overlapping clip 2 (100.0 -> 146.0 = 46.0s)
        {"start_s": 99.6, "end_s": 146.3, "title": "Part Two", "description": "d2", "hashtags": [], "tags": [], "hook_summary": "h2"},
    ]
    accepted = validate_and_snap_sequences(
        raw,
        duration_s=200.0,
        scene_times=[10.0, 55.0, 100.0, 146.0],
        segments=[],
        min_s=35.0,
        max_s=58.0,
    )
    assert [c["title"] for c in accepted] == ["Part One", "Part Two"]
    assert [c["part"] for c in accepted] == [1, 2]
    assert accepted[0]["start_s"] == 10.0
    assert accepted[0]["end_s"] == 55.0
    assert accepted[0]["duration_s"] == 45.0
    assert "#Shorts" in accepted[0]["hashtags"]
    assert accepted[1]["start_s"] == 100.0
    assert accepted[1]["end_s"] == 146.0


def test_queue_deduplication_dry_run_and_limit_stop(tmp_path: Path, monkeypatch):
    qpath = tmp_path / "film_queue.jsonl"
    v1 = tmp_path / "p1.mp4"
    v2 = tmp_path / "p2.mp4"
    v3 = tmp_path / "p3.mp4"
    for v in (v1, v2, v3):
        v.write_bytes(b"mp4")

    clips = [
        {"clip_id": "abc_p01_0_45", "source_id": "abc", "part": 1, "start_s": 0.0, "end_s": 45.0, "duration_s": 45.0,
         "video_path": str(v1), "metadata": {"title": "Part 1", "description": "", "hashtags": ["#Shorts"], "tags": []}},
        {"clip_id": "abc_p02_45_90", "source_id": "abc", "part": 2, "start_s": 45.0, "end_s": 90.0, "duration_s": 45.0,
         "video_path": str(v2), "metadata": {"title": "Part 2", "description": "", "hashtags": ["#Shorts"], "tags": []}},
        {"clip_id": "abc_p03_90_135", "source_id": "abc", "part": 3, "start_s": 90.0, "end_s": 135.0, "duration_s": 45.0,
         "video_path": str(v3), "metadata": {"title": "Part 3", "description": "", "hashtags": ["#Shorts"], "tags": []}},
    ]

    added, skipped = film_queue.enqueue_clips(clips, path=qpath)
    assert (added, skipped) == (3, 0)
    # Re-enqueuing duplicates skips all 3
    added2, skipped2 = film_queue.enqueue_clips(clips, path=qpath)
    assert (added2, skipped2) == (0, 3)

    # Dry run previews without calling YouTube API
    dry = film_queue.upload_queue(limit=2, privacy="private", dry_run=True, path=qpath)
    assert dry["dry_run"] is True
    assert [c["clip_id"] for c in dry["would_upload"]] == ["abc_p01_0_45", "abc_p02_45_90"]
    assert dry["pending_total"] == 3

    # Simulate 1st upload succeeding, 2nd hitting UploadLimitExceededError -> 2nd and 3rd stay pending
    calls: list[str] = []

    def fake_upload(lang, video, meta, privacy, thumbnail=None):
        calls.append(meta["title"])
        if len(calls) == 2:
            raise youtube_upload.UploadLimitExceededError("daily limit hit")
        return {"id": "vid1", "url": "https://youtube.com/shorts/vid1", "privacy": privacy, "channel": "Test"}

    monkeypatch.setattr(youtube_upload, "upload", fake_upload)
    res = film_queue.upload_queue(limit=6, privacy="private", path=qpath)
    assert len(res["uploaded"]) == 1
    assert res["uploaded"][0]["clip_id"] == "abc_p01_0_45"
    assert res["stopped_reason"] == "daily limit hit"
    assert res["pending_total"] == 2

    rows = film_queue.load_queue(qpath)
    assert [r["status"] for r in rows] == ["uploaded", "pending", "pending"]
    assert rows[0]["youtube_url"] == "https://youtube.com/shorts/vid1"
    assert rows[0]["uploaded_at"] is not None


def test_film_to_shorts_workflow_discovery():
    registry = Registry(ROOT, load_config(ROOT))
    assert "film_to_shorts" in registry.workflows()
    wf = registry.workflow("film_to_shorts")
    assert [s.id for s in wf.steps] == ["fetch", "split", "render", "enqueue"]
    for agent_name in ("film_fetcher", "sequence_splitter", "clip_renderer", "queue_enqueue"):
        assert agent_name in registry.specs


def test_select_film_candidate_skips_used_live_and_short():
    from agents.film_fetcher.handler import select_film_candidate

    candidates = [
        {"id": "already1", "title": "Already Queued", "duration": 3600},
        {"id": "short1", "title": "Too Short Clip", "duration": 180},
        {"id": "live1", "title": "Live Stream", "duration": 5000, "is_live": True},
        {"id": "good1", "title": "Classic Film (1940)", "duration": 4200, "url": "https://www.youtube.com/watch?v=good1"},
    ]
    picked = select_film_candidate(candidates, used_source_ids={"already1"})
    assert picked is not None
    assert picked["id"] == "good1"
    assert picked["url"] == "https://www.youtube.com/watch?v=good1"
    assert select_film_candidate(candidates, used_source_ids={"already1", "good1"}) is None


def test_active_film_resume_and_completion(tmp_path: Path):
    state_path = tmp_path / "film_state.json"
    assert film_queue.get_active_film(state_path) is None

    # After batch 1 (0 -> 270s of a 300s film? 30s left < 35s completes it; use 400s first)
    st1 = film_queue.record_film_progress(
        source_id="filmA",
        source="https://www.youtube.com/watch?v=filmA",
        title="Film A",
        lang="en",
        duration_s=400.0,
        next_start_s=270.0,
        clips_added=6,
        min_duration_s=35.0,
        path=state_path,
    )
    assert st1["completed"] is False
    assert st1["remaining_s"] == 130.0
    af = film_queue.get_active_film(state_path)
    assert af is not None
    assert af["source_id"] == "filmA"
    assert af["next_start_s"] == 270.0
    assert af["clips_created"] == 6

    # Splitting sequences with resume_from_s=270.0 ignores earlier clips and continues Part numbering
    accepted = validate_and_snap_sequences(
        [
            {"start_s": 0.0, "end_s": 45.0, "title": "Old Early Clip"},
            {"start_s": 270.0, "end_s": 315.0, "title": "Part Seven"},
        ],
        duration_s=400.0,
        scene_times=[270.0, 315.0],
        segments=[],
        resume_from_s=270.0,
        start_part=7,
    )
    assert [c["title"] for c in accepted] == ["Part Seven"]
    assert [c["part"] for c in accepted] == [7]

    # Finish the film (remaining 20s < 35s) -> clears active_film and records completed ID
    st2 = film_queue.record_film_progress(
        source_id="filmA",
        source="https://www.youtube.com/watch?v=filmA",
        title="Film A",
        lang="en",
        duration_s=400.0,
        next_start_s=380.0,
        clips_added=2,
        min_duration_s=35.0,
        path=state_path,
    )
    assert st2["completed"] is True
    assert st2["clips_created"] == 8
    assert film_queue.get_active_film(state_path) is None
    assert "filmA" in film_queue.get_completed_source_ids(state_path)


def test_archive_org_film_selection_and_file_picking():
    from agents.film_fetcher.handler import _pick_archive_files, select_archive_org_film

    docs = [
        {"identifier": "already_done", "title": "Already Done", "year": 1950},
        {"identifier": "lucia-yams", "title": "GTA 6 Leaked Footage", "year": 1955},
        {"identifier": "modern_film_2018", "title": "Modern Indie (2018)", "year": 2018},
        {"identifier": "no_year", "title": "Unknown Year"},
        {"identifier": "upload_1960", "title": "Some Upload", "year": 1960, "collection": ["opensource_movies"]},
        {"identifier": "old_classic_1963", "title": "Charade (1963)", "year": 1963, "collection": ["feature_films"]},
    ]
    picked = select_archive_org_film(docs, used_source_ids={"already_done"})
    assert picked == {
        "id": "old_classic_1963",
        "title": "Charade (1963)",
        "year": 1963,
        "url": "https://archive.org/details/old_classic_1963",
    }

    mp4, sub = _pick_archive_files({
        "files": [
            {"name": "charade_512kb.mp4", "size": "180000000"},
            {"name": "charade_hd.mp4", "size": "900000000"},
            {"name": "charade.en.srt", "size": "50000"},
        ]
    })
    assert mp4 == "charade_512kb.mp4"
    assert sub == "charade.en.srt"




def test_film_rules_block_games_trailers_leaks_and_rips():
    from moderator.tools.film_rules import blocked_reason, clamp_year_window

    for bad in (
        "GTA 6 Cyber Leak: First Look at Vice City",
        "lucia-yams gta_vi",
        "Grand Theft Auto VI official trailer",
        ["Rockstar Games", "open world"],
        "letters.-from.-iwo.-jima.-2006 DVDRip x264",
        "Fortnite gameplay walkthrough",
        "90-ml-2019-telugu-true-web-dl-1080p",
    ):
        assert blocked_reason(bad), bad
    for ok in ("Charade (1963)", "Night of the Living Dead", "His Girl Friday", "The Little Shop of Horrors", "Edited by"):
        assert blocked_reason(ok) is None, ok

    assert clamp_year_window(2000, None) == (1920, 1963)
    assert clamp_year_window(1930, 1950) == (1930, 1950)
    assert clamp_year_window(None, 2025) == (1920, 1963)


def test_check_archive_item_rejects_uploads_short_and_modern():
    import pytest

    from agents.film_fetcher.handler import FilmRejectedError, check_archive_item

    good = {
        "metadata": {"title": "Charade", "year": "1963", "collection": ["feature_films", "moviesandfilms"]},
        "files": [{"name": "charade.mp4", "length": "6800.5"}],
    }
    check_archive_item("charade", good, "charade.mp4", auto_discovered=True)

    gta = {
        "metadata": {"title": "lucia", "subject": ["GTA 6", "Vice City"], "collection": ["opensource_movies"]},
        "files": [{"name": "lucia.mp4", "length": "176.5"}],
    }
    with pytest.raises(FilmRejectedError):
        check_archive_item("lucia-yams", gta, "lucia.mp4", auto_discovered=False)

    upload = {"metadata": {"title": "Home Movie", "year": "1955", "collection": ["opensource_movies"]}, "files": []}
    with pytest.raises(FilmRejectedError):
        check_archive_item("home", upload, None, auto_discovered=True)

    modern = {"metadata": {"title": "Pulse", "year": "2001", "collection": ["feature_films"]}, "files": []}
    with pytest.raises(FilmRejectedError):
        check_archive_item("pulse", modern, None, auto_discovered=True)

    short = {
        "metadata": {"title": "Short", "year": "1950", "collection": ["feature_films"]},
        "files": [{"name": "s.mp4", "length": "03:10"}],
    }
    with pytest.raises(FilmRejectedError):
        check_archive_item("short", short, "s.mp4", auto_discovered=True)


def test_upload_queue_blocks_unsafe_clips(tmp_path: Path, monkeypatch):
    queue = tmp_path / "film_queue.jsonl"
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    film_queue.save_queue([
        {"clip_id": "gta_p01", "source_id": "lucia-yams", "part": 1, "start_s": 0, "end_s": 45, "duration_s": 45,
         "video_path": str(video), "metadata": {"title": "GTA 6 Leak", "tags": ["GTA 6"]}, "status": "pending"},
    ], queue)
    calls = []
    monkeypatch.setattr(youtube_upload, "upload", lambda *a, **k: calls.append(a) or {"url": "u", "privacy": "private", "channel": "c"})
    res = film_queue.upload_queue(limit=5, path=queue)
    assert calls == []
    assert res["uploaded"] == []
    assert film_queue.load_queue(queue)[0]["status"] == "blocked"


def test_abandon_active_film(tmp_path: Path):
    state_path = tmp_path / "film_state.json"
    film_queue.record_film_progress(
        source_id="bad", source="https://archive.org/details/bad", title="GTA 6", lang="en",
        duration_s=4000.0, next_start_s=270.0, clips_added=6, path=state_path,
    )
    film_queue.abandon_active_film("blocked", path=state_path)
    assert film_queue.get_active_film(state_path) is None
    assert "bad" in film_queue.get_completed_source_ids(state_path)
