# Editorial Intelligence Architecture — Stage 3.5

المسار الإضافي هو: `accepted event → Evidence Selector → Editorial Context → Content Strategist → Editorial Writer → Fact/Compliance/Unicode/Diversity Gates → Review Queue → Approval Gate → Publisher`.

لا يعيد هذا المسار حساب أي مؤشر. يقرأ Evidence Bridge القيم الجاهزة فقط، ويستبعد القديم وغير الجاهز وغير الموثوق. يختار 2–4 أدلة ويفضل مجموعات مستقلة. الكاتب المحلي التحريري هو المزود الأساسي، بينما يبقى المزود deterministic القديم fallback قابلًا للضبط.

`final_rendered_text` وبصمة SHA-256 الخاصة به هما مصدر الحقيقة من الحفظ إلى المعاينة والمراجعة والاعتماد وسجل النشر. Publisher يتحقق من UTF-8 والبصمة ولا يعيد صياغة النص. جميع استعلامات التاريخ محدودة بـ50 سجلًا، وفحص وجود مسودة يستخدم استعلام وجود محدودًا.

الحقول التحريرية: `editorial_provider`, `editorial_version`, `content_angle`, `selected_evidence_ids`, `similarity_score`, `humor_used`, `final_unicode_check`, `final_rendered_text`, `final_rendered_hash`.
