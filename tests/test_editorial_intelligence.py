from datetime import UTC, datetime

import pytest

from app.content_engine.models import EventType, EvidenceItem, MarketContentEvent
from app.content_engine.writer.editorial import (
    ClosingBuilder,
    ContentStrategist,
    EditorialEvidenceSelector,
    EditorialWriterProvider,
    HumanNumberFormatter,
    OpeningBuilder,
    build_editorial_context,
    maximum_similarity,
    similarity,
    structural_similarity_ok,
    validate_editorial_text,
)
from app.content_engine.writer.engine import ComplianceGuard
from app.content_engine.writer.models import PostFormat, WritingStyle


def make_event(kind=EventType.BASIS_ANOMALY, suffix="1", severity="medium"):
    now = datetime.now(UTC)
    facts = [
        ("basis", "cross_market", 0.42, "%"),
        ("price", "price", 64123.5, "USDT"),
        ("open_interest", "derivatives", 2_400_000, "USDT"),
        ("delta", "trade_flow", 125_000, "USDT"),
    ]
    if kind == EventType.FUNDING_EXTREME:
        facts[-1] = ("funding", "derivatives", 0.00029132, "%")
    evidence = [
        EvidenceItem(
            evidence_id=f"ev-{suffix}-{index}",
            event_id=f"event-{suffix}",
            evidence_type=fact_type,
            source_module=group,
            source_group=group,
            source_market="futures",
            symbol="BTCUSDT",
            observed_at=now,
            source_event_time=now,
            value=value,
            unit=unit,
            direction="bullish",
            contribution_score=90 - index,
            reliability_score=95,
            freshness_seconds=1,
            freshness_status="fresh",
            readiness_status="ready",
            relation="supports",
            explanation_ar="قيمة مرصودة",
            calculation_version="3.1",
        )
        for index, (fact_type, group, value, unit) in enumerate(facts)
    ]
    return MarketContentEvent(
        event_id=f"event-{suffix}",
        symbol="BTCUSDT",
        market="futures",
        event_type=kind,
        detected_at=now,
        event_time=now,
        window_start=now,
        window_end=now,
        direction="bullish",
        title_hint="",
        summary_hint="حركة سوقية",
        event_score=82,
        confidence_score=84,
        data_completeness=100,
        freshness_status="fresh",
        evidence_count=len(evidence),
        supporting_evidence_count=len(evidence),
        conflicting_evidence_count=0,
        readiness_status="ready",
        severity=severity,
        status="accepted",
        calculation_version="3.1",
        evidence=evidence,
    )


def render(event, history=None):
    selected, unavailable = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    context = build_editorial_context(event, selected, unavailable, strategy, history or [])
    return EditorialWriterProvider().generate(context, strategy), context, strategy


def growth_event(kind, fact_rows):
    source = make_event(kind, suffix=f"growth-{kind.value}")
    evidence = [
        source.evidence[index].model_copy(
            update={
                "evidence_id": f"{source.event_id}-growth-{index}",
                "evidence_type": fact_type,
                "source_module": group,
                "source_group": group,
                "value": value,
                "unit": unit,
            }
        )
        for index, (fact_type, group, value, unit) in enumerate(fact_rows)
    ]
    return source.model_copy(update={"evidence": evidence})


def test_editorial_text_uses_only_selected_evidence_and_valid_unicode():
    payload, context, _ = render(make_event())
    payload["final_rendered_text"].encode("utf-8", errors="strict")
    validate_editorial_text(payload["final_rendered_text"], context)
    assert all(item.display_value in payload["final_rendered_text"] for item in context.selected_evidence[:3])
    assert "price:" not in payload["final_rendered_text"]
    assert "open_interest:" not in payload["final_rendered_text"]


def test_stale_or_unavailable_evidence_is_not_selected():
    event = make_event()
    event.evidence[0].freshness_status = "stale"
    event.evidence[1].relation = "unavailable"
    selected, unavailable = EditorialEvidenceSelector().select(event)
    assert {item.evidence_id for item in selected}.isdisjoint(
        {event.evidence[0].evidence_id, event.evidence[1].evidence_id}
    )
    assert {"basis", "price"}.issubset(unavailable)


