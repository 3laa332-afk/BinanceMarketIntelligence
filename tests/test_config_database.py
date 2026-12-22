import asyncio
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import text

from app.config import Settings
from app.runtime import MarketRuntime
from app.storage.database import (
    AlertRecord,
    ContentEventEvidenceRecord,
    ContentEventRecord,
    Database,
)


def test_config_parses_and_deduplicates_watchlist():
    settings = Settings(watchlist="btcusdt,ETHUSDT,BTCUSDT", pinned_watchlist=[], max_symbols=2)
    assert settings.watchlist == ["BTCUSDT", "ETHUSDT"]
    assert settings.pinned_watchlist == ["BTCUSDT", "ETHUSDT"]
    assert not settings.telegram_enabled


def test_config_rejects_invalid_symbol():
    with pytest.raises(ValidationError):
        Settings(watchlist="BTC/USDT")


def test_telemetry_database_defaults_to_separate_sqlite_file():
    settings = Settings(_env_file=None)
    assert settings.telemetry_database_url == (
        "sqlite+aiosqlite:///./data/market_telemetry.db"
    )
    assert settings.telemetry_database_url != settings.database_url


def test_legacy_watchlist_is_merged_into_pinned():
    settings = Settings(watchlist="BNBUSDT", pinned_watchlist=["BTCUSDT"])
    assert settings.pinned_watchlist == ["BTCUSDT", "BNBUSDT"]
    assert settings.market_mode == "dynamic"


def test_square_publishing_pacing_defaults_and_bounds():
    settings = Settings(_env_file=None)
    assert settings.square_global_cooldown_minutes == 180
    assert settings.square_symbol_cooldown_minutes == 360
    assert settings.square_daily_post_limit == 6
    assert set(settings.square_excluded_stablecoins) == {
        "USDC", "FDUSD", "DAI", "TUSD", "USDE", "BUSD", "USDP", "USD1"
    }
    assert Settings(
        _env_file=None,
        square_excluded_stablecoins="usdc,FDUSD,USDC",
    ).square_excluded_stablecoins == ["USDC", "FDUSD"]
    with pytest.raises(ValidationError):
        Settings(_env_file=None, square_global_cooldown_minutes=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, square_daily_post_limit=101)


def test_square_stablecoin_env_accepts_comma_separated_values(monkeypatch):
    monkeypatch.setenv("SQUARE_EXCLUDED_STABLECOINS", "usdc,FDUSD,USDC")
    settings = Settings(_env_file=None)
    assert settings.square_excluded_stablecoins == ["USDC", "FDUSD"]


@pytest.mark.asyncio
async def test_database_roundtrip():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    now = datetime.now(UTC)
    await database.save("metric", "spot", "BTCUSDT", now, {"delta": 2}, 10)
    rows = await database.latest(symbol="BTCUSDT")
    assert rows[0]["delta"] == 2
    await database.close()


@pytest.mark.asyncio
async def test_alert_history_returns_creation_time_for_merging():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    now = datetime.now(UTC)
    await database.save_alert(
        "spot:BTCUSDT:spike",
        {
            "symbol": "BTCUSDT",
            "severity": "warning",
            "confidence": 80,
            "event_time": now.isoformat(),
        },
    )

    history = await database.alert_history()

    assert len(history) == 1
    created_at, payload = history[0]
    assert payload == {
        "symbol": "BTCUSDT",
        "severity": "warning",
        "confidence": 80,
        "event_time": now.isoformat(),
    }
    assert created_at.tzinfo is UTC
    await database.close()


@pytest.mark.asyncio
async def test_sqlite_per_connection_pragmas(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'pragmas.db'}")
    await database.initialize()

    async def values():
        async with database.engine.connect() as connection:
            return {
                name: (await connection.execute(text(f"PRAGMA {name}"))).scalar()
                for name in (
                    "journal_mode",
                    "synchronous",
                    "temp_store",
                    "cache_size",
                    "busy_timeout",
                )
            }

    expected = {
        "journal_mode": "wal",
        "synchronous": 1,
        "temp_store": 2,
        "cache_size": -64000,
        "busy_timeout": 15000,
    }
    assert await values() == expected

    await database.engine.dispose()
    assert await values() == expected
    await database.close()


