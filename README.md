# AutoShorts

Daily automation for your pet channel — vertical **Shorts** or horizontal **long-form** videos:

1. **Discover**: finds what's going viral right now (YouTube *Pets & Animals* trending + recent high-velocity Shorts for your search terms, optional Reddit). Only metadata is read; nothing is downloaded or re-uploaded.
2. **Ideate**: Claude studies the trends and writes **original** concepts (title, hook, description, tags, shot-by-shot video prompts).
3. **Generate** with the engine you pick in the dashboard:
   - **Higgsfield**: every shot is rendered as an AI clip (5 s), then the clips are stitched together with the hook caption burned in.
   - **Google Flow (Veo)**: the same, using Google's Veo 3.1 (the model behind Flow) with native audio, 8 s clips. Flow's web app has no public API, so this goes through the Gemini API with a `GEMINI_API_KEY`.
   - **Automatic fallback**: if the chosen engine runs out of credits/quota, the app moves to the other engine (keeping the clips already made), and if both are out, Claude draws the story as SVG cartoon scenes animated with zoom/pan, captions and fades. An exhausted engine is skipped for 12 h, or until you click **Use … again** on the dashboard. You can also force Claude-only mode in settings.
4. **Review**: by default each video waits on the dashboard for you to approve, edit or reject it.
5. **Upload**: resumable upload to your channel, flagged as AI-generated (`containsSyntheticMedia`).

### Long-form videos

Set **Format → Long-form** in the dashboard. Claude then writes one story-driven video of the target length (default 3 min) split into chapters. Each chapter is a few AI clips in 16:9; chapter titles are burned in as lower-thirds and YouTube chapter timestamps (`0:00 …`) are added to the description automatically (when there are 3+ chapters of 10 s+). Uploads skip `#shorts`. **Max AI clips per long video** caps cost: 3 min ≈ 23 Veo clips or 36 Higgsfield clips (the default cap of 30 trims Higgsfield long videos to 2:30, so raise it if you want the full length). In the Claude fallback, each chapter is drawn in its own call.

There's a **dashboard** with login, connection status, schedule settings, run progress bars, video previews, approve/reject and a live log.

## Quick start (try it with no keys)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # also needs ffmpeg + cairo installed on the system
cp .env.example .env
# in .env set: MOCK_EXTERNAL=true and ADMIN_PASSWORD=something
uvicorn app.main:app --port 8000
```
Open http://localhost:8000, log in and click **Run now**. Mock mode fakes every API so you can see the full flow.

macOS: `brew install ffmpeg cairo`. Debian/Ubuntu: `apt install ffmpeg libcairo2 fonts-dejavu-core`. Or use Docker: `docker compose up -d --build`.

## Real setup

| What | Where |
|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com → API keys |
| `HF_API_KEY_ID` / `HF_API_KEY_SECRET` | console.higgsfield.ai (prepaid USD balance) |
| `GEMINI_API_KEY` | aistudio.google.com → Get API key, on a Google Cloud project with billing (Veo is paid-tier only). Optional: only needed for the Google Flow engine. |
| `YOUTUBE_API_KEY` | Google Cloud console → enable **YouTube Data API v3** → Credentials → API key |
| `client_secret.json` | Same project → OAuth client ID → **Web application**, redirect URI `{BASE_URL}/oauth/youtube/callback`. On the OAuth consent screen, add your Google account as a test user. Save the downloaded JSON as `client_secret.json` in the project root. |
| Dashboard password | `python -m app.cli hash-password` → paste the result into `ADMIN_PASSWORD_HASH='…'` (keep the quotes) |

Then set `MOCK_EXTERNAL=false`, restart, and click **Connect YouTube** on the dashboard.

Optional: put royalty-free music files in `assets/music/`. A random track is mixed in quietly (on Claude-cartoon videos it's the only audio).

## Daily schedule

The built-in scheduler runs on the cron expression set in the dashboard (default `0 9 * * *` = 09:00 Europe/Tallinn), as long as the server is running. Keep it running with Docker (`restart: unless-stopped`) or a systemd service.

If you'd rather use system cron, turn off **Run automatically** and add:
```
0 9 * * * cd /path/to/autoshorts && .venv/bin/python -m app.cli run >> data/cron.log 2>&1
```
Use one or the other, not both.

## Things to know

- **New API projects upload as private.** YouTube locks uploads from unverified API projects to private until the project passes YouTube's API compliance audit. Apply for the audit in Google Cloud before relying on public uploads.
- **Quota.** The default is 10,000 units/day. One upload costs about 1,600 units and each trend search 100, so the defaults (4 searches + up to 3 uploads) fit comfortably.
- **Cost.** Higgsfield and Veo both bill per second of video. 3 shots × 5 s = 15 s per Short; a 3-minute long-form video is ~180 s of generation, so check current prices before turning on long-form or raising videos per run. `HF_MODEL` / `VEO_MODEL` select the model (e.g. `veo-3.1-fast-generate-preview` is cheaper); `HF_EXTRA_ARGS` / `VEO_EXTRA_ARGS` pass model-specific options.
- **Channel health.** Mass-produced AI content can get demonetized under YouTube's "inauthentic/repetitious content" policy. The review step and the daily upload cap are there so a human stays in the loop. Keep them on until you trust the output.
- Change the niche, search terms and regions in `.env` (`CHANNEL_NICHE`, `TREND_QUERIES`, `TREND_REGIONS`).

## Layout

```
app/
  main.py        FastAPI: auth, dashboard API, SSE live log, YouTube OAuth, scheduler
  pipeline.py    run orchestration + engine fallback (chosen engine → other engine → Claude)
  trends.py      viral discovery
  claude_ai.py   concepts + SVG storyboards
  engines.py     shared engine errors (OutOfCredits) + aspect ratios
  higgsfield.py  Higgsfield REST client (credit-exhaustion detection)
  google_flow.py Google Flow / Veo client via the Gemini API (quota/billing detection)
  assemble.py    ffmpeg stitching / cartoon animation, chapter titles + timestamps
  youtube.py     OAuth + upload
  cli.py         `run` and `hash-password`
  static/        dashboard (login, index, app.js, style.css)
```
