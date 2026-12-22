from __future__ import annotations

import logging
import math
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

SNAPSHOT_VERSION = "full-intelligence-1.0"


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result):
        return None
    return result


def _round(value: Any, digits: int = 4) -> float | None:
    number = _num(value)
    return round(number, digits) if number is not None else None


def _fresh(value: Any, stale_after: float) -> bool:
    if not isinstance(value, datetime):
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return (datetime.now(UTC) - value).total_seconds() <= stale_after


def _safe(getter, default=None):
    try:
        return getter()
    except Exception as exc:  # noqa: BLE001 - aggregator must never raise
        logger.debug("intelligence_snapshot_source_failed", extra={"error": str(exc)})
        return default


def _universe(runtime) -> dict[str, Any]:
    monitor = getattr(runtime, "dominance_monitor", None)
    data = _safe(lambda: monitor.diagnostics(), {}) or {}
    values = data.get("values", {}) if isinstance(data, dict) else {}
    regime = data.get("regime", {}) if isinstance(data, dict) else {}
    sampled_at = data.get("last_sample_at") if isinstance(data, dict) else None
    if isinstance(sampled_at, str):
        try:
            sampled_at = datetime.fromisoformat(sampled_at)
        except ValueError:
            sampled_at = None
    stale_after = float(getattr(getattr(runtime, "settings", None), "stale_after_seconds", 90) or 90)
    fresh = _fresh(sampled_at, max(stale_after, 180))
    active_counts: dict[str, int] = {}
    universe = getattr(runtime, "universe", None)
    if universe is not None and hasattr(universe, "active"):
        for market in ("spot", "futures"):
            active = _safe(lambda m=market: universe.active(m), []) or []
            active_counts[market] = len(active)
    return {
        "fresh": fresh,
        "btc_dominance_pct": _round(values.get("BTC.D"), 2),
        "usdt_dominance_pct": _round(values.get("USDT.D"), 2),
        "market_cap_change_24h_pct": _round(values.get("market_cap_change_24h_pct"), 2),
        "regime_label": (regime or {}).get("label"),
        "regime_summary": (regime or {}).get("summary"),
        "scalping_filter": (regime or {}).get("scalping_filter"),
        "active_symbols": active_counts,
    }


def _derivatives(runtime, symbol: str, state: dict[str, Any]) -> dict[str, Any]:
    derivatives = getattr(runtime, "derivatives", None)
    engine_state = _safe(lambda: derivatives.states.get(symbol, {}), {}) or {}
    merged = {**engine_state, **state}
    return {
        "funding_rate_pct": _round(_num(merged.get("funding_rate")) * 100, 4)
        if merged.get("funding_rate") is not None
        else None,
        "funding_state": merged.get("funding_state"),
        "funding_zscore": _round(merged.get("funding_zscore"), 2),
        "open_interest": _round(merged.get("open_interest"), 2),
        "open_interest_change_pct": _round(merged.get("open_interest_change_pct"), 3),
        "open_interest_zscore": _round(merged.get("open_interest_zscore"), 2),
        "price_oi_classification": merged.get("price_oi_classification"),
        "derivatives_description": merged.get("derivatives_description"),
        "liquidations_1m": _round(merged.get("liquidations_1m"), 2),
    }


def _basis(runtime, symbol: str) -> dict[str, Any]:
    engine = getattr(runtime, "spot_futures", None)
    state = _safe(lambda: engine.states.get(symbol, {}), {}) or {}
    basis = state.get("basis", {}) if isinstance(state, dict) else {}
    return {
        "readiness": basis.get("readiness") or state.get("readiness"),
        "basis_pct": _round(basis.get("basis_pct"), 4),
        "basis_state": basis.get("basis_state"),
        "mark_basis_pct": _round(basis.get("mark_basis_pct"), 4),
        "robust_zscore": _round(basis.get("robust_zscore"), 2),
        "movement": basis.get("movement"),
    }


