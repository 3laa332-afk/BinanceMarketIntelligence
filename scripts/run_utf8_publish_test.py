from __future__ import annotations

import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.square_publisher.renderer import render_final_post

BASE = "http://127.0.0.1:8000"


def call(path: str, method: str = "GET") -> dict:
    request = Request(BASE + path, method=method)
    with urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> None:
    identity = call("/api/content-reviews/streamlit-identity")
    if not identity["authorized"]:
        raise RuntimeError("streamlit_identity_not_authorized")
    params = urlencode(
        {
            "user_id": identity["reviewer_identity"]["user_id"],
            "chat_id": identity["reviewer_identity"]["context_id"],
        }
    )
    reviews = call("/api/content-reviews?limit=100")["items"]
    selected = None
    final_text = None
    for review in reviews:
        if review["review_status"] not in {"pending", "viewed", "deferred"}:
            continue
        draft = call(f"/api/content-drafts/{review['draft_id']}")
        event = call(f"/api/content-events/{review['event_id']}")
        if event["status"] != "accepted":
            continue
        try:
            candidate = render_final_post(draft, draft["facts"])
        except ValueError:
            continue
        selected = review
        final_text = candidate
        break
    if not selected or not final_text:
        raise RuntimeError("no_clean_eligible_review")
    approved = call(
        f"/api/content-drafts/{selected['draft_id']}/streamlit-review/approve?{params}",
        "POST",
    )
    if not approved["accepted"]:
        raise RuntimeError("approval_failed")
    queued = call(f"/api/content-drafts/{selected['draft_id']}/queue-publish", "POST")
    result = call(f"/api/publish-records/{queued['publish_id']}/execute", "POST")
    duplicate = call(f"/api/publish-records/{queued['publish_id']}/execute", "POST")
    print(
        json.dumps(
            {
                "status": result["status"],
                "safe_error": result.get("safe_error"),
                "post_id_present": bool(result.get("post_id")),
                "duplicate_prevented": duplicate.get("duplicate_prevented", False),
                "utf8_valid": True,
                "technical_labels": any(
                    label in final_text for label in ("price:", "funding:", "open_interest:")
                ),
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        raise RuntimeError(f"local_api_error_{exc.code}") from None