def test_severe_liquidation_never_uses_humor():
    event = make_event(EventType.LIQUIDATION_BURST, severity="critical")
    payload, _, strategy = render(event)
    assert strategy.style != WritingStyle.PROFESSIONAL_HUMOR
    assert payload["humor_used"] is False


def test_funding_extreme_uses_human_precision_and_integrated_narrative():
    payload, context, strategy = render(
        make_event(EventType.FUNDING_EXTREME, suffix="funding-human")
    )
    assert strategy.style != WritingStyle.PROFESSIONAL_HUMOR
    assert payload["humor_used"] is False
    assert "معدل تمويل عند مستوى غير معتاد." not in payload["final_rendered_text"]
    assert "بـ السعر" not in payload["final_rendered_text"]
    assert "بـ الفارق" not in payload["final_rendered_text"]
    assert context.selected_evidence[0].display_value == "0.0003%"
    assert "القراءة:" in payload["body"]
    assert "شرط التأكيد:" in payload["body"]


def test_funding_extreme_variations_are_structurally_different():
    event = make_event(EventType.FUNDING_EXTREME, suffix="funding-variants")
    selected, unavailable = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    context = build_editorial_context(event, selected, unavailable, strategy, [])
    first = EditorialWriterProvider().generate(context, strategy, variation=0)
    second = EditorialWriterProvider().generate(context, strategy, variation=1)
    assert first["headline"] != second["headline"]
    assert "متى تضعف القراءة؟" in first["body"]
    assert "متى تضعف القراءة؟" in second["body"]
    assert "اشتر" not in first["final_rendered_text"]
    assert "اشتر" not in second["final_rendered_text"]


@pytest.mark.parametrize(
    "kind",
    [
        EventType.LIQUIDATION_BURST,
        EventType.ORDER_BOOK_WALL,
        EventType.LARGE_TRADE_CLUSTER,
        EventType.OPEN_INTEREST_EXPANSION,
        EventType.MULTI_EVIDENCE_MARKET_EVENT,
    ],
)
def test_every_post_explains_inference_and_what_traders_should_monitor(kind):
    source = (
        growth_event(
            kind,
            [
                ("wall_strength", "orderbook", 3.8, "degree_z"),
                ("depth_imbalance", "orderbook", 0.125, "ratio"),
                ("volume", "trade_flow", 120_000, "USDT"),
                ("price", "price", 64_123.5, "USDT"),
            ],
        )
        if kind == EventType.ORDER_BOOK_WALL
        else make_event(kind, suffix=f"useful-{kind.value}")
    )
    payload, _, _ = render(source)
    text = payload["final_rendered_text"]
    assert "القراءة:" in text
    assert "الأدلة المهمة:" in text
    assert "شرط التأكيد:" in text
    assert "متى تضعف القراءة؟" in text


def test_human_number_format_avoids_raw_market_precision():
    payload, context, _ = render(make_event(EventType.BASIS_ANOMALY, "human-values"))
    assert context.selected_evidence[0].display_value == "0.42%"
    assert "64,124 USDT" in payload["final_rendered_text"]
    assert "64123.50000000" not in payload["final_rendered_text"]


def test_liquidity_evidence_shows_currency_sign_and_indicator_units():
    assert HumanNumberFormatter.format(
        125_000, "USDT", "delta"
    ) == "+125.0 ألف USDT"
    assert HumanNumberFormatter.format(
        4.25, "degree_z", "wall_strength"
    ) == "+4.25 درجة Z"
    assert HumanNumberFormatter.format(
        0.125, "ratio", "depth_imbalance"
    ) == "+0.125 نسبة بلا وحدة"


