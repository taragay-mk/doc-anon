"""XLSX/XLSM anonymizer preserving workbook structure, macros, and formulas."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import openpyxl
from openpyxl.comments import Comment
from openpyxl.worksheet.worksheet import Worksheet

from .config import AnonRules, ProfileConfig
from .entities import is_valid_person_candidate
from .mapper import AnonMapper, AnonResult, normalize_whitespace, tr_ascii_fold
from .ollama_ner import DEFAULT_OLLAMA_TIMEOUT, DEFAULT_OLLAMA_URL
from .pipeline import PipelineContext
from .table_context import extract_id_from_value, extract_table_party_entities

_FORBIDDEN_SHEET_CHARS_RE = re.compile(r"[\\/*?:\[\]]+")
_QUOTED_FORMAT_RE = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.')
_DATE_TOKEN_RE = re.compile(r"[ydhms]", re.IGNORECASE)
_EXCEL_MAX_SHEET_LEN = 31


def _sanitize_sheet_title(title: str, used_titles: set[str]) -> str:
    cleaned = _FORBIDDEN_SHEET_CHARS_RE.sub("_", title).strip(" '") or "Sheet"
    base = cleaned[:_EXCEL_MAX_SHEET_LEN]
    candidate = base
    counter = 2
    while candidate.casefold() in used_titles:
        suffix = f"_{counter}"
        candidate = f"{base[: _EXCEL_MAX_SHEET_LEN - len(suffix)]}{suffix}"
        counter += 1
    used_titles.add(candidate.casefold())
    return candidate


def _is_date_or_percent_format(number_format: str | None) -> bool:
    if not number_format or number_format in ("General", "@"):
        return False
    stripped = _QUOTED_FORMAT_RE.sub("", number_format)
    return "%" in stripped or bool(_DATE_TOKEN_RE.search(stripped))


def _should_scale_cell(value: object, number_format: str | None) -> bool:
    if isinstance(value, (bool, dt.datetime, dt.date, dt.time)):
        return False
    if not isinstance(value, (int, float, Decimal)):
        return False
    if isinstance(value, int) and 1990 <= value <= 2050:
        return False
    if extract_id_from_value(value, number_format=number_format) is not None:
        return False
    return not _is_date_or_percent_format(number_format)


def _scale_numeric_value(value: int | float | Decimal, factor: Decimal) -> float | int:
    scaled = Decimal(str(value)) * factor
    if isinstance(value, int) and scaled == scaled.to_integral_value():
        return int(scaled)
    return float(scaled.quantize(Decimal("0.01")))


def _rewrite_sheet_refs(formula: str, rename_map: dict[str, str]) -> str:
    result = formula
    for old_name, new_name in sorted(rename_map.items(), key=lambda kv: -len(kv[0])):
        escaped_old = re.escape(old_name.replace("'", "''"))
        quoted_new = "'" + new_name.replace("'", "''") + "'"
        result = re.sub(rf"'{escaped_old}'!", lambda _, repl=quoted_new: f"{repl}!", result)
        if re.fullmatch(r"[A-Za-z0-9_.]+", old_name):
            result = re.sub(
                rf"(?<![A-Za-z0-9_']){re.escape(old_name)}!",
                lambda _, repl=quoted_new: f"{repl}!",
                result,
            )
    return result


def _anonymize_header_footer(ws: Worksheet, ctx: PipelineContext, *, dry_run: bool) -> None:
    for attr in (
        "oddHeader",
        "oddFooter",
        "evenHeader",
        "evenFooter",
        "firstHeader",
        "firstFooter",
    ):
        section = getattr(ws, attr, None)
        if section is None:
            continue
        for side in ("left", "center", "right"):
            part = getattr(section, side, None)
            if part is not None and isinstance(part.text, str) and part.text:
                new_text = ctx.anonymize_text_value(part.text)
                if not dry_run and new_text != part.text:
                    part.text = new_text


def _clear_workbook_metadata(wb: openpyxl.Workbook) -> None:
    props = wb.properties
    props.creator = ""
    props.lastModifiedBy = ""
    props.title = ""
    props.subject = ""
    props.keywords = ""
    props.description = ""


def _is_person_label_cell(val: object, profile: ProfileConfig) -> bool:
    if not isinstance(val, str) or not profile.xlsx_person_adjacent_labels:
        return False
    cleaned = re.sub(r"[:\-–—]+$", "", normalize_whitespace(tr_ascii_fold(val))).strip()
    return cleaned in profile.xlsx_person_adjacent_labels


def _collect_workbook_context(wb: openpyxl.Workbook, ctx: PipelineContext) -> None:
    """Pass 1: populate ``ctx`` with VKN/TCKN anchors, segmented parties, and ambiguous bodies."""
    sheet_data: list[tuple[list[list[object]], list[list[str | None]]]] = []
    for ws in wb.worksheets:
        row_cells = list(ws.iter_rows())
        rows = [[cell.value for cell in row] for row in row_cells]
        formats = [[cell.number_format for cell in row] for row in row_cells]
        if not rows:
            continue
        sheet_data.append((rows, formats))
        comps, pers = extract_table_party_entities(
            rows,
            whitelist=ctx.base_rules.whitelist,
            number_formats=formats,
            profile=ctx.profile,
        )
        ctx.merge_entities(comps, pers, "table_anchor")

    for rows, formats in sheet_data:
        ctx.ingest_segmented_rows(rows, number_formats=formats)


def _find_adjacent_person_coords(ws: Worksheet, ctx: PipelineContext) -> set[str]:
    if not ctx.effective_rules.detectors.detect_persons:
        return set()
    whitelist_folded = {
        normalize_whitespace(tr_ascii_fold(w)) for w in ctx.effective_rules.whitelist if w.strip()
    }
    coords: set[str] = set()
    rows = list(ws.iter_rows())
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row):
            if not _is_person_label_cell(cell.value, ctx.profile):
                continue
            for nr, nc in ((r_idx, c_idx + 1), (r_idx + 1, c_idx)):
                if nr >= len(rows) or nc >= len(rows[nr]):
                    continue
                neighbor = rows[nr][nc]
                n_val = neighbor.value
                if (
                    isinstance(n_val, str)
                    and not n_val.startswith("=")
                    and is_valid_person_candidate(n_val, profile=ctx.profile)
                    and normalize_whitespace(tr_ascii_fold(n_val)) not in whitelist_folded
                ):
                    coords.add(neighbor.coordinate)
    return coords


def _process_string_cell(
    cell: object,
    ctx: PipelineContext,
    adjacent_person_coords: set[str],
    formula_warning_coords: list[str],
    *,
    dry_run: bool,
) -> None:
    val = cell.value  # type: ignore[attr-defined]
    if val.startswith("="):
        if ctx.detect_spans(val):
            formula_warning_coords.append(cell.coordinate)  # type: ignore[attr-defined]
        return
    new_val = ctx.anonymize_text_value(val)
    if new_val == val and cell.coordinate in adjacent_person_coords:  # type: ignore[attr-defined]
        alias = ctx.mapper.get_or_create("KISI", val)
        ctx.record_hit("KISI", val, alias, "table_anchor")
        new_val = alias
    if not dry_run and new_val != val:
        cell.value = new_val  # type: ignore[attr-defined]


def _process_numeric_cell(
    cell: object,
    ctx: PipelineContext,
    scale_amounts: Decimal | None,
    *,
    dry_run: bool,
) -> None:
    val = cell.value  # type: ignore[attr-defined]
    id_info = extract_id_from_value(val, number_format=cell.number_format)  # type: ignore[attr-defined]
    if id_info is not None:
        id_kind, digits = id_info
        enabled = (
            ctx.effective_rules.detectors.tckn
            if id_kind == "TCKN"
            else ctx.effective_rules.detectors.vkn
        )
        if enabled:
            alias = ctx.mapper.get_or_create(id_kind, digits)
            ctx.record_hit(id_kind, digits, alias, "checksum")
            if not dry_run:
                cell.value = alias  # type: ignore[attr-defined]
    elif (
        not dry_run and scale_amounts is not None and _should_scale_cell(val, cell.number_format)  # type: ignore[attr-defined]
    ):
        cell.value = _scale_numeric_value(val, scale_amounts)  # type: ignore[attr-defined]


def _anonymize_cell_comment(cell: object, ctx: PipelineContext, *, dry_run: bool) -> None:
    if cell.comment is None:  # type: ignore[attr-defined]
        return
    c_text = cell.comment.text or ""  # type: ignore[attr-defined]
    c_author = cell.comment.author or ""  # type: ignore[attr-defined]
    new_text = ctx.anonymize_text_value(c_text)
    new_author = ctx.anonymize_text_value(c_author)
    if not dry_run and (new_text != c_text or new_author != c_author):
        cell.comment = Comment(new_text, new_author or "")  # type: ignore[attr-defined]


def _format_formula_warning_ref(coords: list[str]) -> str:
    if len(coords) == 1:
        return coords[0]
    if len(coords) <= 4:
        return ", ".join(coords)
    return f"{coords[0]}..{coords[-1]} ({len(coords)} hücre)"


def _anonymize_sheet_cells(
    ws: Worksheet,
    ctx: PipelineContext,
    scale_amounts: Decimal | None,
    *,
    dry_run: bool,
) -> None:
    adjacent_person_coords = _find_adjacent_person_coords(ws, ctx)
    formula_warning_coords: list[str] = []
    for row in ws.iter_rows():
        for cell in row:
            val = cell.value
            if isinstance(val, str):
                _process_string_cell(
                    cell, ctx, adjacent_person_coords, formula_warning_coords, dry_run=dry_run
                )
            elif not isinstance(val, bool) and isinstance(val, (int, float, Decimal)):
                _process_numeric_cell(cell, ctx, scale_amounts, dry_run=dry_run)
            _anonymize_cell_comment(cell, ctx, dry_run=dry_run)

    if formula_warning_coords:
        ref = _format_formula_warning_ref(formula_warning_coords)
        ctx.warnings.append(
            f"{ws.title}!{ref}: Formül metninde hassas ifade tespit edildi; "
            "formül bozulmaması için değiştirilmedi."
        )


def _rename_sheets_and_refs(
    wb: openpyxl.Workbook,
    ctx: PipelineContext,
    *,
    dry_run: bool,
) -> None:
    used_titles: set[str] = set()
    rename_map: dict[str, str] = {}
    for ws in wb.worksheets:
        old_title = ws.title
        anon_title = ctx.anonymize_text_value(old_title)
        if anon_title != old_title:
            final_title = _sanitize_sheet_title(anon_title, used_titles)
            rename_map[old_title] = final_title
            if not dry_run:
                ws.title = final_title
        else:
            used_titles.add(old_title.casefold())

    if dry_run or not rename_map:
        return
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.value = _rewrite_sheet_refs(cell.value, rename_map)


def anonymize_xlsx(
    source_path: Path,
    output_path: Path,
    rules: AnonRules,
    mapper: AnonMapper,
    *,
    scale_amounts: Decimal | None = None,
    dry_run: bool = False,
    ollama_model: str | None = None,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    ollama_timeout: float = DEFAULT_OLLAMA_TIMEOUT,
    profile: ProfileConfig | None = None,
) -> AnonResult:
    """Anonymize an ``.xlsx`` or ``.xlsm`` workbook (hidden sheets, comments, metadata)."""
    src = Path(source_path)
    dst = Path(output_path)
    ctx = PipelineContext.create(rules, mapper, profile)

    wb = openpyxl.load_workbook(src, data_only=False, keep_vba=src.suffix.lower() == ".xlsm")
    try:
        _collect_workbook_context(wb, ctx)
        ctx.finalize_pass1(
            ollama_model=ollama_model,
            ollama_url=ollama_url,
            ollama_timeout=ollama_timeout,
        )

        for ws in wb.worksheets:
            _anonymize_sheet_cells(ws, ctx, scale_amounts, dry_run=dry_run)
            _anonymize_header_footer(ws, ctx, dry_run=dry_run)

        _rename_sheets_and_refs(wb, ctx, dry_run=dry_run)

        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            _clear_workbook_metadata(wb)
            wb.save(dst)
    finally:
        wb.close()

    return ctx.build_result(src, dst, dry_run=dry_run)
