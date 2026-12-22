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
BACKEND_PORT = int(os.getenv("PHASE31_BACKEND_PORT", "8905"))
DASHBOARD_PORT = int(os.getenv("PHASE31_DASHBOARD_PORT", "8906"))
DURATION_SECONDS = int(os.getenv("PHASE31_GATE_DURATION_SECONDS", "300"))
RESULT = ROOT / "logs" / "phase31_version_gate.json"


def get_json(path: str, timeout: float = 15) -> dict[str, Any]:
    with urlopen(f"http://127.0.0.1:{BACKEND_PORT}{path}", timeout=timeout) as response:
        return json.load(response)


def summarize(symbol: str, scope: str) -> dict[str, Any]:
    report = get_json(
        f"/intelligence/report/{symbol}?market_type={scope}&include_raw=true"
    )
    evidence = get_json(
        f"/intelligence/report/{symbol}/evidence?market_type={scope}&include_raw=true"
    )
    scores = get_json(f"/intelligence/report/{symbol}/scores?market_type={scope}")
    market = get_json(f"/market/{symbol}")
    selected = [
        item
        for item in evidence["items"]
        if (
            item["metric_name"] == "basis_pct"
            or item["metric_name"] in {"delta", "cvd"}
            and item["market_type"] in {"spot", "futures"}
        )
    ]
    return {
        "symbol": symbol,
        "scope": scope,
        "calculation_version": report["calculation_version"],
        "generated_at": report["generated_at"],
        "snapshot_fingerprint": report["snapshot_fingerprint"],
        "report_source": report["report_source"],
        "readiness": report["overall_readiness"],
        "completeness": report["data_completeness"],
        "completeness_breakdown": report.get("completeness_breakdown", {}),
        "completeness_explanation_ar": report.get("completeness_explanation_ar", []),
        "quality": report["data_quality"],
        "invariant_violations": report["invariant_violations"],
        "execution": report["sections"]["execution"],
        "selected_evidence": selected,
        "scores": scores["scores"],
        "runtime_timing": {
            market_type: {
                key: state.get(key)
                for key in (
                    "last_trade_time",
                    "trade_flow_snapshot_at",
                    "trade_flow_window_start",
                    "trade_flow_window_end",
                    "trade_flow_first_trade_time",
                    "trade_flow_last_trade_time",
                )
            }
            for market_type, state in market.get("markets", {}).items()
            if market_type in {"spot", "futures"}
        },
    }


def stop_tree(process: subprocess.Popen[Any] | None) -> None:
    if process is None or process.poll() is not None:
        return
    subprocess.run(
        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
        capture_output=True,
        check=False,
        timeout=15,
    )


def main() -> int:
    suffix = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///./data/phase31_version_{suffix}.db"
    env["BMI_API_URL"] = f"http://127.0.0.1:{BACKEND_PORT}"
    env["MARKET_MODE"] = "watchlist"
    env["MAX_SYMBOLS"] = "4"
    env["WATCHLIST"] = '["BTCUSDT","ETHUSDT","SOLUSDT","ALLOUSDT"]'
    env["PINNED_WATCHLIST"] = '["BTCUSDT","ETHUSDT","SOLUSDT","ALLOUSDT"]'
    env["DEEP_MONITOR_MAX_SPOT"] = "4"
    env["DEEP_MONITOR_MAX_FUTURES"] = "4"
    env["ADVANCED_MONITOR_MAX_SPOT"] = "0"
    env["ADVANCED_MONITOR_MAX_FUTURES"] = "0"
    backend: subprocess.Popen[Any] | None = None
    dashboard: subprocess.Popen[Any] | None = None
    try:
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
            stdout=(ROOT / "logs" / "phase31_version_backend.out.log").open("w"),
            stderr=(ROOT / "logs" / "phase31_version_backend.err.log").open("w"),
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
                "--server.port",
                str(DASHBOARD_PORT),
            ],
            cwd=ROOT,
            env=env,
            stdout=(ROOT / "logs" / "phase31_version_dashboard.out.log").open("w"),
            stderr=(ROOT / "logs" / "phase31_version_dashboard.err.log").open("w"),
        )
        deadline = time.monotonic() + 120
        health: dict[str, Any] = {}
        while time.monotonic() < deadline:
            try:
                health = get_json("/health", 5)
                btc = get_json("/market/BTCUSDT", 5)
                btc_markets = btc.get("markets", {})
                if health.get("messages", 0) > 0 and all(
                    btc_markets.get(market, {}).get("trade_flow_window_end")
                    for market in ("spot", "futures")
                ):
                    break
            except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
                health = {}
            time.sleep(2)
        if not health.get("messages"):
            raise RuntimeError(f"backend_not_live: {health}")
        symbols = ["ALLOUSDT", "BTCUSDT", "ETHUSDT"]
        scopes = ["spot", "futures", "combined"]
        started = time.monotonic()
        checkpoints: list[dict[str, Any]] = []
        checkpoints.append(
            {
                "minute": 0,
                "reports": {
                    f"{symbol}:{scope}": summarize(symbol, scope)
                    for symbol in symbols
                    for scope in scopes
                },
            }
        )
        minute_count = max(1, (DURATION_SECONDS + 59) // 60)
        for minute in range(1, minute_count + 1):
            target = started + min(DURATION_SECONDS, minute * 60)
            while time.monotonic() < target:
                time.sleep(min(2, target - time.monotonic()))
            print(
                f"phase31 version gate minute {minute}/{minute_count}",
                flush=True,
            )
            checkpoints.append(
                {
                    "minute": minute,
                    "reports": {
                        f"{symbol}:{scope}": summarize(symbol, scope)
                        for symbol in symbols
                        for scope in scopes
                    },
                }
            )
        with urlopen(f"http://127.0.0.1:{DASHBOARD_PORT}", timeout=10) as response:
            dashboard_http = response.status
        result = {
            "duration_seconds": round(time.monotonic() - started, 2),
            "symbols": symbols,
            "scopes": scopes,
            "health": get_json("/health"),
            "dashboard_http": dashboard_http,
            "checkpoints": checkpoints,
        }
        RESULT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(RESULT, flush=True)
        return 0
    finally:
        stop_tree(dashboard)
        stop_tree(backend)


if __name__ == "__main__":
    raise SystemExit(main())
