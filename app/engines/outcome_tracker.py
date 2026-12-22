from __future__ import annotations
import re
import json, re
from datetime import UTC, datetime, timedelta
from pathlib import Path

outcomes_path = Path("data/trade_outcomes.json")

def _num(val) -> float | None:
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val or "").replace(",", "").replace("$", "")
    s = re.sub(r"(?i)\b\d+\s*(?:m|h|d|w|x)\b|\d+(?:\.\d+)?%", " ", s)
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]
    return nums[0] if nums else None

def _load() -> list[dict]:
    if not outcomes_path.exists():
        return []
    try:
        data = json.loads(outcomes_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []

def _save(rows: list[dict]) -> None:
    outcomes_path.parent.mkdir(parents=True, exist_ok=True)
    outcomes_path.write_text(json.dumps(rows[-200:], ensure_ascii=False, indent=2), encoding="utf-8")

def _entry_ctx(symbol: str, runtime=None) -> dict:
    c = {}
    try:
        from app.ai.intelligence_snapshot import _fear_and_greed
        fg = _fear_and_greed()
        if fg and fg.get('value') is not None: c['fng'] = int(fg['value'])
    except: pass
    try:
        from app.engines.liquidation_map import fetch_liquidation_map
        lm = fetch_liquidation_map(symbol)
        if lm.get('top_ls_ratio') is not None: c['top_ls'] = float(lm['top_ls_ratio'])
        if lm.get('retail_ls_ratio') is not None: c['retail_ls'] = float(lm['retail_ls_ratio'])
    except: pass
    try:
        from app.engines.onchain_engine import fetch_onchain_snapshot
        oc = fetch_onchain_snapshot(symbol)
        if oc.get('stable_24h_m') is not None: c['stable_24h_m'] = float(oc['stable_24h_m'])
    except: pass
    try:
        ce = getattr(runtime, 'chart_engine', None)
        if ce:
            ht = (ce.get_snapshot(symbol) or {}).get('higher_timeframes') or {}
            if ht.get('aligned_count') is not None: c['mtf_aligned'] = int(ht['aligned_count'])
    except: pass
    return c
def record_trade(symbol: str, bias: str, confidence: int, sc: dict, draft_id: str, runtime=None, source: str = "ai_free", shadow: bool = False) -> None:
    if not isinstance(sc, dict) or bias not in {"bullish", "bearish"}:
        return
    entry, target, stop = _num(sc.get("entry")), _num(sc.get("target")), _num(sc.get("invalidation"))
    if not (entry and target and stop) or target == stop:
        return
    if (bias == "bullish" and not (target > entry > stop)) or (bias == "bearish" and not (stop > entry > target)):
        return
    rows = _load()
    for r in rows:
        if r.get("draft_id") == draft_id:
            if not shadow and r.get("shadow"):
                r["shadow"] = False; _save(rows)
            return
    rows.append({"draft_id": draft_id, "symbol": symbol, "bias": bias, "confidence": confidence, "entry": entry, "target": target, "stop": stop, "status": "open", "source": source, "shadow": shadow, "ctx": _entry_ctx(symbol, runtime), "opened_at": datetime.now(UTC).isoformat()})
    _save(rows)

async def _klines_5m(client, sym: str, start_ms: int, end_ms: int) -> list:
    for u in ("https://api.binance.com/api/v3/klines", "https://fapi.binance.com/fapi/v1/klines"):
        try:
            r = await client.get(u, params={"symbol": sym, "interval": "5m", "startTime": start_ms, "endTime": end_ms, "limit": 1000})
            if r.status_code == 200 and isinstance(r.json(), list):
                return r.json()
        except Exception:
            pass
    return []

async def _klines(client, sym: str, iv: str, start_ms: int, end_ms: int, limit: int = 1000) -> list:
    for u in ("https://api.binance.com/api/v3/klines", "https://fapi.binance.com/fapi/v1/klines"):
        try:
            r = await client.get(u, params={"symbol": sym, "interval": iv, "startTime": start_ms, "endTime": end_ms, "limit": limit})
            if r.status_code == 200 and isinstance(r.json(), list):
                return r.json()
            if r.status_code not in (400, 404):
                return []
        except Exception:
            return []
    return []

async def check_open_trades(runtime) -> int:
    import httpx
    rows = _load()
    if not rows:
        return 0
    now, changed, dirty, notifier, latest = datetime.now(UTC), 0, False, getattr(runtime, "notifier", None), getattr(runtime, "latest", {}) or {}
    async with httpx.AsyncClient(timeout=3.0) as client:
        for r in rows:
            if r.get("status") != "open":
                continue
            sym, bias, entry, target, stop = r.get("symbol", ""), r.get("bias"), r["entry"], r["target"], r["stop"]
            try:
                opened = datetime.fromisoformat(r["opened_at"])
            except Exception:
                opened = now
            try:
                since = datetime.fromisoformat(r.get("last_checked_at") or r["opened_at"])
            except Exception:
                since = opened
            end_dt = min(now, opened + timedelta(hours=72))
            kl = await _klines(client, sym, "5m", int(since.timestamp() * 1000), int(end_dt.timestamp() * 1000))
            hit_tp, hit_sl, c_price, c_time = False, False, None, now
            for k in kl:
                hi, lo = float(k[2]), float(k[3])
                sl_k = (bias == "bullish" and lo <= stop) or (bias == "bearish" and hi >= stop)
                tp_k = (bias == "bullish" and hi >= target) or (bias == "bearish" and lo <= target)
                if sl_k and tp_k:
                    m1 = await _klines(client, sym, "1m", int(k[0]), int(k[6]), 10)
                    for m in m1:
                        mh, ml = float(m[2]), float(m[3])
                        msl = (bias == "bullish" and ml <= stop) or (bias == "bearish" and mh >= stop)
                        mtp = (bias == "bullish" and mh >= target) or (bias == "bearish" and ml <= target)
                        if msl:
                            hit_sl, c_price, c_time = True, stop, datetime.fromtimestamp(int(m[6]) / 1000, tz=UTC)
                            break
                        if mtp:
                            hit_tp, c_price, c_time = True, target, datetime.fromtimestamp(int(m[6]) / 1000, tz=UTC)
                            break
                    if not (hit_sl or hit_tp):
                        hit_sl, c_price, c_time = True, stop, datetime.fromtimestamp(int(k[6]) / 1000, tz=UTC)
                    break
                if sl_k:
                    hit_sl, c_price, c_time = True, stop, datetime.fromtimestamp(int(k[6]) / 1000, tz=UTC)
                    break
                if tp_k:
                    hit_tp, c_price, c_time = True, target, datetime.fromtimestamp(int(k[6]) / 1000, tz=UTC)
                    break
            if not (hit_sl or hit_tp) and not kl:
                st = latest.get(("spot", sym)) or latest.get(("futures", sym)) or {}
                p = _num(st.get("price"))
                if p is not None:
                    hit_sl = (bias == "bullish" and p <= stop) or (bias == "bearish" and p >= stop)
                    hit_tp = (not hit_sl) and ((bias == "bullish" and p >= target) or (bias == "bearish" and p <= target))
                    c_price = p
            if hit_sl or hit_tp:
                r["status"], r["close_price"], r["closed_at"] = ("stopped_out" if hit_sl else "target_hit"), c_price, c_time.isoformat()
                changed += 1
                try:
                    lsn = await _reflect_on_trade(r, runtime)
                    if lsn: r["lesson"] = lsn
                except xception:
                    pass
                pct = ((c_price - entry) / entry * 100.0) * (1 if bias == "bullish" else -1)
                bias_ar = "صاعد" if bias == "bullish" else "هابط"
                if not r.get("shadow") and notifier is not None and getattr(notifier, "enabled", False):
                    msg = (f"🎯 تحقق الهدف — {sym} ({bias_ar})\n✅ السعر: {c_price:g} (الهدف: {target:g} | {pct:+.2f}%)\n#Crypto #{sym}" if hit_tp else f"🛑 تفعيل وقف الإلغاء — {sym} ({bias_ar})\n⚠️ السعر: {c_price:g} (الإلغاء: {stop:g} | {pct:+.2f}%)\n#Crypto #{sym}")
                    await notifier.publish_post(msg, None)
            elif now - opened > timedelta(hours=72):
                r["status"], r["closed_at"] = "expired", (opened + timedelta(hours=72)).isoformat()
                changed += 1
            elif kl:
                r["last_checked_at"] = datetime.fromtimestamp(int(kl[-1][0]) / 1000, tz=UTC).isoformat()
                dirty = True
    if changed or dirty:
        _save(rows)
    if changed:
        try:
            from app.engines.contrarian_brain import evolve_contrarian_strategy
            await evolve_contrarian_strategy(runtime)
        except xception:
            pass
    return changed

def _rmul(r: dict) -> float:
    b, e, t, s = r.get("bias"), r.get("entry", 0), r.get("target", 0), r.get("stop", 0)
    rk = (e - s) if b == "bullish" else (s - e)
    rw = (t - e) if b == "bullish" else (e - t)
    if rk <= 0 or rw <= 0:
        return 0.0
    if r.get("status") == "stopped_out":
        return -1.0
    return round(rw / rk, 2)

def _rt(xs):
    w = sum(1 for x in xs if x.get("status") == "target_hit")
    nr = sum(_rmul(x) for x in xs)
    return f"{w}/{len(xs)} ({nr:+.1f}R)"

def _num_mid(v) -> float:
    s = re.sub(r"\b\d+\s*(?:[hHdDwWmM]|%|x|X)\b", " ", str(v or "").replace(",", ""))
    s = re.sub(r"\d+(?:\.\d+)?%", " ", s)
    ns = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]
    return sum(ns[:2]) / min(len(ns), 2) if ns else 0.0