def _orderbook_flow(runtime, market: str, symbol: str, state: dict[str, Any]) -> dict[str, Any]:
    liquidity = getattr(runtime, "liquidity", None)
    last = _safe(lambda: liquidity.last_results.get((market, symbol), {}), {}) or {}
    walls = last.get("walls", []) if isinstance(last, dict) else []
    _px = _num(state.get("price"))
    def _wall_dir_ok(w: dict[str, Any]) -> bool:
        if not _px or _px <= 0:
            return True
        wp = _num(w.get("price"))
        sd = str(w.get("side") or "").lower()
        if not wp or wp <= 0:
            return False
        if sd in ("bid", "buy"):
            return wp < _px
        if sd in ("ask", "sell"):
            return wp > _px
        return True
    active_walls = [
        wall
        for wall in walls
        if isinstance(wall, dict) and wall.get("status") in {"appeared", "strengthened", "moved", "partially_filled"} and _wall_dir_ok(wall)
    ]
    top_walls = sorted(
        active_walls, key=lambda w: _num(w.get("notional_usdt")) or 0.0, reverse=True
    )[:3]
    vacuum = last.get("vacuum", []) if isinstance(last, dict) else []
    return {
        "spread_bps": _round(state.get("spread_bps"), 2),
        "imbalance": _round(state.get("imbalance"), 4),
        "delta": _round(state.get("delta"), 2),
        "cvd": _round(state.get("cvd"), 2),
        "volume_zscore": _round(state.get("volume_zscore"), 2),
        "trade_rate": _round(state.get("trade_rate"), 3),
        "walls": [
            {
                "side": w.get("side"),
                "price": _round(w.get("price"), 6),
                "notional_usdt": _round(w.get("notional_usdt"), 2),
                "distance_pct": _round(w.get("distance_pct"), 4),
                "robust_zscore": _round(w.get("robust_zscore"), 2),
            }
            for w in top_walls
        ],
        "liquidity_gaps": [
            {
                "direction": v.get("direction"),
                "width_pct": _round(v.get("width_pct"), 4),
                "vacuum_score": _round(v.get("vacuum_score"), 2),
            }
            for v in vacuum[:2]
            if isinstance(v, dict)
        ],
        "large_trade": state.get("last_large_trade"),
    }


def _regime_signal(runtime, market: str, symbol: str, state: dict[str, Any]) -> dict[str, Any]:
    signal = state.get("intelligence", {}) if isinstance(state, dict) else {}
    return {
        "regime": state.get("regime"),
        "signal_score": _round(signal.get("score"), 2),
        "signal_confidence": _round(signal.get("confidence"), 2),
        "signal_summary": signal.get("summary"),
        "risk_level": signal.get("risk_level"),
        "data_fresh": signal.get("data_fresh"),
    }


def _chart(runtime, symbol: str, market: str, interval: str = "4h") -> dict[str, Any]:
    service = getattr(runtime, "chart_intelligence", None)
    if service is None:
        return {}
    report = _safe(lambda: service._cache.get((market, symbol, interval)), None)
    # Cache stores (monotonic, report, png); fall back to empty when uncached.
    if isinstance(report, tuple) and len(report) == 3 and isinstance(report[1], dict):
        report = report[1]
    if not isinstance(report, dict):
        return {}
    indicators = report.get("indicators", {})
    last = (report.get("candle_count") or 1) - 1
    levels = report.get("levels", {})

    def at(key: str) -> float | None:
        series = indicators.get(key, [])
        if isinstance(series, list) and 0 <= last < len(series):
            return _round(series[last], 6)
        return None

    return {
        "interval": report.get("interval"),
        "trend": report.get("trend"),
        "last_price": _round(report.get("last_price"), 6),
        "ema20": at("ema20"),
        "ema50": at("ema50"),
        "ema200": at("ema200"),
        "rsi14": at("rsi14"),
        "macd_histogram": at("macd_histogram"),
        "support": _round(levels.get("support"), 6),
        "resistance": _round(levels.get("resistance"), 6),
        "signal_status": (report.get("signal") or {}).get("status"),
        "signal_strength": (report.get("signal") or {}).get("strength"),
        "atr14": at("atr14"),
        "higher_timeframes": {str(h.get("interval")): h.get("trend") for h in ((report.get("multi_timeframe") or {}).get("higher_timeframes") or []) if isinstance(h, dict) and h.get("interval")},
        "aligned_count": (report.get("multi_timeframe") or {}).get("aligned_count"),
    }


