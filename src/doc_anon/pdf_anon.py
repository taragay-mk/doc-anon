"""PDF anonymizer using segmenter-driven context, word coordinates, and two-step redaction."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .config import AnonRules, ProfileConfig
from .entities import is_structural_non_entity
from .mapper import AnonMapper, AnonResult, normalize_whitespace
from .ollama_ner import DEFAULT_OLLAMA_TIMEOUT, DEFAULT_OLLAMA_URL
from .pipeline import PipelineContext
from .table_context import (
    classify_id_header,
    extract_id_from_value,
    extract_table_party_entities,
    is_party_name_header,
)

_SYSTEM_TTF_CANDIDATES = (
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/TTF/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)
_SCANNED_PDF_MIN_CHARS = 20
_ROW_Y_TOLERANCE = 4.5
_COL_X_GAP = 12.0
_DETERMINISTIC_SOURCES = frozenset({"rules", "checksum", "regex"})


@dataclass(slots=True)
class _WordEntry:
    start: int
    end: int
    line_key: tuple[int, int]
    rect: pymupdf.Rect
    text: str


@dataclass(slots=True)
class _RedactionItem:
    category: str
    alias: str
    raw_text: str
    source: str
    rects: list[pymupdf.Rect]


def _find_unicode_font(rules: AnonRules, warnings: list[str]) -> Path | None:
    if rules.font_file is not None:
        if rules.font_file.is_file():
            return rules.font_file
        warnings.append(f"Belirtilen font dosyası bulunamadı: {rules.font_file}")
    for candidate in _SYSTEM_TTF_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return path
    return None


def _rects_mostly_overlap(rect: pymupdf.Rect, placed: list[pymupdf.Rect]) -> bool:
    area = rect.get_area()
    if area <= 0:
        return True
    for existing in placed:
        inter = rect & existing
        if not inter.is_empty and (inter.get_area() / area) > 0.4:
            return True
    return False


def _build_page_word_index(page: pymupdf.Page) -> tuple[str, list[_WordEntry]]:
    raw_words = page.get_text("words") or []
    if not raw_words:
        return "", []
    raw_words.sort(key=lambda w: (w[5], w[6], w[7]))
    parts: list[str] = []
    entries: list[_WordEntry] = []
    cursor = 0
    prev_line: tuple[int, int] | None = None
    for x0, y0, x1, y1, word, block_no, line_no, _word_no in raw_words:
        if not word:
            continue
        line_key = (int(block_no), int(line_no))
        if prev_line is not None:
            parts.append("\n" if line_key != prev_line else " ")
            cursor += 1
        start = cursor
        parts.append(word)
        cursor += len(word)
        entries.append(_WordEntry(start, cursor, line_key, pymupdf.Rect(x0, y0, x1, y1), word))
        prev_line = line_key
    return "".join(parts), entries


def _group_words_into_rows(raw_words: list[tuple]) -> list[list[tuple]]:
    sorted_words = sorted(raw_words, key=lambda w: ((w[1] + w[3]) / 2.0, w[0]))
    grouped_rows: list[list[tuple]] = []
    row_centers: list[float] = []
    for w in sorted_words:
        cy = (w[1] + w[3]) / 2.0
        if grouped_rows and abs(cy - row_centers[-1]) <= _ROW_Y_TOLERANCE:
            grouped_rows[-1].append(w)
            n = len(grouped_rows[-1])
            row_centers[-1] = ((row_centers[-1] * (n - 1)) + cy) / n
        else:
            grouped_rows.append([w])
            row_centers.append(cy)
    return grouped_rows


def _split_row_into_cells(row_words: list[tuple]) -> list[str]:
    row_words.sort(key=lambda w: w[0])
    cells: list[str] = []
    current_tokens: list[str] = []
    prev_x1: float | None = None
    for x0, _y0, x1, _y1, word, *_rest in row_words:
        if not word:
            continue
        if word in ("|", "│", "┃"):
            if current_tokens:
                cells.append(" ".join(current_tokens))
                current_tokens = []
        elif prev_x1 is not None and (x0 - prev_x1) > _COL_X_GAP and current_tokens:
            cells.append(" ".join(current_tokens))
            current_tokens = [word]
        else:
            current_tokens.append(word)
        prev_x1 = x1
    if current_tokens:
        cells.append(" ".join(current_tokens))
    return cells


def _rows_from_words_by_y(page: pymupdf.Page) -> list[list[str]]:
    raw_words = page.get_text("words") or []
    if not raw_words:
        return []
    return [
        cells for row in _group_words_into_rows(raw_words) if (cells := _split_row_into_cells(row))
    ]


def _extract_pdf_context(doc: pymupdf.Document, ctx: PipelineContext) -> None:
    """Pass 1: populate ``ctx`` with VKN/TCKN anchors, segmented parties, and ambiguous bodies."""
    segment_rows: list[list[object]] = []
    for page in doc:
        found_via_tables = False
        try:
            tables = getattr(page.find_tables(), "tables", None) or []
            for table in tables:
                if extracted := (table.extract() or []):
                    found_via_tables = True
                    segment_rows.extend(extracted)
                    comps, pers = extract_table_party_entities(
                        extracted,
                        whitelist=ctx.base_rules.whitelist,
                        profile=ctx.profile,
                    )
                    ctx.merge_entities(comps, pers, "table_anchor")
        except (AttributeError, RuntimeError, TypeError, ValueError):
            found_via_tables = False

        y_rows = _rows_from_words_by_y(page)
        if y_rows:
            segment_rows.extend(y_rows)
            if not found_via_tables or (not ctx.table_companies and not ctx.table_persons):
                comps, pers = extract_table_party_entities(
                    y_rows,
                    whitelist=ctx.base_rules.whitelist,
                    profile=ctx.profile,
                )
                ctx.merge_entities(comps, pers, "table_anchor")

        page_text, _ = _build_page_word_index(page)
        if page_text:
            segment_rows.extend([[line] for line in page_text.splitlines() if line.strip()])

    if segment_rows:
        ctx.ingest_segmented_rows(segment_rows)


def _subrect_for_word_slice(
    page: pymupdf.Page,
    entry: _WordEntry,
    slice_start: int,
    slice_end: int,
) -> pymupdf.Rect:
    if slice_start <= entry.start and slice_end >= entry.end:
        return pymupdf.Rect(entry.rect)
    rel_start = max(0, slice_start - entry.start)
    rel_end = min(len(entry.text), slice_end - entry.start)
    substr = entry.text[rel_start:rel_end]
    if substr:
        padded = pymupdf.Rect(
            entry.rect.x0 - 1.0, entry.rect.y0 - 1.0, entry.rect.x1 + 1.0, entry.rect.y1 + 1.0
        )
        hits = page.search_for(substr, clip=padded)
        if hits:
            union = pymupdf.Rect(hits[0])
            for hit in hits[1:]:
                union |= hit
            return union
    word_len = max(1, len(entry.text))
    width = entry.rect.width
    return pymupdf.Rect(
        entry.rect.x0 + width * (rel_start / word_len),
        entry.rect.y0,
        entry.rect.x0 + width * (rel_end / word_len),
        entry.rect.y1,
    )


def _rects_for_span(
    page: pymupdf.Page,
    entries: list[_WordEntry],
    span_start: int,
    span_end: int,
) -> list[pymupdf.Rect]:
    line_rects: dict[tuple[int, int], pymupdf.Rect] = {}
    line_order: list[tuple[int, int]] = []
    for entry in entries:
        if entry.end <= span_start:
            continue
        if entry.start >= span_end:
            break
        sub_rect = _subrect_for_word_slice(
            page, entry, max(span_start, entry.start), min(span_end, entry.end)
        )
        if entry.line_key not in line_rects:
            line_rects[entry.line_key] = sub_rect
            line_order.append(entry.line_key)
        else:
            line_rects[entry.line_key] |= sub_rect
    return [line_rects[key] for key in line_order]


def _rect_inside_any(rect: pymupdf.Rect, containers: list[pymupdf.Rect], pad: float = 2.5) -> bool:
    cx = (rect.x0 + rect.x1) / 2.0
    cy = (rect.y0 + rect.y1) / 2.0
    for box in containers:
        if (box.x0 - pad) <= cx <= (box.x1 + pad) and (box.y0 - pad) <= cy <= (box.y1 + pad):
            return True
    return False


def _collect_table_header_rects(
    page: pymupdf.Page,
    profile: ProfileConfig,
) -> list[pymupdf.Rect]:
    """Return bounding rectangles of detected table header rows on ``page``."""
    rects: list[pymupdf.Rect] = []
    try:
        tables = getattr(page.find_tables(), "tables", None) or []
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return rects

    for table in tables:
        try:
            extracted = table.extract() or []
            rows = getattr(table, "rows", None) or []
        except (AttributeError, RuntimeError, TypeError, ValueError):
            continue
        if len(extracted) < 2 or not rows:
            continue
        non_empty = [
            normalize_whitespace(str(c)) for c in extracted[0] if isinstance(c, str) and c.strip()
        ]
        if not non_empty or any(extract_id_from_value(c) is not None for c in non_empty):
            continue
        if any(
            classify_id_header(c) is not None
            or is_party_name_header(c)
            or is_structural_non_entity(c, profile)
            for c in non_empty
        ):
            header_bbox = getattr(rows[0], "bbox", None)
            if header_bbox is not None:
                rects.append(pymupdf.Rect(header_bbox))
    return rects


def _collect_page_redactions(
    page: pymupdf.Page,
    ctx: PipelineContext,
) -> tuple[str, list[_RedactionItem]]:
    page_text, word_entries = _build_page_word_index(page)
    if not page_text:
        return "", []
    spans = ctx.detect_spans(page_text)
    if not spans:
        return page_text, []
    header_rects = _collect_table_header_rects(page, ctx.profile)
    items: list[_RedactionItem] = []
    placed_rects: list[pymupdf.Rect] = []
    for span in spans:
        raw_rects = _rects_for_span(page, word_entries, span.start, span.end)
        src = ctx.resolve_source(span.text, span.source)
        # Protect table header rows from heuristic KISI/FIRMA false positives
        if (
            header_rects
            and span.category in ("KISI", "FIRMA")
            and src not in _DETERMINISTIC_SOURCES
            and raw_rects
            and all(_rect_inside_any(r, header_rects) for r in raw_rects)
        ):
            continue
        alias = ctx.mapper.get_or_create(span.category, span.text, span.explicit_alias)
        kept = [r for r in raw_rects if not _rects_mostly_overlap(r, placed_rects)]
        if kept:
            placed_rects.extend(kept)
            items.append(_RedactionItem(span.category, alias, span.text, src, kept))
    return page_text, items


def _insert_alias_text(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    alias: str,
    *,
    fontname: str,
    fontfile: str | None,
    page_num: int,
    warnings: list[str],
    overflow_pages: set[int] | None = None,
) -> None:
    kwargs: dict[str, object] = {"fontname": fontname, "color": (0, 0, 0), "align": 0}
    if fontfile is not None:
        kwargs["fontfile"] = fontfile

    base_size = max(4.5, min(12.0, rect.height * 0.78))
    seen_sizes: set[float] = set()
    for fontsize in (
        base_size,
        max(4.5, base_size * 0.85),
        max(4.2, base_size * 0.72),
        5.0,
        4.5,
        4.0,
    ):
        fs = round(fontsize, 2)
        if fs in seen_sizes:
            continue
        seen_sizes.add(fs)
        if page.insert_textbox(rect, alias, fontsize=fs, **kwargs) >= 0:
            return

    padded_rect = pymupdf.Rect(rect.x0, rect.y0 - 0.9, rect.x1 + 1.5, rect.y1 + 0.9)
    for fontsize in (max(4.0, min(base_size, rect.height * 0.75)), 4.0):
        if page.insert_textbox(padded_rect, alias, fontsize=fontsize, **kwargs) >= 0:
            return

    text_kwargs: dict[str, object] = {
        "fontname": fontname,
        "fontsize": max(4.0, min(base_size, rect.height * 0.82)),
        "color": (0, 0, 0),
    }
    if fontfile is not None:
        text_kwargs["fontfile"] = fontfile
    try:
        page.insert_text((rect.x0, rect.y1 - max(0.5, rect.height * 0.14)), alias, **text_kwargs)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        if overflow_pages is not None:
            overflow_pages.add(page_num)
        else:
            warnings.append(f"Sayfa {page_num}: '{alias}' metni kutuya yazılamadı ({exc}).")


def _resolve_alias_font(
    ctx: PipelineContext,
    alias: str,
    unicode_font: Path | None,
    font_cache_checked: bool,
) -> tuple[str, str | None, Path | None, bool]:
    needs_unicode = ctx.effective_rules.font_file is not None or not alias.isascii()
    if needs_unicode and not font_cache_checked:
        unicode_font = _find_unicode_font(ctx.effective_rules, ctx.warnings)
        font_cache_checked = True
        if unicode_font is None and not alias.isascii():
            ctx.warnings.append(
                "Türkçe karakterli takma ad için Unicode TTF font bulunamadı; "
                "varsayılan font kullanılıyor."
            )
    if needs_unicode and unicode_font is not None:
        return "anon_unicode", str(unicode_font), unicode_font, font_cache_checked
    return "helv", None, unicode_font, font_cache_checked


def _apply_page_redactions(
    page: pymupdf.Page,
    redactions: list[_RedactionItem],
    page_num: int,
    ctx: PipelineContext,
    overflow_pages: set[int],
    unicode_font: Path | None,
    font_cache_checked: bool,
) -> tuple[Path | None, bool]:
    for item in redactions:
        for rect in item.rects:
            page.add_redact_annot(rect, fill=(1, 1, 1))
    page.apply_redactions()

    for item in redactions:
        fontname, fontfile, unicode_font, font_cache_checked = _resolve_alias_font(
            ctx, item.alias, unicode_font, font_cache_checked
        )
        _insert_alias_text(
            page,
            item.rects[0],
            item.alias,
            fontname=fontname,
            fontfile=fontfile,
            page_num=page_num,
            warnings=ctx.warnings,
            overflow_pages=overflow_pages,
        )
    return unicode_font, font_cache_checked


def anonymize_pdf(
    source_path: Path,
    output_path: Path,
    rules: AnonRules,
    mapper: AnonMapper,
    *,
    dry_run: bool = False,
    ollama_model: str | None = None,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    ollama_timeout: float = DEFAULT_OLLAMA_TIMEOUT,
    profile: ProfileConfig | None = None,
) -> AnonResult:
    """Permanently redact sensitive text from a text-based PDF and clean metadata."""
    src = Path(source_path)
    dst = Path(output_path)
    ctx = PipelineContext.create(rules, mapper, profile)

    pymupdf.TOOLS.set_small_glyph_heights(True)

    overflow_pages: set[int] = set()
    font_cache_checked = False
    unicode_font: Path | None = None
    total_non_ws_chars = 0
    is_scanned = False

    doc = pymupdf.open(str(src))
    try:
        _extract_pdf_context(doc, ctx)
        ctx.finalize_pass1(
            ollama_model=ollama_model,
            ollama_url=ollama_url,
            ollama_timeout=ollama_timeout,
        )

        for page_idx, page in enumerate(doc):
            page_text, redactions = _collect_page_redactions(page, ctx)
            total_non_ws_chars += sum(1 for ch in page_text if not ch.isspace())
            if not redactions:
                continue
            for item in redactions:
                ctx.record_hit(item.category, item.raw_text, item.alias, item.source)
            if not dry_run:
                unicode_font, font_cache_checked = _apply_page_redactions(
                    page,
                    redactions,
                    page_idx + 1,
                    ctx,
                    overflow_pages,
                    unicode_font,
                    font_cache_checked,
                )

        if overflow_pages:
            pages_txt = ", ".join(str(p) for p in sorted(overflow_pages))
            ctx.warnings.append(f"Sayfa {pages_txt}: bazı takma adlar kutuya yazılamadı.")

        if len(doc) > 0 and total_non_ws_chars < _SCANNED_PDF_MIN_CHARS:
            ctx.warnings.append("Taranmış / OCR gerekli (metin katmanı çok düşük)")
            is_scanned = True

        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            doc.set_metadata({})
            doc.del_xml_metadata()
            doc.save(str(dst), garbage=4, deflate=True)
    finally:
        doc.close()

    return ctx.build_result(src, dst, dry_run=dry_run, add_zero_match_warning=not is_scanned)
