"""PDF anonymizer using PyMuPDF two-step redaction and garbage=4 saving."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from .config import AnonRules
from .detectors import find_replacement_pairs
from .mapper import AnonMapper, AnonResult

_SYSTEM_TTF_CANDIDATES = (
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/TTF/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)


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


def _collect_page_redactions(
    page: pymupdf.Page,
    rules: AnonRules,
    mapper: AnonMapper,
) -> list[tuple[str, pymupdf.Rect, str]]:
    text = page.get_text("text") or ""
    pairs = find_replacement_pairs(text, rules, mapper)
    if not pairs:
        return []

    items: list[tuple[str, pymupdf.Rect, str]] = []
    placed_rects: list[pymupdf.Rect] = []
    for category, raw_text, alias in pairs:
        for rect in page.search_for(raw_text):
            if _rects_mostly_overlap(rect, placed_rects):
                continue
            items.append((category, rect, alias))
            placed_rects.append(rect)
    return items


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


def anonymize_pdf(
    source_path: Path,
    output_path: Path,
    rules: AnonRules,
    mapper: AnonMapper,
) -> AnonResult:
    """Permanently redact sensitive text from a text-based PDF and clean metadata."""
    src = Path(source_path)
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    pymupdf.TOOLS.set_small_glyph_heights(True)

    counts: dict[str, int] = {}
    warnings: list[str] = []
    font_cache_checked = False
    unicode_font: Path | None = None

    doc = pymupdf.open(str(src))
    try:
        for page_idx, page in enumerate(doc):
            redactions = _collect_page_redactions(page, rules, mapper)
            if not redactions:
                continue

            # Step 1: mark all redaction boxes and permanently apply them
            for category, rect, _alias in redactions:
                page.add_redact_annot(rect, fill=(1, 1, 1))
                counts[category] = counts.get(category, 0) + 1
            page.apply_redactions()

            # Step 2: insert replacement text in a separate pass
            for _category, rect, alias in redactions:
                needs_unicode = rules.font_file is not None or not alias.isascii()
                if needs_unicode and not font_cache_checked:
                    unicode_font = _find_unicode_font(rules, warnings)
                    font_cache_checked = True
                    if unicode_font is None and not alias.isascii():
                        warnings.append(
                            "Türkçe karakterli takma ad için Unicode TTF font bulunamadı; "
                            "varsayılan font kullanılıyor."
                        )

                if needs_unicode and unicode_font is not None:
                    _insert_alias_text(
                        page,
                        rect,
                        alias,
                        fontname="anon_unicode",
                        fontfile=str(unicode_font),
                        page_num=page_idx + 1,
                        warnings=warnings,
                    )
                else:
                    _insert_alias_text(
                        page,
                        rect,
                        alias,
                        fontname="helv",
                        fontfile=None,
                        page_num=page_idx + 1,
                        warnings=warnings,
                    )

        doc.set_metadata({})
        doc.del_xml_metadata()
        doc.save(str(dst), garbage=4, deflate=True)
    finally:
        doc.close()

    return AnonResult(source_path=src, output_path=dst, counts=counts, warnings=warnings)
