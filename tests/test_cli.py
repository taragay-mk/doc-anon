from __future__ import annotations

from pathlib import Path

from doc_anon.cli import main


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


def test_cli_folder_mode_processes_pdf_and_xlsx(
    sample_pdf: Path,
    sample_xlsx: Path,
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "anon_out"
    rc = main([str(sample_pdf.parent), "--output-dir", str(out_dir)])
    assert rc == 0
    assert (out_dir / f"{sample_pdf.stem}_anon.pdf").exists()
    assert (out_dir / f"{sample_xlsx.stem}_anon.xlsx").exists()
