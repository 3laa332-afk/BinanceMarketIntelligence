from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
MODE = os.getenv("PHASE31_GATE_MODE", "B").upper()
BACKEND_PORT = int(os.getenv("PHASE31_BACKEND_PORT", "8893"))
DASHBOARD_PORT = int(os.getenv("PHASE31_DASHBOARD_PORT", "8894"))
DURATION_SECONDS = 600
CHECKPOINTS = (60, 180, 300, 600)


def get_json(path: str, timeout: float = 8) -> dict[str, Any]:
    try:
        with urlopen(f"http://127.0.0.1:{BACKEND_PORT}{path}", timeout=timeout) as response:
            return json.load(response)
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        return {"_error": f"{type(exc).__name__}: {exc}"}


def http_status(url: str) -> int | None:
    try:
        with urlopen(url, timeout=5) as response:
            return response.status
    except (HTTPError, URLError, TimeoutError):
        return None


def stop_tree(process: subprocess.Popen[Any]) -> None:
    if process.poll() is not None:
        return
    subprocess.run(
        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
        capture_output=True,
        check=False,
        timeout=15,
    )


def select_symbols(overview: dict[str, Any]) -> list[str]:
    rows = overview.get("items", [])
    symbols = list(dict.fromkeys(str(row.get("symbol", "")).upper() for row in rows))
    symbols = [symbol for symbol in symbols if symbol]
    result = ["BTCUSDT", "ETHUSDT"]
    if symbols:
        result.append(symbols[0])
    if len(symbols) > 5:
        result.append(symbols[-1])
    partial = next(
        (
            str(row["symbol"]).upper()
            for row in rows
            if row.get("trade_rate") is None or row.get("delta") is None
        ),
        symbols[-1] if symbols else "BNBUSDT",
    )
    result.append(partial)
    result = list(dict.fromkeys(result))
    for symbol in symbols:
        if symbol not in result:
            result.append(symbol)
        if len(result) == 5:
            break
    return result[:5]


def report_summary(symbol: str) -> dict[str, Any]:
    report = get_json(
        f"/intelligence/report/{symbol}?market_type=combined&include_raw=true"
    )
    if "_error" in report or "detail" in report:
        return {"symbol": symbol, "error": report.get("_error") or report.get("detail")}
    buckets = {
        key: len(report.get(key, []))
        for key in (
            "supporting_evidence",
            "contradicting_evidence",
            "neutral_evidence",
            "missing_evidence",
        )
    }
    return {
        "symbol": symbol,
        "report_id": report.get("report_id"),
        "snapshot_fingerprint": report.get("snapshot_fingerprint"),
        "readiness": report.get("overall_readiness"),
        "completeness": report.get("data_completeness"),
        "quality": report.get("data_quality"),
        "market_status": report.get("market_status"),
        "buckets": buckets,
        "scores": report.get("scores"),
        "source_timestamps": report.get("source_timestamps"),
        "forbidden_keys": [
            key
            for key in ("opportunity_score", "probability", "recommendation", "signal")
            if key in report
        ],
    }


