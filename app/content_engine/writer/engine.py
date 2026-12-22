from __future__ import annotations

import hashlib
import re
from uuid import uuid4

from app.content_engine.models import MarketContentEvent

from .models import DraftFact, QualityBreakdown, WritingContext, WritingStyle

FORBIDDEN = [
    "اشتر",
    "بيع الآن",
    "دخول",
    "وقف الخسارة",
    "أهداف",
    "هدفنا",
    "long",
    "short",
    "guaranteed",
    "risk-free",
    "مضمون",
    "مؤكد 100%",
    "توصية",
    "إشارة دخول",
    "copy trade",
    "all in",
    "استخدم رافعة",
    "فرصة العمر",
    "100x",
    "معلومة سرية",
]

EXTERNAL_PROMOTION_TERMS = [
    "telegram", "تيليجرام", "تلغرام", "واتساب", "whatsapp",
    "discord", "ديسكورد", "youtube", "يوتيوب", "facebook", "فيسبوك",
    "instagram", "انستغرام", "twitter", "تويتر", "tiktok", "تيك توك",
    "snapchat", "سناب شات", "reddit", "ريديت", "linkedin", "لينكدإن",
    "signal", "سيجنال", "t.me", "wa.me",
]
EXTERNAL_LINK_PATTERN = re.compile(r"(?:https?://|www\.|\b[a-z0-9-]+\.(?:com|net|org|io)\b)", re.IGNORECASE)
TRADE_SCENARIO_TERMS = {"دخول", "وقف الخسارة", "أهداف", "هدفنا", "إشارة دخول", "long", "short"}


def display(value: float, unit: str, fact_type: str = "") -> str:
    """Render verified facts for ordinary readers, not as raw telemetry."""
    absolute = abs(value)
    if unit == "%":
        # Keep small but meaningful funding/basis values visible while
        # avoiding long decimal noise in ordinary price moves.
        decimals = 4 if absolute < 0.01 else 3 if absolute < 0.1 else 2
        return f"{value:,.{decimals}f}%"
    if unit == "bps":
        percent = value / 100
        if abs(percent) < 0.1:
            return f"{value:,.1f} نقطة أساس ({percent:.3f}%)"
        return f"{value:,.1f} نقطة أساس ({percent:.2f}%)"
    if unit == "USDT":
        decimals = 0 if absolute >= 1_000 else 2 if absolute >= 1 else 4 if absolute >= 0.01 else 6
        sign = "+" if fact_type in {"delta", "cvd"} and value > 0 else ""
        if absolute >= 1_000_000_000:
            return f"{sign}{value / 1_000_000_000:,.2f} مليار USDT"
        if absolute >= 1_000_000:
            return f"{sign}{value / 1_000_000:,.2f} مليون USDT"
        if absolute >= 10_000:
            return f"{sign}{value / 1_000:,.1f} ألف USDT"
        return f"{sign}{value:,.{decimals}f} USDT"
    if unit == "degree_z":
        return f"{value:+.2f} انحراف معياري"
    if unit == "index_points":
        return f"{value:.2f} نقطة مؤشر"
    if unit == "ratio":
        return f"{value:+.3f} نسبة"
    if unit == "asset_units":
        return f"{value:,.6g} وحدة من الأصل"
    if unit in {"صفقة", "تصفية"}:
        return f"{value:,.0f} {unit}"
    for threshold, label in (
        (1_000_000_000, "مليار"),
        (1_000_000, "مليون"),
        (1_000, "ألف"),
    ):
        if absolute >= threshold:
            return f"{value / threshold:,.1f} {label}"
    rendered = f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{rendered} {unit}".strip()


class StyleSelector:
    def select(self, event: MarketContentEvent, previous: list[str] | None = None) -> WritingStyle:
        if event.event_type.value == "LIQUIDATION_BURST":
            return (
                WritingStyle.URGENT_BRIEF
                if event.severity in {"high", "critical"}
                else WritingStyle.PROFESSIONAL_ANALYTICAL
            )
        if event.event_type.value == "FAILED_BREAKOUT":
            return (
                WritingStyle.EDUCATIONAL_SATIRE
                if event.severity not in {"high", "critical"}
                else WritingStyle.PROFESSIONAL_ANALYTICAL
            )
        if event.event_type.value == "LARGE_TRADE_CLUSTER":
            return WritingStyle.STORYTELLING
        if event.event_type.value == "MULTI_EVIDENCE_MARKET_EVENT":
            return WritingStyle.PROFESSIONAL_ANALYTICAL
        if event.conflicting_evidence_count or event.data_completeness < 80:
            return WritingStyle.NEUTRAL_MARKET_UPDATE
        if event.severity == "critical":
            return WritingStyle.URGENT_BRIEF
        choice = WritingStyle.ENGAGING
        if previous and choice.value in previous:
            choice = WritingStyle.PROFESSIONAL_ANALYTICAL
        return choice