@pytest.mark.parametrize(
    ("kind", "facts", "headline_part", "question_part"),
    [
        (
            EventType.VOLUME_EXPANSION,
            [
                ("volume_zscore", "trade_flow", 3.4, "degree_z"),
                ("volume", "trade_flow", 120_000, "USDT"),
                ("trade_rate", "trade_flow", 4.5, "صفقة/ث"),
                ("price", "price", 64_123.5, "USDT"),
            ],
            "قفزة حجم",
            "هل يستمر الحجم",
        ),
        (
            EventType.ORDER_BOOK_WALL,
            [
                ("wall_strength", "orderbook", 3.8, "degree_z"),
                ("depth_imbalance", "orderbook", 0.125, "ratio"),
                ("volume", "trade_flow", 120_000, "USDT"),
                ("price", "price", 64_123.5, "USDT"),
            ],
            "جدار أوامر",
            "هل يبقى الجدار",
        ),
    ],
)
def test_growth_signal_posts_have_direct_titles_limited_tags_and_final_question(
    kind, facts, headline_part, question_part
):
    payload, _, _ = render(growth_event(kind, facts))
    paragraphs = payload["final_rendered_text"].split("\n\n")

    assert payload["headline"] == paragraphs[0]
    assert headline_part in payload["headline"]
    assert len(payload["headline"]) <= 90
    assert payload["hashtags"] == ["#BTC", "#السيولة", "#العقود_الآجلة"]
    assert question_part in paragraphs[-2]
    assert paragraphs[-2].endswith("؟")


def test_internal_lead_lag_score_without_confirmation_is_not_worthy():
    event = make_event(EventType.LEAD_LAG_SHIFT, "opaque-lead-lag")
    selected, _ = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    assert strategy.worthy is False
    assert strategy.reason == "insufficient_trader_value"


def test_tiny_funding_reading_is_not_published_as_extreme():
    event = make_event(EventType.FUNDING_EXTREME, "tiny-funding")
    selected, _ = EditorialEvidenceSelector().select(event)
    assert ContentStrategist().decide(event, selected, []).worthy is False


def test_actionable_liquidation_event_remains_worthy():
    event = make_event(EventType.LIQUIDATION_BURST, "useful-liquidation")
    selected, _ = EditorialEvidenceSelector().select(event)
    assert ContentStrategist().decide(event, selected, []).worthy is True


def test_order_book_wall_keeps_all_required_fresh_evidence_when_diversifying():
    event = growth_event(
        EventType.ORDER_BOOK_WALL,
        [
            ("wall_strength", "orderbook", 7.7, "degree_z"),
            ("depth_imbalance", "orderbook", -0.13, "ratio"),
            ("volume", "trade_flow", 5.58, "USDT"),
            ("price", "price", 1.25, "USDT"),
        ],
    )

    selected, _ = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])

    assert {"wall_strength", "depth_imbalance", "volume"} <= {
        item.fact_type for item in selected
    }
    assert strategy.worthy is True


def test_stale_required_order_book_evidence_still_blocks_a_draft():
    event = growth_event(
        EventType.ORDER_BOOK_WALL,
        [
            ("wall_strength", "orderbook", 7.7, "degree_z"),
            ("depth_imbalance", "orderbook", -0.13, "ratio"),
            ("volume", "trade_flow", 5.58, "USDT"),
            ("price", "price", 1.25, "USDT"),
        ],
    )
    event.evidence[1].freshness_status = "stale"

    selected, _ = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])

    assert "depth_imbalance" not in {item.fact_type for item in selected}
    assert strategy.worthy is False


def test_trend_reading_with_three_independent_sources_is_worthy():
    event = make_event(EventType.TREND_MARKET_READING, "trend-reading")
    selected, _ = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    assert strategy.worthy is True
    assert strategy.style in {WritingStyle.PROFESSIONAL_ANALYTICAL, WritingStyle.NEUTRAL_MARKET_UPDATE}


def test_trend_reading_variations_are_materially_distinct_and_fact_grounded():
    event = make_event(EventType.TREND_MARKET_READING, "trend-variants")
    selected, unavailable = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    context = build_editorial_context(event, selected, unavailable, strategy, [])
    provider = EditorialWriterProvider()
    texts = [provider.generate(context, strategy, variation=i)["final_rendered_text"] for i in range(6)]
    assert len(set(texts)) == 6
    assert any(maximum_similarity(text, [other for other in texts if other != text]) <= 0.68 for text in texts)
    for text in texts:
        assert all(item.display_value in text for item in selected)