@pytest.mark.asyncio
async def test_storage_indexes_keep_hot_queries_and_drop_telemetry_write_overhead(
    tmp_path,
):
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'indexes.db'}")
    await database.initialize()
    async with database.engine.begin() as connection:
        await connection.execute(
            text(
                "CREATE INDEX ix_phase23_records_kind "
                "ON phase23_records (kind)"
            )
        )
    await database.initialize()

    async with database.engine.connect() as connection:
        async def index_names(table):
            rows = await connection.execute(text(f"PRAGMA index_list({table})"))
            return {row[1] for row in rows}

        phase23_indexes = await index_names("phase23_records")
        market_indexes = await index_names("market_records")
        publish_plan = (
            await connection.execute(
                text(
                    "EXPLAIN QUERY PLAN SELECT id FROM content_publish_records "
                    "WHERE safe_error = 'x' AND created_at >= '2026-01-01' "
                    "AND created_at < '2026-01-02' LIMIT 1"
                )
            )
        ).all()

    assert "ix_phase23_records_event_time" in phase23_indexes
    assert "ix_phase23_records_kind" not in phase23_indexes
    assert "ix_market_records_kind_time" in market_indexes
    assert "ix_market_records_symbol_time" in market_indexes
    assert "ix_market_records_market_type" not in market_indexes
    assert any("ix_content_publish_safe_error_created" in row[3] for row in publish_plan)
    await database.close()


def test_slow_sql_statement_is_reported(monkeypatch, caplog):
    database = Database("sqlite+aiosqlite:///:memory:")
    connection = SimpleNamespace(info={})
    ticks = iter((1.0, 1.6))
    monkeypatch.setattr("app.storage.database.time.perf_counter", lambda: next(ticks))
    statement = "INSERT INTO market_records (symbol) VALUES (?)"

    with caplog.at_level(logging.WARNING, logger="app.storage.database"):
        database._before_cursor_execute(
            connection, None, statement, None, None, False
        )
        database._after_cursor_execute(
            connection, None, statement, None, None, False
        )

    assert database.slow_statement_count == 1
    assert database.last_slow_statement == statement
    assert database.last_slow_statement_ms == 600
    assert "database_statement_slow" in caplog.text


@pytest.mark.asyncio
async def test_database_health_reports_slow_write_lock_waits():
    database = Database("sqlite+aiosqlite:///:memory:")

    async def waiter():
        async with database._write_lock:
            pass

    async with database._write_lock:
        task = asyncio.create_task(waiter(), name="test-database-writer")
        await asyncio.sleep(0.12)
        assert database.storage_health()["database_write_lock_owner"] is not None
    await task

    health = database.storage_health()
    assert health["database_write_lock_slow_waits"] == 1
    assert health["database_write_lock_last_waiter"] == "test-database-writer"
    assert health["database_write_lock_last_wait_owner"] is not None
    assert health["database_write_lock_locked"] is False
    await database.close()


@pytest.mark.asyncio
async def test_database_health_identifies_slow_lock_operation():
    database = Database("sqlite+aiosqlite:///:memory:")
    async with database._write_lock:
        await asyncio.sleep(0.51)

    health = database.storage_health()
    assert health["database_write_lock_slow_holds"] == 1
    assert "test_database_health_identifies_slow_lock_operation" in (
        health["database_write_lock_last_slow_operation"]
    )
    await database.close()


@pytest.mark.asyncio
async def test_liquidity_migration_and_batch_write():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    now = datetime.now(UTC)
    insert_statements = []

    def capture_insert(_connection, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith("INSERT INTO"):
            insert_statements.append(statement)

    sqlalchemy_event.listen(
        database.engine.sync_engine, "before_cursor_execute", capture_insert
    )
    try:
        await database.save_liquidity_many(
            [
                {
                    "kind": "wall_event",
                    "market_type": "spot",
                    "symbol": "BTCUSDT",
                    "status": "appeared",
                    "wall_id": "wall-1",
                    "event_time": now,
                    "payload": {"confidence": 80},
                },
                {
                    "kind": "vacuum",
                    "market_type": "spot",
                    "symbol": "BTCUSDT",
                    "event_time": now,
                    "payload": {"vacuum_score": 70},
                },
            ]
        )
    finally:
        sqlalchemy_event.remove(
            database.engine.sync_engine, "before_cursor_execute", capture_insert
        )
    async with database.sessions() as session:
        count = await session.scalar(text("SELECT COUNT(*) FROM liquidity_records"))
        indexes = (await session.execute(text("PRAGMA index_list('liquidity_records')"))).all()
    assert count == 2
    assert indexes
    assert insert_statements
    assert all("RETURNING" not in statement.upper() for statement in insert_statements)
    assert database.errors == 0
    await database.close()


@pytest.mark.asyncio
async def test_publish_analytics_table_migration_is_idempotent():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    await database.initialize()
    async with database.engine.connect() as connection:
        tables = await connection.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        )
    assert "content_publish_analytics" in {row[0] for row in tables}
    await database.close()