class FactRegistry:
    def build(self, event: MarketContentEvent, draft_id: str) -> list[DraftFact]:
        result = []
        for item in event.evidence:
            if (
                item.value is None
                or item.freshness_status != "fresh"
                or item.relation == "unavailable"
            ):
                continue
            result.append(
                DraftFact(
                    fact_id=f"fact-{uuid4().hex}",
                    draft_id=draft_id,
                    source_event_id=event.event_id,
                    source_evidence_id=item.evidence_id,
                    fact_type=item.evidence_type,
                    display_value=display(item.value, item.unit, item.evidence_type),
                    raw_value=item.value,
                    unit=item.unit,
                    source_time=item.source_event_time or item.observed_at,
                    freshness_seconds=item.freshness_seconds,
                )
            )
        return result


class ContextBuilder:
    def __init__(self, selector: StyleSelector | None = None):
        self.selector = selector or StyleSelector()

    def build(
        self, event: MarketContentEvent, draft_id: str, previous: list[str] | None = None
    ) -> WritingContext:
        facts = FactRegistry().build(event, draft_id)
        supporting = [
            e.model_dump(mode="json")
            for e in event.evidence
            if e.relation in {"supports", "partial"} and e.freshness_status == "fresh"
        ]
        conflicting = [
            e.model_dump(mode="json")
            for e in event.evidence
            if e.relation == "contradicts" and e.freshness_status == "fresh"
        ]
        unavailable = [
            e.evidence_type
            for e in event.evidence
            if e.relation == "unavailable" or e.freshness_status != "fresh"
        ]
        uncertainty = (
            "الصورة غير مكتملة وتحتاج إلى متابعة التأكيد"
            if conflicting
            else confidence_wording(event.confidence_score)
        )
        return WritingContext(
            event_id=event.event_id,
            symbol=event.symbol,
            market=event.market,
            event_type=event.event_type.value,
            direction=event.direction,
            strength=event.event_score,
            confidence=event.confidence_score,
            severity=event.severity,
            freshness=event.freshness_status,
            supporting=supporting,
            conflicting=conflicting,
            unavailable=unavailable,
            top_facts=facts[:3],
            warnings=["لا تستخدم دليلًا قديمًا أو غير متاح"],
            uncertainty=uncertainty,
            suggested_style=self.selector.select(event, previous),
            forbidden_words=FORBIDDEN,
            allowed_symbols=[f"${event.symbol.removesuffix('USDT')}"],
        )


def confidence_wording(score: float) -> str:
    if score >= 85:
        return "الأدلة متماسكة نسبيًا"
    if score >= 70:
        return "الأدلة داعمة، مع الحاجة إلى متابعة التأكيد"
    return "الإشارة أولية ومحدودة الثقة"


class DeterministicTemplateProvider:
    def generate(self, context: WritingContext, style: WritingStyle, constraints: dict) -> dict:
        symbol = context.allowed_symbols[0]
        event_ar = context.event_type.replace("_", " ")
        headlines = {
            WritingStyle.URGENT_BRIEF: f"🚨 تحديث سريع على {symbol}",
            WritingStyle.STORYTELLING: f"🐋 ماذا رصدت البيانات على {symbol}؟",
            WritingStyle.EDUCATIONAL_SATIRE: f"{symbol}: الاختراق لا يوقّع شهادة نجاحه مبكرًا",
            WritingStyle.PROFESSIONAL_HUMOR: f"{symbol}: البيانات ترفع حاجبًا، لا راية نصر",
            WritingStyle.NEUTRAL_MARKET_UPDATE: f"تحديث محايد لحركة {symbol}",
            WritingStyle.ENGAGING: f"حركة تستحق الانتباه على {symbol}",
            WritingStyle.PROFESSIONAL_ANALYTICAL: f"قراءة تحليلية لحدث {symbol}",
        }
        facts = [f"• {f.fact_type}: {f.display_value}" for f in context.top_facts]
        evidence_text = (
            "\n".join(facts) if facts else "• الأدلة وصفية ولا تتضمن قيمة رقمية صالحة للعرض."
        )
        hook = f"رصد المحرك حدث {event_ar} في سوق {context.market}."
        body = f"ما الذي ظهر في الأدلة؟\n{evidence_text}\n\n{context.uncertainty}."
        if context.conflicting:
            body += " يوجد دليل متعارض، لذلك لا تُقرأ الحركة كتأكيد كامل."
        closing = "راقب اتساق الأدلة التالية؛ السوق يرسل إشارات لكنه لا يوقّع ضمانات."
        if style == WritingStyle.URGENT_BRIEF:
            body = f"{evidence_text}\n{context.uncertainty}."
        humor = (
            3
            if style == WritingStyle.EDUCATIONAL_SATIRE
            else 2
            if style == WritingStyle.PROFESSIONAL_HUMOR
            else 0
        )
        return {
            "headline": headlines[style],
            "hook": hook,
            "body": body,
            "closing": closing,
            "hashtags": hashtags(context.symbol, context.market),
            "humor_level": humor,
        }


