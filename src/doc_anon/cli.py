"""Command-line interface for doc-anon."""

from __future__ import annotations

import argparse
import glob
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import __version__
from .config import load_profile, load_rules
from .mapper import AnonMapper, AnonResult
from .ollama_ner import DEFAULT_OLLAMA_TIMEOUT, DEFAULT_OLLAMA_URL, OllamaError
from .pdf_anon import anonymize_pdf
from .xlsx_anon import anonymize_xlsx

_SUPPORTED_SUFFIXES = frozenset({".pdf", ".xlsx", ".xlsm"})
_LEGACY_XLS_SUFFIX = ".xls"
_LEGACY_XLS_WARNING = "Eski .xls biçimi desteklenmiyor; önce .xlsx biçimine dönüştürün."
_GLOB_CHARS = frozenset("*?[")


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
            "Metin bazlı PDF, XLSX ve XLSM dosyalarındaki şirket adı, kişi adı ve hassas "
            "verileri varsayılan sıfır ayarlı otomatik tespit ve deterministik takma adlarla "
            "anonimleştirir."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "inputs",
        nargs="+",
        type=str,
        help="Anonimleştirilecek PDF/XLSX/XLSM dosya(ları), glob deseni veya klasör(ler)",
    )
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
        help="Çıktı klasörü (tekli, çoklu veya klasör girişinde kullanılabilir)",
    )
    parser.add_argument(
        "--rules",
        type=Path,
        default=None,
        help="Opsiyonel TOML kural dosyası (verilmezse/yoksa/boşsa otomatik tespit kullanılır)",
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
        help="XLSX/XLSM parasal tutar hücrelerini belirtilen pozitif katsayıyla çarp (ör. 1.35)",
    )
    parser.add_argument(
        "--aggressive-names",
        action="store_true",
        help="Etiket olmadan 2–4 kelimelik Türkçe kişi adı adaylarını da yakala (sıkı mod)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Hiçbir dosya (mapping.json dahil) yazmadan tespit edilen varlıkları önizle",
    )
    parser.add_argument(
        "--ollama-model",
        default=None,
        help="Opsiyonel yerel Ollama NER model adı (varsayılan: kapalı; ör. qwen3, gemma4)",
    )
    parser.add_argument(
        "--ollama-url",
        default=DEFAULT_OLLAMA_URL,
        help=f"Ollama sunucu adresi (varsayılan: {DEFAULT_OLLAMA_URL})",
    )
    parser.add_argument(
        "--profile",
        default="tr-muhasebe",
        choices=("tr-muhasebe", "generic"),
        help="Yerleşik alan profili (varsayılan: tr-muhasebe)",
    )
    parser.add_argument(
        "--ollama-timeout",
        type=float,
        default=DEFAULT_OLLAMA_TIMEOUT,
        help=f"Ollama istek zaman aşımı saniyesi (varsayılan: {int(DEFAULT_OLLAMA_TIMEOUT)})",
    )
    return parser


def _default_output_path(src: Path, output_dir: Path | None) -> Path:
    name = f"{src.stem}_anon{src.suffix.lower()}"
    if output_dir is not None:
        return output_dir / name
    return src.with_name(name)


def _has_glob_pattern(raw: str) -> bool:
    return any(ch in _GLOB_CHARS for ch in raw)


def _is_temp_or_output(path: Path) -> bool:
    return path.name.startswith("~$") or path.stem.endswith("_anon")


