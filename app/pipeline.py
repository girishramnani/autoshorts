"""Orchestrates a run: discover -> ideate -> generate (Higgsfield, or Claude fallback) -> review -> upload."""
import json
import shutil
import threading
import time
from pathlib import Path

from . import assemble, claude_ai, config, db, google_flow, higgsfield, trends, youtube
from .engines import ASPECT, OutOfCredits

ENGINES = {higgsfield.NAME: higgsfield, google_flow.NAME: google_flow}

_run_lock = threading.Lock()
_upload_lock = threading.Lock()


def is_running() -> bool:
    return _run_lock.locked()


def _credits_exhausted(engine) -> bool:
    """An engine said 'out of credits' recently -> skip it for 12 h."""
    return time.time() < db.kv_get(engine.KV_FLAG, 0)


def _mark_credits_exhausted(engine) -> None:
    db.kv_set(engine.KV_FLAG, time.time() + 12 * 3600)


def clear_credit_flag(name: str | None = None) -> None:
    for eng in ENGINES.values():
        if name in (None, eng.NAME):
            db.kv_set(eng.KV_FLAG, 0)


def engine_order(s: dict) -> list:
    """Usable AI video engines, preferred one first. Empty -> Claude cartoon fallback."""
    if s.get("force_claude_fallback"):
        return []
    pref = s.get("video_engine", higgsfield.NAME)
    ordered = sorted(ENGINES.values(), key=lambda e: e.NAME != pref)
    return [e for e in ordered if (e.configured() or config.MOCK) and not _credits_exhausted(e)]


def _clip_seconds(s: dict) -> int:
    order = engine_order(s)
    return order[0].clip_seconds() if order else 5


def _uploads_today() -> int:
    start = time.time() - 24 * 3600
    return db.one("SELECT COUNT(*) n FROM videos WHERE youtube_id IS NOT NULL AND updated_at>?",
                  (start,))["n"]


def start_run(trigger: str = "manual") -> int | None:
    if not _run_lock.acquire(blocking=False):
        return None
    run_id = db.execute("INSERT INTO runs (created_at, trigger, status, stage) VALUES (?,?,?,?)",
                        (time.time(), trigger, "running", "discover"))
    threading.Thread(target=_run, args=(run_id,), daemon=True).start()
    return run_id


def _run(run_id: int) -> None:
    log = lambda m, level="info": db.log(m, run_id=run_id, level=level)
    try:
        s = db.get_settings()
        # 1. discover
        log("🔎 Looking for viral pet videos")
        found = trends.discover(log)
        for t in found:
            db.execute("INSERT INTO trends (run_id, source, title, url, views, velocity, tags) "
                       "VALUES (?,?,?,?,?,?,?)", (run_id, t["source"], t["title"], t["url"],
                                                  t["views"], t["velocity"], json.dumps(t["tags"])))
        log(f"Found {len(found)} trending items")
        db.update("runs", run_id, stage="ideate", progress=0.15)

        # 2. ideate with Claude
        fmt = s.get("video_format", "short")
        clip_secs = _clip_seconds(s)
        long_clips = max(4, min(s["long_max_clips"], round(s["long_minutes"] * 60 / clip_secs)))
        log(f"🧠 Claude is writing original {'long-form' if fmt == 'long' else 'Shorts'} concepts"
            + (f" (~{long_clips} clips × {clip_secs} s)" if fmt == "long" else ""))
        ideas = claude_ai.ideate(found, s["videos_per_run"], s["max_shots"], fmt, clip_secs, long_clips)
        log(f"Claude proposed {len(ideas)} concept(s): " + " | ".join(i["title"] for i in ideas))
        vids = []
        for idea in ideas:
            vid = db.execute(
                "INSERT INTO videos (run_id, created_at, updated_at, title, description, tags, concept, "
                "status, stage, format) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (run_id, time.time(), time.time(), idea["title"], idea.get("description", ""),
                 json.dumps(idea.get("tags", [])), json.dumps(idea), "queued", "queued",
                 idea.get("format", fmt)))
            vids.append((vid, idea))
        db.update("runs", run_id, stage="generate", progress=0.25)

        # 3..5 per video
        for n, (vid, idea) in enumerate(vids):
            _make_video(run_id, vid, idea, s)
            db.update("runs", run_id, progress=0.25 + 0.75 * (n + 1) / len(vids))

        statuses = [db.one("SELECT status FROM videos WHERE id=?", (v,))["status"] for v, _ in vids]
        final = "awaiting_review" if "awaiting_review" in statuses else (
            "failed" if all(x == "failed" for x in statuses) else "completed")
        db.update("runs", run_id, status=final, stage="done", progress=1, finished_at=time.time())
        log(f"✅ Run finished: {final}")
    except Exception as e:
        db.update("runs", run_id, status="failed", error=str(e)[:1000], finished_at=time.time())
        log(f"❌ Run failed: {e}", "error")
    finally:
        _run_lock.release()


