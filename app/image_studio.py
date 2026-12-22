from __future__ import annotations

import io
import hashlib
import json
from pathlib import Path
from typing import Any

# Chart frame constants (Zone 3: x=520..1552, y=130..810)
CHART_X0, CHART_X1 = 520, 1552
CHART_Y0, CHART_Y1 = 130, 810

IMAGE_TYPES = {
    "bitcoin_market_analysis": "bitcoin market analysis",
    "altcoin_analysis": "altcoin analysis",
    "crypto_news_visual": "crypto news visual",
    "educational_infographic": "educational infographic",
    "article_cover": "article cover",
    "market_sentiment": "market sentiment",
    "trading_concept": "trading concept",
}

from arabic_reshaper import reshape
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont

from app.image_providers import ImageProviderManager
from app.model_manager import ModelManager


def _arabic(text: str) -> str:
    """Reshape Arabic text and apply BIDI for correct visual rendering."""
    return get_display(reshape(text))


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a font preferring Segoe UI on Windows, falling back to DejaVu."""
    # Windows Segoe UI variants
    segoe_bold = r"C:\Windows\Fonts\segoeuib.ttf"
    segoe_regular = r"C:\Windows\Fonts\segoeui.ttf"
    # Arabic-supporting fallbacks
    tahoma_bold = r"C:\Windows\Fonts\tahomabd.ttf"
    tahoma_regular = r"C:\Windows\Fonts\tahoma.ttf"
    # DejaVu as further fallback
    dejavu_bold = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    dejavu = "DejaVuSans.ttf"

    candidates = []
    if bold:
        candidates = [segoe_bold, tahoma_bold, dejavu_bold]
    else:
        candidates = [segoe_regular, tahoma_regular, dejavu]

    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Alias for _font - loaded for backward compatibility."""
    return _font(size, bold=bold)


def _format_price(price: float) -> str:
    """Format price cleanly: $X,XXX.XX for >= 1, $0.XXXX for small coins."""
    if price >= 1:
        return f"${price:,.2f}"
    elif price >= 0.0001:
        return f"${price:.4f}"
    else:
        return f"${price:.6f}"


def _trend_arabic(trend: str) -> str:
    """Return Arabic trend label matching English keys BULLISH/BEARISH/NEUTRAL."""
    t = str(trend).upper()
    if t == "BULLISH":
        return _arabic("صاعد")
    elif t == "BEARISH":
        return _arabic("هابط")
    else:
        return _arabic("عرضي")


def _rsi_arabic_state(rsi: float) -> tuple[str, str]:
    """Return (Arabic state label, state color) based on RSI value.

    RSI-based Arabic momentum states:
    - تشبع شرائي >= 70
    - تشبع بيعي <= 30
    - زخم إيجابي >= 55
    - زخم سلبي <= 45
    - else متوازن
    """
    if rsi >= 70:
        return ("تشبع شرائي", "#ef4444")  # rose red
    elif rsi <= 30:
        return ("تشبع بيعي", "#22c55e")  # emerald green
    elif rsi >= 55:
        return ("زخم إيجابي", "#27c98a")  # emerald green
    elif rsi <= 45:
        return ("زخم سلبي", "#f59e0b")  # amber
    else:
        return ("متوازن", "#6b7280")  # slate gray


def _draw_glass_panel(
    draw: ImageDraw,
    x0: float, y0: float, x1: float, y1: float,
    radius: int,
    fill_color: tuple[int, int, int, int],
    outline_color: tuple[int, int, int, int],
    width: int = 2,
) -> None:
    """Draw a glassmorphic rounded panel using RGBA compositing."""
    # Draw the filled rounded rectangle in RGBA
    draw.rounded_rectangle((x0, y0, x1, y1), radius, fill=(*fill_color[:3], fill_color[3] if len(fill_color) > 3 else 255), width=0)
    # Draw the outline
    if outline_color and width > 0:
        draw.rounded_rectangle((x0, y0, x1, y1), radius, outline=(*outline_color[:3], outline_color[3] if len(outline_color) > 3 else 255), width=width)