def _fg_lbl(fg) -> str:
    if not isinstance(fg, (int, float)):
        return "غير متاح"
    if fg <= 25:
        return f"خوف شديد ({int(fg)})"
    if fg <= 45:
        return f"خوف ({int(fg)})"
    if fg <= 55:
        return f"محايد ({int(fg)})"
    return f"طمع ({int(fg)})"

def _build_factual_lesson(r: dict) -> str:
    ctx = r.get("ctx") or {}
    ba = "بيعية" if r.get("bias") == "bearish" else "شرائية"
    ra = "نجحت" if r.get("status") == "target_hit" else "فشلت"
    en = _num_mid(r.get("entry"))
    tg = _num_mid(r.get("target"))
    st = _num_mid(r.get("stop"))
    rr = abs(tg - en) / abs(en - st) if en > 0 and abs(en - st) > 0 else 0.0
    sp = abs(en - st) / en * 100.0 if en > 0 else 0.0
    fg = ctx.get("fg") if isinstance(ctx.get("fg"), (int, float)) else ctx.get("fng")
    ls = ctx.get("ls") if isinstance(ctx.get("ls"), (int, float)) else ctx.get("top_ls")
    out = [
        f"صفقة {ba} على {r.get('symbol', '')} {ra}",
        f"بوقف {sp:.2f}% ونسبة R:R 1:{rr:.1f}" if rr > 0 else f"بثقة {r.get('confidence')}%",
    ]
    if isinstance(fg, (int, float)):
        out.append(f"في بيئة {_fg_lbl(fg)}")
    if isinstance(ls, (int, float)):
        out.append(f"وتمركز L/S={ls:.2f}")
    return " ".join(out) + "."

