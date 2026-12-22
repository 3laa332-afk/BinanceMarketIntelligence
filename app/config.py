from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.content_engine.models import DEFAULT_SQUARE_EXCLUDED_STABLECOINS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.runtime"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    binance_env: Literal["production"] = "production"
    watchlist: list[str] = Field(default_factory=list)
    pinned_watchlist: list[str] = Field(
        default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT", "ALLOUSDT"]
    )
    quote_assets: list[str] = Field(default_factory=lambda: ["USDT"])
    market_mode: Literal["watchlist", "dynamic"] = "dynamic"
    max_symbols: int = Field(10, ge=1, le=500)
    deep_monitor_max_spot: int = Field(75, ge=1, le=200)
    deep_monitor_max_futures: int = Field(75, ge=1, le=200)
    advanced_monitor_max_spot: int = Field(20, ge=0, le=100)
    advanced_monitor_max_futures: int = Field(20, ge=0, le=100)
    universe_refresh_seconds: int = Field(900, ge=30)
    ranking_refresh_seconds: int = Field(60, ge=15)
    min_tier_residence_seconds: int = Field(300, ge=0)
    min_quote_volume_usdt: float = Field(1_000_000, ge=0)
    stream_group_symbols: int = Field(40, ge=5, le=100)
    enable_spot: bool = True
    enable_futures: bool = True
    orderbook_depth: int = Field(20, ge=5, le=1000)
    database_url: str = "sqlite+aiosqlite:///./data/market_intelligence.db"
    telemetry_database_url: str = "sqlite+aiosqlite:///./data/market_telemetry.db"
    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_review_enabled: bool = True
    telegram_allowed_user_ids: list[int] = Field(default_factory=list)
    telegram_allowed_chat_ids: list[int] = Field(default_factory=list)
    telegram_review_credential_file: str = ""
    alert_min_confidence: float = Field(70, ge=0, le=100)
    retention_days: int = Field(30, ge=1)
    raw_market_retention_hours: int = Field(1, ge=1, le=24)
    log_level: str = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = Field(8000, ge=1, le=65535)
    rest_poll_seconds: int = Field(30, ge=10)
    stale_after_seconds: int = Field(90, ge=10)
    queue_size: int = Field(10_000, ge=100)
    dominance_poll_interval_seconds: int = Field(30, ge=10, le=300)
    dominance_baseline_btc_pct: float = Field(57.68, ge=0, le=100)
    dominance_baseline_usdt_pct: float = Field(8.32, ge=0, le=100)
    btc_dominance_up_level_1: float = Field(58.50, ge=0, le=100)
    btc_dominance_up_level_2: float = Field(60.00, ge=0, le=100)
    btc_dominance_down_level_1: float = Field(56.50, ge=0, le=100)
    btc_dominance_down_level_2: float = Field(55.00, ge=0, le=100)
    usdt_dominance_up_level_1: float = Field(8.50, ge=0, le=100)
    usdt_dominance_up_level_2: float = Field(9.00, ge=0, le=100)
    usdt_dominance_down_level_1: float = Field(8.00, ge=0, le=100)
    usdt_dominance_down_level_2: float = Field(7.50, ge=0, le=100)
    dominance_share_move_threshold_pct: float = Field(0.15, gt=0, le=10)
    dominance_market_move_threshold_pct: float = Field(1.0, gt=0, le=100)
    dominance_scalp_partial_profit_pct: float = Field(2.5, gt=0, le=100)
    dominance_scalp_full_profit_pct: float = Field(5.0, gt=0, le=100)
    dominance_scalp_loss_limit_pct: float = Field(2.0, gt=0, le=100)
    content_engine_enabled: bool = True
    content_engine_scan_interval_seconds: float = Field(10, gt=0)
    content_engine_maximum_market_data_age_seconds: int = Field(30, gt=0)
    content_engine_maximum_derivatives_age_seconds: int = Field(60, gt=0)
    content_engine_maximum_orderbook_age_seconds: int = Field(15, gt=0)
    content_engine_maximum_cross_market_age_seconds: int = Field(30, gt=0)
    content_engine_event_expiry_seconds: int = Field(300, gt=0)
    content_writer_enabled: bool = True
    content_writer_provider: Literal["deterministic", "llm"] = "deterministic"
    content_writer_default_length: Literal["SHORT", "MEDIUM", "LONG"] = "MEDIUM"
    content_writer_scan_interval_seconds: float = Field(10, gt=0)
    content_writer_maximum_event_age_seconds: int = Field(180, gt=0)
    content_writer_llm_api_key: str = ""
    square_publisher_enabled: bool = False
    square_credential_file: str = ""
    square_maximum_draft_age_seconds: int = Field(300, gt=0)
    # Minimum closed-candle confirmation for chart-derived (non-event) drafts.
    # Strictly below 1.0; a value of 1.0 would make chart drafts unreviewable.
    square_chart_draft_min_confidence: float = Field(0.5, gt=0, lt=1)
    square_global_cooldown_minutes: int = Field(180, ge=1, le=10_080)
    square_symbol_cooldown_minutes: int = Field(360, ge=0, le=10_080)
    square_daily_post_limit: int = Field(30, ge=1, le=100)
    square_excluded_stablecoins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: sorted(DEFAULT_SQUARE_EXCLUDED_STABLECOINS)
    )
    # Image posts use the officially supported multi-image flow. Off by default
    # so text-only publishing keeps its verified behaviour; enabling it sends
    # one reviewer-linked PNG with each approved draft.
    square_image_posts_enabled: bool = False

    # ===== AI / LLM (free tier: FreeLLMAPI primary, Gemini/Groq fallback) =====
    ai_enabled: bool = True
    llm_provider: Literal["freellmapi", "gemini", "groq"] = "freellmapi"
    llm_timeout: int = Field(45, ge=5, le=180)
    llm_max_retries: int = Field(2, ge=0, le=5)

    freellmapi_api_key: str = ""
    freellmapi_base_url: str = "http://localhost:3001/v1"
    freellmapi_model: str = "auto"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    gemini_vision_model: str = "gemini-2.0-flash"

    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    # ===== Feature flags =====
    news_enabled: bool = True
    research_enabled: bool = True
    scenario_enabled: bool = True
    chart_analysis_enabled: bool = True

    # ===== Research limits =====
    research_default_interval: Literal["1h", "4h", "1d"] = "4h"
    research_max_news_items: int = Field(15, ge=1, le=100)
    research_max_chart_bytes: int = Field(4_000_000, ge=100_000, le=20_000_000)

    # ===== Scenario output =====
    scenario_min_confidence: float = Field(0.5, ge=0, le=1)
    scenario_max_items: int = Field(3, ge=1, le=10)
    scenario_require_invalidation: bool = True

    @field_validator("watchlist", "pinned_watchlist", "quote_assets", mode="before")
    @classmethod
    def parse_watchlist(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return [str(part).strip().upper() for part in parsed if str(part).strip()]
            except json.JSONDecodeError:
                pass
            return [part.strip().upper() for part in value.split(",") if part.strip()]
        return value

    @field_validator("square_excluded_stablecoins", mode="before")
    @classmethod
    def parse_square_excluded_stablecoins(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    value = parsed
                else:
                    value = value.split(",")
            except json.JSONDecodeError:
                value = value.split(",")
        if not isinstance(value, (list, tuple, set, frozenset)):
            raise TypeError("square_excluded_stablecoins_must_be_a_list")
        return list(dict.fromkeys(str(asset).strip().upper() for asset in value if str(asset).strip()))

    @field_validator("telegram_allowed_user_ids", "telegram_allowed_chat_ids", mode="before")
    @classmethod
    def parse_id_list(cls, value: object) -> object:
        if isinstance(value, int):
            return [value]
        if isinstance(value, str):
            value = value.strip()
            if not value: return []
            try: return [int(item) for item in json.loads(value)]
            except (json.JSONDecodeError, TypeError): return [int(item.strip()) for item in value.split(",") if item.strip()]
        return value

    @field_validator("watchlist", "pinned_watchlist", "quote_assets")
    @classmethod
    def validate_symbols(cls, value: list[str]) -> list[str]:
        if any(not s.isascii() or not s.isalnum() or len(s) > 20 for s in value):
            raise ValueError("symbol list contains an invalid Binance symbol")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def validate_integrations(self) -> Settings:
        if not (
            self.btc_dominance_up_level_1 < self.btc_dominance_up_level_2
            and self.btc_dominance_down_level_1 > self.btc_dominance_down_level_2
            and self.btc_dominance_down_level_1 < self.btc_dominance_up_level_1
            and self.usdt_dominance_up_level_1 < self.usdt_dominance_up_level_2
            and self.usdt_dominance_down_level_1 > self.usdt_dominance_down_level_2
            and self.usdt_dominance_down_level_1 < self.usdt_dominance_up_level_1
        ):
            raise ValueError("dominance levels must be ordered and non-overlapping")
        if self.dominance_scalp_full_profit_pct <= self.dominance_scalp_partial_profit_pct:
            raise ValueError("full profit level must exceed partial profit level")
        if self.telegram_enabled and not (self.telegram_bot_token and self.telegram_chat_id):
            self.telegram_enabled = False
        if self.watchlist and not self.pinned_watchlist:
            self.pinned_watchlist = self.watchlist
        elif self.watchlist:
            self.pinned_watchlist = list(dict.fromkeys(self.pinned_watchlist + self.watchlist))
        if not self.pinned_watchlist:
            self.pinned_watchlist = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "ALLOUSDT"]
        self.watchlist = self.pinned_watchlist[: self.max_symbols]

        if self.ai_enabled and (self.llm_provider == "gemini" and not self.gemini_api_key.strip() or self.llm_provider == "groq" and not self.groq_api_key.strip()):
                self.ai_enabled = False

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
