from __future__ import annotations
import io, os
from datetime import datetime, UTC
from typing import Any
from PIL import Image, ImageDraw, ImageFont

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    def _ar(t: str, lang: str = "ar") -> str:
        if lang != "ar" or not t: return t
        if not any("\u0600" <= c <= "\u06ff" for c in t): return t
        return get_display(arabic_reshaper.reshape(t))
except Exception:
    def _ar(t: str, lang: str = "ar") -> str: return t

_FC: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}
def _ft(sz: int, b: bool = False):
    k = (sz, b)
    if k in _FC: return _FC[k]
    ps = (["C:/Windows/Fonts/tahomabd.ttf", "C:/Windows/Fonts/segoeuib.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"] if b
          else ["C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"])
    for p in ps:
        if os.path.exists(p):
            try:
                _FC[k] = ImageFont.truetype(p, sz); return _FC[k]
            except Exception: pass
    _FC[k] = ImageFont.load_default(); return _FC[k]

def _fp(p: float | None) -> str:
    if p is None: return "-"
    p = float(p)
    return f"${p:,.0f}" if p >= 1000 else (f"${p:,.2f}" if p >= 1 else (f"${p:.4f}" if p >= 0.0001 else f"${p:.6f}"))

def _rt(d: ImageDraw.ImageDraw, rx: int, y: int, t: str, f, fill: str):
    d.text((rx - d.textbbox((0, 0), t, font=f)[2], y), t, fill=fill, font=f)

def _btc_icon(d: ImageDraw.ImageDraw, cx: int, cy: int):
    # Clean vector B with top/bottom stems inside gold coin
    d.line((cx - 4, cy - 17, cx - 4, cy + 17), fill="#fff", width=3)
    d.line((cx + 3, cy - 17, cx + 3, cy + 17), fill="#fff", width=3)
    d.line((cx - 9, cy - 12, cx + 5, cy - 12), fill="#fff", width=3)
    d.line((cx - 9, cy, cx + 6, cy), fill="#fff", width=3)
    d.line((cx - 9, cy + 12, cx + 6, cy + 12), fill="#fff", width=3)
    d.arc((cx - 2, cy - 12, cx + 11, cy), 270, 90, fill="#fff", width=3)
    d.arc((cx - 2, cy, cx + 12, cy + 12), 270, 90, fill="#fff", width=3)

def _warn_tri(d: ImageDraw.ImageDraw, cx: int, cy: int, col: str = "#0f172a"):
    d.polygon([(cx, cy - 10), (cx - 11, cy + 9), (cx + 11, cy + 9)], fill=col)
    d.line((cx, cy - 4, cx, cy + 3), fill="#f59e0b", width=2)
    d.ellipse((cx - 1, cy + 5, cx + 1, cy + 7), fill="#f59e0b")

def _bulb(d: ImageDraw.ImageDraw, cx: int, cy: int, col: str = "#facc15"):
    d.ellipse((cx - 8, cy - 10, cx + 8, cy + 6), fill=col)
    d.rectangle((cx - 4, cy + 5, cx + 4, cy + 10), fill="#eab308")
    d.line((cx - 3, cy + 12, cx + 3, cy + 12), fill="#94a3b8", width=2)

CN_A = {"BTC": "بيتكوين", "ETH": "إيثريوم", "SOL": "سولانا", "BNB": "بي إن بي", "XRP": "ريبل", "DOGE": "دوجكوين", "ADA": "كاردانو"}
CN_E = {"BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana", "BNB": "BNB", "XRP": "XRP", "DOGE": "Dogecoin", "ADA": "Cardano"}
CC = {"BTC": "#f7931a", "ETH": "#627eea", "SOL": "#14f195", "BNB": "#f3ba2f", "XRP": "#23292f", "DOGE": "#c2a633"}
MA = {1: "يناير", 2: "فبراير", 3: "مارس", 4: "أبريل", 5: "مايو", 6: "يونيو", 7: "يوليو", 8: "أغسطس", 9: "سبتمبر", 10: "أكتوبر", 11: "نوفمبر", 12: "ديسمبر"}
ME = {1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun", 7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec"}

