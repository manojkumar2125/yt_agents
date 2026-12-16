"""Agent 8: Distributor. Writes ready-to-post captions for every platform, plus a plan for a short clip."""
from pathlib import Path

from llm import ask_json

PLATFORMS = {
    "youtube_shorts": "YouTube Shorts: title under 70 characters, 1-2 line description, 3 hashtags including #Shorts",
    "instagram_reels": "Instagram Reels: caption under 120 words, strong hook in the first line, a question at the end, 5-8 hashtags",
    "tiktok": "TikTok: caption under 100 characters, a hook, 3-5 hashtags",
    "facebook": "Facebook: 2-3 short friendly sentences, 1-2 hashtags",
    "x": "X: under 250 characters, one hook sentence, at most 2 hashtags",
    "linkedin": "LinkedIn: 3-5 short lines with one useful insight, one question for readers, 3 hashtags",
    "reddit": "Reddit: a helpful, non-clickbait title and a 2-4 sentence body that shares the main takeaway; it must be useful on its own and must not read as an ad",
}


NAMES = {
    "youtube_shorts": "YouTube Shorts",
    "instagram_reels": "Instagram Reels",
    "tiktok": "TikTok",
    "facebook": "Facebook",
    "x": "X",
    "linkedin": "LinkedIn",
    "reddit": "Reddit",
}


def make_kit(script: dict) -> dict:
    narration = " ".join(s["narration"] for s in script["scenes"])
    scenes = "\n".join(f"{i + 1}. {s['narration'][:120]}" for i, s in enumerate(script["scenes"]))
    rules = "\n".join(f"- {k}: {v}" for k, v in PLATFORMS.items())
    prompt = f"""Video title: {script['title']}
Full narration: {narration[:3500]}

Write one post per platform to promote this video, in an honest, friendly voice. Never promise results or income,
never invent facts beyond the narration. Put the placeholder {{VIDEO_URL}} where the link belongs (not in TikTok or
YouTube Shorts). Rules per platform:
{rules}

Also plan a 30 to 45 second vertical clip cut from the video: which scene numbers to use (consecutive, best hook and
payoff) and a short on-screen hook text (under 8 words). Scenes:
{scenes}

Return JSON: {{"posts": {{"<platform>": {{"text": str, "hashtags": [str]}}}}, "clip": {{"scenes": [int], "hook_text": str}},
"reddit_subreddits": [str]}} using exactly these platform keys: {', '.join(PLATFORMS)}."""
    return ask_json("You are a social media editor who writes honest, platform-native posts.", prompt, max_tokens=4000, light=True)


def _fmt(platform: str, post: dict) -> str:
    tags = " ".join(h if h.startswith("#") else f"#{h}" for h in post.get("hashtags", []))
    return f"{post.get('text', '').strip()}\n\n{tags}".strip()


def make(script: dict, workdir) -> Path:
    kit = make_kit(script)
    lines = [f"# Post kit: {script['title']}", "", "Copy each post into its platform. The video link is filled in after the YouTube upload.", ""]
    for platform in PLATFORMS:
        post = kit.get("posts", {}).get(platform)
        if post:
            lines += [f"## {NAMES[platform]}", "", _fmt(platform, post), ""]
    subs = kit.get("reddit_subreddits") or []
    if subs:
        lines += ["Reddit: try " + ", ".join(subs) + ". Read each community's self-promotion rules first, and share the useful part, not just a link.", ""]
    clip = kit.get("clip") or {}
    if clip:
        lines += [
            "## Short clip plan (for Shorts, Reels and TikTok)",
            "",
            f"Use scenes {', '.join(str(s) for s in clip.get('scenes', []))}. On-screen hook: {clip.get('hook_text', '')}",
            "",
        ]
    path = Path(workdir) / "post_kit.md"
    path.write_text("\n".join(lines))
    return path