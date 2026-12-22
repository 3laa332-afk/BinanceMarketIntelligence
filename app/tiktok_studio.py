from __future__ import annotations
import asyncio, io, re, subprocess, tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import edge_tts, httpx, imageio_ffmpeg
from PIL import Image, ImageDraw
from app.pro_chart_card import _ar, _ft, _btc_icon, MA

OUT_DIR = Path("data/tiktok_queue")
VOICE = "ar-SA-HamedNeural"
W, H = 1080, 1920

def _fetch_ticker(symbol: str) -> dict[str, Any]:
    r = httpx.get("https://api.binance.com/api/v3/ticker/24hr", params={"symbol": symbol}, timeout=6.0)
    r.raise_for_status()
    j = r.json()
    return {"symbol": symbol, "price": float(j["lastPrice"]), "chg_pct": float(j["priceChangePercent"])}

def _fetch_fng() -> dict[str, Any]:
    try:
        r = httpx.get("https://api.alternative.me/fng/?limit=1", timeout=6.0)
        if r.status_code == 200:
            d = (r.json().get("data") or [{}])[0]
            return {"value": int(d.get("value", 50))}
    except Exception:
        pass
    return {"value": 50}

def _fng_ar(v: int) -> tuple[str, str]:
    if v <= 25: return "خوف شديد", "#ef4444"
    if v <= 45: return "خوف", "#f97316"
    if v <= 55: return "محايد", "#eab308"
    if v <= 75: return "طمع", "#84cc16"
    return "طمع شديد", "#22c55e"

def _fetch_onchain() -> dict[str, Any]:
    try:
        from app.engines.onchain_engine import fetch_onchain_snapshot
        return fetch_onchain_snapshot("BTCUSDT") or {}
    except Exception:
        return {}

def build_market_data() -> dict[str, Any]:
    return {"btc": _fetch_ticker("BTCUSDT"), "eth": _fetch_ticker("ETHUSDT"), "fng": _fetch_fng(), "oc": _fetch_onchain(), "ts": datetime.now(timezone.utc)}

