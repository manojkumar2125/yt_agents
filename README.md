# YouTube agent pipeline

```
Researcher -> Scriptwriter <-> Reviewer (script)
                  |
               Editor <-> Reviewer (video)
                  |
            you approve -> Publisher
```

## Setup
```
pip install -r requirements.txt
cp .env.example .env      # add ANTHROPIC_API_KEY and PEXELS_API_KEY
```
FFmpeg is bundled through moviepy's imageio-ffmpeg; no separate install needed.

## Run
```
python main.py --niche "space and physics"            # stops after rendering + review
python main.py --niche "space" --publish              # asks you before uploading (private by default)
python main.py --format short --auto                  # vertical Short, auto-pick top topic
```
Outputs land in `output/<timestamp>/` (topics, script, review notes, final.mp4, thumbnail.jpg).

## Animated character
Put two transparent PNGs in a folder (`idle.png` = mouth closed, `talk.png` = mouth open), set
`CHARACTER_DIR` in `.env`. The Editor swaps them in time with the voice and moves captions to the top.

## YouTube upload setup (one time)
1. Google Cloud Console: create a project, enable "YouTube Data API v3".
2. OAuth consent screen (External, add yourself as a test user), then create an OAuth client of type Desktop app.
3. Download it as `client_secret.json` into this folder. First `--publish` opens a browser to sign in.
4. Note: uploads from unaudited API projects are locked to private until Google audits the project.
   Request the audit, or publish the private video manually in YouTube Studio.

## Notes
- Keep a human in the loop. Mass-produced, low-effort videos can be demonetized; review every video.
- Videos are flagged as AI-generated/synthetic on upload (`containsSyntheticMedia`).
- Edit the prompts in each agent file to tune style, tone and review strictness.

## Fully automatic mode
```
python main.py --niche "space" --yes --publish --privacy public
```
`--yes` removes every prompt: it picks the top topic, loops Scriptwriter/Editor with the Reviewer, and uploads
only if the Reviewer approves. Rejected videos stay in `output/` and are never uploaded.
Topics already used are stored in `output/history.json` so it doesn't repeat them.

Run it daily with cron (`crontab -e`), e.g. every day at 9:00:
```
0 9 * * * /full/path/to/yt_agents/run_daily.sh
```
Do the first YouTube login by hand once (`python main.py --publish`) so `token.json` exists before cron runs.

## Cloud automation (GitHub Actions)
`.github/workflows/daily.yml` runs the whole pipeline on a schedule in the cloud, so your computer can be off.

1. Create a **private** GitHub repository and push this folder (`.gitignore` keeps keys and videos out).
2. Run `python main.py --publish` once locally so `token.json` exists.
3. Repo -> Settings -> Secrets and variables -> Actions -> add: `ANTHROPIC_API_KEY`, `PIXABAY_API_KEY`
   (optional `PEXELS_API_KEY`, `YOUTUBE_API_KEY`), `CLIENT_SECRET_JSON` (paste the whole `client_secret.json`),
   `TOKEN_JSON` (paste the whole `token.json`).
4. Google Cloud -> OAuth consent screen -> set the publishing status to "In production". While it says
   "Testing", Google expires the login after 7 days and uploads will start failing.
5. Actions tab -> "Daily video" -> Run workflow, to test. Change the `cron` line to change the time.

Videos upload as private. Review them in YouTube Studio and make them public yourself.
Files from each run are kept for 14 days under the run's "Artifacts". If the online voice is blocked on the server,
the job falls back to a robotic voice so it still finishes.
