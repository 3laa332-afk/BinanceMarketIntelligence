def callback(action, review):
    value = (
        f"r:{action}:{review.review_id.removeprefix('review-')[:10]}:{review.callback_nonce[:8]}:1"
    )
    if len(value.encode()) > 64:
        raise ValueError("callback_data_too_long")
    return value


def review_keyboard(review):
    def b(text, action):
        return {"text": text, "callback_data": callback(action, review)}

    return {
        "inline_keyboard": [
            [b("✅ اعتماد", "a"), b("❌ رفض", "x")],
            [b("🎭 تغيير الأسلوب", "s"), b("✂️ اختصار", "q")],
            [b("🧠 أكثر احترافية", "p"), b("🔥 أكثر جاذبية", "g")],
            [b("😄 كوميديا أخف", "h"), b("🚫 بدون فكاهة", "n")],
            [b("📊 عرض الأدلة", "e"), b("🔢 عرض الحقائق", "f")],
            [b("⭐ اختيار نسخة", "v"), b("⏰ تأجيل", "d")],
        ]
    }


def reject_keyboard(review):
    labels = [
        ("غير جذاب", "x1"),
        ("أسلوب غير مناسب", "x2"),
        ("فكاهة زائدة", "x3"),
        ("طويل جدًا", "x4"),
        ("متكرر", "x5"),
        ("حدث غير مهم", "x6"),
        ("حقائق غير واضحة", "x7"),
        ("بدون سبب", "x0"),
    ]
    return {
        "inline_keyboard": [
            [
                {"text": label, "callback_data": callback(code, review)}
                for label, code in labels[i : i + 2]
            ]
            for i in range(0, len(labels), 2)
        ]
    }


def style_keyboard(review):
    labels = [
        ("احترافي تحليلي", "s1"),
        ("جذاب", "s2"),
        ("كوميدي احترافي", "s3"),
        ("ساخر تعليمي", "s4"),
        ("عاجل مختصر", "s5"),
        ("قصصي", "s6"),
        ("محايد", "s7"),
    ]
    return {
        "inline_keyboard": [
            [
                {"text": label, "callback_data": callback(code, review)}
                for label, code in labels[i : i + 2]
            ]
            for i in range(0, len(labels), 2)
        ]
    }


def defer_keyboard(review):
    return {
        "inline_keyboard": [
            [
                {"text": "10 دقائق", "callback_data": callback("d1", review)},
                {"text": "30 دقيقة", "callback_data": callback("d3", review)},
            ],
            [
                {"text": "ساعة", "callback_data": callback("d6", review)},
                {"text": "حتى تغير مادي", "callback_data": callback("dm", review)},
            ],
        ]
    }
