"""Everything Claude does: turn trends into original concepts, and (fallback) draw the scenes."""
import json
import re

from . import config

RULES = """Hard rules:
- Concepts must be ORIGINAL. Use the trends only to understand what themes/formats are hot;
  never recreate, re-title or describe a specific existing video.
- No real people, celebrities, brands, logos or copyrighted characters.
- Animals are never hurt, scared, in danger or in distress. Family friendly only.
- Titles are honest (no misleading clickbait), max 70 characters, may end with one emoji.
"""


def _client():
    import anthropic
    return anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)


def _ask(system: str, prompt: str, max_tokens: int = 6000) -> str:
    # Streaming avoids HTTP timeouts on long outputs (SVG storyboards are big).
    with _client().messages.stream(
        model=config.CLAUDE_MODEL, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        msg = stream.get_final_message()
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def _json(text: str):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("["), text.find("{")) if i >= 0], default=0)
    end = max(text.rfind("]"), text.rfind("}")) + 1
    return json.loads(text[start:end])


# ---------------------------------------------------------------- concepts
def ideate(trends: list[dict], n: int, max_shots: int, fmt: str = "short",
           clip_seconds: int = 5, long_clips: int = 20) -> list[dict]:
    """Return n concepts. Long-form concepts also carry `chapters` and every shot has `chapter`."""
    if fmt == "long":
        return _ideate_long(trends, n, clip_seconds, long_clips)
    if config.MOCK:
        return [{
            "title": f"POV: your cat meets the robot vacuum 🐱 #{i + 1}",
            "description": "When the floor starts moving on its own... #shorts #cats #funnypets",
            "tags": ["funny cats", "pets", "shorts"],
            "hook": "Nobody told the cat about the new roommate.",
            "format": "short", "shots": [{"prompt": "Vertical 9:16, a fluffy orange cat on a wooden floor stares at a "
                                 "robot vacuum, comedic slow push-in, warm morning light"},
                      {"prompt": "The cat leaps onto the sofa in an exaggerated startled hop, then "
                                 "peeks over the cushion, playful handheld camera"}],
            "why": "Mock concept",
        } for i in range(n)]

    trend_lines = _trend_lines(trends)
    system = f"You are the creative lead of a YouTube Shorts channel about {config.CHANNEL_NICHE}.\n{RULES}"
    prompt = f"""Here is what is trending right now (title | views | views per hour | tags):
{trend_lines}

Spot the themes and formats driving these numbers, then invent {n} new ORIGINAL Short(s) for our channel.
Each Short is 1-{max_shots} shots, each shot {clip_seconds} seconds, filmed as realistic phone-style or cinematic
footage of pets. Every shot prompt must stand alone for a text-to-video model: subject, action,
setting, camera, lighting, and "vertical 9:16". Keep the same animal look across shots.

Return ONLY a JSON array, each item:
{{"title": str, "description": str (2-3 lines + 3-5 hashtags incl. #shorts),
  "tags": [str], "hook": str (on-screen caption, max 60 chars),
  "shots": [{{"prompt": str}}], "why": str (which trend theme it rides)}}"""
    ideas = _json(_ask(system, prompt))
    for it in ideas:
        it["format"] = "short"
        it["shots"] = it.get("shots", [])[:max_shots]
    return ideas[:n]


def _trend_lines(trends: list[dict]) -> str:
    return "\n".join(
        f"- {t['title']} | {t['views']:,} views | {t['velocity']:,}/hr | tags: {', '.join(t['tags'][:5])}"
        for t in trends[:30]) or "(no trend data available - rely on evergreen pet humour)"


def _flatten(idea: dict, max_clips: int) -> dict:
    """chapters[].shots[] -> idea.shots (each tagged with its chapter index), capped at max_clips."""
    shots, chapters = [], []
    for ci, ch in enumerate(idea.get("chapters", [])):
        chapters.append({"title": ch.get("title", f"Part {ci + 1}")})
        for sh in ch.get("shots", []):
            if len(shots) < max_clips:
                shots.append({"prompt": sh["prompt"], "chapter": len(chapters) - 1})
    used = {s["chapter"] for s in shots}
    idea["chapters"] = [c for i, c in enumerate(chapters) if i in used]
    remap = {old: new for new, old in enumerate(sorted(used))}
    for sh in shots:
        sh["chapter"] = remap[sh["chapter"]]
    idea["shots"] = shots
    idea["format"] = "long"
    return idea


