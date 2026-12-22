import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8000"


def get(path, timeout=90):
    start = time.perf_counter()
    with urlopen(Request(BASE + path), timeout=timeout) as r:
        body = r.read()
        return json.loads(body) if path.endswith((".json", "")) or "?" in path else body, r.status, round((time.perf_counter() - start) * 1000)


def call(path, method="GET", timeout=180):
    with urlopen(Request(BASE + path, method=method), timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def timed(path, timeout=120):
    start = time.perf_counter()
    try:
        with urlopen(Request(BASE + path), timeout=timeout) as r:
            body = r.read()
            status = r.status
    except HTTPError as e:
        return {"path": path, "status": e.code, "ms": round((time.perf_counter() - start) * 1000), "body": e.read()[:200].decode("utf-8", "replace")}
    return {"path": path, "status": status, "ms": round((time.perf_counter() - start) * 1000),
            "bytes": len(body)}


out = {}
for path in ("/health", "/ready", "/api/charts/BTCUSDT?market_type=spot&interval=1h",
             "/api/charts/ETHUSDT?market_type=futures&interval=4h",
             "/api/news?limit=3", "/api/image-studio/providers",
             "/api/square-publisher/health", "/api/content-intelligence?weeks=8"):
    out[path] = timed(path)
print(json.dumps(out, indent=2, ensure_ascii=False))

# Real chart image download (PNG) for BTCUSDT
start = time.perf_counter()
with urlopen(Request(BASE + "/api/charts/BTCUSDT/image.png?market_type=spot&interval=1h"), timeout=120) as r:
    png = r.read()
print(json.dumps({"png_bytes": len(png), "png_signature": png[:8].hex(), "ms": round((time.perf_counter()-start)*1000)}))

# Chart analysis summary
with urlopen(Request(BASE + "/api/charts/BTCUSDT?market_type=spot&interval=1h"), timeout=120) as r:
    report = json.loads(r.read())
print(json.dumps({"symbol": report["symbol"], "trend": report["trend"],
                  "signal": report["signal"]["status"], "candles": report["candle_count"],
                  "latest_candle_time": report["latest_candle_time"],
                  "freshness": report["data_freshness"]["status"],
                  "mtf": [x.get("trend") for x in report.get("multi_timeframe", {}).get("higher_timeframes", [])],
                  "strength": report["signal"].get("strength")}, ensure_ascii=False))

# Create a real chart-backed draft (no publishing)
status, draft = call("/api/charts/BTCUSDT/draft?market_type=spot&interval=1h", "POST")
print(json.dumps({"draft_status": status, "draft": {k: draft.get(k) for k in
                  ("draft_id", "status", "quality_score", "chart_report_id", "cover_image_url", "review_required", "published")}}, ensure_ascii=False))
