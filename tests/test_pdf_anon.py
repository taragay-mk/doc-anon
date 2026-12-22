from __future__ import annotations

from pathlib import Path

import pymupdf
from conftest import (
    VALID_EMAIL,
    VALID_IBAN,
    VALID_MERSIS,
    VALID_PHONE,
    VALID_TCKN,
    VALID_VKN,
)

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


def test_pdf_zero_config_single_and_wrapped_company_and_person(tmp_path: Path) -> None:
    src = tmp_path / "auto_tr.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    font_path = "/usr/share/fonts/TTF/DejaVuSans.ttf"
    use_ttf = Path(font_path).is_file()
    font_kwargs = {"fontname": "tr", "fontfile": font_path} if use_ttf else {"fontname": "helv"}

    lines = [
        "Satıcı: ALFA LOJİSTİK LTD. ŞTİ." if use_ttf else "Satici: ALFA LOJISTIK LTD. STI.",
        "ORNEK METAL SAN. VE TİC." if use_ttf else "ORNEK METAL SAN. VE TIC.",
        "A.Ş." if use_ttf else "A.S.",
        "Yetkili: Mehmet Yılmaz" if use_ttf else "Yetkili: Mehmet Yilmaz",
        "Genel Toplam: 15.000,00 TL",
    ]
    y = 72
    for line in lines:
        page.insert_text((50, y), line, fontsize=11, **font_kwargs)
        y += 20
    doc.set_metadata({"author": "Gizli Kişi", "title": "Gizli Başlık"})
    doc.save(str(src))
    doc.close()

    out = tmp_path / "auto_tr_anon.pdf"
    result = anonymize_pdf(src, out, AnonRules(), AnonMapper())
    assert out.exists()
    assert result.counts["FIRMA"] == 2
    assert result.counts["KISI"] == 1

    check = pymupdf.open(str(out))
    try:
        txt = check[0].get_text("text")
        assert "ALFA" not in txt
        assert "ORNEK METAL" not in txt
        assert "Mehmet" not in txt
        assert "FIRMA_01" in txt
        assert "FIRMA_02" in txt
        assert "KISI_01" in txt
        assert "Genel Toplam" in txt
        meta = check.metadata or {}
        assert not meta.get("author")
        assert not meta.get("title")
    finally:
        check.close()


def test_pdf_bordered_table_vkn_and_tckn_anchor_unlabeled_parties(tmp_path: Path) -> None:
    src = tmp_path / "table_anchor.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    font_path = "/usr/share/fonts/TTF/DejaVuSans.ttf"
    use_ttf = Path(font_path).is_file()
    font_kwargs = {"fontname": "tr", "fontfile": font_path} if use_ttf else {"fontname": "helv"}

    # Draw a 2-column bordered table: [VKN / TCKN] | [Unvan / Ad Soyad]
    col_x = [50, 220, 480]
    row_y = [80, 110, 140, 170]
    for y in row_y:
        page.draw_line((col_x[0], y), (col_x[2], y), color=(0, 0, 0), width=1)
    for x in col_x:
        page.draw_line((x, row_y[0]), (x, row_y[-1]), color=(0, 0, 0), width=1)

    rows_text = [
        ("VKN / TCKN", "Unvan"),
        (VALID_VKN, "KUZEY TEDARİK" if use_ttf else "KUZEY TEDARIK"),
        (VALID_TCKN, "Kemal Arslan"),
    ]
    for idx, (c1, c2) in enumerate(rows_text):
        y_text = row_y[idx] + 20
        page.insert_text((col_x[0] + 8, y_text), c1, fontsize=10, **font_kwargs)
        page.insert_text((col_x[1] + 8, y_text), c2, fontsize=10, **font_kwargs)

    # Also mention both parties later WITHOUT any VKN/TCKN nearby
    note_line = (
        "Ek not: KUZEY TEDARİK ile Kemal Arslan ödemeyi teyit etti."
        if use_ttf
        else "Ek not: KUZEY TEDARIK ile Kemal Arslan odemeyi teyit etti."
    )
    page.insert_text((50, 220), note_line, fontsize=10, **font_kwargs)
    doc.save(str(src))
    doc.close()

    out = tmp_path / "table_anchor_anon.pdf"
    result = anonymize_pdf(src, out, AnonRules(), AnonMapper())
    assert out.exists()
    assert result.counts["VKN"] == 1
    assert result.counts["TCKN"] == 1
    assert result.counts["FIRMA"] == 2
    assert result.counts["KISI"] == 2

    check = pymupdf.open(str(out))
    try:
        txt = check[0].get_text("text")
        assert VALID_VKN not in txt
        assert VALID_TCKN not in txt
        assert "KUZEY" not in txt
        assert "Kemal Arslan" not in txt
        assert "FIRMA_01" in txt
        assert "KISI_01" in txt
    finally:
        check.close()


