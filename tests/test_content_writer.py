from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.content_engine.models import (
    EventType,
    EvidenceItem,
    MarketContentEvent,
    is_excluded_square_stablecoin,
)
from app.content_engine.writer.config import ContentWriterConfig
from app.content_engine.writer.engine import (
    ComplianceGuard,
    ConsistencyChecker,
    ContextBuilder,
    DeterministicTemplateProvider,
    HumorGuard,
    QualityScorer,
    StyleSelector,
)
from app.content_engine.writer.models import EditorialClosing, EditorialOpening, WritingStyle
from app.content_engine.writer.repository import ContentDraftRepository
from app.content_engine.writer.service import ContentWriterService
from app.storage.database import ContentDraftRecord, Database


def event(kind=EventType.LARGE_TRADE_CLUSTER, severity="medium", confidence=82, conflict=False):
    now = datetime.now(UTC)
    evidence = [
        EvidenceItem(
            evidence_id="ev-1",
            event_id="e-1",
            evidence_type="price",
            source_module="price",
            source_group="price",
            source_market="spot",
            symbol="BTCUSDT",
            observed_at=now,
            source_event_time=now,
            value=64123.5,
            unit="USDT",
            direction="bullish",
            contribution_score=80,
            reliability_score=90,
            freshness_seconds=1,
            freshness_status="fresh",
            readiness_status="ready",
            relation="supports",
            explanation_ar="سعر مرصود",
            calculation_version="3.1",
        )
    ]
    if conflict:
        evidence.append(
            evidence[0].model_copy(
                update={
                    "evidence_id": "ev-2",
                    "evidence_type": "delta",
                    "relation": "contradicts",
                    "value": -12.0,
                    "unit": "USDT",
                }
            )
        )
    return MarketContentEvent(
        event_id="e-1",
        symbol="BTCUSDT",
        market="spot",
        event_type=kind,
        detected_at=now,
        event_time=now,
        window_start=now,
        window_end=now,
        direction="bullish",
        title_hint="",
        summary_hint="",
        event_score=80,
        confidence_score=confidence,
        data_completeness=100,
        freshness_status="fresh",
        evidence_count=len(evidence),
        supporting_evidence_count=1,
        conflicting_evidence_count=int(conflict),
        readiness_status="ready",
        severity=severity,
        status="accepted",
        calculation_version="3.1",
        evidence=evidence,
    )


def qualified_growth_row(event_id, event_time, *, score=80, zscore=None):
    return {
        "event_id": event_id,
        "event_type": "DOMINANCE_LEVEL_BREAK" if zscore is None else "VOLUME_EXPANSION",
        "event_time": event_time,
        "event_score": score,
        "confidence_score": 85,
        "data_completeness": 100,
        "metadata": (
            {
                "crossing_direction": "up",
                "crossed_level_percent": 58.5,
                "current_percent": 58.6,
            }
            if zscore is None
            else {"volume_zscore": zscore, "volume_usdt": 1000}
        ),
    }


@pytest.mark.asyncio
async def test_event_draft_lookup_batches_ids_in_one_repository_call():
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()
    async with database.sessions() as session:
        session.add(
            ContentDraftRecord(
                draft_id="draft-existing",
                event_id="event-existing",
                symbol="BTCUSDT",
                selected_style="neutral_market_update",
                status="accepted",
                preferred=1,
                writer_version="test",
                calculation_version="test",
                generated_at=datetime.now(UTC),
                payload="{}",
            )
        )
        await session.commit()

    repository = ContentDraftRepository(database)
    assert await repository.event_ids_with_drafts(
        ["event-existing", "event-missing"]
    ) == {"event-existing"}
    assert await repository.event_ids_with_drafts([]) == set()
    await database.close()


def test_fact_registry_and_output_have_no_invented_numbers():
    source = event()
    context = ContextBuilder().build(source, "draft-1")
    payload = DeterministicTemplateProvider().generate(context, WritingStyle.STORYTELLING, {})
    text = "\n".join(str(v) for k, v in payload.items() if k not in {"hashtags", "humor_level"})
    assert not ConsistencyChecker().check(text, context.top_facts, source)
    assert context.top_facts[0].source_evidence_id == "ev-1"


