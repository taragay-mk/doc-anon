from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

import openpyxl

from doc_anon.cli import main


def _make_simple_xlsx(path: Path, text: str) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = text
    wb.save(path)
    wb.close()


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def test_cli_refuses_to_overwrite_source_file(sample_pdf: Path) -> None:
    rc = main([str(sample_pdf), "-o", str(sample_pdf)])
    assert rc == 1


def test_cli_runs_on_file_and_saves_mapping(sample_pdf: Path, tmp_path: Path) -> None:
    out_pdf = tmp_path / "out" / "clean.pdf"
    map_file = tmp_path / "mapping.json"
    rules_file = tmp_path / "rules.toml"
    rules_file.write_text(
        '[companies]\n"ORNEK TICARET A.S." = ""\n',
        encoding="utf-8",
    )

    rc = main(
        [
            str(sample_pdf),
            "-o",
            str(out_pdf),
            "--rules",
            str(rules_file),
            "--map-file",
            str(map_file),
        ]
    )
    assert rc == 0
    assert out_pdf.exists()
    assert map_file.exists()
    assert "FIRMA_01" in map_file.read_text(encoding="utf-8")


def test_cli_accepts_multiple_xlsx_files(tmp_path: Path) -> None:
    f1 = tmp_path / "a.xlsx"
    f2 = tmp_path / "b.xlsx"
    _make_simple_xlsx(f1, "ORNEK METAL A.Ş.")
    _make_simple_xlsx(f2, "Marmara Lojistik LTD. ŞTİ.")

    out_dir = tmp_path / "out"
    rc = main([str(f1), str(f2), "--output-dir", str(out_dir)])
    assert rc == 0
    assert (out_dir / "a_anon.xlsx").exists()
    assert (out_dir / "b_anon.xlsx").exists()


def test_cli_expands_literal_glob_and_rejects_unmatched_glob(tmp_path: Path) -> None:
    _make_simple_xlsx(tmp_path / "rapor1.xlsx", "ORNEK METAL A.Ş.")
    _make_simple_xlsx(tmp_path / "rapor2.xlsx", "Marmara Lojistik LTD. ŞTİ.")

    out_dir = tmp_path / "glob_out"
    rc = main([str(tmp_path / "*.xlsx"), "--output-dir", str(out_dir)])
    assert rc == 0
    assert (out_dir / "rapor1_anon.xlsx").exists()
    assert (out_dir / "rapor2_anon.xlsx").exists()

    rc_miss = main([str(tmp_path / "*.doesnotexist")])
    assert rc_miss == 1


def test_cli_folder_mode_processes_pdf_xlsx_and_warns_on_legacy_xls(
    sample_pdf: Path,
    sample_xlsx: Path,
    tmp_path: Path,
    capsys,
) -> None:
    legacy_xls = sample_pdf.parent / "eski_dosya.xls"
    legacy_xls.write_bytes(b"LEGACY_XLS")

    out_dir = tmp_path / "anon_out"
    rc = main([str(sample_pdf.parent), "--output-dir", str(out_dir)])
    captured = capsys.readouterr().out
    assert rc == 0
    assert (out_dir / f"{sample_pdf.stem}_anon.pdf").exists()
    assert (out_dir / f"{sample_xlsx.stem}_anon.xlsx").exists()
    assert "Atlandı" in captured
    assert ".xlsx" in captured


def test_cli_refuses_output_flag_with_multiple_files_or_folder(
    sample_pdf: Path,
    sample_xlsx: Path,
    tmp_path: Path,
    capsys,
) -> None:
    rc_multi = main([str(sample_pdf), str(sample_xlsx), "-o", str(tmp_path / "single.pdf")])
    assert rc_multi == 1
    assert "--output-dir" in capsys.readouterr().out

    rc_dir = main([str(sample_pdf.parent), "-o", str(tmp_path / "single.pdf")])
    assert rc_dir == 1
    assert "--output-dir" in capsys.readouterr().out


def test_cli_dry_run_writes_no_files_or_mapping(tmp_path: Path, capsys) -> None:
    src = tmp_path / "preview.xlsx"
    _make_simple_xlsx(src, "Satıcı: ORNEK METAL A.Ş. Yetkili: Mehmet Yılmaz")
    map_file = tmp_path / "mapping.json"
    out_dir = tmp_path / "dry_out"

    rc = main(
        [
            str(src),
            "--dry-run",
            "--output-dir",
            str(out_dir),
            "--map-file",
            str(map_file),
        ]
    )
    out_text = capsys.readouterr().out
    assert rc == 0
    assert not out_dir.exists()
    assert not (tmp_path / "preview_anon.xlsx").exists()
    assert not map_file.exists()
    assert "Önizleme" in out_text
    assert "FIRMA_01" in out_text
    assert "KISI_01" in out_text


def test_cli_missing_rules_file_falls_back_to_zero_config(tmp_path: Path, capsys) -> None:
    src = tmp_path / "zero.xlsx"
    _make_simple_xlsx(src, "ORNEK METAL A.Ş.")
    missing_rules = tmp_path / "yok.toml"

    rc = main([str(src), "--rules", str(missing_rules)])
    out_text = capsys.readouterr().out
    assert rc == 0
    assert "Uyarı" in out_text
    assert (tmp_path / "zero_anon.xlsx").exists()


