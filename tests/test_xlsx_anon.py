from __future__ import annotations

import datetime as dt
import zipfile
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from conftest import (
    VALID_EMAIL,
    VALID_IBAN,
    VALID_PHONE,
    VALID_TCKN,
    VALID_VKN,
    make_valid_vkn,
)
from openpyxl.comments import Comment

from doc_anon.config import AnonRules
from doc_anon.mapper import AnonMapper
from doc_anon.xlsx_anon import anonymize_xlsx

SECOND_VALID_VKN = make_valid_vkn("987654321")


def test_anonymizes_cells_comments_headers_hidden_sheets_and_metadata(
    sample_xlsx: Path,
    sample_rules: AnonRules,
    tmp_path: Path,
) -> None:
    out = tmp_path / "mizan_anon.xlsx"
    mapper = AnonMapper()
    result = anonymize_xlsx(
        sample_xlsx,
        out,
        sample_rules,
        mapper,
        scale_amounts=Decimal("1.5"),
    )
    assert out.exists()
    assert result.counts["FIRMA"] >= 1
    assert result.counts["VKN"] >= 1
    assert result.counts["TCKN"] >= 1

    wb = openpyxl.load_workbook(out, data_only=False)
    try:
        assert wb.properties.creator in ("", None)
        assert wb.properties.lastModifiedBy in ("", None)
        assert wb.properties.title in ("", None)
        assert wb.properties.subject in ("", None)
        assert wb.properties.keywords in ("", None)
        assert wb.properties.description in ("", None)

        assert all(len(name) <= 31 for name in wb.sheetnames)

        ws = wb.worksheets[0]
        assert "ORNEK TICARET" not in str(ws["A1"].value)
        assert "FIRMA_01" in str(ws["A1"].value)
        assert "Ali Veli" not in ws["A1"].comment.text
        assert VALID_VKN not in ws["A1"].comment.text
        assert "IBAN_01" in str(ws["A2"].value)
        assert VALID_IBAN not in str(ws["A2"].value)

        assert ws["A3"].value == "191.01.001"
        assert ws["B1"].value == pytest.approx(1500.0)
        assert isinstance(ws["B2"].value, (dt.datetime, dt.date))
        assert ws["B2"].value.year == 2026
        assert ws["B3"].value == 2026
        assert ws["B4"].value == pytest.approx(0.20)
        assert ws["B5"].value == "=B1*2"

        assert "ORNEK TICARET" not in (ws.oddHeader.center.text or "")
        assert VALID_EMAIL not in (ws.oddFooter.right.text or "")

        ws_hidden = wb["Gizli"]
        assert ws_hidden.sheet_state == "hidden"
        assert VALID_TCKN not in str(ws_hidden["A1"].value)
        assert "TCKN_01" in str(ws_hidden["A1"].value)
        assert VALID_PHONE not in str(ws_hidden["A2"].value)
    finally:
        wb.close()


def test_zero_config_xlsx_cleans_entities_and_preserves_headings_and_formulas(
    tmp_path: Path,
) -> None:
    src = tmp_path / "kdv_kontrol.XLSX"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ORNEK METAL A.Ş."
    ws["A1"] = "Genel Toplam"
    ws["A2"] = "KDV Matrahı"
    ws["A3"] = "Borç Bakiye"
    ws["A4"] = "Satıcı: Marmara Lojistik LTD. ŞTİ."
    ws["A4"].comment = Comment("Yetkili: Mehmet Yılmaz", "Sayın Ayşe Kaya")
    ws["A5"] = "Adı Soyadı"
    ws["B5"] = "Hasan Demir"
    ws["B1"] = 2500.0
    ws["B1"].number_format = "#,##0.00"
    ws["B2"] = "=B1*0.2"
    ws.oddHeader.left.text = "Yıldız Enerji ANONİM ŞİRKETİ"
    ws.oddFooter.center.text = "Hazırlayan: Zeynep Arslan"

    ws_hidden = wb.create_sheet("Gizli Detay")
    ws_hidden.sheet_state = "hidden"
    ws_hidden["A1"] = "Skopje Tech DOOEL"
    ws_hidden["B1"] = f"='{ws.title}'!B1"

    wb.save(src)
    wb.close()

    out = tmp_path / "kdv_kontrol_anon.xlsx"
    result = anonymize_xlsx(src, out, AnonRules(), AnonMapper(), scale_amounts=Decimal("2.0"))
    assert result.counts["FIRMA"] >= 3
    assert result.counts["KISI"] >= 3

    check = openpyxl.load_workbook(out, data_only=False)
    try:
        ws_out = check.worksheets[0]
        assert "ORNEK METAL" not in ws_out.title
        assert "FIRMA_" in ws_out.title
        assert ws_out["A1"].value == "Genel Toplam"
        assert ws_out["A2"].value == "KDV Matrahı"
        assert ws_out["A3"].value == "Borç Bakiye"
        assert "Marmara Lojistik" not in str(ws_out["A4"].value)
        assert "FIRMA_" in str(ws_out["A4"].value)
        assert "Mehmet Yılmaz" not in ws_out["A4"].comment.text
        assert "Ayşe Kaya" not in (ws_out["A4"].comment.author or "")
        assert ws_out["A5"].value == "Adı Soyadı"
        assert "Hasan Demir" not in str(ws_out["B5"].value)
        assert "KISI_" in str(ws_out["B5"].value)
        assert ws_out["B1"].value == pytest.approx(5000.0)
        assert ws_out["B2"].value == "=B1*0.2"
        assert "Yıldız Enerji" not in (ws_out.oddHeader.left.text or "")
        assert "Zeynep Arslan" not in (ws_out.oddFooter.center.text or "")

        ws_h = check["Gizli Detay"]
        assert "Skopje Tech" not in str(ws_h["A1"].value)
        assert "FIRMA_" in str(ws_h["A1"].value)
        assert ws_out.title in str(ws_h["B1"].value)
    finally:
        check.close()


