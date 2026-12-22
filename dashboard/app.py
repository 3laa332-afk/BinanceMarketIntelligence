from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import requests
import streamlit as st

from dashboard.api_errors import safe_api_error
from dashboard.cards import (
    CardTone,
    DetailCard,
    DetailField,
    SummaryCard,
    render_detail_cards,
    render_summary_cards,
)
from dashboard.content_analytics import summarize_content_performance
from dashboard.cross_market_presentation import cross_market_card, format_pairs
from dashboard.intelligence_presentation import present_evidence
from dashboard.liquidity_presentation import (
    MARKET_LABELS,
    liquidity_health_label,
    sanitize_dataframe,
    vacuum_simple_row,
    wall_simple_row,
    without_stable_pairs,
)
from dashboard.live_update import (
    LIVE_INTERVALS,
    LiveStatusCard,
    bounded_fast_params,
    cache_class,
    freshness_label,
    latest_market_event,
    live_status_html,
    normalize_interval,
    source_age_seconds,
)
from dashboard.phase23_presentation import (
    cluster_card,
    deduplicate_cluster_rows,
    derivatives_card,
    large_trade_card,
    liquidation_card,
)
from dashboard.presentation import (
    FIELD_LABELS,
    caution_level,
    classify_activity,
    classify_queue,
    classify_spread,
    connection_state,
    data_age_seconds,
    format_age,
    format_compact,
    format_price,
    format_signed,
    market_pressure,
    movement_type,
    present_row,
    translate_value,
)

API = os.getenv("BMI_API_URL", "http://127.0.0.1:8000")
logger = logging.getLogger(__name__)
st.set_page_config(page_title="استخبارات سوق Binance", page_icon="📊", layout="wide")
st.markdown(
    """
<style>
html, body, [class*="css"], .stApp { direction: rtl; text-align: right; }
.stApp { font-family: Tahoma, "Segoe UI", Arial, sans-serif; }
[data-testid="stSidebar"] { direction: rtl; }
.status-box {padding: .85rem 1rem; border-radius: .65rem; border-right: 7px solid; margin-bottom: 1rem}
.green-strong {background:#e8f5e9; border-color:#16803b; color:#124d27}
.amber {background:#fff8e1; border-color:#d99b00; color:#684c00}
.orange {background:#fff1e6; border-color:#ed6c02; color:#7a3400}
.red-strong {background:#ffebee; border-color:#c62828; color:#6f1111}
.gray {background:#f2f4f7; border-color:#7b8794; color:#3d4650}
.notice {padding:.75rem; background:#f4f0ff; border-right:5px solid #6f42c1; border-radius:.5rem}
.small-note {font-size:.88rem; color:#5c6670}
div[data-testid="stMetric"] {border:1px solid #e0e4e8; padding:.7rem; border-radius:.6rem}
</style>
""",
    unsafe_allow_html=True,
)


@st.cache_resource
def api_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "BMI-Dashboard/0.1"})
    return session


def _request(path: str, params: tuple[tuple[str, Any], ...]) -> dict:
    control_paths = {
        "/health", "/api/runtime-settings", "/api/content-writer/health",
        "/api/content-reviews/health", "/api/square-publisher/health",
    }
    timeout = (
        (1.5, 15) if path.startswith("/intelligence/report/")
        else (1.5, 10) if path in control_paths
        else (1.5, 3)
    )
    try:
        response = api_session().get(API + path, params=dict(params), timeout=timeout)
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            return {}
        return {
            **result,
            "_dashboard_api_fetched_at": datetime.now(UTC).isoformat(),
        }
    except (requests.RequestException, ValueError) as exc:
        error = safe_api_error(exc, path, params)
        logger.warning(
            "dashboard_api_request_failed reference=%s path=%s symbol=%s scope=%s "
            "status=%s response=%r error=%s",
            error["error_reference"],
            path,
            error["requested_symbol"],
            error["requested_scope"],
            error["http_status"],
            error["response_body_safe"],
            type(exc).__name__,
        )
        return error


@st.cache_data(ttl=1, show_spinner=False)
def _fetch_live(path: str, params: tuple[tuple[str, Any], ...]) -> dict:
    return _request(path, params)


@st.cache_data(ttl=4, show_spinner=False)
def _fetch_table(path: str, params: tuple[tuple[str, Any], ...]) -> dict:
    return _request(path, params)


@st.cache_data(ttl=60, show_spinner=False)
def _fetch_static(path: str, params: tuple[tuple[str, Any], ...]) -> dict:
    return _request(path, params)


def fetch(path: str, params: tuple[tuple[str, Any], ...] = ()) -> dict:
    params = bounded_fast_params(path, params)
    category = cache_class(path)
    loader = {
        "live": _fetch_live,
        "table": _fetch_table,
        "static": _fetch_static,
    }[category]
    result = loader(path, params)
    key = f"{path}|{params!r}"
    last_good = st.session_state.setdefault("_last_good_api", {})
    # safe_api_error returns a non-empty diagnostic dictionary. Treating it as
    # success poisons the last-good cache and makes AUTO appear as REVIEW.
    if result and not result.get("error"):
        last_good[key] = result
        token = f"{key}|{result.get('_dashboard_api_fetched_at')}"
        seen = st.session_state.setdefault("_seen_api_fetches", set())
        if token not in seen:
            seen.add(token)
            st.session_state["_api_request_count"] = (
                st.session_state.get("_api_request_count", 0) + 1
            )
        return result
    fallback = dict(last_good.get(key, {}))
    if fallback:
        fallback["_dashboard_refresh_failed"] = True
    return fallback


def post_action(path: str, params: dict[str, Any]) -> dict:
    try:
        response = requests.post(f"{API}{path}", params=params, timeout=20)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        error = safe_api_error(exc, path, tuple(params.items()))
        st.error(error["detail"])
        return {}


def post_json(path: str, params: dict[str, Any], payload: dict[str, Any]) -> dict:
    try:
        response = requests.post(f"{API}{path}", params=params, json=payload, timeout=20)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        safe_params = tuple(params.items()) + (("payload_fields", tuple(payload)),)
        error = safe_api_error(exc, path, safe_params)
        st.error(error["detail"])
        return {}


def write_json(method: str, path: str, params: dict[str, Any], payload=None) -> dict:
    try:
        with st.spinner("جارٍ تنفيذ العملية والتحقق من النتيجة..."):
            response = api_session().request(
                method, f"{API}{path}", params=params, json=payload, timeout=(2, 15)
            )
        response.raise_for_status()
        clear_live_caches()
        return response.json()
    except requests.RequestException as exc:
        safe_params = tuple(params.items()) + (("payload_fields", tuple(payload or {})),)
        error = safe_api_error(exc, path, safe_params)
        st.error(error["detail"])
        return {}


def clear_live_caches() -> None:
    _fetch_live.clear()
    _fetch_table.clear()


def live_connections(health: dict) -> int:
    connections = health.get("websocket", {})
    return sum(
        bool(value)
        for key, value in connections.items()
        if key not in {"spot", "futures"} or not any(k.startswith(f"{key}_") for k in connections)
    )


def raw_arabic(row: dict[str, Any]) -> dict[str, Any]:
    result = {}
    for key, value in row.items():
        if key.startswith("_"):
            continue
        label = FIELD_LABELS.get(key, key)
        if key in {"market_type", "monitoring_tier", "regime"}:
            value = translate_value(value)
        result[label] = "غير متاح" if value is None else value
    return result


def result_card(row: dict[str, Any], *, kind: str) -> DetailCard:
    view = vacuum_simple_row(row) if kind == "vacuum" else wall_simple_row(row)
    symbol = str(view.get("العملة") or "غير متاح")
    market = str(view.get("السوق") or view.get("نوع السوق") or "غير متاح")
    interpretation = str(view.pop("التفسير", "لا يتوفر تفسير حاليًا."))
    view.pop("العملة", None)
    view.pop("السوق", None)
    view.pop("نوع السوق", None)
    if kind == "vacuum":
        heading = f"{symbol} — {view.get('موقع المنطقة', 'منطقة سيولة منخفضة')}"
        subtitle = f"{market} | منطقة سيولة منخفضة"
        tone: CardTone = "warning"
    else:
        heading = f"{symbol} — {view.get('نوع الجدار', 'جدار سيولة محتمل')}"
        subtitle = f"{market} | سيولة ظاهرة في دفتر الأوامر"
        tone = "good" if row.get("side") == "bid" else "warning"
    fields = tuple(
        DetailField(
            label=str(label),
            value=str(value),
            ltr_value=label in {"السعر", "بداية المنطقة", "نهاية المنطقة"},
        )
        for label, value in view.items()
    )
    return DetailCard(
        title=heading,
        subtitle=subtitle,
        fields=fields,
        interpretation=interpretation,
        tone=tone,
    )


def render_result_section(
    title: str,
    description: str,
    rows: list[dict[str, Any]],
    *,
    kind: str,
    key: str,
    empty_message: str,
    advanced_mode: bool,
) -> None:
    st.markdown(f"### {title}")
    st.caption(description)
    if not rows:
        st.info(empty_message)
        return
    if advanced_mode:
        st.warning(
            "هذا العرض تقني وقد يحتاج إلى تمرير أفقي. "
            "يعرض الحقول الخام والمعرفات التقنية لأغراض الفحص."
        )
        st.dataframe(
            sanitize_dataframe(pd.DataFrame(rows)),
            hide_index=True,
            use_container_width=True,
        )
        return
    show_all = st.checkbox(
        f"عرض المزيد ({len(rows)})",
        value=False,
        key=f"show_more_{key}",
    )
    visible = rows if show_all else rows[:5]
    render_detail_cards([result_card(row, kind=kind) for row in visible])
    with st.expander("عرض جميع التفاصيل المقروءة"):
        for index, row in enumerate(visible, start=1):
            view = vacuum_simple_row(row) if kind == "vacuum" else wall_simple_row(row)
            st.markdown(f"**{index}. {view.get('العملة', 'غير متاح')}**")
            for label, value in view.items():
                if label not in {"العملة", "التفسير"}:
                    st.write(f"{label}: {value}")
            st.write(view.get("التفسير", "لا يتوفر تفسير حاليًا."))
            st.divider()


for state_key, default in (
    ("live_update_enabled", True),
    ("live_update_seconds", 5),
    ("detail_symbol", "BTCUSDT"),
    ("ui_refresh_cycles", 0),
    ("_api_request_count", 0),
):
    st.session_state.setdefault(state_key, default)

st.title("📊 استخبارات سوق Binance")
st.caption("واجهة مراقبة وتحليل مبسطة — ليست منصة تنفيذ أو مصدر توصيات شراء وبيع.")
control_columns = st.columns([1.3, 1.4, 1, 1])
control_columns[0].toggle("التحديث الحي", key="live_update_enabled")
speed_labels = {2: "ثانيتان", 5: "5 ثوانٍ", 10: "10 ثوانٍ"}
control_columns[1].selectbox(
    "سرعة التحديث",
    LIVE_INTERVALS,
    format_func=lambda value: speed_labels[value],
    key="live_update_seconds",
)
if control_columns[2].button("تحديث الآن", use_container_width=True):
    clear_live_caches()
    st.session_state["_manual_refreshes"] = st.session_state.get("_manual_refreshes", 0) + 1
    st.rerun()
if control_columns[3].button(
    "إيقاف التحديث الحي"
    if st.session_state.live_update_enabled
    else "تشغيل التحديث الحي",
    use_container_width=True,
):
    st.session_state.live_update_enabled = not st.session_state.live_update_enabled
    st.rerun()

refresh_seconds = normalize_interval(st.session_state.live_update_seconds)
live_run_every = refresh_seconds if st.session_state.live_update_enabled else None


@st.fragment(run_every=2 if st.session_state.live_update_enabled else None)
def render_live_health() -> None:
    live_health = fetch("/health")
    st.session_state.ui_refresh_cycles += 1
    ui_time_utc = datetime.now(UTC)
    ui_time_local = ui_time_utc.astimezone()
    st.session_state["last_ui_refresh_at"] = ui_time_utc.isoformat()
    event_time = latest_market_event(live_health)
    event_age = source_age_seconds(event_time, ui_time_utc)
    state = freshness_label(event_time)
    websocket_connected = bool(live_health.get("websocket_live"))
    rest_connected = bool(live_health.get("rest_ok"))
    source = "WebSocket" if websocket_connected else ("REST" if rest_connected else "غير متصل")
    if live_health.get("_dashboard_refresh_failed"):
        state = "تعذر التحديث — آخر قيمة سليمة"
    st.info(
        f"التحديث الحي "
        f"{'يعمل' if st.session_state.live_update_enabled else 'متوقف'} — "
        f"آخر حدث "
        f"{f'منذ {event_age:.1f} ثانية' if event_age is not None else 'غير متاح'} — "
        f"الدورة {st.session_state.ui_refresh_cycles}"
    )
    cards = [
        LiveStatusCard(
            "التحديث الحي",
            "يعمل" if st.session_state.live_update_enabled else "متوقف",
            "good" if st.session_state.live_update_enabled else "muted",
        ),
        LiveStatusCard(
            "آخر تحديث للواجهة",
            ui_time_local.strftime("%H:%M:%S"),
            "info",
            (
                f"UTC: {ui_time_utc:%H:%M:%S}"
                if st.session_state.get("advanced_mode", False)
                else ""
            ),
            True,
        ),
        LiveStatusCard(
            "آخر حدث سوق",
            f"منذ {event_age:.1f} ثانية" if event_age is not None else "غير متاح",
            "good" if state == "حية" else ("warning" if state == "متأخرة" else "danger"),
            ltr=True,
        ),
        LiveStatusCard(
            "المصدر",
            source,
            "good" if websocket_connected else ("warning" if rest_connected else "danger"),
            ltr=True,
        ),
        LiveStatusCard(
            "حالة البيانات",
            state,
            "good" if state == "حية" else ("warning" if state == "متأخرة" else "danger"),
        ),
        LiveStatusCard(
            "دورات تحديث الواجهة",
            str(st.session_state.ui_refresh_cycles),
            "info",
            ltr=True,
        ),
    ]
    st.markdown(live_status_html(cards), unsafe_allow_html=True)
    st.caption(
        "وقت الواجهة منفصل عن وقت جلب API ووقت حدث Binance ووقت معالجة النظام. "
        f"جلب API: {live_health.get('_dashboard_api_fetched_at', 'غير متاح')} — "
        f"طلبات API الفعلية في الجلسة: {st.session_state.get('_api_request_count', 0)}."
    )


