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
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
BACKEND_PORT = 8903
DASHBOARD_PORT = 8904
CHECKPOINTS = (60, 175, 185, 300, 355, 365, 420, 600)


def request_json(path: str, *, method: str = "GET", timeout: float = 8) -> dict[str, Any]:
    try:
        request = Request(
            f"http://127.0.0.1:{BACKEND_PORT}{path}",
            method=method,
            data=b"" if method == "POST" else None,
        )
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        return {"_error": f"{type(exc).__name__}: {exc}"}


def stop_tree(process: subprocess.Popen[Any]) -> None:
    if process.poll() is None:
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            check=False,
            timeout=15,
        )


def stop_port_owners() -> None:
    output = subprocess.run(
        ["netstat", "-ano"], capture_output=True, text=True, check=False, timeout=10
    ).stdout
    for line in output.splitlines():
        if "LISTENING" not in line or not any(
            f":{port}" in line for port in (BACKEND_PORT, DASHBOARD_PORT)
        ):
            continue
        pid = line.split()[-1]
        subprocess.run(
            ["taskkill", "/PID", pid, "/T", "/F"],
            capture_output=True,
            check=False,
            timeout=15,
        )


def five_symbols() -> list[str]:
    overview = request_json(
        "/market/overview?limit=500&sort_by=monitoring_score&sort_order=desc"
    )
    available = list(
        dict.fromkeys(
            str(row.get("symbol", "")).upper() for row in overview.get("items", [])
        )
    )
    result = ["BTCUSDT", "ETHUSDT"]
    for symbol in available:
        if symbol and symbol not in result:
            result.append(symbol)
        if len(result) == 5:
            break
    return result


def refresh_reports(symbols: list[str]) -> list[dict[str, Any]]:
    result = []
    for symbol in symbols:
        report = request_json(
            f"/intelligence/report/{symbol}?market_type=combined&include_raw=true"
        )
        result.append(
            {
                "symbol": symbol,
                "readiness": report.get("overall_readiness"),
                "fingerprint": report.get("snapshot_fingerprint"),
                "missing": len(report.get("missing_evidence", [])),
                "error": report.get("_error") or report.get("detail"),
            }
        )
    return result


def snapshot(label: str, reports: list[dict[str, Any]]) -> dict[str, Any]:
    health = request_json("/health")
    books = request_json("/diagnostics/orderbooks")
    queues = request_json("/diagnostics/queues")
    streams = request_json("/diagnostics/streams")
    return {
        "label": label,
        "measured_at": datetime.now(UTC).isoformat(),
        "health": health,
        "books": books,
        "queues": queues,
        "streams": streams,
        "reports": reports,
        "backend_http": 200 if "_error" not in health else None,
        "dashboard_http": subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import urllib.request;"
                    f"print(urllib.request.urlopen('http://127.0.0.1:{DASHBOARD_PORT}"
                    "/_stcore/health',timeout=3).status)"
                ),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        ).stdout.strip(),
    }


def main() -> int:
    LOGS.mkdir(exist_ok=True)
    output = LOGS / "phase31-reconnect-measurements.jsonl"
    summary = LOGS / "phase31-reconnect-summary.json"
    output.unlink(missing_ok=True)
    env = os.environ.copy()
    env["DATABASE_URL"] = "sqlite+aiosqlite:///./data/phase31_reconnect_gate.db"
    backend_log = (LOGS / "phase31-reconnect-backend.log").open("w", encoding="utf-8")
    backend_error = (LOGS / "phase31-reconnect-backend-error.log").open(
        "w", encoding="utf-8"
    )
    dashboard_log = (LOGS / "phase31-reconnect-dashboard.log").open("w", encoding="utf-8")
    dashboard_error = (LOGS / "phase31-reconnect-dashboard-error.log").open(
        "w", encoding="utf-8"
    )
    backend = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "scripts.phase31_reconnect_app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(BACKEND_PORT),
        ],
        cwd=ROOT,
        env=env,
        stdout=backend_log,
        stderr=backend_error,
    )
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
        env=env | {"BMI_API_URL": f"http://127.0.0.1:{BACKEND_PORT}"},
        stdout=dashboard_log,
        stderr=dashboard_error,
    )
    (LOGS / "phase31-reconnect-pids.json").write_text(
        json.dumps(
            {
                "supervisor_pid": os.getpid(),
                "backend_pid": backend.pid,
                "dashboard_pid": dashboard.pid,
                "started_at": datetime.now(UTC).isoformat(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    started = time.monotonic()
    symbols: list[str] = []
    reports: list[dict[str, Any]] = []
    next_report = 120.0
    checkpoint_index = 0
    actions: list[dict[str, Any]] = []
    futures_closed = False
    spot_closed = False
    try:
        while checkpoint_index < len(CHECKPOINTS):
            elapsed = time.monotonic() - started
            if elapsed > 615:
                raise TimeoutError("Reconnect gate exceeded its hard deadline")
            if backend.poll() is not None or dashboard.poll() is not None:
                raise RuntimeError("An isolated service exited early")
            if not symbols and elapsed >= 60:
                symbols = five_symbols()
            if elapsed >= next_report:
                reports = refresh_reports(symbols)
                next_report += 5
            if elapsed >= 180 and not futures_closed:
                actions.append(
                    {
                        "at": datetime.now(UTC).isoformat(),
                        **request_json(
                            "/_test/reconnect/futures_public_depth_0", method="POST"
                        ),
                    }
                )
                futures_closed = True
            if elapsed >= 360 and not spot_closed:
                actions.append(
                    {
                        "at": datetime.now(UTC).isoformat(),
                        **request_json("/_test/reconnect/spot_depth_0", method="POST"),
                    }
                )
                spot_closed = True
            if elapsed >= CHECKPOINTS[checkpoint_index]:
                item = snapshot(f"second_{CHECKPOINTS[checkpoint_index]}", reports)
                with output.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
                print(
                    f"reconnect-gate checkpoint {CHECKPOINTS[checkpoint_index]}s",
                    flush=True,
                )
                checkpoint_index += 1
            time.sleep(0.5)
        summary.write_text(
            json.dumps(
                {
                    "duration_seconds": time.monotonic() - started,
                    "actions": actions,
                    "symbols": symbols,
                    "checkpoints": checkpoint_index,
                    "completed_at": datetime.now(UTC).isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return 0
    except (OSError, RuntimeError, TimeoutError) as exc:
        summary.write_text(
            json.dumps({"error": f"{type(exc).__name__}: {exc}", "actions": actions}),
            encoding="utf-8",
        )
        return 1
    finally:
        stop_tree(dashboard)
        stop_tree(backend)
        stop_port_owners()
        for stream in (backend_log, backend_error, dashboard_log, dashboard_error):
            stream.close()


if __name__ == "__main__":
    raise SystemExit(main())
