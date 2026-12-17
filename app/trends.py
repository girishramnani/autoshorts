"""Find what's going viral right now (metadata only - nothing is downloaded or re-uploaded)."""
import datetime as dt
import random

import requests

from . import config

YT = "https://www.googleapis.com/youtube/v3"


def _hours_since(iso: str) -> float:
    t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return max((dt.datetime.now(dt.timezone.utc) - t).total_seconds() / 3600, 1.0)


def _video_stats(ids: list[str]) -> list[dict]:
    if not ids:
        return []
    r = requests.get(f"{YT}/videos", params={
        "part": "snippet,statistics", "id": ",".join(ids[:50]), "key": config.YOUTUBE_API_KEY,
    }, timeout=20)
    r.raise_for_status()
    out = []
    for it in r.json().get("items", []):
        sn, st = it["snippet"], it.get("statistics", {})
        views = int(st.get("viewCount", 0))
        out.append({
            "source": "youtube",
            "title": sn["title"],
            "url": f"https://www.youtube.com/watch?v={it['id']}",
            "views": views,
            "velocity": round(views / _hours_since(sn["publishedAt"]), 1),
            "tags": sn.get("tags", [])[:10],
        })
    return out


def youtube_most_popular(region: str) -> list[dict]:
    """chart=mostPopular in the Pets & Animals category (1 quota unit)."""
    r = requests.get(f"{YT}/videos", params={
        "part": "id", "chart": "mostPopular", "regionCode": region,
        "videoCategoryId": config.TREND_CATEGORY_ID, "maxResults": 25,
        "key": config.YOUTUBE_API_KEY,
    }, timeout=20)
    if r.status_code == 404:  # category chart not available in this region
        return []
    r.raise_for_status()
    return _video_stats([i["id"] for i in r.json().get("items", [])])


def youtube_recent_hits(q: str, hours: int = 72) -> list[dict]:
    """Short videos from the last few days, ordered by views (100 quota units)."""
    after = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = requests.get(f"{YT}/search", params={
        "part": "id", "type": "video", "q": q, "order": "viewCount",
        "videoDuration": "short", "publishedAfter": after, "maxResults": 25,
        "key": config.YOUTUBE_API_KEY,
    }, timeout=20)
    r.raise_for_status()
    return _video_stats([i["id"]["videoId"] for i in r.json().get("items", [])])


def reddit_top(sub: str = "aww") -> list[dict]:
    r = requests.get(f"https://www.reddit.com/r/{sub}/top.json", params={"t": "day", "limit": 25},
                     headers={"User-Agent": "autoshorts/1.0"}, timeout=20)
    r.raise_for_status()
    out = []
    for p in r.json()["data"]["children"]:
        d = p["data"]
        hours = max((dt.datetime.now().timestamp() - d["created_utc"]) / 3600, 1)
        out.append({"source": f"reddit/{sub}", "title": d["title"],
                    "url": "https://reddit.com" + d["permalink"], "views": d["ups"],
                    "velocity": round(d["ups"] / hours, 1), "tags": []})
    return out


def _mock() -> list[dict]:
    ideas = ["Cat discovers the vacuum is not a monster", "Golden retriever fails at hide and seek",
             "Hamster speedruns the maze", "Parrot imitates the microwave beep",
             "Dog sees snow for the first time", "Cat vs cucumber, the rematch",
             "Corgi tries to climb stairs backwards", "Bunny zoomies at 3am"]
    return [{"source": "mock", "title": t, "url": "https://example.com", "views": random.randint(100_000, 5_000_000),
             "velocity": random.randint(5_000, 200_000), "tags": ["pets", "funny"]} for t in ideas]


def discover(log) -> list[dict]:
    if config.MOCK:
        return _mock()
    items: list[dict] = []
    if config.YOUTUBE_API_KEY:
        for region in config.TREND_REGIONS:
            try:
                items += youtube_most_popular(region)
            except Exception as e:  # keep going on partial failures
                log(f"mostPopular {region} failed: {e}", level="warn")
        for q in config.TREND_QUERIES:
            try:
                items += youtube_recent_hits(q)
            except Exception as e:
                log(f"search '{q}' failed: {e}", level="warn")
    else:
        log("YOUTUBE_API_KEY not set - skipping YouTube trends", level="warn")
    if config.USE_REDDIT:
        try:
            items += reddit_top("aww") + reddit_top("AnimalsBeingDerps")
        except Exception as e:
            log(f"reddit failed: {e}", level="warn")
    seen, uniq = set(), []
    for it in sorted(items, key=lambda x: x["velocity"], reverse=True):
        if it["url"] not in seen:
            seen.add(it["url"])
            uniq.append(it)
    return uniq[:40]
