"""Two-pass VKN/TCKN table context anchoring for XLSX and PDF documents."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from decimal import Decimal

from .detectors import is_valid_tckn, is_valid_vkn
from .entities import has_company_legal_suffix, is_non_entity_company, strip_doc_prefix
from .mapper import normalize_whitespace, tr_ascii_fold

_PUNCT_CLEAN_RE = re.compile(r"[^\w\s]+")
_ACCOUNT_CODE_RE = re.compile(r"^\d{2,4}(?:[.\-]\d{1,6}){1,}$")
_DATE_VALUE_RE = re.compile(r"^\d{1,4}[./\-]\d{1,2}[./\-]\d{1,4}$")
_AMOUNT_VALUE_RE = re.compile(r"^[+\-]?[\d.,\s]+(?:TL|TRY|USD|EUR|GBP|%)?$", re.IGNORECASE)
_ID_11_RE = re.compile(r"(?<!\d)(\d{11})(?!\d)")
_ID_10_RE = re.compile(r"(?<!\d)(\d{10})(?!\d)")

_ID_MIXED_TOKENS = (
    "vkn/tckn",
    "tckn/vkn",
    "vkn tckn",
    "tckn vkn",
    "vergi/tc",
    "tc/vergi",
    "vergi tc",
    "tc vergi",
    "vkn veya tckn",
)
_ID_TCKN_TOKENS = (
    "tckn",
    "tc no",
    "tc kimlik",
    "t c kimlik",
    "t c no",
    "kimlik no",
    "kimlik numarasi",
)
_ID_VKN_TOKENS = (
    "vkn",
    "vergi no",
    "vergi kimlik",
    "vergi numarasi",
    "vergi dairesi no",
    "vn",
)
_PARTY_NAME_TOKENS = (
    "unvan",
    "ticari unvan",
    "firma",
    "satici",
    "alici",
    "cari",
    "musteri",
    "tedarikci",
    "ad soyad",
    "adi soyadi",
    "taraf",
    "karsi taraf",
    "hesap sahibi",
    "muhatap",
    "gonderen",
)
_DASH_ONLY_RE = re.compile(r"^[\-–—_.*/\s]+$")
_NON_NAME_VALUES = frozenset({"yok", "bos", "belirsiz", "n a", "na", "null", "none"})
_METADATA_LABEL_STOPWORDS = frozenset(
    {
        "donem",
        "vergi donemi",
        "hesap donemi",
        "beyan donemi",
        "dosya tarih araligi",
        "secilen ay",
        "rapor tarihi",
        "duzenleme tarihi",
        "baski tarihi",
        "sayfa",
        "saat",
        "onay kodu",
        "tahakkuk no",
        "beyanname",
    }
)
_DATE_PERIOD_ONLY_RE = re.compile(
    r"^[\d\s./\-:–—]+(?:(?:ocak|subat|mart|nisan|mayis|haziran|temmuz|agustos|"
    r"eylul|ekim|kasim|aralik)[\d\s./\-:–—]*)?$",
    re.IGNORECASE,
)


def _clean_header(text: object) -> str:
    if not isinstance(text, str):
        return ""
    folded = tr_ascii_fold(normalize_whitespace(text))
    # Preserve '/' for detecting mixed vkn/tckn headers
    cleaned = re.sub(r"[^a-z0-9/\s]+", " ", folded)
    return re.sub(r"\s+", " ", cleaned).strip()


def classify_id_header(text: object) -> str | None:
    """Return ``'MIXED'``, ``'TCKN'``, ``'VKN'``, or ``None`` for a table header cell."""
    h = _clean_header(text)
    if not h:
        return None
    h_spaced = h.replace("/", " ")
    if any(tok in h or tok in h_spaced for tok in _ID_MIXED_TOKENS):
        return "MIXED"
    if any(
        re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", h_spaced)
        for tok in _ID_TCKN_TOKENS
    ):
        return "TCKN"
    if any(
        re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", h_spaced) for tok in _ID_VKN_TOKENS
    ):
        return "VKN"
    return None


def is_party_name_header(text: object) -> bool:
    """Return True if a header cell represents a company or person name column."""
    h = _clean_header(text).replace("/", " ")
    if not h or classify_id_header(text) is not None:
        return False
    # Exclude pure "hesap kodu" / "cari kodu" / "firma no" columns
    if (
        re.search(r"\b(kod|kodu|no|numara|numarasi|id|tarih|tarihi|tutar|tutari|adres|tel)\b", h)
        and "ad" not in h
        and "unvan" not in h
    ):
        return False
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", h) for tok in _PARTY_NAME_TOKENS
    )


def header_role(text: object) -> str:
    """Classify party role prefix (``seller``, ``buyer``, ``counterparty``, ``generic``)."""
    h = _clean_header(text).replace("/", " ")
    if any(tok in h for tok in ("satici", "tedarikci", "gonderen", "duzenleyen")):
        return "seller"
    if any(tok in h for tok in ("alici", "musteri")):
        return "buyer"
    if "karsi taraf" in h or "muhatap" in h:
        return "counterparty"
    return "generic"


def extract_id_from_value(
    value: object,
    *,
    number_format: str | None = None,
) -> tuple[str, str] | None:
    """Extract a checksum-valid ``('VKN' | 'TCKN', digits)`` pair from text or numeric value.

    For integer Excel cells formatted with zero-padded patterns (``"0000000000"`` or
    ``"00000000000"``), leading zeros are restored before running checksum validation.
    """
    if isinstance(value, (bool, dt.datetime, dt.date, dt.time)):
        return None
    if isinstance(value, int):
        if value < 0:
            return None
        fmt = (number_format or "").strip().strip('"')
        raw = str(value)
        if fmt == "0" * 11:
            padded = raw.zfill(11)
            return ("TCKN", padded) if is_valid_tckn(padded) else None
        if fmt == "0" * 10:
            padded = raw.zfill(10)
            return ("VKN", padded) if is_valid_vkn(padded) else None
        if len(raw) == 11 and is_valid_tckn(raw):
            return ("TCKN", raw)
        if len(raw) == 10 and is_valid_vkn(raw):
            return ("VKN", raw)
        return None
    if isinstance(value, (float, Decimal)):
        if isinstance(value, float) and not value.is_integer():
            return None
        if isinstance(value, Decimal) and value != value.to_integral_value():
            return None
        int_val = int(value)
        if int_val < 0:
            return None
        return extract_id_from_value(int_val, number_format=number_format)
    if not isinstance(value, str):
        return None

    cleaned = normalize_whitespace(value)
    if not cleaned:
        return None
    for match in _ID_11_RE.finditer(cleaned):
        digits = match.group(1)
        if is_valid_tckn(digits):
            return ("TCKN", digits)
    for match in _ID_10_RE.finditer(cleaned):
        digits = match.group(1)
        if is_valid_vkn(digits):
            return ("VKN", digits)
    return None


def is_valid_table_party_name(value: object, whitelist_folded: set[str]) -> bool:
    """Return True if a paired table cell looks like a genuine company or person name."""
    if not isinstance(value, str):
        return False
    cleaned = normalize_whitespace(value)
    if not cleaned or len(cleaned) < 2:
        return False
    if _DASH_ONLY_RE.match(cleaned):
        return False
    if _ACCOUNT_CODE_RE.match(cleaned):
        return False
    if _DATE_VALUE_RE.match(cleaned):
        return False
    if _AMOUNT_VALUE_RE.match(cleaned):
        return False
    if cleaned.startswith("="):
        return False
    # Must contain at least two letters
    if sum(1 for ch in cleaned if ch.isalpha()) < 2:
        return False
    folded = normalize_whitespace(tr_ascii_fold(cleaned))
    if folded in whitelist_folded:
        return False
    if _PUNCT_CLEAN_RE.sub(" ", folded).strip() in _NON_NAME_VALUES:
        return False
    if not has_company_legal_suffix(cleaned):
        if _PUNCT_CLEAN_RE.sub(" ", folded).strip() in _METADATA_LABEL_STOPWORDS:
            return False
        if ":" in cleaned:
            label_part, rhs_part = cleaned.split(":", 1)
            label_norm = _PUNCT_CLEAN_RE.sub(" ", tr_ascii_fold(label_part)).strip()
            rhs_norm = tr_ascii_fold(rhs_part).strip()
            if label_norm in _METADATA_LABEL_STOPWORDS:
                return False
            if rhs_norm and _DATE_PERIOD_ONLY_RE.match(rhs_norm):
                return False
    if classify_id_header(cleaned) is not None or is_party_name_header(cleaned):
        return False
    return not is_non_entity_company(cleaned)


def _pair_columns(
    header_cells: Sequence[object],
) -> list[tuple[int, str, int]]:
    """Pair ``(id_col_idx, id_header_kind, name_col_idx)`` for a header row."""
    id_cols: list[tuple[int, str, str]] = []  # (idx, kind, role)
    name_cols: list[tuple[int, str]] = []  # (idx, role)

    for idx, cell in enumerate(header_cells):
        id_kind = classify_id_header(cell)
        if id_kind is not None:
            id_cols.append((idx, id_kind, header_role(cell)))
        elif is_party_name_header(cell):
            name_cols.append((idx, header_role(cell)))

    if not id_cols or not name_cols:
        return []

    pairs: list[tuple[int, str, int]] = []
    used_names: set[int] = set()

    # Pass 1: exact non-generic role matches (e.g. Satıcı VKN <-> Satıcı Unvan)
    for id_idx, id_kind, id_role in id_cols:
        if id_role == "generic":
            continue
        role_matches = [
            n_idx for n_idx, n_role in name_cols if n_role == id_role and n_idx not in used_names
        ]
        if role_matches:
            chosen = min(role_matches, key=lambda n_idx: abs(n_idx - id_idx))
            pairs.append((id_idx, id_kind, chosen))
            used_names.add(chosen)

    # Pass 2: nearest remaining unpaired column for generic/unmatched ID columns
    paired_ids = {p[0] for p in pairs}
    for id_idx, id_kind, _id_role in id_cols:
        if id_idx in paired_ids:
            continue
        remaining = [n_idx for n_idx, _n_role in name_cols if n_idx not in used_names]
        if not remaining:
            # Allow sharing only when there is a single name column for multiple IDs? No, skip
            continue
        chosen = min(remaining, key=lambda n_idx: abs(n_idx - id_idx))
        pairs.append((id_idx, id_kind, chosen))
        used_names.add(chosen)

    return pairs


def extract_table_party_entities(
    rows: Sequence[Sequence[object]],
    *,
    whitelist: Sequence[str] = (),
    number_formats: Sequence[Sequence[str | None]] | None = None,
) -> tuple[list[str], list[str]]:
    """Extract ``(companies, persons)`` anchored by checksum-valid VKN/TCKN in table rows.

    Supports multi-column tables with explicit headers (including simultaneous Buyer/Seller
    columns on the same row) and falls back to same-row adjacency if no header row exists.
    """
    whitelist_folded = {normalize_whitespace(tr_ascii_fold(w)) for w in whitelist if w.strip()}
    companies: list[str] = []
    persons: list[str] = []
    seen_companies: set[str] = set()
    seen_persons: set[str] = set()

    def _cell_fmt(r_idx: int, c_idx: int) -> str | None:
        if number_formats is None or r_idx >= len(number_formats):
            return None
        fmt_row = number_formats[r_idx]
        return fmt_row[c_idx] if c_idx < len(fmt_row) else None

    def _record(id_kind: str, raw_name: str) -> None:
        cleaned = normalize_whitespace(strip_doc_prefix(normalize_whitespace(raw_name)))
        if not is_valid_table_party_name(cleaned, whitelist_folded):
            return
        folded = tr_ascii_fold(cleaned)
        if id_kind == "VKN" or has_company_legal_suffix(cleaned):
            if folded not in seen_companies:
                seen_companies.add(folded)
                companies.append(cleaned)
        else:
            if folded not in seen_persons:
                seen_persons.add(folded)
                persons.append(cleaned)

    active_pairs: list[tuple[int, str, int]] = []
    saw_header = False

    for r_idx, row in enumerate(rows):
        if not row:
            continue
        detected_pairs = _pair_columns(row)
        if detected_pairs:
            active_pairs = detected_pairs
            saw_header = True
            continue

        if not active_pairs:
            continue

        for id_idx, hdr_kind, name_idx in active_pairs:
            if id_idx >= len(row) or name_idx >= len(row):
                continue
            id_info = extract_id_from_value(row[id_idx], number_format=_cell_fmt(r_idx, id_idx))
            if id_info is None:
                continue
            val_kind, _digits = id_info
            # Mixed columns follow value type; typed columns verify compatibility
            effective_kind = val_kind if hdr_kind == "MIXED" else val_kind
            if hdr_kind in ("VKN", "TCKN") and hdr_kind != val_kind:
                effective_kind = val_kind
            name_val = row[name_idx]
            if isinstance(name_val, str):
                _record(effective_kind, name_val)

    # Header-less fallback: scan each row for valid VKN/TCKN next to a valid party name cell
    if not saw_header:
        for r_idx, row in enumerate(rows):
            for idx, cell in enumerate(row):
                id_info = extract_id_from_value(cell, number_format=_cell_fmt(r_idx, idx))
                if id_info is None:
                    continue
                val_kind, _digits = id_info
                # Prefer immediately left or right cell that passes strict name validation
                for offset in (-1, 1):
                    n_idx = idx + offset
                    if 0 <= n_idx < len(row):
                        neighbor = row[n_idx]
                        if (
                            isinstance(neighbor, str)
                            and extract_id_from_value(
                                neighbor, number_format=_cell_fmt(r_idx, n_idx)
                            )
                            is None
                            and is_valid_table_party_name(neighbor, whitelist_folded)
                        ):
                            _record(val_kind, neighbor)
                            break

    return companies, persons
