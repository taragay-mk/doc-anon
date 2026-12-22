"""PDF anonymizer using table context, word coordinates, two-step redaction, and garbage=4."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .config import AnonRules
from .detectors import detect_sensitive_spans
from .mapper import AnonMapper, AnonResult, EntityPreview, normalize_whitespace
from .ollama_ner import DEFAULT_OLLAMA_TIMEOUT, DEFAULT_OLLAMA_URL, extract_ner_entities
from .table_context import extract_table_party_entities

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
    """Reconstruct reading-order page text paired with exact word bounding boxes."""
    raw_words = page.get_text("words") or []
    if not raw_words:
        return "", []

    raw_words.sort(key=lambda w: (w[5], w[6], w[7]))

    parts: list[str] = []
    entries: list[_WordEntry] = []
    cursor = 0
    prev_line: tuple[int, int] | None = None

    for item in raw_words:
        x0, y0, x1, y1, word, block_no, line_no, _word_no = item
        if not word:
            continue
        line_key = (int(block_no), int(line_no))
        if prev_line is not None:
            sep = "\n" if line_key != prev_line else " "
            parts.append(sep)
            cursor += 1
        start = cursor
        parts.append(word)
        cursor += len(word)
        entries.append(
            _WordEntry(
                start=start,
                end=cursor,
                line_key=line_key,
                rect=pymupdf.Rect(x0, y0, x1, y1),
                text=word,
            )
        )
        prev_line = line_key

    return "".join(parts), entries


def _rows_from_words_by_y(page: pymupdf.Page) -> list[list[str]]:
    """Group page words into pseudo-table rows by vertical center proximity and x gaps."""
    raw_words = page.get_text("words") or []
    if not raw_words:
        return []

    # Sort top-to-bottom by vertical center, then left-to-right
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

    rows: list[list[str]] = []
    for row_words in grouped_rows:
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
                prev_x1 = x1
                continue
            if prev_x1 is not None and (x0 - prev_x1) > _COL_X_GAP and current_tokens:
                cells.append(" ".join(current_tokens))
                current_tokens = [word]
            else:
                current_tokens.append(word)
            prev_x1 = x1
        if current_tokens:
            cells.append(" ".join(current_tokens))
        if cells:
            rows.append(cells)
    return rows


def _extract_pdf_table_entities(
    doc: pymupdf.Document,
    rules: AnonRules,
) -> tuple[list[str], list[str]]:
    """Pass 1: extract VKN/TCKN-anchored company and person names from PDF tables."""
    all_companies: list[str] = []
    all_persons: list[str] = []
    seen_c: set[str] = set()
    seen_p: set[str] = set()

    def _merge(companies: list[str], persons: list[str]) -> None:
        for c in companies:
            if c not in seen_c:
                seen_c.add(c)
                all_companies.append(c)
        for p in persons:
            if p not in seen_p:
                seen_p.add(p)
                all_persons.append(p)

    for page in doc:
        found_via_tables = False
        try:
            table_finder = page.find_tables()
            tables = getattr(table_finder, "tables", None) or []
            for table in tables:
                extracted = table.extract() or []
                if extracted:
                    found_via_tables = True
                    comps, pers = extract_table_party_entities(
                        extracted,
                        whitelist=rules.whitelist,
                    )
                    _merge(comps, pers)
        except Exception:
            found_via_tables = False

        if not found_via_tables or (not all_companies and not all_persons):
            y_rows = _rows_from_words_by_y(page)
            if y_rows:
                comps, pers = extract_table_party_entities(
                    y_rows,
                    whitelist=rules.whitelist,
                )
                _merge(comps, pers)

    return all_companies, all_persons


def _subrect_for_word_slice(
    page: pymupdf.Page,
    entry: _WordEntry,
    slice_start: int,
    slice_end: int,
) -> pymupdf.Rect:
    """Return a tight bounding box when only part of a word token matches a span."""
    if slice_start <= entry.start and slice_end >= entry.end:
        return pymupdf.Rect(entry.rect)

    rel_start = max(0, slice_start - entry.start)
    rel_end = min(len(entry.text), slice_end - entry.start)
    substr = entry.text[rel_start:rel_end]
    if substr:
        padded = pymupdf.Rect(
            entry.rect.x0 - 1.0,
            entry.rect.y0 - 1.0,
            entry.rect.x1 + 1.0,
            entry.rect.y1 + 1.0,
        )
        hits = page.search_for(substr, clip=padded)
        if hits:
            union = pymupdf.Rect(hits[0])
            for hit in hits[1:]:
                union |= hit
            return union

    word_len = max(1, len(entry.text))
    width = entry.rect.width
    x0 = entry.rect.x0 + width * (rel_start / word_len)
    x1 = entry.rect.x0 + width * (rel_end / word_len)
    return pymupdf.Rect(x0, entry.rect.y0, x1, entry.rect.y1)


def _rects_for_span(
    page: pymupdf.Page,
    entries: list[_WordEntry],
    span_start: int,
    span_end: int,
) -> list[pymupdf.Rect]:
    """Group overlapping word rectangles per line so wrapped spans redact every line."""
    line_rects: dict[tuple[int, int], pymupdf.Rect] = {}
    line_order: list[tuple[int, int]] = []

    for entry in entries:
        if entry.end <= span_start:
            continue
        if entry.start >= span_end:
            break
        piece_start = max(span_start, entry.start)
        piece_end = min(span_end, entry.end)
        sub_rect = _subrect_for_word_slice(page, entry, piece_start, piece_end)
        if entry.line_key not in line_rects:
            line_rects[entry.line_key] = sub_rect
            line_order.append(entry.line_key)
        else:
            line_rects[entry.line_key] |= sub_rect

    return [line_rects[key] for key in line_order]


def _collect_page_redactions(
    page: pymupdf.Page,
    rules: AnonRules,
    mapper: AnonMapper,
) -> tuple[str, list[_RedactionItem]]:
    page_text, word_entries = _build_page_word_index(page)
    if not page_text:
        return "", []

    spans = detect_sensitive_spans(page_text, rules)
    if not spans:
        return page_text, []

    items: list[_RedactionItem] = []
    placed_rects: list[pymupdf.Rect] = []

    for span in spans:
        alias = mapper.get_or_create(span.category, span.text, span.explicit_alias)
        raw_rects = _rects_for_span(page, word_entries, span.start, span.end)
        kept_rects: list[pymupdf.Rect] = []
        for rect in raw_rects:
            if not _rects_mostly_overlap(rect, placed_rects):
                kept_rects.append(rect)
                placed_rects.append(rect)

        if kept_rects:
            items.append(
                _RedactionItem(
                    category=span.category,
                    alias=alias,
                    raw_text=span.text,
                    rects=kept_rects,
                )
            )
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
) -> None:
    kwargs: dict[str, object] = {"fontname": fontname, "color": (0, 0, 0), "align": 0}
    if fontfile is not None:
        kwargs["fontfile"] = fontfile

    base_size = max(5.5, min(12.0, rect.height * 0.78))
    size_candidates = (base_size, max(5.0, base_size * 0.85), 4.5)
    for fontsize in size_candidates:
        rc = page.insert_textbox(rect, alias, fontsize=fontsize, **kwargs)
        if rc >= 0:
            return

    warnings.append(f"Sayfa {page_num}: '{alias}' metni kutuya sığmadı.")
    text_kwargs: dict[str, object] = {"fontname": fontname, "fontsize": 5.0, "color": (0, 0, 0)}
    if fontfile is not None:
        text_kwargs["fontfile"] = fontfile
    page.insert_text((rect.x0, rect.y1 - 1.0), alias, **text_kwargs)


def _record_preview(
    preview_map: dict[tuple[str, str], tuple[str, int]],
    category: str,
    raw_text: str,
    alias: str,
) -> None:
    """Merge preview rows that resolve to the same ``(category, alias)`` key."""
    display = normalize_whitespace(raw_text)
    key = (category, alias)
    if key in preview_map:
        existing_display, count = preview_map[key]
        best_display = display if len(display) > len(existing_display) else existing_display
        preview_map[key] = (best_display, count + 1)
    else:
        preview_map[key] = (display, 1)


def _apply_ollama_if_enabled(
    doc: pymupdf.Document,
    rules: AnonRules,
    ollama_model: str | None,
    ollama_url: str,
    ollama_timeout: float,
    warnings: list[str],
) -> AnonRules:
    if not ollama_model:
        return rules
    full_text_parts: list[str] = []
    for page in doc:
        p_text, _ = _build_page_word_index(page)
        if p_text:
            full_text_parts.append(p_text)
    full_text = "\n\n".join(full_text_parts)
    if not full_text.strip():
        return rules
    companies, persons, ner_warnings = extract_ner_entities(
        full_text,
        ollama_model,
        ollama_url,
        timeout=ollama_timeout,
        whitelist=rules.whitelist,
    )
    warnings.extend(ner_warnings)
    if companies or persons:
        return rules.with_ner_entities(companies, persons)
    return rules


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
) -> AnonResult:
    """Permanently redact sensitive text from a text-based PDF and clean metadata."""
    src = Path(source_path)
    dst = Path(output_path)

    pymupdf.TOOLS.set_small_glyph_heights(True)

    counts: dict[str, int] = {}
    warnings: list[str] = []
    preview_map: dict[tuple[str, str], tuple[str, int]] = {}
    font_cache_checked = False
    unicode_font: Path | None = None
    total_non_ws_chars = 0

    doc = pymupdf.open(str(src))
    try:
        # Pass 1: discover VKN/TCKN-anchored party names across all pages/tables
        table_companies, table_persons = _extract_pdf_table_entities(doc, rules)
        effective_rules = (
            rules.with_ner_entities(table_companies, table_persons)
            if (table_companies or table_persons)
            else rules
        )

        effective_rules = _apply_ollama_if_enabled(
            doc, effective_rules, ollama_model, ollama_url, ollama_timeout, warnings
        )

        # Pass 2: redact every page using the enriched rule set + deterministic mapper
        for page_idx, page in enumerate(doc):
            page_text, redactions = _collect_page_redactions(page, effective_rules, mapper)
            total_non_ws_chars += sum(1 for ch in page_text if not ch.isspace())
            if not redactions:
                continue

            for item in redactions:
                counts[item.category] = counts.get(item.category, 0) + 1
                _record_preview(preview_map, item.category, item.raw_text, item.alias)

            if dry_run:
                continue

            # Step 1: mark all redaction boxes (including multi-line continuations) and apply
            for item in redactions:
                for rect in item.rects:
                    page.add_redact_annot(rect, fill=(1, 1, 1))
            page.apply_redactions()

            # Step 2: write alias into the FIRST line rect only; continuation lines stay blank
            for item in redactions:
                target_rect = item.rects[0]
                needs_unicode = effective_rules.font_file is not None or not item.alias.isascii()
                if needs_unicode and not font_cache_checked:
                    unicode_font = _find_unicode_font(effective_rules, warnings)
                    font_cache_checked = True
                    if unicode_font is None and not item.alias.isascii():
                        warnings.append(
                            "Türkçe karakterli takma ad için Unicode TTF font bulunamadı; "
                            "varsayılan font kullanılıyor."
                        )

                if needs_unicode and unicode_font is not None:
                    _insert_alias_text(
                        page,
                        target_rect,
                        item.alias,
                        fontname="anon_unicode",
                        fontfile=str(unicode_font),
                        page_num=page_idx + 1,
                        warnings=warnings,
                    )
                else:
                    _insert_alias_text(
                        page,
                        target_rect,
                        item.alias,
                        fontname="helv",
                        fontfile=None,
                        page_num=page_idx + 1,
                        warnings=warnings,
                    )

        if len(doc) > 0 and total_non_ws_chars < _SCANNED_PDF_MIN_CHARS:
            warnings.append("Taranmış / OCR gerekli (metin katmanı çok düşük)")
        elif not counts:
            warnings.append("0 eşleşme")

        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            doc.set_metadata({})
            doc.del_xml_metadata()
            doc.save(str(dst), garbage=4, deflate=True)
    finally:
        doc.close()

    previews = [
        EntityPreview(category=cat, raw_text=display, alias=alias, count=cnt)
        for (cat, alias), (display, cnt) in sorted(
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