@st.fragment(run_every=live_run_every)
def render_live_analysis_strip() -> None:
    symbol = str(st.session_state.get("detail_symbol", "BTCUSDT")).strip().upper()
    detail = fetch(f"/market/{symbol}")
    basis = fetch(f"/cross-market/basis/{symbol}")
    cross_stats = fetch("/cross-market/stats")
    large = fetch("/large-trades", (("limit", 5),))
    liquidity = fetch("/diagnostics/liquidity")
    markets = detail.get("markets", {})
    spot = markets.get("spot", {})
    futures = markets.get("futures", {})
    with st.expander("البيانات الحية للأقسام", expanded=False):
        st.write(
            f"**{symbol}** — الفوري: {format_price(spot.get('price'))}، "
            f"العقود: {format_price(futures.get('price'))}، "
            f"فارق السعر: {format_signed(basis.get('basis_pct'), '%')}."
        )
        st.write(
            f"الأزواج الجاهزة للمقارنة السعرية: "
            f"{format_pairs(cross_stats.get('basis_pairs_ready', 0))}، "
            f"الصفقات الكبيرة المحملة: {len(large.get('items', []))}، "
            f"حالة السيولة: {liquidity.get('status', 'غير متاحة')}."
        )
        if any(
            value.get("_dashboard_refresh_failed")
            for value in (detail, basis, cross_stats, large, liquidity)
        ):
            st.warning("تعذر تحديث طلب واحد؛ تُعرض آخر قيمة سليمة بدل مسح البيانات.")


@st.fragment(run_every=5 if st.session_state.live_update_enabled else None)
def render_live_table_strip() -> None:
    overview = fetch(
        "/market/overview",
        (
            ("limit", 10),
            ("offset", 0),
            ("sort_by", "monitoring_score"),
            ("sort_order", "desc"),
        ),
    )
    st.caption(
        f"آخر تحديث خفيف للترتيب العام: "
        f"{overview.get('_dashboard_api_fetched_at', 'غير متاح')} — "
        f"حُمّلت {len(overview.get('items', []))} نتائج فقط في دورة التحديث السريع."
    )


render_live_health()
render_live_analysis_strip()
render_live_table_strip()

health = fetch("/health")
stats = fetch("/universe/stats")
queue = fetch("/diagnostics/queues")
tiers = fetch("/monitoring/tiers")
status = connection_state(health)
connections = live_connections(health)
websocket_live = health.get("status") == "healthy" and connections > 0

st.markdown(
    f'<div class="status-box {status["color"]}"><strong>{status["label"]}</strong><br>'
    f"{status['message']}</div>",
    unsafe_allow_html=True,
)

advanced_mode = st.toggle(
    "عرض متقدم",
    value=False,
    key="advanced_mode",
    help="يعرض القيم التقنية الخام إلى جانب الشرح العربي المبسط.",
)

queue_state = classify_queue(int(queue.get("size", 0)), int(queue.get("capacity", 0)))
render_summary_cards(
    [
        SummaryCard(
            "أسواق التداول الفوري", str(stats.get("spot", 0)), "عدد أسواق Spot المكتشفة من Binance."
        ),
        SummaryCard(
            "عقود Futures", str(stats.get("futures", 0)), "عدد عقود USD-M الدائمة المكتشفة."
        ),
        SummaryCard(
            "إجمالي الأسواق المراقبة",
            str(stats.get("total", 0)),
            "كل الأسواق الموجودة في طبقة المراقبة الأساسية.",
        ),
        SummaryCard(
            "تحليل عميق Spot",
            str(stats.get("deep_spot", 0)),
            "أسواق Spot التي تستقبل تحليلاً لحظيًا أعمق.",
        ),
        SummaryCard(
            "تحليل عميق Futures",
            str(stats.get("deep_futures", 0)),
            "عقود Futures التي تستقبل تحليلاً لحظيًا أعمق.",
        ),
        SummaryCard(
            "مراقبة أساسية",
            str(stats.get("light", 0)),
            "عدد حالات السوق المحفوظة حاليًا في الذاكرة.",
        ),
        SummaryCard(
            "الاتصالات الحية",
            str(connections),
            "عدد اتصالات Binance الحية، وليس عدد العملات.",
            tone="good" if connections else "warning",
        ),
        SummaryCard(
            "ضغط المعالجة",
            f"{queue_state['percent']:.1f}% — {queue_state['label']}",
            "ضغط Queue الداخلي، وليس مؤشرًا لاتجاه السوق.",
            tone="warning" if queue_state["percent"] >= 70 else "info",
        ),
        SummaryCard(
            "البيانات المسقطة",
            str(queue.get("queue_dropped_total", health.get("dropped_messages", 0))),
            "رسائل لم تدخل المعالجة بسبب امتلاء الطابور.",
            tone="warning",
        ),
        SummaryCard(
            "آخر تحديث",
            format_age(data_age_seconds({"last_update": health.get("last_message")})),
            "عمر آخر رسالة لحظية استلمها النظام.",
        ),
    ]
)

st.markdown("#### ضغط المعالجة")
st.progress(min(1.0, queue_state["ratio"]))
st.caption(
    f"الحالي: {queue.get('size', 0):,} من {queue.get('capacity', 0):,} "
    f"({queue_state['percent']:.1f}%) — {queue_state['label']}. "
    "هذا مقياس لضغط النظام وليس مؤشرًا للسوق."
)

_phase_tab_labels = (
    [
        "نظرة السوق",
        "السوق الكامل",
        "السيولة وبنية السوق",
        "الصفقات الكبيرة والمشتقات",
        "تفاصيل العملة",
        "صحة النظام",
    ]
)
_phase_tab_labels.insert(4, "مقارنة الفوري والعقود")
_phase_tab_labels.insert(5, "تقرير العملة التعليمي")
_phase_tab_labels.insert(6, "Chart Studio")
_phase_tab_labels.insert(7, "Image Studio")
_phase_tab_labels.insert(8, "News Intelligence")
_phase_tab_labels.insert(9, "Research Writer")
_phase_tab_labels.insert(10, "أحداث تستحق النشر")
_phase_tab_labels.append("مسودات المنشورات")
_phase_tab_labels.append("مراجعة المنشورات")
_phase_tab_labels.append("سجل النشر")
_phase_tab_labels.extend(["مركز التحكم", "جاهز للنشر", "إعدادات الناشر"])
(
    tab_home,
    tab_market,
    tab_liquidity,
    tab_phase23,
    tab_cross_market,
    tab_intelligence,
    tab_chart_studio,
    tab_image_studio,
    tab_news_intelligence,
    tab_research_writer,
    tab_content_events,
    tab_details,
    tab_health,
    tab_content_drafts,
    tab_content_reviews,
    tab_publish_log,
    tab_control,
    tab_ready_publish,
    tab_publisher_settings,
) = st.tabs(_phase_tab_labels)

reviewer = fetch("/api/content-reviews/streamlit-identity")
reviewer_data = reviewer.get("reviewer_identity", {})
operator_params = {
    "user_id": int(reviewer_data.get("user_id") or 0),
    "chat_id": int(reviewer_data.get("context_id") or 0),
}

with tab_control:
    st.subheader("مركز التحكم")
    health = fetch("/health")
    writer = fetch("/api/content-writer/health")
    reviews = fetch("/api/content-reviews/stats")
    review_service = fetch("/api/content-reviews/health")
    settings_view = fetch("/api/runtime-settings")
    publisher = fetch("/api/square-publisher/health")
    mode = settings_view.get("publishing_mode", "MANUAL_REVIEW")
    setting_values = {
        row.get("key"): row.get("value")
        for row in settings_view.get("settings", [])
        if isinstance(row, dict)
    }
    publisher_active = publisher.get("publisher_active")
    if publisher_active is None:
        publisher_active = bool(
            setting_values.get("publisher_enabled") and mode != "PAUSED"
        )
    cards = st.columns(6)
    cards[0].metric("Backend", "يعمل" if health and not health.get("error") else "متوقف")
    cards[1].metric("WebSocket", "متصل" if health.get("websocket") else "غير متصل")
    cards[2].metric("Writer", "يعمل" if writer.get("enabled") else "متوقف")
    cards[3].metric("Review", "يعمل" if review_service.get("enabled") else "متوقف")
    cards[4].metric("Publisher", "يعمل" if publisher_active else "متوقف")
    cards[5].metric("وضع النشر", mode)
    counters = st.columns(5)
    counters[0].metric("مسودات حديثة", writer.get("drafts_generated", 0))
    counters[1].metric("مراجعات معلقة", reviews.get("pending", 0))
    counters[2].metric("جاهزة للنشر", publisher.get("drafts_approved", 0))
    counters[3].metric("منشورة اليوم", publisher.get("published_today", 0))
    counters[4].metric("عمق طابور النشر", publisher.get("publisher_queue_depth", 0))
    st.caption(f"آخر منشور: {publisher.get('last_platform_post_id') or 'لا يوجد'} — آخر خطأ: {publisher.get('last_error') or 'لا يوجد'}")
    action_columns = st.columns(6)
    actions = [
        ("تفعيل Publisher", "/api/control/publisher/enable", None),
        ("إيقاف Publisher", "/api/control/publisher/disable", None),
        ("وضع AUTO", "/api/control/publishing-mode", {"mode": "AUTO"}),
        ("مراجعة يدوية", "/api/control/publishing-mode", {"mode": "MANUAL_REVIEW"}),
        ("إيقاف مؤقت", "/api/control/publishing-mode", {"mode": "PAUSED"}),
        ("تحديث الحالة", None, None),
    ]
    for column, (label, path, payload) in zip(action_columns, actions, strict=True):
        if column.button(label, use_container_width=True):
            if path:
                result = write_json("POST", path, operator_params, payload)
                if result:
                    st.success("تم تطبيق الإعداد وحفظه.")
            st.rerun()
    w1, w2 = st.columns(2)
    if w1.button("إيقاف إنشاء المسودات"):
        write_json("POST", "/api/control/writer/disable", operator_params)
        st.rerun()
    if w2.button("استئناف الكاتب"):
        write_json("POST", "/api/control/writer/enable", operator_params)
        st.rerun()

with tab_ready_publish:
    st.subheader("جاهز للنشر")
    approved = [row for row in fetch("/api/content-drafts", (("limit", 50),)).get("items", [])
                if row.get("status") == "approved_for_publishing"]
    if not approved:
        st.info("لا توجد مسودات معتمدة جاهزة للنشر.")
    for row in approved:
        with st.container(border=True):
            st.markdown(f"### {row.get('symbol')} — {row.get('event_type')}")
            st.write(row.get("final_rendered_text") or row.get("full_text"))
            st.write({"Fact": row.get("factual_score"), "Compliance": row.get("compliance_score"),
                      "Similarity": row.get("similarity_score"), "status": row.get("status")})
            a, b, c = st.columns(3)
            if a.button("نشر الآن", key=f"publish_now_{row['draft_id']}"):
                result = write_json("POST", f"/api/content-drafts/{row['draft_id']}/publish", operator_params)
                if result:
                    st.success(f"النتيجة: {result.get('status')} — {result.get('post_id') or ''}")
                    st.rerun()
            if b.button("إنشاء نسخة حديثة", key=f"fresh_ready_{row['draft_id']}"):
                result = write_json("POST", f"/api/content-drafts/{row['draft_id']}/regenerate-fresh", operator_params)
                if result:
                    st.success(f"تم إنشاء {result.get('draft_id')}")
                    st.rerun()
            if c.button("إلغاء", key=f"cancel_ready_{row['draft_id']}"):
                result = write_json("POST", f"/api/content-drafts/{row['draft_id']}/cancel", operator_params)
                if result:
                    st.success("تم إلغاء عملية النشر.")
                    st.rerun()

with tab_publisher_settings:
    st.subheader("إعدادات الناشر")
    settings_view = fetch("/api/runtime-settings")
    rows = settings_view.get("settings", [])
    values = {row["key"]: row["value"] for row in rows}
    st.info("تُطبّق هذه الإعدادات مباشرة وتبقى بعد إعادة التشغيل. الأسرار غير معروضة.")
    st.write({"بيانات Square مهيأة": settings_view.get("credential_configured", False),
              "Telegram Token مهيأ": settings_view.get("telegram_token_configured", False)})
    modes = ["AUTO", "MANUAL_REVIEW", "PAUSED"]
    with st.form("runtime_settings_form"):
        changes = {
            "publisher_enabled": st.checkbox("تشغيل Publisher", value=values.get("publisher_enabled", False)),
            "publishing_mode": st.selectbox("وضع النشر", modes,
                index=modes.index(values.get("publishing_mode", "MANUAL_REVIEW"))),
            "auto_approval_enabled": st.checkbox("الاعتماد الآلي", value=values.get("auto_approval_enabled", True)),
            "require_review_in_manual_mode": st.checkbox("اشتراط المراجعة في الوضع اليدوي", value=values.get("require_review_in_manual_mode", True)),
            "publish_text_enabled": st.checkbox("السماح بالمنشورات النصية", value=values.get("publish_text_enabled", True)),
            "retry_network_errors": st.checkbox("إعادة محاولة أخطاء الشبكة", value=values.get("retry_network_errors", True)),
            "maximum_network_retries": st.number_input("أقصى محاولات الشبكة", 0, 5, values.get("maximum_network_retries", 3)),
            "retry_backoff_seconds": st.number_input("تأخير إعادة المحاولة", 1, 60, values.get("retry_backoff_seconds", 2)),
            "freshness_draft_seconds": st.number_input("صلاحية المسودة بالثواني", 60, 3600, values.get("freshness_draft_seconds", 300)),
            "freshness_event_seconds": st.number_input("صلاحية الحدث بالثواني", 60, 3600, values.get("freshness_event_seconds", 300)),
            "duplicate_detection_enabled": st.checkbox("منع التكرار", value=values.get("duplicate_detection_enabled", True)),
            "duplicate_text_normalization_enabled": st.checkbox("تطبيع النص عند كشف التكرار", value=values.get("duplicate_text_normalization_enabled", True)),
            "duplicate_event_fingerprint_enabled": st.checkbox("بصمة الحدث", value=values.get("duplicate_event_fingerprint_enabled", True)),
            "allow_same_symbol_different_event": st.checkbox("السماح للرمز نفسه في حدث مختلف", value=values.get("allow_same_symbol_different_event", True)),
            "log_payload_hash": st.checkbox("تسجيل hash النص", value=values.get("log_payload_hash", True)),
            "telegram_review_enabled": st.checkbox("Telegram Review", value=values.get("telegram_review_enabled", True)),
            "writer_enabled": st.checkbox("Writer", value=values.get("writer_enabled", True)),
        }
        if st.form_submit_button("حفظ وتطبيق"):
            result = write_json("PATCH", "/api/runtime-settings", operator_params, {"changes": changes})
            if result:
                st.success("تم حفظ الإعدادات وتطبيقها مباشرة.")
                st.rerun()
    if st.button("استعادة الإعدادات الافتراضية"):
        write_json("POST", "/api/runtime-settings/reset", operator_params)
        st.rerun()
    with st.expander("سجل التدقيق"):
        audit_rows = fetch("/api/runtime-settings/audit", (("limit", 50),)).get("items", [])
        if audit_rows:
            st.dataframe(pd.DataFrame(audit_rows), hide_index=True, use_container_width=True)