def _news(runtime, symbol: str, max_items: int = 5) -> list[dict[str, Any]]:
    service = getattr(runtime, "news_intelligence", None)
    if service is None or not hasattr(service, "to_ai_summary"):
        return []
    summary = _safe(lambda: service.to_ai_summary(max_items=max_items * 3), {}) or {}
    items = summary.get("items", []) if isinstance(summary, dict) else []
    base = symbol.upper().removesuffix("USDT")
    related: list[dict[str, Any]] = []
    market_wide: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        assets = [str(a).upper() for a in (item.get("mentioned_assets") or [])]
        row = {
            "title": item.get("title"),
            "sentiment": item.get("sentiment"),
            "event_type": item.get("event_type"),
            "importance": item.get("importance"),
            "published_at": item.get("published_at"),
        }
        if base and base in assets:
            related.append(row)
        elif not assets:
            market_wide.append(row)
    selected = (related + market_wide)[:max_items]
    return selected



_fng_cache = {'ts': 0.0, 'data': {}}

def _fear_and_greed():
    import time, httpx
    now = time.monotonic()
    if now - _fng_cache['ts'] < 1800 and _fng_cache['data']:
        return _fng_cache['data']
    try:
        r = httpx.get('https://api.alternative.me/fng/?limit=1', timeout=1.5)
        it = (r.json().get('data') or [{}])[0]
        if it.get('value'):
            _fng_cache['data'] = {'value': int(it['value']), 'classification': str(it.get('value_classification') or '')}
            _fng_cache['ts'] = now
    except Exception:
        pass
    return _fng_cache['data']

_ind_cache: dict[str, tuple[float, dict[str, Any]]] = {}

def _pro_indicators(runtime, market: str, symbol: str, state: dict, snap: dict) -> dict[str, Any]:
    import time, httpx
    now = time.monotonic()
    c = _ind_cache.get(symbol)
    if c and now - c[0] < 180:
        res = dict(c[1])
    else:
        res = {}
        try:
            u = "https://fapi.binance.com/fapi/v1/klines" if market == "futures" else "https://api.binance.com/api/v3/klines"
            r = httpx.Client(timeout=2.0).get(u, params={"symbol": symbol, "interval": "1h", "limit": 48})
            kl = r.json() if r.status_code == 200 and isinstance(r.json(), list) else []
            if len(kl) >= 30:
                hi = [float(k[2]) for k in kl]
                lo = [float(k[3]) for k in kl]
                cl = [float(k[4]) for k in kl]
                vo = [float(k[5]) for k in kl]
                pv = sum(((hi[i] + lo[i] + cl[i]) / 3.0) * vo[i] for i in range(-24, 0))
                tv = sum(vo[-24:])
                if tv > 0:
                    vwap = pv / tv
                    res["vwap_24h"] = round(vwap, 6)
                    px = _round(state.get("price"), 6) or cl[-1]
                    if vwap > 0:
                        res["vwap_dist_pct"] = round((px - vwap) / vwap * 100, 2)
                trs, pdm, mdm = [], [], []
                for i in range(1, len(kl)):
                    tr = max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1]))
                    up, dn = hi[i] - hi[i - 1], lo[i - 1] - lo[i]
                    trs.append(tr)
                    pdm.append(up if up > dn and up > 0 else 0.0)
                    mdm.append(dn if dn > up and dn > 0 else 0.0)
                n = 14
                atr = sum(trs[:n]) / n
                pdi_s = sum(pdm[:n]) / n
                mdi_s = sum(mdm[:n]) / n
                dxs = []
                for i in range(n, len(trs)):
                    atr = (atr * (n - 1) + trs[i]) / n
                    pdi_s = (pdi_s * (n - 1) + pdm[i]) / n
                    mdi_s = (mdi_s * (n - 1) + mdm[i]) / n
                    pdi = (pdi_s / atr * 100) if atr > 0 else 0.0
                    mdi = (mdi_s / atr * 100) if atr > 0 else 0.0
                    if pdi + mdi > 0:
                        dxs.append(abs(pdi - mdi) / (pdi + mdi) * 100)
                if dxs:
                    adx = sum(dxs[-n:]) / min(n, len(dxs))
                    res["adx_14"] = round(adx, 1)
                    res["market_regime"] = "اتجاه قوي" if adx >= 25 else ("اتجاه متوسط" if adx >= 20 else "تذبذب عرضي")
        except Exception:
            pass
        _ind_cache[symbol] = (now, dict(res))
    chg = _round(state.get("price_change_pct"), 2)
    if symbol != "BTCUSDT" and chg is not None:
        btc = _safe(lambda: runtime.latest.get((market, "BTCUSDT"), {}), {}) or {}
        bchg = _round(btc.get("price_change_pct"), 2)
        if bchg is not None:
            res["rs_vs_btc_pct"] = round(chg - bchg, 2)
    cvd = (snap.get("liquidation_map") or {}).get("cvd_12h_pct")
    oi = (snap.get("derivatives") or {}).get("open_interest_change_pct")
    divs = []
    if chg is not None and cvd is not None:
        if chg > 1.0 and cvd < -2.0:
            divs.append("تباعد سلبي (صعود مع Taker بيعي)")
        elif chg < -1.0 and cvd > 2.0:
            divs.append("تباعد إيجابي (امتصاص شرائي رغم الهبوط)")
    if chg is not None and oi is not None and chg > 1.0 and oi < -1.0:
        divs.append("صعود تغطية شورت (OI هابط)")
    if divs:
        res["divergence"] = " | ".join(divs)
    return res

