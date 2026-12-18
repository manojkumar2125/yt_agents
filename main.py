"""Orchestrator: Researcher -> Scriptwriter <-> Reviewer -> Editor <-> Reviewer -> (you approve) -> Publisher."""
import argparse
import json
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(override=True)  # the .env file wins over anything already set in your shell

import os  # noqa: E402

import distributor  # noqa: E402
import editor  # noqa: E402
import llm  # noqa: E402
import marketing  # noqa: E402
import repurposer  # noqa: E402
import publisher  # noqa: E402
import researcher  # noqa: E402
import reviewer  # noqa: E402
import scriptwriter  # noqa: E402
import shorts  # noqa: E402
import thumbnailer  # noqa: E402


def log(agent: str, msg: str):
    print(f"[{agent}] {msg}")


def save(path: Path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--niche", default="", help="overrides the niche in marketing.json")
    ap.add_argument("--type", choices=["attract", "trust", "convert"], default=None, help="force a video type (default: rotate per marketing.json)")
    ap.add_argument("--mode", choices=["evergreen", "trending", "mixed"], default="evergreen", help="topic style")
    ap.add_argument("--format", choices=["long", "short"], default="long")
    ap.add_argument("--with-short", action="store_true", help="also make a vertical Short/Reel from the best part")
    ap.add_argument("--minutes", type=int, default=4)
    ap.add_argument("--auto", action="store_true", help="auto-pick the top topic")
    ap.add_argument("--publish", action="store_true", help="upload to YouTube after you approve")
    ap.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    ap.add_argument("--publish-at", default=None, help="RFC3339 UTC time, e.g. 2026-12-20T15:00:00Z")
    ap.add_argument("--max-rounds", type=int, default=3)
    ap.add_argument("--yes", action="store_true", help="fully automatic: no prompts, publish if the Reviewer approves")
    args = ap.parse_args()
    if args.yes:
        args.auto = True

    job = Path("output") / time.strftime("%Y%m%d-%H%M%S")
    job.mkdir(parents=True, exist_ok=True)

    # 1. Research
    log("researcher", "finding trending topics...")
    history_file = Path("output") / "history.json"
    history = json.loads(history_file.read_text()) if history_file.exists() else []
    cfg = marketing.load()
    vtype = marketing.pick_type(cfg, len(history), args.type)
    brief_text, cta_text = marketing.brief(cfg, vtype), marketing.cta(cfg, vtype)
    log("marketing", f"video type: {vtype}")
    topics = researcher.research(args.niche or cfg.get("niche", ""), args.minutes, history, args.mode, brief_text)
    save(job / "topics.json", topics)
    for i, t in enumerate(topics, 1):
        print(f"  {i}. {t['title']}  (score {t.get('score')})\n     {t['why_trending']}")
    choice = 1 if args.auto else int(input("Pick a topic number [1]: ").strip() or 1)
    topic = topics[choice - 1]
    history.append(topic["title"])
    save(history_file, history)

    # 2 + 4a. Script <-> Reviewer loop
    script, feedback = None, None
    for rnd in range(1, args.max_rounds + 1):
        log("scriptwriter", f"writing script (round {rnd})...")
        script = scriptwriter.write_script(
            topic, args.minutes, args.format, feedback, json.dumps(script) if script else None, brief_text, cta_text
        )
        save(job / "script.json", script)
        log("reviewer", "reviewing script...")
        rv = reviewer.review_script(script, args.minutes, args.format)
        save(job / f"script_review_{rnd}.json", rv)
        if rv["approved"]:
            log("reviewer", "script approved")
            break
        feedback = "\n".join(f"- {i}" for i in rv["issues"])
        log("reviewer", f"sent back to scriptwriter:\n{feedback}")
    else:
        log("main", "script still not approved after max rounds; stopping so you can review script.json")
        if args.publish:
            sys.exit(1)  # fail the job so it shows red instead of silently doing nothing
        return

    # Bonus: blog post + newsletter from the approved script
    log("repurposer", "writing blog post and newsletter...")
    try:
        repurposer.make_all(script, job)
    except Exception as e:  # never let this block the video
        log("repurposer", f"skipped: {e}")
    log("distributor", "writing posts for every platform...")
    try:
        distributor.make(script, job)
    except Exception as e:
        log("distributor", f"skipped: {e}")

    # 3 + 4b. Editor <-> Reviewer loop
    for rnd in range(1, args.max_rounds + 1):
        log("editor", f"rendering video (round {rnd})...")
        out = editor.make_video(script, job, args.format)
        log("reviewer", "reviewing video...")
        rv = reviewer.review_video(out["video"], script, args.format, args.minutes)
        save(job / f"video_review_{rnd}.json", rv)
        if rv["approved"]:
            log("reviewer", "video approved")
            break
        notes = "\n".join(f"- {i}" for i in rv["issues"])
        log("reviewer", f"sent back to editor:\n{notes}")
        script = editor.revise_visuals(script, notes)
        save(job / "script.json", script)
    else:
        log("main", f"video not approved after {args.max_rounds} rounds. Last reviewer notes:\n{notes}")
        log("main", f"Watch it: {out['video']}")
        if args.yes:
            log("main", "NOT published: the reviewer did not approve the video. Failing the job so this shows in red.")
            sys.exit(1)
        if not args.publish:
            log("main", "NOT publishing (use --publish to upload after you approve)")
            return
        if input("You watched it and want to publish it anyway? [y/N] ").strip().lower() != "y":
            return

    if args.format == "long":  # Shorts don't use custom thumbnails
        log("thumbnailer", "designing 3 thumbnails and picking the best...")
        try:
            out["thumbnail"] = str(thumbnailer.make(script, job, out["video"]))
        except Exception as e:  # never block the video; keep the basic thumbnail
            log("thumbnailer", f"skipped ({e}); using the basic thumbnail")

    short = None
    if args.with_short and args.format == "long":
        log("shorts", "making a vertical Short from the best part (about 45 seconds)...")
        try:
            short = shorts.make(script, job)
            log("shorts", f"Short ready: {short[1]['video']}")
        except Exception as e:  # never block the main video
            log("shorts", f"skipped: {e}")

    print(f"\nVideo: {out['video']}\nThumbnail: {out['thumbnail']}\nTitle: {script['title']}")
    if not args.publish:
        log("main", "done (run with --publish to upload)")
        return

    # 5. Human gate, then Publisher
    if not args.yes and input("Publish this video? [y/N] ").strip().lower() != "y":
        log("main", "not published")
        return
    env_footer = os.getenv("DESCRIPTION_FOOTER", "").replace("\\n", "\n").strip()
    footer = "\n".join(x for x in (marketing.description_footer(cfg, vtype), env_footer) if x)
    if footer:
        script["description"] = script["description"].rstrip() + "\n\n" + footer
    log("publisher", "uploading...")
    url = publisher.publish(out["video"], out["thumbnail"], script, args.privacy, args.publish_at)
    log("publisher", f"done: {url}")
    repurposer.fill_video_url(job, url)

    if short and (args.yes or input("Publish the Short too? [y/N] ").strip().lower() == "y"):
        short_script, short_out = short
        short_script["description"] = short_script["description"].replace("{LONG_URL}", url)
        log("publisher", "uploading the Short...")
        short_url = publisher.publish(short_out["video"], None, short_script, args.privacy, args.publish_at)
        log("publisher", f"Short done: {short_url}")


def _print_cost():
    text = llm.report()
    print("\n" + text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write("\n```\n" + text + "\n```\n")


if __name__ == "__main__":
    import atexit
    atexit.register(_print_cost)   # runs on every exit path, including failures
    main()