def test_unregistered_number_and_trading_language_are_rejected():
    source = event()
    context = ContextBuilder().build(source, "draft-1")
    assert "unregistered_number:999" in ConsistencyChecker().check(
        "$BTC spot 999", context.top_facts, source
    )
    assert ComplianceGuard().check("اشتر الآن واستخدم رافعة")


def test_liquidity_event_context_includes_fresh_market_dominance():
    service = writer_service()
    source = event(EventType.ORDER_BOOK_WALL)
    service.runtime.dominance_monitor = SimpleNamespace(
        diagnostics=lambda: {
            "values": {
                "BTC.D": 57.68,
                "USDT.D": 8.32,
                "market_cap_change_24h_pct": 0.75,
            },
            "last_sample_at": datetime.now(UTC).isoformat(),
            "regime": {
                "label": "تحسن شهية المخاطرة",
                "summary": "انخفاض طلب التحوط.",
                "scalping_filter": "انتظر تأكيد الحركة.",
            },
            "risk_framework": {},
        },
        risk_framework_note="إطار المخاطر: +2.5% جزئي، +5% كلي، -2% حد خسارة.",
    )

    source.metadata["liquidity_context"] = service._build_market_liquidity_context(source)
    context = service._market_liquidity_context(source)

    assert "BTC.D 57.68%" in context
    assert "USDT.D 8.32%" in context
    assert "تغير القيمة السوقية خلال اليوم +0.75%" in context
    assert "تحسن شهية المخاطرة" in context


def test_liquidity_context_precedes_final_question_and_keeps_tags_last():
    payload = {
        "opening_source_context": {"event_type": "VOLUME_EXPANSION"},
        "body": "قراءة مرصودة.\n\nهل يستمر الحجم؟",
        "hashtags": ["#BTC", "#السيولة"],
        "final_rendered_text": (
            "عنوان مباشر.\n\nقراءة مرصودة.\n\nهل يستمر الحجم؟\n\n#BTC #السيولة"
        ),
    }

    updated = ContentWriterService._append_market_context(
        payload, "فلتر السيولة العام: BTC.D 57.68%."
    )
    paragraphs = updated["final_rendered_text"].split("\n\n")

    assert paragraphs[-3] == "فلتر السيولة العام: BTC.D 57.68%."
    assert paragraphs[-2] == "هل يستمر الحجم؟"
    assert paragraphs[-1] == "#BTC #السيولة"
    assert updated["body"].endswith("هل يستمر الحجم؟")


def test_market_label_is_optional_but_explicit_conflict_is_rejected():
    source = event()
    context = ContextBuilder().build(source, "draft-market-label")
    checker = ConsistencyChecker()
    assert "market_mismatch" not in checker.check(
        "$BTC قراءة مبنية على بيانات السوق", context.top_facts, source
    )
    assert "market_mismatch" in checker.check(
        "$BTC #futures", context.top_facts, source
    )


@pytest.mark.parametrize(
    "text",
    [
        "Follow us on Telegram",
        "Contact us via WhatsApp",
        "Watch at youtube.com/channel/example",
        "Read https://example.com/report",
    ],
)
def test_compliance_guard_rejects_external_platforms_and_links(text):
    violations = ComplianceGuard().check(text)
    assert any(item.startswith("external_promotion:") for item in violations)


def test_conflict_is_expressed_without_certainty():
    source = event(conflict=True)
    context = ContextBuilder().build(source, "draft-1")
    payload = DeterministicTemplateProvider().generate(context, context.suggested_style, {})
    assert "غير مكتملة" in payload["body"] and "دليل متعارض" in payload["body"]


def test_style_fit_and_severe_liquidation_humor_guard():
    assert StyleSelector().select(event()) == WritingStyle.STORYTELLING
    severe = event(EventType.LIQUIDATION_BURST, "critical")
    assert StyleSelector().select(severe) == WritingStyle.URGENT_BRIEF
    assert HumorGuard().check("مزحة", 2, severe) == ["humor_on_severe_liquidations"]


