import json

from moderator.engine.agent import Agent, StepContext
from moderator.tools import history, youtube
from moderator.tools.channel_playbook import format_playbook_prompt
from moderator.tools.pillars import active_pillar as pick_pillar
from moderator.tools.languages import describe, lang_schema, names, normalize_langs, sensitivity_guidance


def make_schema(langs: list[str]) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["ideas"],
        "properties": {"ideas": {"type": "array", "minItems": 3, "maxItems": 3, "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "title", "angle", "hook", "keywords", "reason", "sources"],
            "properties": {
                "id": {"type": "string", "description": "short slug"},
                "title": {"type": "string", "description": "working title in English"},
                "angle": {"type": "string", "description": "what the video shows and why it surprises, 1-2 sentences"},
                "hook": lang_schema(langs, description="opening line, under 3 seconds when spoken"),
                "keywords": {"type": "array", "items": {"type": "string"}, "description": f"search keywords ({', '.join(langs)})"},
                "reason": {"type": "string", "description": "why this will perform now, with evidence"},
                "sources": {"type": "array", "items": {"type": "string"}},
                "inspired_by": {"type": "string", "description": "video_id of the viral reference this is an original remake of, or empty"},
                "blueprint": {"type": "string", "description": "when inspired_by is set: the beats of the reference adapted to this idea (never its sentences)"},
            },
        }}},
    }