def build_full_intelligence_snapshot(
    runtime,
    symbol: str,
    market: str = "spot",
    *,
    include_chart: bool = True,
    include_news: bool = True,
    max_news: int = 5,
) -> dict[str, Any]:
    """اجمع قراءة موحّدة وآمنة (None-safe) من كل محركات الاستخبارات المتاحة.

    تُعيد قاموس JSON منظّمًا بأرقام مركّزة فقط، ويتحمل غياب أي محرك دون رفع استثناء.
    """
    symbol = str(symbol).upper()
    market = market if market in {"spot", "futures"} else "spot"
    state = _safe(lambda: runtime.latest.get((market, symbol), {}), {}) or {}
    stale_after = float(getattr(getattr(runtime, "settings", None), "stale_after_seconds", 90) or 90)

    snapshot: dict[str, Any] = {
        "version": SNAPSHOT_VERSION,
        "symbol": symbol,
        "market": market,
        "generated_at": datetime.now(UTC).isoformat(),
        "price": _round(state.get("price"), 6),
        "price_change_pct": _round(state.get("price_change_pct"), 3),
        "quote_volume": _round(state.get("quote_volume"), 2),
        "fresh": _fresh(state.get("last_update"), stale_after),
        "universe": _safe(lambda: _universe(runtime), {}),
        "fear_greed": _safe(_fear_and_greed, {}),
        "onchain": _safe(lambda: __import__("app.engines.onchain_engine", fromlist=["fetch_onchain_snapshot"]).fetch_onchain_snapshot(symbol), {}),
        "liquidation_map": _safe(lambda: __import__("app.engines.liquidation_map", fromlist=["fetch_liquidation_map"]).fetch_liquidation_map(symbol, _round(state.get("price"), 6)), {}),
        "derivatives": _safe(lambda: _derivatives(runtime, symbol, state), {}),
        "basis": _safe(lambda: _basis(runtime, symbol), {}),
        "orderbook_flow": _safe(lambda: _orderbook_flow(runtime, market, symbol, state), {}),
        "regime_signal": _safe(lambda: _regime_signal(runtime, market, symbol, state), {}),
        "chart": _safe(lambda: _chart(runtime, symbol, market), {}) if include_chart else {},
        "news": _safe(lambda: _news(runtime, symbol, max_news), []) if include_news else [],
    }
    return snapshot