async def _reflect_on_trade(r: dict, runtime=None) -> str:
    return _build_factual_lesson(r)

def mirror_contrarian_trade(symbol: str, bias: str, confidence: int, sc: dict, draft_id: str, runtime=None) -> bool:
    if bias not in ("bullish", "bearish") or not isinstance(sc, dict):
        return False
    en = _num_mid(sc.get("entry") or sc.get("entry_zone"))
    tg = _num_mid(sc.get("target") or sc.get("target_1"))
    st = _num_mid(sc.get("stop") or sc.get("invalidation"))
    rk, rw = abs(en - st), abs(tg - en)
    if en <= 0 or tg <= 0 or st <= 0 or rk <= 0 or rw <= 0 or (rk / en) > 0.20 or (rw / en) > 0.35:
        return False
    ib = "bullish" if bias == "bearish" else "bearish"
    ist, itg = (round(en - rk, 6), round(en + rw, 6)) if ib == "bullish" else (round(en + rk, 6), round(en - rw, 6))
    if ist <= 0 or itg <= 0:
        return False
    inv_sc = {
        **sc,
        "entry": round(en, 6),
        "entry_zone": str(round(en, 6)),
        "target": itg,
        "target_1": itg,
        "stop": ist,
        "invalidation": ist,
    }
    record_trade(symbol, ib, confidence, inv_sc, f"ct-{draft_id[:16]}", runtime=runtime, source="contrarian", shadow=True)
    return True