def render_pro_cover(report: dict[str, Any], lm: dict[str, Any] | None = None, lang: str = "ar") -> bytes:
    lm = lm or report.get("liquidation_map") or {}
    lg = "en" if str(lang).lower().startswith("en") else "ar"
    W, H = 1600, 900
    img = Image.new("RGBA", (W, H), "#070d19")
    d = ImageDraw.Draw(img)
    for x in range(0, W, 64): d.line((x, 0, x, H), fill=(22, 36, 62, 70), width=1)
    for y in range(0, H, 64): d.line((0, y, W, y), fill=(22, 36, 62, 70), width=1)

    sym = str(report.get("symbol") or "BTCUSDT").upper()
    base = sym.removesuffix("USDT")
    iv = str(report.get("interval") or "4h").upper()
    cs = (report.get("candles") or [])[-64:]
    lp = float(report.get("last_price") or (cs[-1]["close"] if cs else 0.0))
    tr = str(report.get("trend") or "neutral").lower()
    chg = ((lp - float(cs[0]["open"])) / max(float(cs[0]["open"]), 1e-9) * 100) if cs else 0.0
    if cs and len(cs) >= 7:
        c24 = cs[-7] if iv == "4H" else (cs[-25] if len(cs) >= 25 else cs[0])
        chg = (lp - float(c24["open"])) / max(float(c24["open"]), 1e-9) * 100

    # Header (y=0..96)
    d.rectangle((0, 0, W, 94), fill=(9, 17, 32, 248))
    d.ellipse((20, 14, 86, 80), fill=CC.get(base, "#38bdf8"), outline="#fde047" if base == "BTC" else None, width=2)
    if base == "BTC":
        _btc_icon(d, 53, 47)
    else:
        d.text((53, 47), base[:3], fill="#fff", font=_ft(22, True), anchor="mm")
    d.text((102, 22), f"{base}/USDT", fill="#f8fafc", font=_ft(42, True))
    d.text((352, 24), f"|  {_ar(CN_A.get(base, base) if lg == 'ar' else CN_E.get(base, base), lg)}", fill="#e2e8f0", font=_ft(34, True))

    d.rounded_rectangle((730, 12, 995, 84), radius=10, fill=(15, 28, 52, 225), outline=(56, 189, 248, 95))
    d.text((862, 28), _ar("السعر الحالي" if lg == "ar" else "Current Price", lg), fill="#94a3b8", font=_ft(17, True), anchor="mm")
    d.text((862, 61), _fp(lp), fill="#f8fafc", font=_ft(32, True), anchor="mm")

    d.rounded_rectangle((1008, 12, 1248, 84), radius=10, fill=(15, 28, 52, 225), outline=(56, 189, 248, 95))
    d.text((1128, 28), _ar("التغير 24س" if lg == "ar" else "24h Change", lg), fill="#94a3b8", font=_ft(17, True), anchor="mm")
    cc = "#22c55e" if chg >= 0 else "#ef4444"
    d.text((1118, 61), f"{chg:+.2f}%", fill=cc, font=_ft(31, True), anchor="mm")
    tx = 1212
    d.polygon([(tx, 54), (tx - 7, 67), (tx + 7, 67)] if chg >= 0 else [(tx, 68), (tx - 7, 55), (tx + 7, 55)], fill=cc)

    nw = datetime.now(UTC)
    ds = f"{nw.day} {MA[nw.month]} {nw.year}" if lg == "ar" else f"{nw.day} {ME[nw.month]} {nw.year}"
    d.rounded_rectangle((1262, 12, 1578, 84), radius=10, fill=(15, 28, 52, 225), outline=(56, 189, 248, 95))
    d.rounded_rectangle((1534, 34, 1560, 60), radius=4, outline="#94a3b8", width=2)
    d.line((1534, 42, 1560, 42), fill="#94a3b8", width=2)
    d.text((1404, 48), _ar(ds, lg), fill="#e2e8f0", font=_ft(23, True), anchor="mm")
    d.line((20, 96, 1580, 96), fill="#eab308", width=2)

    # Strict level filtering: Resistances > lp * 1.001, Supports < lp * 0.999
    ind = report.get("indicators") or {}; lv = report.get("levels") or {}
    sup_raw = float(lv["support"]) if lv.get("support") else None
    res_raw = float(lv["resistance"]) if lv.get("resistance") else None
    awp_raw = float(lm["ask_wall_price"]) if lm.get("ask_wall_price") else None
    bwp_raw = float(lm["bid_wall_price"]) if lm.get("bid_wall_price") else None
    slq_raw = float(lm["short_liq_25x"]) if lm.get("short_liq_25x") else None
    llq_raw = float(lm["long_liq_25x"]) if lm.get("long_liq_25x") else None

    res_list = sorted({round(v, 6) for v in (res_raw, awp_raw, slq_raw) if v and v > lp * 1.001})[:3]
    if not res_list:
        res_list = [round(lp * 1.015, 2), round(lp * 1.03, 2)]
    sup_list = sorted({round(v, 6) for v in (sup_raw, bwp_raw, llq_raw) if v and v < lp * 0.999}, reverse=True)[:3]
    if not sup_list:
        sup_list = [round(lp * 0.985, 2), round(lp * 0.97, 2)]
    r_main, s_main = res_list[0], sup_list[0]

    # Chart Panel (x=20..1120, y=108..532)
    CX0, CY0, CX1, CY1 = 20, 108, 1120, 532
    PX1 = CX1 - 92
    d.rounded_rectangle((CX0, CY0, CX1, CY1), radius=12, fill=(10, 18, 34, 242), outline=(56, 189, 248, 75))
    if cs:
        em = (ind.get("ema20") or [])[-len(cs):]
        hi = max(float(c["high"]) for c in cs); lo = min(float(c["low"]) for c in cs)
        for v in em:
            if v is not None: hi = max(hi, float(v)); lo = min(lo, float(v))
        for z in (r_main, s_main):
            if z and lo * 0.94 <= z <= hi * 1.06:
                hi = max(hi, z * 1.004); lo = min(lo, z * 0.996)
        pad = max((hi - lo) * 0.14, lp * 0.004)
        hi += pad; lo -= pad
        yp = lambda v: max(CY0 + 10, min(CY1 - 10, int(CY1 - 24 - (float(v) - lo) / max(hi - lo, 1e-9) * (CY1 - CY0 - 62))))
        for i in range(5):
            yv = lo + (hi - lo) * i / 4; yy = yp(yv)
            d.line((CX0 + 12, yy, PX1, yy), fill=(30, 52, 86, 95), width=1)
            d.text((PX1 + 8, yy - 8), _fp(yv).lstrip("$"), fill="#94a3b8", font=_ft(15))

        # Translucent gradient S/R bands on separate overlay
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        n = len(cs); cw = (PX1 - CX0 - 24) / max(n, 1); bw = max(2, int(cw * 0.62))

        def draw_grad_band(val: float, rgb: tuple[int, int, int], x_start: int):
            yc = yp(val)
            if not (CY0 + 26 <= yc <= CY1 - 22): return None
            y0, y1 = yc - 11, yc + 11
            steps = 24
            for s in range(steps):
                sx0 = x_start + int((PX1 - x_start) * s / steps)
                sx1 = x_start + int((PX1 - x_start) * (s + 1) / steps)
                al = int(28 + 88 * (s / steps))
                od.rectangle((sx0, y0, sx1, y1), fill=(rgb[0], rgb[1], rgb[2], al))
            od.line((x_start, y0, PX1, y0), fill=(rgb[0], rgb[1], rgb[2], 165), width=1)
            od.line((x_start, y1, PX1, y1), fill=(rgb[0], rgb[1], rgb[2], 165), width=1)
            return yc

        drawn_y: list[int] = []
        zone_pills: list[tuple[int, int, str, str, tuple[int, int, int]]] = []

        for idx_r, rv in enumerate(res_list[:2]):
            yc = yp(rv)
            if all(abs(yc - py) >= 24 for py in drawn_y):
                xs = CX0 + 130 + idx_r * 160
                res_yc = draw_grad_band(rv, (220, 38, 38), xs)
                if res_yc is not None:
                    drawn_y.append(res_yc)
                    lbl = ("مقاومة وسيولة" if idx_r == 0 else "مقاومة ثانوية") if lg == "ar" else ("Resist & Liq" if idx_r == 0 else "Resist 2")
                    px_c = max(CX0 + 260, PX1 - 210 - idx_r * 180)
                    zone_pills.append((px_c, res_yc - (14 if idx_r == 0 else 0), lbl, _fp(rv), (185, 28, 28)))

        for idx_s, sv in enumerate(sup_list[:2]):
            yc = yp(sv)
            if all(abs(yc - py) >= 24 for py in drawn_y):
                xs = CX0 + 110 + idx_s * 180
                sup_yc = draw_grad_band(sv, (22, 163, 74), xs)
                if sup_yc is not None:
                    drawn_y.append(sup_yc)
                    lbl = ("دعم وسيولة" if idx_s == 0 else "دعم ثانوي") if lg == "ar" else ("Support & Liq" if idx_s == 0 else "Support 2")
                    px_c = min(PX1 - 220, CX0 + 270 + idx_s * 240)
                    zone_pills.append((px_c, sup_yc + (14 if idx_s == 0 else 0), lbl, _fp(sv), (21, 128, 61)))

        img = Image.alpha_composite(img, ov)
        d = ImageDraw.Draw(img)

        # Candles
        for i, c in enumerate(cs):
            x = int(CX0 + 16 + i * cw + cw * 0.5)
            yo, yc_c, yh, yl = yp(c["open"]), yp(c["close"]), yp(c["high"]), yp(c["low"])
            col = "#22c55e" if float(c["close"]) >= float(c["open"]) else "#ef4444"
            d.line((x, yh, x, yl), fill=col, width=1)
            d.rectangle((x - bw // 2, min(yo, yc_c), x + bw // 2, max(yo, yc_c, min(yo, yc_c) + 2)), fill=col)

        # Coral/Red EMA20
        pts = [(int(CX0 + 16 + i * cw + cw * 0.5), yp(v)) for i, v in enumerate(em) if v is not None]
        if len(pts) > 1: d.line(pts, fill="#ef4444", width=2)

        # Current price dashed line + Y-axis badge
        y_now = yp(lp)
        for xx in range(CX0 + 12, PX1, 8): d.line((xx, y_now, xx + 4, y_now), fill="#38bdf8", width=1)
        d.rounded_rectangle((PX1 + 4, y_now - 14, CX1 - 6, y_now + 14), radius=6, fill="#22c55e" if tr == "bullish" else "#dc2626")
        d.text(((PX1 + CX1) // 2, y_now), _fp(lp).lstrip("$"), fill="#fff", font=_ft(16, True), anchor="mm")

        # Zone pills rendered cleanly on top
        for px_c, yc, lbl, pstr, rgb in zone_pills:
            d.rounded_rectangle((px_c - 86, yc - 21, px_c + 86, yc + 21), radius=8, fill=(14, 24, 42, 235), outline=(rgb[0], rgb[1], rgb[2], 230), width=2)
            d.text((px_c, yc - 9), _ar(lbl, lg), fill="#f1f5f9", font=_ft(13, True), anchor="mm")
            d.text((px_c, yc + 10), pstr, fill="#ffffff", font=_ft(15, True), anchor="mm")

    # Trend badge top-left with vector arrow
    tc = "#22c55e" if tr == "bullish" else ("#ef4444" if tr == "bearish" else "#eab308")
    t_txt = (("الاتجاه" if lg == "ar" else "Trend") + f" {iv}: " + ({"bullish": "صاعد" if lg == "ar" else "BULLISH", "bearish": "هابط" if lg == "ar" else "BEARISH"}.get(tr, "محايد" if lg == "ar" else "NEUTRAL")))
    d.rounded_rectangle((CX0 + 14, CY0 + 12, CX0 + 278, CY0 + 48), radius=8, fill=(28, 16, 28, 220) if tr == "bearish" else (14, 34, 28, 220), outline=tc, width=2)
    ax = CX0 + 256
    if tr == "bearish":
        d.line((ax, CY0 + 22, ax, CY0 + 38), fill=tc, width=2)
        d.polygon([(ax, CY0 + 40), (ax - 5, CY0 + 33), (ax + 5, CY0 + 33)], fill=tc)
    elif tr == "bullish":
        d.line((ax, CY0 + 22, ax, CY0 + 38), fill=tc, width=2)
        d.polygon([(ax, CY0 + 20), (ax - 5, CY0 + 27), (ax + 5, CY0 + 27)], fill=tc)
    d.text((CX0 + 132, CY0 + 30), _ar(t_txt, lg), fill=tc, font=_ft(20, True), anchor="mm")

    # RSI Panel (x=20..1120, y=542..646)
    RY0, RY1 = 542, 646
    d.rounded_rectangle((CX0, RY0, CX1, RY1), radius=10, fill=(10, 18, 34, 242), outline=(56, 189, 248, 75))
    rs = (ind.get("rsi14") or [])[-len(cs):] if cs else []
    rsn = float(next((v for v in reversed(rs) if v is not None), 50.0))
    for lv_r in (70, 30):
        yy = int(RY1 - 12 - (lv_r / 100.0) * (RY1 - RY0 - 28))
        for xx in range(CX0 + 14, PX1, 10): d.line((xx, yy, xx + 5, yy), fill=(100, 116, 139, 115), width=1)
        d.text((PX1 + 10, yy - 8), str(lv_r), fill="#94a3b8", font=_ft(15))
    rpts = [(int(CX0 + 16 + i * ((PX1 - CX0 - 24) / max(len(rs), 1)) + 3), int(RY1 - 12 - max(0, min(100, float(v))) / 100.0 * (RY1 - RY0 - 28))) for i, v in enumerate(rs) if v is not None]
    if len(rpts) > 1: d.line(rpts, fill="#a855f7", width=2)
    d.rounded_rectangle((CX0 + 12, RY0 + 8, CX0 + 122, RY0 + 38), radius=7, fill=(30, 41, 59, 235))
    d.text((CX0 + 67, RY0 + 23), f"RSI: {rsn:.0f}", fill="#f8fafc", font=_ft(18, True), anchor="mm")
    rc = "تشبع بيعي" if rsn <= 32 else ("زخم سلبي" if rsn <= 45 else ("تشبع شرائي" if rsn >= 70 else "زخم متوازن"))
    re = "Oversold" if rsn <= 32 else ("Bearish" if rsn <= 45 else ("Overbought" if rsn >= 70 else "Neutral"))
    d.rounded_rectangle((PX1 - 196, RY1 - 44, PX1 - 12, RY1 - 8), radius=8, fill=(24, 24, 62, 235), outline=(129, 140, 248, 175))
    d.text((PX1 - 104, RY1 - 26), _ar(rc if lg == "ar" else re, lg), fill="#c7d2fe", font=_ft(16, True), anchor="mm")

    # Live Orderbook Histogram Panel (x=20..1120, y=656..884)
    OY0, OY1 = 656, 884
    d.rounded_rectangle((CX0, OY0, CX1, OY1), radius=12, fill=(10, 18, 34, 242), outline=(56, 189, 248, 75))
    ob_title = "سيولة دفتر الأوامر الحية — Binance Futures" if lg == "ar" else "Live Orderbook Liquidity — Binance Futures"
    d.text((CX0 + 18, OY0 + 14), _ar(ob_title, lg), fill="#e2e8f0", font=_ft(18, True))
    tls = lm.get("top_ls_ratio"); cvd = lm.get("cvd_12h_pct")
    if tls is not None:
        m_txt = f"Top L/S: {float(tls):.2f}" + (f"   |   CVD 12h: {float(cvd):+.1f}%" if cvd is not None else "")
        _rt(d, CX1 - 24, OY0 + 16, m_txt, _ft(17, True), "#38bdf8")

    d.text((CX0 + 40, OY0 + 76), _ar("سيولة بيع\n(مقاومة)" if lg == "ar" else "Ask Liq\n(Resist)", lg), fill="#f87171", font=_ft(15, True))
    d.text((CX0 + 40, OY0 + 138), _ar("سيولة شراء\n(دعم)" if lg == "ar" else "Bid Liq\n(Support)", lg), fill="#4ade80", font=_ft(15, True))

    raw_bins = lm.get("depth_bins") or []
    OX0, OX1, YMID = CX0 + 146, CX1 - 24, OY0 + 122
    d.line((OX0, YMID, OX1, YMID), fill="#eab308", width=1)
    ob_in_range = bool(raw_bins and not lm.get("ob_stale") and float(raw_bins[0]["p"]) <= lp <= float(raw_bins[-1]["p"]))
    if ob_in_range:
        # Interpolate to 132 dense bars for institutional look without gaps
        target_n = 132
        bins = []
        for k in range(target_n):
            pos = k * (len(raw_bins) - 1) / max(target_n - 1, 1)
            i0 = int(pos); i1 = min(i0 + 1, len(raw_bins) - 1); frac = pos - i0
            p0, b0, a0 = float(raw_bins[i0]["p"]), float(raw_bins[i0].get("b", 0)), float(raw_bins[i0].get("a", 0))
            p1, b1, a1 = float(raw_bins[i1]["p"]), float(raw_bins[i1].get("b", 0)), float(raw_bins[i1].get("a", 0))
            bins.append({"p": p0 + (p1 - p0) * frac, "b": b0 + (b1 - b0) * frac, "a": a0 + (a1 - a0) * frac})

        bw2 = (OX1 - OX0) / len(bins); bb = max((float(x.get("b", 0)) for x in bins), default=1.0) or 1.0
        ba = max((float(x.get("a", 0)) for x in bins), default=1.0) or 1.0; mx = max(bb, ba, 1.0)
        pmin, pmax = float(bins[0]["p"]), float(bins[-1]["p"])
        bar_w = max(3, int(bw2 * 0.78))
        for i, bn in enumerate(bins):
            bx = int(OX0 + i * bw2)
            hb = int(min(float(bn.get("b", 0)) / mx, 1.0) * 66)
            ha = int(min(float(bn.get("a", 0)) / mx, 1.0) * 66)
            if hb > 1:
                d.rectangle((bx, YMID + 2, bx + bar_w, YMID + 2 + hb), fill="#16a34a")
                d.rectangle((bx, YMID + hb, bx + bar_w, YMID + 2 + hb), fill="#4ade80")
            if ha > 1:
                d.rectangle((bx, YMID - 2 - ha, bx + bar_w, YMID - 2), fill="#dc2626")
                d.rectangle((bx, YMID - 2 - ha, bx + bar_w, YMID - ha), fill="#f87171")
            if i in (0, 26, 52, 78, 104):
                d.text((bx, OY1 - 24), _fp(bn["p"]).lstrip("$"), fill="#cbd5e1", font=_ft(14, True))

        # Place price pill at exact transition between bids and asks if lp is outside Futures [pmin, pmax]
        if pmin <= lp <= pmax:
            px_now = int(OX0 + (lp - pmin) / max(pmax - pmin, 1e-9) * (OX1 - OX0))
            pill_val = lp
        else:
            # Find transition index where asks > bids
            trans_i = next((i for i, x in enumerate(bins) if x["a"] > x["b"]), len(bins) // 2)
            px_now = int(OX0 + trans_i * bw2)
            pill_val = float(bins[trans_i]["p"])
        px_now = max(OX0 + 68, min(OX1 - 68, px_now))
        d.rounded_rectangle((px_now - 66, YMID - 16, px_now + 66, YMID + 16), radius=8, fill=(10, 18, 34, 248), outline="#e2e8f0", width=2)
        d.text((px_now, YMID), _fp(pill_val), fill="#f8fafc", font=_ft(18, True), anchor="mm")
    else:
        sync_msg = "دفتر الأوامر قيد المزامنة مع السعر الحالي" if lg == "ar" else "Orderbook syncing with live price"
        d.text(((OX0 + OX1) // 2, YMID), _ar(sync_msg, lg), fill="#94a3b8", font=_ft(17, True), anchor="mm")

    # Right Sidebar (x=1136..1580)
    SX0, SX1 = 1136, 1580
    d.rounded_rectangle((SX0, 108, SX1, 610), radius=12, fill=(10, 18, 34, 245), outline=(56, 189, 248, 85))
    d.rounded_rectangle((SX0, 622, SX1, 866), radius=12, fill=(10, 18, 34, 245), outline=(56, 189, 248, 85))

    if lg == "ar":
        rx = SX1 - 24
        for j, h in enumerate((12, 20, 28)): d.rectangle((rx - 22 + j * 8, 148 - h, rx - 16 + j * 8, 148), fill="#facc15")
        _rt(d, rx - 32, 118, _ar("ملخص التحليل", lg), _ft(26, True), "#facc15")
        d.line((SX0 + 20, 160, SX1 - 20, 160), fill=(148, 163, 184, 90), width=1)
        yc = 178
        d.ellipse((rx - 8, yc + 8, rx, yc + 16), fill="#cbd5e1")
        _rt(d, rx - 16, yc, _ar(f"السعر يتداول عند {_fp(lp)}", lg), _ft(19, True), "#f8fafc"); yc += 28
        _rt(d, rx - 16, yc, _ar(f"الزخم: {rc} (RSI {rsn:.0f})", lg), _ft(16), "#cbd5e1"); yc += 36
        d.ellipse((rx - 12, yc + 6, rx, yc + 18), fill="#ef4444")
        _rt(d, rx - 20, yc, _ar("المقاومات الرئيسية:", lg), _ft(18, True), "#f87171"); yc += 30
        for rv in res_list:
            _rt(d, rx - 28, yc, _fp(rv), _ft(20, True), "#f8fafc"); yc += 28
        yc += 10
        d.ellipse((rx - 12, yc + 6, rx, yc + 18), fill="#22c55e")
        _rt(d, rx - 20, yc, _ar("الدعوم الرئيسية:", lg), _ft(18, True), "#4ade80"); yc += 30
        for sv in sup_list:
            _rt(d, rx - 28, yc, _fp(sv), _ft(20, True), "#f8fafc"); yc += 28
        yc += 10
        d.ellipse((rx - 16, yc + 3, rx, yc + 19), fill="#facc15")
        d.text((rx - 8, yc + 11), "!", fill="#0f172a", font=_ft(13, True), anchor="mm")
        _rt(d, rx - 24, yc, _ar("ملاحظة مهمة:", lg), _ft(18, True), "#facc15"); yc += 28
        _rt(d, rx - 16, yc, _ar(f"اختراق {_fp(r_main)} أو كسر {_fp(s_main)}", lg), _ft(17, True), "#f8fafc")

        # Bottom-right card
        _bulb(d, rx - 12, 650)
        _rt(d, rx - 30, 634, _ar("الخلاصة والتوصية", lg), _ft(24, True), "#facc15")
        tr_ar = "صاعد" if tr == "bullish" else ("هابط" if tr == "bearish" else "عرضي")
        b_lines = [
            f"الاتجاه: {tr_ar} (RSI {rsn:.0f})",
            f"الثبات أعلى {_fp(r_main)} يدعم الصعود",
            f"كسر {_fp(s_main)} يعيد الضغط",
        ]
        for idx, bl in enumerate(b_lines):
            yy = 674 + idx * 36
            d.ellipse((rx - 18, yy + 4, rx, yy + 22), fill="#22c55e")
            d.line((rx - 14, yy + 13, rx - 10, yy + 17), fill="#062814", width=2)
            d.line((rx - 10, yy + 17, rx - 4, yy + 9), fill="#062814", width=2)
            _rt(d, rx - 28, yy, _ar(bl, lg), _ft(17, True), "#f1f5f9")
        d.rounded_rectangle((SX0 + 18, 792, SX1 - 18, 848), radius=10, fill="#f59e0b")
        _warn_tri(d, SX1 - 44, 820)
        d.text(((SX0 + SX1) // 2 - 12, 820), _ar("مراقبة الاختراق قبل اتخاذ القرار", lg), fill="#0f172a", font=_ft(20, True), anchor="mm")
    else:
        lx = SX0 + 24
        for j, h in enumerate((12, 20, 28)): d.rectangle((SX1 - 42 + j * 8, 148 - h, SX1 - 36 + j * 8, 148), fill="#facc15")
        d.text((lx, 118), "Analysis Summary", fill="#facc15", font=_ft(26, True))
        d.line((SX0 + 20, 160, SX1 - 20, 160), fill=(148, 163, 184, 90), width=1)
        yc = 178
        d.ellipse((lx, yc + 8, lx + 8, yc + 16), fill="#cbd5e1")
        d.text((lx + 16, yc), f"Price at {_fp(lp)}", fill="#f8fafc", font=_ft(19, True)); yc += 28
        d.text((lx + 16, yc), f"Momentum: {re} ({rsn:.0f})", fill="#cbd5e1", font=_ft(16)); yc += 36
        d.ellipse((lx, yc + 6, lx + 12, yc + 18), fill="#ef4444")
        d.text((lx + 20, yc), "Key Resistances:", fill="#f87171", font=_ft(18, True)); yc += 30
        for rv in res_list:
            d.text((lx + 28, yc), _fp(rv), fill="#f8fafc", font=_ft(20, True)); yc += 28
        yc += 10
        d.ellipse((lx, yc + 6, lx + 12, yc + 18), fill="#22c55e")
        d.text((lx + 20, yc), "Key Supports:", fill="#4ade80", font=_ft(18, True)); yc += 30
        for sv in sup_list:
            d.text((lx + 28, yc), _fp(sv), fill="#f8fafc", font=_ft(20, True)); yc += 28
        yc += 10
        d.ellipse((lx, yc + 3, lx + 16, yc + 19), fill="#facc15")
        d.text((lx + 8, yc + 11), "!", fill="#0f172a", font=_ft(13, True), anchor="mm")
        d.text((lx + 24, yc), "Key Watch:", fill="#facc15", font=_ft(18, True)); yc += 28
        d.text((lx + 16, yc), f"Watch {_fp(r_main)} / {_fp(s_main)}", fill="#f8fafc", font=_ft(17, True))

        _bulb(d, lx + 12, 650)
        d.text((lx + 30, 634), "Summary & Outlook", fill="#facc15", font=_ft(24, True))
        b_lines = [
            f"Trend: {tr.upper()} (RSI {rsn:.0f})",
            f"Break above {_fp(r_main)} turns bullish",
            f"Break below {_fp(s_main)} adds pressure",
        ]
        for idx, bl in enumerate(b_lines):
            yy = 674 + idx * 36
            d.ellipse((lx, yy + 4, lx + 18, yy + 22), fill="#22c55e")
            d.line((lx + 4, yy + 13, lx + 8, yy + 17), fill="#062814", width=2)
            d.line((lx + 8, yy + 17, lx + 14, yy + 9), fill="#062814", width=2)
            d.text((lx + 28, yy), bl, fill="#f1f5f9", font=_ft(17, True))
        d.rounded_rectangle((SX0 + 18, 792, SX1 - 18, 848), radius=10, fill="#f59e0b")
        _warn_tri(d, SX0 + 42, 820)
        d.text(((SX0 + SX1) // 2 + 12, 820), "Wait for Breakout Confirmation", fill="#0f172a", font=_ft(20, True), anchor="mm")

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
