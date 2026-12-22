"""Twenty-minute read-only live gate for stage 3.1."""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import UTC, datetime
from urllib.error import URLError

BASE = "http://127.0.0.1:8000"


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=10) as response:
        return json.load(response)


for minute in range(21):
    try:
        health = get("/health")
        content = get("/api/content-events/health")
        orderbooks = get("/diagnostics/orderbooks")
        cross = get("/cross-market/diagnostics")
        stats = get("/api/content-events/stats")
        row = {
            "minute": minute,
            "at": datetime.now(UTC).isoformat(),
            "market_valid": health.get("market_data_valid"),
            "websocket_live": health.get("websocket_live"),
            "drops": health.get("dropped_messages"),
            "reconnects": health.get("reconnects"),
            "storage_errors": health.get("storage_errors"),
            "storage_queue": health.get("storage_queue_size"),
            "storage_hwm": health.get("storage_queue_high_watermark"),
            "liquidity_queue": health.get("liquidity_queue_size"),
            "liquidity_drops": health.get("liquidity_drops"),
            "books_sync": orderbooks.get("synchronized"),
            "books_stale": orderbooks.get("stale"),
            "true_gaps": orderbooks.get("true_sequence_gaps"),
            "scan_count": content.get("scan_count"),
            "scan_ms": content.get("scan_duration_ms"),
            "scan_error": content.get("last_error"),
            "candidates": content.get("candidates_detected"),
            "accepted": stats.get("accepted"),
            "rejected": content.get("candidates_rejected"),
            "cross_queue": cross.get("pending"),
            "cross_hwm": cross.get("high_watermark"),
            "cross_drops": cross.get("dropped"),
        }
    except (OSError, TimeoutError, URLError, ValueError) as exc:
        row = {"minute": minute, "at": datetime.now(UTC).isoformat(), "error": repr(exc)}
    print(json.dumps(row, separators=(",", ":")), flush=True)
    if minute < 20:
        time.sleep(60)