def test_cli_ollama_ner_mocked_and_connection_error(tmp_path: Path, capsys) -> None:
    src = tmp_path / "serbest.xlsx"
    _make_simple_xlsx(src, "MF 66 23/11 DENİZ YILMAZ")
    out = tmp_path / "serbest_anon.xlsx"

    fake_response = _FakeHTTPResponse(
        {
            "message": {
                "content": json.dumps(
                    {
                        "classifications": [
                            {"text": "DENİZ YILMAZ", "label": "KISI"},
                        ]
                    },
                    ensure_ascii=False,
                )
            }
        }
    )
    with patch("urllib.request.urlopen", return_value=fake_response):
        rc = main([str(src), "-o", str(out), "--ollama-model", "gemma4:e4b"])

    assert rc == 0
    wb = openpyxl.load_workbook(out)
    try:
        val = str(wb.active["A1"].value)
        assert "DENİZ YILMAZ" not in val
        assert val == "MF 66 23/11 KISI_01"
    finally:
        wb.close()

    with patch(
        "urllib.request.urlopen",
        side_effect=urllib.error.URLError("Connection refused"),
    ):
        rc_err = main([str(src), "--dry-run", "--ollama-model", "gemma4:e4b"])

    err_out = capsys.readouterr().out
    assert rc_err == 1
    assert "Hata" in err_out
    assert "Ollama" in err_out


def test_cli_profile_flag_and_dry_run_source_column(tmp_path: Path, monkeypatch) -> None:
    from rich.console import Console

    import doc_anon.cli as cli_mod

    src = tmp_path / "profil_test.xlsx"
    _make_simple_xlsx(src, "191.108.20 | UTTS (PS) | 03/11/2026-153-ORNEK AKARYAKIT")

    console = Console(width=120, record=True, force_terminal=False)
    monkeypatch.setattr(cli_mod, "Console", lambda: console)
    rc = main([str(src), "--profile", "tr-muhasebe", "--dry-run"])
    out_text = console.export_text()
    assert rc == 0
    assert "Kaynak" in out_text
    assert "bucket_rule" in out_text
    assert "FIRMA_01" in out_text

    # Generic profile also executes cleanly
    console_gen = Console(width=120, record=True, force_terminal=False)
    monkeypatch.setattr(cli_mod, "Console", lambda: console_gen)
    rc_gen = main([str(src), "--profile", "generic", "--dry-run"])
    assert rc_gen == 0


def test_cli_narrow_and_wide_terminal_rendering_preserves_full_filenames(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import pymupdf
    from rich.console import Console

    import doc_anon.cli as cli_mod

    pdf_name = "KURUMSAL_MALI_TABLO_2026_11_DETAYLI_OZET_taslak.pdf"
    xlsx_name = "KURUMSAL_MALI_TABLO_2026_11_DETAYLI_OZET_taslak.xlsx"

    pdf_path = tmp_path / pdf_name
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), "ORNEK METAL SAN. VE TIC. A.S.", fontsize=11)
    doc.save(str(pdf_path))
    doc.close()

    xlsx_path = tmp_path / xlsx_name
    _make_simple_xlsx(
        xlsx_path,
        "25/11/2026-SP92026001777254-Ornek Satış ve Dijital İş Servisleri A.Ş.",
    )

    legacy_xls = tmp_path / "eski_kopya.xls"
    legacy_xls.write_bytes(b"LEGACY")

    empty_xlsx = tmp_path / "bos_eslesmesiz.xlsx"
    _make_simple_xlsx(empty_xlsx, "Sadece aciklama satiri")

    # Narrow terminal (width=90)
    narrow_console = Console(width=90, record=True, force_terminal=False)
    monkeypatch.setattr(cli_mod, "Console", lambda: narrow_console)
    rc_narrow = main([str(pdf_path), str(xlsx_path), str(empty_xlsx), str(legacy_xls), "--dry-run"])
    narrow_out = narrow_console.export_text()

    assert rc_narrow == 0
    assert pdf_name in narrow_out
    assert xlsx_name in narrow_out
    assert "…" not in narrow_out
    assert "[1/3]" in narrow_out
    assert "[2/3]" in narrow_out
    assert "(eşleşme yok" in narrow_out
    assert "MRS = MERSİS" in narrow_out
    assert "eski_kopya.xls" in narrow_out
    assert "önce .xlsx biçimine dönüştürün" in narrow_out
    assert "Ornek Satış ve Dijital İş Servisleri A.Ş." in narrow_out or (
        "Ornek Satış ve Dijital İş" in narrow_out and "Servisleri A.Ş." in narrow_out
    )

    # Wide terminal (width=160)
    wide_console = Console(width=160, record=True, force_terminal=False)
    monkeypatch.setattr(cli_mod, "Console", lambda: wide_console)
    rc_wide = main([str(pdf_path), str(xlsx_path), "--dry-run"])
    wide_out = wide_console.export_text()

    assert rc_wide == 0
    assert pdf_name in wide_out
    assert xlsx_name in wide_out
    assert "MERSİS" in wide_out
    assert "…" not in wide_out