def test_xlsx_numeric_ids_table_anchors_buyer_seller_and_cross_sheet_propagation(
    tmp_path: Path,
) -> None:
    src = tmp_path / "tablo_ankor.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Hareketler"
    ws1.append(["Satıcı VKN", "Satıcı Unvan", "Alıcı VKN/TCKN", "Alıcı Unvan", "Tutar"])
    ws1.append([int(VALID_VKN), "KUZEY TEDARİK", int(VALID_TCKN), "Murat Şahin", 3000.0])
    ws1.append([int(SECOND_VALID_VKN), "BATI ENERJİ", int(VALID_VKN), "KUZEY TEDARİK", 4500.0])

    # Second sheet mentions those names WITHOUT any VKN/TCKN column
    ws2 = wb.create_sheet("Notlar")
    ws2["A1"] = "KUZEY TEDARİK ödemesi Murat Şahin tarafından onaylandı."
    ws2["A2"] = "BATI ENERJİ ile mutabakat tamamlandı."
    wb.save(src)
    wb.close()

    out = tmp_path / "tablo_ankor_anon.xlsx"
    result = anonymize_xlsx(src, out, AnonRules(), AnonMapper(), scale_amounts=Decimal("2.0"))
    assert result.counts["VKN"] >= 2
    assert result.counts["TCKN"] == 1
    assert result.counts["FIRMA"] >= 4
    assert result.counts["KISI"] >= 2

    check = openpyxl.load_workbook(out, data_only=False)
    try:
        r1 = check["Hareketler"]
        # Numeric VKN/TCKN masked and NOT scaled by --scale-amounts
        assert str(r1["A2"].value).startswith("VKN_")
        assert str(r1["C2"].value).startswith("TCKN_")
        assert str(r1["B2"].value).startswith("FIRMA_")
        assert str(r1["D2"].value).startswith("KISI_")
        assert r1["E2"].value == pytest.approx(6000.0)
        assert r1["E3"].value == pytest.approx(9000.0)
        # Same company gets same FIRMA code in buyer & seller columns
        assert r1["B2"].value == r1["D3"].value
        assert r1["B3"].value != r1["B2"].value

        # Cross-sheet propagation without VKN/TCKN
        n_ws = check["Notlar"]
        assert "KUZEY TEDARİK" not in str(n_ws["A1"].value)
        assert "Murat Şahin" not in str(n_ws["A1"].value)
        assert "BATI ENERJİ" not in str(n_ws["A2"].value)
        assert str(r1["B2"].value) in str(n_ws["A1"].value)
        assert str(r1["D2"].value) in str(n_ws["A1"].value)
        assert str(r1["B3"].value) in str(n_ws["A2"].value)
    finally:
        check.close()


