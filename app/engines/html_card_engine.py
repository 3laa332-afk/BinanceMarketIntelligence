"""Generate editorial-grade Arabic Market Intelligence PNG cards via HTML/CSS/SVG + Edge Headless (v2 PRO).

Major visual upgrades over v1:
- Open cinematic hero header (top 32% lightly shaded so the golden BTC coin & digital globe clearly shine through)
- Modern heavy Arabic typography (`Cairo` via Google Fonts with clean Windows fallbacks)
- Neon-accented glassmorphic panels with subtle directional rim glows and inner gradients
- Crisp inline SVG icons for every KPI & section header
- Mini sparkline SVG trends + glowing SVG candlestick chart with collision-free Y-axis labels
- Vivid red/green gradient Long/Short crowd bar + structured 3-scenario decision row + glowing NO TRADE badge
"""

from __future__ import annotations

import base64
import html
import json
import math
import shutil
import subprocess
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

OUT_DIR = Path("data/cards")
OUT_DIR.mkdir(parents=True, exist_ok=True)
BG_CANDIDATES = [
    Path("app/assets/bg_market_16x9.jpg"),
    Path("app/assets/bg_market_16x9.png"),
    Path("app/assets/bg_market_16x9.webp"),
]
SA_TZ = timezone(timedelta(hours=3))


def _fetch_json(url: str, timeout: int = 8) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MarketIntelligence/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _fetch_klines(symbol: str = "BTCUSDT", interval: str = "1h", limit: int = 36) -> list[dict[str, float]]:
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    rows = _fetch_json(url, timeout=8)
    return [
        {"o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4]), "v": float(k[5])}
        for k in rows
    ]


def _fetch_fear_greed() -> tuple[int, str]:
    try:
        item = _fetch_json("https://api.alternative.me/fng/?limit=1", timeout=6)["data"][0]
        val = int(item["value"])
        if val <= 24:
            label = "خوف شديد جداً"
        elif val <= 44:
            label = "خوف"
        elif val <= 55:
            label = "حياد"
        elif val <= 74:
            label = "طمع"
        else:
            label = "طمع شديد"
        return val, label
    except Exception:
        return 50, "غير متاح"


def _fetch_global_market() -> dict[str, float]:
    try:
        data = _fetch_json("https://api.coingecko.com/api/v3/global", timeout=6)["data"]
        return {
            "mcap_t": float(data["total_market_cap"]["usd"]) / 1e12,
            "vol_b": float(data["total_volume"]["usd"]) / 1e9,
            "chg_24h": float(data["market_cap_change_percentage_24h_usd"]),
        }
    except Exception:
        return {"mcap_t": 0.0, "vol_b": 0.0, "chg_24h": 0.0}


def _find_browser() -> str:
    for path in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if Path(path).exists():
            return path
    for name in ("msedge", "chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError("Microsoft Edge or Chrome was not found for headless PNG rendering.")


def _load_bg_data_uri() -> str:
    for p in BG_CANDIDATES:
        if p.exists():
            mime = "image/png" if p.suffix.lower() == ".png" else ("image/webp" if p.suffix.lower() == ".webp" else "image/jpeg")
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            return f"data:{mime};base64,{b64}"
    return ""


def _icon(name: str, color: str = "#38bdf8", size: int = 22) -> str:
    paths = {
        "chart": '<path d="M3 17l6-6 4 4 8-8"/><path d="M14 7h7v7"/>',
        "mcap": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
        "vol": '<rect x="4" y="12" width="4" height="8" rx="1"/><rect x="10" y="7" width="4" height="13" rx="1"/><rect x="16" y="4" width="4" height="16" rx="1"/>',
        "flow": '<path d="M7 10l5-5 5 5M12 5v14"/>',
        "users": '<circle cx="9" cy="8" r="3"/><circle cx="17" cy="9" r="2.5"/><path d="M3 19a6 6 0 0 1 12 0M15 19a4.5 4.5 0 0 1 6-3"/>',
        "drop": '<path d="M12 3s6 6.2 6 10.5a6 6 0 0 1-12 0C6 9.2 12 3 12 3z"/>',
        "target": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>',
        "bulb": '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.7.5 1 1.2 1.1 2.1h4.8c.1-.9.4-1.6 1.1-2.1A6 6 0 0 0 12 3z"/>',
        "shield": '<path d="M12 3l8 3.5v5.5c0 5-3.4 8.5-8 10-4.6-1.5-8-5-8-10V6.5L12 3z"/>',
    }
    p = paths.get(name, paths["chart"])
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">{p}</svg>'
    )


def _sparkline(values: list[float], color: str, width: int = 110, height: int = 34) -> str:
    if len(values) < 2:
        return ""
    mn, mx = min(values), max(values)
    rng = max(mx - mn, 1e-9)
    pts = [
        f"{(i / (len(values) - 1)) * width:.1f},{(height - 4) - ((v - mn) / rng) * (height - 8):.1f}"
        for i, v in enumerate(values)
    ]
    poly = " ".join(pts)
    fill_pts = f"0,{height} {poly} {width},{height}"
    gid = f"sp_{abs(hash(color)) % 99999}"
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" style="overflow:visible">'
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{color}" stop-opacity="0.38"/>'
        f'<stop offset="100%" stop-color="{color}" stop-opacity="0.0"/>'
        f'</linearGradient></defs>'
        f'<polygon points="{fill_pts}" fill="url(#{gid})"/>'
        f'<polyline points="{poly}" fill="none" stroke="{color}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
        f'</svg>'
    )


