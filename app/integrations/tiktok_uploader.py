"""Upload local MP4 videos to TikTok Inbox (Drafts) via official Content Posting API.

Requires an approved TikTok Developer app with the `video.upload` scope and
`TIKTOK_ACCESS_TOKEN` stored in environment or `.env` (never hardcoded/logged).
TikTok limits: max 5 pending drafts per user per 24h, 6 req/min.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
QUEUE_DIR = Path("data/tiktok_queue")


def _load_env_token() -> str:
    token = os.getenv("TIKTOK_ACCESS_TOKEN", "").strip()
    if token:
        return token
    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s.startswith("TIKTOK_ACCESS_TOKEN="):
                return s.split("=", 1)[1].strip().strip('"').strip("'")
    return ""



TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"


def _read_env_map() -> dict[str, str]:
    vals: dict[str, str] = {}
    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_REFRESH_TOKEN", "TIKTOK_ACCESS_TOKEN"):
        if os.getenv(k):
            vals[k] = os.environ[k].strip()
    return vals


def _upsert_env(updates: dict[str, str]) -> None:
    env_path = Path(".env")
    lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines() if env_path.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                out.append(f"{k}={updates[k]}")
                seen.add(k)
                continue
        out.append(line)
    for k, v in updates.items():
        if k not in seen:
            out.append(f"{k}={v}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def refresh_access_token() -> str:
    import urllib.parse
    env = _read_env_map()
    ck = env.get("TIKTOK_CLIENT_KEY", "")
    cs = env.get("TIKTOK_CLIENT_SECRET", "")
    rt = env.get("TIKTOK_REFRESH_TOKEN", "")
    if not (ck and cs and rt):
        raise RuntimeError("Missing TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET / TIKTOK_REFRESH_TOKEN in .env")
    body = urllib.parse.urlencode({
        "client_key": ck,
        "client_secret": cs,
        "grant_type": "refresh_token",
        "refresh_token": rt,
    }).encode("utf-8")
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        tok = json.loads(resp.read().decode("utf-8"))
    new_at = tok.get("access_token", "")
    new_rt = tok.get("refresh_token", "")
    if not new_at:
        raise RuntimeError(f"TikTok refresh failed: {tok}")
    updates = {"TIKTOK_ACCESS_TOKEN": new_at}
    if new_rt:
        updates["TIKTOK_REFRESH_TOKEN"] = new_rt
    _upsert_env(updates)
    return new_at


def _post_json(url: str, token: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"TikTok API HTTP {exc.code}: {body}") from exc


def init_draft_upload(token: str, video_size: int) -> tuple[str, str]:
    # Single-chunk upload is supported cleanly for short educational MP4 clips.
    payload = {
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": video_size,
            "chunk_size": video_size,
            "total_chunk_count": 1,
        }
    }
    res = _post_json(INIT_URL, token, payload)
    err = res.get("error") or {}
    if err.get("code") not in (None, "", "ok"):
        raise RuntimeError(f"TikTok init error: {err.get('code')} - {err.get('message')}")
    data = res.get("data") or {}
    publish_id = data.get("publish_id", "")
    upload_url = data.get("upload_url", "")
    if not publish_id or not upload_url:
        raise RuntimeError(f"Missing publish_id/upload_url in response: {res}")
    return publish_id, upload_url


def put_video_file(upload_url: str, video_path: Path) -> None:
    raw = video_path.read_bytes()
    size = len(raw)
    req = urllib.request.Request(
        upload_url,
        data=raw,
        method="PUT",
        headers={
            "Content-Type": "video/mp4",
            "Content-Length": str(size),
            "Content-Range": f"bytes 0-{size - 1}/{size}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            if resp.status not in (200, 201, 204):
                raise RuntimeError(f"Unexpected upload status: {resp.status}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Video PUT HTTP {exc.code}: {body}") from exc


def fetch_status(token: str, publish_id: str) -> dict:
    return _post_json(STATUS_URL, token, {"publish_id": publish_id})


def upload_draft(video_path: Path, wait_seconds: int = 12) -> dict:
    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")
    token = _load_env_token()
    if not token:
        raise RuntimeError(
            "TIKTOK_ACCESS_TOKEN is missing. Add it to .env after authorizing your TikTok app with video.upload scope."
        )

    size = video_path.stat().st_size
    try:
        publish_id, upload_url = init_draft_upload(token, size)
    except RuntimeError as exc:
        msg = str(exc).lower()
        if "401" in msg or "access_token_invalid" in msg or "expired" in msg:
            token = refresh_access_token()
            publish_id, upload_url = init_draft_upload(token, size)
        else:
            raise
    put_video_file(upload_url, video_path)

    status_resp = {}
    if wait_seconds > 0:
        time.sleep(min(wait_seconds, 15))
        try:
            status_resp = fetch_status(token, publish_id)
        except Exception as exc:
            status_resp = {"warning": str(exc)}

    return {
        "video": str(video_path),
        "publish_id": publish_id,
        "status": status_resp,
    }


def _find_latest_mp4() -> Path:
    candidates = sorted(
        QUEUE_DIR.rglob("*.mp4"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No .mp4 files found in {QUEUE_DIR}")
    return candidates[0]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Upload MP4 to TikTok Inbox as a draft.")
    ap.add_argument("video", nargs="?", help="Path to MP4 file")
    ap.add_argument("--latest", action="store_true", help="Upload newest MP4 in data/tiktok_queue")
    ap.add_argument("--no-wait", action="store_true", help="Skip status fetch after upload")
    args = ap.parse_args()

    target = _find_latest_mp4() if args.latest or not args.video else Path(args.video)
    result = upload_draft(target, wait_seconds=0 if args.no_wait else 8)
    print(json.dumps(result, ensure_ascii=False, indent=2))