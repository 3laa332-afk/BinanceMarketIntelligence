from __future__ import annotations

from typing import Any
from uuid import uuid4

import requests


def safe_api_error(
    exc: requests.RequestException | ValueError,
    path: str,
    params: tuple[tuple[str, Any], ...],
) -> dict[str, Any]:
    reference = uuid4().hex[:10].upper()
    response = getattr(exc, "response", None)
    status = int(response.status_code) if response is not None else None
    response_body = response.text[:500] if response is not None else None
    scope = dict(params).get("market_type")
    symbol = path.rstrip("/").split("/")[-1] if "/intelligence/report/" in path else None
    if isinstance(exc, requests.Timeout):
        detail = "انتهت مهلة إنشاء التقرير قبل وصول استجابة الخادم."
    elif status:
        try:
            detail = str(response.json().get("detail") or "رفض الخادم طلب التقرير.")
        except ValueError:
            detail = "أعاد الخادم استجابة غير صالحة لإنشاء التقرير."
    else:
        detail = "تعذر الاتصال بخدمة التقارير الحية."
    return {
        "detail": f"{detail} الرقم المرجعي: {reference}",
        "error_reference": reference,
        "http_status": status,
        "response_body_safe": response_body,
        "requested_scope": scope,
        "requested_symbol": symbol,
    }