def _ideate_long(trends: list[dict], n: int, clip_seconds: int, long_clips: int) -> list[dict]:
    if config.MOCK:
        ideas = []
        for i in range(n):
            chapters = [{"title": t, "shots": [{"prompt": f"Horizontal 16:9 {t.lower()}, shot {k + 1}"}
                                                for k in range(3)]}
                        for t in ("The new roommate", "First contact", "Negotiations", "Best friends")]
            ideas.append(_flatten({
                "title": f"A Cat vs Robot Vacuum Story (Full Saga) 🐱 #{i + 1}",
                "description": "A week in the life of one very suspicious cat and the robot vacuum "
                               "that moved in.\n#cats #funnypets",
                "tags": ["funny cats", "pets", "cat story"],
                "hook": "Day 1: the floor started moving.",
                "chapters": chapters, "why": "Mock long-form concept"}, long_clips))
        return ideas

    per_chapter = 3 if long_clips <= 15 else 4
    n_chapters = max(3, round(long_clips / per_chapter))
    system = (f"You are the head writer of a YouTube channel about {config.CHANNEL_NICHE}, "
              f"now making longer horizontal videos.\n{RULES}")
    prompt = f"""Here is what is trending right now (title | views | views per hour | tags):
{_trend_lines(trends)}

Use these themes to invent {n} ORIGINAL long-form video(s) of about {long_clips * clip_seconds // 60} minutes
for our channel: one continuous, story-driven piece (a mini-documentary, a day-in-the-life, a
compilation with a through-line, a challenge...) that keeps viewers watching to the end.

Structure each video as {n_chapters} chapters with about {per_chapter} shots each (at most {long_clips}
shots in total). Every shot is {clip_seconds} seconds of realistic or cinematic pet footage. Every shot
prompt must stand alone for a text-to-video model: subject, action, setting, camera, lighting, and
"horizontal 16:9". Describe the recurring animals the same way in every prompt so they stay consistent.

Return ONLY a JSON array, each item:
{{"title": str, "description": str (3-5 lines + 3-5 hashtags, no #shorts),
  "tags": [str], "hook": str (on-screen opening caption, max 60 chars),
  "chapters": [{{"title": str (max 40 chars), "shots": [{{"prompt": str}}]}}],
  "why": str (which trend theme it rides)}}"""
    ideas = _json(_ask(system, prompt, max_tokens=16000))
    return [_flatten(it, long_clips) for it in ideas[:n]]


# ---------------------------------------------------------------- fallback: Claude draws the scenes
SVG_COMMON = """Self-contained: no <image>, no external href, no fonts, no <text>, no scripts, no
CSS animation. Flat, cute, bold cartoon style with thick rounded outlines, a full-bleed colourful
background."""
SVG_RULES = {
    "short": f"""SVG rules: root <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1920" width="1080"
height="1920">. {SVG_COMMON} Main animal large in the middle third. Leave the top 300px and bottom
400px fairly plain (captions go there).""",
    "long": f"""SVG rules: root <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" width="1920"
height="1080">. {SVG_COMMON} Main animal large and roughly centred. Leave the bottom 220px fairly
plain (captions go there).""",
}
SCENE_ITEM = """{{"caption": str (max 45 chars, punchy), "seconds": number {lo}-{hi},
  "motion": "zoom_in"|"zoom_out"|"pan_left"|"pan_right", "svg": "<svg ...>...</svg>"}}"""


def _valid(scenes) -> list[dict]:
    return [s for s in scenes if isinstance(s, dict) and "<svg" in s.get("svg", "")]