def _base_canvas(nw: datetime, step_txt: str, title_ar: str, sub_ar: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGBA", (W, H), "#060b16")
    d = ImageDraw.Draw(img)
    for x in range(0, W, 72): d.line((x, 0, x, H), fill=(20, 34, 58, 95), width=1)
    for y in range(0, H, 72): d.line((0, y, W, y), fill=(20, 34, 58, 95), width=1)
    d.rectangle((0, 0, W, 14), fill="#eab308")
    d.rounded_rectangle((W // 2 - 76, 56, W // 2 + 76, 108), radius=26, fill=(14, 30, 54, 240), outline="#38bdf8", width=2)
    d.text((W // 2, 82), step_txt, fill="#7dd3fc", font=_ft(26, True), anchor="mm")
    ds = f"{nw.day} {MA[nw.month]} {nw.year}"
    d.text((W // 2, 180), _ar(title_ar, "ar"), fill="#facc15", font=_ft(64, True), anchor="mm")
    d.text((W // 2, 260), _ar(f"{sub_ar}  •  {ds}", "ar"), fill="#94a3b8", font=_ft(30, True), anchor="mm")
    d.line((80, 316, W - 80, 316), fill=(56, 189, 248, 120), width=3)
    d.text((W // 2, 1848), "3LAA G  •  Binance Market Intelligence", fill="#64748b", font=_ft(26, True), anchor="mm")
    return img, d

def _to_png(img: Image.Image) -> bytes:
    buf = io.BytesIO(); img.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()

def render_scene_1(data: dict[str, Any]) -> bytes:
    img, d = _base_canvas(data["ts"], "1 / 3", "نبض سوق الكريبتو اليوم", "أسعار السوق الحية")
    btc, eth = data["btc"], data["eth"]
    fv = int(data["fng"]["value"]); fl, fc = _fng_ar(fv)

    def coin_card(y0: int, name_ar: str, sym_txt: str, price: float, chg: float, accent: str, is_btc: bool):
        d.rounded_rectangle((72, y0, W - 72, y0 + 340), radius=30, fill=(11, 20, 38, 245), outline=(56, 189, 248, 120), width=2)
        d.ellipse((120, y0 + 100, 260, y0 + 240), fill=accent, outline="#fde047" if is_btc else None, width=3)
        if is_btc: _btc_icon(d, 190, y0 + 170)
        else: d.text((190, y0 + 170), "ETH", fill="#fff", font=_ft(36, True), anchor="mm")
        d.text((300, y0 + 132), sym_txt, fill="#f8fafc", font=_ft(52, True), anchor="lm")
        d.text((300, y0 + 206), _ar(name_ar, "ar"), fill="#94a3b8", font=_ft(36, True), anchor="lm")
        d.text((W - 118, y0 + 128), f"${price:,.2f}" if price < 10000 else f"${price:,.0f}", fill="#f8fafc", font=_ft(68, True), anchor="rm")
        cc = "#22c55e" if chg >= 0 else "#ef4444"
        d.rounded_rectangle((W - 308, y0 + 188, W - 118, y0 + 264), radius=16, fill=(18, 42, 32, 240) if chg >= 0 else (44, 18, 24, 240), outline=cc, width=2)
        d.text((W - 213, y0 + 226), f"{chg:+.2f}%", fill=cc, font=_ft(38, True), anchor="mm")

    coin_card(410, "بيتكوين", "BTC/USDT", btc["price"], btc["chg_pct"], "#f59e0b", True)
    coin_card(810, "إيثريوم", "ETH/USDT", eth["price"], eth["chg_pct"], "#6366f1", False)
    d.rounded_rectangle((72, 1230, W - 72, 1520), radius=30, fill=(11, 20, 38, 245), outline=fc, width=3)
    d.text((W // 2, 1300), _ar("مؤشر الخوف والطمع", "ar"), fill="#cbd5e1", font=_ft(38, True), anchor="mm")
    d.text((W // 2, 1396), f"{fv} / 100  —  " + _ar(fl, "ar"), fill=fc, font=_ft(60, True), anchor="mm")
    bx0, bx1 = 140, W - 140
    d.rounded_rectangle((bx0, 1462, bx1, 1490), radius=14, fill="#1e293b")
    d.rounded_rectangle((bx0, 1462, max(bx0 + 24, int(bx0 + (bx1 - bx0) * max(0, min(100, fv)) / 100)), 1490), radius=14, fill=fc)
    d.rounded_rectangle((72, 1620, W - 72, 1712), radius=18, fill=(36, 28, 12, 235), outline="#eab308", width=2)
    d.text((W // 2, 1666), _ar("تحليل وقراءة بيانات فقط — ليست توصية مالية", "ar"), fill="#fef08a", font=_ft(28, True), anchor="mm")
    return _to_png(img)

def render_scene_2(data: dict[str, Any]) -> bytes:
    img, d = _base_canvas(data["ts"], "2 / 3", "السيولة والمشتقات", "قراءة الأون-تشين والعقود الآجلة")
    oc = data.get("oc") or {}
    cards = [
        ("الفائدة المفتوحة (OI)", f"${float(oc.get('oi_b', 0)):.2f}B", "#38bdf8"),
        ("معدل التمويل", f"{float(oc.get('funding_pct', 0)):+.4f}%", "#22c55e" if float(oc.get("funding_pct", 0)) >= 0 else "#ef4444"),
        ("كبار المتداولين (L/S)", f"{float(oc.get('top_ls', 0)):.2f}x", "#facc15"),
        ("نسبة الشراء / البيع", f"{float(oc.get('taker_ratio', 0)):.2f}", "#a78bfa"),
    ]
    positions = [(72, 410), (558, 410), (72, 760), (558, 760)]
    for (x0, y0), (lbl, val, col) in zip(positions, cards):
        d.rounded_rectangle((x0, y0, x0 + 450, y0 + 290), radius=26, fill=(11, 20, 38, 245), outline=col, width=3)
        d.text((x0 + 225, y0 + 88), _ar(lbl, "ar"), fill="#cbd5e1", font=_ft(30, True), anchor="mm")
        d.text((x0 + 225, y0 + 188), val, fill=col, font=_ft(58, True), anchor="mm")

    d.rounded_rectangle((72, 1130, W - 72, 1520), radius=28, fill=(11, 20, 38, 245), outline=(56, 189, 248, 110), width=2)
    d.text((W // 2, 1198), _ar("تدفقات الأون-تشين (24 ساعة)", "ar"), fill="#38bdf8", font=_ft(38, True), anchor="mm")
    d.line((130, 1246, W - 130, 1246), fill=(148, 163, 184, 80), width=2)
    st_m = float(oc.get("stable_24h_m", 0) or 0)
    st_lbl = f"+${abs(st_m):.1f}M" if st_m >= 0 else f"-${abs(st_m):.1f}M"
    rows = [
        ("قيمة العملات المستقرة", f"${float(oc.get('stable_mcap_b', 0)):.2f}B"),
        ("صافي تدفق المستقرات", st_lbl),
        ("إجمالي سيولة DeFi (TVL)", f"${float(oc.get('total_tvl_b', 0)):.2f}B"),
    ]
    ry = 1310
    for lbl, val in rows:
        d.text((W - 120, ry), _ar(lbl, "ar"), fill="#cbd5e1", font=_ft(34, True), anchor="rm")
        d.text((120, ry), val, fill="#f8fafc", font=_ft(40, True), anchor="lm")
        ry += 78
    d.rounded_rectangle((72, 1620, W - 72, 1712), radius=18, fill=(36, 28, 12, 235), outline="#eab308", width=2)
    d.text((W // 2, 1666), _ar("تحليل وقراءة بيانات فقط — ليست توصية مالية", "ar"), fill="#fef08a", font=_ft(28, True), anchor="mm")
    return _to_png(img)

def render_scene_3(data: dict[str, Any]) -> bytes:
    img, d = _base_canvas(data["ts"], "3 / 3", "التحديثات الكاملة يوميا", "تابع قراءة السوق بدون ضجيج")
    fv = int(data["fng"]["value"]); fl, fc = _fng_ar(fv)
    d.rounded_rectangle((72, 460, W - 72, 860), radius=34, fill=(11, 20, 38, 245), outline=fc, width=3)
    d.text((W // 2, 548), _ar("الخلاصة السريعة", "ar"), fill="#facc15", font=_ft(42, True), anchor="mm")
    d.text((W // 2, 656), _ar(f"المزاج العام: {fl} ({fv}/100)", "ar"), fill=fc, font=_ft(52, True), anchor="mm")
    d.text((W // 2, 756), _ar("بيانات حية • مؤشرات موضوعية • بدون توصيات", "ar"), fill="#e2e8f0", font=_ft(32, True), anchor="mm")

    d.rounded_rectangle((72, 960, W - 72, 1340), radius=34, fill=(12, 34, 54, 248), outline="#38bdf8", width=4)
    d.text((W // 2, 1070), _ar("قناة التليجرام المجانية", "ar"), fill="#7dd3fc", font=_ft(50, True), anchor="mm")
    d.text((W // 2, 1170), _ar("تحليلات يومية وتحديثات السوق الكاملة", "ar"), fill="#f8fafc", font=_ft(34, True), anchor="mm")
    d.rounded_rectangle((W // 2 - 240, 1226, W // 2 + 240, 1296), radius=35, fill="#38bdf8")
    d.text((W // 2, 1261), _ar("الرابط في البايو", "ar"), fill="#061224", font=_ft(38, True), anchor="mm")

    d.rounded_rectangle((72, 1460, W - 72, 1580), radius=22, fill=(36, 28, 12, 235), outline="#eab308", width=2)
    d.text((W // 2, 1520), _ar("تحليل وقراءة بيانات فقط — ليست توصية مالية", "ar"), fill="#fef08a", font=_ft(30, True), anchor="mm")
    return _to_png(img)

def build_voice_script(data: dict[str, Any]) -> str:
    btc, eth = data["btc"], data["eth"]; oc = data.get("oc") or {}
    fv = int(data["fng"]["value"]); fl, _ = _fng_ar(fv)
    bd = "صاعد" if btc["chg_pct"] >= 0 else "متراجع"
    oi = float(oc.get("oi_b", 0) or 0)
    tls = float(oc.get("top_ls", 0) or 0)
    oi_txt = f"الفائدة المفتوحة عند {oi:.2f} مليار دولار ونسبة كبار المتداولين {tls:.2f}. " if oi > 0 else ""
    return (
        f"نبض الكريبتو السريع. بيتكوين عند {int(round(btc['price']))} دولار {bd} {abs(btc['chg_pct']):.1f} بالمئة "
        f"وإيثريوم عند {int(round(eth['price']))} دولار. "
        f"مؤشر الخوف والطمع يسجل {fv} يعني {fl}. "
        f"{oi_txt}"
        f"التحديثات والتحليلات اليومية الكاملة في قناة التليجرام الرابط في البايو. قراءة بيانات فقط وليست نصيحة مالية."
    )

def build_caption(data: dict[str, Any]) -> str:
    btc = data["btc"]; fv = int(data["fng"]["value"]); fl, _ = _fng_ar(fv)
    return (
        f"نبض الكريبتو اليوم | بيتكوين ${btc['price']:,.0f} ({btc['chg_pct']:+.2f}%) | الخوف والطمع {fv}/100 ({fl}).\n"
        "للتحديثات والتحليلات اليومية الكاملة الرابط في البايو.\n"
        "تحليل وقراءة بيانات فقط — ليست توصية استثمارية.\n"
        "#بيتكوين #كريبتو #العملات_الرقمية #BTC #Crypto"
    )

def _audio_duration(ffmpeg: str, path: Path) -> float:
    p = subprocess.run([ffmpeg, "-i", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", p.stderr)
    return (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) if m else 18.0

async def generate_tiktok_pulse() -> tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data = build_market_data(); stamp = data["ts"].strftime("%Y%m%d_%H%M%S")
    mp4_path = OUT_DIR / f"market_pulse_v2_{stamp}.mp4"
    cap_path = OUT_DIR / f"market_pulse_v2_{stamp}.txt"
    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        s1, s2, s3 = tdir / "s1.png", tdir / "s2.png", tdir / "s3.png"
        aud_p = tdir / "voice.mp3"
        s1.write_bytes(render_scene_1(data))
        s2.write_bytes(render_scene_2(data))
        s3.write_bytes(render_scene_3(data))
        await edge_tts.Communicate(build_voice_script(data), VOICE, rate="+12%").save(str(aud_p))
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        dur = max(12.0, _audio_duration(ffmpeg, aud_p))
        fd = 0.5
        d1 = round(dur * 0.38, 2)
        d2 = round(dur * 0.34, 2)
        d3 = round(max(4.0, dur - d1 - d2 + 2 * fd), 2)
        o1 = round(d1 - fd, 2)
        o2 = round(d1 + d2 - 2 * fd, 2)
        fc = (
            f"[0:v]format=yuv420p,fps=25,setsar=1[v0];"
            f"[1:v]format=yuv420p,fps=25,setsar=1[v1];"
            f"[2:v]format=yuv420p,fps=25,setsar=1[v2];"
            f"[v0][v1]xfade=transition=fade:duration={fd}:offset={o1}[x1];"
            f"[x1][v2]xfade=transition=fade:duration={fd}:offset={o2}[vout]"
        )
        cmd = [
            ffmpeg, "-y",
            "-loop", "1", "-t", str(d1), "-i", str(s1),
            "-loop", "1", "-t", str(d2), "-i", str(s2),
            "-loop", "1", "-t", str(d3), "-i", str(s3),
            "-i", str(aud_p),
            "-filter_complex", fc,
            "-map", "[vout]", "-map", "3:a",
            "-c:v", "libx264", "-preset", "veryfast",
            "-c:a", "aac", "-b:a", "128k",
            "-pix_fmt", "yuv420p", "-shortest", "-movflags", "+faststart",
            str(mp4_path),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cap_path.write_text(build_caption(data), encoding="utf-8")
    return mp4_path, cap_path

if __name__ == "__main__":
    m, c = asyncio.run(generate_tiktok_pulse())
    print("TIKTOK_V2_VIDEO:", m)
    print("TIKTOK_V2_CAPTION:", c)