def test_trend_reading_rotates_away_from_recent_headline_skeletons():
    event = make_event(EventType.TREND_MARKET_READING, "trend-headline-rotation")
    selected, unavailable = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    recent = [
        "$AAVE | لماذا تتصدر العملة النشاط الآن؟\n\nنص",
        "$TUT تحت المجهر: ما الذي يحرك الترند؟\n\nنص",
        "قراءة $SPK: السعر ليس القصة كاملة\n\nنص",
        "$MORPHO | اختبار قوة الترند\n\nنص",
    ]
    context = build_editorial_context(
        event, selected, unavailable, strategy, recent
    )
    payload = EditorialWriterProvider().generate(context, strategy, variation=0)
    assert payload["final_rendered_text"].startswith("ماذا تخبرنا حركة $BTC")


def test_live_ranking_wording_does_not_invent_literal_twenty_four():
    event = make_event(EventType.TREND_MARKET_READING, "ranking-words")
    event.evidence = [
        event.evidence[0].model_copy(update={"evidence_type": "price_change_24h", "source_group": "market_momentum", "value": 12.4, "unit": "%"}),
        event.evidence[1].model_copy(update={"evidence_type": "quote_volume_24h", "source_group": "market_activity", "value": 25_000_000, "unit": "USDT"}),
        event.evidence[2].model_copy(update={"evidence_type": "price", "source_group": "price", "value": 2.5, "unit": "USDT"}),
    ]
    payload, _, strategy = render(event)
    text = payload["final_rendered_text"]
    assert strategy.worthy is True
    assert "24" not in text
    assert "يوم كامل" in text
    assert "المراكز المفتوحة" not in text


def test_event_types_produce_different_editorial_structures():
    texts = []
    for index, kind in enumerate(
        (
            EventType.BASIS_ANOMALY,
            EventType.LEAD_LAG_SHIFT,
            EventType.LIQUIDATION_BURST,
            EventType.ORDER_BOOK_WALL,
            EventType.FAILED_BREAKOUT,
        )
    ):
        source = (
            growth_event(
                kind,
                [
                    ("wall_strength", "orderbook", 3.8, "degree_z"),
                    ("depth_imbalance", "orderbook", 0.125, "ratio"),
                    ("volume", "trade_flow", 120_000, "USDT"),
                    ("price", "price", 64_123.5, "USDT"),
                ],
            )
            if kind == EventType.ORDER_BOOK_WALL
            else make_event(kind, str(index))
        )
        payload, _, _ = render(source)
        texts.append(payload["final_rendered_text"])
    assert maximum_similarity(texts[0], texts[1:]) < 0.75
    assert len(set(texts)) == 5


def test_each_post_format_has_distinct_visible_structure_and_keeps_evidence():
    event = make_event(EventType.BASIS_ANOMALY, "format-variety")
    selected, unavailable = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    context = build_editorial_context(event, selected, unavailable, strategy, [])
    provider = EditorialWriterProvider()
    payloads = []
    for index, post_format in enumerate(PostFormat):
        formatted_strategy = strategy.model_copy(update={"post_format": post_format})
        payload = provider.generate(context, formatted_strategy, variation=index)
        text = payload["final_rendered_text"]
        validate_editorial_text(text, context)
        assert all(item.display_value in text for item in selected[:3])
        assert "شرط التأكيد:" in text
        assert text.count("الأدلة المهمة:") <= 1
        payloads.append(text)
    assert len(set(payloads)) == len(PostFormat)
    assert "ما المقصود؟" in payloads[list(PostFormat).index(PostFormat.EXPLAINER)]
    assert "الربط بين القراءتين" in payloads[list(PostFormat).index(PostFormat.STORY)]


def test_funding_post_uses_event_specific_monitoring_without_repeating_evidence():
    event = make_event(EventType.FUNDING_EXTREME, suffix="funding-monitor")
    selected, unavailable = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    strategy.post_format = PostFormat.QUESTION
    context = build_editorial_context(event, selected, unavailable, strategy, [])
    text = EditorialWriterProvider().generate(context, strategy)["final_rendered_text"]

    assert "استمرار التمويل مع نمو المراكز والسعر" in text
    assert "السعر وحده لا يحسم الاستمرار" not in text
    assert text.count("الأدلة المهمة:") == 1


