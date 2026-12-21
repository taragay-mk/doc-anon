from __future__ import annotations

from pathlib import Path

import pymupdf
from conftest import VALID_EMAIL, VALID_IBAN, VALID_MERSIS, VALID_PHONE, VALID_TCKN, VALID_VKN

from doc_anon.config import AnonRules
from doc_anon.mapper import AnonMapper
from doc_anon.pdf_anon import anonymize_pdf


def test_pdf_redaction_removes_original_text_and_clears_metadata(
    sample_pdf: Path,
    sample_rules: AnonRules,
    tmp_path: Path,
) -> None:
    out = tmp_path / "belge_anon.pdf"
    mapper = AnonMapper()
    result = anonymize_pdf(sample_pdf, out, sample_rules, mapper)
    assert out.exists()
    assert result.counts["FIRMA"] == 1
    assert result.counts["VKN"] == 1
    assert result.counts["TCKN"] == 1
    assert result.counts["IBAN"] == 1
    assert result.counts["MERSIS"] == 1
    assert result.counts["EPOSTA"] == 1
    assert result.counts["TEL"] == 1

    doc = pymupdf.open(str(out))
    try:
        text = "\n".join(page.get_text("text") for page in doc)
        for secret in (
            "ORNEK TICARET A.S.",
            VALID_VKN,
            VALID_TCKN,
            VALID_IBAN,
            VALID_MERSIS,
            VALID_EMAIL,
            VALID_PHONE,
        ):
            assert secret not in text

        for alias in ("FIRMA_01", "VKN_01", "TCKN_01", "IBAN_01", "MERSIS_01", "EPOSTA_01"):
            assert alias in text
        assert "ANKARA" in text
        assert "Komsu satir korunmalidir." in text

        meta = doc.metadata or {}
        assert not meta.get("author")
        assert not meta.get("title")
        assert not meta.get("subject")
        assert not meta.get("creator")
    finally:
        doc.close()


def test_pdf_unicode_custom_alias_uses_ttf_without_error(tmp_path: Path) -> None:
    src = tmp_path / "tr.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), "ORNEK TICARET A.S.", fontsize=12)
    doc.save(str(src))
    doc.close()

    rules = AnonRules(companies={"ORNEK TICARET A.S.": "ŞİRKET_ÖĞÜÇ"})
    out = tmp_path / "tr_anon.pdf"
    result = anonymize_pdf(src, out, rules, AnonMapper())
    assert out.exists()
    assert result.counts["FIRMA"] == 1

    check = pymupdf.open(str(out))
    try:
        txt = check[0].get_text("text")
        assert "ORNEK TICARET A.S." not in txt
        assert "ŞİRKET_ÖĞÜÇ" in txt
    finally:
        check.close()
