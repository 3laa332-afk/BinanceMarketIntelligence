import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEANUP = ROOT / "scripts" / "cleanup_content_history.py"


def test_offline_cleanup_keeps_recent_raw_data_and_published_history():
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".cleanup_test_") as folder:
        folder_path = Path(folder)
        database = folder_path / "market_intelligence.db"
        compact = folder_path / "compact.db"
        now = datetime.now(UTC).replace(tzinfo=None)

        with closing(sqlite3.connect(database)) as connection:
            connection.executescript(
                """
                CREATE TABLE market_records (
                    id INTEGER PRIMARY KEY, kind TEXT, market_type TEXT, symbol TEXT,
                    event_time TEXT, value REAL, payload TEXT
                );
                CREATE INDEX ix_market_records_event_time ON market_records(event_time);
                CREATE TABLE content_drafts (
                    draft_id TEXT PRIMARY KEY, event_id TEXT, generated_at TEXT
                );
                CREATE TABLE content_publish_records (
                    draft_id TEXT, publish_id TEXT, status TEXT, created_at TEXT
                );
                CREATE TABLE content_events (
                    event_id TEXT PRIMARY KEY, detected_at TEXT
                );
                CREATE TABLE content_draft_facts (draft_id TEXT, payload TEXT);
                CREATE TABLE content_event_evidence (event_id TEXT, payload TEXT);
                """
            )
            old = (now - timedelta(days=2)).isoformat(sep=" ")
            recent = (now - timedelta(minutes=10)).isoformat(sep=" ")
            connection.executemany(
                "INSERT INTO market_records VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (1, "trade", "spot", "BTCUSDT", old, 1, "{}"),
                    (2, "candle", "spot", "BTCUSDT", recent, 1, "{}"),
                ],
            )
            connection.executemany(
                "INSERT INTO content_events VALUES (?, ?)",
                [("published-event", old), ("recent-event", recent), ("expired-event", old)],
            )
            connection.executemany(
                "INSERT INTO content_drafts VALUES (?, ?, ?)",
                [
                    ("published-draft", "published-event", old),
                    ("recent-draft", "recent-event", recent),
                    ("expired-draft", "expired-event", old),
                ],
            )
            connection.execute(
                "INSERT INTO content_publish_records VALUES (?, ?, ?, ?)",
                ("published-draft", "published-record", "published", old),
            )
            connection.executemany(
                "INSERT INTO content_draft_facts VALUES (?, ?)",
                [("published-draft", "keep"), ("expired-draft", "remove")],
            )
            connection.executemany(
                "INSERT INTO content_event_evidence VALUES (?, ?)",
                [("published-event", "keep"), ("expired-event", "remove")],
            )
            connection.commit()

        result = subprocess.run(
            [
                sys.executable,
                str(CLEANUP),
                "--database",
                str(database),
                "--compact-to",
                str(compact),
            ],
            cwd=ROOT,
            capture_output=True,
            check=False,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr

        with closing(sqlite3.connect(compact)) as connection:
            assert connection.execute(
                "SELECT id FROM market_records ORDER BY id"
            ).fetchall() == [(2,)]
            assert {
                row[0] for row in connection.execute("SELECT draft_id FROM content_drafts")
            } == {"published-draft", "recent-draft"}
            assert {
                row[0] for row in connection.execute("SELECT event_id FROM content_events")
            } == {"published-event", "recent-event"}
            assert connection.execute("SELECT draft_id FROM content_draft_facts").fetchall() == [
                ("published-draft",)
            ]
            assert connection.execute("SELECT event_id FROM content_event_evidence").fetchall() == [
                ("published-event",)
            ]
            unique_publish_indexes = set()
            for _, index_name, unique, *_ in connection.execute(
                "PRAGMA index_list('content_publish_records')"
            ):
                if unique:
                    columns = tuple(
                        row[2]
                        for row in connection.execute(
                            f'PRAGMA index_info("{index_name}")'
                        )
                    )
                    unique_publish_indexes.add(columns)
            assert {("draft_id",), ("publish_id",)} <= unique_publish_indexes
            assert connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"


def test_offline_cleanup_removes_raw_tables_and_interrupted_staging_tables():
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".cleanup_test_") as folder:
        folder_path = Path(folder)
        database = folder_path / "market_intelligence.db"
        compact = folder_path / "compact.db"
        with closing(sqlite3.connect(database)) as connection:
            connection.executescript(
                """
                CREATE TABLE market_records (id INTEGER PRIMARY KEY, payload TEXT);
                CREATE TABLE market_records__clean (id INTEGER PRIMARY KEY, payload TEXT);
                CREATE TABLE content_drafts (
                    draft_id TEXT PRIMARY KEY, event_id TEXT, generated_at TEXT
                );
                CREATE TABLE content_publish_records (
                    draft_id TEXT, publish_id TEXT, status TEXT, created_at TEXT
                );
                CREATE TABLE content_events (
                    event_id TEXT PRIMARY KEY, detected_at TEXT
                );
                """
            )
            connection.execute(
                "INSERT INTO market_records__clean VALUES (1, 'partial stage')"
            )
            connection.commit()

        result = subprocess.run(
            [
                sys.executable,
                str(CLEANUP),
                "--database",
                str(database),
                "--drop-raw-telemetry",
                "--compact-to",
                str(compact),
            ],
            cwd=ROOT,
            capture_output=True,
            check=False,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr

        with closing(sqlite3.connect(compact)) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            assert "market_records" in tables
            assert "market_records__clean" not in tables
            assert "content_publish_records" in tables
            assert connection.execute("SELECT count(*) FROM market_records").fetchone() == (0,)