class Handler(Agent):
    async def run(self, ctx: StepContext) -> dict[str, str]:
        p = ctx.params
        niche = p.get("niche")
        if not niche:
            raise ValueError('No niche set. Run the niche_discovery workflow first, or pass -p niche="..."')
        topic = p.get("topic")
        langs = normalize_langs(p.get("languages"))

        done_before = history.recent()
        active_pillar = pick_pillar(p, topic, history.count())
        if active_pillar:
            ctx.log(f"Rotating viral pillar for this run: {active_pillar.get('name')} ({active_pillar.get('id')})")

        effective_niche = f"{niche} — Focus Pillar: {active_pillar['name']}" if active_pillar else niche
        ctx.set_inputs(niche=effective_niche, topic=topic, languages=langs)

        is_long_run = str(p.get("format") or "short").lower() == "long"
        # Viral Shorts from other channels, studied by the viral_scout step (Shorts workflow only)
        references: list[dict] = []
        try:
            references = ctx.read_json(ctx.upstream("scout")["data"]).get("references", [])
        except (KeyError, FileNotFoundError, ValueError):
            pass
        evidence = ""
        if is_long_run and ctx.strategy == "web_and_youtube":
            # long videos are found through search and suggested videos, so study long videos and what people type
            search_focus = topic or (active_pillar["name"] if active_pillar else niche)
            seed = " ".join(search_focus.split()[:4])
            parts: list[str] = []
            for lang in langs:
                try:
                    suggestions = await youtube.search_suggestions(seed, lang)
                    if suggestions:
                        parts.append(f"WHAT PEOPLE TYPE INTO YOUTUBE SEARCH ({lang}, autocomplete for '{seed}'):\n" + "\n".join(f"- {s}" for s in suggestions))
                except Exception as e:  # noqa: BLE001 - evidence is optional
                    ctx.log(f"YouTube suggestions failed ({lang}): {e}", "warning")
                if youtube.available():
                    try:
                        top = await youtube.top_recent_long(search_focus, lang)
                        if top:
                            parts.append(f"TOP LONG VIDEOS (4-20 min) IN THE NICHE, last 120 days, by views per day ({lang}):\n" + json.dumps(top, ensure_ascii=False)[:9000])
                    except Exception as e:  # noqa: BLE001
                        ctx.log(f"YouTube long-video lookup failed ({lang}): {e}", "warning")
            try:
                from moderator.tools import channel_stats
                own = await channel_stats.own_best("long")
                if own:
                    parts.append("OUR OWN BEST LONG VIDEOS SO FAR (learn what works for THIS channel):\n" + json.dumps(own, ensure_ascii=False))
            except Exception as e:  # noqa: BLE001
                ctx.log(f"Own channel stats unavailable: {e}", "warning")
            evidence = "\n\n".join(parts)
        elif references:
            evidence = ("PROVEN VIRAL SHORTS FROM OTHER CHANNELS (outliers for their channel size). Learn WHY they worked; "
                        "never copy their words, footage or audio:\n" + json.dumps(references, ensure_ascii=False)[:12000])
        elif ctx.strategy == "web_and_youtube" and youtube.available():
            ctx.log("Checking what performed in the niche over the last 14 days")
            data = {}
            search_focus = topic or (active_pillar["name"] if active_pillar else niche)
            for lang in langs:
                try:
                    data[lang] = await youtube.top_recent_shorts(search_focus, lang, days=14, limit=10)
                except Exception as e:  # noqa: BLE001 - evidence is optional
                    ctx.log(f"YouTube lookup failed ({lang}): {e}", "warning")
            evidence = "TOP RECENT SHORTS IN THE NICHE:\n" + json.dumps(data, ensure_ascii=False)[:15000]
        ctx.progress(25)

        avoid = ("ALREADY COVERED (do not propose these or close variations):\n"
                 + "\n".join(f"- {r['title']}" for r in done_before)) if done_before else ""
        pillar_block = ""
        if active_pillar:
            ex_lines = "\n".join(f"  - {ex}" for ex in (active_pillar.get("examples") or []))
            pillar_block = (
                f"ACTIVE VIRAL PILLAR FOR THIS VIDEO: {active_pillar.get('name')}\n"
                f"Benchmark viral hooks in this pillar:\n{ex_lines}\n"
            )
        tools = [] if ctx.strategy == "no_web" else ["WebSearch", "WebFetch"]
        is_long = str(p.get("format") or "short").lower() == "long"
        format_instructions = (
            """Propose exactly 3 Long-Form Deep-Dive video ideas (4 to 5 minutes each), ranked best first. Long videos are discovered through YouTube SEARCH and SUGGESTED videos, so each idea must target something people actually search for: use the autocomplete phrases and the top long videos in the evidence below, and put the main search phrase in the first words of the working title. Each must:
- be a focused explainer of ONE specific phenomenon, mystery, myth or mini-documentary story ("Why Your Brain Wakes You Up Right Before Your Alarm", "The Real Reason Supermarkets Have No Windows"), NOT a generic "7 tricks" list unless the evidence shows real demand for that exact list
- have a clear promise a viewer can repeat in one sentence and a payoff that justifies 4-5 minutes
- be clearly different from the channel's own earlier videos and from what the top videos already say: add a fresh angle, a surprising fact or a better explanation
- work with dynamic stock video footage and AI visuals (no film clips, brands, celebrities, or copyrighted characters)
- appeal to {langs} audiences ({sens})
- have a gripping first 15 seconds that states the stakes and the promise
- be factually solid (backed by real science, technology, or documented studies; note sources)"""
            if is_long else
            """Propose exactly 3 viral YouTube Short ideas, ranked best first for 80%+ Viewed-vs-Swiped-Away (VVSA), >105% Average Percentage Viewed (APV), and explosive subscriber & comment conversion.
CRITICAL — NEVER propose dry textbook/encyclopedia lectures. Every idea MUST use one of these 4 Proven Viral Archetypes:
1. INTERACTIVE TEST / LIVE CHALLENGE: The viewer performs a 3-second test right now ("Pick a number from 1 to 9...", "Press this spot on your wrist for 5 seconds...", "Type these 4 characters into your phone..."). Forces 100%+ watch time and floods the comments.
2. INSANE AI / TECH / MONEY SECRETS: High-value, slightly forbidden modern secrets ("3 smartphone settings tracking you right now", "Why supermarkets remove all windows and play slow music", "The creepy way AI detects if you're lying").
3. SOCIAL POWER & MICRO-BEHAVIOR DECODING: High-status, practical social survival rules ("The 3-second silence trick that forces anyone to respect you", "Watch someone's feet when they talk to you—here's why").
4. BIZARRE BODY & BRAIN GLITCHES: Calling out a weird physical or mental reflex everyone experiences ("Why your body suddenly jerks awake right before sleep", "Why your brain wakes you up 2 minutes before your alarm").

Each idea must:
- work as a fast-paced 34-42 second Short with dynamic free stock video footage (no film clips, brands, celebrities, or copyrighted characters)
- appeal to {langs} audiences ({sens})
- have an instant pattern-interrupt hook (under 2.2 seconds / max 7 words) starting with a direct challenge, command, or "You..." truth — NEVER "Did you know" or academic jargon in the first 3 seconds
- include a built-in comment trigger & subscribe angle in `angle`
- be factually solid (prefer well-documented science, tech, or behavioral research; note sources)"""
        ).format(langs=names(langs), sens=sensitivity_guidance(langs))

        remake_block = ""
        if references and not is_long_run:
            remake_block = (
                "REMAKE RULE: at least 2 of the 3 ideas must be an ORIGINAL REMAKE of one reference above: the same topic and the same "
                "hook mechanism and beat structure, but with your own wording, your own examples and different visuals, clearly more "
                "interesting than the original. For those ideas set `inspired_by` to the reference's video_id and `blueprint` to its beats "
                "adapted to your idea. Use each reference at most once. The third idea may be fully original (leave `inspired_by` empty). "
                "Never reuse a creator's sentences, catchphrase, footage, music or voice; facts and ideas are free to reuse.")
        prompt = f"""You are a 10M+ view YouTube growth strategist & viral trend researcher for a faceless channel.
Niche: {effective_niche}. {p.get('niche_summary', '')}
{pillar_block}{f'Requested topic: {topic}.' if topic else 'Pick the highest-velocity viral topics inside the active pillar.'}
Audience: {names(langs)} speakers. How each language is written:
{describe(langs)}
Style: {p.get('style')}.

{'Use web search to find what is trending or going viral in this niche right now.' if tools else 'Use your own knowledge (web search is unavailable).'}
{format_instructions}

{evidence}

{remake_block}

{avoid}

{format_playbook_prompt("research")}

{ctx.revision_notes()}"""
        result = await ctx.llm.ask(prompt, schema=make_schema(langs), tools=tools)
        ideas = result["ideas"]
        ctx.progress(90)

        out = ctx.write_json("ideas.json", {"niche": niche, "languages": langs, "ideas": ideas})
        md = [f"# Video ideas: {niche}", ""]
        for i, idea in enumerate(ideas, 1):
            hooks_md = [f"Hook ({code}): {idea['hook'][code]}" for code in langs]
            md += [f"## {i}. {idea['title']}", idea["angle"], "", *hooks_md,
                   f"Why now: {idea['reason']}", f"Keywords: {', '.join(idea['keywords'])}",
                   *([f"Original remake of https://www.youtube.com/shorts/{idea['inspired_by']}"] if idea.get("inspired_by") else []),
                   *[f"- {s}" for s in idea["sources"]], ""]
        ctx.path("ideas.md").write_text("\n".join(md), encoding="utf-8")
        ctx.offer_choices([{
            "id": idea["id"],
            "label": f"{i}. {idea['title']}",
            "detail": "\n".join([
                idea["angle"],
                *(f"Hook ({code}): {idea['hook'][code]}" for code in langs),
                f"Why: {idea['reason']}",
                *([f"Remake of a viral Short: https://www.youtube.com/shorts/{idea['inspired_by']}"] if idea.get("inspired_by") else []),
            ]),
        } for i, idea in enumerate(ideas, 1)])
        return {"ideas": "ideas.md", "data": out}