def test_pdf_donem_metadata_beside_vkn_not_tagged_as_party(tmp_path: Path) -> None:
    src = tmp_path / "donem_header.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    font_path = "/usr/share/fonts/TTF/DejaVuSans.ttf"
    use_ttf = Path(font_path).is_file()
    font_kwargs = {"fontname": "tr", "fontfile": font_path} if use_ttf else {"fontname": "helv"}

    page.insert_text((50, 80), f"VKN: {VALID_VKN}", fontsize=10, **font_kwargs)
    page.insert_text(
        (260, 80),
        "Dönem: 2026-11" if use_ttf else "Donem: 2026-11",
        fontsize=10,
        **font_kwargs,
    )
    doc.save(str(src))
    doc.close()

    out = tmp_path / "donem_header_anon.pdf"
    result = anonymize_pdf(src, out, AnonRules(), AnonMapper())
    assert result.counts.get("VKN") == 1
    assert result.counts.get("FIRMA", 0) == 0
    assert result.counts.get("KISI", 0) == 0

    check = pymupdf.open(str(out))
    try:
        txt = check[0].get_text("text")
        assert VALID_VKN not in txt
        assert "2026-11" in txt
    finally:
        check.close()


def test_pdf_narrow_box_inserts_without_overflow_warning(tmp_path: Path) -> None:
    src = tmp_path / "narrow_box.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_text((20, 40), f"{VALID_VKN}  ORNEK TIC. A.S.", fontsize=7, fontname="helv")
    doc.save(str(src))
    doc.close()

    out = tmp_path / "narrow_box_anon.pdf"
    result = anonymize_pdf(src, out, AnonRules(), AnonMapper())
    assert result.counts["VKN"] == 1
    assert result.counts["FIRMA"] == 1
    assert all("kutuya sığmadı" not in w for w in result.warnings)

    check = pymupdf.open(str(out))
    try:
        txt = check[0].get_text("text")
        assert VALID_VKN not in txt
        assert "ORNEK" not in txt
        assert "VKN_01" in txt
        assert "FIRMA_01" in txt
    finally:
        check.close()


def test_pdf_table_headers_preserved_even_with_aggressive_names(tmp_path: Path) -> None:
    src = tmp_path / "headers_protected.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=620, height=400)
    font_path = "/usr/share/fonts/TTF/DejaVuSans.ttf"
    use_ttf = Path(font_path).is_file()
    fk = {"fontname": "tr", "fontfile": font_path} if use_ttf else {"fontname": "helv"}

    col_x = [30, 150, 320, 440, 580]
    row_y = [60, 88, 116, 144]
    for y in row_y:
        page.draw_line((col_x[0], y), (col_x[-1], y), color=(0, 0, 0), width=1)
    for x in col_x:
        page.draw_line((x, row_y[0]), (x, row_y[-1]), color=(0, 0, 0), width=1)

    headers = [
        "TCKN",
        "İstisna Açıklaması" if use_ttf else "Istisna Aciklamasi",
        "Kalem",
        "Tutar (TL)",
    ]
    row1 = [VALID_TCKN, "DENİZ YILMAZ" if use_ttf else "DENIZ YILMAZ", "Hizmet", "1.000,00"]
    row2 = [
        "",
        "ORNEK METAL A.Ş." if use_ttf else "ORNEK METAL A.S.",
        "Malzeme",
        "2.500,00",
    ]
    for r_idx, row_vals in enumerate((headers, row1, row2)):
        y_text = row_y[r_idx] + 18
        for c_idx, val in enumerate(row_vals):
            if val:
                page.insert_text((col_x[c_idx] + 6, y_text), val, fontsize=9, **fk)
    doc.save(str(src))
    doc.close()

    out = tmp_path / "headers_protected_anon.pdf"
    result = anonymize_pdf(
        src,
        out,
        AnonRules(aggressive_names=True),
        AnonMapper(),
    )
    assert result.counts["TCKN"] == 1
    assert result.counts["KISI"] == 1
    assert result.counts["FIRMA"] == 1

    check = pymupdf.open(str(out))
    try:
        txt = check[0].get_text("text")
        expected_hdr = "İstisna Açıklaması" if use_ttf else "Istisna Aciklamasi"
        assert expected_hdr in txt
        assert "Kalem" in txt
        assert "Tutar (TL)" in txt
        assert VALID_TCKN not in txt
        assert "DENİZ YILMAZ" not in txt and "DENIZ YILMAZ" not in txt
        assert "ORNEK METAL" not in txt
        assert "TCKN_01" in txt
        assert "KISI_01" in txt
        assert "FIRMA_01" in txt
    finally:
        check.close()


def test_pdf_low_text_emits_ocr_warning(tmp_path: Path) -> None:
    src = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.draw_rect(pymupdf.Rect(10, 10, 190, 190), color=(0, 0, 0), fill=(0.9, 0.9, 0.9))
    doc.save(str(src))
    doc.close()

    out = tmp_path / "scan_anon.pdf"
    result = anonymize_pdf(src, out, AnonRules(), AnonMapper())
    assert out.exists()
    assert any("OCR" in w for w in result.warnings)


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