@pytest.mark.parametrize("trend_rank", [1, 10, 20])
def test_live_trending_coin_gets_context_without_directional_claim(trend_rank):
    event = make_event(EventType.FUNDING_EXTREME, suffix=f"live-trend-{trend_rank}")
    event.metadata = {"trend_rank": trend_rank}
    payload, context, _ = render(event)
    text = payload["final_rendered_text"]

    assert "ضمن العملات الرائجة الآن" in text
    assert "رواجها لا يحدد اتجاهها" in text
    assert context.content_angle in text
    assert len(payload["hashtags"]) <= 3
    assert payload["hashtags"][0] == "#BTC"


@pytest.mark.parametrize("trend_rank", [None, 0, 21, "invalid"])
def test_coin_outside_live_trend_has_no_trending_claim(trend_rank):
    event = make_event(EventType.FUNDING_EXTREME, suffix=f"not-live-trend-{trend_rank}")
    event.metadata = {"trend_rank": trend_rank} if trend_rank is not None else {}
    payload, _, _ = render(event)

    assert "ضمن العملات الرائجة الآن" not in payload["final_rendered_text"]
    assert len(payload["hashtags"]) <= 3


def test_internal_names_and_system_claims_are_rejected():
    _, context, _ = render(make_event())
    with pytest.raises(ValueError, match="internal_name"):
        validate_editorial_text("$BTC futures price: 1", context)
    with pytest.raises(ValueError, match="forbidden_system"):
        validate_editorial_text("رصد المحرك حركة $BTC futures", context)


def test_dynamic_closing_changes_with_evidence_for_same_angle():
    _, context, strategy = render(make_event())
    changed = context.model_copy(
        update={
            "selected_evidence": [
                context.selected_evidence[0].model_copy(
                    update={"fact_type": "funding", "display_name": "معدل التمويل"}
                ),
                *context.selected_evidence[1:],
            ]
        }
    )
    first = ClosingBuilder().build(context, strategy)
    second = ClosingBuilder().build(changed, strategy)
    assert first.closing_text != second.closing_text
    assert first.closing_fingerprint != second.closing_fingerprint


def test_dynamic_closing_changes_with_confirmation_state():
    _, context, strategy = render(make_event())
    confirmation = context.selected_evidence[0].model_copy(
        update={
            "evidence_id": "spot-confirmation",
            "fact_type": "spot_confirmation",
            "display_name": "تأكيد السوق الفوري",
        }
    )
    confirmed = context.model_copy(
        update={"selected_evidence": [confirmation, *context.selected_evidence]}
    )
    first = ClosingBuilder().build(context, strategy)
    second = ClosingBuilder().build(confirmed, strategy)
    assert first.closing_text != second.closing_text
    assert first.source_context["confirmation_state"] != second.source_context["confirmation_state"]


def test_twenty_contextual_closings_have_no_exact_duplicate_or_numbers():
    closings = []
    for index in range(20):
        event = make_event(suffix=str(index)).model_copy(
            update={"symbol": f"{chr(65 + index)}COINUSDT"}
        )
        _, context, strategy = render(event)
        closing = ClosingBuilder().build(context, strategy, index).closing_text
        closings.append(closing)
        assert not any(character.isdigit() for character in closing)
        assert not ComplianceGuard().check(closing)
    assert len(set(closings)) == 20
    assert max(
        similarity(closing, prior)
        for index, closing in enumerate(closings)
        for prior in closings[:index]
    ) < 1.0


def test_opening_changes_for_same_symbol_with_different_event_types():
    _, basis_context, basis_strategy = render(make_event(EventType.BASIS_ANOMALY, "basis"))
    _, lead_context, lead_strategy = render(make_event(EventType.LEAD_LAG_SHIFT, "lead"))
    basis = OpeningBuilder().build(basis_context, basis_strategy)
    lead = OpeningBuilder().build(lead_context, lead_strategy)
    assert basis.opening_text != lead.opening_text
    assert basis.source_context["event_type"] != lead.source_context["event_type"]