@pytest.mark.asyncio
async def test_retention_prunes_expired_raw_data_but_keeps_recent_data():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    now = datetime.now(UTC)
    await database.save(
        "old", "spot", "BTCUSDT", now.replace(year=now.year - 1), {"sample": "old"}
    )
    await database.save("recent", "spot", "BTCUSDT", now, {"sample": "recent"})

    deleted = await database.apply_retention(days=30, raw_hours=1, batch_size=1)
    rows = await database.latest(symbol="BTCUSDT")

    assert deleted == 1
    assert [row["kind"] for row in rows] == ["recent"]
    await database.close()


@pytest.mark.asyncio
async def test_retention_prunes_old_alert_and_evidence_details_but_keeps_event():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    now = datetime.now(UTC)
    old = now - timedelta(days=31)
    async with database._write_lock, database.sessions() as session:
        session.add(
            AlertRecord(
                key="old-alert",
                symbol="BTCUSDT",
                severity="info",
                confidence=80,
                created_at=old,
                payload="{}",
            )
        )
        session.add(
            ContentEventRecord(
                event_id="old-event",
                symbol="BTCUSDT",
                market="spot",
                event_type="ORDER_BOOK_WALL",
                direction="up",
                status="expired",
                event_score=80,
                detected_at=old,
                event_time=old,
                calculation_version="test",
                fingerprint="old-fingerprint",
                payload="{}",
            )
        )
        session.add(
            ContentEventEvidenceRecord(
                evidence_id="old-evidence",
                event_id="old-event",
                source_group="orderbook",
                relation="supports",
                observed_at=old,
                calculation_version="test",
                payload="{}",
            )
        )
        await session.commit()

    deleted = await database.apply_retention(days=30, raw_hours=1, batch_size=1)
    async with database.sessions() as session:
        alert_count = await session.scalar(text("SELECT COUNT(*) FROM alerts"))
        event_count = await session.scalar(text("SELECT COUNT(*) FROM content_events"))
        evidence_count = await session.scalar(
            text("SELECT COUNT(*) FROM content_event_evidence")
        )

    assert deleted == 2
    assert alert_count == 0
    assert event_count == 1
    assert evidence_count == 0
    await database.close()


@pytest.mark.asyncio
async def test_retention_loop_runs_bounded_cleanup_and_stops_cleanly(monkeypatch):
    calls = []
    runtime = object.__new__(MarketRuntime)
    runtime.running = True
    runtime.settings = Settings(retention_days=30, raw_market_retention_hours=1)

    class DatabaseStub:
        async def apply_retention(self, *, days, raw_hours, batch_size):
            calls.append((days, raw_hours, batch_size))
            if len(calls) == 2:
                runtime.running = False
            return 0

    runtime.database = DatabaseStub()
    runtime.telemetry_database = DatabaseStub()

    async def skip_sleep(_seconds):
        return None

    monkeypatch.setattr("app.runtime.asyncio.sleep", skip_sleep)

    await runtime.retention_loop()

    assert calls == [(30, 1, 500), (30, 1, 500)]


@pytest.mark.asyncio
async def test_storage_writer_commits_small_batches():
    runtime = object.__new__(MarketRuntime)
    runtime.running = False
    runtime.storage_queue = asyncio.Queue()
    for value in range(12):
        runtime.storage_queue.put_nowait({"value": value})

    class DatabaseStub:
        def __init__(self):
            self.batch_sizes = []

        async def save_many(self, batch):
            self.batch_sizes.append(len(batch))

    runtime.database = DatabaseStub()
    runtime.telemetry_database = DatabaseStub()
    await runtime.storage_loop()

    assert runtime.telemetry_database.batch_sizes == [12]
    assert runtime.database.batch_sizes == []