def _resolve_inputs(
    raw_inputs: list[str],
    output: Path | None,
    output_dir: Path | None,
    *,
    dry_run: bool,
) -> tuple[list[tuple[Path, Path, list[str]]], list[AnonResult]]:
    """Resolve file paths, glob patterns, and directories into jobs and skipped warnings."""
    if output is not None and output_dir is not None:
        raise ValueError("-o/--output ve --output-dir birlikte kullanılamaz.")

    seen_resolved: set[Path] = set()
    candidates: list[tuple[Path, bool, list[str]]] = []  # (path, is_explicit, initial_warnings)
    skipped_results: list[AnonResult] = []
    saw_directory = False

    def _add_candidate(path: Path, *, explicit: bool) -> None:
        resolved = path.resolve()
        if resolved in seen_resolved:
            return
        seen_resolved.add(resolved)
        suffix = path.suffix.lower()
        if suffix == _LEGACY_XLS_SUFFIX:
            skipped_results.append(
                AnonResult(
                    source_path=path,
                    output_path=path,
                    status="Atlandı",
                    warnings=[_LEGACY_XLS_WARNING],
                )
            )
            return
        if suffix not in _SUPPORTED_SUFFIXES:
            if explicit:
                raise ValueError(
                    f"Desteklenmeyen dosya türü: {path.suffix or '(uzantısız)'} "
                    "(.pdf / .xlsx / .xlsm beklenir)"
                )
            return
        init_warnings: list[str] = []
        if path.stem.endswith("_anon"):
            if explicit:
                init_warnings.append(
                    "Dosya zaten '_anon' son ekine sahip; doğrudan istendiği için işlendi."
                )
            else:
                return
        candidates.append((path, explicit, init_warnings))

    def _scan_directory(directory: Path) -> None:
        nonlocal saw_directory
        saw_directory = True
        for entry in sorted(directory.iterdir(), key=lambda p: p.name.casefold()):
            if not entry.is_file() or entry.name.startswith("~$"):
                continue
            suffix = entry.suffix.lower()
            if suffix == _LEGACY_XLS_SUFFIX or (
                suffix in _SUPPORTED_SUFFIXES and not _is_temp_or_output(entry)
            ):
                _add_candidate(entry, explicit=False)

    for raw in raw_inputs:
        path = Path(raw)
        if path.exists():
            if path.is_dir():
                _scan_directory(path)
            else:
                _add_candidate(path, explicit=True)
        elif _has_glob_pattern(raw):
            matches = sorted(glob.glob(raw))
            if not matches:
                raise FileNotFoundError(f"Glob deseniyle eşleşen dosya bulunamadı: {raw}")
            for match_str in matches:
                match_path = Path(match_str)
                if match_path.is_dir():
                    _scan_directory(match_path)
                elif match_path.is_file() and not match_path.name.startswith("~$"):
                    suffix = match_path.suffix.lower()
                    if suffix == _LEGACY_XLS_SUFFIX or (
                        suffix in _SUPPORTED_SUFFIXES and not match_path.stem.endswith("_anon")
                    ):
                        _add_candidate(match_path, explicit=False)
        else:
            raise FileNotFoundError(f"Giriş bulunamadı: {raw}")

    if not candidates and not skipped_results:
        raise ValueError("İşlenecek .pdf, .xlsx veya .xlsm dosyası bulunamadı.")

    if output is not None and (saw_directory or len(candidates) > 1):
        raise ValueError(
            "Birden fazla dosya veya klasör girişinde -o/--output kullanılamaz; "
            "lütfen --output-dir kullanın."
        )

    jobs: list[tuple[Path, Path, list[str]]] = []
    for src, _explicit, init_warnings in candidates:
        dst = output if output is not None else _default_output_path(src, output_dir)
        if not dry_run and dst.resolve() == src.resolve():
            raise ValueError(f"Kaynak dosyanın üzerine yazılamaz: {src}")
        jobs.append((src, dst, init_warnings))

    return jobs, skipped_results


