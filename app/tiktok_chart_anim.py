from __future__ import annotations
import asyncio, subprocess, tempfile
import edge_tts
from datetime import datetime, timezone
from pathlib import Path
import httpx, imageio_ffmpeg
from PIL import Image, ImageDraw
from app.pro_chart_card import _ar, _ft, _btc_icon, MA

OUT_DIR = Path("data/tiktok_queue")
W, H = 1080, 1920
FPS = 25
SECONDS = 12
TOTAL_FRAMES = FPS * SECONDS

def fetch_candles(symbol: str = "BTCUSDT", interval: str = "4h", limit: int = 42) -> list[dict]:
    r = httpx.get("https://api.binance.com/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=6.0)
    r.raise_for_status()
    return [{"o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4])} for k in r.json()]

def fetch_fng() -> int:
    try:
        r = httpx.get("https://api.alternative.me/fng/?limit=1", timeout=6.0)
        if r.status_code == 200:
            return int((r.json().get("data") or [{}])[0].get("value", 50))
    except Exception:
        pass
    return 50

def ema(vals: list[float], period: int = 12) -> list[float]:
    k = 2.0 / (period + 1); out = [vals[0]]
    for v in vals[1:]: out.append(v * k + out[-1] * (1 - k))
    return out

def fng_ar(v: int) -> tuple[str, str]:
    if v <= 25: return "خوف شديد", "#ef4444"
    if v <= 45: return "خوف", "#f97316"
    if v <= 55: return "محايد", "#eab308"
    if v <= 75: return "طمع", "#84cc16"
    return "طمع شديد", "#22c55e"

def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3

def build_video(symbol: str = "BTCUSDT", interval: str = "4h") -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cs = fetch_candles(symbol, interval, 42)
    fng_v = fetch_fng(); fl, fc = fng_ar(fng_v)
    em = ema([c["c"] for c in cs], 12)
    nw = datetime.now(timezone.utc); ds = f"{nw.day} {MA[nw.month]} {nw.year}"
    base = symbol.removesuffix("USDT")
    out_mp4 = OUT_DIR / f"anim_chart_{symbol}_{nw.strftime('%Y%m%d_%H%M%S')}.mp4"

    hi = max(c["h"] for c in cs); lo = min(c["l"] for c in cs); pad = (hi - lo) * 0.14
    hi += pad; lo -= pad
    CX0, CY0, CX1, CY1 = 56, 460, W - 56, 1290
    PX0, PX1 = CX0 + 24, CX1 - 138
    PY0, PY1 = CY0 + 60, CY1 - 54
    yp = lambda v: int(PY1 - (v - lo) / max(hi - lo, 1e-9) * (PY1 - PY0))

    bg = Image.new("RGBA", (W, H), "#050914"); bd = ImageDraw.Draw(bg)
    for x in range(0, W, 68): bd.line((x, 0, x, H), fill=(18, 30, 52, 85), width=1)
    for y in range(0, H, 68): bd.line((0, y, W, y), fill=(18, 30, 52, 85), width=1)
    bd.rectangle((0, 0, W, 12), fill="#eab308")
    bd.ellipse((64, 58, 160, 154), fill="#f59e0b", outline="#fde047", width=3)
    _btc_icon(bd, 112, 106)
    bd.text((184, 86), f"{base}/USDT", fill="#f8fafc", font=_ft(52, True), anchor="lm")
    bd.text((184, 134), _ar(f"حركة السعر الحية • {interval.upper()} • {ds}", "ar"), fill="#94a3b8", font=_ft(25, True), anchor="lm")
    bd.text((W // 2, 232), _ar("تحليل حركة البيتكوين", "ar"), fill="#facc15", font=_ft(56, True), anchor="mm")
    bd.rounded_rectangle((CX0, CY0, CX1, CY1), radius=26, fill=(9, 17, 32, 245), outline=(56, 189, 248, 115), width=2)
    for i in range(6):
        yv = lo + (hi - lo) * i / 5; yy = yp(yv)
        bd.line((PX0, yy, PX1, yy), fill=(30, 48, 78, 120), width=1)
        bd.text((PX1 + 14, yy), f"${yv:,.0f}", fill="#94a3b8", font=_ft(23, True), anchor="lm")
    bd.text((CX0 + 30, CY0 + 28), f"{symbol}  •  EMA12", fill="#38bdf8", font=_ft(24, True), anchor="lm")
    bd.rounded_rectangle((56, 1330, W - 56, 1538), radius=26, fill=(9, 17, 32, 245), outline=fc, width=2)
    bd.text((W // 2, 1386), _ar("مؤشر الخوف والطمع", "ar"), fill="#cbd5e1", font=_ft(32, True), anchor="mm")
    bd.rounded_rectangle((56, 1574, W - 56, 1678), radius=22, fill=(12, 34, 54, 245), outline="#38bdf8", width=3)
    bd.text((W // 2, 1626), _ar("التحليلات اليومية الكاملة على تليجرام — الرابط في البايو", "ar"), fill="#7dd3fc", font=_ft(30, True), anchor="mm")
    bd.rounded_rectangle((56, 1704, W - 56, 1776), radius=16, fill=(36, 28, 12, 235), outline="#eab308", width=2)
    bd.text((W // 2, 1740), _ar("قراءة بيانات فقط — ليست توصية مالية", "ar"), fill="#fef08a", font=_ft(26, True), anchor="mm")
    bd.text((W // 2, 1842), "3LAA G  •  Binance Market Intelligence", fill="#64748b", font=_ft(25, True), anchor="mm")

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ffmpeg, "-y", "-f", "rawvideo", "-vcodec", "rawvideo", "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_mp4)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    n = len(cs); cw = (PX1 - PX0) / max(n, 1); bw = max(8, int(cw * 0.62))

    for f_idx in range(TOTAL_FRAMES):
        t = f_idx / max(TOTAL_FRAMES - 1, 1)
        prog = ease_out(min(1.0, t / 0.72))
        shown_f = max(1.0, prog * n); full_n = int(shown_f); frac = shown_f - full_n
        frame = bg.copy(); d = ImageDraw.Draw(frame)
        d.rectangle((0, 0, int(W * t), 12), fill="#38bdf8")

        idx_cur = min(n - 1, max(0, full_n - 1))
        cur_p = cs[idx_cur]["c"]; cur_chg = (cur_p - cs[0]["o"]) / cs[0]["o"] * 100.0
        cc = "#22c55e" if cur_chg >= 0 else "#ef4444"
        d.text((W // 2, 336), f"${cur_p:,.0f}", fill="#f8fafc", font=_ft(88, True), anchor="mm")
        d.rounded_rectangle((W // 2 - 115, 392, W // 2 + 115, 444), radius=24, fill=(18, 42, 32, 240) if cur_chg >= 0 else (44, 18, 24, 240), outline=cc, width=2)
        d.text((W // 2, 418), f"{cur_chg:+.2f}%", fill=cc, font=_ft(32, True), anchor="mm")

        ema_pts = [(int(PX0 + (i + 0.5) * cw), yp(em[i])) for i in range(min(n, full_n + (1 if frac > 0.05 else 0)))]
        if len(ema_pts) >= 2: d.line(ema_pts, fill="#38bdf8", width=4)

        for i in range(min(n, full_n + 1)):
            c = cs[i]; g = 1.0 if i < full_n else frac
            if g <= 0.02: continue
            cx = int(PX0 + (i + 0.5) * cw); col = "#22c55e" if c["c"] >= c["o"] else "#ef4444"
            hi_y = yp(c["o"] + (c["h"] - c["o"]) * g); lo_y = yp(c["o"] + (c["l"] - c["o"]) * g)
            cl_y = yp(c["o"] + (c["c"] - c["o"]) * g); op_y = yp(c["o"])
            d.line((cx, hi_y, cx, lo_y), fill=col, width=3)
            top, bot = min(op_y, cl_y), max(op_y, cl_y)
            if bot - top < 4: bot = top + 4
            d.rectangle((cx - bw // 2, top, cx + bw // 2, bot), fill=col)

        lx = int(PX0 + (idx_cur + 0.5) * cw); ly = yp(cur_p)
        for xx in range(PX0, PX1, 14): d.line((xx, ly, xx + 7, ly), fill=(250, 204, 21, 175), width=2)
        pulse = 9 + (4 if (f_idx % 12) < 6 else 0)
        d.ellipse((lx - pulse, ly - pulse, lx + pulse, ly + pulse), fill=(250, 204, 21, 90))
        d.ellipse((lx - 6, ly - 6, lx + 6, ly + 6), fill="#fde047")
        d.rounded_rectangle((PX1 + 6, ly - 22, CX1 - 10, ly + 22), radius=10, fill="#eab308")
        d.text(((PX1 + CX1) // 2 - 2, ly), f"${cur_p:,.0f}", fill="#061224", font=_ft(22, True), anchor="mm")

        fp = ease_out(min(1.0, t / 0.65)); cur_fng = int(round(fng_v * fp))
        d.text((W // 2, 1446), f"{cur_fng} / 100  —  " + _ar(fl, "ar"), fill=fc, font=_ft(48, True), anchor="mm")
        bx0, bx1, by0, by1 = 116, W - 116, 1488, 1514
        d.rounded_rectangle((bx0, by0, bx1, by1), radius=13, fill="#1e293b")
        d.rounded_rectangle((bx0, by0, max(bx0 + 20, int(bx0 + (bx1 - bx0) * cur_fng / 100.0)), by1), radius=13, fill=fc)
        proc.stdin.write(frame.convert("RGB").tobytes())

    proc.stdin.close(); proc.wait()
    if proc.returncode != 0: raise RuntimeError(f"ffmpeg failed: {proc.returncode}")
    # Add short punchy 10s Arabic voiceover + subtle soft ambient pulse
    lp = cs[-1]["c"]
    chg_tot = (lp - cs[0]["o"]) / cs[0]["o"] * 100.0
    d_word = "صاعد" if chg_tot >= 0 else "هابط"
    script = (
        f"بيتكوين الآن عند {int(round(lp))} دولار {d_word} {abs(chg_tot):.1f} بالمئة. "
        f"ومؤشر الخوف والطمع عند {fng_v} {fl}. "
        f"التحليل الكامل في قناة التليجرام الرابط في البايو."
    )
    final_mp4 = OUT_DIR / f"anim_chart_sound_{symbol}_{nw.strftime('%Y%m%d_%H%M%S')}.mp4"
    with tempfile.TemporaryDirectory() as td:
        aud = Path(td) / "vo.mp3"
        asyncio.run(edge_tts.Communicate(script, "ar-SA-HamedNeural", rate="+15%").save(str(aud)))
        mux = [
            ffmpeg, "-y",
            "-i", str(out_mp4),
            "-i", str(aud),
            "-f", "lavfi", "-t", str(SECONDS), "-i", "aevalsrc=0.06*sin(2*PI*55*t)*(0.5+0.5*sin(2*PI*1.8*t))",
            "-filter_complex", "[1:a]volume=1.0[vo];[2:a]lowpass=f=220,volume=0.35[bg];[vo][bg]amix=inputs=2:duration=first:dropout_transition=0[aout]",
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-shortest", "-movflags", "+faststart",
            str(final_mp4),
        ]
        subprocess.run(mux, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return final_mp4

if __name__ == "__main__":
    print("ANIM_CHART_VIDEO:", build_video())