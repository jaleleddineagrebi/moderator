import json
import os
import re
from datetime import date
from pathlib import Path

from moderator import ROOT
from moderator.engine.agent import Agent, StepContext
from moderator.tools import history, youtube
from moderator.tools.languages import normalize_langs
from moderator.tools.pillars import active_pillar

# one search per pillar per day (a search costs 100 of the 10,000 daily quota units); the workflow caches this folder
def cache_dir() -> Path:
    return Path(os.environ.get("MODERATOR_CACHE_DIR") or ROOT / ".cache") / "viral_refs"

MAX_CANDIDATES = 8

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["references"],
    "properties": {"references": {"type": "array", "maxItems": 3, "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["video_id", "topic", "hook_pattern", "structure", "why_it_works", "original_angle", "must_avoid"],
        "properties": {
            "video_id": {"type": "string", "description": "the id of the candidate video, copied exactly"},
            "topic": {"type": "string", "description": "the subject in one line"},
            "hook_pattern": {"type": "string", "description": "the formula of the opening hook, described abstractly (never their exact words)"},
            "structure": {"type": "array", "items": {"type": "string"}, "description": "4-6 beats in order, abstract (what happens, not their sentences)"},
            "why_it_works": {"type": "string", "description": "1-2 sentences, using the numbers"},
            "original_angle": {"type": "string", "description": "how OUR version must differ: fresh example, twist or deeper fact"},
            "must_avoid": {"type": "string", "description": "what must not be reused: wording, footage, music, voice, name, catchphrase"},
        },
    }}},
}


def search_query(text: str) -> str:
    """A short YouTube query from a pillar name or topic ("Interactive Brain Tests, Dark Psychology & ..." -> first words)."""
    words = re.sub(r"[^\w\s]", " ", text).split()
    return " ".join(words[:6])


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, str]:
        p = ctx.params
        langs = normalize_langs(p.get("languages"))
        lang = langs[0]
        topic = p.get("topic")
        pillar = active_pillar(p, topic, history.count())
        focus = topic or (pillar["name"] if pillar else p.get("niche") or "")
        query = search_query(focus)
        ctx.set_inputs(niche=p.get("niche"), pillar=(pillar or {}).get("id"), query=query, language=lang)

        def finish(refs: list[dict], note: str) -> dict[str, str]:
            ctx.log(note)
            data = ctx.write_json("references.json", {"query": query, "references": refs})
            md = ["# Viral references from other channels", note, ""]
            for r in refs:
                md += [f"## {r['title']} ({r['views']} views, channel {r['channel']}, {r['subscribers']} subscribers)",
                       r["url"], f"Hook pattern: {r['hook_pattern']}", "Structure: " + " -> ".join(r["structure"]),
                       f"Why it works: {r['why_it_works']}", f"Our angle: {r['original_angle']}", f"Do not reuse: {r['must_avoid']}", ""]
            ctx.path("references.md").write_text("\n".join(md), encoding="utf-8")
            ctx.progress(100)
            return {"references": "references.md", "data": data}

        if not query or not youtube.available():
            return finish([], "No YouTube API key (or nothing to search for): continuing without viral references.")

        cache = cache_dir() / f"{re.sub(r'[^a-z0-9]+', '_', query.lower())}_{lang}_{date.today().isoformat()}.json"
        candidates: list[dict] = []
        try:
            if cache.exists():
                candidates = json.loads(cache.read_text(encoding="utf-8"))
                ctx.log(f"Using today's cached search for '{query}' ({len(candidates)} candidates)")
            else:
                candidates = await youtube.viral_shorts(query, lang)
                if candidates:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    cache.write_text(json.dumps(candidates, ensure_ascii=False), encoding="utf-8")
        except Exception as e:  # noqa: BLE001 - references are a bonus, never a reason to fail the run
            ctx.log(f"YouTube lookup failed: {e}", "warning")
        ctx.progress(40)

        used = {r.get("reference") for r in history.recent(500) if r.get("reference")}
        candidates = [c for c in candidates if c["id"] not in used][:MAX_CANDIDATES]
        if not candidates:
            return finish([], f"No unused viral Shorts found for '{query}': continuing without references.")

        brief = [{k: c[k] for k in ("video_id", "title", "channel", "subscribers", "views", "views_per_day", "outlier", "seconds",
                                      "description", "tags")} for c in ({**c, "video_id": c["id"]} for c in candidates)]
        prompt = f"""You study viral YouTube Shorts from OTHER channels so a faceless channel can make its OWN, better video on the same winning idea.
Our niche: {p.get('niche')}. Active pillar: {(pillar or {}).get('name', 'any')}. Language: {lang}.

Recent outliers (views compared with the channel's size; `outlier` = views / subscribers). Public metadata only:
{json.dumps(brief, ensure_ascii=False)}

Pick up to 3 that fit our niche best. Skip off-topic ones, news or celebrity driven ones, anything built on a brand or a film character, and anything with risky medical or financial claims.
For each, reverse-engineer WHY it worked (hook formula, beats, emotional trigger) and say how our version must be clearly different.

Rules: ideas, topics and facts are free to reuse; expression is not. Describe the hook and the structure abstractly. Never quote or paraphrase their sentences, and never suggest reusing their footage, music, voice, name or catchphrase.
Copy each `video_id` exactly as given."""
        result = await ctx.llm.ask(prompt, schema=SCHEMA)
        ctx.progress(85)

        by_id = {c["id"]: c for c in candidates}
        refs = []
        for r in result.get("references", []):
            c = by_id.get(r["video_id"])
            if not c:  # the model must not invent videos
                continue
            refs.append({**r, "title": c["title"], "channel": c["channel"], "subscribers": c["subscribers"],
                         "views": c["views"], "url": c["url"]})
        return finish(refs, f"{len(refs)} viral reference(s) found for '{query}' among {len(candidates)} candidates.")