def _render_dry_run_details(console: Console, results: list[AnonResult]) -> None:
    preview_items = [item for item in results if item.status == "Önizleme"]
    if not preview_items:
        console.print("[yellow]Önizlenecek eşleşme bulunamadı.[/yellow]")
        return

    total = len(preview_items)
    console.print("[bold magenta]doc-anon Önizleme (--dry-run)[/bold magenta]")
    for idx, item in enumerate(preview_items, start=1):
        header = (
            f"\n[bold magenta]{escape(f'[{idx}/{total}]')}[/bold magenta] "
            f"[bold]{escape(item.source_path.name)}[/bold]"
        )
        console.print(header, soft_wrap=True)

        if not item.previews:
            if item.warnings:
                console.print(
                    f"  [yellow](eşleşme yok — {escape('; '.join(item.warnings))})[/yellow]",
                    soft_wrap=True,
                )
            else:
                console.print("  [dim](eşleşme yok)[/dim]")
            continue

        detail_table = Table(
            show_header=True,
            header_style="bold magenta",
            expand=True,
            padding=(0, 1),
        )
        detail_table.add_column("Tür", style="cyan", no_wrap=True)
        detail_table.add_column("Tespit Edilen Metin", ratio=1, overflow="fold")
        detail_table.add_column("Önerilen Takma Ad", style="green", no_wrap=True)
        detail_table.add_column("Kaynak", style="dim", no_wrap=True)
        detail_table.add_column("Adet", justify="right", no_wrap=True)

        for preview in item.previews:
            detail_table.add_row(
                preview.category,
                preview.raw_text,
                preview.alias,
                preview.source or "-",
                str(preview.count),
            )
        console.print(detail_table)


