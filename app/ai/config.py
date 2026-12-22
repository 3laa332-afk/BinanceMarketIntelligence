from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings, get_settings


@dataclass(frozen=True)
class AIConfig:
    enabled: bool
    provider: str
    gemini_key: str | None
    gemini_model: str
    gemini_vision_model: str
    groq_key: str | None
    groq_model: str
    freellmapi_key: str | None
    freellmapi_base_url: str
    freellmapi_model: str
    timeout: int
    max_retries: int
    provider_preference: list[str] | None = None


def load_ai_config(settings: Settings | None = None) -> AIConfig:
    """
    يبني AIConfig من Settings (pydantic-settings تقرأ .env و .env.runtime تلقائيًا).

    - لا يرفع استثناء إذا كان المفتاح فارغًا: يُعيد enabled=False بدل كسر التطبيق.
      (التحقق الصارم يحدث عند الاستدعاء الفعلي في AIClient.ask_json).
    """
    s = settings or get_settings()
    provider = s.llm_provider
    gemini_key = s.gemini_api_key.strip() or None
    groq_key = s.groq_api_key.strip() or None
    freellmapi_key = s.freellmapi_api_key.strip() or None
    if freellmapi_key:
        provider = "freellmapi"

    enabled = s.ai_enabled
    if enabled and provider == "gemini" and not gemini_key:
        enabled = False
    if enabled and provider == "groq" and not groq_key:
        enabled = False
    if enabled and provider == "freellmapi" and not freellmapi_key:
        enabled = False

    return AIConfig(
        enabled=enabled,
        provider=provider,
        gemini_key=gemini_key,
        gemini_model=s.gemini_model,
        gemini_vision_model=s.gemini_vision_model,
        groq_key=groq_key,
        groq_model=s.groq_model,
        freellmapi_key=freellmapi_key,
        freellmapi_base_url=s.freellmapi_base_url,
        freellmapi_model=s.freellmapi_model,
        timeout=s.llm_timeout,
        max_retries=s.llm_max_retries,
    )