def _build_fng_gauge_svg(val: int) -> str:
    val = max(0, min(100, val))
    angle_deg = 180.0 - (val / 100.0) * 180.0
    rad = math.radians(angle_deg)
    cx, cy, r = 90, 84, 64
    nx = cx + (r - 8) * math.cos(rad)
    ny = cy - (r - 8) * math.sin(rad)
    accent = "#fb7185" if val <= 24 else ("#f59e0b" if val <= 44 else ("#facc15" if val <= 55 else "#34d399"))
    return f"""
    <svg viewBox="0 0 180 96" class="gauge-svg">
      <defs>
        <linearGradient id="fgGrad" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stop-color="#f43f5e"/>
          <stop offset="38%" stop-color="#f59e0b"/>
          <stop offset="68%" stop-color="#facc15"/>
          <stop offset="100%" stop-color="#10b981"/>
        </linearGradient>
        <filter id="fgGlow"><feGaussianBlur stdDeviation="2.5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
      </defs>
      <path d="M 26 84 A 64 64 0 0 1 154 84" fill="none" stroke="rgba(255,255,255,0.09)" stroke-width="14" stroke-linecap="round"/>
      <path d="M 26 84 A 64 64 0 0 1 154 84" fill="none" stroke="url(#fgGrad)" stroke-width="14" stroke-linecap="round" filter="url(#fgGlow)"/>
      <line x1="{cx}" y1="{cy}" x2="{nx:.1f}" y2="{ny:.1f}" stroke="#ffffff" stroke-width="3.6" stroke-linecap="round"/>
      <circle cx="{cx}" cy="{cy}" r="6" fill="{accent}" stroke="#060b16" stroke-width="2"/>
    </svg>
    """