def test_opening_changes_with_evidence_for_same_event_type():
    _, context, strategy = render(make_event(suffix="evidence"))
    changed = context.model_copy(
        update={
            "selected_evidence": [
                context.selected_evidence[0].model_copy(
                    update={"fact_type": "funding", "display_name": "معدل التمويل"}
                ),
                *context.selected_evidence[1:],
            ]
        }
    )
    assert OpeningBuilder().build(context, strategy).opening_text != OpeningBuilder().build(
        changed, strategy
    ).opening_text


def test_opening_style_and_confirmation_change_structure():
    _, context, strategy = render(make_event(suffix="structure"))
    alternate = strategy.model_copy(update={"style": WritingStyle.STORYTELLING})
    confirmation = context.selected_evidence[0].model_copy(
        update={
            "evidence_id": "futures-confirmation",
            "fact_type": "futures_confirmation",
            "display_name": "تأكيد سوق العقود",
        }
    )
    confirmed = context.model_copy(
        update={"selected_evidence": [confirmation, *context.selected_evidence]}
    )
    analytical_text = OpeningBuilder().build(context, strategy, variation=7).opening_text
    story_text = OpeningBuilder().build(context, alternate, variation=7).opening_text
    confirmed_opening = OpeningBuilder().build(confirmed, strategy)
    assert analytical_text != story_text
    assert OpeningBuilder().build(context, strategy).opening_text != confirmed_opening.opening_text
    assert confirmed_opening.source_context["confirmation_state"] == "futures_only"


def test_twenty_dynamic_openings_have_no_exact_duplicate_or_legacy_headline():
    legacy = (
        "تفاصيل جديدة في مشهد",
        "حركة تستحق الانتباه",
        "تحديث سريع",
        "أمام حدث",
        "ما يحدث على",
        "الصورة على",
    )
    openings = []
    for index in range(20):
        event = make_event(suffix=f"opening-{index}").model_copy(
            update={"symbol": f"COIN{chr(65 + index)}USDT"}
        )
        _, context, strategy = render(event)
        result = OpeningBuilder().build(context, strategy, variation=index)
        openings.append(result.opening_text)
        assert result.opening_fingerprint
        assert not any(phrase in result.opening_text for phrase in legacy)
        assert not ComplianceGuard().check(result.opening_text)
    assert len(set(openings)) == 20
    assert max(
        similarity(opening, prior)
        for index, opening in enumerate(openings)
        for prior in openings[:index]
    ) < 1.0


def test_opening_does_not_add_unregistered_numbers_or_change_facts():
    event = make_event(suffix="facts")
    selected, unavailable = EditorialEvidenceSelector().select(event)
    strategy = ContentStrategist().decide(event, selected, [])
    context = build_editorial_context(event, selected, unavailable, strategy, [])
    before = [(item.evidence_id, item.raw_value) for item in context.selected_evidence]
    opening = OpeningBuilder().build(context, strategy).opening_text
    after = [(item.evidence_id, item.raw_value) for item in context.selected_evidence]
    assert before == after
    assert context.selected_evidence[0].display_value in opening
    assert context.selected_evidence[1].display_value in opening
    assert not ComplianceGuard().check(opening)


def test_similar_closing_alone_does_not_block_distinct_text():
    closing = "The market reading depends on balance and liquidity participation in the next move."
    similar_closing = "The reading depends on market balance and liquidity participation during the coming move."
    score = similarity(closing, similar_closing)
    assert 0.80 <= score < 0.92
    text = f"افتتاحية مختلفة تمامًا لعملة $NEW\n\nسرد مستقل وواضح بلا أرقام.\n\n{closing}\n\n#NEW"
    prior = f"عنوان سابق لا يشبه النص الجديد\n\nمحتوى تاريخي آخر.\n\n{similar_closing}\n\n#OLD"
    accepted, _ = structural_similarity_ok(text, [prior])
    assert accepted


def test_near_identical_closing_remains_hard_rejection():
    closing = "تبقى القراءة مرتبطة بتوازن السوق ومشاركة السيولة في الحركة التالية."
    text = f"افتتاحية جديدة لعملة $NEW\n\nسرد مستقل بلا أرقام.\n\n{closing}\n\n#NEW"
    prior = f"عنوان تاريخي مختلف\n\nمحتوى مختلف.\n\n{closing}\n\n#OLD"
    accepted, _ = structural_similarity_ok(text, [prior])
    assert not accepted
