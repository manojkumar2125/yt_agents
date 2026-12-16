"""Agent 1: Researcher. Finds trending topics and ranks them."""
import os

import requests

from llm import ask_json

SUBREDDITS = ("todayilearned", "explainlikeimfive", "technology", "science", "space", "history")


def _youtube_trending(region: str = "", n: int = 15):
    """YouTube's trending chart, first in the Science and Technology category, then overall."""
    key = os.getenv("YOUTUBE_API_KEY")
    if not key:
        return []
    region = region or os.getenv("TREND_REGION", "US")
    for category in ("28", None):
        params = {"part": "snippet", "chart": "mostPopular", "regionCode": region, "maxResults": n, "key": key}
        if category:
            params["videoCategoryId"] = category
        r = requests.get("https://www.googleapis.com/youtube/v3/videos", params=params, timeout=20)
        if r.status_code == 200 and r.json().get("items"):
            return [f"[YouTube trending] {i['snippet']['title']}" for i in r.json()["items"]]
    return []


def _minutes(iso: str) -> float:
    import re

    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0.0
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 60 + mi + s / 60


def _youtube_winners(niche: str, days: int = 14, n: int = 10):
    """Recent videos in the niche that got the most views for their channel's size: what works right now."""
    key = os.getenv("YOUTUBE_API_KEY")
    if not key or not niche:
        return []
    from datetime import datetime, timedelta, timezone

    base = "https://www.googleapis.com/youtube/v3/"
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    s = requests.get(
        base + "search",
        params={"part": "snippet", "q": niche, "type": "video", "order": "viewCount", "publishedAfter": since,
                "maxResults": 30, "relevanceLanguage": "en", "safeSearch": "moderate", "key": key},
        timeout=20,
    )
    s.raise_for_status()
    ids = [i["id"]["videoId"] for i in s.json().get("items", []) if i.get("id", {}).get("videoId")]
    if not ids:
        return []
    v = requests.get(base + "videos", params={"part": "snippet,statistics,contentDetails", "id": ",".join(ids), "key": key}, timeout=20)
    v.raise_for_status()
    videos = v.json().get("items", [])
    channel_ids = sorted({x["snippet"]["channelId"] for x in videos})
    c = requests.get(base + "channels", params={"part": "statistics", "id": ",".join(channel_ids), "key": key}, timeout=20)
    c.raise_for_status()
    subs = {
        x["id"]: int(x["statistics"].get("subscriberCount", 0))
        for x in c.json().get("items", [])
        if not x["statistics"].get("hiddenSubscriberCount")
    }
    now = datetime.now(timezone.utc)
    rows = []
    for x in videos:
        views = int(x["statistics"].get("viewCount", 0))
        if views < 2000:
            continue
        published = datetime.fromisoformat(x["snippet"]["publishedAt"].replace("Z", "+00:00"))
        age_days = max((now - published).total_seconds() / 86400, 0.5)
        sub = subs.get(x["snippet"]["channelId"])
        outlier = views / max(sub, 1000) if sub is not None else 0.0
        subs_text = f"{sub:,} subscribers, {outlier:.1f}x its audience" if sub is not None else "subscribers hidden"
        line = f'[YouTube winner] "{x["snippet"]["title"]}" | {views:,} views in {age_days:.0f} days | {subs_text} | {_minutes(x["contentDetails"]["duration"]):.0f} min'
        rows.append((outlier, views / age_days, line))
    rows.sort(reverse=True)
    return [r[2] for r in rows[:n]]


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
    winners = []
    try:
        winners = _youtube_winners(niche)
    except Exception as e:
        print(f"  (_youtube_winners failed: {e})")
    winners_text = (
        "\nWhat is working right now in this niche (YouTube videos from the last 2 weeks, best views for their channel size first):\n"
        + "\n".join(winners)
        + "\nStudy WHY these work: the demand behind the topic, the title pattern, the length. Never copy a title, script or"
        " structure. Cover the same demand with an original angle and your own title.\n"
        if winners
        else ""
    )
    system = "You are a YouTube research analyst for a faceless explainer channel."
    brief_text = ("Marketing brief (every topic must fit the audience, one pillar and the video type):\n" + brief) if brief else ""
    prompt = f"""Niche: {niche or 'general curiosity / science / tech / history'}
Target length: about {minutes} minutes.

Trending signals right now:
{signals_text}
{winners_text}{avoid_text}

{MODE_TEXT.get(mode, MODE_TEXT['evergreen'])}

{brief_text}

Pick the 5 best topics for an explainer video: genuinely interesting, explainable in the target length,
visualizable with stock footage or simple animation, and not dependent on a specific person's face or breaking
news that needs verification. Prefer an angle that adds explanation, not just news recap.

Also give 2 title_ideas per topic: specific, curiosity-driven, honest, under 70 characters, with the main search phrase early.
Return JSON: {{"topics": [{{"title": str, "angle": str, "why_trending": str, "title_ideas": [str, str], "score": 1-10}}]}} sorted best first."""
    topics = ask_json(system, prompt)["topics"]
    return sorted(topics, key=lambda t: -t.get("score", 0))