"""End-to-end synthetic golden test for sequential PDF -> XLSX anonymization via CLI."""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import pymupdf
from conftest import VALID_TCKN

from doc_anon.cli import main


def test_e2e_pdf_then_xlsx_shared_mapping_and_mf_utts_rules(tmp_path: Path) -> None:
    map_file = tmp_path / "mapping.json"
    out_dir = tmp_path / "anon_out"

    # 1. Synthetic PDF: TCKN-anchored person, dot-chained firm, narrow box, and plate
    pdf_path = tmp_path / "girdi_ozet.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=400)
    font_path = "/usr/share/fonts/TTF/DejaVuSans.ttf"
    use_ttf = Path(font_path).is_file()
    fk = {"fontname": "tr", "fontfile": font_path} if use_ttf else {"fontname": "helv"}

    lines = [
        ("TCKN", "Ad Soyad"),
        (VALID_TCKN, "DENİZ YILMAZ" if use_ttf else "DENIZ YILMAZ"),
    ]
    col_x = [40, 220, 420]
    row_y = [50, 74, 98]
    for y in row_y:
        page.draw_line((col_x[0], y), (col_x[2], y), color=(0, 0, 0), width=1)
    for x in col_x:
        page.draw_line((x, row_y[0]), (x, row_y[-1]), color=(0, 0, 0), width=1)
    for idx, (c1, c2) in enumerate(lines):
        page.insert_text((col_x[0] + 6, row_y[idx] + 16), c1, fontsize=8, **fk)
        page.insert_text((col_x[1] + 6, row_y[idx] + 16), c2, fontsize=8, **fk)

    firm_line = (
        "ORNEK İNŞ.NAK.TAAH.SAN.VE.TİC.LTD.ŞTİ."
        if use_ttf
        else "ORNEK INS.NAK.TAAH.SAN.VE.TIC.LTD.STI."
    )
    # Tight single-line text box (~7pt height)
    page.insert_text((40, 140), firm_line, fontsize=7, **fk)
    page.insert_text(
        (40, 165), "Araç plakası: 34 KLM 45" if use_ttf else "Arac: 34 KLM 45", fontsize=9, **fk
    )
    doc.save(str(pdf_path))
    doc.close()

    # Run CLI on PDF first (creates mapping.json)
    rc_pdf = main(
        [
            str(pdf_path),
            "--profile",
            "tr-muhasebe",
            "--map-file",
            str(map_file),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc_pdf == 0
    out_pdf = out_dir / "girdi_ozet_anon.pdf"
    assert out_pdf.exists()
    assert map_file.exists()

    check_pdf = pymupdf.open(str(out_pdf))
    try:
        pdf_txt = check_pdf[0].get_text("text")
        assert VALID_TCKN not in pdf_txt
        assert "DENİZ YILMAZ" not in pdf_txt and "DENIZ YILMAZ" not in pdf_txt
        assert "NAK.TAAH" not in pdf_txt
        assert "34 KLM 45" not in pdf_txt
        assert "TCKN_01" in pdf_txt
        assert "KISI_01" in pdf_txt
        assert "FIRMA_01" in pdf_txt
        assert "PLAKA_01" in pdf_txt
    finally:
        check_pdf.close()

    # 2. Synthetic XLSX reusing the exact same mapping.json
    xlsx_path = tmp_path / "girdi_hareket.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Hareketler"
    ws.append(["Kalem", "Tutar (TL)", "Durum / Kova"])
    ws.append(
        [
            (
                "191.108.20 | UTTS (PS) | 03/11/2026-153-ORNEK İNŞ.NAK.TAAH.SAN.VE.TİC.LİMİTED Şİ"
                if use_ttf
                else "191.108.20 | UTTS (PS) | 03/11/2026-153-"
                "ORNEK INS.NAK.TAAH.SAN.VE.TIC.LIMITED SI"
            ),
            100.0,
            "UTTS (PS)",
        ]
    )
    ws.append(
        [
            (
                "05/11/2026-2026000000123-DENİZ YILMAZ"
                if use_ttf
                else "05/11/2026-2026000000123-DENIZ YILMAZ"
            ),
            200.0,
            "Cari",
        ]
    )
    ws.append(["MF 1 03/11 EKİM 2026 SU FATURA KAYDI", 50.0, "Fatura"])
    ws.append(["MF 1 04/11 06 AB 123 HGS YÜKLEME", 75.0, "HGS"])
    ws.append(["MF 584 26/11 CAN KAYA / YILDIZ ŞEKERLEME", 120.0, "Virman"])
    ws.append(["KDV MATRAHI", 300.0, "Özet"])
    ws.append(["PS 45 15/11 TOPLAM AKARYAKIT", 400.0, "Özet"])
    ws.append(["391 XML DIŞI (Z Raporu / Kantar / Fiş)", 15.0, "XML DIŞI"])
    ws.append(
        [
            "Kontrol",
            '=SUMIF(A9:A9,"391 XML DIŞI (Z Raporu / Kantar / Fiş)",B9:B9)',
            '=COUNTIF(C2:C9,"UTTS (PS)")',
        ]
    )
    wb.save(xlsx_path)
    wb.close()

    rc_xlsx = main(
        [
            str(xlsx_path),
            "--profile",
            "tr-muhasebe",
            "--map-file",
            str(map_file),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc_xlsx == 0
    out_xlsx = out_dir / "girdi_hareket_anon.xlsx"
    assert out_xlsx.exists()

    check_wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    try:
        r = check_wb["Hareketler"]
        # Headers & buckets stay untouched
        assert r["A1"].value == "Kalem"
        assert r["B1"].value == "Tutar (TL)"
        assert r["C1"].value == "Durum / Kova"
        # Pipe UTTS truncated firm reuses FIRMA_01 from PDF
        assert str(r["A2"].value) == "191.108.20 | UTTS (PS) | 03/11/2026-153-FIRMA_01"
        # Cross-file KISI_01 reused from PDF TCKN anchor
        assert str(r["A3"].value) == "05/11/2026-2026000000123-KISI_01"
        # Generic MF stays open
        assert r["A4"].value == "MF 1 03/11 EKİM 2026 SU FATURA KAYDI"
        # MF plate masked as PLAKA_02 (PLAKA_01 came from PDF)
        assert r["A5"].value == "MF 1 04/11 PLAKA_02 HGS YÜKLEME"
        # Dual-party '/' MF masks both sides and preserves prefix & separator
        dual_val = str(r["A6"].value)
        assert dual_val.startswith("MF 584 26/11 ")
        assert " / " in dual_val
        assert "CAN KAYA" not in dual_val
        assert "YILDIZ" not in dual_val
        assert "KISI_" in dual_val and "FIRMA_" in dual_val
        # Summaries & buckets untouched
        assert r["A7"].value == "KDV MATRAHI"
        assert r["A8"].value == "PS 45 15/11 TOPLAM AKARYAKIT"
        assert r["A9"].value == "391 XML DIŞI (Z Raporu / Kantar / Fiş)"
        assert r["B10"].value == '=SUMIF(A9:A9,"391 XML DIŞI (Z Raporu / Kantar / Fiş)",B9:B9)'
        assert r["C10"].value == '=COUNTIF(C2:C9,"UTTS (PS)")'
    finally:
        check_wb.close()

    # Verify mapping.json consistency across both formats
    mapping = json.loads(map_file.read_text(encoding="utf-8"))
    assert set(mapping["PLAKA"].values()) == {"PLAKA_01", "PLAKA_02"}
    assert "FIRMA_01" in mapping["FIRMA"].values()
    assert "KISI_01" in mapping["KISI"].values()
    assert "TCKN_01" in mapping["TCKN"].values()
    # No pipe or UTTS labels leaked into mapping keys
    all_keys = [k for bucket in mapping.values() for k in bucket]
    assert all("|" not in k for k in all_keys)
    assert all("utts" not in k.lower() for k in all_keys)
