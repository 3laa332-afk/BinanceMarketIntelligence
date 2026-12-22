"""Generate vertical 1080x1920 TikTok videos for Market Pulse (On-Chain) and Market Analysis.

v2 improvements:
- Snappy TikTok pacing (10-11s loop, smooth reveal spread across the clip, zero long dead freeze)
- Clean BiDi rendering (no flipped Arabic/English colons or '$' symbols)
- Direct price tags inside the 4H candlestick chart (High, Low, and Current price dashed line)
- Pulsing live candle highlight on the latest close

No trade recommendations are included in TikTok videos (analytics + education only).
All outputs go to `data/tiktok_queue/` ready for official TikTok Inbox draft upload.
"""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

import arabic_reshaper
import imageio_ffmpeg
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
FPS = 25
OUT_DIR = Path("data/tiktok_queue")
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _shape(text: str) -> str:
    return get_display(arabic_reshaper.reshape(text)) if text else ""


def _is_ascii(text: str) -> bool:
    return all(ord(ch) < 128 for ch in text)


def _draw_text(
    d: ImageDraw.ImageDraw,
    pos: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    anchor: str = "mm",
) -> None:
    rendered = text if _is_ascii(text) else _shape(text)
    d.text(pos, rendered, font=font, fill=fill, anchor=anchor)


