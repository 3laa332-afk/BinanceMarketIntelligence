from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from typing import Any

LIVE_INTERVALS = (2, 5, 10)
LIVE_PATH_PREFIXES = (
    "/health",
    "/diagnostics/",
    "/market/",
    "/cross-market/",
    "/large-trades",
    "/trade-clusters",
    "/liquidations",
    "/derivatives/",
    "/liquidity/",
    "/orderbook/",
    "/spot-futures/",
)
STATIC_PATHS = {"/universe/stats", "/monitoring/tiers"}

LIVE_STATUS_CSS = """
<style>
.bmi-live-status-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(240px, 1fr));
  gap: 0.75rem;
  margin: 0.65rem 0 0.8rem;
  align-items: stretch;
}
.bmi-live-status-card {
  box-sizing: border-box;
  min-width: 240px;
  height: auto;
  min-height: 112px;
  padding: 0.8rem 0.9rem;
  border: 1px solid #d7dde5;
  border-right: 5px solid #3973ac;
  border-radius: 0.7rem;
  background: #f4f8fc;
  overflow: visible;
}
.bmi-live-status-good { border-right-color: #16803b; background: #f1faf4; }
.bmi-live-status-warning { border-right-color: #d99b00; background: #fff9e8; }
.bmi-live-status-muted { border-right-color: #7b8794; background: #f5f6f8; }
.bmi-live-status-danger { border-right-color: #c62828; background: #ffebee; }
.bmi-live-status-label,
.bmi-live-status-value,
.bmi-live-status-note {
  white-space: normal;
  overflow: visible;
  text-overflow: clip;
  word-break: normal;
}
.bmi-live-status-label { color: #4b5663; font-size: 0.86rem; font-weight: 700; }
.bmi-live-status-value {
  margin-top: 0.35rem;
  color: #17212b;
  font-size: 1.25rem;
  font-weight: 800;
  line-height: 1.45;
}
.bmi-live-status-value-ltr {
  direction: ltr;
  unicode-bidi: isolate;
  text-align: right;
  font-family: Consolas, "Courier New", monospace;
}
.bmi-live-status-note { margin-top: 0.25rem; color: #667282; font-size: 0.78rem; }
label[data-selected="true"]:has(input[aria-label="التحديث الحي"]) > div:first-of-type {
  background-color: #16803b !important;
}
@media (max-width: 1100px) {
  .bmi-live-status-grid { grid-template-columns: repeat(2, minmax(240px, 1fr)); }
}
@media (max-width: 600px) {
  .bmi-live-status-grid { grid-template-columns: minmax(0, 1fr); }
  .bmi-live-status-card { min-width: 0; }
}
</style>
"""


@dataclass(frozen=True)
class LiveStatusCard:
    label: str
    value: str
    tone: str = "info"
    note: str = ""
    ltr: bool = False


def live_status_html(cards: list[LiveStatusCard]) -> str:
    rendered = []
    for card in cards:
        value_class = " bmi-live-status-value-ltr" if card.ltr else ""
        note = (
            f'<div class="bmi-live-status-note">{escape(card.note)}</div>'
            if card.note
            else ""
        )
        rendered.append(
            f'<section class="bmi-live-status-card bmi-live-status-{escape(card.tone)}">'
            f'<div class="bmi-live-status-label">{escape(card.label)}</div>'
            f'<div class="bmi-live-status-value{value_class}">{escape(card.value)}</div>'
            f"{note}</section>"
        )
    return LIVE_STATUS_CSS + '<div class="bmi-live-status-grid">' + "".join(rendered) + "</div>"


def cache_class(path: str) -> str:
    if path in STATIC_PATHS:
        return "static"
    if path == "/market/overview" or "rankings" in path:
        return "table"
    if path.startswith(LIVE_PATH_PREFIXES):
        return "live"
    return "table"


def normalize_interval(value: Any) -> int:
    try:
        interval = int(value)
    except (TypeError, ValueError):
        return 5
    return interval if interval in LIVE_INTERVALS else 5


def parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=value.tzinfo or UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=parsed.tzinfo or UTC)


def source_age_seconds(event_time: Any, now: datetime | None = None) -> float | None:
    event = parse_timestamp(event_time)
    if event is None:
        return None
    current = now or datetime.now(UTC)
    return max(0.0, (current - event).total_seconds())


def freshness_label(event_time: Any, *, stale_after: float = 15.0) -> str:
    age = source_age_seconds(event_time)
    if age is None:
        return "غير متاحة"
    if age > stale_after:
        return "متأخرة"
    return "حية"


def latest_market_event(payload: dict[str, Any]) -> Any:
    return (
        payload.get("last_message")
        or payload.get("event_time")
        or payload.get("last_update")
        or payload.get("updated_at")
    )


@dataclass
class LastGoodResponses:
    values: dict[tuple[str, tuple[tuple[str, Any], ...]], dict[str, Any]] = field(
        default_factory=dict
    )

    def resolve(
        self,
        path: str,
        params: tuple[tuple[str, Any], ...],
        value: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], bool]:
        key = (path, params)
        if value:
            self.values[key] = value
            return value, False
        previous = self.values.get(key)
        if previous is None:
            return {}, True
        return previous, True


def bounded_fast_params(
    path: str, params: tuple[tuple[str, Any], ...]
) -> tuple[tuple[str, Any], ...]:
    if path != "/market/overview":
        return params
    values = dict(params)
    values["limit"] = min(100, int(values.get("limit", 100)))
    return tuple(values.items())
