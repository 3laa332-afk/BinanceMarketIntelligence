from datetime import UTC, datetime

import pytest

from app.alerts.alert_manager import AlertManager
from app.models.market import MarketEvent


class FakeDatabase:
    def __init__(self):
        self.saved = []

    async def save_alert(self, key, payload):
        self.saved.append((key, payload))


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)
        return True


@pytest.mark.asyncio
async def test_alert_deduplication_and_stale_suppression():
    database, notifier = FakeDatabase(), FakeNotifier()
    manager = AlertManager(database, notifier, min_confidence=70, cooldown_seconds=300)
    event = MarketEvent(
        market_type="spot",
        symbol="BTCUSDT",
        event_time=datetime.now(UTC),
        source="test",
        event_type="spike",
        severity="warning",
        confidence=80,
        title="Spike",
        evidence={
            "volume_zscore": 4.25,
            "largest_trade": 125_000,
            "BTC.D": 57.8,
            "USDT.D": 8.5,
        },
    )
    assert await manager.publish(event)
    assert not await manager.publish(event)
    assert not await manager.publish(event.model_copy(update={"event_type": "other"}), False)
    assert len(notifier.sent) == 1
    assert "4.25 درجة Z" in notifier.sent[0]
    assert "125.0 ألف USDT" in notifier.sent[0]
    assert "57.80%" in notifier.sent[0]
    assert database.saved[-1][1]["suppressed_reason"] == "stale_or_incomplete_data"


@pytest.mark.asyncio
async def test_repeated_suppressed_alerts_are_coalesced_in_storage():
    database, notifier = FakeDatabase(), FakeNotifier()
    manager = AlertManager(database, notifier, min_confidence=70, cooldown_seconds=300)
    event = MarketEvent(
        market_type="spot",
        symbol="BTCUSDT",
        event_time=datetime.now(UTC),
        source="test",
        event_type="spike",
        severity="warning",
        confidence=50,
        title="Spike",
        evidence={},
    )

    assert not await manager.publish(event)
    assert not await manager.publish(event)

    assert len(database.saved) == 1
    assert manager.suppressed["below_minimum_confidence"] == 2
    assert not notifier.sent
