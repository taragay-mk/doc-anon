from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from conftest import VALID_EMAIL, VALID_IBAN, VALID_PHONE, VALID_TCKN, VALID_VKN

from doc_anon.config import AnonRules
from doc_anon.mapper import AnonMapper
from doc_anon.xlsx_anon import anonymize_xlsx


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
        # Metadata cleared
        assert wb.properties.creator in ("", None)
        assert wb.properties.lastModifiedBy in ("", None)
        assert wb.properties.title in ("", None)
        assert wb.properties.subject in ("", None)
        assert wb.properties.keywords in ("", None)
        assert wb.properties.description in ("", None)

        # Sheet names <= 31 chars
        assert all(len(name) <= 31 for name in wb.sheetnames)

        ws = wb.worksheets[0]
        assert "ORNEK TICARET" not in str(ws["A1"].value)
        assert "FIRMA_01" in str(ws["A1"].value)
        assert "Ali Veli" not in ws["A1"].comment.text
        assert VALID_VKN not in ws["A1"].comment.text
        assert "IBAN_01" in str(ws["A2"].value)
        assert VALID_IBAN not in str(ws["A2"].value)

        # Scaling boundaries
        assert ws["A3"].value == "191.01.001"
        assert ws["B1"].value == pytest.approx(1500.0)
        assert isinstance(ws["B2"].value, (dt.datetime, dt.date))
        assert ws["B2"].value.year == 2026
        assert ws["B3"].value == 2026
        assert ws["B4"].value == pytest.approx(0.20)
        assert ws["B5"].value == "=B1*2"

        # Header / footer cleaned
        assert "ORNEK TICARET" not in (ws.oddHeader.center.text or "")
        assert VALID_EMAIL not in (ws.oddFooter.right.text or "")

        # Hidden sheet anonymized
        ws_hidden = wb["Gizli"]
        assert ws_hidden.sheet_state == "hidden"
        assert VALID_TCKN not in str(ws_hidden["A1"].value)
        assert "TCKN_01" in str(ws_hidden["A1"].value)
        assert VALID_PHONE not in str(ws_hidden["A2"].value)
    finally:
        wb.close()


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