with tab_publish_log:
    st.subheader("سجل النشر")
    st.caption("لا تعرض هذه الصفحة أي بيانات اعتماد.")
    publisher_health = fetch("/api/square-publisher/health")
    intelligence = fetch("/api/content-intelligence", (("weeks", 8),))
    st.markdown("#### Content Intelligence — النتائج المقاسة")
    st.caption(f"المنشورات في النافذة: {intelligence.get('published_posts', 0)} • منشورات لها مشاهدات مسجلة: {intelligence.get('posts_with_manual_views', 0)} • المصدر: {intelligence.get('analytics_source')}")
    if intelligence.get("weekly"):
        st.dataframe(pd.DataFrame(intelligence["weekly"]), hide_index=True, use_container_width=True)
    if intelligence.get("recommendations"):
        st.write({"Evidence-based topic recommendations": intelligence["recommendations"]})
    if intelligence.get("similar_posts") or intelligence.get("duplicate_posts"):
        st.write({"Similar posts": intelligence.get("similar_posts"),
                  "Exact content duplicates": intelligence.get("duplicate_posts")})
    publish_rows = fetch("/api/publish-records", (("limit", 100),)).get("items", [])
    for publish_row in publish_rows:
        linked_draft = fetch(f"/api/content-drafts/{publish_row['draft_id']}")
        if not linked_draft or linked_draft.get("error"):
            continue
        publish_row["selected_style"] = linked_draft.get("selected_style")
        publish_row["style"] = linked_draft.get("selected_style")
        for display_key in (
            "content_angle",
            "editorial_version",
            "selected_evidence_ids",
            "facts",
        ):
            linked_value = linked_draft.get(display_key)
            if linked_value is not None:
                publish_row[display_key] = linked_value
    st.write(
        {
            "published_today": publisher_health.get("published_today", 0),
            "publisher_queue_depth": publisher_health.get("publisher_queue_depth", 0),
            "publisher_active": publisher_health.get("publisher_active", False),
            "last_platform_post_id": publisher_health.get("last_platform_post_id"),
        }
    )
    st.write({"الحالة": "مفعّل" if publisher_health.get("enabled") else "معطّل", "الإعداد": "جاهز" if publisher_health.get("configured") else "غير مكتمل", "محاولات النشر": publisher_health.get("attempts", 0)})
    if publish_rows:
        st.caption(
            "أدخل أرقام الأداء يدويًا من إحصاءات المنصة. لا يجلب النظام المشاهدات أو التفاعلات تلقائيًا."
        )
        with_metrics = [row for row in publish_rows if row.get("status") == "published" and row.get("analytics")]
        if with_metrics:
            st.markdown("#### ما أنواع المنشورات التي تحقق وصولًا وتفاعلًا أفضل؟")
            st.caption(
                "المقارنة مبنية على المنشورات التي سُجلت لها أرقام يدويًا. "
                "معدل التفاعل = (الإعجابات + التعليقات + المشاركات) ÷ المشاهدات؛ "
                "راقب عدد العينات، لأن النتائج القليلة لا تحسم الأفضلية."
            )
            performance_tabs = st.tabs(["حسب صيغة المنشور", "حسب نوع الحدث", "حسب الأسلوب", "حسب الزاوية"])
            for tab, dimension, label in zip(
                performance_tabs,
                ("post_format", "event_type", "selected_style", "content_angle"),
                ("صيغة المنشور", "الحدث", "الأسلوب", "الزاوية"),
            ):
                with tab:
                    summary = summarize_content_performance(with_metrics, dimension)
                    if summary:
                        display_rows = [
                            {
                                label: item[dimension],
                                "منشورات مسجلة": item["published_posts"],
                                "منشورات لها مشاهدات": item["posts_with_views"],
                                "متوسط المشاهدات": item["average_views"],
                                "منشورات دخلت حساب التفاعل": item["interaction_posts"],
                                "معدل التفاعل %": item["interaction_rate_pct"],
                            }
                            for item in summary
                        ]
                        st.dataframe(pd.DataFrame(display_rows), hide_index=True, use_container_width=True)
                    else:
                        st.info("لا توجد بيانات أداء كافية لهذه المقارنة بعد.")
        latest_published = next(
            (row for row in publish_rows if row.get("status") == "published"), None
        )
        if latest_published:
            st.success(
                "آخر منشور ناجح: "
                f"{latest_published.get('headline') or latest_published.get('draft_id')}"
            )
            st.json(
                {
                    "content_angle": latest_published.get("content_angle"),
                    "style": latest_published.get("selected_style")
                    or latest_published.get("style"),
                    "editorial_version": latest_published.get("editorial_version"),
                    "selected_evidence": latest_published.get(
                        "selected_evidence_ids", []
                    ),
                    "facts": latest_published.get("facts", []),
                }
            )
        table_rows = []
        for row in publish_rows:
            analytics = row.get("analytics") or {}
            table_rows.append({
                "event_id": row.get("event_id"),
                "headline": row.get("headline"),
                "published_at": row.get("published_at"),
                "status": row.get("status"),
                "views": analytics.get("views"),
                "likes": analytics.get("likes"),
                "comments": analytics.get("comments"),
                "shares": analytics.get("shares"),
                "analytics_collected_at": analytics.get("collected_at"),
                "attempts": row.get("attempts"),
                "last_error": row.get("last_error"),
                "platform_post_id": row.get("platform_post_id"),
            })
        st.dataframe(pd.DataFrame(table_rows), hide_index=True, use_container_width=True)
        identity_response = fetch("/api/content-reviews/streamlit-identity")
        analytics_identity = identity_response.get("reviewer_identity", {})
        analytics_user = int(analytics_identity.get("user_id") or 0)
        analytics_chat = int(analytics_identity.get("context_id") or 0)
        if analytics_user and analytics_chat:
            for row in publish_rows:
                if row.get("status") != "published":
                    continue
                existing = row.get("analytics") or {}
                title = row.get("headline") or row.get("platform_post_id") or row["publish_id"]
                with st.expander(f"تسجيل أداء يدوي — {title}"):
                    with st.form(f"publish_analytics_{row['publish_id']}"):
                        metrics = st.columns(4)
                        views_value = metrics[0].number_input(
                            "المشاهدات", min_value=0, step=1,
                            value=existing.get("views"), placeholder="غير مقاسة",
                        )
                        likes_value = metrics[1].number_input(
                            "الإعجابات", min_value=0, step=1,
                            value=existing.get("likes"), placeholder="غير مقاسة",
                        )
                        comments_value = metrics[2].number_input(
                            "التعليقات", min_value=0, step=1,
                            value=existing.get("comments"), placeholder="غير مقاسة",
                        )
                        shares_value = metrics[3].number_input(
                            "المشاركات", min_value=0, step=1,
                            value=existing.get("shares"), placeholder="غير مقاسة",
                        )
                        submit_metrics = st.form_submit_button("حفظ أرقام الأداء")
                    if submit_metrics:
                        result = requests.put(
                            f"{API}/api/publish-records/{row['publish_id']}/analytics",
                            params={"user_id": analytics_user, "chat_id": analytics_chat},
                            json={
                                "views": int(views_value) if views_value is not None else None,
                                "likes": int(likes_value) if likes_value is not None else None,
                                "comments": int(comments_value) if comments_value is not None else None,
                                "shares": int(shares_value) if shares_value is not None else None,
                                "collected_at": datetime.now(UTC).isoformat(),
                            },
                            timeout=20,
                        )
                        try:
                            result.raise_for_status()
                            st.success("تم حفظ أرقام الأداء وربطها بالمنشور.")
                            st.rerun()
                        except requests.RequestException as exc:
                            error = safe_api_error(
                                exc,
                                f"/api/publish-records/{row['publish_id']}/analytics",
                                (("user_id", analytics_user), ("chat_id", analytics_chat)),
                            )
                            st.error(error["detail"])
        else:
            st.info("تسجيل الأداء متاح للمشغّل المصرّح له فقط.")
        blocked_rows = [row for row in publish_rows if row.get("last_error")]
        if blocked_rows:
            st.caption("Blocked candidates and safe reasons")
            st.dataframe(
                pd.DataFrame(blocked_rows)[
                    ["draft_id", "event_id", "status", "last_error"]
                ],
                hide_index=True,
                use_container_width=True,
            )
    else:
        st.info("لا توجد عمليات نشر محفوظة.")

with tab_content_reviews:
    st.subheader("مراجعة المنشورات")
    st.caption("الاعتماد يعني جاهزية للمرحلة القادمة فقط؛ لا يتم النشر في Binance Square.")
    review_health = fetch("/api/content-reviews/health")
    review_stats = fetch("/api/content-reviews/stats")
    review_rows = fetch("/api/content-reviews", (("limit", 100),)).get("items", [])
    draft_review_rows = fetch("/api/content-drafts", (("limit", 100),)).get("items", [])
    st.write({"Telegram": "متصل" if review_health.get("telegram_connected") else "معطّل أو غير متصل", "Polling": review_health.get("polling_instance_count", 0), "الإشعارات": review_health.get("notifications_sent", 0), "Callbacks مرفوضة": review_health.get("callbacks_rejected", 0), "آخر خطأ": review_health.get("last_error")})
    st.json({"معلقة": review_stats.get("pending", 0), "معتمدة": review_stats.get("approved", 0), "مرفوضة": review_stats.get("rejected", 0), "منتهية": review_stats.get("expired", 0), "مؤجلة": review_stats.get("deferred", 0)})
    show_review_table = False
    if show_review_table and review_rows:
        visible = []
        for row in review_rows:
            user = str(row.get("reviewer_user_id") or "")
            visible.append({"review_id": row.get("review_id"), "draft_id": row.get("draft_id"), "status": row.get("review_status"), "decision": row.get("decision"), "reason": row.get("decision_reason"), "reviewer": ("***" + user[-3:]) if user else "—", "created_at": row.get("created_at"), "reviewed_at": row.get("reviewed_at"), "expires_at": row.get("expires_at")})
        st.dataframe(pd.DataFrame(visible), hide_index=True, use_container_width=True)
    else:
        st.info("لا توجد مراجعات محفوظة. يتطلب Telegram Token وقائمتي سماح صريحتين.")
    st.markdown("#### مراجعة محلية عبر نفس خدمة الاعتماد")
    reviewer_identity = fetch("/api/content-reviews/streamlit-identity")
    identity = reviewer_identity.get("reviewer_identity", {})
    reviewer_user = int(identity.get("user_id") or 0)
    reviewer_chat = int(identity.get("context_id") or 0)
    with st.expander("Debug هوية المراجع", expanded=False):
        st.json(
            {
                "reviewer identity": identity,
                "reviewer source": reviewer_identity.get("reviewer_source"),
                "authorized": reviewer_identity.get("authorized", False),
                "rejection reason": reviewer_identity.get("rejection_reason"),
            }
        )
    active_reviews = [
        row
        for row in review_rows
        if row.get("review_status") in {"pending", "viewed", "deferred"}
    ]
    style_names = {
        "PROFESSIONAL_ANALYTICAL": "احترافية",
        "NEUTRAL_MARKET_UPDATE": "احترافية",
        "ENGAGING": "جذابة",
        "STORYTELLING": "جذابة",
        "PROFESSIONAL_HUMOR": "كوميدية",
        "EDUCATIONAL_SATIRE": "كوميدية",
    }
    params = {"user_id": int(reviewer_user), "chat_id": int(reviewer_chat)}
    if not active_reviews:
        st.info("لا توجد مسودات نشطة جاهزة للمراجعة حاليًا.")
    for index, review in enumerate(active_reviews):
        draft = fetch(f"/api/content-drafts/{review['draft_id']}")
        if not draft or draft.get("error"):
            continue
        style = style_names.get(draft.get("selected_style"), draft.get("selected_style", "—"))
        headline = draft.get("headline", "")
        hashtags = draft.get("hashtags", [])
        full_text = draft.get("final_rendered_text") or draft.get("full_text", "")
        body = full_text
        if headline and body.startswith(headline):
            body = body[len(headline):].lstrip()
        tag_line = " ".join(hashtags)
        if tag_line and body.endswith(tag_line):
            body = body[: -len(tag_line)].rstrip()
        with st.container(border=True):
            st.markdown(f"### {headline}")
            expires_at = datetime.fromisoformat(review["expires_at"])
            remaining = max(0, int((expires_at - datetime.now(UTC)).total_seconds()))
            st.caption(f"متبقي {remaining // 60:02d}:{remaining % 60:02d} قبل انتهاء صلاحية المسودة")
            if remaining < 60:
                st.warning("المسودة قاربت على انتهاء الصلاحية؛ أنشئ نسخة حديثة بدل الاعتماد.")
                if st.button("إنشاء نسخة حديثة", key=f"fresh_review_{review['draft_id']}"):
                    result = write_json(
                        "POST", f"/api/content-drafts/{review['draft_id']}/regenerate-fresh",
                        operator_params,
                    )
                    if result:
                        st.success(f"تم إنشاء {result.get('draft_id')}")
                        st.rerun()
            c1, c2, c3 = st.columns(3)
            c1.metric("نوع الأسلوب", style)
            c2.metric("جودة المسودة", f"{draft.get('quality_score', 0):.1f}%")
            c3.metric("الحالة", draft.get("status", "—"))
            chart_artifact = (draft.get("metadata") or {}).get("chart_studio")
            if chart_artifact and chart_artifact.get("image_url"):
                try:
                    chart_image = api_session().get(API + chart_artifact["image_url"], timeout=(2, 20))
                    chart_image.raise_for_status()
                    st.image(chart_image.content, caption="مرفق الشارت الذي بُنيت عليه المسودة", use_container_width=True)
                except requests.RequestException as exc:
                    st.warning(safe_api_error(exc, chart_artifact["image_url"], ())['detail'])
            st.markdown("**النص الكامل**")
            st.write(full_text)
            st.markdown(f"**الهاشتاقات:** {tag_line or '—'}")
            st.markdown("**الحقائق المستخدمة**")
            for fact in draft.get("facts", []):
                st.write(f"- {fact.get('fact_type', 'حقيقة')}: {fact.get('display_value', '—')}")
            with st.form(f"draft_editor_{index}"):
                edited_headline = st.text_input(
                    "العنوان", value=headline, key=f"headline_{index}"
                )
                edited_body = st.text_area(
                    "النص الكامل", value=body, height=320, key=f"body_{index}"
                )
                edited_tags = st.text_input(
                    "الهاشتاقات", value=tag_line, key=f"tags_{index}"
                )
                save_col, preview_col, approve_col = st.columns(3)
                save = save_col.form_submit_button("حفظ التعديلات", use_container_width=True)
                preview = preview_col.form_submit_button("معاينة الشكل النهائي", use_container_width=True)
                approve = approve_col.form_submit_button("اعتماد", use_container_width=True)
                parsed_tags = [tag for tag in edited_tags.split() if tag]
                final_text = "\n\n".join(
                    part
                    for part in (edited_headline.strip(), edited_body.strip(), " ".join(parsed_tags))
                    if part
                )
                if preview:
                    st.markdown("#### المعاينة النهائية")
                    st.write(final_text)
                if save:
                    result = post_json(
                        f"/api/content-drafts/{review['draft_id']}/streamlit-editor",
                        params,
                        {
                            "headline": edited_headline,
                            "body": edited_body,
                            "hashtags": parsed_tags,
                            "draft_version": review.get("draft_version"),
                            "final_rendered_hash": draft.get("final_rendered_hash"),
                        },
                    )
                    if result:
                        st.success(result.get("message", "تم حفظ التعديلات."))
                        st.rerun()
                if approve:
                    saved = post_json(
                        f"/api/content-drafts/{review['draft_id']}/streamlit-editor",
                        params,
                        {
                            "headline": edited_headline,
                            "body": edited_body,
                            "hashtags": parsed_tags,
                            "draft_version": review.get("draft_version"),
                            "final_rendered_hash": draft.get("final_rendered_hash"),
                        },
                    )
                    if saved:
                        result = post_action(
                            f"/api/content-drafts/{review['draft_id']}/streamlit-review/approve",
                            params,
                        )
                        if result:
                            st.success(result.get("message", "تم تنفيذ الاعتماد."))
                            st.rerun()
    eligible_drafts = []
    if eligible_drafts:
        local_draft = st.selectbox("المسودة", [row["draft_id"] for row in eligible_drafts], key="local_review_draft")
        params = {"user_id": int(reviewer_user), "chat_id": int(reviewer_chat)}
        cols = st.columns(6)
        actions = [("اعتماد", "approve"), ("رفض", "reject"), ("إعادة كتابة", "rewrite"), ("اختيار Preferred", "preferred"), ("عرض الأدلة", "evidence"), ("عرض الحقائق", "facts")]
        for column, (label, action) in zip(cols, actions, strict=True):
            if column.button(label, key=f"streamlit_review_{action}"):
                result = post_action(f"/api/content-drafts/{local_draft}/streamlit-review/{action}", params)
                if result:
                    st.session_state["local_review_result"] = result
                    st.success(result.get("message", "تم تنفيذ الإجراء عبر Review Service."))
                    st.rerun()
        if st.session_state.get("local_review_result"):
            st.json(st.session_state["local_review_result"])