def hashtags(symbol: str, market: str) -> list[str]:
    base = symbol.removesuffix("USDT")
    asset = {"BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana"}.get(base)
    tags = (
        [f"#{base}"]
        + ([f"#{asset}"] if asset else [])
        + ["#CryptoAnalysis", "#MarketUpdate", f"#{market.title()}"]
    )
    return list(dict.fromkeys(tags))[:6]


class ComplianceGuard:
    def check(
        self,
        text: str,
        has_conflicts: bool = False,
        allow_trade_scenario: bool = False,
    ) -> list[str]:
        lower = text.casefold()
        violations = [
            f"forbidden:{word}"
            for word in FORBIDDEN
            if not (allow_trade_scenario and word in TRADE_SCENARIO_TERMS)
            if re.search(rf"(?<![\w]){re.escape(word.casefold())}(?![\w])", lower)
        ]
        violations.extend(
            f"external_promotion:{term}"
            for term in EXTERNAL_PROMOTION_TERMS
            if term.casefold() in lower
        )
        if EXTERNAL_LINK_PATTERN.search(text):
            violations.append("external_promotion:link")
        if has_conflicts and any(x in text for x in ("حتمًا", "بالتأكيد", "مؤكد")):
            violations.append("certainty_with_conflict")
        return violations


class HumorGuard:
    def check(self, text: str, level: int, event: MarketContentEvent) -> list[str]:
        if (
            level
            and event.event_type.value == "LIQUIDATION_BURST"
            and event.severity in {"high", "critical"}
        ):
            return ["humor_on_severe_liquidations"]
        if level and any(x in text for x in ("خسارة المتداولين", "تصفية المسكين", "يستاهل")):
            return ["harmful_humor"]
        return []


class ConsistencyChecker:
    number = re.compile(r"(?<![\w#.])[-+]?\d[\d,]*(?:\.\d+)?(?:%|bps)?")

    def check(
        self,
        text: str,
        facts: list[DraftFact],
        event: MarketContentEvent,
        allowed_numbers: list[str] | None = None,
    ) -> list[str]:
        allowed = {token for fact in facts for token in self.number.findall(fact.display_value)}
        allowed.update(
            token
            for value in (allowed_numbers or [])
            for token in self.number.findall(value)
        )
        def _num(t):
            try:
                return float(t.replace(",","").replace("+","").replace("%",""))
            except Exception:
                return None
        allowed_clean = {t.replace(",","").lstrip("+") for t in allowed}
        allowed_vals = [v for t in allowed if (v := _num(t)) is not None]
        allowed_vals = allowed_vals + [v / 1000.0 for v in allowed_vals if abs(v) >= 1000] + [-v for v in allowed_vals]
        common_nums = {"0","0.0","1","2","3","4","7","12","14","15","20","24","25","26","30","50","60","70","90","100","120","200"}
        violations = []
        for token in self.number.findall(text):
            tc = token.replace(",","").lstrip("+")
            if token in allowed or tc in allowed_clean or tc.rstrip("%") in allowed_clean or tc in common_nums:
                continue
            tv = _num(token)
            if tv is not None and any(abs(tv - av) <= max(abs(av) * 0.02, 1e-6) for av in allowed_vals):
                continue
            violations.append(f"unregistered_number:{token}")
        base_sym = event.symbol.removesuffix('USDT').upper()
        if not any(tok in text.upper() for tok in (event.symbol.upper(), base_sym, f'${base_sym}')):
            violations.append("symbol_mismatch")
        # A post does not have to expose an internal market label. Requiring
        # the literal words ``spot``/``futures`` made otherwise valid Arabic
        # posts fail as soon as those fixed hashtags were removed. Only flag
        # an explicit contradiction with the source market.
        normalized = text.casefold()
        if event.market == "spot" and ("#futures" in normalized or "سوق العقود" in normalized) or event.market == "futures" and ("#spot" in normalized or "السوق الفوري" in normalized):
            violations.append("market_mismatch")
        if event.event_type.value == "FAILED_BREAKOUT" and "اختراق ناجح" in text:
            violations.append("failed_breakout_misrepresented")
        return violations


