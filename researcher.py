"""Agent 1: Researcher. Finds trending topics and ranks them."""
import os

import requests

from llm import ask_json

SUBREDDITS = ("todayilearned", "explainlikeimfive", "technology", "science", "space", "history")


def _youtube_trending(region: str = "US", n: int = 15):
    key = os.getenv("YOUTUBE_API_KEY")
    if not key:
        return []
    r = requests.get(
        "https://www.googleapis.com/youtube/v3/videos",
        params={"part": "snippet", "chart": "mostPopular", "regionCode": region, "maxResults": n, "key": key},
        timeout=20,
    )
    r.raise_for_status()
    return [f"[YouTube trending] {i['snippet']['title']}" for i in r.json().get("items", [])]


def _reddit(n: int = 8):
    out = []
    for sub in SUBREDDITS:
        try:
            r = requests.get(
                f"https://www.reddit.com/r/{sub}/top.json",
                params={"t": "day", "limit": n},
                headers={"User-Agent": "yt-agents/0.1"},
                timeout=20,
            )
            r.raise_for_status()
            out += [f"[r/{sub}] {c['data']['title']}" for c in r.json()["data"]["children"]]
        except Exception as e:  # network/rate-limit: keep going with other sources
            print(f"  (reddit r/{sub} skipped: {e})")
    return out


def _hackernews(n: int = 20):
    r = requests.get("https://hn.algolia.com/api/v1/search", params={"tags": "front_page", "hitsPerPage": n}, timeout=20)
    r.raise_for_status()
    return [f"[Hacker News] {h['title']}" for h in r.json().get("hits", []) if h.get("title")]


def _wikipedia(n: int = 25):
    from datetime import datetime, timedelta, timezone

    d = datetime.now(timezone.utc) - timedelta(days=2)  # data lags by about a day
    url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/{d:%Y/%m/%d}"
    r = requests.get(url, headers={"User-Agent": "yt-agents/0.1 (personal project)"}, timeout=20)
    r.raise_for_status()
    out = []
    for a in r.json()["items"][0]["articles"]:
        name = a["article"].replace("_", " ")
        if name == "Main Page" or ":" in name or name.startswith("-"):
            continue
        out.append(f"[Wikipedia most read] {name}")
    return out[:n]


MODE_TEXT = {
    "evergreen": "Prefer EVERGREEN topics people search for all year (how and why questions), using the live signals only as a timely hook or angle.",
    "trending": "Prefer what is trending right now, even if it will fade quickly.",
    "mixed": "Mix evergreen topics with timely ones.",
}


def research(niche: str = "", minutes: int = 4, avoid=None, mode: str = "evergreen", brief: str = ""):
    """Return a ranked list of topic dicts: title, angle, why_trending, score."""
    avoid_text = "\nAlready covered, do NOT repeat or closely resemble:\n" + "\n".join(f"- {t}" for t in avoid[-30:]) if avoid else ""
    signals = []
    for fn in (_youtube_trending, _hackernews, _wikipedia):
        try:
            signals += fn()
        except Exception as e:
            print(f"  ({fn.__name__} failed: {e})")
    signals_text = "\n".join(signals) if signals else "(no live signals available, use your own knowledge of evergreen and seasonal interest)"
    system = "You are a YouTube research analyst for a faceless explainer channel."
    brief_text = ("Marketing brief (every topic must fit the audience, one pillar and the video type):\n" + brief) if brief else ""
    prompt = f"""Niche: {niche or 'general curiosity / science / tech / history'}
Target length: about {minutes} minutes.

Trending signals right now:
{signals_text}
{avoid_text}

{MODE_TEXT.get(mode, MODE_TEXT['evergreen'])}

{brief_text}

Pick the 5 best topics for an explainer video: genuinely interesting, explainable in the target length,
visualizable with stock footage or simple animation, and not dependent on a specific person's face or breaking
news that needs verification. Prefer an angle that adds explanation, not just news recap.

Return JSON: {{"topics": [{{"title": str, "angle": str, "why_trending": str, "score": 1-10}}]}} sorted best first."""
    topics = ask_json(system, prompt)["topics"]
    return sorted(topics, key=lambda t: -t.get("score", 0))