with tab_content_drafts:
    st.subheader("مسودات المنشورات")
    st.caption("معاينة داخلية فقط — لا نشر ولا إرسال إلى Telegram أو Binance Square.")
    writer_health = fetch("/api/content-writer/health")
    page_col, size_col = st.columns(2)
    draft_page = page_col.number_input("الصفحة", min_value=1, value=1, step=1)
    draft_page_size = size_col.selectbox("حجم الصفحة", [25, 50, 100], index=1)
    draft_rows = fetch(
        "/api/content-drafts",
        (("limit", draft_page_size), ("offset", (draft_page - 1) * draft_page_size)),
    ).get("items", [])
    st.write({"الحالة": "مفعّل" if writer_health.get("enabled") else "معطّل", "المزوّد": writer_health.get("provider"), "المسودات": writer_health.get("drafts_generated", 0)})
    if draft_rows:
        draft_columns = ["symbol", "market", "event_type", "selected_style", "length", "quality_score", "factual_score", "readability_score", "engagement_score", "humor_level", "status", "generated_at", "age_at_generation"]
        st.dataframe(pd.DataFrame(draft_rows)[draft_columns], hide_index=True, use_container_width=True)
        selected_draft = st.selectbox("فتح مسودة", [row["draft_id"] for row in draft_rows])
        draft_detail = fetch(f"/api/content-drafts/{selected_draft}")
        chart_artifact = (draft_detail.get("metadata") or {}).get("chart_studio")
        if chart_artifact and chart_artifact.get("image_url"):
            try:
                chart_image = api_session().get(API + chart_artifact["image_url"], timeout=(2, 20))
                chart_image.raise_for_status()
                st.image(chart_image.content, caption="الشارت المرتبط بمسودة المراجعة", use_container_width=True)
                st.download_button(
                    "تحميل شارت المسودة PNG", chart_image.content,
                    file_name=f"{draft_detail.get('symbol', 'chart')}_{chart_artifact.get('interval', '1h')}.png",
                    mime="image/png", key=f"draft_chart_{selected_draft}",
                )
            except requests.RequestException as exc:
                st.warning(safe_api_error(exc, chart_artifact["image_url"], ())['detail'])
        final_text = draft_detail.get("final_rendered_text") or draft_detail.get(
            "full_text", ""
        )
        st.text_area("النص التحريري النهائي", final_text, height=300)
        st.json(
            {
                "زاوية المحتوى": draft_detail.get("content_angle"),
                "الأدلة المختارة": draft_detail.get("selected_evidence_ids", []),
                "الأسلوب": draft_detail.get("selected_style"),
                "درجة التشابه": draft_detail.get("similarity_score"),
                "استخدام الفكاهة": draft_detail.get("humor_used", False),
                "نتيجة Unicode": draft_detail.get("final_unicode_check", False),
                "سبب الحالة": draft_detail.get("rejection_reasons", []),
                "الحقائق": draft_detail.get("facts", []),
                "الجودة": draft_detail.get("quality_breakdown", {}),
                "Editorial Version": draft_detail.get("editorial_version"),
            }
        )
        with st.expander("مقارنة النص الخام بالنص التحريري", expanded=False):
            st.write({"الخام": draft_detail.get("full_text", ""), "النهائي": final_text})
        if draft_detail.get("status") == "accepted" and st.button(
            "إرسال للمراجعة", key=f"queue_review_{selected_draft}"
        ):
            queued = post_action(
                f"/api/content-drafts/{selected_draft}/queue-for-review", operator_params
            )
            if queued:
                st.success("تم إرسال المسودة إلى Review Queue الرسمية.")
                st.rerun()
    else:
        st.info("لا توجد مسودات بعد.")

with tab_content_events:
    st.subheader("أحداث تستحق النشر")
    st.caption("نتائج وصفية قابلة للمراجعة من المرحلة 3.1 فقط؛ ليست توصيات تداول.")
    content_health = fetch("/api/content-events/health")
    content_rows = fetch("/api/content-events", (("limit", 100),)).get("items", [])
    st.write({"حالة المحرك": "مفعّل" if content_health.get("enabled") else "معطّل",
              "آخر فحص": content_health.get("last_scan_at"), "مدة الفحص (ms)": content_health.get("scan_duration_ms")})
    if content_rows:
        columns = {"symbol": "العملة", "market": "السوق", "event_type": "نوع الحدث",
                   "direction": "اتجاه الحدث", "event_score": "قوة الحدث", "confidence_score": "الثقة",
                   "data_completeness": "اكتمال البيانات", "supporting_evidence_count": "الأدلة الداعمة",
                   "conflicting_evidence_count": "الأدلة المتعارضة", "freshness_status": "الحداثة",
                   "severity": "الشدة", "status": "الحالة", "detected_at": "وقت الاكتشاف"}
        st.dataframe(pd.DataFrame(content_rows)[list(columns)].rename(columns=columns), hide_index=True, use_container_width=True)
        selected = st.selectbox("فتح حزمة الأدلة", [row["event_id"] for row in content_rows])
        if selected:
            detail = fetch(f"/api/content-events/{selected}")
            st.write(detail.get("summary_hint"))
            st.json({"سبب الحالة": detail.get("readiness_status"), "Calculation Version": detail.get("calculation_version")})
            st.dataframe(pd.DataFrame(detail.get("evidence", [])), hide_index=True, use_container_width=True)
    else:
        st.info("لا توجد أحداث محفوظة حتى الآن، أو لم تحقق المرشحات بوابات القبول.")

with tab_home:
    st.subheader("ماذا يحدث في السوق الآن؟")
    top = fetch(
        "/market/overview",
        (("limit", 100), ("offset", 0), ("sort_by", "monitoring_score"), ("sort_order", "desc")),
    )
    raw_top = top.get("items", [])
    rising = sum((row.get("price_change_pct") or 0) > 0 for row in raw_top)
    falling = sum((row.get("price_change_pct") or 0) < 0 for row in raw_top)
    highly_active = sum((row.get("monitoring_score") or 0) >= 60 for row in raw_top)
    ready_flow = [
        row for row in raw_top if row.get("trade_rate_ready") and data_age_seconds(row) is not None
    ]
    strongest_buy = max(ready_flow, key=lambda x: x.get("delta") or 0, default={})
    strongest_sell = min(ready_flow, key=lambda x: x.get("delta") or 0, default={})
    anomalous = max(raw_top, key=lambda x: abs(x.get("volume_zscore") or 0), default={})
    render_summary_cards(
        [
            SummaryCard("عملات صاعدة", str(rising), "ضمن النتائج المئة الأعلى نشاطًا.", tone="good"),
            SummaryCard(
                "عملات هابطة", str(falling), "ضمن النتائج المئة الأعلى نشاطًا.", tone="warning"
            ),
            SummaryCard("عالية النشاط", str(highly_active), "درجة نشاط 60 أو أكثر."),
            SummaryCard(
                "أقوى ضغط شراء",
                str(strongest_buy.get("symbol", "غير متاح")),
                "لا يظهر إلا عند اكتمال نافذة Trade Flow.",
                tone="good",
                ltr_value=bool(strongest_buy.get("symbol")),
            ),
            SummaryCard(
                "أقوى ضغط بيع",
                str(strongest_sell.get("symbol", "غير متاح")),
                "لا يظهر إلا عند اكتمال نافذة Trade Flow.",
                tone="warning",
                ltr_value=bool(strongest_sell.get("symbol")),
            ),
            SummaryCard(
                "أعلى حجم غير معتاد",
                str(anomalous.get("symbol", "غير متاح")),
                "حسب أعلى قيمة مطلقة متاحة لـVolume Z-score.",
                ltr_value=bool(anomalous.get("symbol")),
            ),
        ]
    )
    st.markdown(
        '<div class="notice">ℹ️ أعلى نشاط تعني أن الحركة تستحق المراقبة، '
        "ولا تعني أنها أفضل فرصة تداول أو أنها ستصعد.</div>",
        unsafe_allow_html=True,
    )

    if raw_top:
        sections = {
            "أعلى نشاط": sorted(
                raw_top, key=lambda r: r.get("monitoring_score") or -1, reverse=True
            )[:5],
            "أقوى صعود": sorted(
                raw_top, key=lambda r: r.get("price_change_pct") or -999, reverse=True
            )[:5],
            "أقوى هبوط": sorted(raw_top, key=lambda r: r.get("price_change_pct") or 999)[:5],
            "أفضل سيولة": sorted(
                [r for r in raw_top if r.get("spread_bps") is not None],
                key=lambda r: r["spread_bps"],
            )[:5],
            "أعلى مخاطرة": sorted(
                raw_top,
                key=lambda r: ("منخفض", "متوسط", "مرتفع", "شديد").index(
                    caution_level(
                        r,
                        websocket_live,
                        (data_age_seconds(r) or 10**9) <= 30,
                    )
                ),
                reverse=True,
            )[:5],
        }
        cols = st.columns(5)
        for column, (title, rows) in zip(cols, sections.items(), strict=True):
            with column:
                st.markdown(f"**{title}**")
                for row in rows:
                    view = present_row(row, websocket_live)
                    st.markdown(f"`{view['العملة']}` — {view['حالة السوق']}")
    else:
        st.info("لا توجد بيانات سوق صالحة للعرض حاليًا.")

