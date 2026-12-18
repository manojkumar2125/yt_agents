"""Agent 4: Reviewer. Checks the script before editing and the rendered video before publishing."""
import json
import tempfile
from pathlib import Path

from moviepy import VideoFileClip
from PIL import Image

from llm import ask_json

SYSTEM = (
    "You are a strict YouTube QA reviewer. You catch factual errors, unsupported claims, policy risks "
    "(misleading content, hate, dangerous advice, copyrighted material) and weak storytelling. "
    "You only approve work that is ready to publish."
)


def review_script(script: dict, minutes: int = 4, fmt: str = "long") -> dict:
    """Return {approved: bool, issues: [str], send_back_to: 'scriptwriter'|None}."""
    narration = " ".join(s["narration"] for s in script["scenes"])
    words = len(narration.split())
    target = minutes * 150 if fmt == "long" else 130
    prompt = f"""Review this script.

Title: {script['title']}
Description: {script['description']}
Narration ({words} words, target about {target}):
{narration}

Check: (1) factual accuracy and anything that sounds invented, (2) strong hook, (3) clear logical flow,
(4) length close to target, (5) title honest and not clickbait-misleading, (6) YouTube policy risks.
Major = a factual error, an invented claim, a policy violation, a misleading title, or a script that does not
deliver its topic. Minor = style, wording, polish or suggestions. Only major problems block approval.
Return JSON: {{"major_issues": [str], "minor_issues": [str]}}"""
    result = ask_json(SYSTEM, prompt, light=False)
    major = result.get("major_issues", [])
    approved = not major
    return {
        "approved": approved,
        "issues": major,
        "minor": result.get("minor_issues", []),
        "send_back_to": None if approved else "scriptwriter",
    }


def _technical_checks(video_path: str, fmt: str, minutes: int):
    issues = []
    clip = VideoFileClip(video_path)
    try:
        w, h = clip.size
        if (fmt == "long" and w < h) or (fmt == "short" and h < w):
            issues.append(f"Wrong orientation for {fmt}: {w}x{h}")
        if clip.audio is None:
            issues.append("No audio track")
        else:
            peak = clip.audio.max_volume()
            peak = float(peak.max() if hasattr(peak, "max") else peak)
            if peak < 0.1:
                issues.append(f"Audio too quiet (peak {peak:.2f})")
        if fmt == "short" and clip.duration > 60:
            issues.append(f"Short is {clip.duration:.0f}s, must be under 60s")
        if fmt == "long" and not (minutes * 60 * 0.5 <= clip.duration <= minutes * 60 * 1.6):
            issues.append(f"Duration {clip.duration:.0f}s far from target {minutes * 60}s")
        # sample 4 frames for the visual review
        frames = []
        tmp = Path(tempfile.mkdtemp())
        for i, frac in enumerate((0.1, 0.35, 0.6, 0.85)):
            p = tmp / f"f{i}.jpg"
            im = Image.fromarray(clip.get_frame(clip.duration * frac)).convert("RGB")
            im.thumbnail((960, 960))
            im.save(p, quality=80)
            frames.append(str(p))
        return issues, frames, clip.duration
    finally:
        clip.close()


def review_video(video_path: str, script: dict, fmt: str = "long", minutes: int = 4) -> dict:
    """Return {approved, issues, send_back_to: 'editor'|'scriptwriter'|None}."""
    issues, frames, duration = _technical_checks(video_path, fmt, minutes)
    prompt = f"""These are 4 frames sampled from a finished video titled "{script['title']}".
Scene plan (narration + stock query): {json.dumps(script['scenes'])[:6000]}

Check that visuals look relevant to the topic, captions are readable and not cut off, nothing inappropriate or
distracting appears, and frames are not obviously repetitive. Technical issues already found: {issues or 'none'}.
Major = footage unrelated to the topic, unreadable or cut-off captions, inappropriate content.
Minor = style taste or mild repetition (a plain background is minor). Do not list a minor point as major.
Return JSON: {{"major_issues": [str], "minor_issues": [str]}}"""
    v = ask_json(SYSTEM, prompt, images=frames, light=True)  # Haiku: frame review is the costly call
    issues += v.get("major_issues", [])  # only technical and major problems block approval
    approved = not issues
    return {
        "approved": approved,
        "issues": issues,
        "send_back_to": None if approved else "editor",
        "duration": duration,
        "minor": v.get("minor_issues", []),
    }