def test_xlsm_opens_with_keep_vba_and_preserves_vba_blob(tmp_path: Path) -> None:
    base_xlsx = tmp_path / "base.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Anadolu Yapı A.Ş."
    wb.save(base_xlsx)
    wb.close()

    src_xlsm = tmp_path / "makrolu.xlsm"
    with zipfile.ZipFile(base_xlsx, "r") as zin, zipfile.ZipFile(src_xlsm, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                text = data.decode("utf-8").replace(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                    "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
                )
                text = text.replace(
                    "</Types>",
                    '<Default Extension="bin" '
                    'ContentType="application/vnd.ms-office.vbaProject"/></Types>',
                )
                data = text.encode("utf-8")
            zout.writestr(item, data)
        zout.writestr("xl/vbaProject.bin", b"FAKE_VBA_PROJECT_DATA")

    out_xlsm = tmp_path / "makrolu_anon.xlsm"
    result = anonymize_xlsx(src_xlsm, out_xlsm, AnonRules(), AnonMapper())
    assert out_xlsm.exists()
    assert result.counts["FIRMA"] == 1

    with zipfile.ZipFile(out_xlsm, "r") as zcheck:
        assert "xl/vbaProject.bin" in zcheck.namelist()
        assert zcheck.read("xl/vbaProject.bin") == b"FAKE_VBA_PROJECT_DATA"


def test_xlsx_zero_padded_vkn_and_invoice_prefix_preservation(tmp_path: Path) -> None:
    # Build a valid 10-digit VKN starting with '0' so Excel stores it as a 9-digit int
    leading_zero_vkn = ""
    for prefix in range(10_000_000, 10_001_000):
        candidate_9 = f"0{prefix}"
        vkn = make_valid_vkn(candidate_9)
        if vkn.startswith("0"):
            leading_zero_vkn = vkn
            break
    assert len(leading_zero_vkn) == 10 and leading_zero_vkn.startswith("0")

    src = tmp_path / "sifirli_vkn.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "VKN"
    ws["B1"] = "Açıklama"
    ws["A2"] = int(leading_zero_vkn)
    ws["A2"].number_format = "0000000000"
    ws["B2"] = "05/11/2026-ABC2026000001234-BETA GIDA A.Ş."
    ws["B3"] = "12/11/2026-ABC2026000009876-BETA GIDA A.Ş."
    ws["B4"] = "10/11/2026-XYZ2026000010127-Kuzey Lojistik Ticaret A.Ş."
    ws["B5"] = "KUZEY LOJİSTİK TİC.A.Ş."
    wb.save(src)
    wb.close()

    out = tmp_path / "sifirli_vkn_anon.xlsx"
    result = anonymize_xlsx(src, out, AnonRules(), AnonMapper(), scale_amounts=Decimal("2.0"))
    assert result.counts["VKN"] == 1
    assert result.counts["FIRMA"] == 4

    check = openpyxl.load_workbook(out, data_only=False)
    try:
        r = check.active
        assert r["A2"].value == "VKN_01"
        assert r["B2"].value == "05/11/2026-ABC2026000001234-FIRMA_01"
        assert r["B3"].value == "12/11/2026-ABC2026000009876-FIRMA_01"
        assert r["B4"].value == "10/11/2026-XYZ2026000010127-FIRMA_02"
        assert r["B5"].value == "FIRMA_02"
    finally:
        check.close()


def test_xlsx_groups_formula_warnings_and_skips_sumif_false_positive(tmp_path: Path) -> None:
    src = tmp_path / "formulas.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Mutabakat"
    ws["A1"] = "ORNEK METAL A.Ş."
    ws["B1"] = 100.0
    ws["B2"] = '=SUMIF(A1:A1,"391 XML DIŞI (Z Raporu / Kantar / Fiş)",B1:B1)'
    for row_idx in range(3, 8):
        ws[f"B{row_idx}"] = f'=IF(A1="ORNEK METAL A.Ş.",{row_idx},0)'
    wb.save(src)
    wb.close()

    out = tmp_path / "formulas_anon.xlsx"
    result = anonymize_xlsx(src, out, AnonRules(), AnonMapper())
    formula_warnings = [w for w in result.warnings if "Formül metninde" in w]
    assert len(formula_warnings) == 1
    assert "Mutabakat!B3..B7 (5 hücre)" in formula_warnings[0]


def test_long_company_sheet_title_stays_within_31_chars(tmp_path: Path) -> None:
    src = tmp_path / "titles.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ACME"
    ws["A1"] = "Test"
    wb.save(src)
    wb.close()

    rules = AnonRules(companies={"ACME": "COK_UZUN_BIR_TAKMA_AD_1234567890_EXTRA"})
    out = tmp_path / "titles_anon.xlsx"
    anonymize_xlsx(src, out, rules, AnonMapper())

    wb_out = openpyxl.load_workbook(out)
    try:
        assert len(wb_out.sheetnames[0]) <= 31
    finally:
        wb_out.close()
