import hashlib
import subprocess
from pathlib import Path

import pytest

from app.square_publisher.renderer import (
    FinalRenderingError,
    render_final_post,
    validate_unicode,
)


def test_final_renderer_uses_natural_arabic_and_removes_technical_labels():
    draft = {
        "headline": "حركة تستحق المتابعة على $BTC",
        "hook": "رصد النظام حركة في سوق futures.",
        "confidence_wording": "الأدلة متماسكة نسبيًا.",
        "closing": "تابع اتساق المؤشرات التالية.",
        "hashtags": ["#BTC", "#MarketUpdate", "#Futures"],
    }
    facts = [
        {"fact_type": "price", "display_value": "100,000"},
        {"fact_type": "open_interest", "display_value": "2,000,000"},
        {"fact_type": "funding", "display_value": "0.01%"},
    ]
    text = render_final_post(draft, facts)
    assert "سُجل السعر" in text
    assert "بلغ الاهتمام المفتوح" in text
    assert "معدل التمويل" in text
    assert not any(label in text for label in ("price:", "open_interest:", "funding:"))


def test_unicode_validator_rejects_mojibake_and_surrogates():
    with pytest.raises(FinalRenderingError):
        validate_unicode("Ø¹Ø±Ø¨ÙŠ")
    with pytest.raises(FinalRenderingError):
        validate_unicode("نص \ud800")


def test_utf8_file_boundary_is_identical_in_node(tmp_path):
    text = "نص عربي سليم — $BTC\n#تحديث_السوق"
    path = tmp_path / "post.txt"
    path.write_text(text, encoding="utf-8", newline="\n")
    javascript = (
        "const fs=require('fs'),crypto=require('crypto');"
        "const b=fs.readFileSync(process.argv[1]);"
        "const t=new TextDecoder('utf-8',{fatal:true}).decode(b);"
        "process.stdout.write(crypto.createHash('sha256').update(t,'utf8').digest('hex'));"
    )
    project_root = Path(__file__).resolve().parent.parent
    node_exe = project_root / "runtime" / "node-v24.18.0-win-x64" / "node.exe"
    result = subprocess.run(
        [str(node_exe), "-e", javascript, str(path)],
        check=True,
        capture_output=True,
        text=True,
        encoding="ascii",
    )
    assert result.stdout == hashlib.sha256(text.encode("utf-8")).hexdigest()
