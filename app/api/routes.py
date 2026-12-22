from __future__ import annotations

import asyncio
import io
import logging
import time
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.responses import FileResponse, StreamingResponse

from app.engines.derivatives_state_engine import describe_derivatives
from app.model_config import ModelConfig

router = APIRouter()
logger = logging.getLogger(__name__)


class StreamlitDraftEdit(BaseModel):
    headline: str = Field(min_length=3, max_length=180)
    body: str = Field(min_length=20, max_length=5000)
    hashtags: list[str] = Field(default_factory=list, max_length=10)
    draft_version: str | None = None
    final_rendered_hash: str | None = None


class RuntimeSettingsPatch(BaseModel):
    changes: dict[str, object]


class PublishingModeChange(BaseModel):
    mode: str


class ImageStudioRequest(BaseModel):
    image_type: str
    prompt: str = Field(min_length=3, max_length=600)
    provider: str | None = None
    model_id: str | None = None
    symbol: str | None = None
    market_type: str = "spot"
    interval: str = "1h"


class ResearchRequest(BaseModel):
    research_type: str
    symbol: str = "BTCUSDT"
    compare_symbol: str | None = None
    market_type: str = "spot"
    interval: str | None = None
    news_item_id: str | None = None


class PublishAnalyticsInput(BaseModel):
    views: int | None = Field(default=None, ge=0, le=2_147_483_647)
    likes: int | None = Field(default=None, ge=0, le=2_147_483_647)
    comments: int | None = Field(default=None, ge=0, le=2_147_483_647)
    shares: int | None = Field(default=None, ge=0, le=2_147_483_647)
    collected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def valid_snapshot(self) -> bool:
        return any(
            getattr(self, field) is not None
            for field in ("views", "likes", "comments", "shares")
        )


def _auth_authorized(result: object) -> bool:
    """Read the authorization decision from either a dict or an object.

    The real ``AuthorizationGuard.check`` returns a dict with ``authorized``,
    while tests and adapters may return an object exposing ``authorized`` or
    ``allowed``. Both shapes must map to the same safety decision so an
    unauthorized operator always receives 403 instead of a 500 error.
    """
    if isinstance(result, dict):
        return bool(result.get("authorized"))
    return bool(getattr(result, "authorized", getattr(result, "allowed", False)))


def _operator(runtime, user_id: int, chat_id: int) -> str:
    if user_id == 0 and chat_id == 0:
        return "streamlit:local"
    result = runtime.telegram_review.auth.check(user_id, chat_id, "streamlit")
    if not _auth_authorized(result):
        raise HTTPException(403, "المستخدم غير مصرح له بتنفيذ هذا الإجراء.")
    return f"streamlit:{user_id}"


ERROR_AR = {
    "draft_did_not_pass_review_queue_policy": "المسودة لا تستوفي سياسة المراجعة أو انتهت صلاحيتها.",
    "stale_event": "انتهت صلاحية الحدث قبل إكمال العملية.",
    "stale_draft": "انتهت صلاحية المسودة.",
    "editor_fact_or_compliance_check_failed": "النص المعدل لم يجتز فحص الحقائق أو الامتثال.",
    "editor_version_conflict": "المسودة تغيرت؛ حدّث الصفحة قبل الحفظ.",
    "editorial_similarity_rejected": "النص قريب جدًا من محتوى سابق.",
    "draft_not_approved": "يجب اعتماد المسودة قبل النشر.",
}


def _arabic_error(exc: Exception) -> HTTPException:
    code = str(exc)
    base_code, _, detail = code.partition(":")
    message = ERROR_AR.get(base_code, "تعذر تنفيذ العملية.")
    if base_code == "editor_validation_failed" and detail:
        message = f"لم يُحفظ التعديل لأنه لم يجتز الفحص: {detail}."
    return HTTPException(422, {"message": message, "code": base_code})


@router.get("/api/runtime-settings")
async def runtime_settings(request: Request) -> dict:
    return await request.app.state.runtime.operations.get()


@router.post("/api/runtime-settings/validate")
async def validate_runtime_settings(body: RuntimeSettingsPatch, request: Request) -> dict:
    from app.operations import validate_setting
    try:
        return {"valid": True, "values": {k: validate_setting(k, v) for k, v in body.changes.items()}}
    except ValueError as exc:
        raise _arabic_error(exc) from exc


