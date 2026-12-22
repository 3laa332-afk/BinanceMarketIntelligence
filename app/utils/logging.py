import json
import logging
import re
from datetime import UTC, datetime

_SENSITIVE_PATTERNS = (
    re.compile(r"(https://api\.telegram\.org/bot)[^/\s]+", re.IGNORECASE),
    re.compile(r"((?:api[_-]?key|token|authorization|password)=)[^&\s]+", re.IGNORECASE),
    re.compile(r"(bearer\s+)[^\s]+", re.IGNORECASE),
)


def _redact(value: str) -> str:
    redacted = value
    for pattern in _SENSITIVE_PATTERNS:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact(record.getMessage()),
        }
        for field in (
            "market_type",
            "symbol",
            "snapshot_last_update_id",
            "first_buffered_U",
            "first_buffered_u",
            "previous_u",
            "current_U",
            "current_u",
            "current_pu",
            "buffer_size",
            "gap_reason",
            "gap_category",
            "websocket_group",
            "last_message_time",
        ):
            if hasattr(record, field):
                data[field] = getattr(record, field)
        if record.exc_info:
            data["exception"] = _redact(self.formatException(record.exc_info))
        return json.dumps(data, ensure_ascii=False)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
