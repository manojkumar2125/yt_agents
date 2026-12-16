"""Agent 5: Publisher. Uploads to YouTube via the Data API v3 (OAuth)."""
import os

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",  # edit descriptions after upload (link the Short and the video)
]


def _granted(path: str = "token.json"):
    import json

    try:
        return set(json.load(open(path)).get("scopes") or [])
    except Exception:
        return set()


def _service():
    creds = None
    if os.path.exists("token.json"):
        if set(SCOPES) <= _granted():
            creds = Credentials.from_authorized_user_file("token.json", SCOPES)
        else:
            print("  (token.json is missing a newer permission; signing in again)")
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if os.getenv("GITHUB_ACTIONS"):
                raise RuntimeError(
                    "token.json is missing or lacks permissions. Sign in once on your computer "
                    "(run any upload), then paste the new token.json into the TOKEN_JSON secret."
                )
            flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open("token.json", "w") as f:
            f.write(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def video_id(url: str) -> str:
    return url.rstrip("/").split("/")[-1].split("=")[-1]


def append_description(url: str, text: str):
    """Add a line to an uploaded video's description (e.g. a link to its Short). Never fails the run."""
    try:
        yt = _service()
        vid = video_id(url)
        items = yt.videos().list(part="snippet", id=vid).execute().get("items", [])
        if not items:
            print(f"  (could not find {url} to update its description)")
            return
        sn = items[0]["snippet"]
        if text in sn.get("description", ""):
            return
        snippet = {
            "title": sn["title"],
            "description": (sn.get("description", "").rstrip() + "\n\n" + text)[:5000],
            "categoryId": sn.get("categoryId", "27"),
            "tags": sn.get("tags", []),
        }
        yt.videos().update(part="snippet", body={"id": vid, "snippet": snippet}).execute()
    except Exception as e:
        print(f"  (description not updated: {e})")


def publish(video_path: str, thumbnail_path: str, script: dict, privacy: str = "private", publish_at: str = None) -> str:
    """Upload and return the video URL. publish_at is an RFC3339 UTC time (forces private until then)."""
    yt = _service()
    status = {
        "privacyStatus": "private" if publish_at else privacy,
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": True,  # AI voice/visuals: disclose honestly
    }
    if publish_at:
        status["publishAt"] = publish_at
    body = {
        "snippet": {
            "title": script["title"][:100],
            "description": script["description"][:5000],
            "tags": script["tags"],
            "categoryId": "27",  # Education
        },
        "status": status,
    }
    media = MediaFileUpload(video_path, chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        progress, response = req.next_chunk()
        if progress:
            print(f"  upload {int(progress.progress() * 100)}%")
    video_id = response["id"]
    try:
        if thumbnail_path:  # Shorts don't need a custom thumbnail
            yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(thumbnail_path)).execute()
    except Exception as e:  # thumbnails need a verified channel
        print(f"  (thumbnail not set: {e})")
    return f"https://youtu.be/{video_id}"