def _build_candles_svg(candles: list[dict[str, float]], width: int = 780, height: int = 278) -> str:
    if not candles:
        return ""
    hi = max(c["h"] for c in candles)
    lo = min(c["l"] for c in candles)
    vmax = max(c["v"] for c in candles) or 1.0
    rng = max(hi - lo, 1e-9)

    pad_l, pad_r, pad_t, pad_b = 14, 102, 28, 48
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b
    vol_h = 42

    def py(p: float) -> float:
        return pad_t + (hi - p) / rng * (ph - vol_h * 0.35)

    last_c = candles[-1]["c"]
    ly_cur = py(last_c)
    step = pw / len(candles)
    bw = max(5.0, step * 0.58)
    fmt = lambda v: f"${v:,.0f}" if v >= 100 else f"${v:,.3f}"

    # Skip grid labels that collide vertically with the current-price pill
    grid_lines = []
    for frac in (0.0, 0.33, 0.66, 1.0):
        gv = hi - frac * rng
        gy = py(gv)
        grid_lines.append(
            f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{width - pad_r}" y2="{gy:.1f}" '
            f'stroke="rgba(148,163,184,0.12)" stroke-dasharray="4 6"/>'
        )
        if abs(gy - ly_cur) > 26:
            grid_lines.append(
                f'<text x="{width - pad_r + 12}" y="{gy + 4:.1f}" fill="#94a3b8" font-size="13" '
                f'font-weight="600" direction="ltr">{fmt(gv)}</text>'
            )

    # Smooth EMA-like trend line for richer visual flow
    ema_pts = []
    ema = candles[0]["c"]
    k = 2.0 / (9.0 + 1.0)
    for i, c in enumerate(candles):
        ema = c["c"] * k + ema * (1.0 - k)
        xc = pad_l + (i + 0.5) * step
        ema_pts.append(f"{xc:.1f},{py(ema):.1f}")

    items = []
    for i, c in enumerate(candles):
        xc = pad_l + (i + 0.5) * step
        up = c["c"] >= c["o"]
        col = "#10b981" if up else "#f43f5e"
        yt = min(py(c["o"]), py(c["c"]))
        yb = max(py(c["o"]), py(c["c"]))
        bh = max(2.6, yb - yt)
        vh = max(2.5, (c["v"] / vmax) * vol_h)
        vy = height - 6 - vh
        items.append(
            f'<rect x="{xc - bw/2:.1f}" y="{vy:.1f}" width="{bw:.1f}" height="{vh:.1f}" rx="2" fill="{col}" opacity="0.32"/>'
            f'<line x1="{xc:.1f}" y1="{py(c["h"]):.1f}" x2="{xc:.1f}" y2="{py(c["l"]):.1f}" stroke="{col}" stroke-width="2.1"/>'
            f'<rect x="{xc - bw/2:.1f}" y="{yt:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="1.5" fill="{col}"/>'
        )

    last_up = last_c >= candles[0]["o"]
    cur_col = "#10b981" if last_up else "#f43f5e"
    hi_idx = max(range(len(candles)), key=lambda i: candles[i]["h"])
    lo_idx = min(range(len(candles)), key=lambda i: candles[i]["l"])
    hi_x = pad_l + (hi_idx + 0.5) * step
    lo_x = pad_l + (lo_idx + 0.5) * step

    return f"""
    <svg viewBox="0 0 {width} {height}" class="chart-svg">
      <defs>
        <filter id="cGlow"><feGaussianBlur stdDeviation="2" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
      </defs>
      {''.join(grid_lines)}
      <polyline points="{' '.join(ema_pts)}" fill="none" stroke="#f59e0b" stroke-width="2" opacity="0.72" filter="url(#cGlow)"/>
      {''.join(items)}
      <line x1="{pad_l}" y1="{ly_cur:.1f}" x2="{width - pad_r}" y2="{ly_cur:.1f}" stroke="{cur_col}" stroke-width="1.6" stroke-dasharray="6 4"/>
      <rect x="{width - pad_r + 6}" y="{ly_cur - 14:.1f}" width="90" height="28" rx="7" fill="{cur_col}"/>
      <text x="{width - pad_r + 51}" y="{ly_cur + 5:.1f}" fill="#fff" font-size="13.5" font-weight="800" text-anchor="middle" direction="ltr">{fmt(last_c)}</text>
      <rect x="{max(pad_l, min(width - pad_r - 92, hi_x - 42)):.1f}" y="{max(2, py(hi) - 24):.1f}" width="84" height="20" rx="5" fill="rgba(244,63,94,0.88)"/>
      <text x="{max(pad_l + 42, min(width - pad_r - 50, hi_x)):.1f}" y="{max(16, py(hi) - 10):.1f}" fill="#fff" font-size="11.5" font-weight="800" text-anchor="middle" direction="ltr">{fmt(hi)}</text>
      <rect x="{max(pad_l, min(width - pad_r - 92, lo_x - 42)):.1f}" y="{min(height - 54, py(lo) + 6):.1f}" width="84" height="20" rx="5" fill="rgba(16,185,129,0.88)"/>
      <text x="{max(pad_l + 42, min(width - pad_r - 50, lo_x)):.1f}" y="{min(height - 40, py(lo) + 20):.1f}" fill="#052e16" font-size="11.5" font-weight="800" text-anchor="middle" direction="ltr">{fmt(lo)}</text>
    </svg>
    """