with tab_market:
    st.subheader("جدول السوق الكامل")
    filters = st.columns(4)
    search = filters[0].text_input(
        "بحث باسم العملة", placeholder="BTCUSDT", key="market_search"
    )
    market_filter = filters[1].selectbox(
        "نوع السوق", ["الكل", "فوري", "عقود"], key="market_type_filter"
    )
    tier_filter = filters[2].selectbox(
        "مستوى المراقبة",
        ["الكل", "مراقبة أساسية", "تحليل عميق", "تحليل متقدم"],
        key="monitoring_tier_filter",
    )
    page_size = filters[3].selectbox(
        "عدد الصفوف", [25, 50, 100, 200], index=1, key="market_page_size"
    )
    filters2 = st.columns(5)
    direction_filter = filters2[0].selectbox(
        "اتجاه الحركة",
        ["الكل", "صاعد", "هابط", "جانبي"],
        key="direction_filter",
    )
    activity_filter = filters2[1].selectbox(
        "مستوى النشاط",
        ["الكل", "نشاط مرتفع جدًا", "نشاط مرتفع", "نشاط متوسط", "نشاط ضعيف", "نشاط منخفض جدًا"],
        key="activity_filter",
    )
    caution_filter = filters2[2].selectbox(
        "مستوى الحذر",
        ["الكل", "منخفض", "متوسط", "مرتفع", "شديد"],
        key="caution_filter",
    )
    sort_labels = {
        "درجة النشاط": "monitoring_score",
        "تغير السعر": "price_change_pct",
        "حجم التداول": "quote_volume",
        "السيولة": "spread_bps",
        "السعر": "price",
        "الترتيب": "rank",
    }
    sort_label = filters2[3].selectbox(
        "ترتيب حسب", list(sort_labels), key="market_sort_label"
    )
    sort_order = filters2[4].selectbox(
        "اتجاه الترتيب", ["تنازلي", "تصاعدي"], key="market_sort_order"
    )
    page = st.number_input(
        "رقم الصفحة", min_value=1, value=1, step=1, key="market_page"
    )
    params: list[tuple[str, Any]] = [
        ("limit", page_size),
        ("offset", (page - 1) * page_size),
        ("sort_by", sort_labels[sort_label]),
        ("sort_order", "desc" if sort_order == "تنازلي" else "asc"),
        ("search", search),
    ]
    if market_filter != "الكل":
        params.append(("market_type", "spot" if market_filter == "فوري" else "futures"))
    tier_values = {
        "مراقبة أساسية": "light",
        "تحليل عميق": "deep",
        "تحليل متقدم": "advanced",
    }
    if tier_filter != "الكل":
        params.append(("tier", tier_values[tier_filter]))
    overview = fetch("/market/overview", tuple(params))
    views = [present_row(row, websocket_live) for row in overview.get("items", [])]
    if direction_filter != "الكل":
        token = {"صاعد": "صعود", "هابط": "هبوط", "جانبي": "طبيعي"}[direction_filter]
        views = [row for row in views if token in row["حالة السوق"]]
    if activity_filter != "الكل":
        views = [row for row in views if activity_filter in row["النشاط"]]
    if caution_filter != "الكل":
        views = [row for row in views if row["مستوى الحذر"] == caution_filter]
    if views:
        simple_columns = [
            "العملة",
            "نوع السوق",
            "السعر",
            "اتجاه 24 ساعة",
            "النشاط",
            "ضغط السوق",
            "مستوى الحذر",
            "آخر تحديث",
        ]
        st.caption(
            f"إجمالي النتائج المطابقة على الخادم: {overview.get('count', 0):,}. "
            "الفلاتر التفسيرية تطبق على الصفحة الحالية."
        )
        st.dataframe(
            sanitize_dataframe(
                pd.DataFrame([{key: row[key] for key in simple_columns} for row in views])
            ),
            use_container_width=True,
            hide_index=True,
            height=min(800, 80 + len(views) * 35),
        )
        selected_market = st.selectbox(
            "تفاصيل صف السوق",
            options=range(len(views)),
            format_func=lambda index: f"{views[index]['العملة']} — {views[index]['نوع السوق']}",
        )
        with st.expander("عرض جميع تفاصيل العملة والسوق المحددين"):
            selected_view = views[selected_market]
            for label, value in selected_view.items():
                if not label.startswith("_"):
                    st.write(f"{label}: {value}")
        if advanced_mode:
            st.markdown("#### القيم التقنية الخام")
            st.dataframe(
                sanitize_dataframe(pd.DataFrame([raw_arabic(row["_raw"]) for row in views])),
                use_container_width=True,
                hide_index=True,
            )
    else:
        st.info("لا توجد نتائج مطابقة أو أن بيانات السوق لم تصل بعد.")