def _make_video(run_id: int, vid: int, idea: dict, s: dict) -> None:
    vlog = lambda m, level="info": db.log(m, run_id=run_id, video_id=vid, level=level)
    work = config.MEDIA_DIR / f"video_{vid}"
    work.mkdir(parents=True, exist_ok=True)
    out = config.MEDIA_DIR / f"video_{vid}.mp4"
    try:
        if not _ai_video(vid, idea, work, out, vlog, s):
            _claude_video(vid, idea, work, out, vlog)

        if s["require_approval"]:
            db.update("videos", vid, status="awaiting_review", stage="review", progress=1)
            vlog("👀 Ready for review on the dashboard")
        else:
            upload_video(vid)
    except Exception as e:
        db.update("videos", vid, status="failed", error=str(e)[:1000])
        vlog(f"❌ Video failed: {e}", "error")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _ai_video(vid, idea, work: Path, out: Path, vlog, s: dict) -> bool:
    """Render every shot with the preferred engine, moving on to the next engine if one runs
    out of credits mid-video (clips already made are kept). False -> use the Claude fallback."""
    fmt = idea.get("format", "short")
    shots = idea.get("shots", [])
    engines = engine_order(s)
    if not engines or not shots:
        return False
    clips: list[Path] = []
    used = []
    while len(clips) < len(shots):
        if not engines:
            vlog("💸 Every AI video engine is out of credits. Switching to the Claude cartoon fallback.", "warn")
            return False
        eng = engines[0]
        if eng.NAME not in used:
            used.append(eng.NAME)
            db.update("videos", vid, engine="+".join(used), status="generating", stage="generate")
        i = len(clips)
        vlog(f"🎬 {eng.LABEL} shot {i + 1}/{len(shots)}: {shots[i]['prompt'][:90]}…")
        try:
            clips.append(eng.generate_clip(shots[i]["prompt"], work / f"clip_{i}.mp4", ASPECT[fmt],
                                           on_status=lambda st, i=i: vlog(f"shot {i + 1}: {st}")))
        except OutOfCredits as e:
            _mark_credits_exhausted(eng)
            vlog(f"💸 {eng.LABEL} credits exhausted ({e}). Trying the next engine.", "warn")
            engines.pop(0)
            continue
        db.update("videos", vid, progress=0.8 * len(clips) / len(shots))
    db.update("videos", vid, status="assembling", stage="assemble")
    vlog(f"✂️ Stitching {len(clips)} clips")
    titles = [c["title"] for c in idea.get("chapters", [])]
    info = assemble.stitch_clips(clips, idea.get("hook", ""), work, out, fmt,
                                 chapter_of=[sh.get("chapter", 0) for sh in shots], chapter_titles=titles)
    _finalise(vid, idea, out, info, vlog)
    return True


def _claude_video(vid, idea, work: Path, out: Path, vlog) -> None:
    fmt = idea.get("format", "short")
    db.update("videos", vid, engine="claude", status="generating", stage="generate", progress=0.1)
    n_ch = len(idea.get("chapters", []))
    vlog("🎨 Claude is drawing the storyboard (SVG scenes)"
         + (f", one chapter at a time ({n_ch} chapters)" if fmt == "long" else ""))
    scenes = claude_ai.storyboard(idea)
    if not scenes:
        raise RuntimeError("Claude returned no usable scenes")
    db.update("videos", vid, status="assembling", stage="assemble", progress=0.6)
    vlog(f"✂️ Animating {len(scenes)} scenes")
    info = assemble.animate_scenes(scenes, work, out, fmt,
                                   chapter_titles=[c["title"] for c in idea.get("chapters", [])],
                                   hook=idea.get("hook", "") if fmt == "long" else "")
    _finalise(vid, idea, out, info, vlog)


def _finalise(vid, idea, out: Path, info: dict, vlog) -> None:
    """Record the file; for long-form, append YouTube chapter timestamps to the description."""
    fields = {"file_path": str(out), "progress": 0.95}
    if idea.get("format") == "long":
        titles = [c["title"] for c in idea.get("chapters", [])][:len(info["chapter_starts"])]
        chapters = assemble.youtube_chapters(titles, info["chapter_starts"], info["duration"])
        if chapters:
            desc = db.one("SELECT description FROM videos WHERE id=?", (vid,))["description"] or ""
            fields["description"] = f"{desc.rstrip()}\n\nChapters:\n{chapters}"
        vlog(f"📏 Long-form video: {int(info['duration'] // 60)}:{int(info['duration'] % 60):02d}"
             + (f", {len(titles)} chapters" if chapters else ""))
    db.update("videos", vid, **fields)


def upload_video(vid: int) -> None:
    v = db.one("SELECT * FROM videos WHERE id=?", (vid,))
    vlog = lambda m, level="info": db.log(m, run_id=v["run_id"], video_id=vid, level=level)
    s = db.get_settings()
    with _upload_lock:
        if _uploads_today() >= s["max_uploads_per_day"]:
            db.update("videos", vid, status="awaiting_review", error="daily upload limit reached")
            vlog("⏸ Daily upload limit reached - left in review queue", "warn")
            return
        try:
            db.update("videos", vid, status="uploading", stage="upload")
            fmt = v.get("format") or "short"
            vlog(f"📤 Uploading {'long-form video' if fmt == 'long' else 'Short'} to YouTube ({s['privacy']})")
            yt_id = youtube.upload(v["file_path"], v["title"], v["description"], json.loads(v["tags"]),
                                   s["privacy"], on_progress=lambda p: db.update("videos", vid, progress=p),
                                   fmt=fmt)
            db.update("videos", vid, status="uploaded", stage="done", progress=1, youtube_id=yt_id, error=None)
            vlog(f"🎉 Uploaded: {youtube.watch_url(yt_id, fmt)}")
            _refresh_run_status(v["run_id"])
        except Exception as e:
            db.update("videos", vid, status="failed", error=str(e)[:1000])
            vlog(f"❌ Upload failed: {e}", "error")


def _refresh_run_status(run_id: int) -> None:
    """After review actions, a run is 'completed' once nothing is waiting for review."""
    run = db.one("SELECT status FROM runs WHERE id=?", (run_id,))
    if run and run["status"] == "awaiting_review":
        waiting = db.one("SELECT COUNT(*) n FROM videos WHERE run_id=? AND status IN "
                         "('awaiting_review','uploading')", (run_id,))["n"]
        if not waiting:
            db.update("runs", run_id, status="completed")
