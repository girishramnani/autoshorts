"""YouTube OAuth (connect your channel once from the dashboard) + resumable upload."""
import json
import random

from . import config, db

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly"]
REDIRECT = f"{config.BASE_URL}/oauth/youtube/callback"


def _flow(state: str | None = None):
    from google_auth_oauthlib.flow import Flow
    return Flow.from_client_secrets_file(config.GOOGLE_CLIENT_SECRETS, scopes=SCOPES, state=state,
                                         redirect_uri=REDIRECT, autogenerate_code_verifier=True)


def auth_url() -> tuple[str, str, str]:
    flow = _flow()
    url, state = flow.authorization_url(access_type="offline", prompt="consent",
                                        include_granted_scopes="true")
    return url, state, flow.code_verifier


def finish_auth(state: str, code_verifier: str, full_callback_url: str) -> None:
    flow = _flow(state)
    flow.code_verifier = code_verifier
    flow.fetch_token(authorization_response=full_callback_url)
    db.kv_set("youtube_credentials", json.loads(flow.credentials.to_json()))
    try:
        db.kv_set("youtube_channel", channel_info())
    except Exception:
        pass


def _credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    data = db.kv_get("youtube_credentials")
    if not data:
        return None
    creds = Credentials.from_authorized_user_info(data, SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        db.kv_set("youtube_credentials", json.loads(creds.to_json()))
    return creds


def connected() -> bool:
    return config.MOCK or bool(db.kv_get("youtube_credentials"))


def disconnect() -> None:
    db.kv_set("youtube_credentials", None)
    db.kv_set("youtube_channel", None)


def _service():
    from googleapiclient.discovery import build
    creds = _credentials()
    if not creds:
        raise RuntimeError("YouTube channel not connected - use 'Connect YouTube' on the dashboard")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def channel_info() -> dict:
    if config.MOCK:
        return {"title": "Mock Pet Channel", "id": "UC_mock"}
    items = _service().channels().list(part="snippet", mine=True).execute().get("items", [])
    return {"title": items[0]["snippet"]["title"], "id": items[0]["id"]} if items else {}


def watch_url(video_id: str, fmt: str = "short") -> str:
    return (f"https://youtube.com/shorts/{video_id}" if fmt == "short"
            else f"https://www.youtube.com/watch?v={video_id}")


def upload(path: str, title: str, description: str, tags: list[str], privacy: str,
           on_progress=None, fmt: str = "short") -> str:
    """Resumable upload. Returns the YouTube video id. Declares AI-generated content."""
    if config.MOCK:
        return "mock_" + "".join(random.choices("abcdefghijk0123456789", k=8))
    from googleapiclient.http import MediaFileUpload

    if fmt == "short" and "#shorts" not in description.lower():
        description = description.rstrip() + "\n#shorts"
    body = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": tags[:30], "categoryId": config.TREND_CATEGORY_ID},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": True},  # YouTube's altered/synthetic content label
    }
    media = MediaFileUpload(path, mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = _service().videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
        if status and on_progress:
            on_progress(status.progress())
    return resp["id"]
