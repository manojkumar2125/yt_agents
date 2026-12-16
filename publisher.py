"""Agent 5: Publisher. Uploads to YouTube via the Data API v3 (OAuth)."""
import os

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def _service():
    creds = None
    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open("token.json", "w") as f:
            f.write(creds.to_json())
    return build("youtube", "v3", credentials=creds)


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