def storyboard(concept: dict) -> list[dict]:
    """Ask Claude for illustrated scenes (SVG) + captions telling the concept as a cartoon.

    Shorts: one call, 4-6 scenes. Long-form: one call per chapter, so the whole video fits
    within output limits; each scene carries its `chapter` index."""
    fmt = concept.get("format", "short")
    if config.MOCK:
        colours = ["#FFD166", "#06D6A0", "#118AB2", "#EF476F"]
        beats = [(concept.get("hook", "Meet Mochi"), "zoom_in"), ("Something is moving...", "pan_right"),
                 ("It's coming closer 😳", "zoom_in"), ("Mochi: absolutely not.", "zoom_out")]
        if fmt == "long":
            return [{"caption": c, "seconds": 4, "motion": m, "svg": _mock_svg(colours[i], fmt), "chapter": ci}
                    for ci in range(len(concept.get("chapters", [])))
                    for i, (c, m) in enumerate(beats)]
        return [{"caption": c, "seconds": 3.5, "motion": m, "svg": _mock_svg(colours[i], fmt)}
                for i, (c, m) in enumerate(beats)]

    system = (f"You are an illustrator and comedy writer for a pet video channel.\n{RULES}\n"
              f"{SVG_RULES[fmt]}")
    if fmt != "long":
        prompt = f"""Turn this Short concept into a 4-6 scene illustrated cartoon story (~15-25 seconds).
Concept: {json.dumps({k: concept.get(k) for k in ("title", "hook", "shots", "why")})}

Keep the same character design (colours, markings) in every scene. Build to a funny payoff.
Return ONLY a JSON array; each item:
{SCENE_ITEM.format(lo=2.5, hi=5)}"""
        return _valid(_json(_ask(system, prompt, max_tokens=32000)))[:6]

    scenes, design = [], ""
    chapters = concept.get("chapters", [])
    for ci, ch in enumerate(chapters):
        beats = [s["prompt"] for s in concept.get("shots", []) if s.get("chapter") == ci]
        prompt = f"""We are illustrating a long-form cartoon video, chapter {ci + 1} of {len(chapters)}.
Video: {concept.get("title")} | Hook: {concept.get("hook")}
All chapters: {json.dumps([c["title"] for c in chapters])}
This chapter: "{ch["title"]}". Story beats (from the live-action script):
{json.dumps(beats)}
{design}
Draw this chapter as 4-6 scenes (about 4-7 seconds each). Keep the same character design (colours,
markings) as the rest of the video. Return ONLY a JSON array; each item:
{SCENE_ITEM.format(lo=4, hi=7)}"""
        got = _valid(_json(_ask(system, prompt, max_tokens=32000)))[:6]
        for sc in got:
            sc["chapter"] = ci
        scenes += got
        if got and not design:
            design = ("Character reference - match this design exactly (first scene of chapter 1):\n"
                      + got[0]["svg"][:6000])
    return scenes


def _mock_svg(bg: str, fmt: str = "short") -> str:
    if fmt == "long":
        return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" width="1920" height="1080">
<rect width="1920" height="1080" fill="{bg}"/>
<circle cx="960" cy="520" r="240" fill="#F4A261" stroke="#222" stroke-width="16"/>
<polygon points="770,360 810,150 900,320" fill="#F4A261" stroke="#222" stroke-width="16" stroke-linejoin="round"/>
<polygon points="1150,360 1110,150 1020,320" fill="#F4A261" stroke="#222" stroke-width="16" stroke-linejoin="round"/>
<circle cx="880" cy="490" r="34" fill="#222"/><circle cx="1040" cy="490" r="34" fill="#222"/>
<path d="M920 600 Q960 640 1000 600" stroke="#222" stroke-width="14" fill="none" stroke-linecap="round"/>
</svg>"""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1920" width="1080" height="1920">
<rect width="1080" height="1920" fill="{bg}"/>
<circle cx="540" cy="1000" r="260" fill="#F4A261" stroke="#222" stroke-width="16"/>
<polygon points="330,830 380,600 480,780" fill="#F4A261" stroke="#222" stroke-width="16" stroke-linejoin="round"/>
<polygon points="750,830 700,600 600,780" fill="#F4A261" stroke="#222" stroke-width="16" stroke-linejoin="round"/>
<circle cx="450" cy="960" r="36" fill="#222"/><circle cx="630" cy="960" r="36" fill="#222"/>
<path d="M500 1080 Q540 1120 580 1080" stroke="#222" stroke-width="14" fill="none" stroke-linecap="round"/>
</svg>"""
