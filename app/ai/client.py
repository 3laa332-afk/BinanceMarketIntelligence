from __future__ import annotations
import re as _re_k
import time as _time_k
_DEAD_PROVIDER_UNTIL: dict[str, float] = {}
def _redact_key(val) -> str:
    return _re_k.sub(r'(key=)[^&\s\'\"]+', r'\1***REDACTED***', str(val))

import asyncio
import base64
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from app.ai.config import AIConfig

log = logging.getLogger(__name__)

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)

# 429 retry/backoff constants
MAX_429_RETRIES = 2
BASE_429_BACKOFF = 2.0  # seconds
MAX_429_BACKOFF = 20.0  # seconds


def _extract_json(text: str) -> dict:
    """يستخرج JSON من رد LLM حتى لو جاء ملفوفًا بـ ```json أو نص إضافي."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = _JSON_BLOCK.search(text)
    if not m:
        raise ValueError("llm_no_json_in_response")
    return json.loads(m.group(0))


_llm_lock = None
_last_llm_ts = 0.0

def _get_llm_lock():
    global _llm_lock
    if _llm_lock is None:
        _llm_lock = asyncio.Lock()
    return _llm_lock

class AIClient:
    """عميل موحّد: FreeLLMAPI (OpenAI-compatible) primary، Gemini (نص + رؤية) أو Groq (نص) fallback مع retry/backoff."""

    def __init__(self, cfg: AIConfig):
        self.cfg = cfg

    async def ask_json(
        self,
        prompt: str,
        *,
        image_path: str | Path | None = None,
    ) -> dict[str, Any]:
        if not self.cfg.enabled:
            raise RuntimeError("ai_disabled")

        providers_to_try: list[tuple[str, str | None, str | Path | None]] = []

        # Primary provider first - FreeLLMAPI
        if self.cfg.provider == "freellmapi":
            providers_to_try.append(("freellmapi", self.cfg.freellmapi_key, image_path))
            if self.cfg.gemini_key:
                providers_to_try.append(("gemini", self.cfg.gemini_key, image_path))
            if self.cfg.groq_key:
                providers_to_try.append(("groq", self.cfg.groq_key, None))
        elif self.cfg.provider == "gemini":
            providers_to_try.append(("gemini", self.cfg.gemini_key, image_path))
            if self.cfg.groq_key:
                providers_to_try.append(("groq", self.cfg.groq_key, None))
            if self.cfg.freellmapi_key:
                providers_to_try.append(("freellmapi", self.cfg.freellmapi_key, image_path))
        elif self.cfg.provider == "groq":
            providers_to_try.append(("groq", self.cfg.groq_key, None))
            if self.cfg.gemini_key:
                providers_to_try.append(("gemini", self.cfg.gemini_key, image_path))
            if self.cfg.freellmapi_key:
                providers_to_try.append(("freellmapi", self.cfg.freellmapi_key, image_path))
        else:
            # Unknown provider, try all available keys
            if self.cfg.freellmapi_key:
                providers_to_try.append(("freellmapi", self.cfg.freellmapi_key, image_path))
            if self.cfg.gemini_key:
                providers_to_try.append(("gemini", self.cfg.gemini_key, image_path))
            if self.cfg.groq_key:
                providers_to_try.append(("groq", self.cfg.groq_key, None))

        if not providers_to_try:
            raise RuntimeError("ai_no_provider_keys")

        last_err: Exception | None = None
        t0 = time.monotonic()
        global _last_llm_ts
        async with _get_llm_lock():
            gap = 15.0 - (time.monotonic() - _last_llm_ts)
            if gap > 0:
                await asyncio.sleep(gap)
            try:
                for provider, key, img_path in providers_to_try:
                    try:
                        if _DEAD_PROVIDER_UNTIL.get(provider, 0) > _time_k.time():
                            continue
                        if provider == "freellmapi":
                            out = await self._freellmapi(prompt, img_path)
                        elif provider == "gemini":
                            out = await self._gemini(prompt, img_path)
                        elif provider == "groq":
                            out = await self._groq(prompt)
                        else:
                            continue
                        log.info(
                            "ai_ok provider=%s elapsed=%.2fs",
                            provider,
                            time.monotonic() - t0,
                        )
                        return out
                    except Exception as e:
                        last_err = e
                        log.warning(
                            "ai_fail provider=%s attempt=%d err=%s",
                            provider,
                            0,
                            _redact_key(e),
                        )
                        continue
            finally:
                _last_llm_ts = time.monotonic()

        raise RuntimeError(f"llm_failed: {_redact_key(last_err)}")

    async def _freellmapi(self, prompt: str, image_path) -> dict:
        """Call FreeLLMAPI (OpenAI-compatible) at /v1/chat/completions."""
        model = self.cfg.freellmapi_model
        url = f"{self.cfg.freellmapi_base_url.rstrip('/')}/chat/completions"
        messages = [
            {"role": "system", "content": "Return ONLY valid JSON."},
            {"role": "user", "content": prompt},
        ]
        # Vision support if image_path provided
        if image_path and Path(image_path).exists() and not model.startswith("gpt-oss"):
            b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
            messages[1]["content"] = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ]
        body = {
            "model": model,
            "temperature": 0.2,
            "messages": messages,
        }
        headers = {"Authorization": f"Bearer {self.cfg.freellmapi_key}"}
        last_429_err: Exception | None = None
        for attempt in range(MAX_429_RETRIES + 1):
            try:
                async with httpx.AsyncClient(timeout=max(float(self.cfg.timeout), 90.0)) as c:
                    r = await c.post(url, json=body, headers=headers)
                    if r.status_code in (429, 502, 503, 504):
                        if attempt < MAX_429_RETRIES:
                            retry_after = r.headers.get("Retry-After")
                            if retry_after and retry_after.isdigit():
                                wait = min(float(retry_after), MAX_429_BACKOFF)
                            else:
                                wait = min(BASE_429_BACKOFF * (2 ** attempt), MAX_429_BACKOFF)
                            log.warning(
                                "freellmapi_429_retry attempt=%d wait=%.1fs",
                                attempt + 1,
                                wait,
                            )
                            await asyncio.sleep(wait)
                            continue
                    r.raise_for_status()
                    try:
                        text = r.json()["choices"][0]["message"]["content"]
                        return _extract_json(text)
                    except Exception as je:
                        last_429_err = je
                        if attempt < MAX_429_RETRIES:
                            await asyncio.sleep(2.5)
                            continue
                        raise
            except httpx.TimeoutException as e:
                last_429_err = e
                if attempt < MAX_429_RETRIES:
                    await asyncio.sleep(3.0)
                    continue
                raise
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (429, 502, 503, 504):
                    last_429_err = e
                    if attempt < MAX_429_RETRIES:
                        retry_after = e.response.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            wait = min(float(retry_after), MAX_429_BACKOFF)
                        else:
                            wait = min(BASE_429_BACKOFF * (2 ** attempt), MAX_429_BACKOFF)
                        log.warning(
                            "freellmapi_429_retry attempt=%d wait=%.1fs",
                            attempt + 1,
                            wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                raise
        raise RuntimeError(f"freellmapi_429_exhausted: {last_429_err}")

    async def _gemini(self, prompt: str, image_path) -> dict:
        model = self.cfg.gemini_vision_model if image_path else self.cfg.gemini_model
        base_url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )
        url = f"{base_url}?key={self.cfg.gemini_key}"
        # Redacted URL for logging (no API key)
        log_url = base_url + "?key=***REDACTED***"
        parts: list[dict] = [{"text": prompt}]
        if image_path and Path(image_path).exists():
            b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
            parts.append({"inline_data": {"mime_type": "image/png", "data": b64}})
        body = {
            "contents": [{"parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
            },
        }
        last_429_err: Exception | None = None
        for attempt in range(MAX_429_RETRIES + 1):
            try:
                async with httpx.AsyncClient(timeout=self.cfg.timeout) as c:
                    r = await c.post(url, json=body)
                    if r.status_code == 429:
                        if attempt < MAX_429_RETRIES:
                            retry_after = r.headers.get("Retry-After")
                            if retry_after and retry_after.isdigit():
                                wait = min(float(retry_after), MAX_429_BACKOFF)
                            else:
                                wait = min(max(BASE_429_BACKOFF, 10.0) * (2 ** attempt), max(MAX_429_BACKOFF, 30.0))
                            log.warning(
                                "gemini_429_retry attempt=%d wait=%.1fs url=%s",
                                attempt + 1,
                                wait,
                                log_url,
                            )
                            await asyncio.sleep(wait)
                            continue
                    r.raise_for_status()
                    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    return _extract_json(text)
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    last_429_err = e
                    if attempt < MAX_429_RETRIES:
                        retry_after = e.response.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            wait = min(float(retry_after), MAX_429_BACKOFF)
                        else:
                            wait = min(BASE_429_BACKOFF * (2 ** attempt), MAX_429_BACKOFF)
                        log.warning(
                            "gemini_429_retry attempt=%d wait=%.1fs url=%s",
                            attempt + 1,
                            wait,
                            log_url,
                        )
                        await asyncio.sleep(wait)
                        continue
                raise
        raise RuntimeError(f"gemini_429_exhausted: {_redact_key(last_429_err)}")

    async def _groq(self, prompt: str) -> dict:
        url = "https://api.groq.com/openai/v1/chat/completions"
        body = {
            "model": self.cfg.groq_model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "Return ONLY valid JSON."},
                {"role": "user", "content": prompt},
            ],
        }
        headers = {"Authorization": f"Bearer {self.cfg.groq_key}"}
        last_429_err: Exception | None = None
        for attempt in range(MAX_429_RETRIES + 1):
            try:
                async with httpx.AsyncClient(timeout=self.cfg.timeout) as c:
                    r = await c.post(url, json=body, headers=headers)
                    if r.status_code == 429:
                        if attempt < MAX_429_RETRIES:
                            retry_after = r.headers.get("Retry-After")
                            if retry_after and retry_after.isdigit():
                                wait = min(float(retry_after), MAX_429_BACKOFF)
                            else:
                                wait = min(BASE_429_BACKOFF * (2 ** attempt), MAX_429_BACKOFF)
                            log.warning(
                                "groq_429_retry attempt=%d wait=%.1fs",
                                attempt + 1,
                                wait,
                            )
                            await asyncio.sleep(wait)
                            continue
                    r.raise_for_status()
                    text = r.json()["choices"][0]["message"]["content"]
                    return _extract_json(text)
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    last_429_err = e
                    if attempt < MAX_429_RETRIES:
                        retry_after = e.response.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            wait = min(float(retry_after), MAX_429_BACKOFF)
                        else:
                            wait = min(BASE_429_BACKOFF * (2 ** attempt), MAX_429_BACKOFF)
                        log.warning(
                            "groq_429_retry attempt=%d wait=%.1fs",
                            attempt + 1,
                            wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                raise
        raise RuntimeError(f"groq_429_exhausted: {last_429_err}")