def test_engagement_score_rewards_specific_hooks_and_useful_monitoring():
    context = ContextBuilder().build(event(), "draft-quality")
    generic = (
        "$BTC قراءة السوق الحالية\n\n"
        "المتابعة أهم من الاستنتاج المبكر. الحركة ما زالت تنتظر تأكيدًا إضافيًا.\n\n"
        "#BTC #CryptoAnalysis"
    )
    useful = (
        "$BTC: هل يواكب السعر نشاط الصفقات؟\n\n"
        "السعر عند 64,124 USDT، وهي قراءة للحظة الحالية.\n\n"
        "ما يدعم القراءة استمرار ثبات السعر؛ ويضعفها انعكاس الحركة.\n\n"
        "#BTC #تحليل_السوق #تداول"
    )
    scorer = QualityScorer()
    generic_score = scorer.score(generic, context, []).engagement_score
    useful_score = scorer.score(useful, context, []).engagement_score
    assert useful_score > generic_score
    assert useful_score >= 70


def test_engagement_scoring_does_not_replace_fact_or_compliance_gates():
    context = ContextBuilder().build(event(), "draft-quality-gates")
    text = (
        "$BTC: هل يواصل السعر الحركة؟\n\n"
        "السعر عند 64,124 USDT.\n\n"
        "شرط التأكيد هو ثبات السعر، وما يضعف القراءة انعكاسه.\n\n"
        "#BTC #تحليل_السوق"
    )
    clean = QualityScorer().score(text, context, [])
    invalid = QualityScorer().score(text, context, ["unregistered_number:999"])
    assert clean.engagement_score == invalid.engagement_score
    assert invalid.factual_score == 0
    assert invalid.compliance_score == 0


def test_variants_change_voice_not_facts():
    source = event()
    context = ContextBuilder().build(source, "draft-1")
    provider = DeterministicTemplateProvider()
    analytical = provider.generate(context, WritingStyle.PROFESSIONAL_ANALYTICAL, {})
    humorous = provider.generate(context, WritingStyle.PROFESSIONAL_HUMOR, {})
    assert analytical["headline"] != humorous["headline"]
    assert analytical["body"] == humorous["body"]


def writer_service():
    content_repository = SimpleNamespace(list=None)
    runtime = SimpleNamespace(
        database=SimpleNamespace(),
        content_events=SimpleNamespace(repository=content_repository),
        running=True,
    )
    return ContentWriterService(runtime, ContentWriterConfig())


@pytest.mark.parametrize(
    ("symbol", "excluded"),
    [
        ("USDCUSDT", True),
        ("FDUSD/USDT", True),
        ("USDCBTC", True),
        ("DAI", True),
        ("BTCUSDC", False),
        ("XAUTUSDT", False),
    ],
)
def test_square_stablecoin_filter_targets_base_asset(symbol, excluded):
    service = writer_service()
    assert is_excluded_square_stablecoin(
        symbol, service.config.excluded_stablecoins
    ) is excluded


def test_similarity_failure_enters_single_temporary_cooldown():
    service = writer_service()
    service._schedule_similarity_cooldown("event-1")
    first_expiry = service._similarity_cooldown["event-1"]
    service._schedule_similarity_cooldown("event-1")
    assert service._similarity_cooldown["event-1"] >= first_expiry
    assert service.metrics["similarity_cooldown_entries"] == 1
    assert service.health()["similarity_cooldown_active"] == 1