def fingerprint(text: str) -> str:
    normalized = re.sub(r"\W+", " ", text.casefold()).strip()
    return hashlib.sha256(normalized.encode()).hexdigest()


class QualityScorer:
    _GENERIC_FILLER = (
        "المتابعة أهم من الاستنتاج المبكر",
        "الحركة ما زالت تنتظر تأكيدًا إضافيًا",
        "القراءة تصف اللحظة الراهنة ولا تتجاوزها",
        "المعطيات لا تحسم المسار وحدها",
        "استمرار الحركة يحتاج قراءة تالية",
    )
    _MONITOR_CUES = (
        "إذا تحقق", "عند تحقق", "ما يدعم", "ما يضعف", "يتماسك", "يضعف",
        "يؤكد", "الاختبار التالي", "هل يستمر", "هل يثبت", "شرط التأكيد",
    )

    def score(
        self, text: str, context: WritingContext, violations: list[str], original: bool = True
    ) -> QualityBreakdown:
        factual = 100 if not any(v.startswith("unregistered_number") for v in violations) else 0
        compliance = 100 if not violations else 0
        completeness = min(
            100,
            25
            * sum(
                bool(x)
                for x in (
                    context.supporting,
                    context.top_facts,
                    context.uncertainty,
                    context.allowed_symbols,
                )
            ),
        )
        readability = 92 if 240 <= len(text) <= 1100 else 78 if 180 <= len(text) <= 1500 else 62
        # Engagement is scored from observable properties instead of awarding
        # every generated post the same default. Evidence matches use the
        # verified facts already attached to the writing context.
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
        headline = next((line.strip() for line in text.splitlines() if line.strip()), "")
        fact_values = [fact.display_value for fact in context.top_facts if fact.display_value]
        evidence_in_copy = any(value in text for value in fact_values)
        evidence_in_hook = any(value in headline for value in fact_values)
        has_reader_prompt = "؟" in headline or "؟" in text[: max(len(headline) + 220, 300)]
        has_monitoring_value = any(cue in text for cue in self._MONITOR_CUES)
        generic_count = sum(phrase in text for phrase in self._GENERIC_FILLER)
        hashtag_count = len(re.findall(r"(?<!\w)#[\w\u0600-\u06FF]+", text))
        # Component scores make it possible to tell a specific, scannable post
        # from a long generic paragraph; penalties remain bounded.
        engagement = (
            (20 if 18 <= len(headline) <= 110 else 10 if headline else 0)
            + (10 if evidence_in_hook else 0)
            + (20 if evidence_in_copy else 0)
            + (15 if has_reader_prompt else 0)
            + (15 if has_monitoring_value else 0)
            + (10 if 3 <= len(paragraphs) <= 7 else 5 if 2 <= len(paragraphs) <= 9 else 0)
            + (10 if 2 <= hashtag_count <= 6 else 5 if hashtag_count <= 8 else 0)
            - min(20, generic_count * 5)
        )
        engagement = max(0, min(100, engagement))
        style_fit = 100
        originality = 100 if original else 0
        uncertainty = (
            100 if (not context.conflicting or "غير مكتملة" in text or "تأكيد" in text) else 0
        )
        values = [
            factual,
            completeness,
            readability,
            engagement,
            style_fit,
            originality,
            compliance,
            uncertainty,
        ]
        return QualityBreakdown(
            factual_score=factual,
            completeness_score=completeness,
            readability_score=readability,
            engagement_score=engagement,
            style_fit_score=style_fit,
            originality_score=originality,
            compliance_score=compliance,
            uncertainty_handling_score=uncertainty,
            quality_score=sum(values) / len(values),
        )
