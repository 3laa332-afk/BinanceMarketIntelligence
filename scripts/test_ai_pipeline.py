from __future__ import annotations

import asyncio
import json
import sys

from app.ai.client import AIClient
from app.ai.config import load_ai_config


async def main() -> int:
    cfg = load_ai_config()
    print(f"provider={cfg.provider} enabled={cfg.enabled} model={cfg.gemini_model}")
    if not cfg.enabled:
        print("AI_DISABLED: تحقق من GEMINI_API_KEY و AI_ENABLED في .env")
        return 1

    ai = AIClient(cfg)

    prompt = (
        "أنت مساعد اختبار. أعد JSON فقط بهذا المخطط بالضبط:\n"
        '{"ok": true, "msg": "pong", "echo": "trading-brain-test"}'
    )

    try:
        out = await ai.ask_json(prompt)
    except Exception as e:
        print(f"FAILED: {type(e).__name__}: {e}")
        return 2

    print("RESPONSE:", json.dumps(out, ensure_ascii=False))
    if out.get("ok") is True and out.get("echo") == "trading-brain-test":
        print("PASS")
        return 0
    print("UNEXPECTED_SCHEMA")
    return 3


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