def _font(bold: bool = False) -> str:
    cands = (
        [r"C:\Windows\Fonts\tahomabd.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\segoeuib.ttf"]
        if bold
        else [r"C:\Windows\Fonts\tahoma.ttf", r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf"]
    )
    for p in cands:
        if Path(p).exists():
            return p
    return cands[-1]


def _ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def _backdrop() -> Image.Image:
    base = Image.new("RGB", (W, H), (8, 12, 20))
    d = ImageDraw.Draw(base, "RGBA")
    for y in range(0, H, 4):
        t = y / H
        c = (
            int(8 + 6 * math.sin(t * math.pi)),
            int(12 + 10 * (1.0 - t)),
            int(20 + 18 * (1.0 - abs(t - 0.35))),
        )
        d.rectangle([0, y, W, y + 4], fill=c)
    for gx in range(0, W, 90):
        d.line([(gx, 0), (gx, H)], fill=(255, 255, 255, 8), width=1)
    for gy in range(0, H, 90):
        d.line([(0, gy), (W, gy)], fill=(255, 255, 255, 8), width=1)
    d.ellipse([140, -180, 940, 420], fill=(14, 165, 233, 28))
    d.ellipse([240, 1300, 1080, 2050], fill=(16, 185, 129, 20))
    return base


def _fetch_klines(symbol: str = "BTCUSDT", interval: str = "4h", limit: int = 36) -> list[dict]:
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    with urllib.request.urlopen(url, timeout=8) as r:
        rows = json.loads(r.read().decode("utf-8"))
    return [
        {"o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4])}
        for k in rows
    ]


def _encode_mp4(ffmpeg: str, frames_dir: Path, out_mp4: Path, script: str | None = None) -> None:
    vo = None
    if script:
        try:
            import asyncio, edge_tts
            vo = frames_dir / "voice.mp3"
            async def _gen():
                await edge_tts.Communicate(script, "ar-SA-HamedNeural", rate="+12%").save(str(vo))
            asyncio.run(_gen())
            if not vo.exists() or vo.stat().st_size < 500:
                vo = None
        except Exception as _te:
            print('TTS_ERR:', type(_te).__name__, _te)
            vo = None
    cmd = [ffmpeg, "-y", "-framerate", str(FPS), "-i", str(frames_dir / "f_%04d.jpg")]
    if vo is not None:
        cmd += ["-i", str(vo), "-c:a", "aac", "-b:a", "128k", "-af", "apad", "-shortest"]
    cmd += [
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "22",
        "-movflags", "+faststart", str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _dashed_line(
    d: ImageDraw.ImageDraw,
    x1: int,
    x2: int,
    y: int,
    color: tuple[int, int, int, int],
    dash: int = 12,
    gap: int = 8,
    width: int = 2,
) -> None:
    x = x1
    while x < x2:
        d.line([(x, y), (min(x + dash, x2), y)], fill=color, width=width)
        x += dash + gap


def generate_pulse_video(symbol: str = "BTCUSDT", seconds: int = 10) -> Path:
    """Create a snappy vertical Market Pulse & On-Chain radar video matching the square card."""
    from app.engines.onchain_engine import fetch_onchain_snapshot

    snap = fetch_onchain_snapshot(symbol) or {}
    px = float(snap.get("btc_price") or 0)
    chg = float(snap.get("btc_chg_24h") or 0)
    oi = float(snap.get("oi_b") or 0)
    fn = float(snap.get("funding_pct") or 0)
    ls = float(snap.get("top_ls") or 0)
    tk = float(snap.get("taker_ratio") or 0)
    st_mcap = float(snap.get("stable_mcap_b") or 0)
    st_24 = float(snap.get("stable_24h_m") or 0)
    tvl = float(snap.get("total_tvl_b") or 0)
    fee = int(snap.get("btc_fee_sat") or 1)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_mp4 = OUT_DIR / f"pulse_{symbol}_{stamp}.mp4"
    fb, fr = _font(True), _font(False)
    fn_tag = ImageFont.truetype(fb, 30)
    fn_title = ImageFont.truetype(fb, 58)
    fn_sub = ImageFont.truetype(fr, 30)
    fn_lbl = ImageFont.truetype(fr, 26)
    fn_val = ImageFont.truetype(fb, 52)
    fn_cta = ImageFont.truetype(fb, 32)
    fn_sm = ImageFont.truetype(fr, 26)

    # Pure Arabic labels or pure ASCII notes prevent BiDi punctuation/currency flipping
    cards = [
        ("سعر بيتكوين اليوم", f"${px:,.0f}", f"24h: {chg:+.2f}%", (52, 211, 153, 255) if chg >= 0 else (251, 113, 133, 255)),
        ("العقود المفتوحة", f"${oi:.2f}B", "OI / المشتقات", (56, 189, 248, 255)),
        ("معدل التمويل", f"{fn:+.4f}%", "هادئ" if abs(fn) < 0.01 else "مرتفع", (250, 204, 21, 255)),
        ("توجه الكبار", f"{ls:.2f}x", f"Taker: {tk:.2f}", (192, 132, 252, 255)),
        ("العملات المستقرة", f"${st_mcap:.2f}B", f"24h: {st_24:+,.1f}M USD", (52, 211, 153, 255)),
        ("السيولة في التمويل", f"${tvl:.2f}B", f"BTC Fee: {fee} sat/vB", (56, 189, 248, 255)),
    ]

    backdrop = _backdrop()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    n_fr = seconds * FPS
    today_str = datetime.now().strftime("%Y-%m-%d")

    with tempfile.TemporaryDirectory() as td:
        fd = Path(td) / "frames"
        fd.mkdir()
        for fi in range(n_fr):
            t = fi / FPS
            img = backdrop.copy()
            d = ImageDraw.Draw(img, "RGBA")

            pulse = 0.5 + 0.5 * math.sin(t * 5.0)
            d.rounded_rectangle([290, 74, 790, 134], radius=30, fill=(14, 165, 233, 30), outline=(56, 189, 248, 170), width=2)
            dr = int(7 + 3 * pulse)
            d.ellipse([744 - dr, 104 - dr, 744 + dr, 104 + dr], fill=(16, 185, 129, int(190 + 65 * pulse)))
            _draw_text(d, (525, 104), "رادار السوق والأون-تشين", fn_tag, (186, 230, 253, 255))

            _draw_text(d, (W // 2, 200), "حالة السوق الآن في نظرة", fn_title, (248, 250, 252, 255))
            # Split date (ASCII) and Arabic label so BiDi never scrambles them
            _draw_text(d, (W // 2 - 115, 266), today_str, fn_sub, (148, 163, 184, 255))
            _draw_text(d, (W // 2 + 95, 266), "بيانات حية", fn_sub, (52, 211, 153, 235))

            # 2x3 animated grid spread across ~5.2s so the clip stays dynamic
            cw, ch, gx, gy = 468, 290, 48, 36
            sx0, sy0 = 54, 355
            for idx, (lbl, val, note, col) in enumerate(cards):
                ap = _ease((t - (0.25 + idx * 0.78)) / 0.55)
                if ap <= 0.01:
                    continue
                col_i = idx % 2
                row_i = idx // 2
                x = sx0 + (1 - col_i) * (cw + gx)  # RTL ordering
                y = sy0 + row_i * (ch + gy) + int((1 - ap) * 36)
                al = int(235 * ap)
                d.rounded_rectangle(
                    [x, y, x + cw, y + ch],
                    radius=28,
                    fill=(15, 23, 42, al),
                    outline=(col[0], col[1], col[2], int(155 * ap)),
                    width=2,
                )
                _draw_text(d, (x + cw // 2, y + 66), lbl, fn_lbl, (148, 163, 184, al))
                d.text((x + cw // 2, y + 148), val, font=fn_val, fill=(248, 250, 252, al), anchor="mm")
                _draw_text(d, (x + cw // 2, y + 226), note, fn_lbl, (col[0], col[1], col[2], al))

            # Bottom summary appears at 5.2s
            tp = _ease((t - 5.2) / 0.6)
            if tp > 0.01:
                ta = int(245 * tp)
                d.rounded_rectangle(
                    [54, 1365, W - 54, 1550],
                    radius=28,
                    fill=(6, 78, 59, int(125 * tp)),
                    outline=(16, 185, 129, int(205 * tp)),
                    width=3,
                )
                summary = (
                    "التمويل الهادئ مع نمو المستقرات يعني سيولة متوازنة."
                    if abs(fn) < 0.01
                    else "راقب ارتفاع التمويل مع العقود المفتوحة لتفادي التصفيات."
                )
                _draw_text(d, (W // 2, 1418), "القراءة السريعة", fn_tag, (52, 211, 153, ta))
                _draw_text(d, (W // 2, 1488), summary, ImageFont.truetype(fb, 28), (236, 253, 245, ta))

            d.rounded_rectangle([54, 1605, W - 54, 1700], radius=24, fill=(30, 41, 59, 225), outline=(250, 204, 21, 150), width=2)
            _draw_text(d, (W // 2, 1652), "التقرير الكامل يومياً في تليجرام  —  الرابط في البايو", fn_cta, (250, 204, 21, 255))
            _draw_text(d, (W // 2, 1748), "بيانات تعليمية لقراءة السوق فقط  •  ليست توصية مالية", fn_sm, (148, 163, 184, 220))

            prog = fi / max(1, n_fr - 1)
            d.rounded_rectangle([84, 1812, W - 84, 1822], radius=5, fill=(30, 41, 59, 220))
            if prog > 0.01:
                d.rounded_rectangle([84, 1812, int(84 + (W - 168) * prog), 1822], radius=5, fill=(56, 189, 248, 255))
            d.text((W // 2, 1862), "3LAA G  |  Binance Market Intelligence", font=fn_sm, fill=(100, 116, 139, 220), anchor="mm")
            img.save(fd / f"f_{fi:04d}.jpg", quality=92)

        _vs = f"\u0646\u0638\u0631\u0629 \u0633\u0631\u064a\u0639\u0629 \u0639\u0644\u0649 \u0628\u064a\u062a\u0643\u0648\u064a\u0646. \u0627\u0644\u0633\u0639\u0631 {px:,.0f} \u062f\u0648\u0644\u0627\u0631 \u0628\u062a\u063a\u064a\u0631 {chg:+.1f} \u0628\u0627\u0644\u0645\u0626\u0629\u060c \u0627\u0644\u062a\u0645\u0648\u064a\u0644 {fn:+.3f} \u0628\u0627\u0644\u0645\u0626\u0629\u060c \u0648\u0646\u0633\u0628\u0629 \u0627\u0644\u0643\u0628\u0627\u0631 {ls:.2f}. \u0627\u0644\u062a\u062d\u0644\u064a\u0644 \u0627\u0644\u0643\u0627\u0645\u0644 \u0641\u064a \u0627\u0644\u062a\u0644\u064a\u062c\u0631\u0627\u0645\u060c \u0627\u0644\u0631\u0627\u0628\u0637 \u0641\u064a \u0627\u0644\u0628\u0627\u064a\u0648."
        _encode_mp4(ffmpeg, fd, out_mp4, _vs)
    return out_mp4


def generate_analysis_video(symbol: str = "BTCUSDT", seconds: int = 11) -> Path:
    """Create a snappy vertical animated 4h candlestick analysis video (no trade recommendation)."""
    candles = _fetch_klines(symbol, "4h", 36)
    last_c = candles[-1]["c"]
    first_o = candles[0]["o"]
    chg = (last_c - first_o) / first_o * 100.0 if first_o else 0.0
    hi = max(c["h"] for c in candles)
    lo = min(c["l"] for c in candles)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_mp4 = OUT_DIR / f"analysis_{symbol}_{stamp}.mp4"
    fb, fr = _font(True), _font(False)
    fn_tag = ImageFont.truetype(fb, 30)
    fn_title = ImageFont.truetype(fb, 62)
    fn_big = ImageFont.truetype(fb, 76)
    fn_lbl = ImageFont.truetype(fr, 28)
    fn_val = ImageFont.truetype(fb, 38)
    fn_axis = ImageFont.truetype(fb, 22)
    fn_cta = ImageFont.truetype(fb, 32)
    fn_sm = ImageFont.truetype(fr, 26)

    fmt_axis = lambda v: f"${v:,.4f}" if v < 10 else f"${v:,.0f}"
    fmt_big = lambda v: f"${v:,.4f}" if v < 10 else f"${v:,.2f}"

    backdrop = _backdrop()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    n_fr = seconds * FPS

    with tempfile.TemporaryDirectory() as td:
        fd = Path(td) / "frames"
        fd.mkdir()
        for fi in range(n_fr):
            t = fi / FPS
            img = backdrop.copy()
            d = ImageDraw.Draw(img, "RGBA")

            pulse = 0.5 + 0.5 * math.sin(t * 5.0)
            c_col = (52, 211, 153, 255) if chg >= 0 else (251, 113, 133, 255)

            d.rounded_rectangle([290, 74, 790, 134], radius=30, fill=(14, 165, 233, 30), outline=(56, 189, 248, 170), width=2)
            dr = int(7 + 3 * pulse)
            d.ellipse([744 - dr, 104 - dr, 744 + dr, 104 + dr], fill=(c_col[0], c_col[1], c_col[2], int(190 + 65 * pulse)))
            _draw_text(d, (525, 104), "تحليل السوق الفني", fn_tag, (186, 230, 253, 255))

            d.text((W // 2, 210), symbol.replace("USDT", " / USDT"), font=fn_title, fill=(248, 250, 252, 255), anchor="mm")
            d.text((W // 2, 298), fmt_big(last_c), font=fn_big, fill=c_col, anchor="mm")
            # Separate pure Arabic label and pure ASCII stats to prevent BiDi scramble
            _draw_text(d, (W // 2 + 120, 366), "آخر 6 أيام", fn_lbl, (148, 163, 184, 255))
            d.text((W // 2 - 90, 366), f"4H  {chg:+.2f}%", font=fn_lbl, fill=c_col, anchor="mm")

            # Animated candle chart box with right-side price axis space
            cx1, cy1, cx2, cy2 = 54, 420, W - 54, 1180
            d.rounded_rectangle([cx1, cy1, cx2, cy2], radius=30, fill=(15, 23, 42, 235), outline=(56, 189, 248, 110), width=2)
            pad_l, pad_r, pad_y = 38, 152, 60
            pw = (cx2 - cx1) - pad_l - pad_r
            ph = (cy2 - cy1) - 2 * pad_y
            rng = max(hi - lo, 1e-9)
            chart_right = cx2 - pad_r

            def py(price: float) -> int:
                return int(cy1 + pad_y + (hi - price) / rng * ph)

            # High / Low / Current dashed guide lines + direct price tags
            for p_val, p_col, p_bg in [
                (hi, (251, 113, 133, 210), (127, 29, 29, 215)),
                (lo, (52, 211, 153, 210), (6, 78, 59, 215)),
                (last_c, (56, 189, 248, 220), (12, 74, 110, 230)),
            ]:
                y_lvl = py(p_val)
                _dashed_line(d, cx1 + pad_l, chart_right, y_lvl, (p_col[0], p_col[1], p_col[2], 145))
                d.rounded_rectangle([chart_right + 10, y_lvl - 18, cx2 - 16, y_lvl + 18], radius=9, fill=p_bg, outline=p_col, width=1)
                d.text(((chart_right + 10 + cx2 - 16) // 2, y_lvl), fmt_axis(p_val), font=fn_axis, fill=(248, 250, 252, 255), anchor="mm")

            # Spread candle reveal across ~68% of the video
            progress_c = min(1.0, t / max(1.0, seconds * 0.68))
            shown = max(2, int(round(len(candles) * progress_c)))
            step = pw / len(candles)
            bw = max(8, int(step * 0.62))
            for i in range(shown):
                c = candles[i]
                xc = int(cx1 + pad_l + (i + 0.5) * step)
                up = c["c"] >= c["o"]
                col = (16, 185, 129, 255) if up else (244, 63, 94, 255)
                d.line([(xc, py(c["h"])), (xc, py(c["l"]))], fill=col, width=3)
                yt, yb = min(py(c["o"]), py(c["c"])), max(py(c["o"]), py(c["c"]))
                d.rectangle([xc - bw // 2, yt, xc + bw // 2, max(yt + 3, yb)], fill=col)

            # Live pulsing ring on the newest visible candle
            last_i = shown - 1
            lx = int(cx1 + pad_l + (last_i + 0.5) * step)
            ly = py(candles[last_i]["c"])
            ring_r = int(8 + 6 * pulse)
            d.ellipse([lx - ring_r, ly - ring_r, lx + ring_r, ly + ring_r], outline=(248, 250, 252, int(110 + 135 * pulse)), width=2)

            # Key levels row
            ky = 1235
            d.rounded_rectangle([54, ky, W - 54, ky + 155], radius=26, fill=(15, 23, 42, 235), outline=(56, 189, 248, 120), width=2)
            for mx, ml, mv, mc in [
                (270, "أعلى قمة خلال الفترة", fmt_axis(hi), (251, 113, 133, 255)),
                (810, "أدنى قاع خلال الفترة", fmt_axis(lo), (52, 211, 153, 255)),
            ]:
                _draw_text(d, (mx, ky + 48), ml, fn_lbl, (148, 163, 184, 255))
                d.text((mx, ky + 106), mv, font=fn_val, fill=mc, anchor="mm")

            d.rounded_rectangle([54, 1435, W - 54, 1560], radius=26, fill=(6, 78, 59, 120), outline=(16, 185, 129, 200), width=2)
            trend_txt = (
                "الاتجاه العام صاعد — راقب ثبات القاع الأخير."
                if chg > 1.5
                else (
                    "الاتجاه العام هابط — راقب تفاعل السعر عند القاع."
                    if chg < -1.5
                    else "حركة عرضية — انتظر كسراً واضحاً مع حجم تداول."
                )
            )
            _draw_text(d, (W // 2, 1498), trend_txt, ImageFont.truetype(fb, 30), (236, 253, 245, 255))

            d.rounded_rectangle([54, 1605, W - 54, 1700], radius=24, fill=(30, 41, 59, 225), outline=(250, 204, 21, 150), width=2)
            _draw_text(d, (W // 2, 1652), "التحليل المكتوب الكامل في تليجرام  —  الرابط في البايو", fn_cta, (250, 204, 21, 255))
            _draw_text(d, (W // 2, 1748), "قراءة فنية فقط  •  ليست توصية مالية", fn_sm, (148, 163, 184, 220))

            prog = fi / max(1, n_fr - 1)
            d.rounded_rectangle([84, 1812, W - 84, 1822], radius=5, fill=(30, 41, 59, 220))
            if prog > 0.01:
                d.rounded_rectangle([84, 1812, int(84 + (W - 168) * prog), 1822], radius=5, fill=(56, 189, 248, 255))
            d.text((W // 2, 1862), "3LAA G  |  Binance Market Intelligence", font=fn_sm, fill=(100, 116, 139, 220), anchor="mm")
            img.save(fd / f"f_{fi:04d}.jpg", quality=92)

        _vs = f"\u062a\u062d\u0644\u064a\u0644 \u0641\u0646\u064a \u0633\u0631\u064a\u0639 \u0644\u0639\u0645\u0644\u0629 {symbol.replace('USDT','')}. \u0627\u0644\u0633\u0639\u0631 {last_c:,.2f} \u062f\u0648\u0644\u0627\u0631 \u0628\u062a\u063a\u064a\u0631 {chg:+.1f} \u0628\u0627\u0644\u0645\u0626\u0629. \u0627\u0644\u0642\u0645\u0629 {hi:,.2f} \u0648\u0627\u0644\u0642\u0627\u0639 {lo:,.2f}. \u0627\u0644\u062a\u0641\u0627\u0635\u064a\u0644 \u0641\u064a \u0627\u0644\u062a\u0644\u064a\u062c\u0631\u0627\u0645\u060c \u0627\u0644\u0631\u0627\u0628\u0637 \u0641\u064a \u0627\u0644\u0628\u0627\u064a\u0648."
        _encode_mp4(ffmpeg, fd, out_mp4, _vs)
    return out_mp4


if __name__ == "__main__":
    p1 = generate_pulse_video("BTCUSDT")
    p2 = generate_analysis_video("BTCUSDT")
    print("OK PULSE:", p1)
    print("OK ANALYSIS:", p2)