def main() -> int:
    LOGS.mkdir(exist_ok=True)
    suffix = MODE.lower()
    result_path = LOGS / f"phase31-depth-{suffix}-measurements.jsonl"
    summary_path = LOGS / f"phase31-depth-{suffix}-summary.json"
    pid_path = LOGS / f"phase31-depth-{suffix}-pids.json"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///./data/phase31_depth_{suffix}.db"
    env["API_PORT"] = str(BACKEND_PORT)
    backend_out = (LOGS / "phase31-gate-backend.log").open("w", encoding="utf-8")
    backend_err = (LOGS / "phase31-gate-backend-error.log").open("w", encoding="utf-8")
    dashboard_out = (LOGS / "phase31-gate-dashboard.log").open("w", encoding="utf-8")
    dashboard_err = (LOGS / "phase31-gate-dashboard-error.log").open(
        "w", encoding="utf-8"
    )
    backend = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(BACKEND_PORT),
        ],
        cwd=ROOT,
        env=env,
        stdout=backend_out,
        stderr=backend_err,
    )
    dashboard_env = env | {"BMI_API_URL": f"http://127.0.0.1:{BACKEND_PORT}"}
    dashboard = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            "dashboard/app.py",
            "--server.headless=true",
            "--server.address=127.0.0.1",
            f"--server.port={DASHBOARD_PORT}",
        ],
        cwd=ROOT,
        env=dashboard_env,
        stdout=dashboard_out,
        stderr=dashboard_err,
    )
    started = time.monotonic()
    pid_path.write_text(
        json.dumps(
            {
                "supervisor_pid": os.getpid(),
                "backend_pid": backend.pid,
                "dashboard_pid": dashboard.pid,
                "started_at": datetime.now(UTC).isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    measurements: list[dict[str, Any]] = []
    symbols: list[str] = []
    next_progress = 60
    checkpoint_index = 0
    next_report_refresh = 15.0
    live_reports: list[dict[str, Any]] = []
    try:
        while checkpoint_index < len(CHECKPOINTS):
            elapsed = time.monotonic() - started
            if elapsed > DURATION_SECONDS + 15:
                raise TimeoutError("Final checkpoint was not written within the hard deadline")
            if backend.poll() is not None:
                raise RuntimeError(f"Backend exited early with {backend.returncode}")
            if dashboard.poll() is not None:
                raise RuntimeError(f"Dashboard exited early with {dashboard.returncode}")
            if elapsed >= next_progress:
                print(f"phase31-live progress: minute {next_progress // 60}/10", flush=True)
                next_progress += 60
            if MODE == "B" and elapsed >= next_report_refresh:
                if not symbols:
                    symbols = select_symbols(
                        get_json(
                            "/market/overview?limit=500&sort_by=monitoring_score&sort_order=desc"
                        )
                    )
                live_reports = [report_summary(symbol) for symbol in symbols]
                next_report_refresh += 5.0
            if checkpoint_index < len(CHECKPOINTS) and elapsed >= CHECKPOINTS[checkpoint_index]:
                health = get_json("/health")
                overview = get_json(
                    "/market/overview?limit=500&sort_by=monitoring_score&sort_order=desc"
                )
                if not symbols:
                    symbols = select_symbols(overview)
                reports = live_reports if MODE == "B" else []
                queues = get_json("/diagnostics/queues")
                books = get_json("/diagnostics/orderbooks")
                diagnostics = get_json("/intelligence/diagnostics")
                measurement = {
                    "minute": CHECKPOINTS[checkpoint_index] // 60,
                    "measured_at": datetime.now(UTC).isoformat(),
                    "health": health,
                    "queues": queues,
                    "books": books,
                    "intelligence": diagnostics,
                    "reports": reports,
                    "backend_http": http_status(f"http://127.0.0.1:{BACKEND_PORT}/health"),
                    "dashboard_http": http_status(
                        f"http://127.0.0.1:{DASHBOARD_PORT}/_stcore/health"
                    ),
                }
                measurements.append(measurement)
                with result_path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(measurement, ensure_ascii=False, default=str) + "\n")
                checkpoint_index += 1
            time.sleep(1)
        summary_path.write_text(
            json.dumps(
                {
                    "duration_seconds": time.monotonic() - started,
                    "symbols": symbols,
                    "measurements": len(measurements),
                    "completed_at": datetime.now(UTC).isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return 0
    except (OSError, RuntimeError, TimeoutError) as exc:
        summary_path.write_text(
            json.dumps(
                {
                    "duration_seconds": time.monotonic() - started,
                    "error": f"{type(exc).__name__}: {exc}",
                    "measurements": len(measurements),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return 1
    finally:
        stop_tree(dashboard)
        stop_tree(backend)
        for stream in (backend_out, backend_err, dashboard_out, dashboard_err):
            stream.close()


if __name__ == "__main__":
    raise SystemExit(main())