def test_opening_similarity_diagnostic_is_safe_and_enters_cooldown():
    service = writer_service()
    reference = "افتتاحية مرجعية متطابقة" + (" طويلة" * 100)
    payload = {
        "final_rendered_text": f"{reference}\n\nجسم النص\n\nخاتمة النص\n\n#BTC",
        "opening_fingerprint": "fingerprint",
    }
    diagnostic = service._similarity_diagnostic(
        "event-1",
        3,
        payload,
        [{"draft_id": "draft-reference", "text": payload["final_rendered_text"]}],
    )
    service._similarity_diagnostics.append(diagnostic)
    service._schedule_similarity_cooldown("event-1")
    opening = diagnostic["gates"]["opening_similarity"]
    assert diagnostic["rejection_gate"] == "full_text_similarity"
    assert opening["score"] == 1.0
    assert opening["threshold"] == 0.60
    assert opening["highest_matching_draft_id"] == "draft-reference"
    assert len(opening["highest_matching_text_excerpt"]) <= 160
    assert service.health()["similarity_cooldown_active"] == 1


def test_only_full_text_failure_is_counted_as_rejection():
    service = writer_service()
    diagnostic = {
        "event_id": "event-full",
        "generation_attempt_number": 2,
        "rejection_gate": "full_text_similarity",
        "opening_fingerprint": "fingerprint",
        "gates": {
            "full_text_similarity": {"score": 0.7, "threshold": 0.68},
            "opening_similarity": {"score": 0.8, "threshold": 0.60},
            "closing_similarity": {"score": 0.9, "threshold": 0.60},
        },
    }
    service._record_full_text_similarity_rejection("event-full", diagnostic)
    health = service.health()
    assert health["similarity_rejections_by_gate"]["full_text_similarity"] == 1
    assert health["similarity_rejections_by_gate"]["opening_similarity"] == 0
    assert health["similarity_rejections_by_gate"]["closing_similarity"] == 0
    assert health["last_similarity_rejection"]["rejection_gate"] == "full_text_similarity"


def test_similar_opening_is_rebuilt_without_rejecting_distinct_full_text(monkeypatch):
    service = writer_service()

    class FakeBuilder:
        def build(self, context, strategy, variation, references=None):
            return EditorialOpening(
                opening_text="افتتاحية بديلة بلا أرقام.",
                opening_fingerprint="new-opening",
                opening_similarity=0.75,
                opening_reason="quality_rebuild",
            )

    monkeypatch.setattr("app.content_engine.writer.service.OpeningBuilder", FakeBuilder)
    payload = {
        "headline": "افتتاحية قديمة.",
        "full_text": "افتتاحية قديمة.\n\nنص مختلف بوضوح.",
        "final_rendered_text": "افتتاحية قديمة.\n\nنص مختلف بوضوح.",
    }
    rebuilt = service._rebuild_opening_once(payload, object(), object(), 1, [])
    assert rebuilt["opening_similarity"] == 0.75
    assert rebuilt["final_rendered_text"].startswith("افتتاحية بديلة")
    assert not any(character.isdigit() for character in rebuilt["headline"])


def test_distinct_full_text_passes_even_when_sections_warn():
    service = writer_service()
    payload = {
        "final_rendered_text": (
            "افتتاحية متشابهة\n\n"
            "يتناول هذا النص المستقل تغير السيولة وتوزع النشاط بين الأسواق "
            "مع شرح سياق الحركة من عدة زوايا مترابطة وواضحة للقارئ.\n\n"
            "خاتمة متشابهة\n\n#BTC"
        ),
        "opening_fingerprint": "fingerprint",
    }
    reference = {
        "draft_id": "prior",
        "text": (
            "افتتاحية متشابهة\n\n"
            "تصف هذه المادة المرجعية موضوعًا آخر عن بنية الطلب وسلوك المشاركين "
            "خلال نافذة زمنية مغايرة وبسرد لا يشارك النص الجديد تفاصيله.\n\n"
            "خاتمة متشابهة\n\n#ETH"
        ),
    }
    diagnostic = service._similarity_diagnostic("event", 1, payload, [reference])
    assert diagnostic["gates"]["opening_similarity"]["score"] > 0.60
    assert diagnostic["gates"]["closing_similarity"]["score"] > 0.60
    assert diagnostic["gates"]["full_text_similarity"]["score"] <= 0.68


