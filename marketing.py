"""Marketing plan: decides what kind of video to make next and what each video asks viewers to do.

Three video types rotate (edit video_rotation in marketing.json):
  attract  - broad evergreen explainer that reaches new viewers through search and suggestions
  trust    - practical how-to that solves one problem and earns a newsletter signup
  convert  - honest tool walkthrough that leads interested viewers to a tool or product
"""
import json
from pathlib import Path

TYPES = {
    "attract": "Reach new viewers: a broad, evergreen explainer that answers a question many beginners search for.",
    "trust": "Build trust: a practical how-to or workflow that solves one specific problem with steps the viewer can copy.",
    "convert": "Lead interested viewers to a tool or product: an honest walkthrough or comparison that shows a real result.",
}
DEFAULT_ROTATION = ["attract", "trust", "convert"]


def load(path: str = "marketing.json") -> dict:
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else {}


def pick_type(cfg: dict, count: int, override=None) -> str:
    if override:
        return override
    rotation = [t for t in cfg.get("video_rotation", DEFAULT_ROTATION) if t in TYPES] or DEFAULT_ROTATION
    return rotation[count % len(rotation)]


def _affiliates(cfg: dict):
    return [a for a in cfg.get("affiliate_links", []) if a.get("name") and a.get("url")]


def brief(cfg: dict, vtype: str) -> str:
    """Text added to the Researcher and Scriptwriter prompts."""
    if not cfg:
        return f"Video type: {vtype}. {TYPES[vtype]}"
    pillars = "\n".join(f"  - {p}" for p in cfg.get("pillars", []))
    return (
        f"Niche: {cfg.get('niche', '')}\n"
        f"Audience: {cfg.get('audience', '')}\n"
        f"Content pillars (each topic must fit one):\n{pillars}\n"
        f"Video type this time: {vtype}. {TYPES[vtype]}"
    )


def cta(cfg: dict, vtype: str) -> str:
    """One honest sentence the narrator says at the end, based on the video type and what you have configured."""
    niche = cfg.get("niche", "this topic")
    news = cfg.get("newsletter_name") or "free newsletter"
    if vtype == "convert":
        if cfg.get("product_url"):
            return f"Tell viewers that {cfg.get('product_name') or 'the product'} is linked in the description."
        aff = _affiliates(cfg)
        if aff:
            return f"Tell viewers a link to {aff[0]['name']} is in the description, and that it is an affiliate link."
    if vtype in ("trust", "convert") and cfg.get("newsletter_url"):
        return f"Tell viewers they can get the {news} with more on {niche}, linked in the description."
    return f"Invite viewers to subscribe for more videos on {niche}."


def description_footer(cfg: dict, vtype: str) -> str:
    """Lines appended to the YouTube description (links and disclosure)."""
    lines = []
    if cfg.get("newsletter_url"):
        lines.append(f"{cfg.get('newsletter_name') or 'Free newsletter'}: {cfg['newsletter_url']}")
    if vtype == "convert":
        if cfg.get("product_url"):
            lines.append(f"{cfg.get('product_name') or 'Product'}: {cfg['product_url']}")
        aff = _affiliates(cfg)
        lines += [f"{a['name']}: {a['url']}" for a in aff]
        if aff:
            lines.append("Some links are affiliate links. I may earn a commission at no extra cost to you.")
    return "\n".join(lines)
