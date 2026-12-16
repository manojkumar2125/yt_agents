"""Agent 9: Shorts maker. Turns the best point of a long video into a vertical 30-45 second Short / Reel."""
import json
from pathlib import Path

import editor
from llm import ask_json

MAX_WORDS = 125  # about 45-50 seconds at normal speaking pace


def _words(s: dict) -> int:
    return sum(len(sc["narration"].split()) for sc in s["scenes"])


def write_short_script(script: dict) -> dict:
    scenes = "\n".join(f"{i + 1}. {s['narration']}" for i, s in enumerate(script["scenes"]))
    base = f"""Long video title: {script['title']}
Scenes of the long video:
{scenes[:5000]}

Write a vertical YouTube Short / Instagram Reel script of 30 to 45 seconds (about 90 to 115 words of narration) that
delivers the single most interesting point of this video. Use only facts from the long video; invent nothing.
Structure: the first sentence is a hook that makes people stay (no greeting, no intro); then the point as simple steps
or one vivid example; the last sentence invites viewers to watch the full video on the channel.
Use 6 to 9 scenes of one or two short sentences each, and give each scene a stock footage query of 2-4 concrete,
filmable words, plus 2 more_queries for different shots of the same moment. Never use double quote characters inside text values.
Return JSON: {{"title": str (under 60 characters), "description": str (two lines, then 'Full video: {{LONG_URL}}', then hashtags including #Shorts),
"tags": [str], "thumbnail_text": str, "scenes": [{{"narration": str, "visual_query": str, "more_queries": [str, str]}}]}}"""
    system = "You write punchy, honest short-form video scripts."
    short = None
    for attempt in range(3):
        extra = "" if short is None else f"\nYour last version had {_words(short)} words, which is too long. Cut it to about 100 words."
        short = ask_json(system, base + extra, max_tokens=3000)
        for key in ("title", "description", "tags", "scenes"):
            if key not in short:
                raise ValueError(f"Short script missing '{key}'")
        if _words(short) <= MAX_WORDS:
            break
    return short


def make(script: dict, workdir):
    """Returns (short_script, {'video': path, 'thumbnail': path, 'duration': seconds})."""
    out_dir = Path(workdir) / "short"
    out_dir.mkdir(parents=True, exist_ok=True)
    short = write_short_script(script)
    (out_dir / "script.json").write_text(json.dumps(short, indent=2, ensure_ascii=False))
    out = editor.make_video(short, out_dir, "short")
    return short, out
