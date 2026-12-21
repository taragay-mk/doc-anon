"""XLSX anonymizer preserving workbook structure and formulas."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import openpyxl
from openpyxl.comments import Comment
from openpyxl.worksheet.worksheet import Worksheet

from .config import AnonRules
from .detectors import anonymize_text, detect_sensitive_spans
from .mapper import AnonMapper, AnonResult

_FORBIDDEN_SHEET_CHARS_RE = re.compile(r"[\\/*?:\[\]]+")
_QUOTED_FORMAT_RE = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.')
_DATE_TOKEN_RE = re.compile(r"[ydhms]", re.IGNORECASE)
_EXCEL_MAX_SHEET_LEN = 31


def _sanitize_sheet_title(title: str, used_titles: set[str]) -> str:
    cleaned = _FORBIDDEN_SHEET_CHARS_RE.sub("_", title).strip(" '")
    if not cleaned:
        cleaned = "Sheet"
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
    if not number_format or number_format == "General" or number_format == "@":
        return False
    stripped = _QUOTED_FORMAT_RE.sub("", number_format)
    return "%" in stripped or bool(_DATE_TOKEN_RE.search(stripped))


def _should_scale_cell(value: object, number_format: str | None) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return False
    if not isinstance(value, (int, float, Decimal)):
        return False
    if isinstance(value, int) and 1990 <= value <= 2050:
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


def _anonymize_header_footer(
    ws: Worksheet,
    rules: AnonRules,
    mapper: AnonMapper,
    counts: dict[str, int],
) -> None:
    hf_attrs = (
        "oddHeader",
        "oddFooter",
        "evenHeader",
        "evenFooter",
        "firstHeader",
        "firstFooter",
    )
    for attr in hf_attrs:
        section = getattr(ws, attr, None)
        if section is None:
            continue
        for side in ("left", "center", "right"):
            part = getattr(section, side, None)
            if part is not None and isinstance(part.text, str) and part.text:
                new_text, _ = anonymize_text(part.text, rules, mapper, counts)
                if new_text != part.text:
                    part.text = new_text


def _clear_workbook_metadata(wb: openpyxl.Workbook) -> None:
    props = wb.properties
    props.creator = ""
    props.lastModifiedBy = ""
    props.title = ""
    props.subject = ""
    props.keywords = ""
    props.description = ""


def _anonymize_sheet_cells(
    ws: Worksheet,
    rules: AnonRules,
    mapper: AnonMapper,
    counts: dict[str, int],
    warnings: list[str],
    scale_amounts: Decimal | None,
) -> None:
    for row in ws.iter_rows():
        for cell in row:
            val = cell.value
            if isinstance(val, str):
                if val.startswith("="):
                    if detect_sensitive_spans(val, rules):
                        warnings.append(
                            f"{ws.title}!{cell.coordinate}: Formül metninde hassas ifade tespit "
                            "edildi; formül bozulmaması için değiştirilmedi."
                        )
                else:
                    new_val, _ = anonymize_text(val, rules, mapper, counts)
                    if new_val != val:
                        cell.value = new_val
            elif scale_amounts is not None and _should_scale_cell(val, cell.number_format):
                cell.value = _scale_numeric_value(val, scale_amounts)

            if cell.comment is not None:
                c_text = cell.comment.text or ""
                c_author = cell.comment.author or ""
                new_text, _ = anonymize_text(c_text, rules, mapper, counts)
                new_author, _ = anonymize_text(c_author, rules, mapper, counts)
                if new_text != c_text or new_author != c_author:
                    cell.comment = Comment(new_text, new_author or "")


def anonymize_xlsx(
    source_path: Path,
    output_path: Path,
    rules: AnonRules,
    mapper: AnonMapper,
    *,
    scale_amounts: Decimal | None = None,
) -> AnonResult:
    """Anonymize an ``.xlsx`` workbook (including hidden sheets, comments, and metadata)."""
    src = Path(source_path)
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {}
    warnings: list[str] = []

    wb = openpyxl.load_workbook(src, data_only=False)
    try:
        # Step 1: anonymize cells, comments, and headers/footers across ALL sheets (hidden included)
        for ws in wb.worksheets:
            _anonymize_sheet_cells(ws, rules, mapper, counts, warnings, scale_amounts)
            _anonymize_header_footer(ws, rules, mapper, counts)

        # Step 2: anonymize sheet titles while respecting Excel's 31-char limit & uniqueness
        used_titles: set[str] = set()
        rename_map: dict[str, str] = {}
        for ws in wb.worksheets:
            old_title = ws.title
            anon_title, _ = anonymize_text(old_title, rules, mapper, counts)
            if anon_title != old_title:
                final_title = _sanitize_sheet_title(anon_title, used_titles)
                rename_map[old_title] = final_title
                ws.title = final_title
            else:
                used_titles.add(old_title.casefold())

        # Step 3: rewrite cross-sheet formula references for any renamed sheets
        if rename_map:
            for ws in wb.worksheets:
                for row in ws.iter_rows():
                    for cell in row:
                        if isinstance(cell.value, str) and cell.value.startswith("="):
                            cell.value = _rewrite_sheet_refs(cell.value, rename_map)

        _clear_workbook_metadata(wb)
        wb.save(dst)
    finally:
        wb.close()

    return AnonResult(source_path=src, output_path=dst, counts=counts, warnings=warnings)
