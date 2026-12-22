"""PDF anonymizer using segmenter-driven context, word coordinates, and two-step redaction."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .config import AnonRules, ProfileConfig, load_profile
from .detectors import detect_sensitive_spans
from .entities import is_structural_non_entity
from .mapper import AnonMapper, AnonResult, EntityPreview, normalize_whitespace, record_preview
from .ollama_ner import (
    DEFAULT_OLLAMA_TIMEOUT,
    DEFAULT_OLLAMA_URL,
    apply_ambiguous_ollama_candidates,
)
from .table_context import (
    classify_id_header,
    extract_id_from_value,
    extract_segmented_party_entities,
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


def _rows_from_words_by_y(page: pymupdf.Page) -> list[list[str]]:
    raw_words = page.get_text("words") or []
    if not raw_words:
        return []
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


def _extract_pdf_context(
    doc: pymupdf.Document,
    rules: AnonRules,
    mapper: AnonMapper,
    profile: ProfileConfig,
) -> tuple[list[str], list[str], list[str], dict[str, str]]:
    """Pass 1: gather VKN/TCKN anchors, segmented parties, and ambiguous short bodies."""
    all_companies: list[str] = []
    all_persons: list[str] = []
    seen_c: set[str] = set()
    seen_p: set[str] = set()
    source_overrides: dict[str, str] = {}
    segment_rows: list[list[object]] = []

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
                        whitelist=rules.whitelist,
                        profile=profile,
                    )
                    _merge(comps, pers, "table_anchor")
        except (AttributeError, RuntimeError, TypeError, ValueError):
            found_via_tables = False

        y_rows = _rows_from_words_by_y(page)
        if y_rows:
            segment_rows.extend(y_rows)
            if not found_via_tables or (not all_companies and not all_persons):
                comps, pers = extract_table_party_entities(
                    y_rows,
                    whitelist=rules.whitelist,
                    profile=profile,
                )
                _merge(comps, pers, "table_anchor")

        page_text, _ = _build_page_word_index(page)
        if page_text:
            segment_rows.extend([[line] for line in page_text.splitlines() if line.strip()])

    ambiguous: list[str] = []
    if segment_rows:
        seg_res = extract_segmented_party_entities(
            segment_rows,
            whitelist=rules.whitelist,
            known_persons=all_persons,
            known_companies=all_companies,
            mapper=mapper,
            profile=profile,
        )
        for cand in seg_res.candidates:
            source_overrides.setdefault(normalize_whitespace(cand.text).casefold(), cand.source)
        _merge(seg_res.companies, seg_res.persons)
        ambiguous = seg_res.ambiguous_bodies

    return all_companies, all_persons, ambiguous, source_overrides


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


_DETERMINISTIC_SOURCES = frozenset({"rules", "checksum", "regex"})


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
        first_row = extracted[0]
        non_empty = [
            normalize_whitespace(str(c)) for c in first_row if isinstance(c, str) and c.strip()
        ]
        if not non_empty:
            continue
        # Never treat a data row holding a checksum-valid ID as a header row
        if any(extract_id_from_value(c) is not None for c in non_empty):
            continue
        looks_like_header = any(
            classify_id_header(c) is not None
            or is_party_name_header(c)
            or is_structural_non_entity(c, profile)
            for c in non_empty
        )
        if not looks_like_header:
            continue
        header_bbox = getattr(rows[0], "bbox", None)
        if header_bbox is not None:
            rects.append(pymupdf.Rect(header_bbox))
    return rects


def _collect_page_redactions(
    page: pymupdf.Page,
    rules: AnonRules,
    mapper: AnonMapper,
    profile: ProfileConfig,
    source_overrides: dict[str, str],
) -> tuple[str, list[_RedactionItem]]:
    page_text, word_entries = _build_page_word_index(page)
    if not page_text:
        return "", []
    spans = detect_sensitive_spans(page_text, rules, mapper=mapper, profile=profile)
    if not spans:
        return page_text, []
    header_rects = _collect_table_header_rects(page, profile)
    items: list[_RedactionItem] = []
    placed_rects: list[pymupdf.Rect] = []
    for span in spans:
        raw_rects = _rects_for_span(page, word_entries, span.start, span.end)
        src = source_overrides.get(normalize_whitespace(span.text).casefold(), span.source)
        # Protect table header rows from heuristic KISI/FIRMA false positives
        if (
            header_rects
            and span.category in ("KISI", "FIRMA")
            and src not in _DETERMINISTIC_SOURCES
            and raw_rects
            and all(_rect_inside_any(r, header_rects) for r in raw_rects)
        ):
            continue
        alias = mapper.get_or_create(span.category, span.text, span.explicit_alias)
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
    active_profile = profile if profile is not None else load_profile()

    pymupdf.TOOLS.set_small_glyph_heights(True)

    counts: dict[str, int] = {}
    warnings: list[str] = []
    overflow_pages: set[int] = set()
    preview_map: dict[tuple[str, str], tuple[str, int, str]] = {}
    font_cache_checked = False
    unicode_font: Path | None = None
    total_non_ws_chars = 0

    doc = pymupdf.open(str(src))
    try:
        table_c, table_p, ambiguous, source_overrides = _extract_pdf_context(
            doc, rules, mapper, active_profile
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

        for page_idx, page in enumerate(doc):
            page_text, redactions = _collect_page_redactions(
                page, effective_rules, mapper, active_profile, source_overrides
            )
            total_non_ws_chars += sum(1 for ch in page_text if not ch.isspace())
            if not redactions:
                continue

            for item in redactions:
                counts[item.category] = counts.get(item.category, 0) + 1
                record_preview(preview_map, item.category, item.raw_text, item.alias, item.source)

            if dry_run:
                continue

            for item in redactions:
                for rect in item.rects:
                    page.add_redact_annot(rect, fill=(1, 1, 1))
            page.apply_redactions()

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
                _insert_alias_text(
                    page,
                    target_rect,
                    item.alias,
                    fontname="anon_unicode" if (needs_unicode and unicode_font) else "helv",
                    fontfile=str(unicode_font) if (needs_unicode and unicode_font) else None,
                    page_num=page_idx + 1,
                    warnings=warnings,
                    overflow_pages=overflow_pages,
                )

        if overflow_pages:
            pages_txt = ", ".join(str(p) for p in sorted(overflow_pages))
            warnings.append(f"Sayfa {pages_txt}: bazı takma adlar kutuya yazılamadı.")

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
