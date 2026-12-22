import html


def escape(value) -> str:
    return html.escape(str(value), quote=False)


def split_message(text: str, limit: int = 3900) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks = []
    while text:
        cut = min(limit, len(text))
        boundary = text.rfind("\n", 0, cut)
        if boundary < limit // 2:
            boundary = cut
        chunks.append(text[:boundary])
        text = text[boundary:].lstrip("\n")
    return chunks


def review_summary(draft: dict, event: dict) -> str:
    symbol = escape(draft["symbol"].removesuffix("USDT"))
    summary = (
        f"📝 <b>مسودة جديدة للمراجعة</b>\n\nالعملة: <code>${symbol}</code>\n"
        f"السوق: {escape(draft['market'])}\nالحدث: {escape(draft['event_type'])}\n"
        f"الأسلوب: {escape(draft['selected_style'])}\nجودة المسودة: {draft['quality_score']:.0f}/100\n"
        f"قوة الحدث: {event['event_score']:.0f}/100\nالثقة: {event['confidence_score']:.0f}/100\n"
        f"التعارضات: {event.get('conflicting_evidence_count', 0)}\nالحالة: صالحة للمراجعة"
    )
    scenario = draft.get("trade_scenario")
    if scenario:
        summary += (
            "\n\n<b>سيناريو صفقة مقترح — يتطلب مراجعة</b>"
            f"\nالسوق: {escape(scenario['market'])} | الاتجاه: {escape(scenario['side'])}"
            f"\nالدخول المشروط: {escape(scenario['entry_condition'])}"
            f"\nالإبطال: {escape(scenario['invalidation'])}"
            f"\nوقف الخسارة: {escape(scenario['stop_loss'])} USDT"
            f"\nالأهداف: {escape(scenario['take_profit_1'])} و"
            f"{escape(scenario['take_profit_2'])} USDT"
            f"\nالصلاحية حتى: {escape(scenario['expires_at'])}"
            "\nيشترط أن تكون علامة العملة قابلة للنقر؛ لا يتم النشر تلقائيًا."
        )
    return summary


def evidence_text(items: list[dict]) -> str:
    groups = {
        "supports": "داعمة",
        "contradicts": "متعارضة",
        "partial": "جزئية",
        "unavailable": "غير متاحة",
        "neutral": "محايدة",
    }
    lines = ["📊 <b>الأدلة</b>"]
    for relation, label in groups.items():
        rows = [x for x in items if x.get("relation") == relation]
        if rows:
            lines.append(f"\n<b>{label}</b>")
            for x in rows:
                lines.append(
                    f"• {escape(x.get('evidence_type'))}: {escape(x.get('explanation_ar'))} | مساهمة {x.get('contribution_score')} | موثوقية {x.get('reliability_score')} | {escape(x.get('freshness_status'))}/{escape(x.get('readiness_status'))}"
                )
    return "\n".join(lines)


def facts_text(items: list[dict]) -> str:
    lines = ["🔢 <b>الحقائق المستخدمة</b>"]
    for x in items:
        lines.append(
            f"• {escape(x.get('wording_used') or x.get('fact_type'))}: {escape(x.get('display_value'))} | {escape(x.get('source_evidence_id'))} | {escape(x.get('source_time'))} | {escape(x.get('verification_status'))}"
        )
    return "\n".join(lines)
