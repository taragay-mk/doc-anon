"""XLSX/XLSM anonymizer preserving workbook structure, macros, and formulas."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import openpyxl
from openpyxl.comments import Comment
from openpyxl.worksheet.worksheet import Worksheet

from .config import AnonRules, ProfileConfig, load_profile
from .detectors import detect_sensitive_spans
from .entities import XLSX_PERSON_ADJACENT_LABELS, is_valid_person_candidate
from .mapper import (
    AnonMapper,
    AnonResult,
    EntityPreview,
    normalize_whitespace,
    record_preview,
    tr_ascii_fold,
)
from .ollama_ner import (
    DEFAULT_OLLAMA_TIMEOUT,
    DEFAULT_OLLAMA_URL,
    apply_ambiguous_ollama_candidates,
)
from .table_context import (
    extract_id_from_value,
    extract_segmented_party_entities,
    extract_table_party_entities,
)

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


def _anonymize_with_preview(
    text: str,
    rules: AnonRules,
    mapper: AnonMapper,
    counts: dict[str, int],
    preview_map: dict[tuple[str, str], tuple[str, int, str]],
    profile: ProfileConfig,
    source_overrides: dict[str, str],
) -> str:
    spans = detect_sensitive_spans(text, rules, mapper=mapper, profile=profile)
    if not spans:
        return text
    parts: list[str] = []
    cursor = 0
    for span in spans:
        parts.append(text[cursor : span.start])
        alias = mapper.get_or_create(span.category, span.text, span.explicit_alias)
        parts.append(alias)
        counts[span.category] = counts.get(span.category, 0) + 1
        src = source_overrides.get(normalize_whitespace(span.text).casefold(), span.source)
        record_preview(preview_map, span.category, span.text, alias, src)
        cursor = span.end
    parts.append(text[cursor:])
    return "".join(parts)


def _anonymize_header_footer(
    ws: Worksheet,
    rules: AnonRules,
    mapper: AnonMapper,
    counts: dict[str, int],
    preview_map: dict[tuple[str, str], tuple[str, int, str]],
    profile: ProfileConfig,
    source_overrides: dict[str, str],
    *,
    dry_run: bool,
) -> None:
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
                new_text = _anonymize_with_preview(
                    part.text, rules, mapper, counts, preview_map, profile, source_overrides
                )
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


def _is_person_label_cell(val: object) -> bool:
    if not isinstance(val, str):
        return False
    cleaned = re.sub(r"[:\-–—]+$", "", normalize_whitespace(tr_ascii_fold(val))).strip()
    return cleaned in XLSX_PERSON_ADJACENT_LABELS


def _collect_workbook_context(
    wb: openpyxl.Workbook,
    rules: AnonRules,
    mapper: AnonMapper,
    profile: ProfileConfig,
) -> tuple[list[str], list[str], list[str], dict[str, str]]:
    """Pass 1: gather VKN/TCKN anchors, segmented parties, and ambiguous short bodies."""
    all_companies: list[str] = []
    all_persons: list[str] = []
    ambiguous: list[str] = []
    seen_c: set[str] = set()
    seen_p: set[str] = set()
    seen_amb: set[str] = set()
    source_overrides: dict[str, str] = {}
    sheet_data: list[tuple[list[list[object]], list[list[str | None]]]] = []

    def _merge(companies: list[str], persons: list[str], src_tag: str = "") -> None:
        for c in companies:
            if c not in seen_c:
                seen_c.add(c)
                all_companies.append(c)
            if src_tag:
                source_overrides.setdefault(normalize_whitespace(c).casefold(), src_tag)
        for p in persons:
            if p not in seen_p:
                seen_p.add(p)
                all_persons.append(p)
            if src_tag:
                source_overrides.setdefault(normalize_whitespace(p).casefold(), src_tag)

    for ws in wb.worksheets:
        row_cells = list(ws.iter_rows())
        rows = [[cell.value for cell in row] for row in row_cells]
        formats = [[cell.number_format for cell in row] for row in row_cells]
        if not rows:
            continue
        sheet_data.append((rows, formats))
        comps, pers = extract_table_party_entities(
            rows,
            whitelist=rules.whitelist,
            number_formats=formats,
            profile=profile,
        )
        _merge(comps, pers, "table_anchor")

    for rows, formats in sheet_data:
        seg_res = extract_segmented_party_entities(
            rows,
            whitelist=rules.whitelist,
            number_formats=formats,
            known_persons=all_persons,
            known_companies=all_companies,
            mapper=mapper,
            profile=profile,
        )
        for cand in seg_res.candidates:
            source_overrides.setdefault(normalize_whitespace(cand.text).casefold(), cand.source)
        _merge(seg_res.companies, seg_res.persons)
        for amb in seg_res.ambiguous_bodies:
            if (key := tr_ascii_fold(amb)) not in seen_amb:
                seen_amb.add(key)
                ambiguous.append(amb)

    return all_companies, all_persons, ambiguous, source_overrides


def _anonymize_sheet_cells(
    ws: Worksheet,
    rules: AnonRules,
    mapper: AnonMapper,
    counts: dict[str, int],
    warnings: list[str],
    preview_map: dict[tuple[str, str], tuple[str, int, str]],
    scale_amounts: Decimal | None,
    profile: ProfileConfig,
    source_overrides: dict[str, str],
    *,
    dry_run: bool,
) -> None:
    adjacent_person_coords: set[str] = set()
    if rules.detectors.detect_persons:
        whitelist_folded = {
            normalize_whitespace(tr_ascii_fold(w)) for w in rules.whitelist if w.strip()
        }
        rows = list(ws.iter_rows())
        for r_idx, row in enumerate(rows):
            for c_idx, cell in enumerate(row):
                if not _is_person_label_cell(cell.value):
                    continue
                for nr, nc in ((r_idx, c_idx + 1), (r_idx + 1, c_idx)):
                    if nr < len(rows) and nc < len(rows[nr]):
                        neighbor = rows[nr][nc]
                        n_val = neighbor.value
                        if (
                            isinstance(n_val, str)
                            and not n_val.startswith("=")
                            and is_valid_person_candidate(n_val, profile=profile)
                            and normalize_whitespace(tr_ascii_fold(n_val)) not in whitelist_folded
                        ):
                            adjacent_person_coords.add(neighbor.coordinate)

    formula_warning_coords: list[str] = []
    for row in ws.iter_rows():
        for cell in row:
            val = cell.value
            if isinstance(val, str):
                if val.startswith("="):
                    if detect_sensitive_spans(val, rules, mapper=mapper, profile=profile):
                        formula_warning_coords.append(cell.coordinate)
                else:
                    new_val = _anonymize_with_preview(
                        val, rules, mapper, counts, preview_map, profile, source_overrides
                    )
                    if new_val == val and cell.coordinate in adjacent_person_coords:
                        alias = mapper.get_or_create("KISI", val)
                        counts["KISI"] = counts.get("KISI", 0) + 1
                        record_preview(preview_map, "KISI", val, alias, "table_anchor")
                        new_val = alias
                    if not dry_run and new_val != val:
                        cell.value = new_val
            elif not isinstance(val, bool) and isinstance(val, (int, float, Decimal)):
                id_info = extract_id_from_value(val, number_format=cell.number_format)
                if id_info is not None:
                    id_kind, digits = id_info
                    enabled = rules.detectors.tckn if id_kind == "TCKN" else rules.detectors.vkn
                    if enabled:
                        alias = mapper.get_or_create(id_kind, digits)
                        counts[id_kind] = counts.get(id_kind, 0) + 1
                        record_preview(preview_map, id_kind, digits, alias, "checksum")
                        if not dry_run:
                            cell.value = alias
                elif (
                    not dry_run
                    and scale_amounts is not None
                    and _should_scale_cell(val, cell.number_format)
                ):
                    cell.value = _scale_numeric_value(val, scale_amounts)

            if cell.comment is not None:
                c_text = cell.comment.text or ""
                c_author = cell.comment.author or ""
                new_text = _anonymize_with_preview(
                    c_text, rules, mapper, counts, preview_map, profile, source_overrides
                )
                new_author = _anonymize_with_preview(
                    c_author, rules, mapper, counts, preview_map, profile, source_overrides
                )
                if not dry_run and (new_text != c_text or new_author != c_author):
                    cell.comment = Comment(new_text, new_author or "")

    if formula_warning_coords:
        if len(formula_warning_coords) == 1:
            ref = formula_warning_coords[0]
        elif len(formula_warning_coords) <= 4:
            ref = ", ".join(formula_warning_coords)
        else:
            ref = (
                f"{formula_warning_coords[0]}..{formula_warning_coords[-1]} "
                f"({len(formula_warning_coords)} hücre)"
            )
        warnings.append(
            f"{ws.title}!{ref}: Formül metninde hassas ifade tespit edildi; "
            "formül bozulmaması için değiştirilmedi."
        )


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
    active_profile = profile if profile is not None else load_profile()

    counts: dict[str, int] = {}
    warnings: list[str] = []
    preview_map: dict[tuple[str, str], tuple[str, int, str]] = {}

    wb = openpyxl.load_workbook(src, data_only=False, keep_vba=src.suffix.lower() == ".xlsm")
    try:
        table_c, table_p, ambiguous, source_overrides = _collect_workbook_context(
            wb, rules, mapper, active_profile
        )
        effective_rules = (
            rules.with_ner_entities(table_c, table_p) if (table_c or table_p) else rules
        )

        effective_rules = apply_ambiguous_ollama_candidates(
            effective_rules,
            ambiguous,
            ollama_model,
            ollama_url,
            ollama_timeout,
            source_overrides,
            warnings,
        )

        for ws in wb.worksheets:
            _anonymize_sheet_cells(
                ws,
                effective_rules,
                mapper,
                counts,
                warnings,
                preview_map,
                scale_amounts,
                active_profile,
                source_overrides,
                dry_run=dry_run,
            )
            _anonymize_header_footer(
                ws,
                effective_rules,
                mapper,
                counts,
                preview_map,
                active_profile,
                source_overrides,
                dry_run=dry_run,
            )

        used_titles: set[str] = set()
        rename_map: dict[str, str] = {}
        for ws in wb.worksheets:
            old_title = ws.title
            anon_title = _anonymize_with_preview(
                old_title,
                effective_rules,
                mapper,
                counts,
                preview_map,
                active_profile,
                source_overrides,
            )
            if anon_title != old_title:
                final_title = _sanitize_sheet_title(anon_title, used_titles)
                rename_map[old_title] = final_title
                if not dry_run:
                    ws.title = final_title
            else:
                used_titles.add(old_title.casefold())

        if not dry_run and rename_map:
            for ws in wb.worksheets:
                for row in ws.iter_rows():
                    for cell in row:
                        if isinstance(cell.value, str) and cell.value.startswith("="):
                            cell.value = _rewrite_sheet_refs(cell.value, rename_map)

        if not counts:
            warnings.append("0 eşleşme")

        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            _clear_workbook_metadata(wb)
            wb.save(dst)
    finally:
        wb.close()

    previews = [
        EntityPreview(category=cat, raw_text=display, alias=alias, count=cnt, source=src_tag)
        for (cat, alias), (display, cnt, src_tag) in sorted(
            preview_map.items(), key=lambda kv: (kv[0][0], kv[0][1])
        )
    ]
    return AnonResult(
        source_path=src,
        output_path=dst,
        counts=counts,
        warnings=warnings,
        status="Önizleme" if dry_run else "İşlendi",
        previews=previews,
    )
