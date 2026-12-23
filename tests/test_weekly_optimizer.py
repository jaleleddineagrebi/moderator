"""Offline unit tests for the weekly YouTube channel optimizer and playbook wiring."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from moderator.tools import channel_playbook


def test_weekly_optimizer_analysis_channel_tuning_and_prompt(tmp_path: Path):
    report = {
        "generated_at": "2026-12-23T07:00:00+00:00",
        "window_days": 7,
        "channel": {
            "id": "UC123",
            "title": "Mind Decoded",
            "subscribers": 42,
            "total_views": 5200,
            "video_count": 18,
        },
        "videos": [
            {"id": "v1", "title": "Why Your Brain Jerks Awake Before Sleep", "duration_s": 37, "views": 1800, "likes": 95, "comments": 14, "tags": ["body"]},
            {"id": "v2", "title": "Press This Spot On Your Wrist For 5 Seconds", "duration_s": 35, "views": 1500, "likes": 82, "comments": 11, "tags": ["health"]},
            {"id": "v3", "title": "Generic AI History Overview", "duration_s": 54, "views": 80, "likes": 2, "comments": 0, "tags": ["ai"]},
        ],
    }
    report_json = tmp_path / "report.json"
    report_json.write_text(json.dumps(report), encoding="utf-8")

    channel_yaml = tmp_path / "channel.yaml"
    channel_yaml.write_text(
        yaml.safe_dump({
            "niche": "Mind Hacks",
            "cta": "Old CTA",
            "viral_pillars": [
                {"id": "mind_hacks", "name": "Mind Hacks"},
                {"id": "body_science", "name": "Body Science"},
            ],
        }),
        encoding="utf-8",
    )
    pb_path = tmp_path / "channel_playbook.json"
    md_path = tmp_path / "weekly_report.md"

    res = channel_playbook.run_weekly_optimization(
        report_json=report_json,
        playbook_path=pb_path,
        report_path=md_path,
        channel_path=channel_yaml,
    )
    assert res["channel_updated"] is True
    assert pb_path.is_file()
    assert md_path.is_file()

    pb = json.loads(pb_path.read_text(encoding="utf-8"))
    assert pb["winning_pillar"] == "body_science"
    assert pb["metrics"]["subscribers"] == 42
    assert pb["target_duration_s"] == 36

    updated_cfg = yaml.safe_load(channel_yaml.read_text(encoding="utf-8"))
    assert updated_cfg["viral_pillars"][0]["id"] == "body_science"

    for sec in ("research", "script", "packaging"):
        block = channel_playbook.format_playbook_prompt(sec, path=pb_path)
        assert "WEEKLY CHANNEL PERFORMANCE LEARNINGS" in block
        assert "42 subscribers" in block

    md = md_path.read_text(encoding="utf-8")
    assert "Weekly YouTube Growth Report (2026-12-23)" in md
    assert "body_science" in md
