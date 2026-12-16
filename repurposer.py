"""Agent 6 (bonus): Repurposer. Turns the approved video script into a blog post and a newsletter issue."""
from pathlib import Path

from llm import ask

SYSTEM = (
    "You are a content editor who repurposes a YouTube script into other formats. "
    "Keep every fact exactly as in the script, add nothing you can't support, and keep the voice friendly and clear."
)


def _narration(script: dict) -> str:
    return " ".join(s["narration"] for s in script["scenes"])


def make_blog(script: dict) -> str:
    prompt = f"""Turn this video script into a blog post in Markdown (500-800 words).
Title: {script['title']}
Script: {_narration(script)}

Use an H1 title, a short intro, 3-5 H2 sections, and a closing paragraph. End with the line:
Watch the full video: {{VIDEO_URL}}
Output only the Markdown."""
    return ask(SYSTEM, prompt, max_tokens=3000, light=True).strip()


def make_newsletter(script: dict) -> str:
    prompt = f"""Write a short email newsletter issue (180-250 words) based on this video script.
Title: {script['title']}
Script: {_narration(script)}

Format: first line 'Subject: ...' (under 60 characters), a blank line, then the body in plain text with a
friendly greeting, the 3 most interesting points, and a closing line pointing to the video: {{VIDEO_URL}}
Output only the email."""
    return ask(SYSTEM, prompt, max_tokens=1500, light=True).strip()


def make_all(script: dict, workdir: Path):
    workdir = Path(workdir)
    (workdir / "blog.md").write_text(make_blog(script))
    (workdir / "newsletter.txt").write_text(make_newsletter(script))


def fill_video_url(workdir: Path, url: str):
    """After upload, replace the {VIDEO_URL} placeholder in the blog and newsletter files."""
    for name in ("blog.md", "newsletter.txt", "post_kit.md"):
        p = Path(workdir) / name
        if p.exists():
            p.write_text(p.read_text().replace("{VIDEO_URL}", url))