def get_ai_lessons(symbol: str | None = None, limit: int = 5) -> str:
    rows = [r for r in _load() if r.get("lesson")]
    if not rows: return ""
    sr = [r for r in rows if symbol and r.get("symbol") == symbol][-2:]
    pk = sr + [r for r in rows if r not in sr][-(limit - len(sr)):]
    return " | ".join(f"[{r.get('symbol')}:{ 'ربح' if r.get('status')=='target_hit' else 'خسارة' }] {r.get('lesson')}" for r in pk)

def get_performance_summary(symbol: str | None = None) -> str:
    rows = _load()
    closed = [r for r in rows if r.get("status") in {"target_hit", "stopped_out"}]
    if not closed:
        return ""
    wins = sum(1 for r in closed if r["status"] == "target_hit")
    wr = int(round(wins / len(closed) * 100))
    net_r = sum(_rmul(r) for r in closed)
    txt = f"إجمالي المغلقة: {len(closed)} (نجاح {wr}% | صافي {net_r:+.1f}R | متوسط {net_r/len(closed):+.2f}R)"
    if symbol:
        sc = [r for r in closed if r.get("symbol") == symbol]
        if sc:
            txt += f" | {symbol}: {_rt(sc)}"
    pts = []
    for b, lbl in (("bullish", "صاعد"), ("bearish", "هابط")):
        sub = [r for r in closed if r.get("bias") == b]
        if len(sub) >= 2:
            pts.append(f"{lbl}: {_rt(sub)}")
    cx = [r for r in closed if isinstance(r.get("ctx"), dict)]
    for lbl, pred in (("F&G<=25", lambda c: c.get("fng", 99) <= 25), ("L/S>=1.2", lambda c: c.get("top_ls", 0) >= 1.2), ("ستيبل+", lambda c: c.get("stable_24h_m", 0) > 0), ("MTF>=2", lambda c: c.get("mtf_aligned", 0) >= 2)):
        sub = [r for r in cx if pred(r["ctx"])]
        if len(sub) >= 2:
            pts.append(f"{lbl}: {_rt(sub)}")
    losses = [r for r in cx if r.get("status") == "stopped_out"]
    if losses:
        lc = losses[-1]["ctx"]
        pts.append(f"آخر خسارة: {losses[-1].get('symbol')} (F&G={lc.get('fng')}, L/S={lc.get('top_ls')})")
    if wr < 35 and len(closed) >= 4:
        pts.append(f"تحذير: نجاح {wr}% — شدّد شروط الدخول وتجنب عكس الاتجاه")
    lsn = get_ai_lessons(symbol)
    out = txt + (" | أنماط: " + ", ".join(pts) if pts else "")
    return out + (f" | دروس العقل: {lsn}" if lsn else "")

def should_allow_signal(symbol: str, bias: str, conf: int, sc: dict, runtime=None) -> tuple[bool, str]:
    if isinstance(sc, dict):
        e, t, s = _num(sc.get("entry")), _num(sc.get("target")), _num(sc.get("invalidation"))
        if e and t and s:
            rk = (e - s) if bias == "bullish" else (s - e)
            rw = (t - e) if bias == "bullish" else (e - t)
            if rk <= 0 or rw <= 0:
                return False, "invalid_direction_levels"
            if (rw / rk) < 1.3:
                return False, f"low_actual_rr:{rw/rk:.2f}"
    closed = [r for r in _load() if r.get("status") in {"target_hit", "stopped_out"}]
    if len(closed) >= 4:
        recent = closed[-10:]
        wr = sum(1 for r in recent if r["status"] == "target_hit") / len(recent)
        last3_loss = len(closed) >= 3 and all(r["status"] == "stopped_out" for r in closed[-3:])
        if (wr < 0.35 or last3_loss) and conf < 78:
            return False, f"adaptive_conf_gate:wr={int(wr*100)}%"
    if False and bias == "bearish" and conf < 82:
        try:
            from app.ai.intelligence_snapshot import _fear_and_greed
            fg = _fear_and_greed()
            if fg and fg.get("value") is not None and int(fg["value"]) <= 15:
                return False, f"extreme_fear_short_block:fng={fg['value']}"
        except Exception:
            pass
    return True, "ok"

def get_leaderboard() -> dict:
    rows = [r for r in _load() if r.get("status") in {"target_hit", "stopped_out"}]
    out = {}
    for r in rows:
        k = r.get("source") or "ai_free"
        d = out.setdefault(k, {"n": 0, "w": 0, "net_r": 0.0})
        d["n"] += 1; d["w"] += int(r.get("status") == "target_hit"); d["net_r"] = round(d["net_r"] + _rmul(r), 2)
    return out
