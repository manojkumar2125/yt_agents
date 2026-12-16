"""Agent 2: Scriptwriter. Turns a topic into a scene-by-scene script plus YouTube metadata."""
from llm import ask_json

WORDS_PER_MINUTE = 150


def write_script(topic: dict, minutes: int = 4, fmt: str = "long", feedback=None, previous=None, brief: str = "", cta: str = ""):
    """Return {title, description, tags, thumbnail_text, scenes:[{narration, visual_query, more_queries}]}."""
    words = minutes * WORDS_PER_MINUTE if fmt == "long" else 130
    system = (
        "You are a scriptwriter for a faceless YouTube explainer channel. You write clear, accurate, "
        "engaging narration in a conversational voice. You never invent facts, statistics or quotes."
    )
    prompt = f"""Topic: {topic['title']}
Angle: {topic.get('angle', '')}
Title ideas to improve on (write the final title yourself): {topic.get('title_ideas', [])}
Format: {'YouTube Short (vertical, under 60 seconds)' if fmt == 'short' else 'long-form explainer'}
Target narration length: about {words} words total.

Structure: a strong hook in the first 2 sentences, a clear explanation in logical steps, and a short ending
that wraps up with a takeaway. Narration must be plain spoken text (no stage directions, no emoji).
Each scene is 1 to 3 sentences. For each scene give a short stock-footage search query (2-4 concrete,
filmable words, e.g. "city traffic aerial", not abstract ideas), plus 2 more_queries for DIFFERENT shots of the
same moment (another angle, a close-up, a related action) so the picture changes every few seconds.
"""
    if brief:
        prompt += f"\nMarketing brief (follow it):\n{brief}\n"
    if cta:
        prompt += (
            f"\nEnding call to action: {cta} Say it as one natural spoken sentence in the last scene. "
            "Never promise income or results, and keep every recommendation honest.\n"
        )
    if previous and feedback:
        prompt += f"""
This is a REVISION. Previous script:
{previous}

Reviewer feedback to address:
{feedback}
"""
    prompt += """
Important for valid JSON: never use double quote characters inside any text value (use single quotes
or rephrase), and do not use line breaks inside strings.
Return JSON:
{"title": str (under 70 chars, curiosity-driven but honest),
 "description": str (2-3 short paragraphs, no fake claims),
 "tags": [str, ...] (8-12),
 "thumbnail_text": str (max 4 words),
 "scenes": [{"narration": str, "visual_query": str, "more_queries": [str, str]}]}"""
    script = ask_json(system, prompt, max_tokens=6000)
    for key in ("title", "description", "tags", "scenes"):
        if key not in script:
            raise ValueError(f"Script missing '{key}'")
    script.setdefault("thumbnail_text", script["title"][:25])
    return script