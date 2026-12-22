import asyncio
import json
import math
import subprocess
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

import arabic_reshaper
import edge_tts
import imageio_ffmpeg
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
FPS = 25
OUT_DIR = Path("data/tiktok_queue")
OUT_DIR.mkdir(parents=True, exist_ok=True)


def shape_ar(text: str) -> str:
    return get_display(arabic_reshaper.reshape(text)) if text else ""


def find_font(bold: bool = False) -> str:
    cands = (
        [r"C:\Windows\Fonts\tahomabd.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\segoeuib.ttf"]
        if bold
        else [r"C:\Windows\Fonts\tahoma.ttf", r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf"]
    )
    for p in cands:
        if Path(p).exists():
            return p
    return cands[-1]


def ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def wrap_ar(draw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        cand = f"{cur} {w}".strip()
        bb = draw.textbbox((0, 0), shape_ar(cand), font=font)
        if (bb[2] - bb[0]) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def get_live_snapshot() -> dict:
    try:
        from app.engines.onchain_engine import fetch_onchain_snapshot
        s = fetch_onchain_snapshot("BTCUSDT")
        if s and s.get("top_ls"):
            return s
    except Exception:
        pass
    out = {"btc_price": 0.0, "btc_chg_24h": 0.0, "top_ls": 1.65, "funding_pct": 0.005, "oi_b": 5.0}
    try:
        with urllib.request.urlopen("https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT", timeout=6) as r:
            d = json.loads(r.read().decode())
            out["btc_price"] = float(d["lastPrice"])
            out["btc_chg_24h"] = float(d["priceChangePercent"])
    except Exception:
        pass
    try:
        with urllib.request.urlopen("https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol=BTCUSDT&period=1h&limit=1", timeout=6) as r:
            d = json.loads(r.read().decode())
            if d:
                out["top_ls"] = float(d[-1]["longShortRatio"])
    except Exception:
        pass
    return out


from datetime import datetime as _dt_e, timezone as _tz_e
LESSONS = [{'slug': 'top_ls_ratio', 'title': 'ماذا تعني نسبة كبار المتداولين L/S؟', 'subtitle': 'تقيس تمركز أكبر الحسابات بين الشراء والبيع', 'points': ['فوق 1.5 يعني ميلاً لمراكز الشراء لدى الكبار.', 'الازدحام في جهة واحدة يرفع خطر التصفية.', 'تُقرأ بجانب التمويل وOI دائماً.'], 'takeaway': 'الازدحام في جهة واحدة يسبق تصفيات سريعة.', 'tag': '#المشتقات'}, {'slug': 'funding_rate', 'title': 'كيف تقرأ معدل التمويل Funding Rate؟', 'subtitle': 'يكشف من يدفع لمن في عقود الفيوتشرز', 'points': ['إيجابي مرتفع: ازدحام شراء وخطر Long Squeeze.', 'سلبي: ازدحام بيع واحتمال Short Squeeze.', 'المتعادل حول 0.005%-0.01% يعني سوقاً متوازناً.'], 'takeaway': 'التمويل المرتفع تحذير من الزحام لا إشارة شراء.', 'tag': '#الفيوتشرز'}, {'slug': 'open_interest', 'title': 'ما هي العقود المفتوحة OI؟', 'subtitle': 'تقيس السيولة الداخلة أو الخارجة من العقود', 'points': ['صعود السعر + صعود OI = دخول سيولة جديدة.', 'صعود السعر + هبوط OI = إغلاق شورتات فقط.', 'ارتفاع OI في نطاق ضيق يسبق انفجاراً سعرياً.'], 'takeaway': 'قارن OI مع السعر لتمييز الحركة الحقيقية.', 'tag': '#السيولة'}, {'slug': 'cvd_orderflow', 'title': 'كيف يكشف CVD الضغط الحقيقي؟', 'subtitle': 'الفرق التراكمي بين الشراء والبيع المنفذ', 'points': ['CVD إيجابي = سيطرة أوامر Taker Buy.', 'CVD سلبي مع ثبات السعر = امتصاص بيعي.', 'تباعد CVD ينبه قبل انعكاس الزخم.'], 'takeaway': 'التنفيذ الفعلي أهم من الأوامر المعلقة.', 'tag': '#تدفق_الأوامر'}, {'slug': 'liquidation_zones', 'title': 'لماذا يلاحق السعر التصفيات؟', 'subtitle': 'تجمعات الرافعة تعمل كمغناطيس سيولة', 'points': ['مراكز 50x تُصفى عند ~1.8% فقط.', 'مراكز 25x تُصفى حول 3.6%.', 'الكسر ثم العودة السريعة = سحب سيولة (Sweep).'], 'takeaway': 'تجنب الرافعة العالية وسط نطاق ضيق.', 'tag': '#إدارة_المخاطر'}, {'slug': 'orderbook_walls', 'title': 'كيف تميز جدار السيولة الحقيقي؟', 'subtitle': 'ليس كل جدار في الدفتر قابلاً للثقة', 'points': ['قد يُسحب الجدار قبل وصول السعر (Spoofing).', 'العبرة بثباته والتنفيذ الفعلي حوله.', 'قارن حجمه بالسيولة القريبة.'], 'takeaway': 'الجدار منطقة مراقبة لا ضمان ارتداد.', 'tag': '#دفتر_الأوامر'}, {'slug': 'btc_dominance', 'title': 'هيمنة بيتكوين BTC.D وUSDT.D', 'subtitle': 'بوصلة توزيع السيولة في السوق', 'points': ['صعود USDT.D = خروج السيولة للكاش.', 'صعود BTC.D = تفضيل BTC على البدائل.', 'تراجعهما يفتح زخماً للعملات البديلة.'], 'takeaway': 'لا تحلل عملة بمعزل عن BTC.D وUSDT.D.', 'tag': '#تحليل_السوق'}]
def get_today_lesson() -> dict:
    return LESSONS[_dt_e.now(_tz_e.utc).date().toordinal() % len(LESSONS)]
LESSON = get_today_lesson()


def build_post_text(snap: dict) -> str:
    ls = float(snap.get("top_ls") or 0)
    lp = (ls / (1.0 + ls) * 100.0) if ls > 0 else 50.0
    sp = 100.0 - lp
    px = float(snap.get("btc_price") or 0)
    fn = float(snap.get("funding_pct") or 0)
    oi = float(snap.get("oi_b") or 0)
    pts = "\n".join(f"• {p}" for p in LESSON["points"])
    return (
        f"📘 {LESSON['title']}\n\n{LESSON['subtitle']}.\n\n"
        f"📊 قراءة بيتكوين الحية الآن:\n"
        f"• السعر: ${px:,.0f}\n"
        f"• نسبة الكبار L/S: {ls:.2f} (شراء {lp:.1f}% | بيع {sp:.1f}%)\n"
        f"• التمويل: {fn:+.3f}% | OI: ${oi:.2f}B\n\n"
        f"{pts}\n\n💡 الخلاصة: {LESSON['takeaway']}\n\n"
        f"⚠️ محتوى تعليمي لقراءة السوق فقط وليس نصيحة مالية.\n\n"
        f"\u200e#Crypto \u200e#BTC \u200e#المشتقات"
    )


def build_voice_script(snap: dict) -> str:
    l = get_today_lesson()
    ls = float(snap.get("top_ls") or 0)
    fn = float(snap.get("funding_pct") or 0)
    return f"{l['title']}. {l['subtitle']}. L/S {ls:.2f} | Funding {fn:+.3f}%. {l['takeaway']}"


def make_backdrop() -> Image.Image:
    base = Image.new("RGB", (W, H), (8, 12, 20))
    d = ImageDraw.Draw(base, "RGBA")
    for y in range(0, H, 4):
        t = y / H
        c = (int(8 + 6 * math.sin(t * math.pi)), int(12 + 10 * (1.0 - t)), int(20 + 18 * (1.0 - abs(t - 0.35))))
        d.rectangle([0, y, W, y + 4], fill=c)
    for gx in range(0, W, 90):
        d.line([(gx, 0), (gx, H)], fill=(255, 255, 255, 8), width=1)
    for gy in range(0, H, 90):
        d.line([(0, gy), (W, gy)], fill=(255, 255, 255, 8), width=1)
    d.ellipse([140, -180, 940, 420], fill=(14, 165, 233, 28))
    d.ellipse([240, 1300, 1080, 2050], fill=(16, 185, 129, 20))
    return base


def get_audio_dur(ffmpeg: str, path: Path) -> float:
    p = subprocess.run([ffmpeg, "-i", str(path)], stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
    for line in p.stderr.splitlines():
        if "Duration:" in line:
            h, m, s = line.split("Duration:")[1].split(",")[0].strip().split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)
    return 18.0


def render_lesson(snap: dict | None = None) -> tuple[Path, Path]:
    global LESSON
    LESSON = get_today_lesson()
    snap = snap or get_live_snapshot()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    txt_path = OUT_DIR / f"edu_pro_{LESSON['slug']}_{stamp}.txt"
    mp4_path = OUT_DIR / f"edu_pro_{LESSON['slug']}_{stamp}.mp4"
    txt_path.write_text(build_post_text(snap), encoding="utf-8")

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    fb, fr = find_font(True), find_font(False)
    fn_tag = ImageFont.truetype(fb, 30)
    fn_title = ImageFont.truetype(fb, 60)
    fn_sub = ImageFont.truetype(fr, 34)
    fn_big = ImageFont.truetype(fb, 84)
    fn_ml = ImageFont.truetype(fr, 26)
    fn_mv = ImageFont.truetype(fb, 38)
    fn_pt = ImageFont.truetype(fb, 34)
    fn_num = ImageFont.truetype(fb, 34)
    fn_cta = ImageFont.truetype(fb, 32)
    fn_sm = ImageFont.truetype(fr, 26)
    fn_xs = ImageFont.truetype(fr, 24)
    fn_thr = ImageFont.truetype(fb, 22)
    fn_th = ImageFont.truetype(fb, 30)

    backdrop = make_backdrop()
    ls = float(snap.get("top_ls") or 1.5)
    lp = ls / (1.0 + ls) * 100.0 if ls > 0 else 50.0
    sp = 100.0 - lp
    px_v = float(snap.get("btc_price") or 0)
    chg_v = float(snap.get("btc_chg_24h") or 0)
    fn_v = float(snap.get("funding_pct") or 0)
    oi_v = float(snap.get("oi_b") or 0)

    with tempfile.TemporaryDirectory() as td:
        vo = Path(td) / "vo.mp3"
        asyncio.run(edge_tts.Communicate(build_voice_script(snap), "ar-SA-HamedNeural", rate="+6%").save(str(vo)))
        dur = get_audio_dur(ffmpeg, vo) + 0.8
        n_fr = int(dur * FPS)

        tdraw = ImageDraw.Draw(backdrop)
        t_lines = wrap_ar(tdraw, LESSON["title"], fn_title, 920)
        s_lines = wrap_ar(tdraw, LESSON["subtitle"], fn_sub, 880)
        tk_lines = wrap_ar(tdraw, LESSON["takeaway"], fn_pt, 860)
        p_wrap = [wrap_ar(tdraw, p, fn_pt, 740) for p in LESSON["points"]]

        fd = Path(td) / "frames"
        fd.mkdir()
        for fi in range(n_fr):
            t = fi / FPS
            img = backdrop.copy()
            d = ImageDraw.Draw(img, "RGBA")

            pulse = 0.5 + 0.5 * math.sin(t * 5.0)
            d.rounded_rectangle([320, 74, 760, 134], radius=30, fill=(14, 165, 233, 30), outline=(56, 189, 248, 170), width=2)
            dr = int(7 + 3 * pulse)
            d.ellipse([714 - dr, 104 - dr, 714 + dr, 104 + dr], fill=(244, 63, 94, int(190 + 65 * pulse)))
            d.text((525, 104), shape_ar("تحليل وتعليم يومي  •  BTC"), font=fn_tag, fill=(186, 230, 253, 255), anchor="mm")

            y = 188
            for ln in t_lines[:2]:
                d.text((W // 2, y), shape_ar(ln), font=fn_title, fill=(248, 250, 252, 255), anchor="mm")
                y += 76
            y += 6
            for ln in s_lines[:2]:
                d.text((W // 2, y), shape_ar(ln), font=fn_sub, fill=(148, 163, 184, 255), anchor="mm")
                y += 46

            bp = ease_out((t - 0.3) / 1.8)
            hy1, hy2 = 380, 795
            d.rounded_rectangle([54, hy1, W - 54, hy2], radius=32, fill=(15, 23, 42, 235), outline=(56, 189, 248, 110), width=2)
            lsc = (250, 204, 21, 255) if ls >= 1.5 else (56, 189, 248, 255)
            d.text((W // 2, hy1 + 54), shape_ar("نسبة كبار المتداولين (L/S) الآن في بيتكوين"), font=fn_ml, fill=(148, 163, 184, 255), anchor="mm")
            d.text((W // 2, hy1 + 128), f"{ls * bp:.2f}", font=fn_big, fill=lsc, anchor="mm")

            bx1, bx2, by1, by2 = 96, W - 96, hy1 + 210, hy1 + 266
            bw = bx2 - bx1
            d.rounded_rectangle([bx1, by1, bx2, by2], radius=28, fill=(30, 41, 59, 255))
            sx = int(bx1 + bw * (0.5 + (lp / 100.0 - 0.5) * bp))
            d.rounded_rectangle([bx1, by1, max(bx1 + 28, sx), by2], radius=28, fill=(16, 185, 129, 240))
            if sx < bx2 - 28:
                d.rounded_rectangle([sx, by1, bx2, by2], radius=28, fill=(244, 63, 94, 230))
            tx = int(bx1 + bw * 0.60)
            d.line([(tx, by1 - 12), (tx, by2 + 12)], fill=(250, 204, 21, 255), width=4)
            d.text((tx, by1 - 24), shape_ar("خطر الازدحام 1.5"), font=fn_thr, fill=(250, 204, 21, 255), anchor="mm")
            d.text((bx1 + 12, by2 + 28), shape_ar(f"شراء {lp:.1f}%"), font=fn_ml, fill=(52, 211, 153, 255), anchor="lm")
            d.text((bx2 - 12, by2 + 28), shape_ar(f"بيع {sp:.1f}%"), font=fn_ml, fill=(251, 113, 133, 255), anchor="rm")

            my = hy2 - 64
            cc = (52, 211, 153, 255) if chg_v >= 0 else (251, 113, 133, 255)
            d.line([(96, my - 36), (W - 96, my - 36)], fill=(51, 65, 85, 180), width=2)
            for mx, ml, mv, mc in [
                (230, "السعر الحالي", f"${px_v:,.0f}" if px_v > 0 else "LIVE", (248, 250, 252, 255)),
                (540, "التمويل", f"{fn_v:+.3f}%", cc),
                (850, "العقود OI", f"${oi_v:.2f}B", (56, 189, 248, 255)),
            ]:
                d.text((mx, my - 10), shape_ar(ml), font=fn_xs, fill=(148, 163, 184, 255), anchor="mm")
                d.text((mx, my + 28), mv, font=fn_mv, fill=mc, anchor="mm")

            cy = 838
            for i, (st, lines) in enumerate(zip([1.8, 5.2, 8.8], p_wrap)):
                ap = ease_out((t - st) / 0.55)
                if ap > 0.01:
                    xo = int((1.0 - ap) * 80)
                    al = int(240 * ap)
                    d.rounded_rectangle([54 + xo, cy, W - 54 + xo, cy + 158], radius=26, fill=(15, 23, 42, al), outline=(56, 189, 248, int(170 * ap)), width=2)
                    bcx, bcy = W - 114 + xo, cy + 79
                    d.ellipse([bcx - 34, bcy - 34, bcx + 34, bcy + 34], fill=(14, 165, 233, al))
                    d.text((bcx, bcy), str(i + 1), font=fn_num, fill=(8, 12, 20, al), anchor="mm")
                    ty = cy + 79 - (len(lines) - 1) * 24
                    for ln in lines[:2]:
                        d.text((W - 172 + xo, ty), shape_ar(ln), font=fn_pt, fill=(241, 245, 249, al), anchor="rm")
                        ty += 48
                cy += 182

            tp = ease_out((t - 11.8) / 0.6)
            if tp > 0.01:
                ta = int(245 * tp)
                d.rounded_rectangle([54, 1396, W - 54, 1582], radius=28, fill=(6, 78, 59, int(130 * tp)), outline=(16, 185, 129, int(210 * tp)), width=3)
                d.text((W // 2, 1442), shape_ar("الخلاصة العملية"), font=fn_th, fill=(52, 211, 153, ta), anchor="mm")
                ty = 1496 if len(tk_lines) > 1 else 1516
                for ln in tk_lines[:2]:
                    d.text((W // 2, ty), shape_ar(ln), font=fn_pt, fill=(236, 253, 245, ta), anchor="mm")
                    ty += 44

            d.rounded_rectangle([54, 1618, W - 54, 1712], radius=24, fill=(30, 41, 59, 225), outline=(250, 204, 21, 150), width=2)
            d.text((W // 2, 1665), shape_ar("نفس التحليل والشرح يومياً في تليجرام  —  الرابط في البايو"), font=fn_cta, fill=(250, 204, 21, 255), anchor="mm")
            d.text((W // 2, 1756), shape_ar("محتوى تعليمي لقراءة السوق فقط  •  ليست توصية مالية"), font=fn_sm, fill=(148, 163, 184, 220), anchor="mm")

            prog = fi / max(1, n_fr - 1)
            d.rounded_rectangle([84, 1812, W - 84, 1822], radius=5, fill=(30, 41, 59, 220))
            if prog > 0.01:
                d.rounded_rectangle([84, 1812, int(84 + (W - 168) * prog), 1822], radius=5, fill=(56, 189, 248, 255))
            d.text((W // 2, 1862), "3LAA G  |  Binance Market Intelligence", font=fn_sm, fill=(100, 116, 139, 220), anchor="mm")
            img.save(fd / f"f_{fi:04d}.jpg", quality=92)

        subprocess.run([
            ffmpeg, "-y", "-framerate", str(FPS), "-i", str(fd / "f_%04d.jpg"), "-i", str(vo),
            "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "aevalsrc=0.04*sin(2*PI*55*t)*(0.5+0.5*sin(2*PI*0.8*t))",
            "-filter_complex", "[1:a]volume=1.05[vo];[2:a]lowpass=f=180,volume=0.25[bg];[vo][bg]amix=inputs=2:duration=first:dropout_transition=0[aout]",
            "-map", "0:v", "-map", "[aout]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(mp4_path),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return mp4_path, txt_path


if __name__ == "__main__":
    mp4, txt = render_lesson()
    print("OK VIDEO:", mp4)
    print("OK POST:", txt)