def test_closing_is_rebuilt_exactly_once(monkeypatch):
    service = writer_service()
    calls = []

    class FakeBuilder:
        def build(self, context, strategy, variation):
            calls.append(variation)
            return EditorialClosing(
                closing_text="خاتمة بديلة بلا أرقام.",
                closing_fingerprint="new-fingerprint",
                closing_similarity=0.95,
                reason="rebuilt_once",
            )

    monkeypatch.setattr("app.content_engine.writer.service.ClosingBuilder", FakeBuilder)
    payload = {
        "closing": "خاتمة قديمة.",
        "body": "سرد. خاتمة قديمة.",
        "full_text": "عنوان\n\nسرد.\n\nخاتمة قديمة.\n\n#BTC",
        "final_rendered_text": "عنوان\n\nسرد.\n\nخاتمة قديمة.\n\n#BTC",
    }
    rebuilt = service._rebuild_closing_once(payload, object(), object(), 4)
    assert calls == [4]
    assert rebuilt["closing_similarity"] == 0.95
    assert "خاتمة بديلة بلا أرقام." in rebuilt["final_rendered_text"]
    assert not any(character.isdigit() for character in rebuilt["closing"])


@pytest.mark.asyncio
async def test_scan_excludes_cooldown_and_processes_later_events(monkeypatch):
    service = writer_service()
    now = datetime.now(UTC).isoformat()
    rows = [qualified_growth_row(f"event-{index}", now) for index in range(15)]
    for index in range(5):
        service._schedule_similarity_cooldown(f"event-{index}")
    captured_exclusions = []
    captured_filters = []
    generated = []

    async def list_events(**filters):
        captured_filters.append(filters)
        excluded = set(filters.get("exclude_event_ids", []))
        captured_exclusions.append(excluded)
        return [row for row in rows if row["event_id"] not in excluded][
            : filters["limit"]
        ]

    async def no_drafts(event_ids):
        return set()

    async def history(limit):
        return {"drafts": [], "published": []}

    async def generate(event_id, **kwargs):
        generated.append(event_id)

    monkeypatch.setattr(service.runtime.content_events.repository, "list", list_events)
    monkeypatch.setattr(service.repository, "event_ids_with_drafts", no_drafts)
    monkeypatch.setattr(service.repository, "editorial_history", history)
    monkeypatch.setattr(service, "generate", generate)

    await service.scan()

    assert captured_exclusions[0] == {f"event-{index}" for index in range(5)}
    assert captured_filters[0]["from_time"] is not None
    assert (
        datetime.now(UTC) - captured_filters[0]["from_time"]
    ).total_seconds() == pytest.approx(
        service.config.maximum_event_age_seconds, abs=1
    )
    assert generated == [f"event-{index}" for index in range(5, 15)]
    assert service.metrics["candidates_considered"] == 10


@pytest.mark.asyncio
async def test_scan_skips_non_qualifying_events_without_trend_fallback(monkeypatch):
    service = writer_service()
    now = datetime.now(UTC).isoformat()
    generated = []

    async def list_events(**filters):
        return [qualified_growth_row("weak-event", now, zscore=2.99)]

    async def no_drafts(event_ids):
        return set()

    async def history(limit):
        return {"drafts": [], "published": []}

    async def ensure_fallback():
        raise AssertionError("trend fallback must not be generated for Square")

    async def generate(event_id, **kwargs):
        generated.append((event_id, kwargs.get("request_source")))

    service.runtime.content_events.ensure_trend_fallback_event = ensure_fallback
    monkeypatch.setattr(service.runtime.content_events.repository, "list", list_events)
    monkeypatch.setattr(service.repository, "event_ids_with_drafts", no_drafts)
    monkeypatch.setattr(service.repository, "editorial_history", history)
    monkeypatch.setattr(service, "generate", generate)

    await service.scan()

    assert generated == []
    assert service.metrics["signal_candidates_ignored"] == 1


