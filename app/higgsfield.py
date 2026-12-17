"""Higgsfield REST client: submit -> poll status_url -> download video."""
import json
import subprocess
import time
from pathlib import Path

import requests

from . import config
from .engines import EngineError, OutOfCredits

NAME = "higgsfield"
LABEL = "Higgsfield"
KV_FLAG = "hf_out_of_credits_until"
TERMINAL_FAIL = {"failed", "nsfw", "canceled"}
CREDIT_WORDS = ("insufficient", "balance", "credit", "quota", "payment required", "top up", "funds")


class HiggsfieldError(EngineError):
    pass


def _headers() -> dict:
    return {"Authorization": f"Key {config.HF_API_KEY_ID}:{config.HF_API_KEY_SECRET}",
            "Content-Type": "application/json"}


def _raise_for(r: requests.Response) -> None:
    if r.ok:
        return
    body = r.text[:500]
    if r.status_code == 402 or any(w in body.lower() for w in CREDIT_WORDS):
        raise OutOfCredits(f"Higgsfield {r.status_code}: {body}")
    raise HiggsfieldError(f"Higgsfield {r.status_code}: {body}")


def configured() -> bool:
    return bool(config.HF_API_KEY_ID and config.HF_API_KEY_SECRET)


def clip_seconds() -> int:
    return config.HF_CLIP_SECONDS


def generate_clip(prompt: str, out: Path, aspect: str = "9:16", on_status=None) -> Path:
    """Generate one clip (9:16 or 16:9) and save it to `out`."""
    duration = clip_seconds()
    if config.MOCK:
        size = "720x1280" if aspect == "9:16" else "1280x720"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"testsrc2=size={size}:rate=30:duration={duration}",
                        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(out)], check=True)
        return out

    args = {"prompt": prompt, "duration": duration, "aspect_ratio": aspect,
            "resolution": config.HF_RESOLUTION, "generate_audio": config.HF_GENERATE_AUDIO}
    args.update(json.loads(config.HF_EXTRA_ARGS or "{}"))
    r = requests.post(f"{config.HF_BASE_URL}/{config.HF_MODEL}", headers=_headers(), json=args, timeout=60)
    _raise_for(r)
    job = r.json()
    status_url = job.get("status_url") or f"{config.HF_BASE_URL}/requests/{job['request_id']}/status"

    deadline = time.time() + config.HF_TIMEOUT_MIN * 60
    last = None
    while time.time() < deadline:
        time.sleep(6)
        s = requests.get(status_url, headers=_headers(), timeout=30)
        _raise_for(s)
        data = s.json()
        status = data.get("status")
        if status != last and on_status:
            on_status(status)
        last = status
        if status == "completed":
            url = (data.get("video") or {}).get("url")
            if not url:
                raise HiggsfieldError(f"completed without video url: {str(data)[:300]}")
            with requests.get(url, stream=True, timeout=120) as dl:
                dl.raise_for_status()
                with open(out, "wb") as f:
                    for chunk in dl.iter_content(1 << 20):
                        f.write(chunk)
            return out
        if status in TERMINAL_FAIL:
            raise HiggsfieldError(f"generation {status}: {str(data)[:300]}")
    raise HiggsfieldError("timed out waiting for Higgsfield")