def _render_summary(console: Console, results: list[AnonResult], *, dry_run: bool) -> None:
    is_narrow = console.width < 140
    table = Table(
        title="doc-anon Özet",
        show_header=True,
        header_style="bold cyan",
        padding=(0, 1),
        caption="MRS = MERSİS" if is_narrow else None,
        caption_justify="left",
    )
    if is_narrow:
        table.add_column("#", style="bold", justify="right", no_wrap=True)
        table.add_column("Durum", no_wrap=True)
        table.add_column("Firma", justify="right", no_wrap=True)
        table.add_column("Kişi", justify="right", no_wrap=True)
        table.add_column("VKN", justify="right", no_wrap=True)
        table.add_column("TCKN", justify="right", no_wrap=True)
        table.add_column("IBAN", justify="right", no_wrap=True)
        table.add_column("MRS", justify="right", no_wrap=True)
        table.add_column("Mail", justify="right", no_wrap=True)
        table.add_column("Tel", justify="right", no_wrap=True)
    else:
        table.add_column("Dosya", style="bold", overflow="fold")
        table.add_column("Durum", no_wrap=True)
        table.add_column("Firma", justify="right", no_wrap=True)
        table.add_column("Kişi", justify="right", no_wrap=True)
        table.add_column("VKN", justify="right", no_wrap=True)
        table.add_column("TCKN", justify="right", no_wrap=True)
        table.add_column("IBAN", justify="right", no_wrap=True)
        table.add_column("MERSİS", justify="right", no_wrap=True)
        table.add_column("E-posta", justify="right", no_wrap=True)
        table.add_column("Telefon", justify="right", no_wrap=True)

    status_styles = {
        "İşlendi": "[green]İşlendi[/green]",
        "Önizleme": "[magenta]Önizleme[/magenta]",
        "Atlandı": "[yellow]Atlandı[/yellow]",
        "Hata": "[red]Hata[/red]",
    }

    display_names: list[str] = []
    for idx, item in enumerate(results, start=1):
        c = item.counts
        display_name = item.output_path.name if item.status == "İşlendi" else item.source_path.name
        display_names.append(display_name)
        first_col = str(idx) if is_narrow else display_name
        table.add_row(
            first_col,
            status_styles.get(item.status, item.status),
            str(c.get("FIRMA", 0)),
            str(c.get("KISI", 0)),
            str(c.get("VKN", 0)),
            str(c.get("TCKN", 0)),
            str(c.get("IBAN", 0)),
            str(c.get("MERSIS", 0)),
            str(c.get("EPOSTA", 0)),
            str(c.get("TEL", 0)),
        )

    console.print(table)
    if is_narrow:
        for idx, name in enumerate(display_names, start=1):
            console.print(f"[bold]{escape(f'[{idx}]')}[/bold] {escape(name)}", soft_wrap=True)

    for idx, item in enumerate(results, start=1):
        if item.warnings:
            color = "red" if item.status == "Hata" else "yellow"
            console.print(
                f"[{color}]{escape(f'[{idx}]')} {escape(item.source_path.name)}:[/{color}] "
                f"{escape('; '.join(item.warnings))}",
                soft_wrap=True,
            )

    processed = sum(1 for r in results if r.status in ("İşlendi", "Önizleme"))
    skipped = sum(1 for r in results if r.status == "Atlandı")
    failed = sum(1 for r in results if r.status == "Hata")
    if dry_run:
        console.print(
            f"[bold magenta]Önizleme tamamlandı:[/bold magenta] {processed} dosya "
            f"(hiçbir dosya yazılmadı), {skipped} atlandı, {failed} hata."
        )
    elif failed == 0:
        console.print(
            f"[bold green]✓ {processed} dosya işlendi[/bold green]"
            + (f", {skipped} dosya atlandı." if skipped else ".")
        )
    else:
        console.print(
            f"[bold red]{failed} dosya hatalı[/bold red], {processed} işlendi, {skipped} atlandı."
        )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()

    try:
        scale_factor = _parse_scale(args.scale_amounts)
        if args.rules is not None and not args.rules.is_file():
            console.print(
                f"[yellow]Uyarı:[/yellow] Kural dosyası bulunamadı ({args.rules}); "
                "sıfır ayarlı otomatik tespit ile devam ediliyor."
            )
        rules = load_rules(args.rules)
        active_profile = load_profile(args.profile)
        if args.aggressive_names:
            rules.aggressive_names = True
        mapper = AnonMapper.load(args.map_file) if args.map_file is not None else AnonMapper()
        jobs, skipped_results = _resolve_inputs(
            args.inputs,
            args.output,
            args.output_dir,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        console.print(f"[bold red]Hata:[/bold red] {exc}")
        return 1

    results: list[AnonResult] = []
    has_errors = False
    ollama_disabled_reason: str | None = None

    for src, dst, init_warnings in jobs:
        active_model = args.ollama_model if ollama_disabled_reason is None else None
        extra_warnings = list(init_warnings)
        if args.ollama_model and ollama_disabled_reason is not None:
            extra_warnings.append("Ollama devre dışı bırakıldı (önceki hata nedeniyle)")
        try:
            if src.suffix.lower() == ".pdf":
                res = anonymize_pdf(
                    src,
                    dst,
                    rules,
                    mapper,
                    dry_run=args.dry_run,
                    ollama_model=active_model,
                    ollama_url=args.ollama_url,
                    ollama_timeout=args.ollama_timeout,
                    profile=active_profile,
                )
            else:
                res = anonymize_xlsx(
                    src,
                    dst,
                    rules,
                    mapper,
                    scale_amounts=scale_factor,
                    dry_run=args.dry_run,
                    ollama_model=active_model,
                    ollama_url=args.ollama_url,
                    ollama_timeout=args.ollama_timeout,
                    profile=active_profile,
                )
            if extra_warnings:
                res.warnings = [*extra_warnings, *res.warnings]
            results.append(res)
        except OllamaError as exc:
            has_errors = True
            if exc.fatal and ollama_disabled_reason is None:
                ollama_disabled_reason = str(exc)
                console.print(
                    "[bold yellow]Uyarı:[/bold yellow] Ollama devre kesici açıldı; "
                    f"kalan dosyalar için Ollama atlanacak. Neden: {exc}"
                )
            results.append(
                AnonResult(
                    source_path=src,
                    output_path=dst,
                    status="Hata",
                    warnings=[*extra_warnings, str(exc)],
                )
            )
        except Exception as exc:
            has_errors = True
            results.append(
                AnonResult(
                    source_path=src,
                    output_path=dst,
                    status="Hata",
                    warnings=[*extra_warnings, str(exc)],
                )
            )

    results.extend(skipped_results)

    if (
        not args.dry_run
        and args.map_file is not None
        and any(r.status == "İşlendi" for r in results)
    ):
        try:
            mapper.save(args.map_file)
        except Exception as exc:
            console.print(f"[bold red]Hata:[/bold red] Eşleme dosyası yazılamadı: {exc}")
            has_errors = True

    if args.dry_run:
        _render_dry_run_details(console, results)
    _render_summary(console, results, dry_run=args.dry_run)
    return 1 if has_errors else 0


if __name__ == "__main__":
    sys.exit(main())
