"""Central configuration, read from environment / .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
MEDIA_DIR = DATA_DIR / "media"
DB_PATH = DATA_DIR / "autoshorts.db"
DATA_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

# --- Dashboard / auth ---
BASE_URL = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-please-32-random-chars")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD_HASH = os.getenv("ADMIN_PASSWORD_HASH", "")  # bcrypt hash (preferred)
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")  # plain fallback for local use only
TIMEZONE = os.getenv("TIMEZONE", "Europe/Tallinn")

# --- Mock mode: fake every external service so you can try the dashboard ---
MOCK = _bool("MOCK_EXTERNAL", False)

# --- Channel ---
CHANNEL_NICHE = os.getenv(
    "CHANNEL_NICHE",
    "funny and wholesome pet moments (cats, dogs, small animals) in the style of "
    "Daily Dose of Internet: short, surprising, feel-good, family friendly",
)
TREND_QUERIES = [q.strip() for q in os.getenv(
    "TREND_QUERIES", "funny pets #shorts,funny cat,funny dog,cute animals #shorts"
).split(",") if q.strip()]
TREND_REGIONS = [r.strip() for r in os.getenv("TREND_REGIONS", "US,GB").split(",") if r.strip()]
TREND_CATEGORY_ID = os.getenv("TREND_CATEGORY_ID", "15")  # 15 = Pets & Animals
USE_REDDIT = _bool("USE_REDDIT", False)

# --- Claude ---
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")

# --- Higgsfield ---
HF_API_KEY_ID = os.getenv("HF_API_KEY_ID", "")
HF_API_KEY_SECRET = os.getenv("HF_API_KEY_SECRET", "")
HF_BASE_URL = os.getenv("HF_BASE_URL", "https://api.higgsfield.ai")
HF_MODEL = os.getenv("HF_MODEL", "bytedance/seedance-2.0/text-to-video")
HF_RESOLUTION = os.getenv("HF_RESOLUTION", "720p")
HF_GENERATE_AUDIO = _bool("HF_GENERATE_AUDIO", True)
HF_EXTRA_ARGS = os.getenv("HF_EXTRA_ARGS", "{}")  # JSON merged into every request
HF_TIMEOUT_MIN = int(os.getenv("HF_TIMEOUT_MIN", "20"))
HF_CLIP_SECONDS = int(os.getenv("HF_CLIP_SECONDS", "5"))

# --- Google Flow (Veo via the Gemini API; Flow's web app has no public API) ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")
VEO_MODEL = os.getenv("VEO_MODEL", "veo-3.1-generate-preview")
VEO_RESOLUTION = os.getenv("VEO_RESOLUTION", "720p")
VEO_CLIP_SECONDS = int(os.getenv("VEO_CLIP_SECONDS", "8"))  # Veo 3.1 accepts 4, 6 or 8
VEO_NEGATIVE_PROMPT = os.getenv("VEO_NEGATIVE_PROMPT", "text, watermark, logo, distorted animals, gore")
VEO_EXTRA_ARGS = os.getenv("VEO_EXTRA_ARGS", "{}")  # JSON merged into GenerateVideosConfig
VEO_TIMEOUT_MIN = int(os.getenv("VEO_TIMEOUT_MIN", "20"))

# --- YouTube ---
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")  # for reading trends
GOOGLE_CLIENT_SECRETS = os.getenv("GOOGLE_CLIENT_SECRETS", str(ROOT / "client_secret.json"))

# --- Defaults for dashboard-editable settings (stored in DB after first edit) ---
DEFAULT_SETTINGS = {
    "schedule_enabled": _bool("SCHEDULE_ENABLED", True),
    "schedule_cron": os.getenv("SCHEDULE_CRON", "0 9 * * *"),  # daily 09:00 local
    "videos_per_run": int(os.getenv("VIDEOS_PER_RUN", "1")),
    "max_shots": int(os.getenv("MAX_SHOTS", "3")),
    "privacy": os.getenv("YT_PRIVACY", "private"),  # private | unlisted | public
    "require_approval": _bool("REQUIRE_APPROVAL", True),
    "max_uploads_per_day": int(os.getenv("MAX_UPLOADS_PER_DAY", "3")),
    "force_claude_fallback": False,
    # "higgsfield" or "google_flow": which AI video engine to try first
    "video_engine": os.getenv("VIDEO_ENGINE", "higgsfield"),
    # "short" = vertical YouTube Short, "long" = horizontal long-form video with chapters
    "video_format": os.getenv("VIDEO_FORMAT", "short"),
    "long_minutes": int(os.getenv("LONG_MINUTES", "3")),       # target length of long-form videos
    "long_max_clips": int(os.getenv("LONG_MAX_CLIPS", "30")),  # hard cap on paid clips per long video
}

if BASE_URL.startswith("http://localhost") or BASE_URL.startswith("http://127.0.0.1"):
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")  # OAuth over http on localhost
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
