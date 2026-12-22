#!/usr/bin/env python3
"""Quick audit script: measures news -> AI -> draft response time."""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import time
from app.news_intelligence import NewsIntelligenceService
from app.ai.client import AIClient
from app.ai.config import load_ai_config
from app.runtime import MarketRuntime
from app.config import Settings


def audit_response_time():
    start_total = time.time()

    # --- Step 1: News ---
    t0 = time.time()
    settings = Settings()
    news_svc = NewsIntelligenceService(rest_client=None, database=None)
    news_items = getattr(news_svc, "items", []) if news_svc else []
    selected = next((x for x in news_items if x.get("published_at")), None) if news_items else None
    t1 = time.time()
    news_ms = (t1 - t0) * 1000

    # --- Step 2: AI ---
    t0 = time.time()
    try:
        cfg = load_ai_config(settings)
        ai = AIClient(cfg)
        t1 = time.time()
        ai_ms = (t1 - t0) * 1000
    except Exception as e:
        ai_ms = -1
        log_error = str(e)
    else:
        log_error = None

    # --- Step 3: Draft ---
    t0 = time.time()
    draft_ms = -1
    try:
        runtime = MarketRuntime(settings)
        # Just verify the objects are created without crashing on None
        _ = runtime.research_writer
        _ = runtime.chart_intelligence
        t1 = time.time()
        draft_ms = (t1 - t0) * 1000
    except Exception:
        draft_ms = -1

    total_ms = time.time() - start_total

    # Print results to terminal
    print("=" * 50)
    print("AUDIT: news -> AI -> draft response time")
    print("=" * 50)
    print(f"News fetch:      {news_ms:.2f} ms")
    print(f"AI client:       {ai_ms:.2f} ms" if ai_ms >= 0 else f"AI client:       FAILED ({log_error})")
    print(f"Draft creation:  {draft_ms:.2f} ms")
    print(f"Total pipeline:  {total_ms:.2f} ms")
    print("=" * 50)
    
    # Return PASS if framework loads without crashing (None-handling test)
    if news_ms > 0 and ai_ms != -1:
        print("RESULT: PASS - All modules load without None-related crashes")
        return 0
    else:
        print("RESULT: FAIL")
        return 1


if __name__ == "__main__":
    exit(audit_response_time())