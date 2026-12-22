from __future__ import annotations

import re
import unicodedata

_MOJIBAKE_MARKERS = ("Ã", "Â", "Ø", "Ù", "�")
_TECHNICAL_LABELS = re.compile(r"(?im)^\s*(?:[•*-]\s*)?(?:price|funding|open_interest)\s*:")


class FinalRenderingError(ValueError):
    pass


def _fact_sentence(fact: dict) -> str | None:
    value = str(fact.get("display_value") or "").strip()
    if not value:
        return None
    kind = str(fact.get("fact_type") or "").casefold()
    if kind == "price":
        return f"سُجل السعر عند {value}."
    if kind == "open_interest":
        return f"بلغ الاهتمام المفتوح {value}."
    if kind == "funding":
        return f"سجل معدل التمويل {value}."
    if kind == "volume":
        return f"بلغ حجم التداول المرصود {value}."
    if kind == "delta":
        return f"صافي ضغط الشراء والبيع {value}."
    if kind == "cvd":
        return f"صافي التدفق التراكمي {value}."
    if kind == "wall_strength":
        return f"قوة الجدار وفق مقياس درجة Z هي {value}."
    if kind == "wall_distance":
        return f"يبعد الجدار عن السعر بنسبة {value}."
    if kind == "vacuum_score":
        return f"مؤشر فراغ السيولة عند {value}."
    if kind == "dominance":
        return f"سجلت قراءة الهيمنة الحالية {value}."
    if kind == "crossed_level":
        return f"مستوى الهيمنة الذي جرى عبوره {value}."
    if kind == "previous_dominance":
        return f"كانت القراءة السابقة للهيمنة {value}."
    return None


def validate_unicode(text: str) -> None:
    if not text or any(marker in text for marker in _MOJIBAKE_MARKERS):
        raise FinalRenderingError("unicode_integrity_failed")
    if _TECHNICAL_LABELS.search(text):
        raise FinalRenderingError("technical_labels_remain")
    if any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        raise FinalRenderingError("unicode_surrogate_found")
    text.encode("utf-8", errors="strict")


def render_final_post(draft: dict, facts: list[dict]) -> str:
    sentences = [sentence for fact in facts if (sentence := _fact_sentence(fact))]
    evidence = " ".join(sentences) or "تؤكد البيانات المتاحة وجود حركة تستحق المتابعة."
    tags = [
        tag
        for tag in draft.get("hashtags", [])
        if re.fullmatch(r"#[\w\u0600-\u06ff]{1,40}", str(tag), flags=re.UNICODE)
    ]
    ai_text = str(draft.get("body") or draft.get("ai_scenario_text") or "").strip()
    parts = [
        str(draft.get("headline") or "").strip(),
        str(draft.get("hook") or "").strip(),
        evidence,
        ai_text,
        str(draft.get("confidence_wording") or "").strip(),
        str(draft.get("closing") or "").strip(),
        " ".join(dict.fromkeys(tags[:6])),
    ]
    text = unicodedata.normalize("NFC", "\n\n".join(part for part in parts if part))
    validate_unicode(text)
    return text