def _render_html(data: dict[str, Any], mode: str = "square") -> str:
    is_tiktok = mode == "tiktok"
    w, h = (1080, 1920) if is_tiktok else (1920, 1080)
    bg_uri = _load_bg_data_uri()
    bg_css = (
        f"background: #040812 url('{bg_uri}') center top / cover no-repeat;"
        if bg_uri
        else "background: radial-gradient(circle at 18% 12%, rgba(245,158,11,0.28), transparent 36%), radial-gradient(circle at 82% 16%, rgba(14,165,233,0.25), transparent 40%), #040812;"
    )

    px = data["btc_price"]
    chg = data["btc_chg_24h"]
    mcap_t = data["mcap_t"]
    vol_b = data["vol_b"]
    mcap_chg = data["mcap_chg"]
    fng_val, fng_label = data["fng_val"], data["fng_label"]
    oi_b = data["oi_b"]
    fn_pct = data["funding_pct"]
    top_ls = data["top_ls"]
    taker = data["taker_ratio"]
    st_b = data["stable_mcap_b"]
    st_24_m = data["stable_24h_m"]
    tvl_b = data["total_tvl_b"]
    fee = data["btc_fee_sat"]
    hi_lvl = data["hi_lvl"]
    lo_lvl = data["lo_lvl"]
    closes = [c["c"] for c in data["candles"][-16:]]

    long_pct = (top_ls / (1.0 + top_ls) * 100.0) if top_ls > 0 else 50.0
    short_pct = max(0.0, 100.0 - long_pct)

    if chg <= -2.2:
        headline_pre, headline_accent, sub_badge, state_col = "السوق في مرحلة", "ضغط بيعي", "خوف شديد — وتأكيد الانعكاس غير واضح حتى الآن", "#ff4d6d"
    elif chg >= 2.2:
        headline_pre, headline_accent, sub_badge, state_col = "السوق في مرحلة", "زخم صاعد", "تدفقات إيجابية — راقب استقرار العقود المفتوحة", "#10b981"
    else:
        headline_pre, headline_accent, sub_badge, state_col = "السوق في حركة", "عرضية حذرة", "انتظار كسر واضح مع حجم تداول حقيقي", "#facc15"

    chg_col = "#34d399" if chg >= 0 else "#ff4d6d"
    mcap_col = "#34d399" if mcap_chg >= 0 else "#ff4d6d"
    fn_col = "#ff4d6d" if fn_pct < 0 else ("#facc15" if abs(fn_pct) >= 0.01 else "#34d399")
    st_col = "#34d399" if st_24_m >= 0 else "#ff4d6d"
    flow_txt = "بيعي" if chg < -1.0 or taker < 0.96 else ("شرائي" if chg > 1.0 and taker > 1.04 else "متوازن")
    flow_col = "#ff4d6d" if flow_txt == "بيعي" else ("#34d399" if flow_txt == "شرائي" else "#facc15")

    mcap_html = f"${mcap_t:.2f}T" if mcap_t > 0 else "—"
    vol_html = f"${vol_b:.1f}B" if vol_b > 0 else "—"
    mcap_chg_html = f"{mcap_chg:+.2f}%" if mcap_t > 0 else "بيانات حية"

    decision_title = "قراءة البيانات" if is_tiktok else "قرارنا الآن"
    decision_main = "متابعة فقط" if is_tiktok else "NO TRADE"
    decision_sub = "التقرير الكامل في تليجرام — الرابط في البايو" if is_tiktok else "انتظار التأكيد أفضل من المخاطرة"
    dec_glow = "rgba(250,204,21,0.45)" if is_tiktok else "rgba(244,63,94,0.6)"
    dec_bg = (
        "linear-gradient(145deg, rgba(250,204,21,0.28), rgba(161,98,7,0.18))"
        if is_tiktok
        else "linear-gradient(145deg, rgba(225,29,72,0.52), rgba(76,5,25,0.72))"
    )
    dec_fg = "#fde047" if is_tiktok else "#ffffff"

    now_sa = datetime.now(SA_TZ).strftime("%Y-%m-%d  •  %H:%M")
    candles_svg = _build_candles_svg(data["candles"], width=780 if not is_tiktok else 940, height=278 if not is_tiktok else 320)
    gauge_svg = _build_fng_gauge_svg(fng_val)
    spark_price = _sparkline(closes, chg_col, width=104, height=30)

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8"/>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Cairo:wght@600;700;800;900&display=swap" rel="stylesheet">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {w}px; height: {h}px; overflow: hidden;
    font-family: "Cairo", "Segoe UI", "Tahoma", sans-serif;
    color: #f8fafc;
    {bg_css}
  }}
  /* Keep top 32% lightly shaded so the golden BTC coin & globe shine clearly */
  .overlay {{
    width: 100%; height: 100%;
    padding: {"28px 34px" if is_tiktok else "20px 34px 16px"};
    display: flex; flex-direction: column; justify-content: space-between; gap: {"18px" if is_tiktok else "12px"};
    background: linear-gradient(180deg, rgba(4,8,18,0.12) 0%, rgba(4,8,18,0.34) 24%, rgba(4,8,18,0.78) 44%, rgba(4,8,18,0.92) 100%);
  }}
  .ltr {{ direction: ltr; unicode-bidi: isolate; display: inline-block; }}
  .glass {{
    background: linear-gradient(160deg, rgba(16,26,48,0.74), rgba(7,12,26,0.86));
    backdrop-filter: blur(14px);
    border: 1px solid rgba(56,189,248,0.28);
    border-radius: 18px;
    box-shadow: 0 12px 30px rgba(0,0,0,0.48), inset 0 1px 0 rgba(255,255,255,0.1);
  }}
  .glass-amber {{ border-color: rgba(250,204,21,0.42); box-shadow: 0 12px 30px rgba(0,0,0,0.48), 0 0 24px rgba(250,204,21,0.08), inset 0 1px 0 rgba(254,240,138,0.18); }}
  .glass-red {{ border-color: rgba(251,113,133,0.45); box-shadow: 0 12px 30px rgba(0,0,0,0.48), 0 0 24px rgba(244,63,94,0.12), inset 0 1px 0 rgba(254,205,211,0.18); }}
  .glass-green {{ border-color: rgba(52,211,153,0.42); box-shadow: 0 12px 30px rgba(0,0,0,0.48), 0 0 24px rgba(16,185,129,0.12), inset 0 1px 0 rgba(167,243,208,0.18); }}

  /* Hero Header: leave left coin area breathing */
  .top-bar {{
    display: flex; align-items: center; justify-content: space-between;
    padding: 0 4px;
  }}
  .brand-pill {{
    display: inline-flex; align-items: center; gap: 10px;
    padding: 6px 18px; border-radius: 999px;
    background: rgba(6,11,24,0.68); border: 1.5px solid rgba(250,204,21,0.58);
    color: #fde047; font-size: 18px; font-weight: 800;
    box-shadow: 0 0 20px rgba(250,204,21,0.18);
  }}
  .ts-pill {{
    padding: 6px 16px; border-radius: 12px;
    background: rgba(6,11,24,0.68); border: 1px solid rgba(56,189,248,0.38);
    color: #e2e8f0; font-size: 16px; font-weight: 700;
  }}
  .hero-band {{
    display: flex; flex-direction: column; align-items: {"center" if is_tiktok else "flex-start"};
    justify-content: flex-end; min-height: {"120px" if is_tiktok else "148px"};
    padding: 0 8px 4px;
    text-align: {"center" if is_tiktok else "right"};
  }}
  .hero-title {{
    font-size: {"56px" if is_tiktok else "62px"}; font-weight: 900; line-height: 1.08;
    text-shadow: 0 6px 28px rgba(0,0,0,0.85);
  }}
  .hero-title span {{
    color: {state_col};
    text-shadow: 0 0 26px {state_col}88, 0 6px 24px rgba(0,0,0,0.85);
  }}
  .hero-ribbon {{
    margin-top: 8px; padding: 6px 24px; border-radius: 12px;
    background: linear-gradient(90deg, #f59e0b, #facc15);
    color: #0b1120; font-size: 21px; font-weight: 900;
    box-shadow: 0 8px 26px rgba(250,204,21,0.3);
  }}

  /* KPI Strip */
  .kpi-row {{
    display: grid;
    grid-template-columns: {"repeat(2, 1fr)" if is_tiktok else "1.1fr 1fr 1fr 0.95fr"};
    gap: 14px;
  }}
  .kpi {{ padding: 12px 18px; display: flex; flex-direction: column; justify-content: center; align-items: center; gap: 2px; text-align: center; }}
  .kpi-head {{ display: inline-flex; align-items: center; gap: 8px; color: #cbd5e1; font-size: 16px; font-weight: 700; }}
  .kpi-val {{ font-size: 38px; font-weight: 900; color: #fff; line-height: 1.08; text-shadow: 0 2px 14px rgba(0,0,0,0.5); }}
  .kpi-sub {{ display: inline-flex; align-items: center; gap: 8px; font-size: 16px; font-weight: 800; }}
  .gauge-svg {{ width: 152px; height: 80px; }}
  .gauge-val {{ font-size: 30px; font-weight: 900; margin-top: -12px; line-height: 1; }}
  .gauge-badge {{
    margin-top: 3px; padding: 2px 14px; border-radius: 999px; font-size: 13px; font-weight: 800;
    background: rgba(244,63,94,0.28); border: 1px solid rgba(251,113,133,0.6); color: #fecdd3;
  }}

  /* Middle Row */
  .mid-row {{
    display: grid;
    grid-template-columns: {"1fr" if is_tiktok else "1.62fr 1.05fr 0.92fr"};
    gap: 14px; flex: 1; min-height: 0;
  }}
  .panel {{ padding: 14px 18px; display: flex; flex-direction: column; gap: 10px; }}
  .panel-hd {{
    display: flex; align-items: center; justify-content: space-between;
    font-size: 19px; font-weight: 800; color: #f1f5f9;
    padding-bottom: 6px; border-bottom: 1px solid rgba(148,163,184,0.16);
  }}
  .panel-hd-title {{ display: inline-flex; align-items: center; gap: 8px; }}
  .chg-pill {{
    padding: 3px 14px; border-radius: 10px; font-size: 18px; font-weight: 900;
    background: {"rgba(16,185,129,0.22)" if chg >= 0 else "rgba(244,63,94,0.28)"};
    border: 1.5px solid {chg_col}; color: {chg_col};
    box-shadow: 0 0 14px {chg_col}44;
  }}
  .chart-svg {{ width: 100%; height: auto; flex: 1; }}

  .split-wrap {{ display: flex; flex-direction: column; justify-content: center; gap: 14px; flex: 1; }}
  .split-bar {{
    height: 52px; border-radius: 14px; overflow: hidden; display: flex;
    border: 1.5px solid rgba(255,255,255,0.22); font-size: 25px; font-weight: 900;
    box-shadow: 0 8px 22px rgba(0,0,0,0.4);
  }}
  .split-long {{
    width: {long_pct:.1f}%;
    background: linear-gradient(90deg, #059669, #22c55e);
    display: flex; align-items: center; justify-content: center; color: #052e16;
  }}
  .split-short {{
    width: {short_pct:.1f}%;
    background: linear-gradient(90deg, #ef4444, #e11d48);
    display: flex; align-items: center; justify-content: center; color: #fff;
  }}
  .split-labels {{ display: flex; justify-content: space-between; font-size: 17px; font-weight: 800; }}
  .ratio-box {{
    text-align: center; padding: 10px; border-radius: 14px;
    background: rgba(15,23,42,0.82); border: 1px solid rgba(56,189,248,0.34);
  }}
  .ratio-num {{ font-size: 40px; font-weight: 900; color: #fde047; line-height: 1.08; }}

  .metric-list {{ display: flex; flex-direction: column; gap: 8px; justify-content: center; flex: 1; }}
  .metric-item {{
    display: flex; align-items: center; justify-content: space-between;
    padding: 9px 14px; border-radius: 12px;
    background: linear-gradient(90deg, rgba(30,41,59,0.72), rgba(15,23,42,0.62));
    border: 1px solid rgba(148,163,184,0.18);
  }}
  .mk {{ color: #cbd5e1; font-size: 15px; font-weight: 700; }}
  .mv {{ font-size: 20px; font-weight: 900; color: #fff; }}

  /* Bottom Decision Row */
  .bot-row {{
    display: grid;
    grid-template-columns: {"1fr" if is_tiktok else "1.08fr 1.66fr 0.86fr"};
    gap: 14px;
  }}
  .take-list {{ list-style: none; display: flex; flex-direction: column; gap: 6px; justify-content: center; flex: 1; font-size: 15px; font-weight: 700; color: #e2e8f0; }}
  .take-list li {{ display: flex; align-items: center; gap: 8px; }}
  .dot-ok {{ width: 10px; height: 10px; border-radius: 50%; background: #34d399; flex-shrink: 0; box-shadow: 0 0 8px #34d399; }}
  .sc-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; flex: 1; }}
  .sc-card {{
    padding: 10px; border-radius: 14px; text-align: center;
    display: flex; flex-direction: column; justify-content: center; gap: 4px;
  }}
  .sc-bear {{ background: linear-gradient(160deg, rgba(190,18,60,0.34), rgba(76,5,25,0.45)); border: 1.5px solid rgba(251,113,133,0.6); }}
  .sc-flat {{ background: linear-gradient(160deg, rgba(14,165,233,0.28), rgba(12,74,110,0.38)); border: 1.5px solid rgba(56,189,248,0.6); }}
  .sc-bull {{ background: linear-gradient(160deg, rgba(16,185,129,0.28), rgba(6,78,59,0.38)); border: 1.5px solid rgba(52,211,153,0.6); }}
  .sc-head {{ font-size: 19px; font-weight: 900; }}
  .sc-cond {{ font-size: 13.5px; color: #f1f5f9; font-weight: 600; line-height: 1.3; }}

  .decision-box {{
    padding: 14px; border-radius: 18px; text-align: center;
    display: flex; flex-direction: column; justify-content: center; align-items: center; gap: 4px;
    background: {dec_bg}; border: 2px solid {dec_glow};
    box-shadow: 0 0 30px {dec_glow}, inset 0 1px 0 rgba(255,255,255,0.22);
  }}
  .dec-lbl {{ font-size: 16px; color: #fde68a; font-weight: 800; display: inline-flex; align-items: center; gap: 6px; }}
  .dec-main {{ font-size: {"38px" if not is_tiktok else "34px"}; font-weight: 900; color: {dec_fg}; letter-spacing: 1px; line-height: 1.08; text-shadow: 0 4px 16px rgba(0,0,0,0.5); }}
  .dec-sub {{ font-size: 14px; color: #f8fafc; font-weight: 700; opacity: 0.92; }}

  .footer {{
    display: flex; align-items: center; justify-content: space-between;
    padding-top: 6px; border-top: 1px solid rgba(148,163,184,0.2);
    font-size: 14px; color: #94a3b8; font-weight: 700;
  }}
  .footer-brand {{ color: #fde047; font-weight: 900; }}
</style>
</head>
<body>
<div class="overlay">
  <div class="top-bar">
    <div class="brand-pill">3LAA G  •  CRYPTO MARKET INTELLIGENCE</div>
    <div class="ts-pill ltr">{html.escape(now_sa)}  KSA</div>
  </div>

  <div class="hero-band">
    <div class="hero-title">{html.escape(headline_pre)} <span>{html.escape(headline_accent)}</span></div>
    <div class="hero-ribbon">{html.escape(sub_badge)}</div>
  </div>

  <div class="kpi-row">
    <div class="glass glass-red kpi">
      <div class="kpi-head">مؤشر الخوف والطمع</div>
      {gauge_svg}
      <div class="gauge-val ltr">{fng_val}/100</div>
      <div class="gauge-badge">{html.escape(fng_label)}</div>
    </div>
    <div class="glass kpi">
      <div class="kpi-head">{_icon("mcap", "#38bdf8", 18)} القيمة السوقية الكلية</div>
      <div class="kpi-val ltr">{mcap_html}</div>
      <div class="kpi-sub ltr" style="color:{mcap_col}">{mcap_chg_html}</div>
    </div>
    <div class="glass glass-amber kpi">
      <div class="kpi-head">{_icon("vol", "#facc15", 18)} حجم التداول 24 ساعة</div>
      <div class="kpi-val ltr">{vol_html}</div>
      <div class="kpi-sub">{spark_price}</div>
    </div>
    <div class="glass kpi">
      <div class="kpi-head">{_icon("flow", flow_col, 18)} اتجاه التدفقات اللحظي</div>
      <div class="kpi-val" style="color:{flow_col}">{flow_txt}</div>
      <div class="kpi-sub ltr" style="color:#e2e8f0">Taker: {taker:.2f}</div>
    </div>
  </div>

  <div class="mid-row">
    <div class="glass panel">
      <div class="panel-hd">
        <span class="panel-hd-title">{_icon("chart", "#38bdf8", 20)} أداء بيتكوين (36 شمعة)</span>
        <span class="chg-pill ltr">${px:,.0f} ({chg:+.2f}%)</span>
      </div>
      {candles_svg}
    </div>

    <div class="glass glass-green panel">
      <div class="panel-hd">
        <span class="panel-hd-title">{_icon("users", "#34d399", 20)} تمركز المتداولين (BTC)</span>
      </div>
      <div class="split-wrap">
        <div class="split-bar ltr">
          <div class="split-long">{long_pct:.1f}%</div>
          <div class="split-short">{short_pct:.1f}%</div>
        </div>
        <div class="split-labels">
          <span style="color:#34d399">شراء LONG</span>
          <span style="color:#fb7185">بيع SHORT</span>
        </div>
        <div class="ratio-box">
          <div class="mk">نسبة كبار المتداولين Long / Short</div>
          <div class="ratio-num ltr">{top_ls:.2f}x</div>
        </div>
      </div>
    </div>

    <div class="glass panel">
      <div class="panel-hd">
        <span class="panel-hd-title">{_icon("drop", "#38bdf8", 20)} السيولة والأون-تشين</span>
      </div>
      <div class="metric-list">
        <div class="metric-item"><span class="mk">العقود المفتوحة OI</span><span class="mv ltr">${oi_b:.2f}B</span></div>
        <div class="metric-item"><span class="mk">معدل التمويل</span><span class="mv ltr" style="color:{fn_col}">{fn_pct:+.4f}%</span></div>
        <div class="metric-item"><span class="mk">العملات المستقرة</span><span class="mv ltr" style="color:{st_col}">${st_b:.2f}B</span></div>
        <div class="metric-item"><span class="mk">تغير المستقرات 24س</span><span class="mv ltr" style="color:{st_col}">{st_24_m:+,.1f}M</span></div>
        <div class="metric-item"><span class="mk">DeFi TVL / الرسوم</span><span class="mv ltr">${tvl_b:.2f}B • {fee}sat</span></div>
      </div>
    </div>
  </div>

  <div class="bot-row">
    <div class="glass glass-amber panel">
      <div class="panel-hd"><span class="panel-hd-title">{_icon("bulb", "#facc15", 20)} أهم الرؤى</span></div>
      <ul class="take-list">
        <li><span class="dot-ok"></span><span>تمركز الكبار عند <span class="ltr">{top_ls:.2f}x</span> يحدد موضع الزحام.</span></li>
        <li><span class="dot-ok"></span><span>التمويل عند <span class="ltr">{fn_pct:+.4f}%</span> يكشف حرارة الرافعة.</span></li>
        <li><span class="dot-ok"></span><span>راقب التفاعل بين <span class="ltr">${lo_lvl:,.0f}</span> و <span class="ltr">${hi_lvl:,.0f}</span>.</span></li>
      </ul>
    </div>

    <div class="glass panel">
      <div class="panel-hd"><span class="panel-hd-title">{_icon("target", "#fb7185", 20)} السيناريوهات القادمة</span></div>
      <div class="sc-grid">
        <div class="sc-card sc-bear">
          <div class="sc-head" style="color:#fda4af">استمرار الهبوط</div>
          <div class="sc-cond">كسر واضح أسفل <span class="ltr">${lo_lvl:,.0f}</span> قد يسرّع التصفيات.</div>
        </div>
        <div class="sc-card sc-flat">
          <div class="sc-head" style="color:#7dd3fc">تذبذب عرضي</div>
          <div class="sc-cond">حركة محصورة بين <span class="ltr">${lo_lvl:,.0f}</span> و <span class="ltr">${hi_lvl:,.0f}</span>.</div>
        </div>
        <div class="sc-card sc-bull">
          <div class="sc-head" style="color:#6ee7b7">انعكاس صاعد</div>
          <div class="sc-cond">استقرار أعلى <span class="ltr">${hi_lvl:,.0f}</span> مع تحسن التدفقات.</div>
        </div>
      </div>
    </div>

    <div class="decision-box">
      <div class="dec-lbl">{_icon("shield", "#fde047", 18)} {html.escape(decision_title)}</div>
      <div class="dec-main ltr">{html.escape(decision_main)}</div>
      <div class="dec-sub">{html.escape(decision_sub)}</div>
    </div>
  </div>

  <div class="footer">
    <div class="footer-brand ltr">3LAA G  |  Market Intelligence</div>
    <div>قراءة تحليلية للبيانات فقط وليست توصية استثمارية</div>
    <div class="ltr">#BTC  #OnChain  #Crypto</div>
  </div>
</div>
</body>
</html>
"""


def collect_live_data(symbol: str = "BTCUSDT") -> dict[str, Any]:
    snap: dict[str, Any] = {}
    try:
        from app.engines.onchain_engine import fetch_onchain_snapshot
        snap = fetch_onchain_snapshot(symbol) or {}
    except Exception:
        pass

    candles = _fetch_klines(symbol, "1h", 36)
    fng_val, fng_label = _fetch_fear_greed()
    glob = _fetch_global_market()

    last_c = candles[-1]["c"] if candles else 0.0
    hi_lvl = max((c["h"] for c in candles), default=last_c)
    lo_lvl = min((c["l"] for c in candles), default=last_c)
    px = float(snap.get("btc_price") or last_c)
    chg = float(snap.get("btc_chg_24h") or ((candles[-1]["c"] - candles[0]["o"]) / candles[0]["o"] * 100.0 if candles else 0.0))

    return {
        "btc_price": px,
        "btc_chg_24h": chg,
        "oi_b": float(snap.get("oi_b") or 0.0),
        "funding_pct": float(snap.get("funding_pct") or 0.0),
        "top_ls": float(snap.get("top_ls") or 1.0),
        "taker_ratio": float(snap.get("taker_ratio") or 1.0),
        "stable_mcap_b": float(snap.get("stable_mcap_b") or 0.0),
        "stable_24h_m": float(snap.get("stable_24h_m") or 0.0),
        "total_tvl_b": float(snap.get("total_tvl_b") or 0.0),
        "btc_fee_sat": int(snap.get("btc_fee_sat") or 1),
        "fng_val": fng_val,
        "fng_label": fng_label,
        "mcap_t": glob["mcap_t"],
        "vol_b": glob["vol_b"],
        "mcap_chg": glob["chg_24h"],
        "candles": candles,
        "hi_lvl": hi_lvl,
        "lo_lvl": lo_lvl,
    }


def generate_market_report_card(symbol: str = "BTCUSDT", mode: str = "square") -> Path:
    """Render a crisp 1920x1080 (square) or 1080x1920 (tiktok) PNG via Edge Headless."""
    data = collect_live_data(symbol)
    html_doc = _render_html(data, mode=mode)
    browser = _find_browser()
    w, h = (1080, 1920) if mode == "tiktok" else (1920, 1080)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_png = OUT_DIR / f"market_card_{mode}_{symbol}_{stamp}.png"

    with tempfile.TemporaryDirectory() as td:
        hp = Path(td) / "report.html"
        hp.write_text(html_doc, encoding="utf-8")
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                f"--window-size={w},{h}",
                "--force-device-scale-factor=1",
                "--virtual-time-budget=3500",
                f"--screenshot={out_png.resolve()}",
                hp.resolve().as_uri(),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return out_png


if __name__ == "__main__":
    p_sq = generate_market_report_card("BTCUSDT", mode="square")
    print("OK CARD (16:9):", p_sq)