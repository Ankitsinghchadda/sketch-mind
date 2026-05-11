"""YouTube Data API v3 client.

Single platform-owned channel: one OAuth refresh token (obtained once via
`scripts/youtube_oauth.py` and stored in `YOUTUBE_REFRESH_TOKEN`) is used
to mint fresh access tokens at upload time. The running service never
prompts a user for consent.

The googleapiclient SDK is sync; all blocking calls are wrapped in
`asyncio.to_thread`.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass

logger = logging.getLogger(__name__)

CLIENT_ID = os.getenv("YOUTUBE_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("YOUTUBE_CLIENT_SECRET", "")
REFRESH_TOKEN = os.getenv("YOUTUBE_REFRESH_TOKEN", "")
DEFAULT_PRIVACY = os.getenv("YOUTUBE_DEFAULT_PRIVACY", "unlisted")
DEFAULT_CATEGORY_ID = os.getenv("YOUTUBE_CATEGORY_ID", "27")  # 27 = Education

# `youtube.upload` is the minimum scope; `youtube` is needed if we want to
# also call `thumbnails.set` on uploads not yet processed (we do).
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]

# Resumable upload chunk size — 8 MiB is a reasonable default for cloud-to-cloud.
UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024


@dataclass
class UploadResult:
    video_id: str
    url: str


def is_configured() -> bool:
    """True iff the platform OAuth credentials are present in env. The
    /api/system-design/.../publish-youtube endpoint short-circuits with a
    503 when this returns False — local dev shouldn't accidentally publish."""
    return bool(CLIENT_ID and CLIENT_SECRET and REFRESH_TOKEN)


def _build_credentials():
    """Build a Credentials object from the stored refresh token. Returns a
    fresh google.oauth2.credentials.Credentials — google-api-python-client
    will auto-refresh access tokens when this object is bound to a build()."""
    if not is_configured():
        raise RuntimeError(
            "YouTube publisher not configured: set YOUTUBE_CLIENT_ID, "
            "YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN env vars."
        )
    from google.oauth2.credentials import Credentials
    return Credentials(
        token=None,
        refresh_token=REFRESH_TOKEN,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        token_uri="https://oauth2.googleapis.com/token",
        scopes=SCOPES,
    )


def _build_youtube_client():
    """Build a YouTube API client with auto-refreshing credentials."""
    from googleapiclient.discovery import build
    creds = _build_credentials()
    # cache_discovery=False: silence a noisy warning on Cloud Run.
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _do_upload(
    video_path: str,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str,
    category_id: str,
    thumbnail_path: str | None,
) -> UploadResult:
    """Synchronous worker. Runs in a thread via asyncio.to_thread."""
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError

    youtube = _build_youtube_client()

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": category_id,
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(
        video_path, mimetype="video/mp4",
        chunksize=UPLOAD_CHUNK_SIZE, resumable=True,
    )

    insert_request = youtube.videos().insert(
        part="snippet,status", body=body, media_body=media,
    )

    response = None
    while response is None:
        try:
            status, response = insert_request.next_chunk()
            if status:
                logger.info(
                    "[youtube] upload progress %.1f%%",
                    status.progress() * 100,
                )
        except HttpError as exc:
            # 5xx are retriable per YouTube's resumable-upload docs.
            if exc.resp.status in (500, 502, 503, 504):
                logger.warning("[youtube] retriable upload error: %s", exc)
                continue
            raise

    video_id = response["id"]
    url = f"https://www.youtube.com/watch?v={video_id}"
    logger.info("[youtube] upload complete video_id=%s", video_id)

    if thumbnail_path:
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumbnail_path, mimetype="image/png"),
            ).execute()
            logger.info("[youtube] thumbnail set for video_id=%s", video_id)
        except Exception as exc:
            # Don't fail the whole publish on a thumbnail error — the
            # video is already up. Log and move on.
            logger.warning(
                "[youtube] thumbnail upload failed for %s: %s", video_id, exc,
            )

    return UploadResult(video_id=video_id, url=url)


async def upload_video(
    video_path: str,
    *,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str | None = None,
    category_id: str | None = None,
    thumbnail_path: str | None = None,
) -> UploadResult:
    """Upload a local MP4 to the platform YouTube channel.

    Returns the new video's id and watch URL. Raises on any non-retriable
    error — caller writes 'failed' state to the DB.
    """
    return await asyncio.to_thread(
        _do_upload,
        video_path,
        title,
        description,
        tags,
        privacy_status or DEFAULT_PRIVACY,
        category_id or DEFAULT_CATEGORY_ID,
        thumbnail_path,
    )