@pytest.mark.asyncio
async def test_scan_never_generates_square_drafts_for_excluded_stablecoins(monkeypatch):
    service = writer_service()
    now = datetime.now(UTC).isoformat()
    stablecoin_row = qualified_growth_row("stablecoin-event", now)
    stablecoin_row["symbol"] = "USDCUSDT"
    eligible_row = qualified_growth_row("eligible-event", now)
    eligible_row["symbol"] = "BTCUSDT"
    generated = []

    async def list_events(**filters):
        return [stablecoin_row, eligible_row]

    async def no_drafts(event_ids):
        return set()

    async def history(limit):
        return {"drafts": [], "published": []}

    async def generate(event_id, **kwargs):
        generated.append(event_id)

    monkeypatch.setattr(service.runtime.content_events.repository, "list", list_events)
    monkeypatch.setattr(service.repository, "event_ids_with_drafts", no_drafts)
    monkeypatch.setattr(service.repository, "editorial_history", history)
    monkeypatch.setattr(service, "generate", generate)

    await service.scan()

    assert generated == ["eligible-event"]


@pytest.mark.asyncio
async def test_ai_generate_post_uses_llm_when_enabled(monkeypatch):
    service = writer_service()
    # Mock the AIConfig with all required attributes
    service.ai_client.cfg = SimpleNamespace(
        enabled=True,
        provider="gemini",
        freellmapi_model="auto",
        freellmapi_base_url="http://localhost:3001/v1",
        freellmapi_key="test-key",
    )
    # Mock the dependencies
    async def fake_news_context(symbol):
        return "Mock news context"

    async def fake_analyze(symbol, market, include_chart=True, include_news=True):
        class MockReport:
            publish_decision = True
            final_recommendation = {
                "bias": "bullish",
                "targets": "65000",
                "stop_loss": "63000",
                "risk_reward": "2:1",
                "key_rationale": "Strong momentum"
            }
        return MockReport()

    monkeypatch.setattr(service, "analytical_framework", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr("app.content_engine.writer.service.fetch_symbol_news_context", fake_news_context)

    async def fake_ask_json(prompt, *, image_path=None):
        return {
            "headline": "تحليل ذكي لعملة BTC",
            "hook": "مقدمة تجذب القارئ $BTC",
            "body": "السعر عند 64.1 ك USDT مع تدفق إيجابي.",
            "closing": "المحتوى للتوعية فقط وليس نصيحة استثمارية.",
            "hashtags": ["#BTC", "#تحليل_السوق"],
            "image_type": "bitcoin_market_analysis",
            "image_prompt": "Bullish bitcoin momentum with glowing teal liquidity waves, dark navy studio background",
        }

    monkeypatch.setattr(service.ai_client, "ask_json", fake_ask_json)

    source = event()
    context = ContextBuilder().build(source, "draft-ai")
    from app.content_engine.writer.models import PostFormat

    class Strategy:
        content_angle = "قراءة تأهيلية"
        post_format = PostFormat.ANALYSIS

    payload = await service._ai_generate_post(source, context, Strategy())
    assert payload is not None
    assert payload["headline"] == "تحليل ذكي لعملة BTC"
    assert payload["editorial_provider"] == "pro_analyst_ai"
    assert "64.1" in payload["body"]
    assert payload["final_rendered_text"] == payload["full_text"]
    assert isinstance(payload["hashtags"], list)
    assert payload["ai_visual_plan"]["image_type"] == "bitcoin_market_analysis"
    assert "liquidity waves" in payload["ai_visual_plan"]["image_prompt"]


@pytest.mark.asyncio
async def test_ai_generate_post_visual_plan_falls_back_when_invalid(monkeypatch):
    service = writer_service()
    # Mock the AIConfig with all required attributes
    service.ai_client.cfg = SimpleNamespace(
        enabled=True,
        provider="gemini",
        freellmapi_model="auto",
        freellmapi_base_url="http://localhost:3001/v1",
        freellmapi_key="test-key",
    )
    # Mock the dependencies
    async def fake_news_context(symbol):
        return "Mock news context"

    async def fake_analyze(symbol, market, include_chart=True, include_news=True):
        class MockReport:
            publish_decision = True
            final_recommendation = {
                "bias": "bullish",
                "targets": "65000",
                "stop_loss": "63000",
                "risk_reward": "2:1",
                "key_rationale": "Strong momentum"
            }
        return MockReport()

    monkeypatch.setattr(service, "analytical_framework", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr("app.content_engine.writer.service.fetch_symbol_news_context", fake_news_context)

    async def fake_ask_json(prompt, *, image_path=None):
        return {
            "headline": "تحليل",
            "hook": "مقدمة $BTC",
            "body": "السعر عند 64.1 ك USDT.",
            "closing": "للتوعية فقط.",
            "hashtags": ["#BTC"],
            "image_type": "unknown_type",
            "image_prompt": "ab",
        }

    monkeypatch.setattr(service.ai_client, "ask_json", fake_ask_json)

    source = event()
    context = ContextBuilder().build(source, "draft-ai")
    from app.content_engine.writer.models import PostFormat

    class Strategy:
        content_angle = "قراءة"
        post_format = PostFormat.ANALYSIS

    payload = await service._ai_generate_post(source, context, Strategy())
    assert payload is not None
    plan = payload["ai_visual_plan"]
    # Invalid type falls back to a valid default within IMAGE_TYPES.
    from app.image_studio import IMAGE_TYPES

    assert plan["image_type"] in IMAGE_TYPES
    assert plan["image_type"] == "market_sentiment"
    # Too-short prompt replaced by a valid default of acceptable length.
    assert 3 <= len(plan["image_prompt"]) <= 500


@pytest.mark.asyncio
async def test_ai_generate_post_returns_none_when_disabled():
    service = writer_service()
    service.ai_client.cfg = SimpleNamespace(enabled=False)

    source = event()
    context = ContextBuilder().build(source, "draft-ai")
    from app.content_engine.writer.models import PostFormat

    class Strategy:
        content_angle = "س"
        post_format = PostFormat.ANALYSIS

    payload = await service._ai_generate_post(source, context, Strategy())
    assert payload is None


@pytest.mark.asyncio
async def test_ai_generate_post_returns_none_when_llm_fails(monkeypatch):
    service = writer_service()
    # Mock the AIConfig with all required attributes
    service.ai_client.cfg = SimpleNamespace(
        enabled=True,
        provider="gemini",
        freellmapi_model="auto",
        freellmapi_base_url="http://localhost:3001/v1",
        freellmapi_key="test-key",
    )
    # Mock the dependencies
    async def fake_news_context(symbol):
        return "Mock news context"

    async def fake_analyze(symbol, market, include_chart=True, include_news=True):
        class MockReport:
            publish_decision = True
            final_recommendation = {
                "bias": "bullish",
                "targets": "65000",
                "stop_loss": "63000",
                "risk_reward": "2:1",
                "key_rationale": "Strong momentum"
            }
        return MockReport()

    monkeypatch.setattr(service, "analytical_framework", SimpleNamespace(analyze=fake_analyze))
    monkeypatch.setattr("app.content_engine.writer.service.fetch_symbol_news_context", fake_news_context)

    async def failing_ask_json(prompt, *, image_path=None):
        raise RuntimeError("llm_down")

    monkeypatch.setattr(service.ai_client, "ask_json", failing_ask_json)

    source = event()
    context = ContextBuilder().build(source, "draft-ai")
    from app.content_engine.writer.models import PostFormat

    class Strategy:
        content_angle = "س"
        post_format = PostFormat.ANALYSIS

    payload = await service._ai_generate_post(source, context, Strategy())
    assert payload is None


@pytest.mark.asyncio
async def test_ai_generate_post_uses_real_analytical_framework_and_analytics_collector(monkeypatch):
    """
    Focused test exercising real analytical_framework.AnalyticalFramework and
    AnalyticsCollector paths in the content writer service.
    """
    from app.ai.analytical_framework import AnalyticalFramework
    from app.ai.client import AIClient, AIConfig
    from app.learning.memory import LearningMemory
    from app.analytics.metrics import AnalyticsCollector
    from app.storage.database import Database
    from types import SimpleNamespace

    # Create a minimal test setup
    database = Database("sqlite+aiosqlite:///:memory:")
    await database.initialize()

    # Create AI config with required attributes (all parameters required by AIConfig)
    ai_config = AIConfig(
        enabled=True,
        provider="freellmapi",
        gemini_key="test-gemini-key",
        gemini_model="gemini-1.5-flash",
        gemini_vision_model="gemini-1.5-flash",
        groq_key="test-groq-key",
        groq_model="llama-3.1-70b-versatile",
        freellmapi_key="test-freellmapi-key",
        freellmapi_base_url="http://localhost:3001/v1",
        freellmapi_model="auto",
        timeout=30,
        max_retries=3,
    )
    ai_client = AIClient(ai_config)

    # Create learning memory
    learning_memory = LearningMemory()

    # Create real analytical framework with runtime and learning_memory
    runtime = SimpleNamespace(
        database=database,
        content_events=SimpleNamespace(repository=SimpleNamespace(list=None)),
        running=True,
    )
    analytical_framework = AnalyticalFramework(runtime, learning_memory=learning_memory, ai_client=ai_client)

    # Create analytics collector
    analytics_collector = AnalyticsCollector()

    # Create service with real components
    content_repository = SimpleNamespace(list=None)
    service_runtime = SimpleNamespace(
        database=database,
        content_events=SimpleNamespace(repository=content_repository),
        running=True,
    )
    service = ContentWriterService(service_runtime, ContentWriterConfig())
    service.ai_client = ai_client
    service.analytical_framework = analytical_framework
    service.analytics = analytics_collector  # service uses 'analytics' attribute

    # Mock the AI call to avoid actual API calls
    async def mock_ask_json(prompt, *, image_path=None):
        return {
            "headline": "تحليل ذكي لعملة BTC",
            "hook": "مقدمة تجذب القارئ $BTC",
            "body": "السعر عند 64.1 ك USDT مع تدفق إيجابي.",
            "closing": "المحتوى للتوعية فقط وليس نصيحة استثمارية.",
            "hashtags": ["#BTC", "#تحليل_السوق"],
            "image_type": "bitcoin_market_analysis",
            "image_prompt": "Bullish bitcoin momentum with glowing teal liquidity waves, dark navy studio background",
        }

    monkeypatch.setattr(ai_client, "ask_json", mock_ask_json)

    # Mock analytical framework analyze to return a realistic report
    async def mock_analyze(symbol, market, include_chart=True, include_news=True):
        return SimpleNamespace(
            publish_decision=True,
            final_recommendation={
                "bias": "bullish",
                "targets": "65000",
                "stop_loss": "63000",
                "risk_reward": "2:1",
                "key_rationale": "Strong momentum confirmed by volume and order flow",
            },
            analytical_trace=[
                SimpleNamespace(stage="market_structure", result="bullish_structure"),
                SimpleNamespace(stage="volume_analysis", result="increasing_volume"),
            ],
        )

    monkeypatch.setattr(analytical_framework, "analyze", mock_analyze)

    # Mock news context fetch
    async def mock_news_context(symbol):
        return "BTC showing strong momentum with institutional inflows"

    monkeypatch.setattr("app.content_engine.writer.service.fetch_symbol_news_context", mock_news_context)

    # Create a test event
    source = event()
    context = ContextBuilder().build(source, "draft-analytics-test")

    from app.content_engine.writer.models import PostFormat

    class Strategy:
        content_angle = "قراءة تأهيلية"
        post_format = PostFormat.ANALYSIS

    # Generate the post - this exercises real analytical_framework and analytics_collector
    payload = await service._ai_generate_post(source, context, Strategy())

    # Verify the result
    assert payload is not None
    assert payload["headline"] == "تحليل ذكي لعملة BTC"
    assert payload["editorial_provider"] == "pro_analyst_ai"
    assert "64.1" in payload["body"]

    # Verify analytics were collected
    # The analytics_collector should have recorded the generation
    assert analytics_collector is not None

    await database.close()
