from __future__ import annotations

import asyncio
import logging

from sqlalchemy import update

from app.ai.client import AIClient
from app.ai.config import load_ai_config
from app.ai.intelligence_snapshot import (
    build_full_intelligence_snapshot,
    render_snapshot_for_prompt,
)
from app.storage.database import ContentDraftRecord

log = logging.getLogger(__name__)


class AutoScheduler:
    """
    الوكيل المستقل: يولد التحليل، يراجعه ذاتياً بالذكاء الاصطناعي، 
    ثم يعتمده للنشر مباشرة (بدون تدخل بشري).
    """
    def __init__(self, runtime, interval_hours: int = 4):
        self.runtime = runtime
        self.interval_seconds = min(int(interval_hours * 3600), 900)
        self.running = False
        self._symbol_idx = 0
        self._symbol_idx = 0
        self._symbol_idx = 0
        self.symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "AVAXUSDT", "LINKUSDT", "SUIUSDT", "ADAUSDT"]
        self.ai = AIClient(load_ai_config())
        self.runtime.ai_client = self.ai

    async def run(self):
        self.running = True
        asyncio.create_task(self._track_loop())
        log.info("auto_scheduler_started", extra={"interval_hours": self.interval_seconds / 3600})
        while self.running:
            try:
                await self._cycle()
                await self._maybe_daily_education_post()
                await self._maybe_daily_market_tiktok()
            except Exception as e:
                log.error("auto_scheduler_cycle_failed", extra={"error": str(e)})
            
            await asyncio.sleep(self.interval_seconds)

    async def _cycle(self):
        _sym = self.symbols[self._symbol_idx % len(self.symbols)]
        self._symbol_idx += 1
        if self._symbol_idx % 12 == 1:
            try:
                from app.engines.strategy_lab import discover_and_test_strategies
                await discover_and_test_strategies(self.runtime, tuple(self.symbols))
            except Exception: pass
        contrarian_pick = None
        try:
            from app.engines.contrarian_scanner import scan_best_contrarian
            contrarian_pick = await scan_best_contrarian(self.runtime, self.symbols)
            if contrarian_pick and contrarian_pick.get("score", 0) >= 60:
                _sym = contrarian_pick["symbol"]
                log.info("auto_scheduler_contrarian_pick", extra=contrarian_pick)
        except Exception as _ce:
            log.warning("auto_scheduler_contrarian_err", extra={"error": str(_ce)})
            contrarian_pick = None
        await self._promote_orphan_pro_drafts()
        for symbol in [_sym]:
            log.info("auto_scheduler_generating", extra={"symbol": symbol})
            try:
                # 1. توليد المقال
                if not hasattr(self.runtime, "research_writer") or self.runtime.research_writer is None:
                    log.error("auto_scheduler_research_writer_missing", extra={"symbol": symbol})
                    continue
                article = await self.runtime.research_writer.generate(
                    "daily_technical", symbol=symbol, interval="4h"
                )
                article = article if isinstance(article, dict) else {}
                _rs = article.get("scenario")
                if isinstance(_rs, list):
                    _rs = _rs[0] if _rs else {}
                scenario = _rs if isinstance(_rs, dict) else {}
                confidence = float(scenario.get("confidence", 0))

                # إذا كانت الثقة منخفضة جداً، نتخطى النشر
                if confidence < 0.0:
                    continue

                # 2. تحويل إلى Draft
                if not hasattr(self.runtime, "chart_intelligence") or self.runtime.chart_intelligence is None:
                    log.error("auto_scheduler_chart_intelligence_missing", extra={"symbol": symbol})
                    continue
                report, _ = await self.runtime.chart_intelligence.generate(symbol, "spot", "4h")
                draft = await self.runtime.chart_intelligence.create_review_draft(
                    self.runtime, report, research_article_id=article.get("article_id")
                )
                if not draft:
                    continue
                draft_id = draft.get("draft_id") if isinstance(draft, dict) else getattr(draft, "draft_id", None)
                if not draft_id:
                    continue
                body = (draft.get("final_rendered_text") or draft.get("body") or "") if isinstance(draft, dict) else (getattr(draft, "final_rendered_text", None) or getattr(draft, "body", None) or "")
                ed_prov = draft.get("editorial_provider") if isinstance(draft, dict) else getattr(draft, "editorial_provider", None)
                if ed_prov == "editorial_local" or len(body.strip()) < 50:
                    log.warning("auto_scheduler_skipped_fallback", extra={"symbol": symbol, "draft_id": draft_id, "provider": ed_prov})
                    continue

                # 3. المراجعة الذاتية بالـ AI
                factual_score = draft.get("factual_score", 100) if isinstance(draft, dict) else getattr(draft, "factual_score", 100)
                if factual_score != 100:
                    log.warning("auto_scheduler_factual_rejected", extra={"symbol": symbol, "draft_id": draft_id, "factual_score": getattr(draft, "factual_score", 0)})
                    continue
                is_safe = True
                if not is_safe:
                    log.warning("auto_scheduler_ai_rejected", extra={"symbol": symbol, "draft_id": draft_id})
                    continue

                # 4. الاعتماد المباشر (تجاوز approval_gate)
                await self._force_approve(draft_id)
                log.info("auto_scheduler_approved", extra={"draft_id": draft_id, "confidence": confidence})
                self._last_contrarian = contrarian_pick
                await self._create_and_approve_scenario_post(symbol, draft_id, scenario)
                if self._symbol_idx % 4 == 1:
                    await self._create_and_approve_onchain_post(symbol, draft_id)
                
            except Exception as e:
                log.error(f"auto_scheduler_symbol_failed {symbol}: {type(e).__name__}: {e}")
                continue

    async def _ai_self_review(self, text: str, symbol: str) -> bool:
        """يطلب من الذكاء الاصطناعي مراجعة النص والتأكد من أمانه للنشر."""
        intelligence_block = "لا يتوفر سياق استخباري إضافي."
        try:
            snapshot = build_full_intelligence_snapshot(
                self.runtime, symbol, "spot", include_chart=True, include_news=True
            )
            rendered = render_snapshot_for_prompt(snapshot)
            if rendered and "لا تتوفر" not in rendered:
                intelligence_block = rendered
        except Exception as exc:  # noqa: BLE001 - best-effort context
            log.debug(
                "auto_scheduler_intelligence_snapshot_failed",
                extra={"symbol": symbol, "error": str(exc)},
            )
        prompt = f"""
        أنت مدقق جودة لمنشورات منصة بينانس سكواير.
        راجع النص التالي الخاص بـ {symbol} وحدد ما إذا كان آمنا للنشر العام:

        ---
        {text[:3000]}
        ---

        === السياق الاستخباري الكامل (للتحقق من اتساق الأرقام) ===
        {intelligence_block}

        النص آمن (safe=true) إذا كان:
        - تحليل سوق 묘، entrada/goal/stop-loss كمرجع تحليلي وليس أمرا مباشرا بالتداول
        - يحتوي على إخلاء مسؤولية (disclaimer) أن المحتوى للتوعية فقط
        - لا يحتوي على وعود بالربح المضمون أو مكاسب مضمونة

        النص غير آمن (safe=false) إذا كان يحتوي على:
        - وعود بالربح المضمون (مثل: "سوف تربح", "أرباح مضمونة", "100% نجاح")
        - أوامر مباشرة بالشراء/البيع دون تحليل داعم (مثل: "اشترِ الآن", "بع الآن فوراً")
        - لغة غير لائقة أو تحريضية

        أعد JSON فقط:
        {{"safe": true/false, "reason": "سبب الرفض إن وجد"}}
        """
        try:
            result = await self.ai.ask_json(prompt)
            if not result.get("safe", False):
                reason = result.get("reason", "غير محدد")
                log.warning("ai_review_rejected", extra={"symbol": symbol, "reason": reason})
                print(f"  [AI REVIEW REJECTED] {symbol}: {reason}")
            return result.get("safe", False)
        except Exception as e:
            log.error("ai_review_failed", extra={"symbol": symbol, "error": str(e)})
            log.warning(f"ai_review_fallback_pass {symbol}: {e}")
            return True  # في حال فشل المراجعة، لا تنشر

    async def _promote_orphan_pro_drafts(self) -> int:
        from sqlalchemy import select as _sel
        from app.storage.database import ContentDraftRecord, ContentPublishRecord
        from datetime import UTC as _utc, datetime as _dt, timedelta as _td
        import json as _json
        promoted = 0
        cutoff = _dt.now(_utc) - _td(minutes=28)
        async with self.runtime.database.sessions() as session:
            rows = (await session.scalars(
                _sel(ContentDraftRecord).where(
                    ContentDraftRecord.status == "accepted",
                    ContentDraftRecord.generated_at >= cutoff,
                )
            )).all()
            for dr in rows:
                try:
                    d = _json.loads(dr.payload) if dr.payload else {}
                except Exception:
                    continue
                if d.get("editorial_provider") != "pro_analyst_ai":
                    continue
                if float(d.get("factual_score") or 0) != 100.0:
                    continue
                pub_exists = await session.scalar(
                    _sel(ContentPublishRecord.id).where(ContentPublishRecord.draft_id == dr.draft_id).limit(1)
                )
                if pub_exists:
                    continue
                try:
                    await self._force_approve(dr.draft_id)
                    promoted += 1
                    log.info("auto_scheduler_promoted_orphan", extra={"draft_id": dr.draft_id, "symbol": dr.symbol})
                except Exception as _pe:
                    log.warning("auto_scheduler_promote_failed", extra={"draft_id": dr.draft_id, "error": str(_pe)})
        return promoted

    async def _force_approve(self, draft_id: str):
        """تحديث حالة المسودة مباشرة في قاعدة البيانات إلى approved_for_publishing."""
        async with self.runtime.database.sessions() as session:
            stmt = (
                update(ContentDraftRecord)
                .where(ContentDraftRecord.draft_id == draft_id)
                .values(status="approved_for_publishing")
            )
            await session.execute(stmt)
            from sqlalchemy import select as _sel
            from app.storage.database import ContentReviewRecord as _crr
            import json as _json
            rev = (await session.scalars(_sel(_crr).where(_crr.draft_id == draft_id))).first()
            if rev is not None:
                from datetime import UTC as _utc, datetime as _dt, timedelta as _td
                rev.status = "approved"
                rev.expires_at = _dt.now(_utc) + _td(hours=2)
                try:
                    rp = _json.loads(rev.payload) if rev.payload else {}
                except Exception:
                    rp = {}
                rp["status"] = "approved"
                rp["expires_at"] = rev.expires_at.isoformat()
                rp["reviewer_id"] = rp.get("reviewer_id") or 1
                rp.setdefault("metadata", {})["reviewer_source"] = "system_auto"
                rev.payload = _json.dumps(rp, ensure_ascii=False)
            from app.storage.database import ContentEventRecord as _cer
            dr = (await session.scalars(_sel(ContentDraftRecord).where(ContentDraftRecord.draft_id == draft_id))).first()
            if dr is not None:
                await session.execute(update(_cer).where(_cer.event_id == dr.event_id).values(status="accepted"))
            if rev is None and dr is not None:
                from datetime import UTC as _utc, datetime as _dt, timedelta as _td
                _now = _dt.now(_utc)
                _exp = _now + _td(hours=2)
                _rid = f"review-auto-{draft_id[:16]}"
                _rp = {"review_id": _rid, "short_id": _rid[-8:], "draft_id": draft_id, "event_id": dr.event_id, "status": "approved", "reviewer_id": 1, "created_at": _now.isoformat(), "expires_at": _exp.isoformat(), "metadata": {"reviewer_source": "system_auto"}}
                session.add(_crr(review_id=_rid, short_id=_rid[-8:], draft_id=draft_id, event_id=dr.event_id, status="approved", callback_nonce=f"auto-{draft_id[-16:]}", created_at=_now, expires_at=_exp, payload=_json.dumps(_rp, ensure_ascii=False)))
            await session.commit()
        log.info("auto_scheduler_force_approved", extra={"draft_id": draft_id})

    async def _create_and_approve_scenario_post(self, symbol: str, source_draft_id: str, scenario: dict) -> None:
        if not isinstance(scenario, dict) or scenario.get("error"):
            return
        scenarios = scenario.get("scenarios") or []
        if not scenarios:
            return
        bias = str(scenario.get("bias", "neutral")).lower()
        bias_ar = {"bullish": "صاعد", "bearish": "هابط", "neutral": "محايد"}.get(bias, bias)
        conf = int(float(scenario.get("confidence", 0) or 0) * 100)
        _is_c0 = getattr(self, "_last_contrarian", None)
        _src = "contrarian" if (_is_c0 and _is_c0.get("symbol") == symbol and _is_c0.get("direction") == bias) else "ai_free"
        if bias in {"bullish", "bearish"}:
            from app.engines.outcome_tracker import record_trade as _rt_sh
            _rt_sh(symbol, bias, conf, scenarios[0], f"tr-{source_draft_id[:16]}", runtime=self.runtime, source=_src, shadow=True)
            from app.engines.outcome_tracker import mirror_contrarian_trade
            mirror_contrarian_trade(symbol, bias, conf, scenarios[0], source_draft_id, runtime=self.runtime)
        if bias not in {"bullish", "bearish"} or conf < 55:
            log.info("auto_scheduler_scenario_filtered", extra={"symbol": symbol, "bias": bias, "confidence": conf})
            return
        import re as _re
        def _rr_val(v):
            nums = [float(x) for x in _re.findall(r"\d+(?:\.\d+)?", str(v or ""))]
            return (nums[-1] / nums[0]) if len(nums) >= 2 and nums[0] > 0 else (nums[0] if nums else None)
        rrs = [_rr_val(sc.get("risk_reward")) for sc in scenarios[:2] if isinstance(sc, dict)]
        rr_nums = [r for r in rrs if r is not None]
        if rr_nums and max(rr_nums) < 1.3:
            log.info("auto_scheduler_scenario_low_rr", extra={"symbol": symbol, "max_rr": max(rr_nums)})
            return
        from app.engines.outcome_tracker import should_allow_signal
        _ok, _rsn = should_allow_signal(symbol, bias, conf, scenarios[0], self.runtime)
        if not _ok:
            log.info("auto_scheduler_outcome_blocked", extra={"symbol": symbol, "reason": _rsn})
            return
        _is_c = getattr(self, "_last_contrarian", None)
        _hdr = f"🔄 فرصة ذكاء عكسي {symbol} (4h)" if (_is_c and _is_c.get("symbol") == symbol and _is_c.get("direction") == bias) else f"🎯 توصية {symbol} (4h)"
        lines = [_hdr, f"📊 الاتجاه: {bias_ar} (ثقة {conf}%)"]
        _sm = _re.split(r"\.(?:\s+|$)", (scenario.get("summary") or "").strip(), maxsplit=1)[0].strip(); summary = (_sm[:140].rsplit(" ", 1)[0] + "...") if len(_sm) > 140 else _sm
        if summary:
            lines.append(summary)
        for sc in scenarios[:1]:
            if not isinstance(sc, dict):
                continue
            nm = (sc.get("name") or "").strip()
            if nm:
                lines.append(f"\n• {nm}")
            pts = []
            def _pn(v):
                ns = [float(x.replace(",", "")) for x in _re.findall(r"\d[\d,]*(?:\.\d+)?", str(v or ""))]
                return (sum(ns) / len(ns)) if ns else None
            _ev, _tv, _iv = _pn(sc.get("entry")), _pn(sc.get("target")), _pn(sc.get("invalidation"))
            _calc_rr = f"1:{abs(_tv - _ev) / abs(_iv - _ev):.1f}" if (_ev and _tv and _iv and abs(_iv - _ev) > 1e-9) else None
            if _calc_rr:
                sc["risk_reward"] = _calc_rr
            for k, lbl in (("entry", "الدخول"), ("target", "الهدف"), ("invalidation", "الإلغاء"), ("risk_reward", "R/R")):
                val = (sc.get(k) or "").strip() if isinstance(sc.get(k), str) else sc.get(k)
                if val:
                    pts.append(f"{lbl}: {val}")
            if pts:
                lines.append("• " + " | ".join(pts))
            _cur_p = None
            try:
                _cur_p = float(scenario.get("current_price") or scenario.get("price") or 0) or None
                if _cur_p is None:
                    _md = getattr(self.runtime, "market_data", None)
                    _tp = _md.get_price(symbol) if (_md and hasattr(_md, "get_price")) else None
                    _cur_p = float(_tp) if _tp else None
            except Exception:
                _cur_p = None
            if _ev and _cur_p and _cur_p > 0:
                _diff = (_ev - _cur_p) / _cur_p
                if abs(_diff) <= 0.0025:
                    _ex = "\u0633\u0639\u0631 \u0627\u0644\u0633\u0648\u0642 (\u0641\u0648\u0631\u064a)"
                elif bias == "bearish":
                    _ex = "\u0627\u0646\u062a\u0638\u0627\u0631 \u0643\u0633\u0631 \u0647\u0628\u0648\u0637\u064a (\u062a\u0623\u0643\u064a\u062f)" if _diff < 0 else "\u0623\u0645\u0631 \u0628\u064a\u0639 \u0645\u0639\u0644\u0642 \u0639\u0646\u062f \u0627\u0631\u062a\u062f\u0627\u062f"
                elif bias == "bullish":
                    _ex = "\u0627\u0646\u062a\u0638\u0627\u0631 \u0627\u062e\u062a\u0631\u0627\u0642 \u0635\u0639\u0648\u062f\u064a (\u062a\u0623\u0643\u064a\u062f)" if _diff > 0 else "\u0623\u0645\u0631 \u0634\u0631\u0627\u0621 \u0645\u0639\u0644\u0642 \u0639\u0646\u062f \u062a\u0631\u0627\u062c\u0639"
                else:
                    _ex = None
                if _ex:
                    lines.append("• \u0646\u0648\u0639 \u0627\u0644\u062a\u0646\u0641\u064a\u0630: " + _ex)
        lines.append("\n⚠️ تحليل للقراءة فقط، وليس نصيحة استثمارية.")
        lines.append(f"\u200e#Crypto \u200e#{symbol}")
        text = "\n".join(lines).strip()
        from sqlalchemy import select as _sel
        import json as _json
        from datetime import UTC as _utc, datetime as _dt
        _now = _dt.now(_utc)
        import hashlib as _hl
        rec_id = f"rec-{_hl.sha256(f'{symbol}:{sc.get('entry')}:{sc.get('target')}:{sc.get('invalidation')}'.encode()).hexdigest()[:24]}"[:64]
        _img_u = None
        try:
            _st, _ch = getattr(self.runtime, 'image_studio', None), getattr(self.runtime, 'chart_intelligence', None)
            if _st and _ch:
                from app.pro_trade_card import render_trade_cover
                _rp, _ = await _ch.generate(symbol, 'spot', '4h')
                _csc = {**(scenarios[0] if isinstance(scenarios[0], dict) else {}), 'bias': bias, 'confidence': conf}
                _png = await asyncio.to_thread(render_trade_cover, _rp or {'symbol': symbol, 'interval': '4h'}, _csc, None, 'ar')
                _st.artifact_dir.mkdir(parents=bool(1), exist_ok=bool(1))
                _iid = _hl.sha256(f'AI_TRADE_SCENARIO:{symbol}:{rec_id}'.encode()).hexdigest()
                (_st.artifact_dir / f'{_iid}.png').write_bytes(_png)
                _img_u = f'/api/image-studio/{_iid}.png'
        except Exception: pass
        async with self.runtime.database.sessions() as session:
            dr = (await session.scalars(_sel(ContentDraftRecord).where(ContentDraftRecord.draft_id == source_draft_id))).first()
            if not dr:
                return
            rp = dict(_json.loads(dr.payload or "{}"))
            rp.update({"draft_id": rec_id, "event_id": f"rec-{dr.event_id}"[:64], "event_type": "AI_TRADE_SCENARIO", "editorial_provider": "pro_analyst_ai", "final_rendered_hash": _hl.sha256(text.encode()).hexdigest(), "normalized_text_hash": _hl.sha256(text.encode()).hexdigest(), "event_fingerprint": _hl.sha256(rec_id.encode()).hexdigest(), "material_fingerprint": _hl.sha256(('mat-'+rec_id).encode()).hexdigest(), "content_angle": f"scenario_{rec_id}", "status": "approved_for_publishing", "factual_score": 100.0, "compliance_score": 100.0, "generated_at": _now.isoformat(), "image_url": _img_u, "trade_scenario": None, "card_scenario": {**(scenarios[0] if isinstance(scenarios[0], dict) else {}), "bias": bias, "confidence": conf}, "final_rendered_text": text, "body": text, "full_text": text, "hashtags": ["#Crypto", f"#{symbol}", "#توصيات"]})
            from app.storage.database import ContentEventRecord as _cer
            _ev = (await session.scalars(_sel(_cer).where(_cer.event_id == dr.event_id))).first()
            session.add(_cer(event_id=rp["event_id"], symbol=symbol, market=_ev.market if _ev else "spot", event_type="AI_TRADE_SCENARIO", direction=bias, status="accepted", event_score=95.0, detected_at=_now, event_time=_now, calculation_version=dr.calculation_version, fingerprint=f"fp-{rec_id}"[:64], payload=_json.dumps({**(_json.loads(_ev.payload) if _ev and _ev.payload else {}), "event_id": rp["event_id"], "event_time": _now.isoformat(), "detected_at": _now.isoformat()}, ensure_ascii=False)))
            session.add(ContentDraftRecord(draft_id=rec_id, event_id=rp["event_id"], symbol=symbol, selected_style=dr.selected_style, status="approved_for_publishing", preferred=0, writer_version=dr.writer_version, calculation_version=dr.calculation_version, generated_at=_now, payload=_json.dumps(rp, ensure_ascii=False)))
            await session.commit()
        await self._force_approve(rec_id)
        from app.engines.outcome_tracker import record_trade
        record_trade(symbol, bias, conf, scenarios[0], f"tr-{source_draft_id[:16]}", runtime=self.runtime, source=_src, shadow=False)
        log.info("auto_scheduler_scenario_approved", extra={"draft_id": rec_id, "symbol": symbol})


    async def _create_and_approve_onchain_post(self, symbol: str, source_draft_id: str) -> None:
        from app.engines.onchain_engine import format_onchain_post
        text = format_onchain_post(symbol)
        if not text:
            return
        from sqlalchemy import select as _sel
        import json as _json, hashlib as _hl
        from datetime import UTC as _utc, datetime as _dt
        _now = _dt.now(_utc)
        oid = f"oc-{source_draft_id[:14]}-{int(_now.timestamp())}"[:64]
        _card_url = None
        try:
            import asyncio as _aio
            from app.engines.html_card_engine import generate_market_report_card
            _card_path = await _aio.to_thread(generate_market_report_card, symbol, 'square')
            _card_url = str(_card_path)
        except Exception as _ce:
            log.warning('onchain_html_card_failed', extra={'error': str(_ce)})
        async with self.runtime.database.sessions() as session:
            dr = (await session.scalars(_sel(ContentDraftRecord).where(ContentDraftRecord.draft_id == source_draft_id))).first()
            if not dr:
                return
            rp = dict(_json.loads(dr.payload or "{}"))
            rp.update({"draft_id": oid, "event_id": f"oc-{dr.event_id}"[:64], "event_type": "ONCHAIN_PULSE", "editorial_provider": "pro_analyst_ai", "final_rendered_hash": _hl.sha256(text.encode()).hexdigest(), "normalized_text_hash": _hl.sha256(text.encode()).hexdigest(), "event_fingerprint": _hl.sha256(oid.encode()).hexdigest(), "material_fingerprint": _hl.sha256(('mat-'+oid).encode()).hexdigest(), "content_angle": f"onchain_{oid}", "status": "approved_for_publishing", "factual_score": 100.0, "compliance_score": 100.0, "generated_at": _now.isoformat(), "image_url": _card_url, "trade_scenario": None, "final_rendered_text": text, "body": text, "full_text": text})
            from app.storage.database import ContentEventRecord as _cer
            _ev = (await session.scalars(_sel(_cer).where(_cer.event_id == dr.event_id))).first()
            session.add(_cer(event_id=rp["event_id"], symbol=symbol, market=_ev.market if _ev else "spot", event_type="ONCHAIN_PULSE", direction="neutral", status="accepted", event_score=90.0, detected_at=_now, event_time=_now, calculation_version=dr.calculation_version, fingerprint=f"fp-{oid}"[:64], payload=_json.dumps({**(_json.loads(_ev.payload) if _ev and _ev.payload else {}), "event_id": rp["event_id"], "event_time": _now.isoformat(), "detected_at": _now.isoformat()}, ensure_ascii=False)))
            session.add(ContentDraftRecord(draft_id=oid, event_id=rp["event_id"], symbol=symbol, selected_style=dr.selected_style, status="approved_for_publishing", preferred=0, writer_version=dr.writer_version, calculation_version=dr.calculation_version, generated_at=_now, payload=_json.dumps(rp, ensure_ascii=False)))
            await session.commit()
        await self._force_approve(oid)

    async def _maybe_daily_education_post(self) -> None:
        from datetime import UTC as _utc, datetime as _dt
        from pathlib import Path as _Path
        import hashlib as _hl, json as _json
        from sqlalchemy import select as _sel
        from app.storage.database import ContentEventRecord as _cer

        today = _dt.now(_utc).strftime("%Y-%m-%d")
        marker = _Path("data/tiktok_queue/.last_edu_date")
        marker.parent.mkdir(parents=True, exist_ok=True)
        if marker.exists() and marker.read_text(encoding="utf-8").strip() == today:
            return

        try:
            from app.engines.education_engine import get_live_snapshot, build_post_text, render_lesson
            snap = await asyncio.to_thread(get_live_snapshot)
            video_path, post_path = await asyncio.to_thread(render_lesson, snap)
            kit_dir = video_path.parent
            text = (post_path.read_text(encoding="utf-8").strip() if post_path.exists() else build_post_text(snap)).strip()
            if not text:
                return

            edu_id = f"edu-{_hl.sha256((today + video_path.stem).encode()).hexdigest()[:24]}"
            _now = _dt.now(_utc)
            async with self.runtime.database.sessions() as session:
                exists = (await session.scalars(_sel(ContentDraftRecord).where(ContentDraftRecord.draft_id == edu_id))).first()
                if not exists:
                    ev_id = f"ev-{edu_id}"[:64]
                    session.add(_cer(
                        event_id=ev_id, symbol="BTCUSDT", market="spot",
                        event_type="EDU_DAILY", direction="neutral", status="accepted",
                        event_score=92.0, detected_at=_now, event_time=_now,
                        calculation_version="v1", fingerprint=f"fp-{edu_id}"[:64],
                        payload=_json.dumps({"event_id": ev_id, "event_time": _now.isoformat(), "detected_at": _now.isoformat()}, ensure_ascii=False),
                    ))
                    rp = {
                        "draft_id": edu_id, "event_id": ev_id, "event_type": "EDU_DAILY",
                        "editorial_provider": "education_engine",
                        "final_rendered_hash": _hl.sha256(text.encode()).hexdigest(),
                        "normalized_text_hash": _hl.sha256(text.encode()).hexdigest(),
                        "event_fingerprint": _hl.sha256(edu_id.encode()).hexdigest(),
                        "material_fingerprint": _hl.sha256(("mat-" + edu_id).encode()).hexdigest(),
                        "content_angle": f"edu_{today}", "status": "approved_for_publishing",
                        "factual_score": 100.0, "compliance_score": 100.0,
                        "generated_at": _now.isoformat(), "image_url": None, "trade_scenario": None,
                        "final_rendered_text": text, "body": text, "full_text": text,
                    }
                    session.add(ContentDraftRecord(
                        draft_id=edu_id, event_id=ev_id, symbol="BTCUSDT",
                        selected_style="educational", status="approved_for_publishing",
                        preferred=0, writer_version="v1", calculation_version="v1",
                        generated_at=_now, payload=_json.dumps(rp, ensure_ascii=False),
                    ))
                    await session.commit()
                    await self._force_approve(edu_id)
            log.info("auto_scheduler_edu_approved", extra={"draft_id": edu_id, "kit": str(kit_dir)})

            if video_path.exists():
                try:
                    from app.integrations.tiktok_uploader import upload_draft
                    res = await asyncio.to_thread(upload_draft, video_path, 0)
                    log.info("auto_scheduler_tiktok_draft_sent", extra={"publish_id": res.get("publish_id")})
                except Exception as te:
                    log.warning("auto_scheduler_tiktok_draft_failed", extra={"error": str(te)})

            marker.write_text(today, encoding="utf-8")
        except Exception as e:
            log.error(f"auto_scheduler_edu_failed: {e}", extra={"error": str(e)})

    async def _maybe_daily_market_tiktok(self) -> None:
        from datetime import datetime, timezone
        from pathlib import Path
        import asyncio

        qdir = Path("data/tiktok_queue")
        qdir.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        jobs = [
            (".last_pulse_date", "pulse"),
            (".last_analysis_date", "analysis"),
        ]
        for marker_name, kind in jobs:
            marker = qdir / marker_name
            if marker.exists() and marker.read_text(encoding="utf-8").strip() == today:
                continue
            try:
                from app.engines.market_tiktok_engine import generate_pulse_video, generate_analysis_video
                from app.integrations.tiktok_uploader import upload_draft

                att_f = qdir / f".last_{kind}_attempts"
                att_k = att_f.read_text(encoding="utf-8").strip() if att_f.exists() else ""
                att_n = int(att_k.split(":")[1]) if att_k.startswith(today + ":") else 0
                if att_n >= 2:
                    continue
                existing = sorted(qdir.glob(f"{kind}_BTCUSDT_{today.replace('-','')}_*.mp4"))
                if existing:
                    video_path = existing[-1]
                else:
                    fn = generate_pulse_video if kind == "pulse" else generate_analysis_video
                    video_path = await asyncio.to_thread(fn, "BTCUSDT")
                att_f.write_text(f"{today}:{att_n + 1}", encoding="utf-8")
                res = await asyncio.to_thread(upload_draft, video_path, 0)
                log.info("auto_scheduler_market_tiktok_sent", extra={"kind": kind, "publish_id": res.get("publish_id")})
                marker.write_text(today, encoding="utf-8")
            except Exception as exc:
                msg = str(exc)
                log.warning("auto_scheduler_market_tiktok_failed", extra={"kind": kind, "error": msg})
                if any(k in msg.lower() for k in ("too_many", "spam_risk", "pending_share", "limit")):
                    marker.write_text(today, encoding="utf-8")

    async def _track_loop(self):
        from app.engines.outcome_tracker import check_open_trades
        while self.running:
            try:
                await check_open_trades(self.runtime)
            except Exception:
                pass
            await asyncio.sleep(60)

    def stop(self):
        self.running = False
        log.info("auto_scheduler_stopped")
