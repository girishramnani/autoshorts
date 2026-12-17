"""FastAPI app: login, dashboard API, live progress (SSE), YouTube OAuth, daily scheduler."""
import asyncio
import json
import time
from collections import defaultdict
from pathlib import Path

import bcrypt
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import config, db, google_flow, higgsfield, pipeline, youtube

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="AutoShorts")
app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, same_site="strict",
                   https_only=config.BASE_URL.startswith("https"), max_age=7 * 24 * 3600)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
scheduler = BackgroundScheduler(timezone=config.TIMEZONE)


# ------------------------------------------------------------------ auth
_fails: dict[str, list[float]] = defaultdict(list)


def _check_password(pw: str) -> bool:
    if config.ADMIN_PASSWORD_HASH:
        return bcrypt.checkpw(pw.encode(), config.ADMIN_PASSWORD_HASH.encode())
    return bool(config.ADMIN_PASSWORD) and pw == config.ADMIN_PASSWORD


def require_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "login required")
    return user


@app.post("/api/login")
async def login(request: Request):
    ip = request.client.host if request.client else "?"
    _fails[ip] = [t for t in _fails[ip] if t > time.time() - 600]
    if len(_fails[ip]) >= 5:
        raise HTTPException(429, "Too many attempts, try again in 10 minutes")
    body = await request.json()
    if body.get("username") == config.ADMIN_USERNAME and _check_password(body.get("password", "")):
        request.session["user"] = config.ADMIN_USERNAME
        _fails.pop(ip, None)
        return {"ok": True}
    _fails[ip].append(time.time())
    raise HTTPException(401, "Wrong username or password")


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


# ------------------------------------------------------------------ pages
@app.get("/")
def index(request: Request):
    if not request.session.get("user"):
        return RedirectResponse("/login")
    return FileResponse(STATIC / "index.html")


@app.get("/login")
def login_page():
    return FileResponse(STATIC / "login.html")


# ------------------------------------------------------------------ dashboard API
@app.get("/api/status")
def status(user=Depends(require_user)):
    job = scheduler.get_job("daily")
    until = db.kv_get(higgsfield.KV_FLAG, 0)
    veo_until = db.kv_get(google_flow.KV_FLAG, 0)
    return {
        "user": user, "mock": config.MOCK, "running": pipeline.is_running(),
        "youtube": {"connected": youtube.connected(), "channel": db.kv_get("youtube_channel")},
        "higgsfield": {"configured": higgsfield.configured() or config.MOCK,
                       "out_of_credits_until": until if until > time.time() else None},
        "google_flow": {"configured": google_flow.configured() or config.MOCK, "model": config.VEO_MODEL,
                        "out_of_credits_until": veo_until if veo_until > time.time() else None},
        "claude": {"configured": bool(config.ANTHROPIC_API_KEY) or config.MOCK, "model": config.CLAUDE_MODEL},
        "next_run": job.next_run_time.isoformat() if job and job.next_run_time else None,
        "settings": db.get_settings(), "timezone": config.TIMEZONE,
    }


@app.put("/api/settings")
async def save_settings(request: Request, user=Depends(require_user)):
    body = await request.json()
    s = db.get_settings()
    for k in config.DEFAULT_SETTINGS:
        if k in body:
            s[k] = type(config.DEFAULT_SETTINGS[k])(body[k])
    if s["privacy"] not in ("private", "unlisted", "public"):
        raise HTTPException(400, "privacy must be private, unlisted or public")
    try:
        CronTrigger.from_crontab(s["schedule_cron"], timezone=config.TIMEZONE)
    except ValueError as e:
        raise HTTPException(400, f"Bad cron expression: {e}")
    if s["video_engine"] not in pipeline.ENGINES:
        raise HTTPException(400, "video_engine must be higgsfield or google_flow")
    if s["video_format"] not in ("short", "long"):
        raise HTTPException(400, "video_format must be short or long")
    s["videos_per_run"] = max(1, min(s["videos_per_run"], 5))
    s["max_shots"] = max(1, min(s["max_shots"], 6))
    s["long_minutes"] = max(1, min(s["long_minutes"], 20))
    s["long_max_clips"] = max(4, min(s["long_max_clips"], 150))
    db.kv_set("settings", s)
    _schedule()
    return s


@app.post("/api/higgsfield/reset-credits")
def reset_credits(user=Depends(require_user)):
    pipeline.clear_credit_flag(higgsfield.NAME)
    return {"ok": True}


@app.post("/api/google-flow/reset-credits")
def reset_veo_credits(user=Depends(require_user)):
    pipeline.clear_credit_flag(google_flow.NAME)
    return {"ok": True}


@app.post("/api/runs")
def new_run(user=Depends(require_user)):
    run_id = pipeline.start_run("manual")
    if run_id is None:
        raise HTTPException(409, "A run is already in progress")
    return {"run_id": run_id}


