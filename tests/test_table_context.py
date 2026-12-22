"""Tests for segmenter-driven table context, MF patterns, and cross-file KISI reuse."""

from __future__ import annotations

from pathlib import Path

import openpyxl

from doc_anon.config import AnonRules, load_profile
from doc_anon.detectors import anonymize_text
from doc_anon.mapper import AnonMapper
from doc_anon.table_context import extract_segmented_party_entities
from doc_anon.xlsx_anon import anonymize_xlsx


def test_pipe_utts_non_sticky_and_audit_headers_rejected() -> None:
    rows = [
        ["Durum / Kova", "Açıklama", "Tutar (TL)"],
        ["191 UTTS (PS)", "191.108.20 | UTTS (PS) | 03/11/2026-153-ORNEK AKARYAKIT", 100],
        ["MF/ÖKC", "30/11/2026-ÖKC-202611-Kasım 2026 Kantar %20 Hesaplanan KDV", 200],
        ["391 XML DIŞI (Z Raporu / Kantar / Fiş)", "Açıklama", 300],
        ["191 Binek Araç %30 KKEG (Yasal)", "Açıklama", 400],
        ["Fatura Bazlı Fark Dedektifi (XML vs Muavin)", "", ""],
        ["Kalem", "Tutar (TL)"],
        [
            "• VUK m. 231/5 Uyarı: 3 adet giden fatura 7 günlük süreden sonra "
            "imzalanmış (>7 gün inceleme riski)",
            "",
        ],
        ["PS 45 15/11 TOPLAM AKARYAKIT", ""],
        ["KDV MATRAHI", ""],
    ]
    res = extract_segmented_party_entities(rows, profile=load_profile("tr-muhasebe"))
    assert res.companies == ["ORNEK AKARYAKIT"]
    assert res.persons == []
    assert any(c.source == "bucket_rule" for c in res.candidates)


def test_mf_patterns_generic_plate_dual_party_and_ambiguous_body() -> None:
    rows = [
        ["MF 1 03/11 EKİM 2026 SU FATURA KAYDI"],
        ["MF 1 04/11 06 AB 123 HGS YÜKLEME"],
        ["MF 584 26/11 CAN KAYA / YILDIZ ŞEKERLEME"],
        ["MF 66 23/11 DENİZ YILMAZ"],
    ]
    prof = load_profile("tr-muhasebe")
    res = extract_segmented_party_entities(rows, profile=prof)
    assert "YILDIZ ŞEKERLEME" in res.companies
    assert "CAN KAYA" in res.persons
    assert res.ambiguous_bodies == ["DENİZ YILMAZ"]
    assert all("FATURA" not in x for x in res.companies + res.persons)
    assert all("HGS" not in x for x in res.companies + res.persons)

    rules = AnonRules().with_ner_entities(res.companies, res.persons)
    mapper = AnonMapper()
    assert anonymize_text(rows[0][0], rules, mapper)[0] == "MF 1 03/11 EKİM 2026 SU FATURA KAYDI"
    assert anonymize_text(rows[1][0], rules, mapper)[0] == "MF 1 04/11 PLAKA_01 HGS YÜKLEME"
    dual_masked, _ = anonymize_text(rows[2][0], rules, mapper)
    assert dual_masked.startswith("MF 584 26/11 KISI_")
    assert " / FIRMA_" in dual_masked


def test_cross_file_kisi_propagates_inside_einvoice_prefix(tmp_path: Path) -> None:
    mapper = AnonMapper()
    assert mapper.get_or_create("KISI", "DENİZ YILMAZ") == "KISI_01"

    src = tmp_path / "efatura.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "191.108.20 | UTTS (PS) | 03/11/2026-153-ORNEK AKARYAKIT"
    ws["A2"] = "21/11/2026-XYZ2026000000177-DENİZ YILMAZ"
    ws["A3"] = "MF 1 04/11 06 AB 123 HGS YÜKLEME"
    ws["A4"] = "MF 584 26/11 CAN KAYA / YILDIZ ŞEKERLEME"
    ws["A5"] = "MF 1 03/11 EKİM 2026 SU FATURA KAYDI"
    wb.save(src)
    wb.close()

    out = tmp_path / "efatura_anon.xlsx"
    result = anonymize_xlsx(src, out, AnonRules(), mapper)
    assert result.counts["PLAKA"] == 1
    assert any(p.source == "bucket_rule" for p in result.previews)

    check = openpyxl.load_workbook(out, data_only=False)
    try:
        r = check.active
        assert str(r["A1"].value).startswith("191.108.20 | UTTS (PS) | 03/11/2026-153-FIRMA_")
        assert r["A2"].value == "21/11/2026-XYZ2026000000177-KISI_01"
        assert r["A3"].value == "MF 1 04/11 PLAKA_01 HGS YÜKLEME"
        assert str(r["A4"].value).startswith("MF 584 26/11 KISI_")
        assert " / FIRMA_" in str(r["A4"].value)
        assert r["A5"].value == "MF 1 03/11 EKİM 2026 SU FATURA KAYDI"
    finally:
        check.close()
