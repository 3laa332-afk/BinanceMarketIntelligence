from __future__ import annotations

import argparse
import re
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

DRAFT_CHILDREN = (
    "content_draft_facts", "content_draft_quality_breakdown",
    "content_draft_violations", "draft_editor_audit",
)
EVENT_CHILDREN = (
    "content_event_evidence", "content_event_score_breakdown",
    "content_event_conflicts",
)
# These are high-frequency raw measurements. They are useful only while the
# process is live; published content and current runtime rankings do not read
# their historical rows. Keeping them indefinitely makes SQLite slow enough to
# starve the writer and publisher.
RAW_TELEMETRY_TABLES = (
    "market_records", "liquidity_records", "phase23_records",
    "spot_futures_pairs", "basis_snapshots", "lead_lag_snapshots",
    "cross_market_states",
)
DRAFT_CHILD_TABLES = (
    "content_draft_facts", "content_draft_quality_breakdown",
    "content_draft_violations", "draft_editor_audit",
)
EVENT_CHILD_TABLES = (
    "content_event_evidence", "content_event_score_breakdown",
    "content_event_conflicts",
)


def _build_compact_copy(
    database: Path,
    compact_to: Path,
    raw_cutoff: str,
    event_cutoff: str,
    draft_cutoff: str,
    report_cutoff: str,
    drop_raw_telemetry: bool,
) -> None:
    from sqlalchemy import create_engine

    from app.storage.database import Base

    compact = sqlite3.connect(compact_to, timeout=60)
    try:
        compact.execute("PRAGMA busy_timeout=60000")
        compact.execute("PRAGMA journal_mode=DELETE")
        compact.execute("PRAGMA synchronous=NORMAL")
        compact.execute("ATTACH DATABASE ? AS source", (str(database),))
        raw_tables = set(RAW_TELEMETRY_TABLES)
        source_tables = compact.execute(
            "SELECT name, sql FROM source.sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        target_table_names = set()
        for name, create_sql in source_tables:
            if name in raw_tables or name.endswith("__clean") or not create_sql:
                continue
            compact.execute(create_sql)
            target_table_names.add(name)
        source_indexes = compact.execute(
            "SELECT tbl_name, sql FROM source.sqlite_master "
            "WHERE type='index' AND sql IS NOT NULL ORDER BY name"
        ).fetchall()
        for table_name, index_sql in source_indexes:
            if table_name in target_table_names:
                compact.execute(index_sql)
        compact.commit()
        compact.execute("DETACH DATABASE source")
        compact.close()

        engine = create_engine(f"sqlite:///{compact_to.as_posix()}")
        try:
            Base.metadata.create_all(engine)
            with engine.begin() as connection:
                for table in Base.metadata.sorted_tables:
                    columns = {
                        row[1]
                        for row in connection.exec_driver_sql(
                            f'PRAGMA table_info("{table.name}")'
                        )
                    }
                    for index in sorted(table.indexes, key=lambda item: item.name or ""):
                        index_columns = {column.name for column in index.columns}
                        if index_columns <= columns:
                            index.create(connection, checkfirst=True)
                        else:
                            missing = ", ".join(sorted(index_columns - columns))
                            print(
                                f"index skipped: {index.name} missing columns: {missing}",
                                flush=True,
                            )
        finally:
            engine.dispose()

        compact = sqlite3.connect(compact_to, timeout=60)
        compact.execute("PRAGMA busy_timeout=60000")
        compact.execute("PRAGMA synchronous=NORMAL")
        compact.execute("ATTACH DATABASE ? AS source", (str(database),))
        tables = {
            row[0]
            for row in compact.execute(
                "SELECT name FROM source.sqlite_master WHERE type='table'"
            )
        }
        target_tables = {
            row[0]
            for row in compact.execute(
                "SELECT name FROM main.sqlite_master WHERE type='table'"
            )
        }
        compact.execute(
            "CREATE TEMP TABLE keep_drafts (draft_id TEXT PRIMARY KEY) WITHOUT ROWID"
        )
        if "content_drafts" in tables:
            compact.execute(
                "INSERT OR IGNORE INTO keep_drafts "
                "SELECT draft_id FROM source.content_drafts WHERE generated_at >= ?",
                (draft_cutoff,),
            )
            if "content_publish_records" in tables:
                compact.execute(
                    "INSERT OR IGNORE INTO keep_drafts "
                    "SELECT draft_id FROM source.content_publish_records "
                    "WHERE status='published'"
                )
        compact.execute(
            "CREATE TEMP TABLE keep_events (event_id TEXT PRIMARY KEY) WITHOUT ROWID"
        )
        if "content_events" in tables:
            compact.execute(
                "INSERT OR IGNORE INTO keep_events "
                "SELECT event_id FROM source.content_events WHERE detected_at >= ?",
                (event_cutoff,),
            )
            compact.execute(
                "INSERT OR IGNORE INTO keep_events "
                "SELECT event_id FROM source.content_drafts "
                "WHERE event_id IS NOT NULL AND draft_id IN "
                "(SELECT draft_id FROM keep_drafts)"
            )
        compact.execute(
            "CREATE TEMP TABLE keep_publishes (publish_id TEXT PRIMARY KEY) WITHOUT ROWID"
        )
        if "content_publish_records" in tables:
            compact.execute(
                "INSERT OR IGNORE INTO keep_publishes "
                "SELECT publish_id FROM source.content_publish_records "
                "WHERE status='published' OR status IN "
                "('pending_publish','publishing','retry_scheduled') OR created_at >= ?",
                (report_cutoff,),
            )
        compact.execute(
            "CREATE TEMP TABLE keep_reviews (review_id TEXT PRIMARY KEY) WITHOUT ROWID"
        )
        if "content_reviews" in tables:
            compact.execute(
                "INSERT OR IGNORE INTO keep_reviews "
                "SELECT review_id FROM source.content_reviews "
                "WHERE draft_id IN (SELECT draft_id FROM keep_drafts)"
            )
        compact.execute(
            "CREATE TEMP TABLE keep_reports (report_id TEXT PRIMARY KEY) WITHOUT ROWID"
        )
        if "intelligence_reports" in tables:
            compact.execute(
                "INSERT OR IGNORE INTO keep_reports "
                "SELECT report_id FROM source.intelligence_reports WHERE generated_at >= ?",
                (report_cutoff,),
            )

        filters = {
            "content_drafts": "draft_id IN (SELECT draft_id FROM keep_drafts)",
            "content_events": "event_id IN (SELECT event_id FROM keep_events)",
            "content_publish_records": (
                "status='published' OR status IN "
                "('pending_publish','publishing','retry_scheduled') OR created_at >= "
                f"'{report_cutoff}'"
            ),
            "content_publish_analytics": (
                "publish_id IN (SELECT publish_id FROM keep_publishes)"
            ),
            "content_publish_attempts": (
                "publish_id IN (SELECT publish_id FROM keep_publishes)"
            ),
            "content_reviews": "review_id IN (SELECT review_id FROM keep_reviews)",
            "content_review_actions": "review_id IN (SELECT review_id FROM keep_reviews)",
            "content_review_notifications": (
                "review_id IN (SELECT review_id FROM keep_reviews)"
            ),
            "draft_editor_audit": "draft_id IN (SELECT draft_id FROM keep_drafts)",
            "content_event_evidence": "event_id IN (SELECT event_id FROM keep_events)",
            "content_event_score_breakdown": "event_id IN (SELECT event_id FROM keep_events)",
            "content_event_conflicts": "event_id IN (SELECT event_id FROM keep_events)",
            "content_draft_facts": "draft_id IN (SELECT draft_id FROM keep_drafts)",
            "content_draft_quality_breakdown": (
                "draft_id IN (SELECT draft_id FROM keep_drafts)"
            ),
            "content_draft_violations": "draft_id IN (SELECT draft_id FROM keep_drafts)",
            "content_phrase_history": f"used_at >= '{draft_cutoff}'",
            "content_review_failures": f"created_at >= '{report_cutoff}'",
            "operations_audit": f"created_at >= '{report_cutoff}'",
            "alerts": f"created_at >= '{report_cutoff}'",
            "intelligence_reports": (
                "report_id IN (SELECT report_id FROM keep_reports)"
            ),
            "intelligence_evidence": (
                "report_id IN (SELECT report_id FROM keep_reports)"
            ),
            "intelligence_score_breakdowns": (
                "report_id IN (SELECT report_id FROM keep_reports)"
            ),
        }
        for table in sorted(tables):
            if table.endswith("__clean") or table not in target_tables:
                continue
            if table in raw_tables:
                if drop_raw_telemetry:
                    continue
                where = f" WHERE event_time >= '{raw_cutoff}'"
            elif table in {"content_review_state", "runtime_settings"}:
                where = ""
            elif table in filters:
                where = " WHERE " + filters[table]
            else:
                where = ""
            before = compact.total_changes
            compact.execute(
                f'INSERT INTO main."{table}" SELECT * FROM source."{table}"{where}'
            )
            copied = compact.total_changes - before
            print(f"{table}: kept={copied}", flush=True)
        compact.commit()
        compact.execute("PRAGMA foreign_keys=ON")
        if compact.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise SystemExit("compacted database foreign-key check failed")
        integrity = compact.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise SystemExit(f"compacted database integrity check failed: {integrity}")
    except BaseException:
        try:
            compact.close()
        except sqlite3.Error:
            pass
        for path in (compact_to, Path(f"{compact_to}-wal"), Path(f"{compact_to}-shm")):
            if path.exists():
                path.unlink()
        raise
    finally:
        try:
            compact.close()
        except sqlite3.Error:
            pass


def _rebuild_table(
    connection: sqlite3.Connection, table: str, where_sql: str, report_removed: bool = False
) -> None:
    """Rebuild retained rows without millions of indexed DELETE operations."""
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    replacement = f"{table}__clean"
    if not row or not row[0]:
        connection.execute(f'DROP TABLE IF EXISTS "{replacement}"')
        connection.commit()
        return
    indexes = [r[0] for r in connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' "
        "AND tbl_name=? AND sql IS NOT NULL", (table,)
    )]
    before = (
        connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        if report_removed
        else None
    )
    # A forcibly interrupted maintenance run may leave its staging table.
    # It contains no authoritative state and is safe to recreate.
    connection.execute(f'DROP TABLE IF EXISTS "{replacement}"')
    create_sql = re.sub(
        rf"(?i)^(CREATE\s+TABLE\s+)(?:\"{re.escape(table)}\"|{re.escape(table)})",
        rf'\1"{replacement}"', row[0], count=1,
    )
    connection.execute(create_sql)
    changes_before = connection.total_changes
    connection.execute(
        f'INSERT INTO "{replacement}" SELECT * FROM "{table}" WHERE {where_sql}'
    )
    after = connection.total_changes - changes_before
    connection.execute(f'DROP TABLE "{table}"')
    connection.execute(f'ALTER TABLE "{replacement}" RENAME TO "{table}"')
    for sql in indexes:
        connection.execute(sql)
    connection.commit()
    if report_removed:
        print(f"{table}: kept={after} removed={before - after}", flush=True)
    else:
        print(f"{table}: kept={after}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline retention cleanup and SQLite compaction")
    parser.add_argument("--database", default="data/market_intelligence.db")
    parser.add_argument("--event-hours", type=int, default=6)
    parser.add_argument("--draft-hours", type=int, default=24)
    parser.add_argument("--raw-hours", type=int, default=1)
    parser.add_argument("--compact-to")
    parser.add_argument("--skip-vacuum", action="store_true")
    parser.add_argument("--full-check", action="store_true")
    parser.add_argument(
        "--drop-raw-telemetry", action="store_true",
        help="drop disposable high-frequency telemetry before compacting",
    )
    args = parser.parse_args()
    database = Path(args.database).resolve()
    workspace = Path.cwd().resolve()
    if workspace not in database.parents or database.name != "market_intelligence.db":
        raise SystemExit(f"refusing unexpected database path: {database}")
    if args.raw_hours < 1 or args.event_hours < 1 or args.draft_hours < 1:
        raise SystemExit("retention periods must be at least one hour")
    compact_to = Path(args.compact_to).resolve() if args.compact_to else None
    if compact_to is not None:
        if workspace not in compact_to.parents or compact_to == database:
            raise SystemExit(f"refusing unexpected compact database path: {compact_to}")
        if compact_to.exists():
            raise SystemExit(f"compact database already exists: {compact_to}")
        if args.skip_vacuum:
            raise SystemExit("--compact-to cannot be combined with --skip-vacuum")

    now = datetime.now(UTC).replace(tzinfo=None)
    raw_cutoff = (now - timedelta(hours=args.raw_hours)).isoformat(sep=" ")
    event_cutoff = (now - timedelta(hours=args.event_hours)).isoformat(sep=" ")
    draft_cutoff = (now - timedelta(hours=args.draft_hours)).isoformat(sep=" ")
    report_cutoff = (now - timedelta(days=30)).isoformat(sep=" ")
    started = time.monotonic()
    if compact_to is not None:
        _build_compact_copy(
            database,
            compact_to,
            raw_cutoff,
            event_cutoff,
            draft_cutoff,
            report_cutoff,
            args.drop_raw_telemetry,
        )
        print(f"compact database bytes={compact_to.stat().st_size}", flush=True)
        print(f"complete seconds={time.monotonic() - started:.1f}", flush=True)
        return
    connection = sqlite3.connect(database, timeout=60)
    connection.execute("PRAGMA busy_timeout=60000")
    connection.execute("PRAGMA journal_mode=DELETE")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA temp_store=FILE")
    connection.execute("PRAGMA cache_size=-262144")

    if args.drop_raw_telemetry:
        for table in RAW_TELEMETRY_TABLES:
            for name in (table, f"{table}__clean"):
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
                ).fetchone()
                if exists:
                    connection.execute(f'DROP TABLE "{name}"')
                    print(f"{name}: dropped raw telemetry", flush=True)
        connection.commit()
    else:
        print(f"raw telemetry cutoff: {raw_cutoff}", flush=True)
        for table in RAW_TELEMETRY_TABLES:
            _rebuild_table(connection, table, "event_time >= " + repr(raw_cutoff))

    # Preserve recent working state and every draft that was actually published.
    connection.execute("CREATE TEMP TABLE keep_drafts (draft_id TEXT PRIMARY KEY) WITHOUT ROWID")
    connection.execute(
        "INSERT OR IGNORE INTO keep_drafts SELECT draft_id FROM content_drafts "
        "WHERE generated_at >= ?", (draft_cutoff,),
    )
    connection.execute(
        "INSERT OR IGNORE INTO keep_drafts SELECT draft_id FROM content_publish_records "
        "WHERE draft_id IS NOT NULL"
    )
    connection.execute("CREATE TEMP TABLE keep_events (event_id TEXT PRIMARY KEY) WITHOUT ROWID")
    connection.execute(
        "INSERT OR IGNORE INTO keep_events SELECT event_id FROM content_events "
        "WHERE detected_at >= ?", (event_cutoff,),
    )
    connection.execute(
        "INSERT OR IGNORE INTO keep_events SELECT d.event_id FROM content_drafts d "
        "JOIN keep_drafts k ON k.draft_id=d.draft_id WHERE d.event_id IS NOT NULL"
    )
    connection.commit()
    print(
        f"retention set: drafts={connection.execute('SELECT count(*) FROM keep_drafts').fetchone()[0]} "
        f"events={connection.execute('SELECT count(*) FROM keep_events').fetchone()[0]}",
        flush=True,
    )

    for table in DRAFT_CHILDREN:
        _rebuild_table(
            connection, table, "draft_id IN (SELECT draft_id FROM keep_drafts)",
            report_removed=True,
        )
    _rebuild_table(
        connection, "content_drafts", "draft_id IN (SELECT draft_id FROM keep_drafts)",
        report_removed=True,
    )
    for table in EVENT_CHILDREN:
        _rebuild_table(
            connection, table, "event_id IN (SELECT event_id FROM keep_events)",
            report_removed=True,
        )
    _rebuild_table(
        connection, "content_events", "event_id IN (SELECT event_id FROM keep_events)",
        report_removed=True,
    )

    # A complete quick_check on a multi-gigabyte telemetry database can take
    # longer than the cleanup itself. It remains available for maintenance
    # windows, while normal cleanup performs the constant-time FK check.
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise SystemExit("database foreign-key check failed")
    if args.full_check:
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise SystemExit(f"database integrity check failed: {integrity}")
    if compact_to is not None:
        print(f"vacuum: writing compact database to {compact_to}", flush=True)
        connection.execute("VACUUM INTO ?", (str(compact_to),))
    elif not args.skip_vacuum:
        print("vacuum: compacting database file", flush=True)
        connection.execute("VACUUM")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.close()
    if compact_to is not None:
        check = sqlite3.connect(f"file:{compact_to.as_posix()}?mode=ro", uri=True, timeout=60)
        try:
            if check.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise SystemExit("compacted database foreign-key check failed")
            integrity = check.execute("PRAGMA quick_check").fetchone()[0]
            if integrity != "ok":
                raise SystemExit(f"compacted database integrity check failed: {integrity}")
        finally:
            check.close()
        print(f"compact database bytes={compact_to.stat().st_size}", flush=True)
    print(f"complete seconds={time.monotonic() - started:.1f}", flush=True)


if __name__ == "__main__":
    main()