with tab_liquidity:
    st.subheader("السيولة وبنية السوق")
    diagnostics = fetch("/diagnostics/orderbooks")
    cards = st.columns(5)
    cards[0].metric("الكتب المطلوبة", diagnostics.get("requested", 0))
    cards[1].metric("الكتب المتزامنة", diagnostics.get("synchronized", 0))
    cards[2].metric("إعادة المزامنة", diagnostics.get("resync_count", 0))
    cards[3].metric("فجوات التسلسل", diagnostics.get("sequence_gaps", 0))
    cards[4].metric(
        "آخر رسالة عمق",
        format_age(data_age_seconds({"last_update": diagnostics.get("last_depth_message")})),
    )
    books = diagnostics.get("books", [])
    if books:
        st.dataframe(
            sanitize_dataframe(
                pd.DataFrame(
                    [
                        {
                            "العملة": row.get("symbol", "غير متاح"),
                            "السوق": translate_value(row.get("market_type")),
                            "حالة دفتر الأوامر": {
                                "synchronized": "متزامن",
                                "buffering": "يجمع التحديثات",
                                "resyncing": "دفتر الأوامر يعاد تزامنه",
                                "stale": "بيانات متأخرة",
                                "unavailable": "غير متاح",
                                "initializing": "يبدأ",
                            }.get(row.get("status"), "غير متاح"),
                            "آخر Update ID": row.get("last_update_id") or "غير متاح",
                            "العمر بالثواني": row.get("age_seconds") or "غير متاح",
                            "فجوات": row.get("sequence_gaps", 0),
                        }
                        for row in books
                    ]
                )
            ),
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.info("الكتب المتقدمة تبدأ بعد اختيار رموز Advanced Tier.")
    st.caption(
        "الجدران المعروضة جدران سيولة محتملة مبنية على حجم نسبي وأدلة كمية؛ "
        "لا تثبت تلاعبًا أو Spoofing."
    )

    liquidity_health = fetch("/diagnostics/liquidity")
    health_cards = st.columns(5)
    health_cards[0].metric(
        "حالة بيانات السيولة",
        liquidity_health_label(liquidity_health.get("liquidity_engine_status")),
    )
    health_cards[1].metric("الجدران النشطة", liquidity_health.get("active_walls", 0))
    health_cards[2].metric("النتائج المتأخرة", liquidity_health.get("stale_walls", 0))
    health_cards[3].metric("مناطق السيولة المنخفضة", liquidity_health.get("vacuum_count", 0))
    health_cards[4].metric("طابور تحليل السيولة", liquidity_health.get("liquidity_queue_size", 0))
    wall_rows = fetch(
        "/liquidity/rankings/walls",
        (("active_only", "true"), ("min_confidence", 60), ("limit", 20)),
    ).get("items", [])
    withdrawal_rows = fetch("/liquidity/rankings/withdrawals", (("limit", 20),)).get("items", [])
    vacuum_rows = fetch(
        "/liquidity/rankings/vacuums",
        (("min_confidence", 60), ("limit", 20)),
    ).get("items", [])
    show_stable_liquidity = st.checkbox(
        "إظهار أزواج العملات المستقرة مقابل USDT",
        value=False,
        help="تظل بيانات هذه الأزواج محفوظة؛ يؤثر الخيار في ترتيب العرض فقط.",
    )
    if not show_stable_liquidity:
        wall_rows = without_stable_pairs(wall_rows)
        withdrawal_rows = without_stable_pairs(withdrawal_rows)
        vacuum_rows = without_stable_pairs(vacuum_rows)

    above = next((row for row in vacuum_rows if row.get("direction") == "above"), None)
    below = next((row for row in vacuum_rows if row.get("direction") == "below"), None)
    bid_wall = next((row for row in wall_rows if row.get("side") == "bid"), None)
    ask_wall = next((row for row in wall_rows if row.get("side") == "ask"), None)
    largest_withdrawal = withdrawal_rows[0] if withdrawal_rows else None

    def liquidity_card(
        title: str,
        row: dict[str, Any] | None,
        description: str,
        *,
        tone: CardTone = "info",
    ) -> SummaryCard:
        symbol = str((row or {}).get("symbol") or "غير متاح")
        market = MARKET_LABELS.get(str((row or {}).get("market_type")), "السوق غير متاح")
        return SummaryCard(
            title=title,
            value=symbol,
            meta=market,
            description=description,
            tone=tone,
            ltr_value=symbol != "غير متاح",
        )

    render_summary_cards(
        [
            SummaryCard(
                title="حالة محرك السيولة",
                value=liquidity_health_label(liquidity_health.get("liquidity_engine_status")),
                description="حالة استقبال وتحليل بيانات السيولة الحالية.",
                tone=(
                    "good"
                    if liquidity_health.get("liquidity_engine_status") == "healthy"
                    else "warning"
                ),
            ),
            SummaryCard(
                title="عدد النتائج الحديثة",
                value=str(len(wall_rows) + len(vacuum_rows) + len(withdrawal_rows)),
                description="إجمالي المناطق والجدران وعمليات السحب المعروضة.",
                tone="info",
            ),
            liquidity_card(
                "أقوى منطقة أعلى السعر",
                above,
                "منطقة سيولة منخفضة أعلى السعر.",
                tone="warning",
            ),
            liquidity_card(
                "أقوى منطقة أسفل السعر",
                below,
                "منطقة سيولة منخفضة أسفل السعر.",
                tone="warning",
            ),
            liquidity_card(
                "أقوى جدار شراء محتمل",
                bid_wall,
                "جدار شراء محتمل ضمن السيولة الظاهرة.",
                tone="good",
            ),
            liquidity_card(
                "أقوى جدار بيع محتمل",
                ask_wall,
                "جدار بيع محتمل ضمن السيولة الظاهرة.",
                tone="warning",
            ),
            liquidity_card(
                "أكبر سحب سيولة محتمل",
                largest_withdrawal,
                "أكبر تغير مرصود في سيولة جدار متابع.",
                tone="muted",
            ),
        ]
    )
    st.info(
        "عرض المنطقة هو عرضها كنسبة من السعر. السيولة التقديرية لعبور المنطقة "
        "تصف حجم السيولة المرصودة اللازم لاجتيازها. درجة المنطقة مقارنة نسبية "
        "وليست احتمالًا لحدوث حركة، والمنطقة ليست هدفًا سعريًا مؤكدًا."
    )
    with st.expander("كيف أقرأ النتائج؟"):
        st.write(
            "القيم المالية مختصرة في الوضع المبسط لتسهيل القراءة، بينما يعرض "
            "الوضع المتقدم الرقم الخام الكامل والمعرفات التقنية. عرض المنطقة "
            "نسبة من السعر، وقوة المنطقة درجة مقارنة وليست احتمالًا لحدوث حركة."
        )
    bid_rows = [row for row in wall_rows if row.get("side") == "bid"]
    ask_rows = [row for row in wall_rows if row.get("side") == "ask"]
    render_result_section(
        "جدران الشراء المحتملة",
        "سيولة شراء ظاهرة أسفل السعر؛ هي وصف لدفتر الأوامر وليست ضمانًا للارتداد.",
        bid_rows,
        kind="wall",
        key="bid_walls",
        empty_message="لا توجد جدران شراء محتملة تستوفي جودة البيانات حاليًا.",
        advanced_mode=advanced_mode,
    )
    render_result_section(
        "جدران البيع المحتملة",
        "سيولة بيع ظاهرة أعلى السعر؛ هي وصف لدفتر الأوامر وليست هدفًا سعريًا.",
        ask_rows,
        kind="wall",
        key="ask_walls",
        empty_message="لا توجد جدران بيع محتملة تستوفي جودة البيانات حاليًا.",
        advanced_mode=advanced_mode,
    )
    render_result_section(
        "عمليات سحب السيولة المحتملة",
        "تغيرات مرصودة في جدران متابَعة، ولا تثبت تلاعبًا مؤكدًا.",
        withdrawal_rows,
        kind="wall",
        key="withdrawals",
        empty_message="لم تُرصد عمليات سحب سيولة محتملة موثوقة حاليًا.",
        advanced_mode=advanced_mode,
    )
    render_result_section(
        "مناطق السيولة المنخفضة",
        "مناطق تقل فيها السيولة مقارنة بجوارها وقد يكون عبورها أسرع نسبيًا.",
        vacuum_rows,
        kind="vacuum",
        key="vacuums",
        empty_message="لم تظهر منطقة سيولة منخفضة تستوفي شروط العينات حاليًا.",
        advanced_mode=advanced_mode,
    )

with tab_phase23:
    st.subheader("الصفقات الكبيرة والمشتقات")
    st.caption("تحليل وصفي لبيانات Binance العامة. لا يتضمن نقاط دخول أو أهدافًا أو تنفيذ صفقات.")
    large_trade_rows = fetch("/large-trades", (("limit", 50),)).get("items", [])
    cluster_rows_raw = fetch("/trade-clusters", (("limit", 50),)).get("items", [])
    cluster_rows = (
        cluster_rows_raw
        if advanced_mode
        else deduplicate_cluster_rows(cluster_rows_raw)
    )
    liquidation_rows = fetch("/liquidations", (("limit", 50),)).get("items", [])
    derivatives_rows = fetch("/derivatives/rankings/oi-change", (("limit", 50),)).get("items", [])
    phase23_health = fetch("/diagnostics/large-trades")
    liquidation_health = fetch("/diagnostics/liquidations")
    derivatives_health = fetch("/diagnostics/derivatives")
    render_summary_cards(
        [
            SummaryCard(
                "حالة الصفقات الكبيرة",
                {
                    "healthy": "سليمة",
                    "starting": "تجمع العينات",
                }.get(phase23_health.get("status"), "غير متاحة"),
                "يعتمد التصنيف على Baseline ديناميكي لكل رمز وسوق.",
                tone="good" if phase23_health.get("status") == "healthy" else "warning",
            ),
            SummaryCard(
                "Baselines الجاهزة",
                str(phase23_health.get("baselines_ready", 0)),
                "عدد الرموز التي اكتملت عيناتها الدنيا.",
            ),
            SummaryCard(
                "أحداث التصفية الحديثة",
                str(liquidation_health.get("events_retained", 0)),
                "عدم وجود حدث حديث لا يعني أن stream متوقف.",
            ),
            SummaryCard(
                "رموز OI المتابعة",
                str(derivatives_health.get("oi_symbols_tracked", 0)),
                "تُتابع وفق طبقات المراقبة وحدود REST.",
            ),
        ]
    )

    def phase23_section(
        title: str,
        explanation: str,
        rows: list[dict[str, Any]],
        renderer: Any,
        key: str,
    ) -> None:
        st.markdown(f"### {title}")
        st.caption(explanation)
        if not rows:
            st.info("لا توجد أحداث حديثة مكتملة الجودة.")
            return
        show_all = st.checkbox(f"عرض المزيد ({len(rows)})", value=False, key=f"phase23_{key}")
        visible = rows if show_all else rows[:5]
        if advanced_mode:
            st.warning("هذا العرض تقني وقد يحتاج إلى تمرير أفقي.")
            st.dataframe(
                sanitize_dataframe(pd.DataFrame(visible)),
                hide_index=True,
                use_container_width=True,
            )
        else:
            render_detail_cards([renderer(row) for row in visible])
        with st.expander("عرض جميع التفاصيل"):
            for row in visible:
                if advanced_mode:
                    st.json(raw_arabic(row))
                else:
                    for field, value in raw_arabic(row).items():
                        if not str(field).lower().endswith("id"):
                            st.write(f"{field}: {value}")
                    st.divider()

    phase23_section(
        "الصفقات الكبيرة",
        "صفقات aggTrade فردية تجاوزت Baseline الرمز بعد اكتمال العينات.",
        large_trade_rows,
        large_trade_card,
        "large_trades",
    )
    phase23_section(
        "تجمعات الصفقات العدوانية",
        "تجمعات زمنية متقاربة في الجانب والقيمة؛ لا تشمل صفقات متفرقة.",
        cluster_rows,
        cluster_card,
        "clusters",
    )
    phase23_section(
        "التصفيات العامة",
        "أحداث forceOrder المنشورة لعقود USD-M؛ المصدر محدود ولا يضمن كل الأحداث.",
        liquidation_rows,
        liquidation_card,
        "liquidations",
    )
    phase23_section(
        "حالة المشتقات",
        "ربط وصفي متزامن للسعر وOI وCVD وFunding والتصفية.",
        derivatives_rows,
        derivatives_card,
        "derivatives",
    )

with tab_cross_market:
    st.subheader("مقارنة السوق الفوري وعقود USD-M")
    st.caption(
        "مقارنة وصفية مبنية على الأسعار والعوائد ووقت الحدث الرسمي من Binance."
    )
    cross_search = st.text_input(
        "بحث مباشر عن زوج",
        placeholder="BTCUSDT أو LTCUSDT أو QTUMUSDT",
        key="cross_market_search",
    ).strip().upper()
    cross_stats = fetch("/cross-market/stats")
    cross_states = fetch(
        "/cross-market/states",
        (
            ("limit", 100),
            ("offset", 0),
            ("sort_by", "evidence_score"),
            ("sort_order", "desc"),
            ("search", cross_search),
        ),
    ).get("items", [])
    render_summary_cards(
        [
            SummaryCard(
                "الأزواج المشتركة",
                format_pairs(cross_stats.get("comparable_pairs_total", 0)),
                "Spot وعقود دائمة لها الأصل وعملة التسعير نفسيهما.",
                tone="info",
            ),
            SummaryCard(
                "الجاهزة لحساب الفارق",
                format_pairs(cross_stats.get("basis_pairs_ready", 0)),
                "مصدرَا السعر حديثان واكتملت عينات فارق السعر.",
                tone="good",
            ),
            SummaryCard(
                "المؤهلة للتحليل العميق",
                format_pairs(cross_stats.get("lead_lag_eligible_pairs", 0)),
                "الأزواج المشتركة المؤهلة للتحليل العميق.",
                tone="info",
            ),
            SummaryCard(
                "الجاهزة لتحليل السبق والتأخر",
                format_pairs(cross_stats.get("lead_lag_pairs_ready", 0)),
                "استوفت العينات والتغطية والثبات واتساق النوافذ.",
                tone="good",
            ),
            SummaryCard(
                "تجمع عينات فارق السعر",
                format_pairs(cross_stats.get("basis_pairs_warming_up", 0)),
                "لم يكتمل خط الأساس بعد.",
                tone="warning",
            ),
            SummaryCard(
                "تجمع عينات السبق والتأخر",
                format_pairs(cross_stats.get("lead_lag_pairs_warming_up", 0)),
                "لا يظهر قائد قبل اكتمال شروط الجودة.",
                tone="warning",
            ),
            SummaryCard(
                "السبق غير حاسم",
                format_pairs(cross_stats.get("lead_lag_pairs_inconclusive", 0)),
                "التحسن أو الثبات لا يكفي لإعلان مرشح سبق.",
                tone="warning",
            ),
            SummaryCard(
                "انحرافات فارق السعر",
                format_pairs(cross_stats.get("unusual_basis", 0)),
                "انحراف وصفي عن baseline الديناميكي.",
                tone="warning",
            ),
            SummaryCard(
                "حالة المحرك",
                {
                    "running": "يعمل",
                    "warming_up": "يجمع العينات",
                    "discovering_pairs": "يكتشف الأزواج",
                }.get(cross_stats.get("engine_status"), "غير متاح"),
                (
                    f"Queue: {cross_stats.get('pending', 0)} — "
                    f"Drops: {cross_stats.get('dropped', 0)}"
                ),
                tone="good" if cross_stats.get("engine_status") == "running" else "warning",
            ),
        ]
    )
    st.info(
        "الارتباط الإحصائي لا يثبت السببية ولا يمثل توصية تداول. "
        "العلاوة أو الخصم وصف للفارق الحالي وليسا فرصة شراء أو بيع."
    )
    with st.expander("أسباب عدم الجاهزية"):
        st.write(
            f"فارق السعر — السوق الفوري متأخر: "
            f"{format_pairs(cross_stats.get('basis_pairs_stale_spot', 0))}، "
            f"العقود متأخرة: "
            f"{format_pairs(cross_stats.get('basis_pairs_stale_futures', 0))}، "
            f"اختلاف التوقيت: "
            f"{format_pairs(cross_stats.get('basis_pairs_timestamp_mismatch', 0))}."
        )
        st.write(
            f"تحليل السبق والتأخر — عينات غير كافية: "
            f"{format_pairs(cross_stats.get('lead_lag_pairs_rejected_samples', 0))}، "
            f"تغطية غير كافية: {cross_stats.get('lead_lag_pairs_rejected_coverage', 0)}، "
            f"ثبات غير كافٍ: {cross_stats.get('lead_lag_pairs_rejected_stability', 0)}."
        )
    if advanced_mode:
        st.markdown("### القيم الخام المتقدمة")
        st.dataframe(pd.DataFrame(cross_states), use_container_width=True, hide_index=True)
    elif cross_states:
        st.markdown("### نظرة مقارنة عامة")
        render_detail_cards([cross_market_card(row) for row in cross_states[:20]])
    else:
        st.warning("تجمع المرحلة 2.4 العينات المشتركة حاليًا؛ لا توجد نتائج جاهزة بعد.")

with tab_intelligence:
    readiness_labels = {
        "ready": "جاهز",
        "partial": "جزئي",
        "warming_up": "يجمع العينات",
        "stale": "متأخر",
        "unavailable": "غير متاح",
        "available": "متاح",
        "insufficient": "غير مكتمل",
    }
    st.subheader("تقرير العملة التعليمي")
    st.info(
        "هذا تقرير تعليمي مبني على بيانات السوق العامة. يساعدك على فهم الأدلة "
        "ولا يمثل توصية شراء أو بيع."
    )
    report_symbol = st.text_input(
        "ابحث عن العملة",
        value="BTCUSDT",
        key="intelligence_symbol",
        placeholder="BTCUSDT",
    ).strip().upper()
    report_market_label = st.selectbox(
        "نطاق التقرير",
        ("تقرير مشترك", "فوري", "عقود"),
        key="intelligence_market_label",
    )
    report_market = {
        "تقرير مشترك": "combined",
        "فوري": "spot",
        "عقود": "futures",
    }[report_market_label]
    if st.button("إنشاء التقرير الآن", key="generate_intelligence_report"):
        st.session_state.intelligence_report_requested = True

    @st.fragment(run_every=5 if st.session_state.live_update_enabled else None)
    def render_intelligence_report() -> None:
        if not st.session_state.get("intelligence_report_requested"):
            st.caption("اختر العملة ثم اضغط «إنشاء التقرير الآن».")
            return
        report = fetch(
            f"/intelligence/report/{report_symbol}",
            (("market_type", report_market), ("include_raw", advanced_mode)),
        )
        if not report or report.get("detail"):
            st.warning(report.get("detail", "تعذر إنشاء التقرير من البيانات الحية الحالية."))
            return
        st.caption(
            f"آخر تحديث للواجهة: {datetime.now().astimezone().strftime('%H:%M:%S')} — "
            f"جاهزية التقرير: {readiness_labels.get(report.get('overall_readiness'), 'غير متاح')}"
        )
        quality_value = report.get("data_quality")
        render_summary_cards(
            [
                SummaryCard("العملة", report.get("symbol", "غير متاح"), "رمز السوق كاملًا."),
                SummaryCard(
                    "اكتمال البيانات",
                    f"{report.get('data_completeness', 0):.1f}%",
                    "نسبة المصادر المتاحة، وليست درجة فرصة.",
                ),
                SummaryCard(
                    "جودة البيانات",
                    "غير محسوبة" if quality_value is None else f"{quality_value:.1f}%",
                    "حداثة المصادر وجودة عيناتها.",
                ),
                SummaryCard(
                    "الحالة الوصفية",
                    report.get("market_status", "غير حاسمة"),
                    "وصف تعليمي لا يصدر قرارًا.",
                ),
            ]
        )
        st.markdown("#### الملخص التنفيذي")
        st.write(report.get("executive_summary_ar") or report.get("market_status", "قراءة غير حاسمة."))
        with st.expander("لماذا ثبتت أو تغيرت نسبة الاكتمال؟", expanded=True):
            for explanation in report.get("completeness_explanation_ar", []):
                st.write(f"• {explanation}")
        evidence_buckets = (
            ("الأدلة المؤيدة", "supporting_evidence"),
            ("الأدلة المعارضة", "contradicting_evidence"),
            ("الأدلة المحايدة", "neutral_evidence"),
            ("البيانات الناقصة أو غير الجاهزة", "missing_evidence"),
        )
        all_evidence = [
            item for _, key in evidence_buckets for item in report.get(key, [])
        ]
        section_names = {
            "activity": "النشاط",
            "flow": "تدفق الصفقات",
            "large_trades": "الصفقات الكبيرة",
            "derivatives": "المشتقات",
            "liquidity": "السيولة ودفتر الأوامر",
            "spot_futures": "Spot مقابل Futures",
            "execution": "قابلية التنفيذ",
            "risks": "المخاطر",
        }
        for key, label in section_names.items():
            rows = [item for item in all_evidence if item.get("category") == key]
            with st.expander(label):
                if not rows:
                    section = report.get("sections", {}).get(key, {})
                    st.write(section.get("summary_ar") or "لا توجد بيانات صالحة لهذا القسم حاليًا.")
                for item in rows:
                    presented = present_evidence(item)
                    st.markdown(
                        f"**{presented['label']} — {presented['value']}**"
                    )
                    st.caption(
                        f"السوق: {presented['market']} | "
                        f"النافذة: {presented['window']} | "
                        f"عمر المصدر: {presented['age']} | "
                        f"عمر آخر حدث سوق: {presented['market_event_age']} | "
                        f"عمر نهاية النافذة: {presented['window_age']} | "
                        f"عمر الحساب: {presented['snapshot_age']} | "
                        f"الحداثة: {presented['freshness']} | "
                        f"الدورية المتوقعة: {presented['cadence']} | "
                        f"الجاهزية: {presented['readiness']}  \n"
                        f"{presented['engine_status']} — {presented['sample_status']} — "
                        f"{presented['reading_validity']}"
                    )
                    if item.get("metric_name") == "delta":
                        st.write(
                            f"حركة الدقيقة: {presented['move_significance']}  \n"
                            f"حد الضوضاء: {presented['noise_floor']} — "
                            f"{presented['noise_reason']}  \n"
                            f"Delta: {presented['delta_significance']}  \n"
                            f"العلاقة: {presented['relation']}"
                        )
                    st.write(presented["explanation"])
        for label, key in evidence_buckets:
            with st.expander(label):
                rows = report.get(key, [])
                if not rows:
                    st.write("لا توجد عناصر في هذه الفئة.")
                for item in rows:
                    presented = present_evidence(item)
                    st.write(
                        f"• {presented['label']}: {presented['value']} — "
                        f"{presented['explanation']}"
                    )
        with st.expander("الدرجات التعليمية المستقلة"):
            for score in report.get("scores", []):
                quality = score.get("quality")
                st.write(f"**{score.get('label_ar')}**")
                st.write(
                    f"التغطية: {score.get('coverage', 0):.0f}%  \n"
                    f"جودة المصادر: "
                    f"{'غير محسوبة' if quality is None else f'{quality:.1f}%'}  \n"
                    f"توافق الأدلة: {score.get('evidence_alignment', 'غير محسوب')}  \n"
                    f"قوة الحالة المرصودة: "
                    f"{score.get('observed_strength_label_ar', 'غير محسوبة')}"
                )
                if score.get("not_computed_reason_ar"):
                    st.caption(score["not_computed_reason_ar"])
                with st.popover("عرض التفاصيل التقنية"):
                    st.write(score.get("explanation_ar", ""))
                    st.json(score)
        with st.expander("المخاطر البنيوية في السوق"):
            if not report.get("structural_risks"):
                st.write("لم تظهر مخاطرة بنيوية محددة من الأدلة المتاحة.")
            for item in report.get("structural_risks", []):
                st.write(f"• {item}")
        with st.expander("قيود جودة البيانات"):
            if not report.get("data_limitations"):
                st.write("لا توجد قيود بيانات إضافية مرصودة.")
            for item in report.get("data_limitations", []):
                st.write(f"• {item}")
        for title, key in (
            ("ماذا أراقب بعد ذلك؟", "conditions_to_monitor"),
            ("متى تصبح القراءة غير صالحة؟", "invalidation_of_current_reading"),
            ("كيف أقرأ هذا التقرير؟", "questions_for_user"),
            ("القيود", "limitations"),
        ):
            with st.expander(title):
                for item in report.get(key, []):
                    st.write(f"• {item}")
        with st.expander("القاموس"):
            for term, explanation in report.get("glossary_items", {}).items():
                st.write(f"**{term}:** {explanation}")
        if advanced_mode:
            st.caption(
                f"نسخة الحساب: {report.get('calculation_version', 'غير متاحة')} | "
                f"وقت الإنشاء: {report.get('generated_at', 'غير متاح')} | "
                f"بصمة اللقطة: {report.get('snapshot_fingerprint', 'غير متاحة')} | "
                f"مصدر التقرير: {report.get('report_source', 'غير متاح')}"
            )
            st.json(report)

    render_intelligence_report()

with tab_chart_studio:
    st.subheader("Chart Intelligence Studio")
    st.caption("شموع Binance التاريخية المغلقة فقط. الاتجاه وصفي؛ مستويات الصفقة لا تظهر إلا عند تحقق قواعد الإشارة.")
    chart_controls = st.columns([2, 1, 1, 1])
    chart_symbol = chart_controls[0].text_input("العملة", "BTCUSDT", key="chart_studio_symbol").strip().upper()
    chart_market_label = chart_controls[1].selectbox("السوق", ["Spot", "USD-M Futures"], key="chart_studio_market")
    chart_market = "spot" if chart_market_label == "Spot" else "futures"
    chart_interval = chart_controls[2].selectbox("الإطار الزمني", ["15m", "1h", "4h", "1d", "1w"], index=1, key="chart_studio_interval")
    chart_controls[3].write("")
    run_chart = chart_controls[3].button("تحليل الشارت", type="primary", key="run_chart_analysis")
    if run_chart:
        chart_report = fetch(
            f"/api/charts/{chart_symbol}",
            (("market_type", chart_market), ("interval", chart_interval)),
        )
        if chart_report and not chart_report.get("error") and not chart_report.get("detail"):
            st.session_state["chart_studio_report"] = chart_report
            st.session_state["chart_studio_context"] = (chart_symbol, chart_market, chart_interval)
        else:
            st.error(chart_report.get("detail") or "تعذر إنشاء تحليل الشارت من بيانات Binance.")

    chart_report = st.session_state.get("chart_studio_report")
    if chart_report:
        symbol, market, interval = st.session_state.get("chart_studio_context", (chart_symbol, chart_market, chart_interval))
        st.caption(
            f"المصدر: {chart_report.get('source')} — آخر شمعة مغلقة: "
            f"{chart_report.get('latest_candle_time')} — عدد الشموع: {chart_report.get('candle_count')}"
        )
        signal = chart_report.get("signal", {})
        ind = chart_report.get("indicators", {})
        last = chart_report.get("candle_count", 1) - 1
        metrics_row = st.columns(5)
        metrics_row[0].metric("آخر سعر مغلق", f"{chart_report.get('last_price', 0):,.8g}")
        metrics_row[1].metric("الاتجاه", chart_report.get("trend", "غير حاسم"))
        metrics_row[2].metric("الإشارة", "مستوفية للشروط" if signal.get("status") == "confirmed" else "لا توجد إشارة مؤكدة")
        metrics_row[3].metric("RSI 14", f"{(ind.get('rsi14') or [None])[last] or 0:.2f}")
        metrics_row[4].metric("حجم التداول / متوسط 20", f"{(ind.get('volume_ratio_20') or 0):.2f}×")
        st.write("**سبب الإشارة أو غيابها:** " + "؛ ".join(signal.get("reasons", [])))
        if chart_report.get("advanced"):
            with st.expander("Advanced structure and multi-timeframe evidence"):
                st.json({"advanced": chart_report["advanced"],
                         "multi_timeframe": chart_report.get("multi_timeframe"),
                         "signal_strength": signal.get("strength"),
                         "strength_evidence": signal.get("strength_evidence")})
        if signal.get("status") == "confirmed":
            levels = st.columns(5)
            levels[0].metric("الدخول التحليلي", f"{signal['entry']:,.8g}")
            levels[1].metric("وقف الخسارة", f"{signal['stop_loss']:,.8g}")
            for index, target in enumerate(signal.get("targets", [])[:3], start=2):
                levels[index].metric(f"TP{index - 1}", f"{target:,.8g}")
        if chart_report.get("levels"):
            st.write({"الدعم": chart_report["levels"].get("support"), "المقاومة": chart_report["levels"].get("resistance")})
        image_url = chart_report.get("image_url")
        if image_url:
            try:
                image_response = api_session().get(API + image_url, timeout=(2, 20))
                image_response.raise_for_status()
                image_bytes = image_response.content
                st.image(image_bytes, caption=f"{symbol} • {market} • {interval}", use_container_width=True)
                st.download_button(
                    "تحميل الشارت PNG", image_bytes,
                    file_name=f"{symbol}_{market}_{interval}.png", mime="image/png",
                    key=f"download_chart_{chart_report['report_id']}",
                )
            except requests.RequestException as exc:
                st.error(safe_api_error(exc, image_url, ())['detail'])
        if st.button("إنشاء غلاف تحليلي من بيانات الشارت", key=f"image_studio_{chart_report['report_id']}"):
            image_asset = post_action(
                f"/api/image-studio/chart-covers/{symbol}",
                {"market_type": market, "interval": interval},
            )
            if image_asset.get("image_id"):
                st.session_state[f"chart_cover_{chart_report['report_id']}"] = image_asset
        cover_asset = st.session_state.get(f"chart_cover_{chart_report['report_id']}")
        if cover_asset and cover_asset.get("image_url"):
            try:
                cover_response = api_session().get(API + cover_asset["image_url"], timeout=(2, 20))
                cover_response.raise_for_status()
                cover_bytes = cover_response.content
                st.image(cover_bytes, caption="تصميم برمجي مبني على التقرير الفعلي؛ ليس صورة مولدة بالذكاء الاصطناعي.", use_container_width=True)
                st.download_button(
                    "تحميل الغلاف PNG", cover_bytes,
                    file_name=f"{symbol}_{market}_{interval}_cover.png", mime="image/png",
                    key=f"download_cover_{cover_asset['image_id']}",
                )
            except requests.RequestException as exc:
                st.error(safe_api_error(exc, cover_asset["image_url"], ())['detail'])
        st.markdown("#### مسودة تحليل من بيانات الشارت")
        post_lines = [
            f"{symbol} | قراءة فنية على إطار {interval}",
            f"آخر إغلاق مرصود: {chart_report.get('last_price')} USDT ({chart_report.get('latest_candle_time')}).",
            f"الاتجاه الوصفي: {chart_report.get('trend')}. RSI(14): {(ind.get('rsi14') or [None])[last]}.",
        ]
        if signal.get("status") == "confirmed":
            post_lines.append(
                f"الشروط الفنية متوافقة: دخول تحليلي {signal['entry']}، إبطال عند {signal['stop_loss']}، "
                f"والأهداف {', '.join(str(value) for value in signal['targets'])}."
            )
        else:
            post_lines.append("لا توجد إشارة مؤكدة؛ لم تتوافق شروط EMA وMACD وRSI والاختراق والحجم معًا.")
        post_lines.append("هذه قراءة فنية تعليمية مرتبطة بآخر شمعة مغلقة، وليست توصية استثمارية.")
        st.text_area("نص مبني على قيم التقرير", "\n".join(post_lines), height=170, key=f"chart_post_{chart_report['report_id']}")
        if st.button("إرسال إلى مسار المراجعة", key=f"chart_draft_{chart_report['report_id']}"):
            result = post_action(
                f"/api/charts/{symbol}/draft",
                {"market_type": market, "interval": interval},
            )
            if result.get("draft_id"):
                st.success(f"أُنشئت المسودة {result['draft_id']} بحالة {result['status']} وأُرسلت لمسار المراجعة. لم يتم النشر.")
                if result.get("chart_image_url"):
                    st.caption(f"معرّف الشارت المحفوظ: {result.get('chart_report_id')}")
                if result.get("cover_image_url"):
                    st.session_state[f"chart_cover_{chart_report['report_id']}"] = {
                        "image_url": result["cover_image_url"],
                        "image_id": result["cover_image_url"].rsplit("/", 1)[-1].removesuffix(".png"),
                    }

with tab_image_studio:
    st.subheader("AI Image Studio")
    st.caption("الصور التوضيحية تقبل وصفًا نصيًا اختياريًا فقط، والأرقام المعروضة تأتي من تقرير Binance الفعلي. أي أرقام داخل الرسم تكون بيانات السوق لا نصًا مولّدًا.")

    # ---- Model management ----
    st.markdown("#### إدارة النماذج (Model Management)")
    models_view = fetch("/api/image-studio/models")
    models = models_view.get("models", {})
    statuses = models_view.get("statuses", {})

    if models_view.get("note") == "model_manager_not_initialized":
        st.info("مدير النماذج غير مهيأ في الخلفية.")
    elif not models:
        st.info("لا توجد نماذج مسجلة. سجّل نموذجًا محليًا أولاً.")
    else:
        model_cols = st.columns(min(len(models), 4))
        for idx, (model_id, config) in enumerate(models.items()):
            col = model_cols[idx % len(model_cols)]
            status = statuses.get(model_id, {})
            state = str(status.get("state", "غير معروف"))
            reason = status.get("reason")
            with col.container(border=True):
                st.caption(f"**{model_id}**")
                st.write(f"النوع: {config.get('model_type')} • الجهاز: {config.get('device')}")
                st.write(f"دقة النموذج: {config.get('torch_dtype')} • الأدنى من RAM: {config.get('min_ram_gb')} جيجابايت")
                if state == "ready":
                    st.success("جاهز للتوليد")
                    generations = status.get("generation_count", 0)
                    last_secs = status.get("last_generation_seconds")
                    st.write(f"عمليات التوليد: {generations}" + (f" — آخر مرة: {last_secs} ث" if last_secs else ""))
                elif state == "not_available":
                    st.warning("غير متوفر" + (f": {reason}" if reason else ""))
                elif state == "failed":
                    st.error("فشل التحميل" + (f": {status.get('load_error')}" if status.get('load_error') else ""))
                elif state == "loading":
                    st.info("جارٍ التحميل...")
                else:
                    st.info("غير مُعد")

        reg_col1, reg_col2, reg_col3 = st.columns(3)
        with reg_col1:
            new_model_id = st.text_input("معرف النموذج الجديد", key="new_model_id", placeholder="runwayml/stable-diffusion-v1-5")
        with reg_col2:
            new_model_path = st.text_input("مسار النموذج المحلي (اختياري)", key="new_model_path", placeholder="C:/models/sd-v1-5")
        with reg_col3:
            new_device = st.selectbox("الجهاز", ["cpu", "cuda"], index=0, key="new_model_device")

        if st.button("سجّل النموذج وتحقق من توفّره", key="register_model_btn"):
            payload = {"model_id": new_model_id, "device": new_device}
            if new_model_path:
                payload["local_path"] = new_model_path
            reg_result = post_json("/api/image-studio/models/" + new_model_id + "/register", {}, payload)
            if reg_result.get("registered"):
                st.success(f"تم تسجيل {new_model_id}")
                st.rerun()

        check_col, load_col, unload_col = st.columns(3)
        model_to_action = st.selectbox("اختر نموذج للإجراء", list(models.keys()), key="model_action_select")
        with check_col:
            if st.button("تحقق من التوفر", key="check_model_btn"):
                chk = post_json(f"/api/image-studio/models/{model_to_action}/check", {}, {})
                st.info(f"الحالة: {chk.get('state')} — {chk.get('reason') or '-'}")
        with load_col:
            if st.button("تحميل النموذج", key="load_model_btn"):
                ld = post_json(f"/api/image-studio/models/{model_to_action}/load", {}, {})
                if ld.get("state") == "ready":
                    st.success(f"تم التحميل في {ld.get('load_seconds')} ثانية")
                    st.rerun()
                else:
                    st.error(f"فشل التحميل: {ld.get('load_error') or ld.get('reason')}")
        with unload_col:
            if st.button("إلغاء التحميل", key="unload_model_btn"):
                post_json(f"/api/image-studio/models/{model_to_action}/unload", {}, {})
                st.success("تم إلغاء التحميل")
                st.rerun()

    st.divider()

    # ---- Image generation ----
    image_kinds = {
        "Bitcoin Market Analysis": "bitcoin_market_analysis",
        "Altcoin Analysis": "altcoin_analysis",
        "Crypto News Visual": "crypto_news_visual",
        "Educational Trading Infographic": "educational_infographic",
        "Article Cover": "article_cover",
        "Market Sentiment": "market_sentiment",
        "Trading Concept": "trading_concept",
    }
    
    # Show available providers
    providers_view = fetch("/api/image-studio/providers")
    available_providers = providers_view.get("available", [])
    preferred_provider = providers_view.get("preferred")
    if available_providers:
        st.success(f"مزودو الصور المتاحون: {', '.join(available_providers)}" + (f" (المفضل: {preferred_provider})" if preferred_provider else ""))
    else:
        st.warning("لا يوجد مزود صور متاح. أضف BMI_IMAGE_PROVIDER_URL و BMI_IMAGE_PROVIDER_KEY في ملف البيئة لتفعيل Cloudflare Workers AI.")

    image_type_label = st.selectbox("Image type", list(image_kinds), key="ai_image_type")
    image_prompt = st.text_input("Art direction", "Abstract crypto market editorial artwork", key="ai_image_prompt")
    model_options = ["(المزوّد المبرمج — Diffusers محلي/HTTP)"] + list(models.keys())
    selected_model_label = st.selectbox("النموذج المستخدم", model_options, key="ai_image_model_select")
    selected_model_id = None if selected_model_label == "(المزوّد المبرمج — Diffusers محلي/HTTP)" else selected_model_label
    image_with_chart = st.checkbox("Overlay the latest Chart Studio report", value=True, key="ai_image_use_chart")
    if st.button("Generate AI artwork", type="primary", key="generate_ai_artwork"):
        request_body = {"image_type": image_kinds[image_type_label], "prompt": image_prompt, "model_id": selected_model_id}
        prior_chart = st.session_state.get("chart_studio_context")
        if image_with_chart and prior_chart:
            request_body.update({"symbol": prior_chart[0], "market_type": prior_chart[1], "interval": prior_chart[2]})
        result = post_json("/api/image-studio/generate", {}, request_body)
        if result.get("image_id"):
            st.session_state["ai_image_asset"] = result
        elif result.get("detail"):
            st.error(f"فشل التوليد: {result['detail']}")
        else:
            st.error("فشل التوليد: استجابة غير متوقعة من الخادم.")
    ai_asset = st.session_state.get("ai_image_asset")
    if ai_asset and ai_asset.get("image_url"):
        try:
            response = api_session().get(API + ai_asset["image_url"], timeout=(2, 30))
            response.raise_for_status()
            st.image(response.content, caption=f"{ai_asset.get('image_type')} — {ai_asset.get('provider')}", use_container_width=True)
            st.download_button("Download AI visual PNG", response.content,
                file_name=f"{ai_asset['image_id']}.png", mime="image/png", key=f"download_ai_{ai_asset['image_id']}")
            if ai_asset.get("generation_seconds"):
                st.caption(f"وقت التوليد: {ai_asset['generation_seconds']} ثانية • النموذج: {ai_asset.get('model_id', 'مزوّد مبرمج')}")
        except requests.RequestException as exc:
            st.error(safe_api_error(exc, ai_asset["image_url"], ())['detail'])

with tab_news_intelligence:
    st.subheader("News Intelligence")
    st.caption("مصدر RSS موثق: CoinDesk. التصنيف الأولي لغوي منخفض الثقة، وليس حكمًا على أثر الخبر الفعلي في السوق.")
    if st.button("تحديث الأخبار الآن", type="primary", key="refresh_news_intelligence"):
        refreshed = post_action("/api/news/refresh", {})
        if refreshed.get("last_refresh_at"):
            st.success(f"تم جلب {refreshed.get('item_count', 0)} خبرًا من المصدر.")
    news_page = st.number_input("News history page", min_value=1, value=1, step=1, key="news_history_page")
    news_view = fetch("/api/news", (("limit", 20), ("offset", (int(news_page) - 1) * 20)))
    st.caption(f"المصادر: {news_view.get('source_status', {})} • العناصر المحفوظة: {news_view.get('item_count', 0)}")
    st.caption(f"آخر تحديث: {news_view.get('last_refresh_at') or 'لم يتم الجلب بعد'}")
    st.info(news_view.get("market_reaction_note", "لا يتوفر قياس أثر سعري بعد."))
    for news_item in news_view.get("items", []):
        duplicate_label = " — مكرر" if news_item.get("duplicate_status") == "duplicate" else ""
        st.markdown(f"### [{news_item.get('title', 'خبر بلا عنوان')}]({news_item.get('url', '')}){duplicate_label}")
        st.write(news_item.get("summary") or "لا يتوفر ملخص في المصدر.")
        st.caption(f"النوع: {news_item.get('event_type')} • الأهمية: {news_item.get('importance')} ({news_item.get('importance_score')}) • الاتجاه المتوقع (تسمية): {news_item.get('expected_direction')} • ثقة التصنيف: {news_item.get('classification_confidence')}")
        if news_item.get("mentioned_assets"):
            news_actions = st.columns(2)
            if news_actions[0].button("Measure temporal price reaction", key=f"news_reaction_{news_item['item_id']}"):
                reaction = post_action(f"/api/news/{news_item['item_id']}/reaction", {})
                if reaction.get("status"):
                    st.session_state[f"reaction_{news_item['item_id']}"] = reaction
            if news_actions[1].button("Create analysis for human review", key=f"news_draft_{news_item['item_id']}"):
                result = post_action(f"/api/news/{news_item['item_id']}/draft", {})
                if result.get("draft_id"):
                    st.success(f"مسودة مراجعة: {result['draft_id']} • لم تُنشر")
            measured = st.session_state.get(f"reaction_{news_item['item_id']}")
            if measured:
                st.json(measured)
        st.caption(
            f"المصدر: {news_item.get('source')} | النشر: {news_item.get('published_at') or 'غير محدد'} | "
            f"وقت وقوع الحدث: {news_item.get('event_time_status')} | الأصول المذكورة: "
            f"{', '.join(news_item.get('mentioned_assets', [])) or 'لم تُحدد'} | "
            f"الانطباع اللفظي: {news_item.get('sentiment')} ({news_item.get('sentiment_confidence')}) | "
            f"الأثر السعري: {news_item.get('market_reaction', {}).get('status')}"
        )


with tab_research_writer:
    st.subheader("AI Research Writer")
    st.caption("بحث تحريري مبني على حقائق Binance المغلقة وأخبار موثقة المصدر ولا شيء غير ذلك. النص مُنتج محليًا بحثيًا وليس نصًا من نموذج لغوي عام؛ يُستخدم كمسودة مراجعة تنتقل إلى مسار الاعتماد اليدوي.")
    research_type_labels = {
        "Daily technical analysis": "daily_technical", "Full market": "full_market",
        "Altcoin analysis": "altcoin_analysis", "Bitcoin vs Ethereum": "bitcoin_ethereum",
        "Liquidity and structure": "liquidity_analysis", "News analysis": "news_analysis",
        "Asset comparison": "comparison", "Weekly report": "weekly_report",
        "Conditional scenarios": "scenarios", "Educational article": "educational",
    }
    research_kind = st.selectbox("Report type", list(research_type_labels), key="research_kind")
    research_symbol = st.text_input("Primary symbol", "BTCUSDT", key="research_symbol").strip().upper()
    research_compare = st.text_input("Comparison symbol (if applicable)", "ETHUSDT", key="research_compare").strip().upper()
    known_news = fetch("/api/news", (("limit", 20),)).get("items", [])
    news_ids = [item.get("item_id") for item in known_news if item.get("item_id")]
    research_news_id = st.selectbox("News item", [""] + news_ids, key="research_news_id")
    if st.button("Generate evidence-led report", type="primary", key="generate_research_article"):
        request_body = {"research_type": research_type_labels[research_kind], "symbol": research_symbol}
        if research_kind == "Asset comparison":
            request_body["compare_symbol"] = research_compare
        if research_kind == "News analysis" and research_news_id:
            request_body["news_item_id"] = research_news_id
        article = post_action("/api/research/articles", request_body)
        if article.get("article_id"):
            st.session_state["research_article"] = article
    article = st.session_state.get("research_article")
    if article:
        st.markdown(f"### {article['title']}")
        st.info(article["thesis"])
        st.write(article["executive_summary"])
        st.caption(f"المصدر: {article.get('writer_type')} • وقت الإنشاء: {article.get('generated_at')}")
        for section in article.get("sections", []):
            with st.expander(section["heading"], expanded=section["heading"] in {"Evidence", "Conditional scenarios"}):
                if section.get("body"):
                    st.write(section["body"])
                if section.get("facts") or section.get("items"):
                    st.json(section.get("facts") or section.get("items"))
        if article.get("cover_image", {}).get("image_url"):
            try:
                response = api_session().get(API + article["cover_image"]["image_url"], timeout=(2, 30))
                response.raise_for_status()
                st.image(response.content, caption="غلاف برمجي مبني على شارت Binance المرتبط")
            except requests.RequestException:
                pass
        if st.button("Create post and send it to human review", key=f"research_review_{article['article_id']}"):
            result = post_action(f"/api/research/articles/{article['article_id']}/draft", {})
            if result.get("draft_id"):
                st.success(f"المسودة {result['draft_id']} دخلت مسار المراجعة اليدوي، ولم تُنشر.")

with tab_details:
    st.subheader("تفاصيل العملة")
    symbol = st.text_input("رمز العملة", key="detail_symbol").strip().upper()
    if st.button("عرض تفاصيل العملة", type="primary"):
        detail = fetch(f"/market/{symbol}")
        if not detail:
            st.warning("لا توجد بيانات متاحة لهذه العملة.")
        for market_type, row in detail.get("markets", {}).items():
            row = {"symbol": symbol, "market_type": market_type, **row}
            view = present_row(row, websocket_live)
            st.markdown(f"### {symbol} — {translate_value(market_type)}")
            st.info(view["التفسير"])
            cards = st.columns(4)
            cards[0].metric("السعر الحالي", format_price(row.get("price")))
            cards[1].metric("تغير 24 ساعة", format_signed(row.get("price_change_pct"), "%"))
            cards[2].metric(
                "درجة النشاط",
                (
                    f"{row['monitoring_score']:.1f} — "
                    f"{classify_activity(row['monitoring_score'])[0]}"
                    if row.get("monitoring_score") is not None
                    else "غير متاح"
                ),
            )
            cards[3].metric("حجم 24 ساعة", format_compact(row.get("quote_volume")))
            evidence, opposing, risks = st.columns(3)
            with evidence:
                st.markdown("**أدلة مؤيدة للمراقبة**")
                for reason in row.get("selection_reasons") or ["لا توجد أسباب مصنفة"]:
                    st.write(f"• {reason}")
            with opposing:
                st.markdown("**أدلة معارضة**")
                st.write(
                    f"• ضغط السوق: {market_pressure(row, (data_age_seconds(row) or 10**9) <= 30)}"
                )
                st.write(f"• السيولة: {classify_spread(row.get('spread_bps'))[0]}")
            with risks:
                st.markdown("**المخاطر**")
                st.write(f"• مستوى الحذر: {view['مستوى الحذر']}")
                st.write(f"• عمر البيانات: {view['آخر تحديث']}")
            st.markdown("#### المؤشرات")
            indicators = {
                "Delta — ضغط الصفقات اللحظي (USDT)": row.get("delta"),
                "CVD — الضغط التراكمي (USDT)": row.get("cvd"),
                "الفائدة المفتوحة": row.get("open_interest"),
                "معدل التمويل": row.get("funding_rate"),
                "Spread": row.get("spread_bps"),
                "اختلال دفتر الأوامر": row.get("imbalance"),
                "حالة السوق": movement_type(row),
                "مصدر السعر": row.get("price_source"),
                "آخر تحديث": view["آخر تحديث"],
            }
            st.dataframe(
                sanitize_dataframe(
                    pd.DataFrame(
                        [
                            {
                                "المؤشر": key,
                                "القيمة": "غير متاح" if value is None else value,
                            }
                            for key, value in indicators.items()
                        ]
                    )
                ),
                hide_index=True,
                use_container_width=True,
            )
            with st.expander("كيف أقرأ هذه الصفحة؟"):
                st.write(
                    "درجة النشاط تحدد أولوية المراقبة وليست توقعًا للاتجاه. "
                    "فسّر تغير السعر مع Delta وCVD والسيولة والفائدة المفتوحة، "
                    "ولا تعتمد على مؤشر واحد أو على بيانات متأخرة."
                )
            if advanced_mode:
                st.json(raw_arabic(row))
            structure = fetch(f"/liquidity/{market_type}/{symbol}")
            orderbook = fetch(f"/orderbook/{market_type}/{symbol}", (("levels", 20),))
            if orderbook:
                st.markdown("#### عمق السوق القريب")
                depth_rows = [
                    {"الجانب": "شراء", "السعر": price, "الكمية": qty}
                    for price, qty in orderbook.get("bids", [])
                ] + [
                    {"الجانب": "بيع", "السعر": price, "الكمية": qty}
                    for price, qty in orderbook.get("asks", [])
                ]
                st.dataframe(
                    sanitize_dataframe(pd.DataFrame(depth_rows)),
                    hide_index=True,
                    use_container_width=True,
                )
                walls = structure.get("walls", [])
                if walls:
                    st.markdown("#### جدران السيولة المحتملة")
                    if advanced_mode:
                        st.dataframe(
                            sanitize_dataframe(pd.DataFrame(walls)),
                            hide_index=True,
                            use_container_width=True,
                        )
                    else:
                        render_detail_cards([result_card(item, kind="wall") for item in walls[:5]])
                metrics = fetch(f"/orderbook/{market_type}/{symbol}/metrics").get("metrics")
                if metrics:
                    st.markdown("#### الانزلاق المتوقع — تقدير سيولة فقط")
                    st.json(structure.get("slippage") or metrics.get("slippage", {}))
                if structure.get("vacuum"):
                    st.markdown("#### مناطق السيولة المنخفضة أعلى وأسفل السعر")
                    if advanced_mode:
                        st.dataframe(
                            sanitize_dataframe(pd.DataFrame(structure["vacuum"])),
                            hide_index=True,
                            use_container_width=True,
                        )
                    else:
                        render_detail_cards(
                            [result_card(item, kind="vacuum") for item in structure["vacuum"][:5]]
                        )
                if structure.get("shift"):
                    st.markdown("#### تغير السيولة عبر الزمن")
                    st.json(structure["shift"])
                st.caption(
                    "جودة بيانات السيولة: "
                    f"{translate_value(structure.get('data_freshness', 'unavailable'))}"
                )
            if market_type == "futures":
                derivatives_data = fetch(f"/derivatives/{symbol}")
                st.markdown("#### المشتقات والتصفية")
                st.write(
                    derivatives_data.get("description", {}).get(
                        "classification", "البيانات غير كافية"
                    )
                )
            comparison = fetch(f"/spot-futures/{symbol}")
            st.markdown("#### Spot مقابل Futures")
            st.write(
                {
                    "spot_leads": "السوق الفوري يقود بصورة محتملة",
                    "futures_leads": "العقود تقود بصورة محتملة",
                    "synchronized": "الحركة متزامنة",
                    "conflicting": "الإشارات متعارضة",
                    "insufficient_data": "البيانات غير كافية",
                }.get(comparison.get("leader"), "البيانات غير كافية")
            )

with tab_health:
    st.subheader("صحة النظام ومصادر البيانات")
    health_rows = [
        {"البند": "الحالة العامة", "القيمة": status["label"]},
        {"البند": "REST", "القيمة": "يعمل" if health.get("rest_ok") else "متوقف"},
        {"البند": "WebSocket", "القيمة": f"{connections} اتصال حي"},
        {
            "البند": "آخر رسالة",
            "القيمة": format_age(data_age_seconds({"last_update": health.get("last_message")})),
        },
        {"البند": "إعادة الاتصال", "القيمة": health.get("reconnects", 0)},
        {"البند": "أخطاء التخزين", "القيمة": health.get("storage_errors", 0)},
    ]
    st.dataframe(
        sanitize_dataframe(pd.DataFrame(health_rows)),
        hide_index=True,
        use_container_width=True,
    )
    if advanced_mode:
        st.json(health)
        st.json(queue)

st.divider()
st.caption(
    "تنبيه ثابت: النظام للمراقبة والتحليل فقط، ولا ينفذ صفقات ولا يقدم ربحًا مضمونًا "
    "أو توصية شراء أو بيع. الأخضر يعني قيمة موجبة أو اتصالًا سليمًا، وليس أمر دخول."
)
