# Data retention and compaction

The running backend prunes expired raw telemetry in bounded batches every five
minutes, retaining one hour of market data and 30 days of intelligence reports.
This keeps the SQLite write lock available to ingestion and publishing. Run
`scripts/cleanup_content_history.py` only while the backend is stopped for
offline compaction or content-history cleanup. By default it keeps one hour of
raw telemetry (including closed candles used by trade-scenario drafts), six
hours of content events, and 24 hours of drafts. Published drafts and their
linked events remain available for publication history and duplicate
protection.

The script rebuilds retained tables and can produce a separately verified,
compact SQLite database without overwriting the live file:

```powershell
.\.venv\Scripts\python.exe .\scripts\cleanup_content_history.py `
  --raw-hours 1 --event-hours 6 --draft-hours 24 `
  --compact-to .\data\market_intelligence.compact.db
```

After the compact database passes its foreign-key and integrity checks, replace
the original during the same offline maintenance window. Keep the original
database as a rollback file until the backend and dashboard pass their health
checks; then remove that backup to reclaim the disk space.
