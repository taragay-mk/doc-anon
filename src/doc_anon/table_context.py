"""Segmenter-driven table context and party extraction (no sticky section state)."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from .config import ProfileConfig, load_profile
from .detectors import is_valid_tckn, is_valid_tr_plate, is_valid_vkn
from .entities import (
    has_company_legal_suffix,
    is_non_entity_company,
    is_structural_non_entity,
    is_valid_person_candidate,
    strip_doc_prefix,
)
from .mapper import AnonMapper, normalize_whitespace, tr_ascii_fold
from .models import Candidate
from .segmenter import ACCOUNT_CODE_RE, segment_text

_PUNCT_CLEAN_RE = re.compile(r"[^\w\s]+")
_DATE_VALUE_RE = re.compile(r"^\d{1,4}[./\-]\d{1,2}[./\-]\d{1,4}$")
_AMOUNT_VALUE_RE = re.compile(r"^[+\-]?[\d.,\s]+(?:TL|TRY|USD|EUR|GBP|%)?$", re.IGNORECASE)
_ID_11_RE = re.compile(r"(?<!\d)(\d{11})(?!\d)")
_ID_10_RE = re.compile(r"(?<!\d)(\d{10})(?!\d)")
_DASH_ONLY_RE = re.compile(r"^[\-–—_.*/\s]+$")
_NON_NAME_VALUES = frozenset({"yok", "bos", "belirsiz", "n a", "na", "null", "none"})
_SUMMARY_ROW_RE = re.compile(
    r"^(?:alt\s+toplam|genel\s+toplam|ara\s+toplam|toplam|bilgi)\b",
    re.IGNORECASE,
)
_SUMMARY_FORMULA_RE = re.compile(
    r"^=\s*(?:SUM|SUMIF|SUMIFS|COUNT|COUNTIF|COUNTIFS|SUBTOTAL|AVERAGE)\b",
    re.IGNORECASE,
)
_FORBIDDEN_SUMMARY_TOKENS = frozenset(
    {
        "toplam",
        "toplami",
        "kdv",
        "matrah",
        "matrahi",
        "ozet",
        "donem",
        "bilgi",
        "bakiye",
        "bakiyesi",
    }
)
_PURE_DATE_RE = re.compile(r"^\d{2}[./]\d{2}(?:[./]\d{2,4})?$")
_PURE_RECEIPT_RE = re.compile(r"^(?:ps|mf|sf|af|yf)?\s*\d{1,6}$", re.IGNORECASE)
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
_GENERIC_BODY_DESC_TOKENS = frozenset(
    {"fatura", "kaydi", "su", "hgs", "yukleme", "satis", "alis", "gider", "gelir", "aidat", "kira"}
)


@dataclass(slots=True)
class TableExtractionResult:
    """Entities and ambiguous short bodies gathered in Pass 1."""

    companies: list[str] = field(default_factory=list)
    persons: list[str] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    ambiguous_bodies: list[str] = field(default_factory=list)


def _clean_header(text: object) -> str:
    if not isinstance(text, str):
        return ""
    folded = tr_ascii_fold(normalize_whitespace(text))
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
    """Extract a checksum-valid ``('VKN' | 'TCKN', digits)`` pair from text or numeric value."""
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
        return None if int_val < 0 else extract_id_from_value(int_val, number_format=number_format)
    if not isinstance(value, str):
        return None

    cleaned = normalize_whitespace(value)
    if not cleaned:
        return None
    for match in _ID_11_RE.finditer(cleaned):
        if is_valid_tckn(digits := match.group(1)):
            return ("TCKN", digits)
    for match in _ID_10_RE.finditer(cleaned):
        if is_valid_vkn(digits := match.group(1)):
            return ("VKN", digits)
    return None


def is_valid_table_party_name(
    value: object,
    whitelist_folded: set[str],
    *,
    profile: ProfileConfig | None = None,
) -> bool:
    """Return True if a paired table cell looks like a genuine company or person name."""
    if not isinstance(value, str):
        return False
    cleaned = normalize_whitespace(value)
    if not cleaned or len(cleaned) < 2:
        return False
    if (
        _DASH_ONLY_RE.match(cleaned)
        or ACCOUNT_CODE_RE.match(cleaned)
        or _DATE_VALUE_RE.match(cleaned)
        or _AMOUNT_VALUE_RE.match(cleaned)
        or cleaned.startswith("=")
    ):
        return False
    if sum(1 for ch in cleaned if ch.isalpha()) < 2:
        return False
    folded = normalize_whitespace(tr_ascii_fold(cleaned))
    if folded in whitelist_folded or _PUNCT_CLEAN_RE.sub(" ", folded).strip() in _NON_NAME_VALUES:
        return False
    if not has_company_legal_suffix(cleaned, profile):
        if _PUNCT_CLEAN_RE.sub(" ", folded).strip() in _METADATA_LABEL_STOPWORDS:
            return False
        if ":" in cleaned:
            label_part, rhs_part = cleaned.split(":", 1)
            label_norm = _PUNCT_CLEAN_RE.sub(" ", tr_ascii_fold(label_part)).strip()
            rhs_norm = tr_ascii_fold(rhs_part).strip()
            if label_norm in _METADATA_LABEL_STOPWORDS or (
                rhs_norm and _DATE_PERIOD_ONLY_RE.match(rhs_norm)
            ):
                return False
    if classify_id_header(cleaned) is not None or is_party_name_header(cleaned):
        return False
    if is_structural_non_entity(cleaned, profile):
        return False
    return not is_non_entity_company(cleaned, profile)


def _pair_columns(header_cells: Sequence[object]) -> list[tuple[int, str, int]]:
    id_cols: list[tuple[int, str, str]] = []
    name_cols: list[tuple[int, str]] = []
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
    for id_idx, id_kind, id_role in id_cols:
        if id_role == "generic":
            continue
        matches = [
            n_idx for n_idx, n_role in name_cols if n_role == id_role and n_idx not in used_names
        ]
        if matches:
            chosen = min(matches, key=lambda n_idx: abs(n_idx - id_idx))
            pairs.append((id_idx, id_kind, chosen))
            used_names.add(chosen)

    paired_ids = {p[0] for p in pairs}
    for id_idx, id_kind, _ in id_cols:
        if id_idx in paired_ids:
            continue
        remaining = [n_idx for n_idx, _ in name_cols if n_idx not in used_names]
        if remaining:
            chosen = min(remaining, key=lambda n_idx: abs(n_idx - id_idx))
            pairs.append((id_idx, id_kind, chosen))
            used_names.add(chosen)
    return pairs


def extract_table_party_entities(
    rows: Sequence[Sequence[object]],
    *,
    whitelist: Sequence[str] = (),
    number_formats: Sequence[Sequence[str | None]] | None = None,
    profile: ProfileConfig | None = None,
) -> tuple[list[str], list[str]]:
    """Extract ``(companies, persons)`` anchored by checksum-valid VKN/TCKN in table rows."""
    whitelist_folded = {normalize_whitespace(tr_ascii_fold(w)) for w in whitelist if w.strip()}
    companies: list[str] = []
    persons: list[str] = []
    seen_c: set[str] = set()
    seen_p: set[str] = set()

    def _cell_fmt(r_idx: int, c_idx: int) -> str | None:
        if number_formats is None or r_idx >= len(number_formats):
            return None
        fmt_row = number_formats[r_idx]
        return fmt_row[c_idx] if c_idx < len(fmt_row) else None

    def _record(id_kind: str, raw_name: str) -> None:
        cleaned = normalize_whitespace(strip_doc_prefix(normalize_whitespace(raw_name)))
        if not is_valid_table_party_name(cleaned, whitelist_folded, profile=profile):
            return
        folded = tr_ascii_fold(cleaned)
        if id_kind == "VKN" or has_company_legal_suffix(cleaned, profile):
            if folded not in seen_c:
                seen_c.add(folded)
                companies.append(cleaned)
        elif folded not in seen_p:
            seen_p.add(folded)
            persons.append(cleaned)

    active_pairs: list[tuple[int, str, int]] = []
    saw_header = False

    for r_idx, row in enumerate(rows):
        if not row:
            continue
        detected = _pair_columns(row)
        if detected:
            active_pairs = detected
            saw_header = True
            continue
        if not active_pairs:
            continue
        for id_idx, _hdr_kind, name_idx in active_pairs:
            if id_idx >= len(row) or name_idx >= len(row):
                continue
            id_info = extract_id_from_value(row[id_idx], number_format=_cell_fmt(r_idx, id_idx))
            if id_info is not None and isinstance(row[name_idx], str):
                _record(id_info[0], row[name_idx])

    if not saw_header:
        for r_idx, row in enumerate(rows):
            if _pair_columns(row):
                continue
            for idx, cell in enumerate(row):
                id_info = extract_id_from_value(cell, number_format=_cell_fmt(r_idx, idx))
                if id_info is None:
                    continue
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
                            and is_valid_table_party_name(
                                neighbor, whitelist_folded, profile=profile
                            )
                        ):
                            _record(id_info[0], neighbor)
                            break

    return companies, persons


def _is_summary_or_info_row(row: Sequence[object]) -> bool:
    first_non_empty: str | None = None
    for cell in row:
        if isinstance(cell, str) and (stripped := cell.strip()):
            if _SUMMARY_FORMULA_RE.match(stripped):
                return True
            if first_non_empty is None:
                first_non_empty = stripped
            if _SUMMARY_ROW_RE.match(normalize_whitespace(tr_ascii_fold(stripped))):
                return True
    return bool(
        first_non_empty
        and _SUMMARY_ROW_RE.match(normalize_whitespace(tr_ascii_fold(first_non_empty)))
    )


def _matches_bucket_tag(text: str, profile: ProfileConfig) -> bool:
    folded = normalize_whitespace(tr_ascii_fold(text))
    stripped_acct = re.sub(r"^\d{3}\s+", "", folded).strip()
    targets = {normalize_whitespace(tr_ascii_fold(t)) for t in profile.bucket_tags}
    return bool(targets) and (folded in targets or stripped_acct in targets)


def _has_sector_hint(name: str, profile: ProfileConfig) -> bool:
    if has_company_legal_suffix(name, profile):
        return True
    hints = {tr_ascii_fold(h) for h in profile.sector_hints}
    tokens = [w for w in re.split(r"[\s.,;:|/\-()]+", tr_ascii_fold(name)) if w]
    return any(tok in hints for tok in tokens)


def _is_valid_party_text(
    raw_name: str,
    whitelist_folded: set[str],
    profile: ProfileConfig,
    *,
    explicit_bucket: bool = False,
) -> bool:
    cleaned = normalize_whitespace(raw_name)
    if (
        not cleaned
        or len(cleaned) < 2
        or "|" in cleaned
        or cleaned.startswith("=")
        or _DASH_ONLY_RE.match(cleaned)
        or ACCOUNT_CODE_RE.match(cleaned)
        or _DATE_VALUE_RE.match(cleaned)
        or _AMOUNT_VALUE_RE.match(cleaned)
        or _PURE_DATE_RE.match(cleaned)
        or _PURE_RECEIPT_RE.match(cleaned)
        or re.match(r"^\d{3}\.\d+", cleaned)
        or sum(1 for ch in cleaned if ch.isalpha()) < 2
    ):
        return False
    folded = normalize_whitespace(tr_ascii_fold(cleaned))
    if folded in whitelist_folded or _matches_bucket_tag(cleaned, profile):
        return False
    words = [w for w in re.split(r"[\s.,;:|/\-]+", folded) if w]
    if any(w in _FORBIDDEN_SUMMARY_TOKENS for w in words):
        return False
    if explicit_bucket:
        return True
    return not is_structural_non_entity(cleaned, profile) and not is_non_entity_company(
        cleaned, profile
    )


def _classify_party(
    party: str,
    *,
    has_tckn_on_row: bool,
    known_persons_folded: set[str],
    known_companies_folded: set[str],
    mapper: AnonMapper | None,
    profile: ProfileConfig,
    explicit_bucket: bool,
) -> str | None:
    folded = normalize_whitespace(tr_ascii_fold(party))
    if mapper is not None:
        if mapper.lookup("KISI", party) is not None:
            return "KISI"
        if mapper.lookup("FIRMA", party) is not None:
            return "FIRMA"
    if folded in known_persons_folded:
        return "KISI"
    if folded in known_companies_folded:
        return "FIRMA"
    if has_tckn_on_row:
        return "KISI"
    if _has_sector_hint(party, profile):
        return "FIRMA"
    if is_valid_person_candidate(party, profile=profile):
        return "KISI"
    return "FIRMA" if explicit_bucket else None


def _row_bucket_cell_party(row: Sequence[object], profile: ProfileConfig) -> str | None:
    """Single-row lookup: rightmost bucket-tagged cell -> first valid text cell to its right."""
    label_indices = [
        idx
        for idx, cell in enumerate(row)
        if isinstance(cell, str)
        and not cell.strip().startswith("=")
        and _matches_bucket_tag(cell, profile)
    ]
    for label_idx in reversed(label_indices):
        for right in row[label_idx + 1 :]:
            if not isinstance(right, str):
                continue
            cleaned = normalize_whitespace(right)
            if not cleaned or cleaned.startswith("=") or _matches_bucket_tag(cleaned, profile):
                continue
            if (
                _PURE_DATE_RE.match(cleaned)
                or _PURE_RECEIPT_RE.match(cleaned)
                or _AMOUNT_VALUE_RE.match(cleaned)
                or ACCOUNT_CODE_RE.match(cleaned)
                or extract_id_from_value(cleaned) is not None
            ):
                continue
            rec = segment_text(cleaned, profile)
            if "|" in cleaned:
                if rec.bucket_tag is None:
                    continue
                if rec.party_segments:
                    return rec.party_segments[-1].text
                continue
            if rec.party_segments:
                return rec.party_segments[-1].text
            if sum(1 for ch in cleaned if ch.isalpha()) >= 2:
                return strip_doc_prefix(cleaned)
    return None


def _is_ambiguous_short_body(text: str, profile: ProfileConfig) -> bool:
    """True for short unclassified voucher bodies like ``DENİZ YILMAZ`` in ``MF 66 23/11 ...``."""
    cleaned = normalize_whitespace(text)
    if (
        not cleaned
        or any(ch.isdigit() for ch in cleaned)
        or is_structural_non_entity(cleaned, profile)
        or is_valid_tr_plate(cleaned, profile.plate_false_positive_codes)
        or has_company_legal_suffix(cleaned, profile)
    ):
        return False
    words = [w.strip(".,;:|()[]{}\"'") for w in cleaned.split() if w.strip(".,;:|()[]{}\"'")]
    if not (2 <= len(words) <= 4):
        return False
    if any(tr_ascii_fold(w) in _GENERIC_BODY_DESC_TOKENS for w in words):
        return False
    return all(sum(1 for ch in w if ch.isalpha()) >= 2 for w in words)


def extract_segmented_party_entities(
    rows: Sequence[Sequence[object]],
    *,
    whitelist: Sequence[str] = (),
    number_formats: Sequence[Sequence[str | None]] | None = None,
    known_persons: Sequence[str] = (),
    known_companies: Sequence[str] = (),
    mapper: AnonMapper | None = None,
    profile: ProfileConfig | None = None,
) -> TableExtractionResult:
    """Segment every non-summary row with ``segment_text`` (zero sticky section state)."""
    prof = profile if profile is not None else load_profile()
    whitelist_folded = {normalize_whitespace(tr_ascii_fold(w)) for w in whitelist if w.strip()}
    known_p = {normalize_whitespace(tr_ascii_fold(p)) for p in known_persons if p}
    known_c = {normalize_whitespace(tr_ascii_fold(c)) for c in known_companies if c}

    res = TableExtractionResult()
    seen_c: set[str] = set()
    seen_p: set[str] = set()
    seen_amb: set[str] = set()

    def _cell_fmt(r_idx: int, c_idx: int) -> str | None:
        if number_formats is None or r_idx >= len(number_formats):
            return None
        fmt_row = number_formats[r_idx]
        return fmt_row[c_idx] if c_idx < len(fmt_row) else None

    def _record_party(
        raw_party: str,
        *,
        has_tckn: bool,
        explicit_bucket: bool,
        source: str,
    ) -> None:
        cleaned = normalize_whitespace(strip_doc_prefix(raw_party))
        if not _is_valid_party_text(
            cleaned, whitelist_folded, prof, explicit_bucket=explicit_bucket
        ):
            return
        cat = _classify_party(
            cleaned,
            has_tckn_on_row=has_tckn,
            known_persons_folded=known_p,
            known_companies_folded=known_c,
            mapper=mapper,
            profile=prof,
            explicit_bucket=explicit_bucket,
        )
        if cat is None:
            return
        folded = normalize_whitespace(tr_ascii_fold(cleaned))
        if cat == "KISI":
            if folded not in seen_p:
                seen_p.add(folded)
                res.persons.append(cleaned)
                res.candidates.append(Candidate(cleaned, "KISI", source, 0.9))
        elif folded not in seen_c:
            seen_c.add(folded)
            res.companies.append(cleaned)
            res.candidates.append(Candidate(cleaned, "FIRMA", source, 0.92))

    for r_idx, row in enumerate(rows):
        if not row or _is_summary_or_info_row(row) or _pair_columns(row):
            continue
        has_tckn = any(
            (info := extract_id_from_value(cell, number_format=_cell_fmt(r_idx, c_idx))) is not None
            and info[0] == "TCKN"
            for c_idx, cell in enumerate(row)
        )

        handled_by_segment = False
        for cell in row:
            if not isinstance(cell, str):
                continue
            stripped = cell.strip()
            if not stripped or stripped.startswith("="):
                continue
            rec = segment_text(stripped, prof)
            if rec.party_segments:
                handled_by_segment = True
                src_tag = (
                    "bucket_rule"
                    if rec.bucket_tag is not None
                    else "einvoice_prefix"
                    if rec.has_einvoice_prefix
                    else "profile_rule"
                )
                for seg in rec.party_segments:
                    _record_party(
                        seg.text,
                        has_tckn=has_tckn,
                        explicit_bucket=(rec.bucket_tag is not None),
                        source=src_tag,
                    )
            elif rec.voucher_type == "PS":
                # Plain "PS <no> <GG/AA> <party>" without pipe or bucket column
                body_segs = [s.text for s in rec.segments if s.role == "body"]
                for b_text in body_segs:
                    handled_by_segment = True
                    _record_party(
                        b_text,
                        has_tckn=has_tckn,
                        explicit_bucket=False,
                        source="bucket_rule",
                    )
            elif rec.voucher_type is not None:
                # Short unclassified voucher body (e.g. "MF 66 23/11 DENİZ YILMAZ") -> Ollama queue
                for seg in rec.segments:
                    if seg.role == "body" and _is_ambiguous_short_body(seg.text, prof):
                        b_clean = normalize_whitespace(seg.text)
                        b_fold = tr_ascii_fold(b_clean)
                        if b_fold not in whitelist_folded and b_fold not in seen_amb:
                            seen_amb.add(b_fold)
                            res.ambiguous_bodies.append(b_clean)

        if not handled_by_segment:
            bucket_party = _row_bucket_cell_party(row, prof)
            if bucket_party is not None:
                _record_party(
                    bucket_party,
                    has_tckn=has_tckn,
                    explicit_bucket=True,
                    source="bucket_rule",
                )

    return res
