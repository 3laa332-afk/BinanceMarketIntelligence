from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from app.ai.intelligence_snapshot import (
    build_full_intelligence_snapshot,
    render_snapshot_for_prompt,
)


def _runtime_full():
    now = datetime.now(UTC)
    return SimpleNamespace(
        settings=SimpleNamespace(stale_after_seconds=90),
        latest={
            ("spot", "BTCUSDT"): {
                "price": 64000.0,
                "price_change_pct": 1.2,
                "quote_volume": 1_000_000.0,
                "delta": 500.0,
                "cvd": 1200.0,
                "spread_bps": 0.5,
                "imbalance": -0.2,
                "volume_zscore": 2.5,
                "trade_rate": 12.0,
                "funding_rate": 0.0001,
                "open_interest": 1_000_000.0,
                "open_interest_change_pct": 3.4,
                "open_interest_zscore": 1.8,
                "price_oi_classification": "probable_new_long_positioning",
                "liquidations_1m": 250_000.0,
                "regime": "trend_up",
                "intelligence": {
                    "score": 62.0,
                    "confidence": 71.0,
                    "summary": "ضغط شراء",
                    "risk_level": "medium",
                    "data_fresh": True,
                },
                "last_update": now,
            },
        },
        derivatives=SimpleNamespace(states={"BTCUSDT": {}}),
        spot_futures=SimpleNamespace(
            states={
                "BTCUSDT": {
                    "basis": {
                        "readiness": "ready",
                        "basis_pct": 0.12,
                        "basis_state": "premium",
                        "mark_basis_pct": 0.1,
                        "robust_zscore": 1.2,
                        "movement": "stable",
                    }
                }
            }
        ),
        liquidity=SimpleNamespace(
            last_results={
                ("spot", "BTCUSDT"): {
                    "walls": [
                        {
                            "status": "appeared",
                            "side": "bid",
                            "price": 63000.0,
                            "notional_usdt": 500_000.0,
                            "distance_pct": 0.5,
                            "robust_zscore": 5.0,
                        }
                    ],
                    "vacuum": [
                        {"direction": "above", "width_pct": 0.3, "vacuum_score": 70.0}
                    ],
                }
            }
        ),
        dominance_monitor=SimpleNamespace(
            diagnostics=lambda: {
                "values": {
                    "BTC.D": 57.5,
                    "USDT.D": 8.2,
                    "market_cap_change_24h_pct": 1.5,
                },
                "regime": {"label": "تحسّن شهية المخاطرة", "summary": "توسع", "scalping_filter": "تأكيد"},
                "last_sample_at": now.isoformat(),
            }
        ),
        universe=SimpleNamespace(active=lambda market: ["BTCUSDT", "ETHUSDT"]),
        news_intelligence=SimpleNamespace(
            to_ai_summary=lambda max_items=15: {
                "count": 1,
                "items": [
                    {
                        "title": "Bitcoin ETF inflow",
                        "sentiment": "positive",
                        "event_type": "institutional_flows",
                        "importance": "high",
                        "published_at": now.isoformat(),
                        "mentioned_assets": ["BTC"],
                    }
                ],
            }
        ),
    )


def test_full_snapshot_collects_all_engines():
    runtime = _runtime_full()
    snapshot = build_full_intelligence_snapshot(runtime, "BTCUSDT", "spot")

    assert snapshot["symbol"] == "BTCUSDT"
    assert snapshot["price"] == 64000.0
    assert snapshot["universe"]["btc_dominance_pct"] == 57.5
    assert snapshot["derivatives"]["funding_rate_pct"] == 0.01
    assert snapshot["derivatives"]["price_oi_classification"] == "probable_new_long_positioning"
    assert snapshot["basis"]["basis_pct"] == 0.12
    assert snapshot["orderbook_flow"]["delta"] == 500.0
    assert snapshot["orderbook_flow"]["walls"][0]["side"] == "bid"
    assert snapshot["orderbook_flow"]["liquidity_gaps"][0]["direction"] == "above"
    assert snapshot["regime_signal"]["regime"] == "trend_up"
    assert snapshot["news"][0]["title"] == "Bitcoin ETF inflow"

    rendered = render_snapshot_for_prompt(snapshot)
    assert "BTC.D 57.5%" in rendered
    assert "Funding 0.01%" in rendered
    assert "Delta 500.0" in rendered
    assert "الفارق فوري/عقود" in rendered


def test_full_snapshot_tolerates_missing_engines():
    # Runtime with almost nothing available: aggregator must not raise.
    runtime = SimpleNamespace(
        settings=SimpleNamespace(stale_after_seconds=90),
        latest={},
    )
    snapshot = build_full_intelligence_snapshot(runtime, "ETHUSDT", "futures")

    assert snapshot["symbol"] == "ETHUSDT"
    assert snapshot["market"] == "futures"
    assert snapshot["price"] is None
    assert snapshot["universe"]["btc_dominance_pct"] is None
    assert snapshot["universe"]["usdt_dominance_pct"] is None
    assert snapshot["universe"]["active_symbols"] == {}
    assert snapshot["derivatives"]["funding_rate_pct"] is None
    assert snapshot["derivatives"]["open_interest"] is None
    assert snapshot["basis"]["basis_pct"] is None
    assert snapshot["orderbook_flow"]["delta"] is None
    assert snapshot["orderbook_flow"]["walls"] == []
    assert snapshot["regime_signal"]["regime"] is None
    assert snapshot["chart"] == {}
    assert snapshot["news"] == []

    rendered = render_snapshot_for_prompt(snapshot)
    assert isinstance(rendered, str)
    assert rendered  # non-empty fallback line


def test_full_snapshot_passes_to_ai_client_payload():
    # The rendered block must be a compact string safe to embed in an LLM prompt.
    runtime = _runtime_full()
    snapshot = build_full_intelligence_snapshot(runtime, "BTCUSDT", "spot")
    rendered = render_snapshot_for_prompt(snapshot)
    # Compactness guard: well under common per-minute token limits.
    assert len(rendered) < 2000
    # No raw dict/list leakage into the prompt block.
    assert "{'" not in rendered and "[{" not in rendered