def _draw_pill_badge(
    draw: ImageDraw,
    x: float, y: float, width: float, height: float,
    radius: int,
    text: str,
    fill_color: tuple[int, int, int],
    text_color: tuple[int, int, int],
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> None:
    """Draw a rounded pill-shaped badge with text centered using anchor='mm'."""
    # Draw the pill background: rounded rectangle with fixed size
    pill_x0 = x - width / 2
    pill_y0 = y - height / 2
    pill_x1 = x + width / 2
    pill_y1 = y + height / 2

    draw.rounded_rectangle((pill_x0, pill_y0, pill_x1, pill_y1), radius, fill=fill_color)

    # Draw text centered within the pill using anchor="mm"
    draw.text((x, y), text, fill=text_color, font=font, anchor="mm")


def render_chart_cover(report: dict[str, Any], chart_png: bytes) -> bytes:
    """Render a flagship 1600x900 Arabic crypto infographic card.

    Zones:
    - Header (y=26..102): sleek RTL with pill badges + accent line
    - Left Glass Panel (x=44..496, y=126..830): trend + S/R + RSI + mini-cards
    - Right Chart Area (x=520..1556, y=126..830): chart at 1016x684 inside rounded frame
    """
    if not report.get("report_id") or not report.get("candles") or not report.get("indicators"):
        raise ValueError("chart_report_incomplete")
    try:
        chart_src = Image.open(io.BytesIO(chart_png)).convert("RGBA")
    except (OSError, ValueError) as exc:
        raise ValueError("chart_png_invalid") from exc

    if len(report.get("candles") or []) >= 5:
        try:
            from app.engines.liquidation_map import fetch_liquidation_map
            from app.pro_chart_card import render_pro_cover
            _lm = fetch_liquidation_map(str(report.get("symbol") or ""), report.get("last_price")) or {}
            _lg = str(report.get("lang") or "ar").lower()
            return render_pro_cover(report, _lm, lang=_lg)
        except Exception as _pe:
            log.warning("pro_chart_cover_fallback", extra={"error": str(_pe)})
    width, height = 1600, 900
    image = Image.new("RGBA", (width, height), (10, 18, 34, 210))
    draw = ImageDraw.Draw(image)

    # ── Zone 1: Header (y=26..102) ──────────────────────────────────────────
    # Remove rigid full-width box border. Draw sleek rounded pill badges left,
    # Arabic title "تحليل السوق الذكي" right, subtle horizontal accent at y=104.
    HEADER_Y0, HEADER_Y1 = 26, 102

    # Top translucent bar
    draw.rectangle((0, HEADER_Y0, width - 1, HEADER_Y1 - 1), fill=(10, 18, 34, 220))
    # Subtle horizontal accent line at y=104
    draw.rectangle((0, HEADER_Y1, width - 1, HEADER_Y1 + 2), fill=(100, 210, 200, 50))

    # LEFT: sleek rounded pill badges for symbol and interval
    if report.get("symbol") and report.get("interval"):
        # Symbol badge
        symbol_text = report["symbol"]
        symbol_bbox = draw.textbbox((0, 0), symbol_text, font=_font(20, bold=True))
        symbol_tw = symbol_bbox[2] - symbol_bbox[0]
        symbol_pill_x = 36
        symbol_pill_y = HEADER_Y0 + 30
        symbol_pill_w = symbol_tw + 28
        symbol_pill_h = 28
        draw.rounded_rectangle(
            (symbol_pill_x - symbol_pill_w / 2, symbol_pill_y - symbol_pill_h / 2,
             symbol_pill_x + symbol_pill_w / 2, symbol_pill_y + symbol_pill_h / 2),
            14, fill=(34, 197, 94)
        )
        draw.text((symbol_pill_x, symbol_pill_y), symbol_text, fill=(255, 255, 255), font=_font(20, bold=True), anchor="mm")

        # Divider •
        draw.text((symbol_pill_x + symbol_pill_w / 2 + 8, symbol_pill_y), "•", fill=(180, 210, 240), font=_font(20, bold=True), anchor="lm")

        # Interval badge
        interval_text = report["interval"]
        interval_bbox = draw.textbbox((0, 0), interval_text, font=_font(16, bold=True))
        interval_tw = interval_bbox[2] - interval_bbox[0]
        interval_pill_x = symbol_pill_x + symbol_pill_w / 2 + 8 + 8 + interval_tw
        interval_pill_y = HEADER_Y0 + 30
        interval_pill_w = interval_tw + 28
        interval_pill_h = 28
        draw.rounded_rectangle(
            (interval_pill_x - interval_pill_w / 2, interval_pill_y - interval_pill_h / 2,
             interval_pill_x + interval_pill_w / 2, interval_pill_y + interval_pill_h / 2),
            14, fill=(52, 155, 235)
        )
        draw.text((interval_pill_x, interval_pill_y), interval_text, fill=(255, 255, 255), font=_font(16, bold=True), anchor="mm")

    # RIGHT: Arabic "تحليل السوق الذكي" in bold 28px
    arabic_title = _arabic("تحليل السوق الذكي")
    title_bbox = draw.textbbox((0, 0), arabic_title, font=_font(28, bold=True))
    title_width = title_bbox[2] - title_bbox[0]
    title_x = width - 36 - title_width
    draw.text((title_x, HEADER_Y0 + 22), arabic_title, fill="#f4f7fb", font=_font(28, bold=True))

    # "BINANCE MARKET INTELLIGENCE" badge on far right
    draw.text((width - 36, HEADER_Y0 + 22), "BINANCE MARKET INTELLIGENCE", fill="#7bdccb", font=_font(20, bold=True))

    # ── Zone 2: Left Glass Panel (x=44..496, y=126..830) ────────────────────
    LEFT_X0, LEFT_X1 = 44, 496
    LEFT_Y0, LEFT_Y1 = 126, 830

    # Draw glassmorphic rounded card
    _draw_glass_panel(
        draw, LEFT_X0, LEFT_Y0, LEFT_X1, LEFT_Y1,
        radius=20,
        fill_color=(10, 18, 34, 220),
        outline_color=(100, 210, 200, 80),
        width=2,
    )

    if report is not None:
        trend = str(report.get("trend", "unknown")).upper()

        # Trend color mapping
        trend_arabic_map = {"BULLISH": _arabic("صاعد"), "BEARISH": _arabic("هابط"), "NEUTRAL": _arabic("عرضي")}
        trend_val = trend_arabic_map.get(trend, _arabic("عرضي"))

        accent_color_map = {"BULLISH": (34, 197, 94),   # emerald
                            "BEARISH": (239, 68, 68),     # rose
                            "NEUTRAL": (245, 158, 11)}    # amber
        accent_color = accent_color_map.get(trend, (245, 158, 11))
        # 5px vertical accent bar on right edge
        draw.rectangle((LEFT_X1 - 5, LEFT_Y0 + 5, LEFT_X1, LEFT_Y1 - 5), fill=(*accent_color, 210))

        # ── Hero block (y=148..275) ───────────────────────────────────────
        hero_y = 148

        # Right-aligned "السعر сейчас" label near right edge
        price_label = _arabic("السعر الحالي")
        label_bbox = draw.textbbox((0, 0), price_label, font=_font(20))
        label_width = label_bbox[2] - label_bbox[0]
        draw.text((LEFT_X1 - 20 - label_width, hero_y), price_label, fill="#94a3b8", font=_font(20))

        # Large bold price (44px) right-aligned
        price_str = _format_price(float(report["last_price"]))
        price_bbox = draw.textbbox((0, 0), price_str, font=_font(44, bold=True))
        price_width = price_bbox[2] - price_bbox[0]
        price_x = LEFT_X1 - 20 - price_width
        # Ensure price doesn't touch the pill (keep at least 8px gap)
        pill_center_x = LEFT_X1 - 120 + 114 / 2  # pill at x=68, center=120
        if price_x > pill_center_x - 100:  # prevent overlap
            price_x = pill_center_x - 100
        draw.text((price_x, hero_y + 40), price_str, fill="#f4f7fb", font=_font(44, bold=True))

        # Centered trend pill badge (w=114, h=38) on the LEFT at x=68, y=192
        # NEVER touches the price
        pill_y = hero_y + 92  # position so pill center is at y ≈ 192
        _draw_pill_badge(
            draw, 68 + 114 / 2, pill_y, 114, 38, 16,
            trend_val, accent_color, (255, 255, 255), _font(18, bold=False)
        )

        # ── Widget 1: Support-Resistance Range Bar (y=295..405) ────────────
        # Label right-aligned
        ws_label = _arabic("نطاق الدعم والمقاومة")
        ws_label_bbox = draw.textbbox((0, 0), ws_label, font=_font(16))
        ws_label_width = ws_label_bbox[2] - ws_label_bbox[0]
        draw.text((LEFT_X1 - 20 - ws_label_width, 295), ws_label, fill="#88a0b8", font=_font(16))

        # Rounded track: x=72..468, h=10 at y=323
        track_y = 323
        track_h = 10
        track_x0, track_x1 = 72, 468
        # Draw track background
        draw.rounded_rectangle((track_x0, track_y, track_x1, track_y + track_h), radius=5, fill=(50, 55, 70, 200))

        # Position dot proportionally for last_price between support and resistance
        support_val = float(report.get("levels", {}).get("support")) if (report.get("levels") or {}).get("support") is not None else None
        resistance_val = float(report.get("levels", {}).get("resistance")) if (report.get("levels") or {}).get("resistance") is not None else None
        last_price = float(report["last_price"])

        if support_val is not None and resistance_val is not None and resistance_val > support_val:
            # Clamp last_price to [support, resistance]
            clamped = max(support_val, min(resistance_val, last_price))
            # Proportional position
            ratio = (clamped - support_val) / (resistance_val - support_val)
            ratio = max(0.0, min(1.0, ratio))
            dot_x = track_x0 + ratio * (track_x1 - track_x0)
            dot_y = track_y + track_h / 2
            # Glowing dot
            draw.ellipse((dot_x - 8, dot_y - 8, dot_x + 8, dot_y + 8), fill=accent_color)
            draw.ellipse((dot_x - 5, dot_y - 5, dot_x + 5, dot_y + 5), fill=(255, 255, 255))

        # Support value below (cyan)
        support_y = track_y + track_h + 30
        support_price_str = _format_price(support_val) if support_val is not None else "—"
        draw.text((track_x0 + 8, support_y), _arabic("الدعم"), fill="#6cc7d7", font=_font(14))
        draw.text((track_x0 + 8 + 120, support_y), support_price_str, fill="#6cc7d7", font=_font(14))
        # Resistance value below (coral)
        resistance_y = support_y + 30
        resistance_price_str = _format_price(resistance_val) if resistance_val is not None else "—"
        draw.text((track_x0 + 8, resistance_y), _arabic("المقاومة"), fill="#f39b67", font=_font(14))
        draw.text((track_x0 + 8 + 120, resistance_y), resistance_price_str, fill="#f39b67", font=_font(14))

        # ── Widget 2: RSI Momentum Gauge Bar (y=430..535) ────────────────
        # Label right-aligned
        rsi_label = _arabic("مؤشر الزخم")
        rsi_label_bbox = draw.textbbox((0, 0), rsi_label, font=_font(16))
        rsi_label_width = rsi_label_bbox[2] - rsi_label_bbox[0]
        draw.text((LEFT_X1 - 20 - rsi_label_width, 430), rsi_label, fill="#88a0b8", font=_font(16))

        # RSI value + momentum state
        indicators = report.get("indicators", {})
        rsi_value = None
        if "rsi14" in indicators and indicators["rsi14"]:
            rsi_value = next((float(v) for v in reversed(indicators["rsi14"]) if v is not None), None)
        elif "rsi" in indicators and indicators["rsi"]:
            rsi_value = float(indicators["rsi"])

        if rsi_value is not None:
            rsi_display = f"{rsi_value:.0f}"
            momentum_state, momentum_color = _rsi_arabic_state(rsi_value)
            # RSI text: "f"{rsi_value:.0f}  " + _arabic(momentum_state)" left-aligned
            rsi_text = f"{rsi_display}  {_arabic(momentum_state)}"
            rsi_bbox = draw.textbbox((0, 0), rsi_text, font=_font(18))
            rsi_text_width = rsi_bbox[2] - rsi_bbox[0]
            draw.text((LEFT_X0 + 20, 458), rsi_text, fill=momentum_color, font=_font(18))

            # 3-zone rounded bar: 0-30 emerald, 30-70 slate, 70-100 rose
            gauge_y = 500  # below the text
            gauge_h = 10
            gauge_x0, gauge_x1 = 72, 468
            zone_width = (gauge_x1 - gauge_x0) / 3

            # Zone 1: 0-30 emerald
            draw.rounded_rectangle((gauge_x0, gauge_y, gauge_x0 + zone_width, gauge_y + gauge_h), radius=5, fill="#22c55e")
            # Zone 2: 30-70 slate
            draw.rounded_rectangle((gauge_x0 + zone_width, gauge_y, gauge_x0 + 2 * zone_width, gauge_y + gauge_h), fill="#64728b")
            # Zone 3: 70-100 rose
            draw.rounded_rectangle((gauge_x0 + 2 * zone_width, gauge_y, gauge_x1, gauge_y + gauge_h), fill="#ef4444")

            # Glowing marker dot at rsi_value position
            if rsi_value <= 30:
                marker_x = gauge_x0 + (rsi_value / 30) * zone_width
            elif rsi_value <= 70:
                marker_x = gauge_x0 + zone_width + ((rsi_value - 30) / 40) * zone_width
            else:
                marker_x = gauge_x0 + 2 * zone_width + ((rsi_value - 70) / 30) * zone_width
            marker_y = gauge_y + gauge_h / 2
            draw.ellipse((marker_x - 6, marker_y - 6, marker_x + 6, marker_y + 6), fill="#fcd34d")
            draw.ellipse((marker_x - 4, marker_y - 4, marker_x + 4, marker_y + 4), fill="#1e293b")

        # ── Widget 3: Liquidity & Orderbook Mini-Cards (y=565..683) ──────
        left_card_x, left_card_y, left_card_w, left_card_h = LEFT_X0 + 20, 565, 196, 118
        right_card_x = left_card_x + left_card_w + 20
        draw.rounded_rectangle((left_card_x, left_card_y, left_card_x + left_card_w, left_card_y + left_card_h), radius=14, fill=(10, 20, 40, 200))
        draw.rounded_rectangle((right_card_x, left_card_y, right_card_x + left_card_w, left_card_y + left_card_h), radius=14, fill=(10, 20, 40, 200))
        lm = {}
        try:
            from app.engines.liquidation_map import fetch_liquidation_map
            sym_r = str(report.get("symbol") or "").strip()
            if sym_r:
                lm = fetch_liquidation_map(sym_r, last_price) or {}
        except Exception:
            lm = {}
        if lm.get("short_liq_50x") and lm.get("long_liq_50x"):
            draw.text((left_card_x + 10, left_card_y + 10), _arabic("مناطق التصفية"), fill="#cbd5e1", font=_font(14))
            draw.text((left_card_x + 10, left_card_y + 34), f"S: {_format_price(lm['short_liq_50x'])}-{_format_price(lm['short_liq_25x'])}", fill="#22c55e", font=_font(11))
            draw.text((left_card_x + 10, left_card_y + 56), f"L: {_format_price(lm['long_liq_50x'])}-{_format_price(lm['long_liq_25x'])}", fill="#ef4444", font=_font(11))
            if lm.get("top_ls_ratio") is not None:
                draw.text((left_card_x + 10, left_card_y + 80), f"Top L/S: {lm['top_ls_ratio']} ({lm.get('top_long_pct',0)}%)", fill="#6cc7d7", font=_font(11))
        else:
            draw.text((left_card_x + 10, left_card_y + 10), _arabic("حالة السوق"), fill="#cbd5e1", font=_font(14))
            tk = "زخم شرائي" if (rsi_value or 50) >= 70 else ("ضغط بيعي" if (rsi_value or 50) <= 30 else "نطاق عرضي")
            draw.text((left_card_x + 10, left_card_y + 35), _arabic(tk), fill="#f472b6", font=_font(13))
        if lm.get("bid_wall_price") and lm.get("ask_wall_price"):
            draw.text((right_card_x + 10, left_card_y + 10), _arabic("الدفتر & CVD"), fill="#cbd5e1", font=_font(14))
            draw.text((right_card_x + 10, left_card_y + 34), f"Bid: {_format_price(lm['bid_wall_price'])} ({lm.get('bid_wall_k',0)}K)", fill="#22c55e", font=_font(11))
            draw.text((right_card_x + 10, left_card_y + 56), f"Ask: {_format_price(lm['ask_wall_price'])} ({lm.get('ask_wall_k',0)}K)", fill="#ef4444", font=_font(11))
            cvd_v = lm.get("cvd_12h_pct")
            ob_v = lm.get("ob_imbalance_pct", 0)
            cvd_s = f"{cvd_v:+}%" if cvd_v is not None else "—"
            draw.text((right_card_x + 10, left_card_y + 78), f"OB {ob_v:+}% | CVD {cvd_s}", fill="#a78bfa", font=_font(11))
            bx0, by0, bw = right_card_x + 10, left_card_y + 100, left_card_w - 20
            draw.rounded_rectangle((bx0, by0, bx0 + bw, by0 + 6), radius=3, fill="#334155")
            ratio_b = max(0.05, min(0.95, 0.5 + (float(cvd_v or 0) / 100.0)))
            draw.rounded_rectangle((bx0, by0, bx0 + int(bw * ratio_b), by0 + 6), radius=3, fill="#22c55e" if (cvd_v or 0) >= 0 else "#ef4444")
        else:
            draw.text((right_card_x + 10, left_card_y + 10), _arabic("المتوسط السعري"), fill="#cbd5e1", font=_font(14))
            indicators = report.get("indicators", {})
            ema20_val = float(indicators["ema20"][int(report.get("candle_count", 1)) - 1]) if indicators.get("ema20") else None
            ema_s = _format_price(ema20_val) if ema20_val is not None else "—"
            pct_c = ((ema20_val - last_price) / last_price * 100) if ema20_val and last_price else 0
            draw.text((right_card_x + 10, left_card_y + 35), f"{ema_s} {pct_c:+.1f}%", fill="#a78bfa", font=_font(13))
        footer_y = 740
        footer_text = _arabic("تحليل سيولة وبنية سوقية للأغراض التعليمية فقط")
        footer_bbox = draw.textbbox((0, 0), footer_text, font=_font(13))
        footer_width = footer_bbox[2] - footer_bbox[0]
        draw.text(((width - footer_width) / 2, footer_y), footer_text, fill="#64748b", font=_font(13))

        # Clean if report is None fallback already handled above
    else:
        # Clean Arabic fallback when report is None
        draw.text((LEFT_X0 + 20, LEFT_Y0 + 20), _arabic("لا يوجد تقرير"), fill="#aab9ce", font=_font(20))
        draw.text((LEFT_X0 + 20, LEFT_Y0 + 60), _arabic("يرجى تزويد التقرير لتحليل البيانات"), fill="#aab9ce", font=_font(20))

    # ── Zone 3: Right Chart Area (x=520..1556, y=126..830) ────────────────
    # Resize chart to fit (1016, 684) cleanly inside rounded-corner glass frame (radius=20)
    CHART_AREA_X0, CHART_AREA_X1 = 520, 1556
    CHART_AREA_Y0, CHART_AREA_Y1 = 126, 830

    target_w, target_h = 1016, 684

    # Resize the source chart to target dimensions
    chart_resized = chart_src.resize((target_w, target_h), Image.Resampling.LANCZOS)

    # Create mask with rounded rectangle for alpha compositing
    chart_mask = Image.new("L", chart_resized.size, 0)
    mask_draw = ImageDraw.Draw(chart_mask)
    mask_draw.rounded_rectangle((0, 0, target_w - 1, target_h - 1), radius=20, fill=255)

    # Position chart centered within the frame area
    x_offset = CHART_AREA_X0 + (CHART_AREA_X1 - CHART_AREA_X0 - target_w) // 2
    y_offset = CHART_AREA_Y0 + (CHART_AREA_Y1 - CHART_AREA_Y0 - target_h) // 2

    # Clear the chart area with glass background first
    draw.rounded_rectangle((CHART_AREA_X0, CHART_AREA_Y0, CHART_AREA_X1, CHART_AREA_Y1), 20, fill=(10, 18, 34, 220), outline=None)

    # Paste chart using the rounded rect mask for clean alpha blending
    background_rgba = image  # already RGBA
    background_rgba.paste(chart_resized, (x_offset, y_offset), chart_mask)

    # Convert back to RGB for PNG save (discard alpha)
    image = background_rgba.convert("RGB")

    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


class ImageStudioService:
    def __init__(self, artifact_dir: str | Path = "data/images",
                 providers: ImageProviderManager | None = None,
                 model_manager: ModelManager | None = None) -> None:
        self.artifact_dir = Path(artifact_dir)
        self.providers = providers or ImageProviderManager()
        self.model_manager = model_manager

    def create_chart_cover(self, report: dict[str, Any], chart_png: bytes) -> dict[str, Any]:
        report_id = str(report.get("report_id", ""))
        if len(report_id) != 64 or any(char not in "0123456789abcdef" for char in report_id):
            raise ValueError("chart_report_id_invalid")
        image_id = hashlib.sha256(f"chart-cover:{report_id}".encode()).hexdigest()
        image_png = render_chart_cover(report, chart_png)
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        image_path = self.artifact_dir / f"{image_id}.png"
        metadata_path = self.artifact_dir / f"{image_id}.json"
        metadata = {
            "image_id": image_id,
            "chart_report_id": report_id,
            "symbol": report["symbol"],
            "market_type": report["market_type"],
            "interval": report["interval"],
            "image_url": f"/api/image-studio/chart-covers/{image_id}.png",
            "rendering_type": "programmatic_template",
            "ai_generated": False,
            "mime_type": "image/png",
        }
        image_tmp, metadata_tmp = image_path.with_suffix(".png.tmp"), metadata_path.with_suffix(".json.tmp")
        image_tmp.write_bytes(image_png)
        metadata_tmp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        image_tmp.replace(image_path)
        metadata_tmp.replace(metadata_path)
        return metadata

    def create_ai_visual(self, image_type: str, prompt: str, *,
                         provider_name: str | None = None,
                         report: dict[str, Any] | None = None,
                         chart_png: bytes | None = None,
                         model_id: str | None = None) -> dict[str, Any]:
        if image_type not in IMAGE_TYPES:
            raise ValueError("image_type_invalid")
        if not isinstance(prompt, str) or not 3 <= len(prompt.strip()) <= 600:
            raise ValueError("image_prompt_invalid")
        if (report is None) != (chart_png is None):
            raise ValueError("chart_and_report_must_be_paired")

        # Vary the default composition by image_type and market direction so each
        # generated image has a distinct visual style rather than repeating the same
        # "Abstract crypto market editorial artwork".
        direction_mood = ""
        if report is not None:
            trend = str(report.get("trend", "unknown")).upper()
            if trend == "BULLISH":
                direction_mood = " bullish momentum, rising candles, upward trajectory, "
            elif trend == "BEARISH":
                direction_mood = " bearish pressure, declining candles, downward trend, "
            elif trend == "LIQUIDITY":
                direction_mood = " liquidity vacuum, order flow concentration, "
        image_type_modifiers = {
            "bitcoin_market_analysis": "bitcoin-dominant composition, ",
            "altcoin_analysis": "altcoin-diverse ecosystem, ",
            "crypto_news_visual": "breaking-news alert banner style, ",
            "educational_infographic": "educational diagram style, ",
            "article_cover": "magazine-cover layout, ",
            "market_sentiment": "sentiment-color-coded abstract, ",
            "trading_concept": "trading-concept schematic, ",
        }
        type_prefix = image_type_modifiers.get(image_type, "")

        composed_prompt = (
            f"Create {type_prefix}polished editorial illustration {direction_mood}"
            f"for {IMAGE_TYPES[image_type]}. {prompt.strip()}. "
            "Professional unified dark navy and teal visual identity, premium studio lighting, "
            "clear composition, no text, no letters, no numerals, no logos, no charts, no axes, "
            "no prices, no financial figures, no fake trading interface. Artwork is background only."
        )

        if model_id is not None:
            if self.model_manager is None:
                raise RuntimeError("model_manager_not_configured")
            provider_name_resolved, artwork, gen_metadata = self.model_manager.generate(
                model_id, composed_prompt,
                width=1600, height=900,
            )
        else:
            provider_name_resolved, artwork = self.providers.generate(
                composed_prompt, provider_name=provider_name,
                width=1600, height=900,
            )
        gen_metadata = {"provider": provider_name_resolved, "ai_generated": True,
                "rendering_type": "ai_artwork_with_programmatic_overlay"}
        metadata_extra = {}
        if report is not None:
            metadata_extra["market_data_source"] = str(report.get("source") or "Binance public klines")
            metadata_extra["market_data_time"] = str(report.get("latest_candle_time") or "")

        try:
            background = Image.open(io.BytesIO(artwork)).convert("RGBA")
        except (OSError, ValueError) as exc:
            raise ValueError("image_provider_image_invalid") from exc
        background = background.resize((1600, 900), Image.Resampling.LANCZOS)
        draw = ImageDraw.Draw(background)

        # --- Strict 1600x900 layout: 3 non-overlapping zones ---

        # Zone 1: Top Header Band y=32..115 (height=84), full width - NO KPI pills or extra boxes in y=0..130
        HEADER_Y0, HEADER_Y1 = 32, 115
        draw.rectangle((0, HEADER_Y0, 1599, HEADER_Y1 - 1), fill="#0b1220")
        draw.rectangle((24, HEADER_Y0 + 8, 1576, HEADER_Y1 - 24), fill="#161d34", outline="#4bc8b5", width=1)

        # Arabic title on left + BINANCE MARKET INTELLIGENCE badge on right
        if report is not None:
            # LEFT: symbol • interval in bold (NOT wrapped in _arabic() to avoid bidi bug)
            if report.get("symbol") and report.get("interval"):
                symbol_left = f"{report['symbol']}  •  {report['interval']}"
                draw.text((36, HEADER_Y0 + 14), symbol_left, fill="#f4f7fb", font=_font(28, bold=True))

            # RIGHT: Arabic "تحليل السوق" (in _arabic() only, no mixing with symbol/interval)
            arabic_title = _arabic("تحليل السوق")
            draw.text((1100, HEADER_Y0 + 14), arabic_title, fill="#f4f7fb", font=_font(28, bold=True))
        else:
            draw.text((36, HEADER_Y0 + 14), _arabic("تحليل السوق"), fill="#f4f7fb", font=_font(28, bold=True))
            draw.text((1100, HEADER_Y0 + 14), "BINANCE MARKET INTELLIGENCE", fill="#7bdccb", font=_font(20, bold=True))

        # Zone 2: Left Glassmorphic Info Card x=48..490, y=130..810 — ONE single card, 6 rows with ≥90px vertical spacing
        LEFT_X0, LEFT_X1 = 48, 490
        LEFT_Y0, LEFT_Y1 = 130, 810
        draw.rounded_rectangle((LEFT_X0, LEFT_Y0, LEFT_X1, LEFT_Y1), 20, fill="#0b1424", outline="#2b425f", width=2)

        # Format helpers
        def format_price(p: float) -> str:
            """Format price: $X,XXX.XX for >= 1, $0.XXXX for small coins, $0.000001+ for tiny."""
            if p >= 1:
                return f"${p:,.2f}"
            elif p >= 0.0001:
                return f"${p:.4f}"
            else:
                return f"${p:.6f}"

        if report is not None:
            trend = str(report.get("trend", "unknown")).upper()
            trend_arabic_map = {"BULLISH": _arabic("صاعد"), "BEARISH": _arabic("هابط"), "NEUTRAL": _arabic("عرضي")}
            trend_val = trend_arabic_map.get(trend, _arabic("عرضي"))

            # Trend accent bar on right edge of left card (5px wide, colored by trend)
            accent_color_map = {"BULLISH": (34, 197, 94),   # emerald #22c55e
                                "BEARISH": (239, 68, 68),     # rose #ef4444
                                "NEUTRAL": (245, 158, 11)}    # amber #f59e0b
            # Draw 5px vertical accent bar on right edge
            accent_color = accent_color_map.get(trend, (245, 158, 11))
            draw.rectangle((LEFT_X1 - 5, LEFT_Y0 + 5, LEFT_X1, LEFT_Y1 - 5), fill=(*accent_color, 210))

            # Parse RSI from indicators if available
            indicators = report.get("indicators", {})
            rsi_value = None
            if "rsi14" in indicators and indicators["rsi14"]:
                rsi_value = next((float(v) for v in reversed(indicators["rsi14"]) if v is not None), None)
            elif "rsi" in indicators and indicators["rsi"]:
                rsi_value = float(indicators["rsi"])

            # Hero block: "السعر الآن" right-aligned, large bold price, colored pill badge for trend
            # Hero y-level
            # --- Hero Block (y=148..265) ---
            last_price = float(report["last_price"])
            price_str = f"${last_price:,.2f}" if last_price >= 1 else (f"${last_price:.4f}" if last_price >= 0.0001 else f"${last_price:.6f}")
            lbl_price = _arabic("السعر الحالي")
            bb_lbl = draw.textbbox((0, 0), lbl_price, font=_font(18))
            draw.text((LEFT_X1 - 24 - (bb_lbl[2] - bb_lbl[0]), 148), lbl_price, fill="#94a3b8", font=_font(18))

            bb_p = draw.textbbox((0, 0), price_str, font=_font(42, bold=True))
            draw.text((LEFT_X1 - 24 - (bb_p[2] - bb_p[0]), 182), price_str, fill="#f8fafc", font=_font(42, bold=True))

            # Centered trend pill on the LEFT of hero block (zero overlap)
            px0, py0, pw, ph = LEFT_X0 + 22, 186, 112, 38
            draw.rounded_rectangle((px0, py0, px0 + pw, py0 + ph), radius=19, fill=(*accent_color, 235))
            draw.text((px0 + pw // 2, py0 + ph // 2), trend_val, fill="#ffffff", font=_font(18, bold=True), anchor="mm")

            # --- Widget 1: Support <-> Resistance Range Bar (y=268..390) ---
            levels = report.get("levels") or {}
            sup = float(levels["support"]) if levels.get("support") else None
            res = float(levels["resistance"]) if levels.get("resistance") else None
            draw.rectangle((LEFT_X0 + 20, 260, LEFT_X1 - 20, 261), fill=(255, 255, 255, 25))
            lbl_rng = _arabic("نطاق الدعم والمقاومة")
            bb_r = draw.textbbox((0, 0), lbl_rng, font=_font(17))
            draw.text((LEFT_X1 - 24 - (bb_r[2] - bb_r[0]), 278), lbl_rng, fill="#cbd5e1", font=_font(17))

            tx0, tx1, ty0, ty1 = LEFT_X0 + 24, LEFT_X1 - 24, 318, 328
            draw.rounded_rectangle((tx0, ty0, tx1, ty1), radius=5, fill=(30, 41, 59, 230))
            if sup is not None and res is not None and res > sup:
                ratio = max(0.0, min(1.0, (last_price - sup) / (res - sup)))
                mx = int(tx0 + ratio * (tx1 - tx0))
                draw.rounded_rectangle((tx0, ty0, max(tx0 + 10, mx), ty1), radius=5, fill=(34, 211, 238, 210))
                draw.ellipse((mx - 10, ty0 - 5, mx + 10, ty1 + 5), fill=(*accent_color, 110))
                draw.ellipse((mx - 6, ty0 - 1, mx + 6, ty1 + 1), fill="#ffffff", outline=accent_color, width=2)
            sup_s = (f"${sup:,.2f}" if sup >= 1 else f"${sup:.4f}") if sup is not None else "-"
            res_s = (f"${res:,.2f}" if res >= 1 else f"${res:.4f}") if res is not None else "-"
            draw.text((tx0, 344), sup_s, fill="#22d3ee", font=_font(16, bold=True))
            bb_res = draw.textbbox((0, 0), res_s, font=_font(16, bold=True))
            draw.text((tx1 - (bb_res[2] - bb_res[0]), 344), res_s, fill="#fb7185", font=_font(16, bold=True))
            lbl_sr = _arabic("دعم")
            lbl_rs = _arabic("مقاومة")
            draw.text((tx0, 368), lbl_sr, fill="#64748b", font=_font(13))
            bb_lrs = draw.textbbox((0, 0), lbl_rs, font=_font(13))
            draw.text((tx1 - (bb_lrs[2] - bb_lrs[0]), 368), lbl_rs, fill="#64748b", font=_font(13))

            # --- Widget 2: RSI Momentum Gauge (y=402..520) ---
            draw.rectangle((LEFT_X0 + 20, 400, LEFT_X1 - 20, 401), fill=(255, 255, 255, 25))
            if rsi_value is not None:
                if rsi_value >= 70:
                    m_state, m_col = "تشبع شرائي", "#ef4444"
                elif rsi_value <= 30:
                    m_state, m_col = "تشبع بيعي", "#22c55e"
                elif rsi_value >= 55:
                    m_state, m_col = "زخم إيجابي", "#27c98a"
                elif rsi_value <= 45:
                    m_state, m_col = "زخم سلبي", "#f59e0b"
                else:
                    m_state, m_col = "متوازن", "#94a3b8"
            else:
                m_state, m_col = "متوازن", "#94a3b8"

            lbl_mom = _arabic("مؤشر الزخم")
            bb_m = draw.textbbox((0, 0), lbl_mom, font=_font(17))
            draw.text((LEFT_X1 - 24 - (bb_m[2] - bb_m[0]), 418), lbl_mom, fill="#cbd5e1", font=_font(17))
            m_val_str = (f"{rsi_value:.0f}  " if rsi_value is not None else "") + _arabic(m_state)
            draw.text((tx0, 419), m_val_str, fill=m_col, font=_font(16, bold=True))

            gy0, gy1 = 458, 468
            gw = tx1 - tx0
            z30, z70 = tx0 + int(gw * 0.30), tx0 + int(gw * 0.70)
            draw.rounded_rectangle((tx0, gy0, z30, gy1), radius=5, fill=(34, 197, 94, 180))
            draw.rectangle((z30 - 2, gy0, z70 + 2, gy1), fill=(71, 85, 105, 210))
            draw.rounded_rectangle((z70, gy0, tx1, gy1), radius=5, fill=(239, 68, 68, 180))
            if rsi_value is not None:
                rx = int(tx0 + max(0.0, min(1.0, rsi_value / 100.0)) * gw)
                draw.ellipse((rx - 9, gy0 - 4, rx + 9, gy1 + 4), fill=(255, 255, 255, 90))
                draw.ellipse((rx - 5, gy0, rx + 5, gy1), fill="#ffffff", outline=m_col, width=2)
            draw.text((tx0, 478), "0", fill="#64748b", font=_font(12))
            draw.text((z30 - 8, 478), "30", fill="#64748b", font=_font(12))
            draw.text((z70 - 8, 478), "70", fill="#64748b", font=_font(12))
            draw.text((tx1 - 22, 478), "100", fill="#64748b", font=_font(12))

            # --- Widget 3: Two Glass Mini-Cards (y=520..665) ---
            ema20_val = None
            if indicators.get("ema20"):
                idx = int(report.get("candle_count", 1)) - 1
                if 0 <= idx < len(indicators["ema20"]) and indicators["ema20"][idx] is not None:
                    ema20_val = float(indicators["ema20"][idx])
            cw = (tx1 - tx0 - 14) // 2
            cy0, cy1 = 524, 650
            _lm = {}
            try:
                from app.engines.liquidation_map import fetch_liquidation_map
                _lm = fetch_liquidation_map(report.get("symbol", ""), last_price) or {}
            except Exception:
                _lm = {}
            draw.rounded_rectangle((tx0, cy0, tx0 + cw, cy1), radius=14, fill=(15, 28, 52, 210), outline=(148, 163, 184, 45))
            t_lbl = _arabic("مناطق التصفية")
            bb_tl = draw.textbbox((0, 0), t_lbl, font=_font(14))
            draw.text((tx0 + cw - 12 - (bb_tl[2] - bb_tl[0]), cy0 + 12), t_lbl, fill="#cbd5e1", font=_font(14))
            s25, l25 = _lm.get("short_liq_25x"), _lm.get("long_liq_25x")
            draw.text((tx0 + 12, cy0 + 42), f"S: {format_price(s25)}" if s25 else "S: -", fill="#f87171", font=_font(14, bold=True))
            draw.text((tx0 + 12, cy0 + 68), f"L: {format_price(l25)}" if l25 else "L: -", fill="#4ade80", font=_font(14, bold=True))
            tls = _lm.get("top_ls_ratio")
            draw.text((tx0 + 12, cy0 + 96), f"Top L/S: {tls:.2f}" if tls else "25x-50x Est.", fill="#94a3b8", font=_font(12))
            rx0 = tx0 + cw + 14
            draw.rounded_rectangle((rx0, cy0, rx0 + cw, cy1), radius=14, fill=(15, 28, 52, 210), outline=(148, 163, 184, 45))
            e_lbl = _arabic("الدفتر & CVD")
            bb_el = draw.textbbox((0, 0), e_lbl, font=_font(14))
            draw.text((rx0 + cw - 12 - (bb_el[2] - bb_el[0]), cy0 + 12), e_lbl, fill="#cbd5e1", font=_font(14))
            bw, aw, cvd = _lm.get("bid_wall_k"), _lm.get("ask_wall_k"), _lm.get("cvd_12h_pct")
            draw.text((rx0 + 12, cy0 + 42), f"Bid: ${int(bw)}K" if bw else "Bid: -", fill="#4ade80", font=_font(14, bold=True))
            draw.text((rx0 + 12, cy0 + 68), f"Ask: ${int(aw)}K" if aw else "Ask: -", fill="#f87171", font=_font(14, bold=True))
            draw.text((rx0 + 12, cy0 + 96), f"CVD 12h: {cvd:+.1f}%" if cvd is not None else "OB ±2% Depth", fill=("#22c55e" if (cvd or 0) >= 0 else "#ef4444") if cvd is not None else "#94a3b8", font=_font(12, bold=True))

        # --- Footer inside card (y=720..760) ---
        ft = _arabic("تحليل فني آلي للأغراض التعليمية فقط")
        bb_ft = draw.textbbox((0, 0), ft, font=_font(14))
        draw.text(((LEFT_X0 + LEFT_X1 - (bb_ft[2] - bb_ft[0])) // 2, 748), ft, fill="#64748b", font=_font(14))

        # Zone 3: Right Chart Area x=520..1552, y=130..810 — paste chart ONLY, with rounded-corner alpha mask
        image = background.convert("RGB")
        if report is not None and chart_png is not None:
            chart = Image.open(io.BytesIO(chart_png)).convert("RGBA")
            chart.thumbnail((CHART_X1 - CHART_X0 - 40, CHART_Y1 - CHART_Y0 - 40), Image.Resampling.LANCZOS)

            # Create rounded rect mask for chart
            chart_mask = Image.new("L", chart.size, 0)
            mask_draw = ImageDraw.Draw(chart_mask)
            mask_draw.rounded_rectangle((0, 0, chart.width - 1, chart.height - 1), radius=18, fill=255)

            # Position chart centered within the frame area
            x_offset = CHART_X0 + (CHART_X1 - CHART_X0 - chart.width) // 2
            y_offset = CHART_Y0 + (CHART_Y1 - CHART_Y0 - chart.height) // 2

            # Clear the chart area with glass background first
            draw.rounded_rectangle((CHART_X0, CHART_Y0, CHART_X1, CHART_Y1), 18, fill=(10, 18, 34, 210), outline=None)

            # Paste chart using the rounded rect mask for clean alpha blending
            background_rgba = background  # already RGBA
            background_rgba.paste(chart, (x_offset, y_offset), chart_mask)

            # Convert back to RGB for PNG save
            image = background_rgba.convert("RGB")
            if report and len(report.get("candles") or []) >= 5:
                try:
                    from app.pro_chart_card import render_pro_cover
                    _lg = str(report.get("lang") or "ar").lower()
                    _pb = render_pro_cover(report, _lm if isinstance(_lm, dict) else {}, lang=_lg)
                    image = Image.open(io.BytesIO(_pb)).convert("RGB")
                except Exception as _pe:
                    log.warning("pro_cover_fallback", extra={"error": str(_pe)})
        # If no chart data, the chart area remains as glass background

        output = io.BytesIO()
        image.save(output, format="PNG", optimize=True)
        image_bytes = output.getvalue()
        image_id = hashlib.sha256(image_bytes).hexdigest()
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        image_path = self.artifact_dir / f"{image_id}.png"
        metadata_path = self.artifact_dir / f"{image_id}.json"
        metadata = {"image_id": image_id, "image_url": f"/api/image-studio/{image_id}.png",
                "image_type": image_type, "prompt": prompt.strip(),
                "provider": provider_name_resolved, "ai_generated": True,
                "rendering_type": "ai_artwork_with_programmatic_overlay",
                "mime_type": "image/png", **gen_metadata, **metadata_extra}
        image_tmp, metadata_tmp = image_path.with_suffix(".png.tmp"), metadata_path.with_suffix(".json.tmp")
        image_tmp.write_bytes(image_bytes)
        metadata_tmp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        image_tmp.replace(image_path)
        metadata_tmp.replace(metadata_path)
        return metadata

    def capabilities(self) -> dict:
        return self.providers.capabilities()

    def artifact_path(self, image_id: str) -> Path | None:
        if len(image_id) != 64 or any(char not in "0123456789abcdef" for char in image_id):
            return None
        path = (self.artifact_dir / f"{image_id}.png").resolve()
        if path.parent != self.artifact_dir.resolve() or not path.is_file():
            return None
        return path