def render_snapshot_for_prompt(snapshot: dict[str, Any]) -> str:
    """اختصر السياق إلى أسطر أرقام مركّزة وآمنة لتغذية الـ LLM دون تجاوز حد التوكن."""
    if not isinstance(snapshot, dict):
        return "لا يتوفر سياق استخباري."
    lines: list[str] = []
    price = snapshot.get("price")
    change = snapshot.get("price_change_pct")
    if price is not None:
        line = f"- السعر: {price}"
        if change is not None:
            line += f" (تغير {change:+}% )"
        lines.append(line)

    universe = snapshot.get("universe") or {}
    if universe.get("btc_dominance_pct") is not None or universe.get("usdt_dominance_pct") is not None:
        parts = []
        if universe.get("btc_dominance_pct") is not None:
            parts.append(f"BTC.D {universe['btc_dominance_pct']}%")
        if universe.get("usdt_dominance_pct") is not None:
            parts.append(f"USDT.D {universe['usdt_dominance_pct']}%")
        if universe.get("market_cap_change_24h_pct") is not None:
            parts.append(f"القيمة السوقية {universe['market_cap_change_24h_pct']:+}%")
        if universe.get("regime_label"):
            parts.append(f"الحالة {universe['regime_label']}")
        lines.append("- الهيمنة/السيولة: " + "، ".join(parts))

    fg = snapshot.get("fear_greed") or {}
    if fg.get("value") is not None:
        lines.append(f"- مشاعر السوق (Fear & Greed): {fg['value']}/100 ({fg.get('classification') or ''})")

    lm = snapshot.get("liquidation_map") or {}
    if lm:
        lp = []
        if lm.get("top_ls_ratio") is not None:
            lp.append(f"كبار المتداولين L/S {lm['top_ls_ratio']} (لونج {lm.get('top_long_pct')}% / شورت {lm.get('top_short_pct')}%)")
        if lm.get("short_liq_25x") and lm.get("long_liq_25x"):
            lp.append(f"تصفية شورت 25x~50x عند {lm['short_liq_50x']}-{lm['short_liq_25x']} | تصفية لونج عند {lm['long_liq_50x']}-{lm['long_liq_25x']}")
        if lm.get("bid_wall_price") and lm.get("ask_wall_price"):
            lp.append(f"دفتر الأوامر: جدار شراء {lm['bid_wall_price']} ({lm.get('bid_wall_k')}K$) | جدار بيع {lm['ask_wall_price']} ({lm.get('ask_wall_k')}K$) | توازن {lm.get('ob_imbalance_pct',0):+}%")
        if lm.get("cvd_12h_pct") is not None:
            lp.append(f"تدفق Taker 12h: {lm['cvd_12h_pct']:+}% (نسبة 1h: {lm.get('taker_ratio_1h')})")
        if lp:
            lines.append("- خريطة التصفيات: " + " | ".join(lp))

    oc = snapshot.get("onchain") or {}
    if oc:
        op = []
        if oc.get("total_tvl_b") is not None:
            op.append(f"DeFi TVL ${oc['total_tvl_b']}B")
        if oc.get("chain_name") and oc.get("chain_tvl_b") is not None:
            op.append(f"{oc['chain_name']} TVL ${oc['chain_tvl_b']}B")
        if oc.get("stable_mcap_b") is not None:
            op.append(f"مستقرة ${oc['stable_mcap_b']}B ({oc.get('stable_24h_m', 0):+}M 24h)")
        if oc.get("btc_fee_sat") is not None:
            op.append(f"رسوم BTC {oc['btc_fee_sat']} sat/vB")
        if op:
            lines.append("- السلسلة (On-Chain): " + " | ".join(op))

    pi = snapshot.get("pro_indicators") or {}
    if pi:
        pp = []
        if pi.get("adx_14") is not None:
            pp.append(f"ADX(14) {pi['adx_14']} ({pi.get('market_regime','')})")
        if pi.get("vwap_24h") is not None:
            pp.append(f"VWAP 24h {pi['vwap_24h']} ({pi.get('vwap_dist_pct',0):+}%)")
        if pi.get("rs_vs_btc_pct") is not None:
            pp.append(f"قوة مقابل BTC: {pi['rs_vs_btc_pct']:+}%")
        if pi.get("divergence"):
            pp.append(pi["divergence"])
        if pp:
            lines.append("- المؤشرات الاحترافية: " + " | ".join(pp))

    derivatives = snapshot.get("derivatives") or {}
    dparts = []
    if derivatives.get("funding_rate_pct") is not None:
        dparts.append(f"Funding {derivatives['funding_rate_pct']}%")
    if derivatives.get("open_interest_change_pct") is not None:
        dparts.append(f"OI {derivatives['open_interest_change_pct']:+}%")
    if derivatives.get("price_oi_classification"):
        dparts.append(str(derivatives["price_oi_classification"]))
    if derivatives.get("liquidations_1m") is not None:
        dparts.append(f"تصفيات {derivatives['liquidations_1m']} USDT")
    if dparts:
        lines.append("- المشتقات: " + "، ".join(dparts))

    basis = snapshot.get("basis") or {}
    if basis.get("basis_pct") is not None:
        lines.append(
            f"- الفارق فوري/عقود: {basis['basis_pct']}% ({basis.get('basis_state') or ''})".rstrip()
        )

    flow = snapshot.get("orderbook_flow") or {}
    fparts = []
    if flow.get("delta") is not None:
        fparts.append(f"Delta {flow['delta']}")
    if flow.get("cvd") is not None:
        fparts.append(f"CVD {flow['cvd']}")
    if flow.get("spread_bps") is not None:
        fparts.append(f"سبريد {flow['spread_bps']} bps")
    if flow.get("imbalance") is not None:
        fparts.append(f"اختلال {flow['imbalance']}")
    if flow.get("volume_zscore") is not None:
        fparts.append(f"Z {flow['volume_zscore']}")
    if fparts:
        lines.append("- السيولة/التدفق: " + "، ".join(fparts))
    for wall in (flow.get("walls") or [])[:2]:
        lines.append(
            f"  • جدار {wall.get('side')} عند {wall.get('price')} بقوة {wall.get('notional_usdt')} USDT"
        )
    for gap in (flow.get("liquidity_gaps") or [])[:1]:
        lines.append(
            f"  • فجوة سيولة {gap.get('direction')} عرض {gap.get('width_pct')}%"
        )

    regime = snapshot.get("regime_signal") or {}
    rparts = []
    if regime.get("regime"):
        rparts.append(f"النظام {regime['regime']}")
    if regime.get("signal_score") is not None:
        rparts.append(f"قوة الإشارة {regime['signal_score']}")
    if regime.get("signal_confidence") is not None:
        rparts.append(f"الثقة {regime['signal_confidence']}")
    if rparts:
        lines.append("- النظام/الإشارة: " + "، ".join(rparts))

    chart = snapshot.get("chart") or {}
    cparts = []
    if chart.get("trend"):
        cparts.append(f"الاتجاه {chart['trend']}")
    if chart.get("ema20") is not None:
        cparts.append(f"EMA20 {chart['ema20']}")
    if chart.get("ema50") is not None:
        cparts.append(f"EMA50 {chart['ema50']}")
    if chart.get("ema200") is not None:
        cparts.append(f"EMA200 {chart['ema200']}")
    if chart.get("rsi14") is not None:
        cparts.append(f"RSI {chart['rsi14']}")
    if chart.get("macd_histogram") is not None:
        cparts.append(f"MACD hist {chart['macd_histogram']}")
    if chart.get("support") is not None:
        cparts.append(f"دعم {chart['support']}")
    if chart.get("resistance") is not None:
        cparts.append(f"مقاومة {chart['resistance']}")
    if cparts:
        lines.append("- الشارت: " + "، ".join(cparts))

    news = snapshot.get("news") or []
    if news:
        lines.append("- أخبار مرتبطة:")
        for item in news[:3]:
            if isinstance(item, dict):
                lines.append(
                    f"  • {item.get('title', '')} ({item.get('sentiment') or 'محايد'})"
                )

    try:
        from app.engines.outcome_tracker import get_performance_summary
        perf = get_performance_summary(snapshot.get("symbol"))
        if perf:
            lines.append(f"- سجل التوصيات: {perf}")
    except Exception:
        pass

    if not lines:
        return "لا تتوفر قراءات حية كافية لوصف السوق الآن."
    return "\n".join(lines)