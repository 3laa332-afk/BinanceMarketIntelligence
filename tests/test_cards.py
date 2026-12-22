from unittest.mock import patch

import pytest

from dashboard.cards import (
    CARD_CSS,
    DetailCard,
    DetailField,
    SummaryCard,
    card_columns_for_width,
    render_detail_cards,
    render_summary_cards,
)


@pytest.mark.parametrize(
    ("width", "columns"),
    [
        (1920, 4),
        (1440, 4),
        (1366, 4),
        (1024, 2),
        (768, 2),
        (390, 1),
    ],
)
def test_card_columns_for_screen_width(width, columns):
    assert card_columns_for_width(width) == columns


def test_card_css_wraps_values_without_clipping_or_ellipsis():
    lowered = CARD_CSS.lower()
    assert "white-space: normal" in lowered
    assert "overflow-wrap: anywhere" in lowered
    assert "word-break: normal" in lowered
    assert "white-space: nowrap" not in lowered
    assert "text-overflow" not in lowered
    assert "overflow: hidden" not in lowered
    assert "..." not in CARD_CSS


def test_card_renderer_keeps_full_ltr_symbols_and_unavailable_text():
    cards = [
        SummaryCard(
            title="أقوى منطقة أعلى السعر",
            value="SOXLBUSDT",
            meta="عقود",
            description="منطقة سيولة منخفضة أعلى السعر.",
            ltr_value=True,
        ),
        SummaryCard(
            title="أقوى جدار شراء محتمل",
            value="غير متاح",
            description="لا توجد نتيجة حديثة.",
            tone="muted",
        ),
    ]
    with patch("dashboard.cards.st.markdown") as markdown:
        render_summary_cards(cards)
    html = markdown.call_args.args[0]
    assert "SOXLBUSDT" in html
    assert "غير متاح" in html
    assert "..." not in html
    assert "bmi-card-value-ltr" in html
    assert "direction: ltr" in html
    assert "unicode-bidi: isolate" in html


def test_seven_cards_render_in_requested_order_without_more_than_four_columns():
    titles = [
        "حالة محرك السيولة",
        "عدد النتائج الحديثة",
        "أقوى منطقة أعلى السعر",
        "أقوى منطقة أسفل السعر",
        "أقوى جدار شراء محتمل",
        "أقوى جدار بيع محتمل",
        "أكبر سحب سيولة محتمل",
    ]
    cards = [
        SummaryCard(title=title, value="BTCUSDT", description="وصف", ltr_value=True)
        for title in titles
    ]
    with patch("dashboard.cards.st.markdown") as markdown:
        render_summary_cards(cards)
    html = markdown.call_args.args[0]
    assert html.count('<section class="bmi-summary-card') == 7
    assert [html.index(title) for title in titles] == sorted(html.index(title) for title in titles)
    assert "repeat(4, minmax(0, 1fr))" in html
    assert "repeat(auto-fit, minmax(260px, 1fr))" in html


def test_detail_cards_are_vertical_and_fields_use_responsive_auto_fit_grid():
    card = DetailCard(
        title="BTCUSDT — جدار شراء محتمل",
        subtitle="فوري | سيولة ظاهرة في دفتر الأوامر",
        fields=(
            DetailField("السعر", "63,100.25", ltr_value=True),
            DetailField("القيمة", "85 ألف USDT"),
        ),
        interpretation="هذا وصف للسيولة الظاهرة وليس ضمانًا لارتداد السعر.",
        tone="good",
    )
    with patch("dashboard.cards.st.markdown") as markdown:
        render_detail_cards([card])
    html = markdown.call_args.args[0]
    assert "BTCUSDT" in html
    assert "63,100.25" in html
    assert "repeat(auto-fit, minmax(260px, 1fr))" in html
    assert "grid-template-columns: minmax(0, 1fr)" in html
    assert "bmi-ltr" in html
    assert "..." not in html


def test_detail_card_escapes_html_and_does_not_put_tags_in_values():
    card = DetailCard(
        title="<span>BTCUSDT</span>",
        subtitle='فوري class="x"',
        fields=(DetailField("السعر", "<b>1.25</b>"),),
        interpretation="<script>alert(1)</script>",
    )
    with patch("dashboard.cards.st.markdown") as markdown:
        render_detail_cards([card])
    html = markdown.call_args.args[0]
    assert "&lt;span&gt;BTCUSDT&lt;/span&gt;" in html
    assert "&lt;b&gt;1.25&lt;/b&gt;" in html
    assert "<script>alert(1)</script>" not in html