@router.patch("/api/runtime-settings")
async def patch_runtime_settings(body: RuntimeSettingsPatch, request: Request,
                                 user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    try:
        return await runtime.operations.update(body.changes, actor)
    except ValueError as exc:
        raise _arabic_error(exc) from exc


@router.post("/api/runtime-settings/reset")
async def reset_runtime_settings(request: Request, user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    return await runtime.operations.reset(_operator(runtime, user_id, chat_id))


@router.get("/api/runtime-settings/audit")
async def runtime_settings_audit(request: Request, limit: int = Query(50, ge=1, le=100),
                                 offset: int = Query(0, ge=0)) -> dict:
    items = await request.app.state.runtime.operations.audits(limit, offset)
    return {"count": len(items), "items": items}


@router.post("/api/control/publisher/{action}")
async def control_publisher(action: str, request: Request, user_id: int, chat_id: int) -> dict:
    if action not in {"enable", "disable"}:
        raise HTTPException(422, "إجراء غير مدعوم.")
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    return await runtime.operations.update({"publisher_enabled": action == "enable"}, actor)


@router.post("/api/control/writer/{action}")
async def control_writer(action: str, request: Request, user_id: int, chat_id: int) -> dict:
    if action not in {"enable", "disable"}:
        raise HTTPException(422, "إجراء غير مدعوم.")
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    return await runtime.operations.update({"writer_enabled": action == "enable"}, actor)


@router.post("/api/control/publishing-mode")
async def control_publishing_mode(body: PublishingModeChange, request: Request,
                                  user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    return await runtime.operations.update({"publishing_mode": body.mode}, actor)


async def _enrich_publish_items(items: list[dict], repository) -> list[dict]:
    """Build the publication-log view from its authoritative linked draft."""
    for item in items:
        draft = await repository.get(item["draft_id"])
        if draft is None:
            continue
        item["selected_style"] = draft.get("selected_style")
        item["style"] = draft.get("selected_style")
        for key in ("content_angle", "editorial_version", "selected_evidence_ids", "post_format"):
            value = draft.get(key)
            if value is not None:
                item[key] = value
        item["facts"] = await repository.facts(item["draft_id"])
    return items


@router.get("/api/publish-records")
async def publish_records(request: Request, limit: int = Query(100, ge=1, le=500),
                          offset: int = Query(0, ge=0)) -> dict:
    runtime = request.app.state.runtime
    items = await runtime.square_publisher.list(limit, offset)
    await _enrich_publish_items(items, runtime.content_writer.repository)
    return {"count": len(items), "items": items}


@router.get("/api/scenarios")
async def list_scenarios(
    request: Request,
    symbol: str | None = Query(None, max_length=24),
    bias: str | None = Query(None, pattern="^(bullish|bearish|neutral)$"),
    min_confidence: float = Query(0.0, ge=0.0, le=1.0),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """
    يعيد السيناريوهات المحفوظة في research_articles (قراءة فقط).
    لا يعدّل أي شيء — للعرض والتحليل.
    """
    runtime = request.app.state.runtime
    try:
        return await runtime.research_writer.list_scenarios(
            symbol=symbol,
            bias=bias,
            min_confidence=min_confidence,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception("scenario_listing_failed")
        raise HTTPException(503, "Could not list scenarios from current data.") from exc


@router.get("/api/content-intelligence")
async def content_intelligence_report(request: Request,
                                     weeks: int = Query(8, ge=1, le=52)) -> dict:
    return await request.app.state.runtime.content_intelligence.report(weeks)


@router.put("/api/publish-records/{publish_id}/analytics")
async def record_publish_analytics(
    publish_id: str,
    body: PublishAnalyticsInput,
    request: Request,
    user_id: int,
    chat_id: int,
) -> dict:
    """Store manually observed audience metrics for a published record."""
    runtime = request.app.state.runtime
    _operator(runtime, user_id, chat_id)
    if not body.valid_snapshot():
        raise HTTPException(422, "أدخل قيمة واحدة على الأقل من بيانات التفاعل.")
    if body.collected_at.tzinfo is None or body.collected_at.utcoffset() is None:
        raise HTTPException(422, "وقت جمع البيانات يجب أن يتضمن المنطقة الزمنية.")
    try:
        analytics = await runtime.square_publisher.record_analytics(
            publish_id,
            views=body.views,
            likes=body.likes,
            comments=body.comments,
            shares=body.shares,
            collected_at=body.collected_at.astimezone(UTC),
        )
    except ValueError as exc:
        status = 404 if str(exc) == "publish_not_found" else 409
        raise HTTPException(status, str(exc)) from exc
    return {"publish_id": publish_id, "analytics": analytics}


@router.get("/api/square-publisher/health")
async def square_publisher_health(request: Request) -> dict:
    return await request.app.state.runtime.square_publisher.status()


@router.post("/api/content-drafts/{draft_id}/queue-publish")
async def queue_publish(draft_id: str, request: Request, user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    try:
        publish_id = await runtime.square_publisher.queue(draft_id)
    except ValueError as exc:
        raise _arabic_error(exc) from exc
    await runtime.operations.audit("queue_publish", actor, object_id=draft_id,
                                   after={"publish_id": publish_id})
    return {"publish_id": publish_id, "status": "pending_publish"}


@router.post("/api/content-drafts/{draft_id}/regenerate-fresh")
async def regenerate_fresh(draft_id: str, request: Request, user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    old = await runtime.content_writer.repository.get(draft_id)
    if not old:
        raise HTTPException(404, "المسودة غير موجودة.")
    events = await runtime.content_events.repository.list(
        symbol=old["symbol"], event_type=old["event_type"], status="accepted", limit=30)
    last_error = "stale_event"
    for event in events:
        try:
            draft = await runtime.content_writer.generate(
                event["event_id"], request_source="streamlit_regenerate")
            if draft.status.value != "accepted":
                continue
            review = await runtime.telegram_review.queue_draft(draft.draft_id)
            await runtime.operations.audit("regenerate_fresh", actor,
                object_id=draft.draft_id, before={"draft_id": draft_id},
                after={"draft_id": draft.draft_id, "review_id": review["review_id"]})
            return {"message": "تم إنشاء نسخة حديثة وإرسالها للمراجعة.",
                    "draft_id": draft.draft_id, "review_id": review["review_id"],
                    "status": "awaiting_review"}
        except ValueError as exc:
            last_error = str(exc)
    await runtime.operations.audit("regenerate_fresh", actor, object_id=draft_id,
        success=False, safe_error_code=last_error)
    raise _arabic_error(ValueError(last_error))


@router.post("/api/content-drafts/{draft_id}/approve")
async def approve_draft(draft_id: str, request: Request, user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    try:
        result = await runtime.telegram_review.streamlit_action(
            draft_id, "approve", user_id, chat_id)
        await runtime.operations.audit("approve", actor, object_id=draft_id,
                                       success=bool(result.get("accepted")))
        return result
    except (ValueError, KeyError) as exc:
        await runtime.operations.audit("approve", actor, object_id=draft_id,
                                       success=False, safe_error_code=str(exc))
        raise _arabic_error(exc) from exc


@router.post("/api/content-drafts/{draft_id}/reject")
async def reject_draft(draft_id: str, request: Request, user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    result = await runtime.telegram_review.streamlit_action(
        draft_id, "reject", user_id, chat_id)
    await runtime.operations.audit("reject", actor, object_id=draft_id)
    return result


@router.post("/api/content-drafts/{draft_id}/publish")
async def publish_draft(draft_id: str, request: Request, user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    try:
        publish_id = await runtime.square_publisher.queue(draft_id)
        result = await runtime.square_publisher.publish(publish_id)
        await runtime.operations.audit("publish", actor, object_id=draft_id,
            success=result.get("status") == "published",
            safe_error_code=result.get("safe_error"), after={"publish_id": publish_id})
        return {"publish_id": publish_id, **result}
    except ValueError as exc:
        raise _arabic_error(exc) from exc


@router.post("/api/content-drafts/{draft_id}/cancel")
async def cancel_draft_publish(draft_id: str, request: Request,
                               user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    rows = [row for row in await runtime.square_publisher.list(500)
            if row["draft_id"] == draft_id]
    if not rows:
        raise HTTPException(404, "لا توجد عملية نشر لهذه المسودة.")
    result = await runtime.square_publisher.cancel(rows[0]["publish_id"])
    await runtime.operations.audit("cancel_publish", actor, object_id=draft_id)
    return result


@router.post("/api/publish-records/{publish_id}/execute")
async def execute_publish(publish_id: str, request: Request, user_id: int, chat_id: int) -> dict:
    runtime = request.app.state.runtime
    actor = _operator(runtime, user_id, chat_id)
    try:
        result = await runtime.square_publisher.publish(publish_id)
    except ValueError as exc:
        raise _arabic_error(exc) from exc
    await runtime.operations.audit("execute_publish", actor, object_id=publish_id,
                                   success=result.get("status") == "published",
                                   safe_error_code=result.get("safe_error"))
    return result


@router.get("/api/content-reviews/stats")
async def content_review_stats(request: Request) -> dict:
    return await request.app.state.runtime.telegram_review.repository.stats()


@router.get("/api/content-reviews/health")
async def content_review_health(request: Request) -> dict:
    return request.app.state.runtime.telegram_review.health()


@router.get("/api/content-reviews/streamlit-identity")
async def streamlit_review_identity(request: Request) -> dict:
    return request.app.state.runtime.telegram_review.streamlit_identity()


@router.get("/api/content-reviews")
async def content_reviews(request: Request, status: str | None = None,
                          limit: int = Query(100, ge=1, le=500),
                          offset: int = Query(0, ge=0)) -> dict:
    items = await request.app.state.runtime.telegram_review.repository.list(status, limit, offset)
    return {"count": len(items), "items": items}


@router.get("/api/content-reviews/{review_id}")
async def content_review(review_id: str, request: Request) -> dict:
    item = await request.app.state.runtime.telegram_review.repository.get(review_id=review_id)
    if item is None: raise HTTPException(404, "Content review not found")
    return item.model_dump(mode="json")


@router.post("/api/content-drafts/{draft_id}/streamlit-review/{action}")
async def streamlit_review_action(draft_id: str, action: str, request: Request,
                                  user_id: int, chat_id: int) -> dict:
    if action not in {"approve", "reject", "rewrite", "preferred", "evidence", "facts"}:
        raise HTTPException(422, "Unsupported review action")
    try:
        return await request.app.state.runtime.telegram_review.streamlit_action(
            draft_id, action, user_id, chat_id)
    except PermissionError as exc:
        raise HTTPException(403, "المراجع غير مصرح له بتنفيذ هذا الإجراء.") from exc
    except (ValueError, KeyError) as exc:
        raise _arabic_error(exc) from exc


@router.post("/api/content-drafts/{draft_id}/streamlit-editor")
async def streamlit_review_edit(
    draft_id: str,
    edit: StreamlitDraftEdit,
    request: Request,
    user_id: int,
    chat_id: int,
) -> dict:
    try:
        return await request.app.state.runtime.telegram_review.save_streamlit_edit(
            draft_id, user_id, chat_id, edit.headline, edit.body, edit.hashtags,
            edit.draft_version, edit.final_rendered_hash,
        )
    except PermissionError as exc:
        raise HTTPException(403, "المراجع غير مصرح له بحفظ التعديل.") from exc
    except (ValueError, KeyError) as exc:
        raise _arabic_error(exc) from exc


@router.post("/api/content-drafts/{draft_id}/queue-for-review")
async def queue_content_review(draft_id: str, request: Request,
                               user_id: int, chat_id: int) -> dict:
    service = request.app.state.runtime.telegram_review
    _operator(request.app.state.runtime, user_id, chat_id)
    try:
        return await service.queue_draft(draft_id)
    except ValueError as exc:
        raise _arabic_error(exc) from exc


@router.get("/api/content-drafts")
async def content_drafts(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: str | None = None,
    symbol: str | None = None,
    event_type: str | None = None,
) -> dict:
    items = await request.app.state.runtime.content_writer.repository.list(
        limit, offset, status, symbol, event_type)
    return {"count": len(items), "items": items}


@router.get("/api/content-drafts/{draft_id}/facts")
async def content_draft_facts(draft_id: str, request: Request) -> dict:
    items = await request.app.state.runtime.content_writer.repository.facts(draft_id)
    return {"count": len(items), "items": items}


@router.get("/api/content-drafts/{draft_id}/quality")
async def content_draft_quality(draft_id: str, request: Request) -> dict:
    item = await request.app.state.runtime.content_writer.repository.quality(draft_id)
    if item is None: raise HTTPException(404, "Draft quality not found")
    return item


@router.get("/api/content-drafts/{draft_id}")
async def content_draft(draft_id: str, request: Request) -> dict:
    item = await request.app.state.runtime.content_writer.repository.get(draft_id)
    if item is None: raise HTTPException(404, "Content draft not found")
    item["facts"] = await request.app.state.runtime.content_writer.repository.facts(draft_id)
    item["quality_breakdown"] = await request.app.state.runtime.content_writer.repository.quality(draft_id)
    return item


@router.get("/api/content-writer/health")
async def content_writer_health(request: Request) -> dict:
    return request.app.state.runtime.content_writer.health()


@router.post("/api/content-events/{event_id}/generate-draft")
async def generate_content_draft(event_id: str, request: Request, style: str | None = None,
                                 length: str | None = None) -> dict:
    try: return (await request.app.state.runtime.content_writer.generate(event_id, style, length, "api")).model_dump(mode="json")
    except (ValueError, KeyError) as exc: raise HTTPException(422, str(exc)) from exc


@router.get("/api/content-events/stats")
async def content_event_stats(request: Request) -> dict:
    return {**await request.app.state.runtime.content_events.repository.stats(),
            **request.app.state.runtime.content_events.metrics}


@router.get("/api/content-events/health")
async def content_event_health(request: Request) -> dict:
    return request.app.state.runtime.content_events.health()


@router.get("/api/content-events")
async def content_events(request: Request, symbol: str | None = None, event_type: str | None = None,
                         status: str | None = None, minimum_score: float | None = Query(None, ge=0, le=100),
                         direction: str | None = None, from_time: datetime | None = None,
                         to_time: datetime | None = None, limit: int = Query(100, ge=1, le=500),
                         offset: int = Query(0, ge=0)) -> dict:
    items = await request.app.state.runtime.content_events.repository.list(symbol=symbol.upper() if symbol else None,
        event_type=event_type, status=status, minimum_score=minimum_score, direction=direction,
        from_time=from_time, to_time=to_time, limit=limit, offset=offset)
    return {"count": len(items), "items": items}


@router.get("/api/content-events/{event_id}/evidence")
async def content_event_evidence(event_id: str, request: Request) -> dict:
    items = await request.app.state.runtime.content_events.repository.evidence(event_id)
    return {"count": len(items), "items": items}


@router.get("/api/content-events/{event_id}")
async def content_event(event_id: str, request: Request) -> dict:
    item = await request.app.state.runtime.content_events.repository.get(event_id)
    if item is None: raise HTTPException(404, "Content event not found")
    item["evidence"] = await request.app.state.runtime.content_events.repository.evidence(event_id)
    return item


def _intelligence_symbol(runtime, symbol: str) -> str:
    normalized = symbol.upper()
    if not normalized.isascii() or not normalized.isalnum() or len(normalized) > 20:
        raise HTTPException(422, "Invalid Binance symbol")
    if not any(item == normalized for _, item in runtime.latest):
        raise HTTPException(404, "No live market data for this symbol")
    return normalized


def _without_raw(report: dict) -> dict:
    cleaned = dict(report)
    for bucket in (
        "supporting_evidence",
        "contradicting_evidence",
        "neutral_evidence",
        "missing_evidence",
    ):
        cleaned[bucket] = [
            {key: value for key, value in item.items() if key not in {"raw_value", "baseline_value"}}
            for item in cleaned.get(bucket, [])
        ]
    return cleaned


def _current_intelligence_report(runtime, symbol: str, market_type: str):
    """Generate from live state; retry once when report invariants reject the result."""
    report = runtime.evidence_fusion.generate(symbol, market_type)
    if report.invariant_violations:
        report = runtime.evidence_fusion.generate(
            symbol,
            market_type,
            force_rebuild=True,
        )
    return report


async def _persist_intelligence_report(runtime, payload: dict) -> None:
    try:
        await runtime.database.save_intelligence_report(payload)
    except Exception:
        logger.exception(
            "intelligence_report_background_persist_failed",
            extra={
                "symbol": payload.get("symbol"),
                "scope": payload.get("requested_market"),
                "calculation_version": payload.get("calculation_version"),
            },
        )


@router.get("/health")
async def health(request: Request) -> dict:
    started = time.perf_counter()
    result = request.app.state.runtime.health()
    result["health_endpoint_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return result


@router.get("/api/news")
async def news_snapshot(request: Request, limit: int = Query(50, ge=1, le=100),
                        offset: int = Query(0, ge=0)) -> dict:
    service = request.app.state.runtime.news_intelligence
    history = getattr(service, "history", None)
    return await history(limit, offset) if history else service.snapshot()


@router.post("/api/news/refresh")
async def refresh_news(request: Request) -> dict:
    try:
        return await request.app.state.runtime.news_intelligence.refresh()
    except Exception as exc:
        logger.warning("news_feed_refresh_failed", extra={"error_type": type(exc).__name__})
        raise HTTPException(502, "The configured news feed is temporarily unavailable.") from exc


@router.post("/api/news/{item_id}/reaction")
async def measure_news_reaction(item_id: str, request: Request,
                                market_type: str = Query("spot", pattern="^(spot|futures)$")) -> dict:
    try:
        reaction = await request.app.state.runtime.news_intelligence.reaction(item_id, market_type)
        return {"item_id": item_id, "market_type": market_type, **reaction}
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "news_item_not_found" else 422, str(exc)) from exc


@router.post("/api/news/{item_id}/draft")
async def news_review_draft(item_id: str, request: Request) -> dict:
    try:
        return await request.app.state.runtime.news_intelligence.create_review_draft_for_news(item_id)
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "news_item_not_found" else 422, str(exc)) from exc


@router.get("/api/charts/{symbol}")
async def chart_intelligence(
    symbol: str,
    request: Request,
    market_type: str = Query("spot", pattern="^(spot|futures)$"),
    interval: str = Query("1h", pattern="^(15m|1h|4h|1d|1w)$"),
) -> dict:
    try:
        report, _ = await request.app.state.runtime.chart_intelligence.generate(
            symbol, market_type, interval
        )
        return {key: value for key, value in report.items() if key != "candles"}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.warning("chart_data_unavailable", extra={"symbol": symbol.upper(), "error_type": type(exc).__name__})
        raise HTTPException(503, "Binance candle data is temporarily unavailable.") from exc


@router.get("/api/charts/{symbol}/image.png")
async def chart_image(
    symbol: str,
    request: Request,
    market_type: str = Query("spot", pattern="^(spot|futures)$"),
    interval: str = Query("1h", pattern="^(15m|1h|4h|1d|1w)$"),
) -> StreamingResponse:
    try:
        _, image = await request.app.state.runtime.chart_intelligence.generate(
            symbol, market_type, interval
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.warning("chart_image_unavailable", extra={"symbol": symbol.upper(), "error_type": type(exc).__name__})
        raise HTTPException(503, "Binance candle data is temporarily unavailable.") from exc
    filename = f"{symbol.upper()}_{market_type}_{interval}_analysis.png"
    return StreamingResponse(
        io.BytesIO(image), media_type="image/png",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/charts/artifacts/{report_id}.png")
async def chart_artifact(report_id: str, request: Request) -> FileResponse:
    path = request.app.state.runtime.chart_intelligence.artifact_path(report_id)
    if path is None:
        raise HTTPException(404, "Chart image not found.")
    return FileResponse(path, media_type="image/png", filename=f"chart_{report_id}.png")


@router.post("/api/image-studio/chart-covers/{symbol}")
async def create_chart_cover(
    symbol: str,
    request: Request,
    market_type: str = Query("spot", pattern="^(spot|futures)$"),
    interval: str = Query("1h", pattern="^(15m|1h|4h|1d|1w)$"),
) -> dict:
    runtime = request.app.state.runtime
    try:
        report, chart_png = await runtime.chart_intelligence.generate(symbol, market_type, interval)
        asset = await asyncio.to_thread(runtime.image_studio.create_chart_cover, report, chart_png)
        return {**asset, "chart_image_url": report["image_url"]}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception("image_studio_chart_cover_failed", extra={"symbol": symbol.upper()})
        raise HTTPException(503, "Chart cover could not be rendered from the market report.") from exc


@router.get("/api/image-studio/chart-covers/{image_id}.png")
async def chart_cover_artifact(image_id: str, request: Request) -> FileResponse:
    path = request.app.state.runtime.image_studio.artifact_path(image_id)
    if path is None:
        raise HTTPException(404, "Chart cover image not found.")
    return FileResponse(path, media_type="image/png", filename=f"chart_cover_{image_id}.png")


@router.get("/api/image-studio/providers")
async def image_provider_capabilities(request: Request) -> dict:
    return request.app.state.runtime.image_studio.capabilities()


@router.post("/api/image-studio/generate")
async def generate_ai_image(body: ImageStudioRequest, request: Request) -> dict:
    runtime = request.app.state.runtime
    report = chart_png = None
    if body.symbol:
        try:
            report, chart_png = await runtime.chart_intelligence.generate(
                body.symbol, body.market_type, body.interval
            )
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(422, str(exc)) from exc
    try:
        return await asyncio.to_thread(runtime.image_studio.create_ai_visual,
            body.image_type, body.prompt, provider_name=body.provider,
            model_id=body.model_id,
            report=report, chart_png=chart_png)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (RuntimeError, OSError) as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/api/image-studio/{image_id}.png")
async def ai_image_artifact(image_id: str, request: Request) -> FileResponse:
    path = request.app.state.runtime.image_studio.artifact_path(image_id)
    if not path:
        raise HTTPException(404, "image_not_found")
    return FileResponse(path, media_type="image/png", filename=f"image_{image_id}.png")


class ModelRegisterRequest(BaseModel):
    model_id: str
    model_type: str = "stable-diffusion"
    local_path: str | None = None
    device: str = "cpu"
    torch_dtype: str = "float32"
    max_vram_gb: float = 0.0
    min_ram_gb: float = 4.0
    num_inference_steps: int = 20
    width: int = 512
    height: int = 512
    enabled: bool = True


@router.get("/api/image-studio/models")
async def list_models(request: Request) -> dict:
    runtime = request.app.state.runtime
    manager = getattr(runtime, "image_model_manager", None)
    if manager is None:
        return {"models": {}, "statuses": {}, "note": "model_manager_not_initialized"}
    return {
        "models": {mid: {"model_id": c.model_id, "model_type": c.model_type,
                         "device": c.device, "torch_dtype": c.torch_dtype,
                         "min_ram_gb": c.min_ram_gb, "max_vram_gb": c.max_vram_gb,
                         "enabled": c.enabled, "local_path": c.local_path}
                   for mid, c in manager.list_configs().items()},
        "statuses": {mid: {"state": s.state, "reason": s.reason, "load_error": s.load_error,
                           "loaded_at": s.loaded_at,
                           "generation_count": s.generation_count,
                           "last_generation_seconds": s.last_generation_seconds,
                           "last_generation_at": s.last_generation_at}
                     for mid, s in manager.list_statuses().items()},
    }


@router.post("/api/image-studio/models/{model_id}/register")
async def register_model(model_id: str, body: ModelRegisterRequest, request: Request) -> dict:
    runtime = request.app.state.runtime
    manager = getattr(runtime, "image_model_manager", None)
    if manager is None:
        raise HTTPException(503, "model_manager_not_initialized")
    config = ModelConfig(model_id=model_id, model_type=body.model_type,
                         local_path=body.local_path, device=body.device,
                         torch_dtype=body.torch_dtype, max_vram_gb=body.max_vram_gb,
                         min_ram_gb=body.min_ram_gb, num_inference_steps=body.num_inference_steps,
                         width=body.width, height=body.height, enabled=body.enabled)
    manager.register_model(config)
    return {"registered": model_id}


@router.post("/api/image-studio/models/{model_id}/check")
async def check_model_availability(model_id: str, request: Request) -> dict:
    runtime = request.app.state.runtime
    manager = getattr(runtime, "image_model_manager", None)
    if manager is None:
        raise HTTPException(503, "model_manager_not_initialized")
    status = manager.check_availability(model_id)
    return {"model_id": model_id, "state": status.state, "reason": status.reason,
            "load_error": status.load_error}


@router.post("/api/image-studio/models/{model_id}/load")
async def load_model(model_id: str, request: Request) -> dict:
    runtime = request.app.state.runtime
    manager = getattr(runtime, "image_model_manager", None)
    if manager is None:
        raise HTTPException(503, "model_manager_not_initialized")
    status = manager.load_model(model_id)
    return {"model_id": model_id, "state": status.state, "reason": status.reason,
            "load_error": status.load_error, "loaded_at": status.loaded_at,
            "load_seconds": status.last_generation_seconds}


@router.post("/api/image-studio/models/{model_id}/unload")
async def unload_model(model_id: str, request: Request) -> dict:
    runtime = request.app.state.runtime
    manager = getattr(runtime, "image_model_manager", None)
    if manager is None:
        raise HTTPException(503, "model_manager_not_initialized")
    manager.unload_model(model_id)
    return {"model_id": model_id, "unloaded": True}


@router.get("/api/research/articles")
async def research_articles(request: Request, limit: int = Query(50, ge=1, le=100)) -> dict:
    items = await request.app.state.runtime.research_writer.list(limit)
    return {"count": len(items), "items": items, "writer_type": "deterministic_evidence_synthesis"}


@router.post("/api/research/articles")
async def generate_research_article(body: ResearchRequest, request: Request) -> dict:
    try:
        return await request.app.state.runtime.research_writer.generate(
            body.research_type, symbol=body.symbol, compare_symbol=body.compare_symbol,
            market_type=body.market_type, interval=body.interval, news_item_id=body.news_item_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception("research_article_generation_failed")
        raise HTTPException(503, "Research article could not be generated from current sources.") from exc


@router.get("/api/research/articles/{article_id}")
async def get_research_article(article_id: str, request: Request) -> dict:
    item = await request.app.state.runtime.research_writer.get(article_id)
    if item is None:
        raise HTTPException(404, "research_article_not_found")
    return item


@router.post("/api/research/articles/{article_id}/draft")
async def research_article_draft(article_id: str, request: Request) -> dict:
    runtime = request.app.state.runtime
    article = await runtime.research_writer.get(article_id)
    if article is None:
        raise HTTPException(404, "research_article_not_found")
    report_info = article["reports"][0]
    try:
        report, _ = await runtime.chart_intelligence.generate(
            report_info["symbol"], report_info["market_type"], report_info["interval"])
        draft = await runtime.chart_intelligence.create_review_draft(
            runtime, report, research_article_id=article_id)
        draft_id = draft.get("draft_id") if isinstance(draft, dict) else draft.draft_id
        return {"article_id": article_id, "draft_id": draft_id,
                "review_required": True, "published": False}
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/charts/{symbol}/draft")
async def chart_content_draft(
    symbol: str,
    request: Request,
    market_type: str = Query("spot", pattern="^(spot|futures)$"),
    interval: str = Query("1h", pattern="^(15m|1h|4h|1d|1w)$"),
) -> dict:
    runtime = request.app.state.runtime
    try:
        report, chart_png = await runtime.chart_intelligence.generate(symbol, market_type, interval)
        image_studio = getattr(runtime, "image_studio", None)
        if image_studio:
            report["image_studio"] = await asyncio.to_thread(
                image_studio.create_chart_cover, report, chart_png
            )
        draft = await runtime.chart_intelligence.create_review_draft(runtime, report)
        if isinstance(draft, dict):
            draft_id = draft.get("draft_id")
            status = draft.get("status", "unknown")
            quality_score = draft.get("quality_score")
        else:
            draft_id = draft.draft_id
            status = draft.status.value
            quality_score = draft.quality_score
        return {
            "event_id": (draft.get("event_id") if isinstance(draft, dict) else draft.event_id)
            or f"chart-{report['report_id']}",
            "draft_id": draft_id,
            "status": getattr(status, "value", status), "quality_score": quality_score,
            "chart_report_id": report["report_id"], "chart_image_url": report["image_url"],
            "cover_image_url": (report.get("image_studio") or {}).get("image_url"),
            "review_required": True, "published": False,
        }
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception("chart_draft_creation_failed", extra={"symbol": symbol.upper()})
        raise HTTPException(500, "Chart-based draft could not enter the review workflow.") from exc


@router.get("/ready")
async def ready(request: Request) -> dict:
    runtime = request.app.state.runtime
    ready_now = runtime.running and bool(runtime.latest)
    return {"ready": ready_now, "reason": None if ready_now else "waiting_for_market_data"}


@router.get("/symbols")
async def symbols(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {"mode": runtime.settings.market_mode, "symbols": runtime.settings.watchlist}


@router.get("/market/overview")
async def overview(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    market_type: str | None = Query(None, pattern="^(spot|futures)$"),
    tier: str | None = Query(None, pattern="^(light|deep|advanced)$"),
    sort_by: str = Query("monitoring_score"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    search: str = Query("", max_length=20),
) -> dict:
    runtime = request.app.state.runtime
    rows = [
        {"market_type": market, "symbol": symbol, **state}
        for (market, symbol), state in runtime.latest.items()
    ]
    if market_type:
        rows = [row for row in rows if row["market_type"] == market_type]
    if tier:
        rows = [row for row in rows if row.get("monitoring_tier") == tier]
    if search:
        rows = [row for row in rows if search.upper() in row["symbol"]]
    allowed = {
        "symbol",
        "price",
        "quote_volume",
        "price_change_pct",
        "spread_bps",
        "monitoring_score",
        "rank",
        "delta",
        "trade_rate",
        "open_interest",
    }
    if sort_by not in allowed:
        raise HTTPException(422, f"sort_by must be one of: {', '.join(sorted(allowed))}")
    rows.sort(
        key=lambda row: (row.get(sort_by) is not None, row.get(sort_by) or 0),
        reverse=sort_order == "desc",
    )
    return {
        "count": len(rows),
        "limit": limit,
        "offset": offset,
        "items": rows[offset : offset + limit],
    }


@router.get("/market/{symbol}")
async def market(symbol: str, request: Request) -> dict:
    symbol = symbol.upper()
    if not symbol.isascii() or not symbol.isalnum() or len(symbol) > 20:
        raise HTTPException(422, "Invalid Binance symbol")
    runtime = request.app.state.runtime
    result = {market: state for (market, item), state in runtime.latest.items() if item == symbol}
    if not result:
        raise HTTPException(404, "No received data for this symbol")
    return {"symbol": symbol, "markets": result}


@router.get("/market/{market_type}/{symbol}")
async def market_by_type(market_type: str, symbol: str, request: Request) -> dict:
    if market_type not in ("spot", "futures"):
        raise HTTPException(422, "market_type must be spot or futures")
    symbol = symbol.upper()
    state = request.app.state.runtime.latest.get((market_type, symbol))
    if state is None:
        raise HTTPException(404, "No data for this market symbol")
    return {"market_type": market_type, "symbol": symbol, **state}


@router.get("/universe")
async def universe(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    market_type: str | None = Query(None, pattern="^(spot|futures)$"),
    search: str = Query("", max_length=20),
) -> dict:
    items = [item.as_dict() for item in request.app.state.runtime.universe.active(market_type)]
    if search:
        items = [item for item in items if search.upper() in item["symbol"]]
    return {
        "count": len(items),
        "limit": limit,
        "offset": offset,
        "items": items[offset : offset + limit],
    }


@router.get("/universe/stats")
async def universe_stats(request: Request) -> dict:
    runtime = request.app.state.runtime
    stats = runtime.universe.stats()
    stats.update(
        {
            "light": len(runtime.latest),
            "deep_spot": len(runtime.deep_symbols["spot"]),
            "deep_futures": len(runtime.deep_symbols["futures"]),
            "advanced_spot": len(runtime.advanced_symbols["spot"]),
            "advanced_futures": len(runtime.advanced_symbols["futures"]),
        }
    )
    return stats


@router.get("/rankings")
async def rankings(
    request: Request,
    market_type: str | None = Query(None, pattern="^(spot|futures)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    markets = [market_type] if market_type else ["spot", "futures"]
    items = [row for market in markets for row in request.app.state.runtime.rankings[market]]
    items.sort(key=lambda row: row["monitoring_score"], reverse=True)
    return {"count": len(items), "items": items[offset : offset + limit]}


@router.get("/rankings/top-movers")
async def top_movers(request: Request, limit: int = Query(20, ge=1, le=100)) -> dict:
    items = [row for rows in request.app.state.runtime.rankings.values() for row in rows]
    items.sort(key=lambda row: abs(row.get("price_change_pct", 0)), reverse=True)
    return {"items": items[:limit]}


@router.get("/rankings/volume-anomalies")
async def volume_anomalies(request: Request, limit: int = Query(20, ge=1, le=100)) -> dict:
    items = [
        {"market_type": market, "symbol": symbol, **state}
        for (market, symbol), state in request.app.state.runtime.latest.items()
        if state.get("volume_zscore") is not None
    ]
    items.sort(key=lambda row: abs(row.get("volume_zscore", 0)), reverse=True)
    return {"items": items[:limit]}


@router.get("/monitoring/tiers")
async def monitoring_tiers(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {
        market: {
            "deep": sorted(runtime.deep_symbols[market]),
            "advanced": sorted(runtime.advanced_symbols[market]),
            "pinned": sorted(runtime.selector.pinned & runtime.deep_symbols[market]),
        }
        for market in ("spot", "futures")
    }


@router.get("/signals")
async def signals(request: Request) -> dict:
    runtime = request.app.state.runtime
    items = [state["intelligence"] for state in runtime.latest.values() if "intelligence" in state]
    return {"count": len(items), "items": items}


@router.get("/alerts")
async def alerts(request: Request, limit: int = Query(100, ge=1, le=1000)) -> dict:
    runtime = request.app.state.runtime
    histories = await asyncio.gather(
        runtime.database.alert_history(limit),
        runtime.telemetry_database.alert_history(limit),
    )
    combined = sorted(
        (item for history in histories for item in history),
        key=lambda item: item[0],
        reverse=True,
    )
    items = [payload for _, payload in combined[:limit]]
    return {"count": len(items), "items": items}


@router.get("/metrics")
async def metrics(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {
        **runtime.health(),
        "tracked_market_symbols": len(runtime.latest),
        "stale_series": sum(
            not runtime.is_fresh(state.get("last_update")) for state in runtime.latest.values()
        ),
    }


@router.get("/diagnostics/streams")
async def stream_diagnostics(request: Request) -> dict:
    """Public market stream metadata and counters; no payloads or secrets."""
    return request.app.state.runtime.ws.diagnostics()


@router.get("/diagnostics/queues")
async def queue_diagnostics(request: Request) -> dict:
    diagnostics = request.app.state.runtime.ws.diagnostics()
    return {
        **diagnostics["queue"],
        "stream_totals": diagnostics["stream_totals"],
        "processed_messages": diagnostics["streams"],
        "light_updates": request.app.state.runtime.light_updates,
        "storage": {
            "size": request.app.state.runtime.storage_queue.qsize(),
            "capacity": request.app.state.runtime.storage_queue.maxsize,
            "high_watermark": request.app.state.runtime.storage_max_queue_size,
            "backpressure_count": request.app.state.runtime.storage_backpressure_count,
        },
    }


@router.get("/orderbook/{market_type}/{symbol}")
async def orderbook(
    market_type: str,
    symbol: str,
    request: Request,
    levels: int = Query(20, ge=1, le=200),
) -> dict:
    runtime = request.app.state.runtime
    book = runtime.orderbooks.get(market_type, symbol)
    if book is None:
        raise HTTPException(404, "Order book is not requested by the advanced tier")
    return {
        **book.state(),
        "bids": book.levels("bids", levels),
        "asks": book.levels("asks", levels),
    }


@router.get("/orderbook/{market_type}/{symbol}/metrics")
async def orderbook_metrics(market_type: str, symbol: str, request: Request) -> dict:
    book = request.app.state.runtime.orderbooks.get(market_type, symbol)
    if book is None:
        raise HTTPException(404, "Order book is not requested by the advanced tier")
    metrics = book.metrics()
    if metrics is None:
        return {**book.state(), "metrics": None, "reason": "book_not_synchronized"}
    return {**book.state(), "metrics": metrics.as_dict()}


@router.get("/liquidity/rankings/walls")
async def liquidity_wall_rankings(
    request: Request,
    side: str | None = Query(None, pattern="^(bid|ask)$"),
    status: str | None = Query(None, max_length=32),
    min_confidence: float = Query(0, ge=0, le=100),
    active_only: bool = True,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    engine = request.app.state.runtime.liquidity
    rows = [
        wall.as_dict()
        for wall in engine.walls.values()
        if (
            not active_only
            or wall.status in {"appeared", "strengthened", "weakened", "moved", "partially_filled"}
        )
        and (side is None or wall.side == side)
        and (status is None or wall.status == status)
        and wall.confidence >= min_confidence
    ]
    rows.sort(key=lambda row: (row["confidence"], row["notional_usdt"]), reverse=True)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/liquidity/rankings/withdrawals")
async def liquidity_withdrawal_rankings(
    request: Request,
    min_confidence: float = Query(0, ge=0, le=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = [
        wall.as_dict()
        for wall in request.app.state.runtime.liquidity.walls.values()
        if wall.status == "withdrawn" and wall.confidence >= min_confidence
    ]
    rows.sort(key=lambda row: row["last_seen"], reverse=True)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/liquidity/rankings/vacuums")
async def liquidity_vacuum_rankings(
    request: Request,
    min_confidence: float = Query(0, ge=0, le=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = [
        row
        for items in request.app.state.runtime.liquidity.vacuums.values()
        for row in items
        if row["confidence"] >= min_confidence
    ]
    rows.sort(key=lambda row: row["vacuum_score"], reverse=True)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/diagnostics/liquidity")
async def liquidity_diagnostics(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {
        **runtime.liquidity.diagnostics(),
        "liquidity_queue_size": runtime.liquidity_queue.qsize(),
        "liquidity_queue_capacity": runtime.liquidity_queue.maxsize,
        "liquidity_drops": runtime.liquidity_drops,
        "storage_errors": runtime.liquidity_storage_errors,
    }


@router.get("/diagnostics/dominance")
async def dominance_diagnostics(request: Request) -> dict:
    return request.app.state.runtime.dominance_monitor.diagnostics()


@router.get("/liquidity/{market_type}/{symbol}")
async def liquidity(market_type: str, symbol: str, request: Request) -> dict:
    if market_type not in {"spot", "futures"}:
        raise HTTPException(422, "market_type must be spot or futures")
    runtime = request.app.state.runtime
    key = (market_type, symbol.upper())
    result = runtime.liquidity.last_results.get(key)
    if result:
        return result
    return {
        "market_type": market_type,
        "symbol": symbol.upper(),
        "walls": runtime.liquidity.walls_for(*key),
        "vacuum": runtime.liquidity.vacuums.get(key, []),
        "shift": runtime.liquidity.shifts.get(key),
        "slippage": runtime.liquidity.slippage.get(key, {}),
        "data_freshness": "unavailable",
    }


@router.get("/liquidity/{market_type}/{symbol}/walls")
async def liquidity_walls(
    market_type: str,
    symbol: str,
    request: Request,
    min_confidence: float = Query(0, ge=0, le=100),
    active_only: bool = Query(False),
    side: str | None = Query(None, pattern="^(bid|ask)$"),
    status: str | None = Query(None, max_length=32),
    freshness: str | None = Query(None, pattern="^(live|stale|unavailable)$"),
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = request.app.state.runtime.liquidity.walls_for(
        market_type, symbol, active_only=active_only
    )
    rows = [row for row in rows if row["confidence"] >= min_confidence]
    rows = [row for row in rows if side is None or row["side"] == side]
    rows = [row for row in rows if status is None or row["status"] == status]
    rows = [row for row in rows if freshness is None or row["data_freshness"] == freshness]
    if start_time:
        rows = [row for row in rows if row["last_seen"] >= start_time]
    if end_time:
        rows = [row for row in rows if row["first_seen"] <= end_time]
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/liquidity/{market_type}/{symbol}/vacuum")
async def liquidity_vacuum(market_type: str, symbol: str, request: Request) -> dict:
    key = (market_type, symbol.upper())
    return {"items": request.app.state.runtime.liquidity.vacuums.get(key, [])}


@router.get("/liquidity/{market_type}/{symbol}/shifts")
async def liquidity_shifts(market_type: str, symbol: str, request: Request) -> dict:
    key = (market_type, symbol.upper())
    return {
        "market_type": market_type,
        "symbol": symbol.upper(),
        "shift": request.app.state.runtime.liquidity.shifts.get(key),
    }


@router.get("/large-trades")
async def large_trades(
    request: Request,
    symbol: str | None = Query(None, max_length=20),
    market_type: str | None = Query(None, pattern="^(spot|futures)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    min_confidence: float = Query(0, ge=0, le=100),
    min_evidence_score: float = Query(0, ge=0, le=100),
    min_notional: float = Query(0, ge=0),
    side: str | None = Query(None, pattern="^(buy|sell)$"),
    severity: str | None = Query(None, pattern="^(large|very_large|extreme)$"),
    freshness: str | None = Query(None, pattern="^(live|stale)$"),
    start_time: datetime | None = None,
    end_time: datetime | None = None,
) -> dict:
    rows = request.app.state.runtime.large_trades.latest(symbol, market_type, limit + offset)
    minimum_score = max(min_confidence, min_evidence_score)
    rows = [
        row
        for row in rows
        if row["evidence_score"] >= minimum_score
        and row["notional_usdt"] >= min_notional
        and (side is None or row["aggressive_side"] == side)
        and (severity is None or row["severity"] == severity)
        and (freshness is None or row["data_freshness"] == freshness)
        and (start_time is None or row["event_time"] >= start_time)
        and (end_time is None or row["event_time"] <= end_time)
    ]
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/large-trades/{market_type}/{symbol}")
async def large_trades_by_symbol(
    market_type: str,
    symbol: str,
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    if market_type not in {"spot", "futures"}:
        raise HTTPException(422, "market_type must be spot or futures")
    rows = request.app.state.runtime.large_trades.latest(symbol, market_type, limit + offset)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/trade-clusters")
async def trade_clusters(
    request: Request,
    symbol: str | None = Query(None, max_length=20),
    side: str | None = Query(None, pattern="^(buy|sell)$"),
    min_notional: float = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = request.app.state.runtime.large_trades.latest_clusters(symbol, limit + offset)
    rows = [
        row
        for row in rows
        if (side is None or row["aggressive_side"] == side)
        and row["total_notional_usdt"] >= min_notional
    ]
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/liquidations")
async def liquidations(
    request: Request,
    symbol: str | None = Query(None, max_length=20),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    rows = request.app.state.runtime.liquidations.latest_events(symbol, limit + offset)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/liquidations/aggregates")
async def liquidation_aggregates(
    request: Request,
    symbol: str | None = Query(None, max_length=20),
    window: int = Query(60),
) -> dict:
    if window not in {10, 60, 300, 900}:
        raise HTTPException(422, "window must be 10, 60, 300, or 900 seconds")
    rows = request.app.state.runtime.liquidations.aggregates(symbol, window)
    return {"count": len(rows), "items": rows}


@router.get("/liquidations/{symbol}")
async def liquidations_by_symbol(
    symbol: str,
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = request.app.state.runtime.liquidations.latest_events(symbol, limit + offset)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


def _enrich_derivatives_state(runtime: object, state: dict) -> dict:
    enriched = dict(state)
    subscriptions = getattr(runtime.ws, "subscriptions", {})
    connections = getattr(runtime.ws, "connections", {})
    force_order_connected = any(
        connected and any("forceOrder" in stream for stream in subscriptions.get(channel, []))
        for channel, connected in connections.items()
    )
    if not force_order_connected:
        enriched["liquidation_stream_status"] = "disconnected"
        enriched["liquidation_data_ready"] = False
    else:
        started_at = getattr(runtime, "started_at", datetime.now().astimezone())
        window_ready = (datetime.now(started_at.tzinfo) - started_at).total_seconds() >= 60
        enriched["liquidation_stream_status"] = "connected"
        enriched["liquidation_data_ready"] = window_ready
        if window_ready and enriched.get("liquidations_1m") is None:
            enriched["liquidations_1m"] = 0.0
    return enriched


def _derivatives_rows(request: Request) -> list[dict]:
    runtime = request.app.state.runtime
    return [
        {
            "symbol": symbol,
            **(enriched := _enrich_derivatives_state(runtime, state)),
            "description": describe_derivatives(enriched),
        }
        for (market, symbol), state in runtime.latest.items()
        if market == "futures"
    ]


@router.get("/derivatives/rankings/oi-change")
async def derivatives_oi_rankings(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = [
        row
        for row in _derivatives_rows(request)
        if row.get("open_interest_change_pct") is not None and row.get("oi_freshness") != "stale"
    ]
    rows.sort(key=lambda row: abs(row["open_interest_change_pct"]), reverse=True)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/derivatives/rankings/funding")
async def derivatives_funding_rankings(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = [
        row
        for row in _derivatives_rows(request)
        if row.get("funding_rate") is not None and row.get("funding_freshness") != "stale"
    ]
    rows.sort(key=lambda row: abs(row["funding_rate"]), reverse=True)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/derivatives/rankings/crowding")
async def derivatives_crowding_rankings(
    request: Request,
    min_evidence_score: float = Query(0, ge=0, le=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = [
        row
        for row in _derivatives_rows(request)
        if row["description"]["evidence_score"] >= min_evidence_score
        and (
            row["description"]["funding_extreme"]
            or row["description"]["state"] == "ازدحام اتجاهي محتمل"
        )
    ]
    rows.sort(key=lambda row: row["description"]["evidence_score"], reverse=True)
    return {"count": len(rows), "items": rows[offset : offset + limit]}


@router.get("/diagnostics/large-trades")
async def large_trade_diagnostics(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {
        **runtime.large_trades.diagnostics(),
        "queue_size": runtime.large_trade_queue.qsize(),
        "queue_capacity": runtime.large_trade_queue.maxsize,
        "backpressure_count": runtime.large_trade_backpressure_count,
        "oldest_event_age": None,
        "processing_latency": None,
        "storage_errors": runtime.large_trade_storage_errors,
    }


@router.get("/diagnostics/liquidations")
async def liquidation_diagnostics(request: Request) -> dict:
    runtime = request.app.state.runtime
    totals = runtime.ws.diagnostics().get("stream_totals", [])
    stream = next(
        (
            row
            for row in totals
            if row.get("market_type") == "futures"
            and row.get("stream") == "forceOrder"
        ),
        {},
    )
    return {
        **runtime.liquidations.diagnostics(),
        "queue_size": runtime.ws.critical_queue.qsize(),
        "queue_capacity": runtime.ws.critical_queue.maxsize,
        "coalesced": stream.get("coalesced", 0),
        "backpressure_count": stream.get("backpressure_count", 0),
        "oldest_event_age": stream.get("oldest_age"),
        "processing_latency": stream.get("latency", 0),
        "storage_errors": runtime.database.errors,
    }


@router.get("/diagnostics/derivatives")
async def derivatives_diagnostics(request: Request) -> dict:
    runtime = request.app.state.runtime
    totals = runtime.ws.diagnostics().get("stream_totals", [])
    stream = next(
        (
            row
            for row in totals
            if row.get("market_type") == "futures"
            and row.get("stream") == "markPriceUpdate"
        ),
        {},
    )
    return {
        **runtime.derivatives.diagnostics(),
        "queue_size": runtime.ws.derivatives_queue.qsize(),
        "queue_capacity": runtime.ws.derivatives_queue.maxsize,
        "coalesced": stream.get("coalesced", 0),
        "backpressure_count": stream.get("backpressure_count", 0),
        "oldest_event_age": stream.get("oldest_age"),
        "processing_latency": stream.get("latency", 0),
        "storage_errors": runtime.database.errors,
    }


@router.get("/derivatives/{symbol}")
async def derivatives(symbol: str, request: Request) -> dict:
    runtime = request.app.state.runtime
    state = runtime.latest.get(("futures", symbol.upper()))
    if state is None:
        raise HTTPException(404, "No Futures data for symbol")
    enriched = _enrich_derivatives_state(runtime, state)
    return {
        "symbol": symbol.upper(),
        "state": enriched,
        "description": describe_derivatives(enriched),
    }


@router.get("/spot-futures/{symbol}")
async def spot_futures(symbol: str, request: Request) -> dict:
    return request.app.state.runtime.spot_futures.analyze(symbol.upper())


def _cross_market_rows(request: Request) -> list[dict]:
    engine = request.app.state.runtime.spot_futures
    return [
        {
            **state,
            "lead_lag_eligible": symbol in engine.lead_lag_eligible_symbols,
        }
        for symbol, state in engine.states.items()
    ]


def _page_cross_market(
    rows: list[dict],
    *,
    limit: int,
    offset: int,
    search: str,
    sort_by: str,
    sort_order: str,
) -> dict:
    if search:
        rows = [row for row in rows if search.upper() in row.get("symbol", "")]
    allowed = {
        "symbol",
        "readiness",
        "basis_pct",
        "basis_bps",
        "robust_zscore",
        "evidence_score",
        "best_lag_ms",
        "sample_count",
    }
    if sort_by not in allowed:
        raise HTTPException(422, f"sort_by must be one of: {', '.join(sorted(allowed))}")

    def value(row: dict) -> object:
        if sort_by in row:
            return row.get(sort_by)
        if sort_by in {"basis_pct", "basis_bps", "robust_zscore"}:
            return row.get("basis", {}).get(sort_by)
        return row.get("lead_lag", {}).get(sort_by)

    rows.sort(
        key=lambda row: (value(row) is not None, value(row) or 0),
        reverse=sort_order == "desc",
    )
    return {
        "count": len(rows),
        "limit": limit,
        "offset": offset,
        "items": rows[offset : offset + limit],
    }


@router.get("/cross-market/stats")
async def cross_market_stats(request: Request) -> dict:
    runtime = request.app.state.runtime
    states = _cross_market_rows(request)
    leaders = [
        row.get("lead_lag", {}).get("leader")
        for row in states
        if row.get("lead_lag", {}).get("readiness") == "ready"
    ]
    return {
        **runtime.spot_futures.diagnostics(runtime.cross_market_queue.qsize()),
        "spot_leads": leaders.count("spot_leads"),
        "futures_leads": leaders.count("futures_leads"),
        "synchronous": leaders.count("synchronous"),
        "unusual_basis": sum(
            row.get("basis", {}).get("basis_state") == "unusual_deviation"
            for row in states
        ),
    }


@router.get("/cross-market/pairs")
async def cross_market_pairs(
    request: Request,
    comparable: bool | None = None,
    search: str = Query("", max_length=20),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = [
        pair.as_dict() for pair in request.app.state.runtime.spot_futures.matcher.pairs.values()
    ]
    if comparable is not None:
        rows = [row for row in rows if row["comparable"] is comparable]
    if search:
        rows = [row for row in rows if search.upper() in row["symbol"]]
    rows.sort(key=lambda row: row["symbol"])
    return {"count": len(rows), "limit": limit, "offset": offset, "items": rows[offset : offset + limit]}


@router.get("/cross-market/basis")
async def cross_market_basis(
    request: Request,
    readiness: str | None = Query(None, max_length=20),
    basis_state: str | None = Query(None, max_length=32),
    freshness: str | None = Query(None, pattern="^(fresh|stale)$"),
    search: str = Query("", max_length=20),
    sort_by: str = Query("basis_pct"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = [
        {"symbol": symbol, **state}
        for symbol, state in request.app.state.runtime.spot_futures.basis.states.items()
    ]
    if readiness:
        rows = [row for row in rows if row.get("readiness") == readiness]
    if basis_state:
        rows = [row for row in rows if row.get("basis_state") == basis_state]
    if freshness:
        rows = [
            row
            for row in rows
            if ("stale" if row.get("readiness") == "stale" else "fresh") == freshness
        ]
    wrapped = [{"symbol": row["symbol"], "basis": row} for row in rows]
    return _page_cross_market(
        wrapped,
        limit=limit,
        offset=offset,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.get("/cross-market/basis/{symbol}")
async def cross_market_basis_symbol(symbol: str, request: Request) -> dict:
    result = request.app.state.runtime.spot_futures.basis.states.get(symbol.upper())
    if result is None:
        raise HTTPException(404, "No basis snapshot for symbol")
    return result


@router.get("/cross-market/lead-lag")
async def cross_market_lead_lag(
    request: Request,
    leader: str | None = Query(None, max_length=24),
    readiness: str | None = Query(None, max_length=20),
    window: int | None = Query(None),
    min_evidence: float = Query(0, ge=0, le=100),
    max_evidence: float = Query(100, ge=0, le=100),
    search: str = Query("", max_length=20),
    sort_by: str = Query("evidence_score"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    if window is not None and window not in {30, 60, 300, 900}:
        raise HTTPException(422, "window must be 30, 60, 300, or 900")
    rows = [
        {"symbol": symbol, **state}
        for (symbol, item_window), state in request.app.state.runtime.spot_futures.lead_lag.states.items()
        if window is None or item_window == window
    ]
    if leader:
        rows = [row for row in rows if row.get("leader") == leader]
    if readiness:
        rows = [row for row in rows if row.get("readiness") == readiness]
    rows = [
        row for row in rows if min_evidence <= row.get("evidence_score", 0) <= max_evidence
    ]
    wrapped = [{"symbol": row["symbol"], "lead_lag": row} for row in rows]
    return _page_cross_market(
        wrapped,
        limit=limit,
        offset=offset,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.get("/cross-market/lead-lag/{symbol}")
async def cross_market_lead_lag_symbol(
    symbol: str, request: Request, window: int = Query(60)
) -> dict:
    result = request.app.state.runtime.spot_futures.lead_lag.states.get(
        (symbol.upper(), window)
    )
    if result is None:
        raise HTTPException(404, "No lead/lag snapshot for symbol and window")
    return result


@router.get("/cross-market/states")
async def cross_market_states(
    request: Request,
    readiness: str | None = Query(None, max_length=20),
    leader: str | None = Query(None, max_length=24),
    search: str = Query("", max_length=20),
    sort_by: str = Query("evidence_score"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=10_000),
) -> dict:
    rows = _cross_market_rows(request)
    if readiness:
        rows = [row for row in rows if row.get("readiness") == readiness]
    if leader:
        rows = [row for row in rows if row.get("lead_lag", {}).get("leader") == leader]
    return _page_cross_market(
        rows,
        limit=limit,
        offset=offset,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
    )


@router.get("/cross-market/diagnostics")
async def cross_market_diagnostics(request: Request) -> dict:
    runtime = request.app.state.runtime
    result = runtime.spot_futures.diagnostics(runtime.cross_market_queue.qsize())
    result["storage_errors"] = runtime.cross_market_storage_errors + runtime.database.errors
    return result


@router.get("/advanced-monitoring")
async def advanced_monitoring(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {market: sorted(runtime.advanced_symbols[market]) for market in ("spot", "futures")}


@router.get("/diagnostics/orderbooks")
async def orderbook_diagnostics(request: Request) -> dict:
    return request.app.state.runtime.orderbooks.diagnostics()


@router.get("/intelligence/report/{symbol}")
async def intelligence_report(
    symbol: str,
    request: Request,
    market_type: str = Query("combined", pattern="^(spot|futures|combined)$"),
    include_raw: bool = Query(False),
    include_history: bool = Query(False),
    language: str = Query("ar", pattern="^ar$"),
) -> dict:
    del language
    runtime = request.app.state.runtime
    symbol = _intelligence_symbol(runtime, symbol)
    if market_type != "combined" and (market_type, symbol) not in runtime.latest:
        raise HTTPException(404, "No live data for the selected market")
    report = _current_intelligence_report(runtime, symbol, market_type)
    payload = report.model_dump(mode="json")
    if str(runtime.database.engine.url).endswith(":memory:"):
        await _persist_intelligence_report(runtime, payload)
    else:
        asyncio.create_task(
            _persist_intelligence_report(runtime, payload),
            name=f"persist-intelligence-{symbol}-{market_type}",
        )
    if include_history:
        count, history = await runtime.database.intelligence_history(
            symbol, market_type, limit=10, offset=0
        )
        payload["history"] = {"count": count, "items": history}
    return payload if include_raw else _without_raw(payload)


@router.get("/intelligence/report/{symbol}/evidence")
async def intelligence_evidence(
    symbol: str,
    request: Request,
    market_type: str = Query("combined", pattern="^(spot|futures|combined)$"),
    include_raw: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    runtime = request.app.state.runtime
    symbol = _intelligence_symbol(runtime, symbol)
    report = _current_intelligence_report(runtime, symbol, market_type).model_dump(
        mode="json"
    )
    evidence = (
        report["supporting_evidence"]
        + report["contradicting_evidence"]
        + report["neutral_evidence"]
        + report["missing_evidence"]
    )
    if not include_raw:
        evidence = [
            {key: value for key, value in item.items() if key not in {"raw_value", "baseline_value"}}
            for item in evidence
        ]
    return {
        "count": len(evidence),
        "limit": limit,
        "offset": offset,
        "items": evidence[offset : offset + limit],
    }


@router.get("/intelligence/report/{symbol}/scores")
async def intelligence_scores(
    symbol: str,
    request: Request,
    market_type: str = Query("combined", pattern="^(spot|futures|combined)$"),
) -> dict:
    runtime = request.app.state.runtime
    symbol = _intelligence_symbol(runtime, symbol)
    report = _current_intelligence_report(runtime, symbol, market_type)
    return {"symbol": symbol, "scores": [score.model_dump(mode="json") for score in report.scores]}


@router.get("/intelligence/report/{symbol}/history")
async def intelligence_history(
    symbol: str,
    request: Request,
    market_type: str = Query("combined", pattern="^(spot|futures|combined)$"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    runtime = request.app.state.runtime
    symbol = _intelligence_symbol(runtime, symbol)
    count, items = await runtime.database.intelligence_history(symbol, market_type, limit, offset)
    return {"count": count, "limit": limit, "offset": offset, "items": items}


@router.get("/intelligence/glossary")
async def intelligence_glossary() -> dict:
    return {
        "language": "ar",
        "items": {
            "Delta": "فرق حجم صفقات الشراء والبيع العدوانية في النافذة.",
            "CVD": "المجموع التراكمي لـDelta من تدفق الصفقات نفسه.",
            "Basis": "فارق السعر بين العقود والسوق الفوري.",
            "OI": "إجمالي الفائدة المفتوحة في سوق العقود.",
            "الجاهزية": "مدى اكتمال العينة المطلوبة للحساب.",
            "الحداثة": "عمر البيانات منذ آخر حدث مصدر.",
        },
    }


@router.get("/intelligence/diagnostics")
async def intelligence_diagnostics(request: Request) -> dict:
    runtime = request.app.state.runtime
    result = runtime.evidence_fusion.diagnostics()
    result["healthy"] = runtime.health()["market_data_valid"] and result["evidence_stale"] == 0
    return result


from fastapi import Request
from fastapi.responses import RedirectResponse, HTMLResponse

@router.get('/api/x-publisher/auth')
async def x_auth_start(request: Request):
    return RedirectResponse(request.app.state.runtime.x_publisher.build_auth_url())

@router.get('/callback')
async def x_auth_callback(request: Request, code: str = '', state: str = ''):
    res = await request.app.state.runtime.x_publisher.handle_callback(code, state)
    if res.get('ok'):
        return HTMLResponse(f'<h2>Connected to X: @{res.get(chr(117)+chr(115)+chr(101)+chr(114)+chr(110)+chr(97)+chr(109)+chr(101))}</h2><p>You can close this tab now.</p>')
    return res

@router.get('/api/x-publisher/health')
async def x_health(request: Request):
    return request.app.state.runtime.x_publisher.health()

@router.post('/api/x-publisher/test')
async def x_test_post(request: Request, text: str = 'Market Pulse AI test post'):
    return await request.app.state.runtime.x_publisher.post_tweet(text)


from fastapi import Request
from fastapi.responses import RedirectResponse, HTMLResponse

@router.get('/api/x-publisher/auth')
async def x_auth_start(request: Request):
    return RedirectResponse(request.app.state.runtime.x_publisher.build_auth_url())

@router.get('/callback')
async def x_auth_callback(request: Request, code: str = '', state: str = ''):
    res = await request.app.state.runtime.x_publisher.handle_callback(code, state)
    if res.get('ok'):
        return HTMLResponse(f'<h2>Connected to X: @{res.get(chr(117)+chr(115)+chr(101)+chr(114)+chr(110)+chr(97)+chr(109)+chr(101))}</h2><p>You can close this tab now.</p>')
    return res

@router.get('/api/x-publisher/health')
async def x_health(request: Request):
    return request.app.state.runtime.x_publisher.health()

@router.post('/api/x-publisher/test')
async def x_test_post(request: Request, text: str = 'Market Pulse AI test post'):
    return await request.app.state.runtime.x_publisher.post_tweet(text)
