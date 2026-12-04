"""Topics already produced, so scheduled runs don't repeat themselves. Committed to the repo by the
GitHub workflow, so it persists between cloud runs."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .. import ROOT

PATH = ROOT / "history" / "topics.jsonl"


def recent(limit: int = 60, path: Path | None = None) -> list[dict]:
    target = path or PATH
    if not target.exists():
        return []
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[-limit:]


def count(path: Path | None = None) -> int:
    """How many videos were made so far. Unlike len(recent()) this is not capped, so rotations keep moving."""
    target = path or PATH
    if not target.exists():
        return 0
    return sum(1 for line in target.read_text(encoding="utf-8").splitlines() if line.strip())


def record(run_id: str, title: str, angle: str = "", path: Path | None = None, reference: str = "") -> None:
    """Record or update the topic chosen for `run_id` (updates in-place if revised within the same run)."""
    target = path or PATH
    entry = {"date": date.today().isoformat(), "run_id": run_id, "title": title, "angle": angle}
    if reference:
        entry["reference"] = reference  # YouTube id of the viral Short this video is an original remake of
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_text(json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
    updated = False
    for i, row in enumerate(rows):
        if row.get("run_id") == run_id:
            rows[i] = entry
            updated = True
            break
    if not updated:
        rows.append(entry)
    target.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
