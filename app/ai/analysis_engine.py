from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

import httpx

from app.ai.config import AIConfig
from app.financial_terms import (
    ContentType,
    Timeframe,
    format_percentage,
    format_price,
    format_volume,
)

log = logging.getLogger(__name__)


def _is_retryable(status_code: int | None, exc: Exception | None) -> bool:
    """يحدد ما إذا كان الخطأ قابلاً لإعادة المحاولة."""
    if status_code is not None:
        return status_code in (429, 500, 502, 503, 504)
    if exc is not None:
        return isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.NetworkError))
    return False


def _exponential_backoff_with_jitter(attempt: int, base: float = 1.0, cap: float = 60.0) -> float:
    """يحسب وقت الانتظار باستخدام exponential backoff مع jitter."""
    exponential = min(base * (2 ** attempt), cap)
    jitter = random.uniform(0, exponential * 0.3)
    return exponential + jitter


class AIProvider(StrEnum):
    GEMINI = "gemini"
    GROQ = "groq"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class AIModelStatus(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    ERROR = "error"
    TESTING = "testing"


@dataclass(frozen=True)
class AIRequestLog:
    request_id: str
    timestamp: datetime
    provider: str
    model: str
    prompt_tokens: int
    response_tokens: int
    latency_ms: float
    success: bool
    error: str | None = None
    prompt_preview: str = ""


@dataclass
class AIUsageStats:
    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    total_prompt_tokens: int = 0
    total_response_tokens: int = 0
    total_latency_ms: float = 0.0
    total_cost_usd: float = 0.0
    last_request_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    provider_breakdown: dict[str, int] = field(default_factory=dict)
    model_breakdown: dict[str, int] = field(default_factory=dict)


@dataclass
class AIConnectionTestResult:
    provider: str
    model: str
    success: bool
    latency_ms: float
    error: str | None = None
    response_preview: str | None = None
    tested_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class AIAnalysisEngine:
    """محرك تحليل الذكاء الاصطناعي مع دعم متعدد المزودين وإعادة المحاولة."""

    def __init__(self, config: AIConfig):
        self.config = config
        self._usage_stats = AIUsageStats()
        self._request_logs: list[AIRequestLog] = []
        self._max_logs = 1000
        self._connection_status: dict[str, AIModelStatus] = {}
        self._last_connection_test: dict[str, AIConnectionTestResult] = {}
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.config.timeout)
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def get_usage_stats(self) -> AIUsageStats:
        return self._usage_stats

    def get_recent_logs(self, limit: int = 50) -> list[AIRequestLog]:
        return self._request_logs[-limit:]

    def get_connection_status(self) -> dict[str, AIModelStatus]:
        return self._connection_status.copy()

    def get_last_connection_test(self, provider: str) -> AIConnectionTestResult | None:
        return self._last_connection_test.get(provider)

    async def test_connection(self, provider: str | None = None) -> list[AIConnectionTestResult]:
        """اختبار الاتصال بمزود/موديل الذكاء الاصطناعي."""
        providers_to_test = []
        if provider:
            providers_to_test.append(provider)
        else:
            if self.config.gemini_key:
                providers_to_test.append("gemini")
            if self.config.groq_key:
                providers_to_test.append("groq")

        results = []
        for prov in providers_to_test:
            self._connection_status[prov] = AIModelStatus.TESTING
            result = await self._test_provider(prov)
            self._last_connection_test[prov] = result
            self._connection_status[prov] = (
                AIModelStatus.CONNECTED if result.success else AIModelStatus.ERROR
            )
            results.append(result)

        return results

    async def _test_provider(self, provider: str) -> AIConnectionTestResult:
        start = time.monotonic()
        test_prompt = (
            'أجب بـ JSON فقط: {"status": "ok", "message": "اختبار اتصال ناجح", "timestamp": "now"}'
        )

        try:
            if provider == "gemini":
                if not self.config.gemini_key:
                    raise RuntimeError("Gemini API key not configured")
                await self._call_gemini(test_prompt, self.config.gemini_model)
            elif provider == "groq":
                if not self.config.groq_key:
                    raise RuntimeError("Groq API key not configured")
                await self._call_groq(test_prompt, self.config.groq_model)
            else:
                raise RuntimeError(f"Unknown provider: {provider}")

            latency = (time.monotonic() - start) * 1000
            return AIConnectionTestResult(
                provider=provider,
                model=self.config.gemini_model if provider == "gemini" else self.config.groq_model,
                success=True,
                latency_ms=round(latency, 2),
                response_preview="Connection test successful",
            )

        except (ConnectionError, TimeoutError, OSError) as e:
            latency = (time.monotonic() - start) * 1000
            return AIConnectionTestResult(
                provider=provider,
                model=self.config.gemini_model if provider == "gemini" else self.config.groq_model,
                success=False,
                latency_ms=round(latency, 2),
                error=str(e),
            )

    async def analyze_market(
        self,
        symbol: str,
        market_data: dict[str, Any],
        analysis_type: str = "comprehensive",
        timeframes: list[Timeframe] | None = None,
    ) -> dict[str, Any]:
        """تحليل السوق باستخدام الذكاء الاصطناعي."""
        prompt = self._build_market_analysis_prompt(symbol, market_data, analysis_type, timeframes)
        return await self._call_with_retry(prompt, "market_analysis")

    async def generate_trading_recommendation(
        self,
        symbol: str,
        market_data: dict[str, Any],
        analysis_result: dict[str, Any],
    ) -> dict[str, Any]:
        """توليد توصية تداول بناءً على التحليل."""
        prompt = self._build_recommendation_prompt(symbol, market_data, analysis_result)
        return await self._call_with_retry(prompt, "trading_recommendation")

    async def generate_content(
        self,
        content_type: ContentType,
        symbol: str,
        market_data: dict[str, Any],
        analysis_result: dict[str, Any],
        length: str = "MEDIUM",
    ) -> dict[str, Any]:
        """توليد محتوى مالي احترافي."""
        prompt = self._build_content_prompt(content_type, symbol, market_data, analysis_result, length)
        return await self._call_with_retry(prompt, f"content_{content_type.value}")

    async def analyze_chart(
        self,
        symbol: str,
        chart_data: dict[str, Any],
        timeframe: Timeframe,
    ) -> dict[str, Any]:
        """تحليل الشارت الفني."""
        prompt = self._build_chart_analysis_prompt(symbol, chart_data, timeframe)
        return await self._call_with_retry(prompt, f"chart_analysis_{timeframe.value}", use_vision=True)

    async def _call_with_retry(
        self,
        prompt: str,
        request_type: str,
        use_vision: bool = False,
        image_path: str | None = None,
    ) -> dict[str, Any]:
        """استدعاء النموذج مع إعادة المحاولة والتحول التلقائي بين المزودين."""
        # بناء قائمة المزودين: الأساسي أولاً ثم الاحتياطي
        providers_order: list[str] = []
        if self.config.provider == "gemini":
            if self.config.gemini_key:
                providers_order.append("gemini")
            if self.config.groq_key:
                providers_order.append("groq")
        elif self.config.provider == "groq":
            if self.config.groq_key:
                providers_order.append("groq")
            if self.config.gemini_key:
                providers_order.append("gemini")
        else:
            if self.config.gemini_key:
                providers_order.append("gemini")
            if self.config.groq_key:
                providers_order.append("groq")

        if not providers_order:
            raise RuntimeError("No AI provider configured")

        last_error: Exception | None = None
        last_status: int | None = None
        request_id = uuid4().hex[:12]
        t0 = time.monotonic()
        max_attempts = self.config.max_retries + 1

        # محاولة كل مزود على حدة مع إعادة المحاولة الداخلية
        for provider_idx, provider in enumerate(providers_order):
            provider_last_err: Exception | None = None
            provider_last_status: int | None = None

            for attempt in range(max_attempts):
                try:
                    if provider == "gemini":
                        result = await self._call_gemini(prompt, self.config.gemini_model, image_path)
                    elif provider == "groq":
                        result = await self._call_groq(prompt, self.config.groq_model)
                    else:
                        continue

                    latency = (time.monotonic() - t0) * 1000
                    self._record_success(request_id, provider, request_type, latency, prompt)
                    log.info(
                        "ai_analysis_ok request_id=%s provider=%s attempt=%d type=%s latency=%.2fms",
                        request_id, provider, attempt, request_type, latency,
                    )
                    return result

                except (ConnectionError, TimeoutError, OSError) as e:
                    last_error = e

                    status_code = None
                    if hasattr(e, 'response') and e.response is not None:
                        status_code = e.response.status_code
                        last_status = status_code
                    elif hasattr(e, 'status_code'):
                        status_code = e.status_code
                        provider_last_status = status_code
                        last_status = status_code

                    retryable = _is_retryable(status_code, e)
                    log.warning(
                        "ai_analysis_fail request_id=%s provider=%s attempt=%d status=%s retryable=%s error=%s",
                        request_id, provider, attempt, status_code, retryable, e,
                    )

                    # إذا كان الخطأ غير قابل لإعادة المحاولة، انتقل للمزود التالي فوراً
                    if not retryable:
                        break

                    # إن لم تكن المحاولة الأخيرة، انتظر قبل إعادة المحاولة
                    if attempt < max_attempts - 1:
                        wait_time = _exponential_backoff_with_jitter(attempt)
                        await asyncio.sleep(wait_time)

        latency = (time.monotonic() - t0) * 1000
        self._record_failure(request_id, request_type, latency, str(last_error), prompt)
        raise RuntimeError(f"AI analysis failed after retries: last_err={last_error}, last_status={last_status}")

    async def _call_gemini(
        self,
        prompt: str,
        model: str,
        image_path: str | None = None,
    ) -> dict[str, Any]:
        client = await self._get_client()
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={self.config.gemini_key}"
        )

        parts: list[dict] = [{"text": prompt}]
        if image_path:
            import base64
            from pathlib import Path
            b64 = base64.b64encode(Path(image_path).read_bytes()).decode()
            parts.append({"inline_data": {"mime_type": "image/png", "data": b64}})

        body = {
            "contents": [{"parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
                "maxOutputTokens": 8192,
            },
        }

        response = await client.post(url, json=body)
        response.raise_for_status()
        data = response.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return self._extract_json(text)

    async def _call_groq(self, prompt: str, model: str) -> dict[str, Any]:
        client = await self._get_client()
        url = "https://api.groq.com/openai/v1/chat/completions"
        body = {
            "model": model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "Return ONLY valid JSON. No markdown, no explanations."},
                {"role": "user", "content": prompt},
            ],
        }
        headers = {"Authorization": f"Bearer {self.config.groq_key}"}

        response = await client.post(url, json=body, headers=headers)
        response.raise_for_status()
        data = response.json()
        text = data["choices"][0]["message"]["content"]
        return self._extract_json(text)

    @staticmethod
    def _extract_json(text: str) -> dict[str, Any]:
        text = (text or "").strip()
        if text.startswith("```"):
            import re
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            import re
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
            raise ValueError(f"Failed to extract JSON from response: {text[:200]}")

    def _record_success(
        self,
        request_id: str,
        provider: str,
        request_type: str,
        latency_ms: float,
        prompt: str,
    ) -> None:
        self._usage_stats.total_requests += 1
        self._usage_stats.successful_requests += 1
        self._usage_stats.total_latency_ms += latency_ms
        self._usage_stats.last_request_at = datetime.now(UTC)
        self._usage_stats.provider_breakdown[provider] = (
            self._usage_stats.provider_breakdown.get(provider, 0) + 1
        )

        log_entry = AIRequestLog(
            request_id=request_id,
            timestamp=datetime.now(UTC),
            provider=provider,
            model="",
            prompt_tokens=0,
            response_tokens=0,
            latency_ms=latency_ms,
            success=True,
            prompt_preview=prompt[:100],
        )
        self._request_logs.append(log_entry)
        if len(self._request_logs) > self._max_logs:
            self._request_logs = self._request_logs[-self._max_logs:]

    def _record_failure(
        self,
        request_id: str,
        request_type: str,
        latency_ms: float,
        error: str,
        prompt: str,
    ) -> None:
        self._usage_stats.total_requests += 1
        self._usage_stats.failed_requests += 1
        self._usage_stats.total_latency_ms += latency_ms
        self._usage_stats.last_error_at = datetime.now(UTC)
        self._usage_stats.last_error = error

        log_entry = AIRequestLog(
            request_id=request_id,
            timestamp=datetime.now(UTC),
            provider="unknown",
            model="",
            prompt_tokens=0,
            response_tokens=0,
            latency_ms=latency_ms,
            success=False,
            error=error,
            prompt_preview=prompt[:100],
        )
        self._request_logs.append(log_entry)
        if len(self._request_logs) > self._max_logs:
            self._request_logs = self._request_logs[-self._max_logs:]

    def _build_market_analysis_prompt(
        self,
        symbol: str,
        market_data: dict[str, Any],
        analysis_type: str,
        timeframes: list[Timeframe] | None,
    ) -> str:
        tf_list = [tf.label_ar for tf in (timeframes or [Timeframe.M5, Timeframe.M15, Timeframe.H1, Timeframe.H4, Timeframe.D1])]
        
        def safe_get(key: str, default: Any = 0) -> Any:
            val = market_data.get(key)
            return val if val is not None else default
        
        def safe_fmt(val: Any, fmt: str, default: str = "غير متاح") -> str:
            if val is None:
                return default
            try:
                return format(val, fmt)
            except (ValueError, TypeError):
                return str(val)

        return f"""أنت محلل أسواق مالية محترف متخصص في تحليل عملات Binance.

مهمتك: تحليل {symbol} وإنتاج تحليل JSON منظم وشامل باللغة العربية.

=== البيانات المتاحة ===
السوق: {safe_get('market_type', 'combined')}
السعر الحالي: {format_price(safe_get('price', 0))}
تغير 24س: {format_percentage(safe_get('price_change_pct', 0))}
حجم 24س: {format_volume(safe_get('quote_volume', 0))}

التدفقات:
- Delta: {format_volume(safe_get('delta', 0))}
- CVD: {format_volume(safe_get('cvd', 0))}
- حجم التداول: {format_volume(safe_get('volume', 0))}
- معدل الصفقات: {safe_fmt(safe_get('trade_rate', 0), '.2f')} صفقة/ث

المشتقات:
- الفائدة المفتوحة: {safe_fmt(safe_get('open_interest', 0), ',.0f')}
- تغير الفائدة المفتوحة 5د: {format_percentage(safe_get('open_interest_change_pct', 0))}
- معدل التمويل: {format_percentage(safe_get('funding_rate', 0) * 100)}

السيولة:
- اختلال دفتر الأوامر: {safe_fmt(safe_get('imbalance', 0), '+.4f')}
- السبريد: {safe_fmt(safe_get('spread_bps', 0), '.1f')} نقطة أساس
- جدران السيولة: {safe_get('wall_strength', 'غير متاح')}
- فراغ السيولة: {safe_get('vacuum_score', 'غير متاح')}

التصفيات:
- تصفيات 1د: {format_volume(safe_get('liquidations_1m', 0))}
- عدد التصفيات: {safe_get('liquidation_count_1m', 0)}

الصفقات الكبيرة:
- عدد: {safe_get('large_trade_count', 0)}
- قيمة: {format_volume(safe_get('large_trade_notional', 0))}

العابر بين الفوري والعقود:
- الفارق (Basis): {format_percentage(safe_get('basis_pct', 0))}
- تغير القيادة: {safe_get('lead_lag_evidence', 'غير متاح')}

هيمنة السوق:
- BTC.D: {safe_get('BTC.D', 'غير متاح')}%
- USDT.D: {safe_get('USDT.D', 'غير متاح')}%

=== متطلبات التحليل ===
نوع التحليل: {analysis_type}
الأطر الزمنية للمقارنة: {', '.join(tf_list)}

أجب بـ JSON فقط بالهيكل التالي:
{{
  "symbol": "{symbol}",
  "market_structure": {{
    "trend": "uptrend|downtrend|neutral",
    "trend_strength": 0-100,
    "structure_analysis": "تحليل هيكل السوق باللغة العربية",
    "key_levels": {{"support": [], "resistance": []}}
  }},
  "price_action": {{
    "current_phase": "accumulation|distribution|markup|markdown|reaccumulation|redistribution",
    "candle_analysis": "تحليل الشموع الحالي",
    "breakout_status": "confirmed|failed|testing|none"
  }},
  "volume_analysis": {{
    "volume_trend": "increasing|decreasing|stable",
    "anomaly_detected": true/false,
    "delta_analysis": "تحليل دلتا التدفق",
    "cvd_analysis": "تحليل CVD"
  }},
  "liquidity_analysis": {{
    "key_liquidity_zones": [],
    "liquidity_sweeps": [],
    "stop_hunt_zones": [],
    "orderbook_imbalance_interpretation": "تفسير اختلال دفتر الأوامر"
  }},
  "derivatives_analysis": {{
    "open_interest_trend": "increasing|decreasing|stable",
    "funding_interpretation": "تفسير معدل التمويل",
    "basis_analysis": "تحليل الفارق بين الفوري والعقود",
    "liquidation_pressure": "ضغط التصفيات"
  }},
  "market_context": {{
    "btc_correlation": "علاقة مع البيتكوين",
    "market_sentiment": "bullish|bearish|neutral",
    "dominance_impact": "تأثير الهيمنة"
  }},
  "scenarios": {{
    "bullish": {{
      "probability": 0-100,
      "description": "وصف السيناريو الصعودي",
      "conditions": ["شرط 1", "شرط 2"],
      "targets": []
    }},
    "bearish": {{
      "probability": 0-100,
      "description": "وصف السيناريو الهبوطي",
      "conditions": ["شرط 1", "شرط 2"],
      "targets": []
    }},
    "neutral": {{
      "probability": 0-100,
      "description": "وصف السيناريو الجانبي",
      "conditions": ["شرط 1", "شرط 2"],
      "targets": []
    }}
  }},
  "invalidation_conditions": ["شرط إلغاء 1", "شرط إلغاء 2"],
  "confidence_score": 0-100,
  "analysis_timestamp": "ISO timestamp",
  "data_quality": "high|medium|low",
  "limitations": ["قيود 1", "قيود 2"]
}}"""

    def _build_recommendation_prompt(
        self,
        symbol: str,
        market_data: dict[str, Any],
        analysis_result: dict[str, Any],
    ) -> str:
        scenarios = analysis_result.get("scenarios", {})
        bullish_prob = scenarios.get("bullish", {}).get("probability", 0)
        bearish_prob = scenarios.get("bearish", {}).get("probability", 0)
        neutral_prob = scenarios.get("neutral", {}).get("probability", 0)

        return f"""أنت محلل تداول محترف ينتج توصيات تداول قابلة للتنفيذ.

مهمتك: بناءً على تحليل {symbol}، أصدر توصية تداول واحدة محددة بدقة.

=== ملخص التحليل ===
الاتجاه: {analysis_result.get('market_structure', {}).get('trend', 'غير محدد')}
قوة الاتجاه: {analysis_result.get('market_structure', {}).get('trend_strength', 0)}/100
السيناريو الصعودي: {bullish_prob}%
السيناريو الهبوطي: {bearish_prob}%
السيناريو الجانبي: {neutral_prob}%
مستوى الثقة: {analysis_result.get('confidence_score', 0)}/100

=== بيانات السوق الحالية ===
السعر: {format_price(market_data.get('price', 0))}
دعم رئيسي: {analysis_result.get('market_structure', {}).get('key_levels', {}).get('support', [])}
مقاومة رئيسية: {analysis_result.get('market_structure', {}).get('key_levels', {}).get('resistance', [])}

أجب بـ JSON فقط بالهيكل التالي:
{{
  "symbol": "{symbol}",
  "market_type": "spot|futures",
  "direction": "long|short|wait",
  "timeframe": "5m|15m|1h|4h|1d",
  "entry_zone": {{"min": 0.0, "max": 0.0}},
  "stop_loss": 0.0,
  "take_profits": [{{"level": 1, "price": 0.0, "percentage": 30}}, {{"level": 2, "price": 0.0, "percentage": 40}}, {{"level": 3, "price": 0.0, "percentage": 30}}],
  "risk_reward_ratio": 0.0,
  "position_size_pct": 0.0,
  "leverage": 1,
  "rationale": "أسباب التوصية باللغة العربية مع الإشارة لمؤشرات محددة",
  "confidence": 0-100,
  "validity_hours": 24,
  "invalidation_conditions": ["شرط إلغاء 1", "شرط إلغاء 2"],
  "risks": ["مخاطرة 1", "مخاطرة 2"],
  "fees_impact_bps": 0,
  "expected_value": 0.0,
  "status": "watch|active",
  "generated_at": "ISO timestamp"
}}

قواعد صارمة:
- لا تصدر توصية إذا كانت الثقة < 65
- لا تصدر توصية إذا كانت نسبة العائد للمخاطرة < 1.5
- منطقة الدخول يجب أن تكون منطقية بناءً على الدعم/المقاومة
- وقف الخسارة يجب أن يكون تحت/فوق مستوى محوري واضح
- الأهداف يجب أن تكون عند مستويات مقاومة/دعم تالية
- احسب الرسوم (0.04% للمستقبل، 0.1% للفوري) وأثرها على العائد
- لا تخترع أسعاراً - استخدم المستويات من التحليل فقط"""

    def _build_content_prompt(
        self,
        content_type: ContentType,
        symbol: str,
        market_data: dict[str, Any],
        analysis_result: dict[str, Any],
        length: str,
    ) -> str:
        length_guide = {
            "SHORT": "150-250 كلمة",
            "MEDIUM": "300-500 كلمة",
            "LONG": "600-1000 كلمة",
        }

        return f"""أنت كاتب مالي محترف ينتج محتوىً للنشر على منصة Binance Square.

مهمتك: كتابة {content_type.label_ar} عن {symbol} باللغة العربية الفصحى الاحترافية.

=== نوع المحتوى ===
{content_type.label_ar} ({content_type.value})

=== البيانات المرجعية ===
{symbol} - السعر: {format_price(market_data.get('price', 0))} | تغير 24س: {format_percentage(market_data.get('price_change_pct', 0))}
الاتجاه: {analysis_result.get('market_structure', {}).get('trend', 'غير محدد')} | الثقة: {analysis_result.get('confidence_score', 0)}%
السيناريو المرجح: {max(analysis_result.get('scenarios', {}).items(), key=lambda x: x[1].get('probability', 0))[0] if analysis_result.get('scenarios') else 'غير محدد'}

=== متطلبات المحتوى ===
الطول: {length_guide.get(length, 'MEDIUM')}
الأسلوب: تحليلي، مهني، موضوعي، خالٍ من المبالغة
المصطلحات: استخدم المصطلحات المالية العربية القياسية (مرفق القاموس)
البنية: مقدمة → تحليل مفصل → سيناريوهات → خلاصة مع متابعة

ممنوع:
- وعود بالربح أو ضمانات
- مصطلحات عامية أو غير دقيقة
- أرقام مختلقة غير موجودة في البيانات
- توصيات مباشرة بالشراء/البيع (هذا للمحتوى التعليمي/التحليلي فقط)

أجب بـ JSON فقط:
{{
  "title": "عنوان المقال بالعربية",
  "content": "المحتوى الكامل بالعربية مع تنسيق الفقرات",
  "summary": "ملخص تنفيذي 2-3 سطور",
  "key_points": ["نقطة رئيسية 1", "نقطة رئيسية 2", "نقطة رئيسية 3"],
  "tags": ["وسم1", "وسم2", "وسم3"],
  "content_type": "{content_type.value}",
  "symbol": "{symbol}",
  "word_count": 0,
  "reading_time_minutes": 0,
  "generated_at": "ISO timestamp"
}}"""

    def _build_chart_analysis_prompt(
        self,
        symbol: str,
        chart_data: dict[str, Any],
        timeframe: Timeframe,
    ) -> str:
        return f"""أنت محلل فني محترف يحلل شارت {symbol} على إطار {timeframe.label_ar}.

=== بيانات الشارت ===
السعر الحالي: {format_price(chart_data.get('price', 0))}
EMA 20: {format_price(chart_data.get('ema20', 0))}
EMA 50: {format_price(chart_data.get('ema50', 0))}
EMA 200: {format_price(chart_data.get('ema200', 0))}
RSI 14: {chart_data.get('rsi14', 0):.1f}
MACD: {chart_data.get('macd_histogram', 0):.4f}
ATR 14: {format_price(chart_data.get('atr14', 0))}
حجم التداول / متوسط 20: {chart_data.get('volume_ratio_20', 0):.2f}x
أقرب دعم: {format_price(chart_data.get('support', 0))}
أقرب مقاومة: {format_price(chart_data.get('resistance', 0))}

أجب بـ JSON فقط:
{{
  "symbol": "{symbol}",
  "timeframe": "{timeframe.value}",
  "trend": "uptrend|downtrend|neutral",
  "trend_strength": 0-100,
  "ema_alignment": "bullish|bearish|mixed",
  "rsi_signal": "oversold|overbought|neutral|bullish_divergence|bearish_divergence",
  "macd_signal": "bullish|bearish|neutral",
  "volume_confirmation": true/false,
  "support_resistance": {{"support": [], "resistance": []}},
  "chart_patterns": ["نمط 1", "نمط 2"],
  "key_observations": ["ملاحظة 1", "ملاحظة 2"],
  "signal_status": "confirmed|no_signal|weak_signal",
  "confidence_score": 0-100,
  "analysis_timestamp": "ISO timestamp"
}}"""


def create_ai_engine(config: AIConfig) -> AIAnalysisEngine:
    """Factory function to create AI analysis engine."""
    return AIAnalysisEngine(config)


__all__ = [
    "AIAnalysisEngine",
    "AIConnectionTestResult",
    "AIModelStatus",
    "AIProvider",
    "AIRequestLog",
    "AIUsageStats",
    "create_ai_engine",
]