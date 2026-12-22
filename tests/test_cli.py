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
    _make_simple_xlsx(src, "Ödeme Kaan Yavuz tarafından Yıldızlar Grubu hesabına yapıldı.")
    out = tmp_path / "serbest_anon.xlsx"

    fake_response = _FakeHTTPResponse(
        {
            "message": {
                "content": json.dumps(
                    {
                        "companies": ["Yıldızlar Grubu"],
                        "persons": ["Kaan Yavuz"],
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
        assert "Kaan Yavuz" not in val
        assert "Yıldızlar Grubu" not in val
        assert "KISI_01" in val
        assert "FIRMA_01" in val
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
