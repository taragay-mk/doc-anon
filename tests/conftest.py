"""Dynamic synthetic fixtures for doc-anon tests (zero binary files committed)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from openpyxl.comments import Comment

from doc_anon.config import AnonRules


def make_valid_vkn(first9: str) -> str:
    """Compute a valid 10-digit Turkish VKN from a 9-digit prefix."""
    nums = [int(ch) for ch in first9]
    total = 0
    for idx in range(9):
        tmp = (nums[idx] + 9 - idx) % 10
        val = (tmp * (1 << (9 - idx))) % 9
        if tmp != 0 and val == 0:
            val = 9
        total += val
    check_digit = (10 - (total % 10)) % 10
    return f"{first9}{check_digit}"


def make_valid_tckn(first9: str) -> str:
    """Compute a valid 11-digit Turkish TCKN from a 9-digit prefix (non-zero start)."""
    nums = [int(ch) for ch in first9]
    odd_sum = nums[0] + nums[2] + nums[4] + nums[6] + nums[8]
    even_sum = nums[1] + nums[3] + nums[5] + nums[7]
    d10 = ((odd_sum * 7) - even_sum) % 10
    d11 = (sum(nums) + d10) % 10
    return f"{first9}{d10}{d11}"


def make_valid_tr_iban(bban22: str) -> str:
    """Compute a valid 26-char TR IBAN from a 22-digit BBAN."""
    rearranged = f"{bban22}TR00"
    numeric = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    check = 98 - (int(numeric) % 97)
    return f"TR{check:02d}{bban22}"


VALID_VKN = make_valid_vkn("123456789")
VALID_TCKN = make_valid_tckn("123456789")
VALID_IBAN = make_valid_tr_iban("0006100519786457841326")
VALID_MERSIS = "0123456789000019"
VALID_EMAIL = "muhasebe@ornek-firma.example"
VALID_PHONE = "+90 532 555 12 34"


@pytest.fixture
def sample_rules() -> AnonRules:
    return AnonRules(
        companies={
            "ORNEK TICARET A.S.": "",
            "Deneme Lojistik Ltd. Sti. Cok Uzun Unvan": "",
        },
        people={"Ali Veli": ""},
        addresses={"Ornek Mah. Deneme Cad. No: 12": ""},
        whitelist=["ANKARA"],
    )


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "ornek_belge.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    lines = [
        "ORNEK TICARET A.S. - Mali Ozet",
        f"VKN: {VALID_VKN}",
        f"TCKN: {VALID_TCKN}",
        f"IBAN: {VALID_IBAN}",
        f"MERSIS: {VALID_MERSIS}",
        f"E-Posta: {VALID_EMAIL}",
        f"Telefon: {VALID_PHONE}",
        "Sehir: ANKARA",
        "Komsu satir korunmalidir.",
    ]
    y = 72
    for line in lines:
        page.insert_text((50, y), line, fontsize=11, fontname="helv")
        y += 22
    doc.set_metadata(
        {
            "author": "ORNEK TICARET A.S.",
            "title": "Gizli Mizan",
            "creator": "Test Creator",
            "subject": "Test Subject",
        }
    )
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


@pytest.fixture
def sample_xlsx(tmp_path: Path) -> Path:
    xlsx_path = tmp_path / "ornek_mizan.xlsx"
    wb = openpyxl.Workbook()
    wb.properties.creator = "ORNEK TICARET A.S."
    wb.properties.lastModifiedBy = "Ali Veli"
    wb.properties.title = "Gizli Baslik"
    wb.properties.subject = "Hassas Konu"
    wb.properties.keywords = "gizli,mizan"
    wb.properties.description = "Aciklama"

    ws = wb.active
    ws.title = "Deneme Lojistik Ltd. Sti. Cok Uzun Unvan"[:31]
    ws["A1"] = "ORNEK TICARET A.S."
    ws["A1"].comment = Comment(f"Yetkili: Ali Veli, VKN {VALID_VKN}", "Ali Veli")
    ws["A2"] = f"IBAN: {VALID_IBAN}"
    ws["A3"] = "191.01.001"  # account code text — must not scale
    ws["B1"] = 1000.0
    ws["B1"].number_format = "#,##0.00"
    ws["B2"] = dt.date(2026, 11, 21)
    ws["B2"].number_format = "yyyy-mm-dd"
    ws["B3"] = 2026  # year-like integer — must not scale
    ws["B4"] = 0.20
    ws["B4"].number_format = "0.00%"
    ws["B5"] = "=B1*2"
    ws.oddHeader.center.text = "ORNEK TICARET A.S. Raporu"
    ws.oddFooter.right.text = VALID_EMAIL

    ws_hidden = wb.create_sheet("Gizli")
    ws_hidden.sheet_state = "hidden"
    ws_hidden["A1"] = f"Gizli kayit {VALID_TCKN}"
    ws_hidden["A2"] = f"Tel: {VALID_PHONE}"

    wb.save(xlsx_path)
    wb.close()
    return xlsx_path
