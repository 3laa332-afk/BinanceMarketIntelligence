"""One-time TikTok Desktop OAuth (PKCE S256) helper to obtain TIKTOK_ACCESS_TOKEN.

Reads TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET from `.env` (or environment),
opens the TikTok consent page in your browser, catches the callback at
http://127.0.0.1:3455/callback/, exchanges the code for tokens, and writes
TIKTOK_ACCESS_TOKEN / TIKTOK_REFRESH_TOKEN into `.env` without printing secrets.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
REDIRECT_URI = "http://127.0.0.1:3455/callback/"
SCOPES = "user.info.basic,video.upload"
ENV_PATH = Path(".env")


def _read_env() -> dict[str, str]:
    vals: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET"):
        if os.getenv(k):
            vals[k] = os.environ[k].strip()
    return vals


def _upsert_env(updates: dict[str, str]) -> None:
    lines = ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines() if ENV_PATH.exists() else []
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
    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")


def _make_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = hashlib.sha256(verifier.encode("ascii")).hexdigest()
    return verifier, challenge


def _exchange_code(client_key: str, client_secret: str, code: str, verifier: str) -> dict:
    body = urllib.parse.urlencode(
        {
            "client_key": client_key,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Token exchange HTTP {exc.code}: {err}") from exc


def main() -> None:
    env = _read_env()
    client_key = env.get("TIKTOK_CLIENT_KEY", "")
    client_secret = env.get("TIKTOK_CLIENT_SECRET", "")
    if not client_key or not client_secret:
        raise RuntimeError(
            "Missing TIKTOK_CLIENT_KEY or TIKTOK_CLIENT_SECRET in .env. "
            "Copy them from Sandbox -> Credentials into .env first."
        )

    verifier, challenge = _make_pkce()
    state = secrets.token_urlsafe(16)
    captured: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs:
                captured["code"] = qs["code"][0]
                captured["state"] = qs.get("state", [""])[0]
                msg = b"<h2>TikTok connected successfully. You can close this tab.</h2>"
            else:
                captured["error"] = qs.get("error_description", qs.get("error", ["unknown"]))[0]
                msg = b"<h2>Authorization failed. Check your terminal.</h2>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(msg)

        def log_message(self, format: str, *args) -> None:
            return

    params = urllib.parse.urlencode(
        {
            "client_key": client_key,
            "response_type": "code",
            "scope": SCOPES,
            "redirect_uri": REDIRECT_URI,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    url = f"{AUTH_URL}?{params}"
    srv = http.server.HTTPServer(("127.0.0.1", 3455), Handler)
    print("Opening TikTok authorization in your browser...")
    print("If it does not open automatically, paste this URL:\n", url)
    webbrowser.open(url)

    srv.handle_request()
    srv.server_close()

    if "error" in captured:
        raise RuntimeError(f"TikTok auth error: {captured['error']}")
    if captured.get("state") != state:
        raise RuntimeError("State mismatch; please try again.")

    tok = _exchange_code(client_key, client_secret, captured["code"], verifier)
    access_token = tok.get("access_token", "")
    refresh_token = tok.get("refresh_token", "")
    if not access_token:
        raise RuntimeError(f"No access_token returned: {tok}")

    updates = {"TIKTOK_ACCESS_TOKEN": access_token}
    if refresh_token:
        updates["TIKTOK_REFRESH_TOKEN"] = refresh_token
    _upsert_env(updates)
    print("SUCCESS: Saved TIKTOK_ACCESS_TOKEN to .env (hidden for security).")


if __name__ == "__main__":
    main()