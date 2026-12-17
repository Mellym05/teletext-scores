"""YouTube upload using a stored OAuth refresh token.

Needs these environment variables (GitHub Actions secrets):
  YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube"]


def _client():
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=SCOPES,
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def upload(video: Path, title: str, description: str, tags: list[str],
           privacy: str = "public", thumbnail: Path | None = None,
           playlist_id: str | None = None) -> str:
    yt = _client()
    body = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": tags, "categoryId": "17", "defaultLanguage": "en-GB"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": False},
    }
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response, retries = None, 0
    while response is None:
        try:
            _, response = req.next_chunk()
        except HttpError as e:
            if e.resp.status in (500, 502, 503, 504) and retries < 6:
                retries += 1
                time.sleep(2 ** retries)
                continue
            raise
    vid = response["id"]
    print(f"uploaded https://youtu.be/{vid}")

    if thumbnail and thumbnail.exists():
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumbnail))).execute()
        except HttpError as e:  # custom thumbnails need a phone-verified channel
            print(f"warning: thumbnail not set: {e}")
    if playlist_id:
        try:
            yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
        except HttpError as e:
            print(f"warning: not added to playlist: {e}")
    return vid


# --- live streaming -------------------------------------------------------------
# All of these cost 1 quota unit except videos.update and thumbnails.set (50 each).

STREAM_TITLE = "teletext-scores live encoder"


class LiveNotEnabled(RuntimeError):
    """The channel has not been enabled for live streaming yet."""


def _live_call(req):
    try:
        return req.execute()
    except HttpError as e:
        text = str(e)
        if "liveStreamingNotEnabled" in text or "insufficientLivePermissions" in text:
            raise LiveNotEnabled(text) from e
        raise


def live_client():
    return _client()


def get_or_create_stream(yt) -> tuple[str, str]:
    """A reusable RTMPS ingest stream. Returns (stream id, full ingest URL)."""
    items = _live_call(yt.liveStreams().list(part="id,snippet,cdn", mine=True, maxResults=50)).get("items", [])
    stream = next((s for s in items if s["snippet"]["title"] == STREAM_TITLE), None)
    if stream is None:
        stream = _live_call(yt.liveStreams().insert(part="snippet,cdn,contentDetails", body={
            "snippet": {"title": STREAM_TITLE},
            "cdn": {"ingestionType": "rtmp", "resolution": "variable", "frameRate": "variable"},
            "contentDetails": {"isReusable": True},
        }))
    info = stream["cdn"]["ingestionInfo"]
    base = info.get("rtmpsIngestionAddress") or info["ingestionAddress"]
    return stream["id"], f"{base}/{info['streamName']}"


def find_broadcast(yt, title_contains: str) -> dict | None:
    """Today's broadcast if one is already live or waiting to start."""
    for status in ("active", "upcoming"):
        resp = _live_call(yt.liveBroadcasts().list(part="id,snippet,status", broadcastStatus=status,
                                                   broadcastType="all", maxResults=50))
        for b in resp.get("items", []):
            if title_contains in b["snippet"]["title"]:
                return b
    return None


def create_broadcast(yt, title: str, description: str, privacy: str, start: str,
                     thumbnail: Path | None = None) -> str:
    b = _live_call(yt.liveBroadcasts().insert(part="snippet,status,contentDetails", body={
        "snippet": {"title": title[:100], "description": description[:4900], "scheduledStartTime": start},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
        "contentDetails": {
            # Goes live by itself when video arrives. Auto-stop is off so a
            # second GitHub job can pick the stream up after the 6-hour limit.
            "enableAutoStart": True, "enableAutoStop": False,
            "enableDvr": True, "recordFromStart": True,
            "latencyPreference": "normal",
            "monitorStream": {"enableMonitorStream": False},
        },
    }))
    bid = b["id"]
    try:  # Sports category; not available on liveBroadcasts itself.
        v = yt.videos().list(part="snippet", id=bid).execute()["items"][0]
        snip = v["snippet"]
        snip["categoryId"] = "17"
        yt.videos().update(part="snippet", body={"id": bid, "snippet": {
            "title": snip["title"], "description": snip.get("description", ""),
            "categoryId": "17", "tags": ["live football scores", "football scores", "teletext",
                                         "premier league", "EFL", "live scores"]}}).execute()
    except Exception as e:
        print(f"warning: category not set: {e}")
    if thumbnail and thumbnail.exists():
        try:
            yt.thumbnails().set(videoId=bid, media_body=MediaFileUpload(str(thumbnail))).execute()
        except HttpError as e:
            print(f"warning: thumbnail not set: {e}")
    return bid


def bind(yt, broadcast_id: str, stream_id: str):
    _live_call(yt.liveBroadcasts().bind(part="id,contentDetails", id=broadcast_id, streamId=stream_id))


def broadcast_status(yt, broadcast_id: str) -> str | None:
    items = yt.liveBroadcasts().list(part="status", id=broadcast_id).execute().get("items", [])
    return items[0]["status"]["lifeCycleStatus"] if items else None


def go_live(yt, broadcast_id: str):
    """Fallback if auto-start has not kicked in."""
    yt.liveBroadcasts().transition(part="status", id=broadcast_id, broadcastStatus="live").execute()


def end_broadcast(yt, broadcast_id: str, description: str | None = None):
    status = broadcast_status(yt, broadcast_id)
    if status in ("live", "testing"):
        yt.liveBroadcasts().transition(part="status", id=broadcast_id, broadcastStatus="complete").execute()
    elif status in ("created", "ready"):  # never went live: just remove it
        yt.liveBroadcasts().delete(id=broadcast_id).execute()
        return
    if description:
        try:
            v = yt.videos().list(part="snippet", id=broadcast_id).execute()["items"][0]["snippet"]
            yt.videos().update(part="snippet", body={"id": broadcast_id, "snippet": {
                "title": v["title"], "description": description[:4900], "categoryId": "17",
                "tags": v.get("tags", [])}}).execute()
        except Exception as e:
            print(f"warning: description not updated: {e}")
