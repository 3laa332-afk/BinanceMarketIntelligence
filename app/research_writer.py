from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.ai.client import AIClient
from app.ai.config import load_ai_config
from app.ai.intelligence_snapshot import (
    build_full_intelligence_snapshot,
    render_snapshot_for_prompt,
)
from app.storage.database import ResearchArticleRecord

logger = logging.getLogger(__name__)

RESEARCH_TYPES = {
    "daily_technical", "full_market", "altcoin_analysis", "bitcoin_ethereum",
    "liquidity_analysis", "news_analysis", "comparison", "weekly_report", "scenarios",
    "educational",
}


class AIResearchWriter:
    """Evidence-led research articles composed from the existing live intelligence services."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self.ai = AIClient(load_ai_config())

    async def generate(self, research_type: str, *, symbol: str = "BTCUSDT",
                       compare_symbol: str | None = None, market_type: str = "spot",
                       interval: str | None = None, news_item_id: str | None = None) -> dict[str, Any]:
        if research_type not in RESEARCH_TYPES:
            raise ValueError("research_type_invalid")
        if market_type not in {"spot", "futures"}:
            raise ValueError("market_type_invalid")
        symbol = symbol.strip().upper()
        interval = interval or ("1d" if research_type == "weekly_report" else "4h")
        symbols = [symbol]
        if research_type == "bitcoin_ethereum":
            symbols = ["BTCUSDT", "ETHUSDT"]
        elif research_type == "full_market":
            symbols = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT"]
        elif research_type == "comparison":
            if not compare_symbol:
                raise ValueError("compare_symbol_required")
            symbols = [symbol, compare_symbol.strip().upper()]
        selected_news = None
        if research_type == "news_analysis":
            selected_news = next((x for x in self.runtime.news_intelligence.items
                                  if x["item_id"] == news_item_id), None)
            if selected_news is None:
                raise ValueError("news_item_not_found")
            asset = (selected_news.get("mentioned_assets") or ["BTC"])[0]
            symbols = [f"{asset}USDT"]

        reports = []
        chart_images = []
        for current_symbol in symbols:
            report, chart_png = await self.runtime.chart_intelligence.generate(
                current_symbol, market_type, interval
            )
            reports.append(report)
            chart_images.append(chart_png)
        if selected_news:
            related_news = [selected_news]
        else:
            tickers = {r["symbol"].removesuffix("USDT") for r in reports}
            related_news = [x for x in self.runtime.news_intelligence.items
                            if tickers.intersection(x.get("mentioned_assets", []))
                            and x.get("published_at")
                            and datetime.fromisoformat(x["published_at"]) >= datetime.now(UTC) - timedelta(days=7)][:12]
        latest = reports[0]
        fingerprint = hashlib.sha256(json.dumps({
            "kind": research_type, "reports": [x["report_id"] for x in reports],
            "news": [x["item_id"] for x in related_news],
        }, sort_keys=True).encode()).hexdigest()
        async with self.runtime.database.sessions() as session:
            existing = await session.get(ResearchArticleRecord, fingerprint)
            if existing:
                return json.loads(existing.payload)

        evidence = [self._report_evidence(report) for report in reports]
        thesis = self._thesis(reports)
        if research_type == "educational":
            thesis = "يشرح التقرير طريقة قراءة البنية الفنية ومؤشراتها عبر مثال سوق فعلي مغلق؛ الأرقام وصف تاريخي لا توصية."
        scenarios = self._scenarios(reports)
        previous_studies = await self._previous_studies(symbols)
        article = {
            "article_id": fingerprint,
            "research_type": research_type,
            "title": self._title(research_type, symbols),
            "thesis": thesis,
            "executive_summary": self._summary(thesis, evidence, scenarios),
            "sections": [
                {"heading": "Market context", "body": self._context(reports)},
                {"heading": "Evidence", "facts": evidence},
                {"heading": "Cross-timeframe and structure", "body": self._structure(reports)},
                {"heading": "Relevant news", "items": [self._news_ref(x) for x in related_news]},
                {"heading": "Previous research", "items": previous_studies},
                {"heading": "Conditional scenarios", "items": scenarios},
                {"heading": "Risks and limitations", "items": self._risks(reports, related_news)},
                {"heading": "Conclusion", "body": self._conclusion(reports)},
            ],
            "reports": [{"report_id": x["report_id"], "symbol": x["symbol"],
                         "market_type": x["market_type"], "interval": x["interval"],
                         "last_price": x["last_price"], "source": x["source"],
                         "latest_candle_time": x["latest_candle_time"],
                         "image_url": x["image_url"]} for x in reports],
            "related_news_ids": [x["item_id"] for x in related_news],
            "previous_studies": previous_studies,
            "editorial_style": self._style(research_type),
            "generated_at": datetime.now(UTC).isoformat(),
            "writer_type": "deterministic_evidence_synthesis",
            "ai_text_generation": False,
            "review_required": True,
            "published": False,
        }
        cover = await asyncio.to_thread(
            self.runtime.image_studio.create_chart_cover, latest, chart_images[0]
        )
        article["cover_image"] = cover

        # ===== AI Scenario Generation (read-only analysis) =====
        if getattr(self.runtime, "settings", None) and self.runtime.settings.scenario_enabled:
            scenario_prompt = self._build_scenario_prompt(reports, selected_news, symbol, interval)
            image_path = None
            if chart_images:
                try:
                    tmp_chart = Path("data") / "tmp_scenario_chart.png"
                    tmp_chart.parent.mkdir(parents=True, exist_ok=True)
                    tmp_chart.write_bytes(chart_images[0])
                    image_path = str(tmp_chart)
                except Exception:
                    image_path = None
            try:
                scenario = await self.ai.ask_json(
                    scenario_prompt,
                    image_path=image_path,
                )
            except Exception as e:
                scenario = {
                    "bias": "neutral",
                    "confidence": 0.0,
                    "key_levels": {"support": [], "resistance": []},
                    "catalysts": [],
                    "risks": [],
                    "scenarios": [],
                    "error": f"ai_unavailable: {type(e).__name__}: {e}",
                    "disclaimer": "تحليل للقراءة فقط، ليس نصيحة استثمارية",
                }
            article["scenario"] = scenario

        async with self.runtime.database._write_lock, self.runtime.database.sessions() as session:
            concurrent = await session.get(ResearchArticleRecord, fingerprint)
            if concurrent:
                return json.loads(concurrent.payload)
            session.add(ResearchArticleRecord(article_id=fingerprint,
                research_type=research_type, symbol=latest["symbol"],
                created_at=datetime.now(UTC), payload=json.dumps(article, ensure_ascii=False)))
            await session.commit()
        return article

    def _build_scenario_prompt(self, reports: list, selected_news: dict | None,
                                symbol: str, interval: str) -> str:
        """يبني prompt لتحليل عميق: أخبار + شارت + سيناريوهات واضحة."""
        # ملخص الأخبار — إن توفرت الدالة، إلا نستخدم selected_news
        news_summary = None
        try:
            ni = getattr(self.runtime, "news_intelligence", None)
            if ni is not None and hasattr(ni, "to_ai_summary"):
                news_summary = ni.to_ai_summary(max_items=15)
        except Exception:
            news_summary = None
        if news_summary is None and selected_news:
            news_summary = {
                "count": 1,
                "items": [{
                    "title": selected_news.get("title"),
                    "source": selected_news.get("source"),
                    "published_at": selected_news.get("published_at"),
                    "mentioned_assets": selected_news.get("mentioned_assets", []),
                    "sentiment": selected_news.get("sentiment"),
                    "impact": selected_news.get("impact"),
                    "event_type": selected_news.get("event_type"),
                }],
            }
        if news_summary is None:
            news_summary = {"count": 0, "items": []}

        reports_trim = json.dumps(reports, ensure_ascii=False)[:1500]
        news_trim = json.dumps(news_summary, ensure_ascii=False)[:800]

        # السياق الاستخباري الكامل (None-safe) لكل الأصول محل الدراسة.
        intelligence_lines: list[str] = []
        _fs = None
        study_symbols = [symbol] + [
            report.get("symbol") for report in reports if report.get("symbol")
        ]
        for current_symbol in dict.fromkeys(study_symbols):
            try:
                snapshot = build_full_intelligence_snapshot(
                    self.runtime, current_symbol, "spot", include_chart=False
                )
                if current_symbol == symbol and _fs is None: _fs = snapshot
                rendered = render_snapshot_for_prompt(snapshot)
                if rendered and "لا تتوفر" not in rendered:
                    intelligence_lines.append(f"[{current_symbol}]\n{rendered}")
            except Exception as exc:  # noqa: BLE001 - aggregator is best-effort
                logger.debug(
                    "scenario_intelligence_snapshot_failed",
                    extra={"symbol": current_symbol, "error": str(exc)},
                )
                continue
        intelligence_block = (
            "\n".join(intelligence_lines)[:1800]
            if intelligence_lines
            else "لا يتوفر سياق استخباري إضافي."
        )
        contrarian_block = "لا توجد إشارة انعكاس عكسي قوية حالياً."
        try:
            from app.engines.contrarian_scanner import score_contrarian_from_snapshot
            _cr = score_contrarian_from_snapshot((_fs or build_full_intelligence_snapshot(self.runtime, symbol, "spot", include_chart=False)), reports[0] if reports and isinstance(reports[0], dict) else None)
            if _cr.get("score", 0) >= 45 and _cr.get("reasons"):
                contrarian_block = f"فرصة عكسية ({_cr['direction']}) {_cr['score']}/100: " + " | ".join(_cr["reasons"]) + ". قيّم سيناريو الانعكاس العكسي بجدية."
        except Exception:
            pass

        try:
            from app.engines.contrarian_brain import get_strategy_for_prompt
            _sb = get_strategy_for_prompt()
            if _sb: contrarian_block += chr(10) + _sb
            from app.engines.strategy_lab import match_live_strategies
            _cs0 = (reports[0].get('candles') if reports and isinstance(reports[0], dict) else []) or []
            _ml = match_live_strategies(_cs0)
            if _ml: contrarian_block += chr(10) + _ml
        except xception:
            pass
        return f"""أنت محلل تداول كمي خبير. مهمتك إنتاج تحليل عميق مبني على الأدلة، لا التخمين.

