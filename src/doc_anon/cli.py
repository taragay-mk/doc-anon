"""Command-line interface for doc-anon."""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from rich.console import Console
from rich.table import Table

from . import __version__
from .config import load_rules
from .mapper import AnonMapper, AnonResult
from .pdf_anon import anonymize_pdf
from .xlsx_anon import anonymize_xlsx

_SUPPORTED_SUFFIXES = frozenset({".pdf", ".xlsx"})


def _parse_scale(raw: str | None) -> Decimal | None:
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip().replace(",", ".")
    try:
        factor = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"Geçersiz --scale-amounts katsayısı: '{raw}'") from exc
    if factor <= 0:
        raise ValueError("--scale-amounts katsayısı pozitif olmalıdır.")
    return factor


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="doc-anon",
        description=(
            "Metin bazlı PDF ve XLSX dosyalarındaki şirket adı ve hassas verileri "
            "deterministik şekilde anonimleştirir."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("input", type=Path, help="Anonimleştirilecek PDF/XLSX dosyası veya klasör")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Tek dosya girişi için çıktı dosya yolu",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Çıktı klasörü (klasör veya tek dosya girişinde kullanılabilir)",
    )
    parser.add_argument(
        "--rules",
        type=Path,
        default=None,
        help="TOML kural dosyası (varsayılan: belirtilmezse sadece otomatik algılayıcılar)",
    )
    parser.add_argument(
        "--map-file",
        type=Path,
        default=None,
        help="Dosyalar arası tutarlılık için UTF-8 JSON eşleme dosyası (ör. mapping.json)",
    )
    parser.add_argument(
        "--scale-amounts",
        default=None,
        help="XLSX parasal tutar hücrelerini belirtilen pozitif katsayıyla çarp (ör. 1.35)",
    )
    return parser


def _default_output_path(src: Path, output_dir: Path | None) -> Path:
    name = f"{src.stem}_anon{src.suffix.lower()}"
    if output_dir is not None:
        return output_dir / name
    return src.with_name(name)


def _collect_jobs(
    target: Path,
    output: Path | None,
    output_dir: Path | None,
) -> list[tuple[Path, Path]]:
    if not target.exists():
        raise FileNotFoundError(f"Giriş bulunamadı: {target}")

    if target.is_file():
        if target.suffix.lower() not in _SUPPORTED_SUFFIXES:
            raise ValueError(f"Desteklenmeyen dosya türü: {target.suffix} (.pdf / .xlsx beklenir)")
        if output is not None and output_dir is not None:
            raise ValueError("-o/--output ve --output-dir birlikte kullanılamaz.")
        dst = output if output is not None else _default_output_path(target, output_dir)
        if dst.resolve() == target.resolve():
            raise ValueError(f"Kaynak dosyanın üzerine yazılamaz: {target}")
        return [(target, dst)]

    if output is not None:
        raise ValueError("Klasör girişinde -o/--output yerine --output-dir kullanın.")

    files = [
        p
        for p in sorted(target.iterdir())
        if p.is_file()
        and p.suffix.lower() in _SUPPORTED_SUFFIXES
        and not p.name.startswith("~$")
        and not p.stem.endswith("_anon")
    ]
    if not files:
        raise ValueError(f"Klasörde işlenecek .pdf veya .xlsx dosyası bulunamadı: {target}")

    jobs: list[tuple[Path, Path]] = []
    for src in files:
        dst = _default_output_path(src, output_dir)
        if dst.resolve() == src.resolve():
            raise ValueError(f"Kaynak dosyanın üzerine yazılamaz: {src}")
        jobs.append((src, dst))
    return jobs


def _render_summary(console: Console, results: list[AnonResult]) -> None:
    table = Table(title="doc-anon Özet", show_header=True, header_style="bold cyan")
    table.add_column("Dosya", style="bold")
    table.add_column("VKN", justify="right")
    table.add_column("TCKN", justify="right")
    table.add_column("IBAN", justify="right")
    table.add_column("MERSİS", justify="right")
    table.add_column("Şirket/Diğer", justify="right")
    table.add_column("E-Posta", justify="right")
    table.add_column("Tel", justify="right")
    table.add_column("Uyarı", style="yellow")

    for item in results:
        c = item.counts
        other = sum(c.get(cat, 0) for cat in ("FIRMA", "KISI", "ADRES", "OZEL"))
        warn_text = "; ".join(item.warnings) if item.warnings else "-"
        table.add_row(
            item.output_path.name,
            str(c.get("VKN", 0)),
            str(c.get("TCKN", 0)),
            str(c.get("IBAN", 0)),
            str(c.get("MERSIS", 0)),
            str(other),
            str(c.get("EPOSTA", 0)),
            str(c.get("TEL", 0)),
            warn_text,
        )

    console.print(table)
    console.print(f"[bold green]✓ {len(results)} dosya anonimleştirildi.[/bold green]")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()

    try:
        scale_factor = _parse_scale(args.scale_amounts)
        rules = load_rules(args.rules)
        mapper = AnonMapper.load(args.map_file) if args.map_file is not None else AnonMapper()
        jobs = _collect_jobs(args.input, args.output, args.output_dir)

        results: list[AnonResult] = []
        for src, dst in jobs:
            if src.suffix.lower() == ".pdf":
                results.append(anonymize_pdf(src, dst, rules, mapper))
            else:
                results.append(anonymize_xlsx(src, dst, rules, mapper, scale_amounts=scale_factor))

        if args.map_file is not None:
            mapper.save(args.map_file)
    except Exception as exc:
        console.print(f"[bold red]Hata:[/bold red] {exc}")
        return 1

    _render_summary(console, results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
