"""Google Flow engine: Veo (the model behind Flow) through the Gemini API.

Flow (labs.google/flow) is a web app with no public API, so this calls the same Veo
models directly with a Gemini API key from aistudio.google.com (billing enabled).
"""
import json
import subprocess
import time
from pathlib import Path

from . import config
from .engines import EngineError, OutOfCredits

NAME = "google_flow"
LABEL = "Google Flow (Veo)"
KV_FLAG = "veo_out_of_credits_until"
CREDIT_WORDS = ("billing", "quota", "resource_exhausted", "insufficient", "credit", "payment")


class VeoError(EngineError):
    pass


def configured() -> bool:
    return bool(config.GEMINI_API_KEY)


def clip_seconds() -> int:
    s = config.VEO_CLIP_SECONDS
    return s if s in (4, 6, 8) else 8


def _client():
    from google import genai
    return genai.Client(api_key=config.GEMINI_API_KEY)


def _classify(e: Exception) -> Exception:
    """Turn a google-genai error into OutOfCredits (quota/billing) or VeoError."""
    code = getattr(e, "code", None)
    text = f"{getattr(e, 'status', '')} {getattr(e, 'message', '')} {e}".lower()
    if code in (402, 429) or any(w in text for w in CREDIT_WORDS):
        return OutOfCredits(f"Veo {code}: {str(e)[:400]}")
    return VeoError(f"Veo {code}: {str(e)[:400]}")


def _submit(client, prompt: str, aspect: str):
    from google.genai import types
    cfg = {"aspect_ratio": aspect, "duration_seconds": clip_seconds(),
           "resolution": config.VEO_RESOLUTION, "number_of_videos": 1}
    if config.VEO_NEGATIVE_PROMPT:
        cfg["negative_prompt"] = config.VEO_NEGATIVE_PROMPT
    cfg.update(json.loads(config.VEO_EXTRA_ARGS or "{}"))
    return client.models.generate_videos(model=config.VEO_MODEL, prompt=prompt,
                                         config=types.GenerateVideosConfig(**cfg))


def generate_clip(prompt: str, out: Path, aspect: str = "9:16", on_status=None) -> Path:
    """Generate one Veo clip (9:16 or 16:9, with native audio) and save it to `out`."""
    duration = clip_seconds()
    if config.MOCK:
        size = "720x1280" if aspect == "9:16" else "1280x720"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"smptehdbars=size={size}:rate=30:duration={duration}", "-f", "lavfi", "-i",
                        f"sine=frequency=440:duration={duration}", "-c:v", "libx264", "-preset",
                        "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out)], check=True)
        return out

    from google.genai import errors
    client = _client()
    try:
        try:
            op = _submit(client, prompt, aspect)
        except errors.APIError as e:
            if getattr(e, "code", None) != 429:
                raise
            # 429 is often a per-minute rate limit: wait once before treating it as exhausted quota
            if on_status:
                on_status("rate limited, retrying in 60 s")
            time.sleep(60)
            op = _submit(client, prompt, aspect)
        if on_status:
            on_status("submitted")

        deadline = time.time() + config.VEO_TIMEOUT_MIN * 60
        while not op.done:
            if time.time() > deadline:
                raise VeoError("timed out waiting for Veo")
            time.sleep(10)
            op = client.operations.get(op)
        if on_status:
            on_status("completed")
    except errors.APIError as e:
        raise _classify(e) from e

    if getattr(op, "error", None):
        err = op.error if isinstance(op.error, dict) else {"message": str(op.error)}
        text = json.dumps(err).lower()
        if any(w in text for w in CREDIT_WORDS):
            raise OutOfCredits(f"Veo: {text[:400]}")
        raise VeoError(f"Veo generation failed: {text[:400]}")
    videos = getattr(op.response, "generated_videos", None) or []
    if not videos:
        reasons = getattr(op.response, "rai_media_filtered_reasons", None)
        raise VeoError(f"Veo returned no video (safety filter?): {reasons}")
    video = videos[0].video
    client.files.download(file=video)
    video.save(str(out))
    return out
