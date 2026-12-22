# إعداد Windows

## التشغيل بضغطة واحدة

من مستكشف الملفات افتح مجلد المشروع واضغط مرتين على:

- `START_BMI.bat`: ينشئ البيئة والإعدادات عند الحاجة، يشغل Backend واللوحة، ينتظر
  استجابة HTTP الفعلية ثم يفتح المتصفح.
- `STOP_BMI.bat`: يوقف فقط PIDs المسجلة لهذا المشروع بعد التحقق من executable وcommand
  line، ولا يقتل جميع عمليات Python.
- `RESTART_BMI.bat`: إيقاف آمن ثم تشغيل جديد.
- `STATUS_BMI.bat`: يعرض حالة العمليتين وHealth والمنافذ ووقت البدء والروابط.

السجلات موجودة في:

```text
logs\backend.log
logs\backend-error.log
logs\dashboard.log
logs\dashboard-error.log
```

وحالة العمليات في `runtime\bmi-state.json`. هذان المجلدان مستبعدان من Git، ولا يحتوي
ملف state على أسرار.

لإنشاء اختصارات سطح المكتب مرة واحدة شغّل من داخل مجلد المشروع:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\create_desktop_shortcuts.ps1
```

إذا فشل التشغيل، اقرأ رسالة النافذة وآخر سطور السجل التي يعرضها المشغّل. الأسباب الشائعة:
Python أقدم من 3.11، فشل تنزيل dependency في أول مرة، أو احتلال برنامج آخر للمنفذ 8000
أو 8501. لا يحاول المشغّل إنهاء البرنامج الآخر. يمكن تشغيل
`START_BMI.bat -NoBrowser` عندما لا تريد فتح المتصفح تلقائيًا.

## PowerShell

```powershell
cd C:\Users\3laa\Desktop\BAINAC\BinanceMarketIntelligence
py -3.12 -m venv .venv
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dashboard,dev]"
Copy-Item .env.example .env
python -m app.main
```

نافذة ثانية:

```powershell
cd C:\Users\3laa\Desktop\BAINAC\BinanceMarketIntelligence
.\.venv\Scripts\Activate.ps1
streamlit run dashboard\app.py
```

## CMD

```bat
cd /d C:\Users\3laa\Desktop\BAINAC\BinanceMarketIntelligence
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
pip install -e ".[dashboard,dev]"
copy .env.example .env
python -m app.main
```

عدّل `WATCHLIST` في `.env`. لا تضع Binance key؛ لا يحتاجه النظام. لا ترفع `.env` إلى Git.