الرمز: {symbol}
الفاصل الزمني: {interval}
عدد التقارير: {len(reports)}

=== تقارير الشارت ===
{reports_trim}

=== السياق الاستخباري الكامل (هيمنة + مشتقات + سيولة/تدفق + نظام/إشارة) ===
{intelligence_block}

=== رادار الذكاء العكسي ===
{contrarian_block}

=== ملخص الأخبار الحديثة ===
{news_trim}

=== القواعد الصارمة ===
1. لا تخترع أرقامًا. إن غاب مستوى الدعم/المقاومة في البيانات، اكتب "غير محدد".
2. كل سيناريو يجب أن يحتوي: trigger (شرط التفعيل)، entry (منطقة الدخول)، invalidation (شرط الإلغاء)، target (الهدف)، risk_reward (نسبة O/R)، probability (0-1).
3. bias يجب أن يكون "bullish" أو "bearish" أو "neutral" فقط.
4. confidence رقم بين 0.0 و 1.0.
5. التزم بـ JSON صالح فقط، بدون أي نص خارجي.

=== المخطط المطلوب ===
{{
  "bias": "bullish|bearish|neutral",
  "confidence": 0.0,
  "summary": "جملتان تلخصان الصورة الحالية",
  "key_levels": {{
    "support": [0.0],
    "resistance": [0.0]
  }},
  "catalysts": ["حدث داعم 1", "حدث داعم 2"],
  "risks": ["خطر 1", "خطر 2"],
  "scenarios": [
    {{
      "name": "اسم السيناريو",
      "trigger": "شرط التفعيل",
      "entry": "منطقة الدخول",
      "invalidation": "شرط الإلغاء",
      "target": "الهدف",
      "risk_reward": "1:2",
      "probability": 0.0
    }}
  ],
  "disclaimer": "تحليل للقراءة فقط، ليس نصيحة استثمارية"
}}
"""

    async def list_scenarios(
        self,
        *,
        symbol: str | None = None,
        bias: str | None = None,
        min_confidence: float = 0.0,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        """
        يعيد السيناريوهات من جدول research_articles (قراءة فقط).

        - يقرأ payload JSON لكل مقال.
        - يستخرج article.get("scenario") إن وُجد.
        - يفلتر على symbol / bias / min_confidence.
        - يرتب حسب created_at تنازليًا (الأحدث أولًا) في الاستعلام.
        """
        if limit < 1 or limit > 500:
            raise ValueError("limit_out_of_range")
        if offset < 0:
            raise ValueError("offset_negative")
        if min_confidence < 0.0 or min_confidence > 1.0:
            raise ValueError("min_confidence_out_of_range")

        # نقرأ أكثر من limit لتعويض الفلترة بعد JSON parsing
        fetch_limit = min(limit * 4 + offset, 2000)

        async with self.runtime.database.sessions() as session:
            stmt = (
                select(ResearchArticleRecord)
                .order_by(ResearchArticleRecord.created_at.desc())
                .limit(fetch_limit)
            )
            rows = (await session.execute(stmt)).scalars().all()

        matched: list[dict] = []
        for row in rows:
            try:
                payload = json.loads(row.payload or "{}")
            except (json.JSONDecodeError, TypeError):
                continue
            scenario = payload.get("scenario")
            if not isinstance(scenario, dict):
                continue
            if scenario.get("error"):
                # نتخطى السيناريوهات التي فشل فيها AI
                continue

            article_symbol = getattr(row, "symbol", None) or ""
            article_symbol = str(article_symbol).upper()
            if symbol and article_symbol != symbol.strip().upper():
                continue
            if bias and scenario.get("bias") != bias:
                continue
            try:
                conf = float(scenario.get("confidence", 0.0))
            except (TypeError, ValueError):
                conf = 0.0
            if conf < min_confidence:
                continue

            matched.append({
                "article_id": getattr(row, "article_id", None),
                "created_at": (
                    row.created_at.isoformat()
                    if getattr(row, "created_at", None) else None
                ),
                "symbol": article_symbol or None,
                "interval": payload.get("interval"),
                "research_type": payload.get("research_type"),
                "scenario": scenario,
            })

        window = matched[offset: offset + limit]
        return {
            "count": len(window),
            "total_matched": len(matched),
            "filters": {
                "symbol": symbol,
                "bias": bias,
                "min_confidence": min_confidence,
            },
            "items": window,
        }

    @staticmethod
    def _report_evidence(report: dict[str, Any]) -> dict[str, Any]:
        last = report.get("candle_count", 0) - 1 if report.get("candle_count") else 0
        ind = report.get("indicators", {})
        advanced = report.get("advanced", {})
        candles = report.get("candles", [])
        weekly = [x["close"] for x in candles[-8:]] if candles else []
        seven_candle_return = (weekly[-1] / weekly[0] - 1) * 100 if len(weekly) > 1 else None
        return {
            "symbol": report.get("symbol", ""), "interval": report.get("interval", ""),
            "last_closed_price": report.get("last_price"), "trend": report.get("trend", ""),
            "ema20": ind.get("ema20", [None] * last)[last] if last >= 0 else None, "ema50": ind.get("ema50", [None] * last)[last] if last >= 0 else None,
            "ema200": ind.get("ema200", [None] * last)[last] if last >= 0 else None, "rsi14": ind.get("rsi14", [None] * last)[last] if last >= 0 else None,
            "macd_histogram": ind.get("macd_histogram", [None] * last)[last] if last >= 0 else None,
            "quote_volume_ratio_20": ind.get("volume_ratio_20"),
            "seven_candle_return_pct": seven_candle_return,
            "support": report.get("levels", {}).get("support"),
            "resistance": report.get("levels", {}).get("resistance"),
            "market_structure": advanced.get("market_structure", ""),
            "signal": report.get("signal", {}),
            "latest_candle_time": report.get("latest_candle_time", ""),
            "source": report.get("source", ""),
        }

    @staticmethod
    def _thesis(reports: list[dict[str, Any]]) -> str:
        if not reports:
            return "لا توجد بيانات كافية لاستنتاج أطروحة؛ القراءة المحايدة أرجح."
        if len(reports) > 1:
            directions = [r.get("trend", "") for r in reports]
            return ("الأدلة الاتجاهية متوافقة بين الأصول محل المقارنة" if len(set(directions)) == 1
                    else "توجد فروق اتجاهية بين الأصول؛ لا تدعم العينة موقفًا موحدًا للسوق")
        report = reports[0]
        mtf = report.get("multi_timeframe", {})
        aligned, total = mtf.get("aligned_count", 0), len(mtf.get("higher_timeframes", []))
        if report.get("trend") in {"bullish", "bearish"} and total and aligned:
            return (f"الاتجاه {report['trend']} على {report['interval']} ويحظى بتأكيد من "
                    f"{aligned} من {total} أطر أعلى؛ تبقى القراءة مشروطة ببقاء البنية ومستوياتها.")
        if report.get("trend") in {"bullish", "bearish"}:
            return (f"الإطار {report['interval']} يميل إلى {report['trend']}، لكن تأكيد الأطر الأعلى "
                    "غير متوفر أو غير كافٍ؛ لذلك لا تتشكل أطروحة دخول متعددة الأطر.")
        return "ترتيب المتوسطات والبنية غير متسقين بما يكفي لاتجاه واضح؛ القراءة المحايدة أرجح من فرضية دخول."

    @staticmethod
    def _context(reports: list[dict[str, Any]]) -> str:
        return "؛ ".join(f"{r['symbol']} أغلق عند {r['last_price']:.8g} USDT على "
                         f"{r['interval']} في {r['latest_candle_time']}، والاتجاه الوصفي {r['trend']}"
                         for r in reports)

    @staticmethod
    def _structure(reports: list[dict[str, Any]]) -> str:
        parts = []
        for r in reports:
            mtf = r.get("multi_timeframe", {})
            frames = ", ".join(f"{x['interval']}={x['trend']}" for x in mtf.get("higher_timeframes", [])) or "لا يوجد إطار أعلى في الإعداد"
            st = r.get("advanced", {}).get("market_structure", {})
            parts.append(f"{r.get('symbol', '')}: البنية {st.get('direction', '')}، HH={st.get('higher_high', '')}، "
                         f"HL={st.get('higher_low', '')}، LH={st.get('lower_high', '')}، "
                         f"LL={st.get('lower_low', '')}، "
                         f"BOS={st.get('bos', '') or 'لا'}، CHoCH={st.get('choch', '') or 'لا'}؛ الأطر الأعلى: {frames}.")
        return " ".join(parts)

    @staticmethod
    def _scenarios(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result = []
        for r in reports:
            level = r["levels"]
            result.extend([
                {"symbol": r["symbol"], "scenario": "bullish_confirmation",
                 "condition": f"إغلاق شمعة مكتملة أعلى المقاومة المتاحة {level['resistance']} مع تحسن الحجم والبنية",
                 "invalidated_if": f"عودة الإغلاق أسفل دعم {level['support']}", "forecast": False},
                {"symbol": r["symbol"], "scenario": "bearish_confirmation",
                 "condition": f"إغلاق شمعة مكتملة أسفل الدعم المتاح {level['support']} مع استمرار ضعف البنية",
                 "invalidated_if": f"استعادة المقاومة {level['resistance']}", "forecast": False},
                {"symbol": r["symbol"], "scenario": "range_or_no_confirmation",
                 "condition": "عدم تحقق إغلاق خارج المستويات المرصودة أو استمرار تضارب الأطر",
                 "invalidated_if": "ظهور إغلاق مؤكد مع توافق الأطر العليا", "forecast": False},
            ])
        return result

    @staticmethod
    def _risks(reports: list[dict[str, Any]], news: list[dict[str, Any]]) -> list[str]:
        risks = ["المستويات الفنية وصف تاريخي لشمعات مغلقة وليست ضمانًا لاستمرار الحركة.",
                 "نوافذ الاتجاه تعتمد على عينات محدودة؛ لا تعادل اختبارًا خلفيًا للاستراتيجية.",
                 "توقيت نشر الخبر لا يثبت توقيت وقوعه أو سببيته لحركة السعر."]
        if reports and any(not r.get("multi_timeframe", {}).get("higher_timeframes") for r in reports):
            risks.append("لا تتوفر أطر أعلى لهذا الإطار، لذلك غابت المصادقة.")
        if not news:
            risks.append("لم تظهر أخبار حديثة مرتبطة مباشرة بالرموز المختارة في العناصر المحفوظة.")
        return risks

    @staticmethod
    def _news_ref(item: dict[str, Any]) -> dict[str, Any]:
        return {key: item.get(key) for key in (
            "title", "source", "url", "published_at", "event_time", "event_time_status",
            "event_type", "mentioned_assets", "expected_direction", "classification_confidence",
            "importance", "duplicate_status", "market_reaction")}

    @staticmethod
    def _summary(thesis, evidence, scenarios):
        return f"{thesis} تستند المقارنة إلى {len(evidence)} تقرير سوق مغلق، وتعرض {len(scenarios)} سيناريوهات شرطية دون توقع حتمي."

    @staticmethod
    def _conclusion(reports):
        if len(reports) > 1:
            return "المقارنة بين الأصول وصفية ومحددة بزمن التقارير؛ الفروق لا تثبت تحولًا دائمًا في القيادة."
        return "تُبقي القراءة الحالية على السيناريوهات مشروطة بإغلاق الشموع التالية وتوافق البنية والأطر الأعلى؛ لا توجد توصية تنفيذية."

    @staticmethod
    def _title(kind, symbols):
        return f"تقرير بحثي: {kind.replace('_', ' ')} — {' / '.join(symbols)}"

    async def _previous_studies(self, symbols: list[str]) -> list[dict[str, Any]]:
        async with self.runtime.database.sessions() as session:
            rows = (await session.scalars(select(ResearchArticleRecord).where(
                ResearchArticleRecord.symbol.in_(symbols)).order_by(
                    ResearchArticleRecord.created_at.desc()).limit(10))).all()
        previous = []
        for row in rows:
            item = json.loads(row.payload)
            previous.append({"article_id": row.article_id, "research_type": row.research_type,
                             "symbol": row.symbol, "created_at": item.get("generated_at"),
                             "thesis": item.get("thesis"),
                             "report_ids": [report.get("report_id") for report in item.get("reports", [])]})
        return previous

    @staticmethod
    def _style(research_type: str) -> str:
        if research_type in {"comparison", "bitcoin_ethereum", "full_market"}:
            return "comparative_evidence_first"
        if research_type == "educational":
            return "explanatory_with_live_example"
        if research_type == "weekly_report":
            return "weekly_context_and_scenarios"
        if research_type == "news_analysis":
            return "source_attributed_temporal_analysis"
        return "professional_technical_analysis"

    async def get(self, article_id: str) -> dict[str, Any] | None:
        async with self.runtime.database.sessions() as session:
            row = await session.get(ResearchArticleRecord, article_id)
        return json.loads(row.payload) if row else None

    async def list(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self.runtime.database.sessions() as session:
            rows = (await session.scalars(select(ResearchArticleRecord).order_by(
                ResearchArticleRecord.created_at.desc()).limit(min(100, max(1, limit))))).all()
        return [json.loads(row.payload) for row in rows]
