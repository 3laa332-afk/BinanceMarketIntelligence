from __future__ import annotations
import asyncio
from typing import Any
from app.ai.intelligence_snapshot import build_full_intelligence_snapshot

def _f(v: Any) -> float | None:
    try:
        return float(v) if v is not None else None
    except Exception:
        return None

def score_contrarian_from_snapshot(snapshot: dict[str, Any] | None, report: dict[str, Any] | None = None) -> dict[str, Any]:
    snap = snapshot if isinstance(snapshot, dict) else {}
    rep = report if isinstance(report, dict) else {}
    bull_pts, bear_pts, bull_reasons, bear_reasons = 0, 0, [], []
    fg = _f((snap.get("fear_greed") or {}).get("value") or (snap.get("sentiment") or {}).get("fear_greed"))
    if fg is not None:
        if fg <= 15: bull_pts += 35; bull_reasons.append(f"خوف شديد F&G={int(fg)}")
        elif fg <= 25: bull_pts += 22; bull_reasons.append(f"خوف مرتفع F&G={int(fg)}")
        elif fg >= 80: bear_pts += 35; bear_reasons.append(f"جشع شديد F&G={int(fg)}")
        elif fg >= 70: bear_pts += 22; bear_reasons.append(f"جشع مرتفع F&G={int(fg)}")
    fr = _f((snap.get("derivatives") or {}).get("funding_rate"))
    if fr is not None:
        if fr <= -0.0001: bull_pts += 20; bull_reasons.append(f"تمويل سلبي {fr*100:.3f}%")
        elif fr >= 0.0003: bear_pts += 20; bear_reasons.append(f"تمويل مرتفع +{fr*100:.3f}%")
    liq = snap.get("liquidation") or {}
    tls = _f(liq.get("top_ls_ratio"))
    if tls is not None:
        if tls >= 1.5: bull_pts += 15; bull_reasons.append(f"تمركز الحيتان شرائي Top L/S={tls:.2f}")
        elif tls <= 0.75: bear_pts += 15; bear_reasons.append(f"تمركز الحيتان بيعي Top L/S={tls:.2f}")
    ob_imb = _f(liq.get("ob_imbalance_pct"))
    if ob_imb is not None:
        if ob_imb >= 12.0: bull_pts += 15; bull_reasons.append(f"تفوق جدار الشراء +{ob_imb:.1f}%")
        elif ob_imb <= -12.0: bear_pts += 15; bear_reasons.append(f"تفوق جدار البيع {ob_imb:.1f}%")
    cvd12 = _f(liq.get("cvd_12h_pct"))
    if cvd12 is not None:
        if cvd12 >= 2.0: bull_pts += 12; bull_reasons.append(f"تدفق Taker CVD إيجابي +{cvd12:.1f}%")
        elif cvd12 <= -2.0: bear_pts += 12; bear_reasons.append(f"تدفق Taker CVD سلبي {cvd12:.1f}%")
    vwap_d = _f((snap.get("pro_indicators") or {}).get("vwap_dist_pct"))
    if vwap_d is not None:
        if vwap_d <= -1.2: bull_pts += 10; bull_reasons.append(f"تمدد أسفل VWAP ({vwap_d:.2f}%)")
        elif vwap_d >= 1.5: bear_pts += 10; bear_reasons.append(f"تمدد أعلى VWAP (+{vwap_d:.2f}%)")
    rsi = _f(rep.get("rsi14")) or _f((snap.get("pro_indicators") or {}).get("rsi14"))
    if rsi is None:
        r_list = (rep.get("indicators") or {}).get("rsi14") or []
        if isinstance(r_list, list) and r_list: rsi = _f(r_list[-1])
    if rsi is not None:
        if rsi <= 30: bull_pts += 20; bull_reasons.append(f"تشبع بيعي RSI={rsi:.1f}")
        elif rsi <= 36: bull_pts += 10; bull_reasons.append(f"قرب التشبع البيعي RSI={rsi:.1f}")
        elif rsi >= 74: bear_pts += 20; bear_reasons.append(f"تشبع شرائي RSI={rsi:.1f}")
        elif rsi >= 68: bear_pts += 10; bear_reasons.append(f"قرب التشبع الشرائي RSI={rsi:.1f}")
    if bull_pts >= bear_pts and bull_pts >= 45:
        return {"direction": "bullish", "score": min(100, bull_pts), "trap_type": "short_squeeze_reversal", "reasons": bull_reasons}
    if bear_pts > bull_pts and bear_pts >= 45:
        return {"direction": "bearish", "score": min(100, bear_pts), "trap_type": "long_squeeze_reversal", "reasons": bear_reasons}
    return {"direction": "neutral", "score": max(bull_pts, bear_pts), "trap_type": None, "reasons": bull_reasons if bull_pts >= bear_pts else bear_reasons}

async def scan_best_contrarian(runtime, symbols: list[str]) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for sym in symbols:
        try:
            snap = await asyncio.to_thread(build_full_intelligence_snapshot, runtime, sym, "spot", False)
            res = score_contrarian_from_snapshot(snap)
            if res["direction"] in {"bullish", "bearish"} and res["score"] >= 55:
                cand = {"symbol": sym, **res}
                if best is None or cand["score"] > best["score"]: best = cand
        except Exception: continue
    return best