@app.get("/api/runs")
def list_runs(user=Depends(require_user)):
    runs = db.query("SELECT * FROM runs ORDER BY id DESC LIMIT 20")
    for r in runs:
        r["videos"] = db.query("SELECT id, title, engine, format, status, stage, progress, youtube_id, error, "
                               "file_path IS NOT NULL AS has_file FROM videos WHERE run_id=?", (r["id"],))
    return runs


@app.get("/api/runs/{run_id}/trends")
def run_trends(run_id: int, user=Depends(require_user)):
    return db.query("SELECT * FROM trends WHERE run_id=? ORDER BY velocity DESC", (run_id,))


@app.get("/api/videos/{vid}")
def video_detail(vid: int, user=Depends(require_user)):
    v = db.one("SELECT * FROM videos WHERE id=?", (vid,))
    if not v:
        raise HTTPException(404)
    v["tags"] = json.loads(v["tags"] or "[]")
    v["concept"] = json.loads(v["concept"] or "{}")
    return v


@app.patch("/api/videos/{vid}")
async def edit_video(vid: int, request: Request, user=Depends(require_user)):
    body = await request.json()
    fields = {k: body[k] for k in ("title", "description") if k in body}
    if "tags" in body:
        fields["tags"] = json.dumps(body["tags"])
    if fields:
        db.update("videos", vid, **fields)
    return {"ok": True}


@app.post("/api/videos/{vid}/approve")
def approve(vid: int, user=Depends(require_user)):
    v = db.one("SELECT status FROM videos WHERE id=?", (vid,))
    if not v or v["status"] not in ("awaiting_review", "failed"):
        raise HTTPException(400, "Video is not waiting for review")
    import threading
    threading.Thread(target=pipeline.upload_video, args=(vid,), daemon=True).start()
    return {"ok": True}


@app.post("/api/videos/{vid}/reject")
def reject(vid: int, user=Depends(require_user)):
    v = db.one("SELECT run_id FROM videos WHERE id=?", (vid,))
    if not v:
        raise HTTPException(404)
    db.update("videos", vid, status="rejected", stage="done")
    db.log("🗑 Rejected by reviewer", run_id=v["run_id"], video_id=vid)
    pipeline._refresh_run_status(v["run_id"])
    return {"ok": True}


@app.get("/media/{vid}.mp4")
def media(vid: int, user=Depends(require_user)):
    v = db.one("SELECT file_path FROM videos WHERE id=?", (vid,))
    if not v or not v["file_path"] or not Path(v["file_path"]).exists():
        raise HTTPException(404)
    return FileResponse(v["file_path"], media_type="video/mp4")


@app.get("/api/events")
async def events(request: Request, after: int = 0, user=Depends(require_user)):
    """Server-sent events: streams new log lines; the page refreshes run cards on each one."""
    async def gen():
        last = after or (db.one("SELECT MAX(id) m FROM logs")["m"] or 0) - 50
        while not await request.is_disconnected():
            rows = db.query("SELECT * FROM logs WHERE id>? ORDER BY id LIMIT 200", (last,))
            for r in rows:
                last = r["id"]
                yield f"data: {json.dumps(r)}\n\n"
            if not rows:
                yield ": ping\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ YouTube OAuth
@app.get("/oauth/youtube/start")
def yt_start(request: Request, user=Depends(require_user)):
    if not Path(config.GOOGLE_CLIENT_SECRETS).exists():
        return JSONResponse({"detail": f"Missing {config.GOOGLE_CLIENT_SECRETS} - see README"}, 400)
    url, state, verifier = youtube.auth_url()
    request.session["yt_state"], request.session["yt_verifier"] = state, verifier
    return RedirectResponse(url)


@app.get("/oauth/youtube/callback")
def yt_callback(request: Request, user=Depends(require_user)):
    state = request.session.pop("yt_state", None)
    if not state or request.query_params.get("state") != state:
        raise HTTPException(400, "OAuth state mismatch")
    url = f"{config.BASE_URL}{request.url.path}?{request.url.query}"
    youtube.finish_auth(state, request.session.pop("yt_verifier", ""), url)
    return RedirectResponse("/")


@app.post("/api/youtube/disconnect")
def yt_disconnect(user=Depends(require_user)):
    youtube.disconnect()
    return {"ok": True}


# ------------------------------------------------------------------ scheduler
def _scheduled_run():
    if pipeline.start_run("schedule") is None:
        db.log("⏭ Scheduled run skipped: another run is in progress", level="warn")


def _schedule():
    s = db.get_settings()
    if scheduler.get_job("daily"):
        scheduler.remove_job("daily")
    if s["schedule_enabled"]:
        scheduler.add_job(_scheduled_run, CronTrigger.from_crontab(s["schedule_cron"], timezone=config.TIMEZONE),
                          id="daily", misfire_grace_time=3600, coalesce=True)


@app.on_event("startup")
def startup():
    db.init()
    _schedule()
    scheduler.start()
    if not (config.ADMIN_PASSWORD_HASH or config.ADMIN_PASSWORD):
        print("WARNING: set ADMIN_PASSWORD_HASH (or ADMIN_PASSWORD) in .env, login is disabled until then")


@app.on_event("shutdown")
def shutdown():
    scheduler.shutdown(wait=False)
