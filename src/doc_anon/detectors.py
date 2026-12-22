"""Turkish tax/identity/plate validators and unified non-overlapping text detectors."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import AnonRules, ProfileConfig, load_profile
from .entities import (
    extract_aggressive_person_spans,
    extract_company_spans,
    extract_labeled_person_spans,
    is_non_entity_company,
    is_stopword_or_company_like_person,
)
from .mapper import AnonMapper, normalize_whitespace, tr_casefold, tr_casefold_with_offsets

_IBAN_RE = re.compile(
    r"(?<![A-Za-z0-9])TR\d{2}(?:[\s\u00a0]?\d{4}){5}[\s\u00a0]?\d{2}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_MERSIS_RE = re.compile(r"(?<!\d)\d{16}(?!\d)")
_PRECEDING_DATE_DASH_RE = re.compile(
    r"(?:\d{2}[./]\d{2}[./](?P<y1>\d{4})|(?P<y2>\d{4})-\d{2}-\d{2})-$"
)
_MERSIS_LABEL_NEAR_RE = re.compile(r"mers[iıİ]s", re.IGNORECASE)
_PHONE_RE = re.compile(
    r"(?<![\d+])(?:\+90|0090|0)[\s\u00a0.\-]?\(?\d{3}\)?[\s\u00a0.\-]?\d{3}[\s\u00a0.\-]?\d{2}[\s\u00a0.\-]?\d{2}(?!\d)"
)
_TCKN_RE = re.compile(r"(?<!\d)\d{11}(?!\d)")
_VKN_RE = re.compile(r"(?<!\d)\d{10}(?!\d)")
_TR_PLATE_RE = re.compile(
    r"(?<![A-Za-zÇĞİÖŞÜçğıöşü0-9/\-.])"
    r"(0[1-9]|[1-7][0-9]|8[01])"
    r"[\s\u00a0]+"
    r"([A-PRSTUVYZ]{1,3})"
    r"[\s\u00a0]+"
    r"(\d{2,5})"
    r"(?![A-Za-zÇĞİÖŞÜçğıöşü0-9/\-.])"
)
_PLATE_DIGIT_LEN_BY_LETTERS: dict[int, tuple[int, int]] = {
    1: (4, 5),
    2: (3, 4),
    3: (2, 3),
}


@dataclass(frozen=True, slots=True)
class Detection:
    """A single detected sensitive span inside a text string."""

    category: str
    start: int
    end: int
    text: str
    explicit_alias: str = ""
    source: str = ""


def is_valid_vkn(value: str) -> bool:
    """Validate a 10-digit Turkish VKN using the official GIB check-digit algorithm."""
    digits = re.sub(r"\D+", "", value)
    if len(digits) != 10 or digits == "0" * 10:
        return False
    nums = [int(ch) for ch in digits]
    total = 0
    for idx in range(9):
        tmp = (nums[idx] + 9 - idx) % 10
        val = (tmp * (1 << (9 - idx))) % 9
        if tmp != 0 and val == 0:
            val = 9
        total += val
    check_digit = (10 - (total % 10)) % 10
    return nums[9] == check_digit


def is_valid_tckn(value: str) -> bool:
    """Validate an 11-digit Turkish TCKN (non-zero leading digit + d10/d11 checksum)."""
    digits = re.sub(r"\D+", "", value)
    if len(digits) != 11 or digits[0] == "0":
        return False
    nums = [int(ch) for ch in digits]
    odd_sum = nums[0] + nums[2] + nums[4] + nums[6] + nums[8]
    even_sum = nums[1] + nums[3] + nums[5] + nums[7]
    d10 = ((odd_sum * 7) - even_sum) % 10
    d11 = sum(nums[:10]) % 10
    return nums[9] == d10 and nums[10] == d11


def is_valid_tr_iban(value: str) -> bool:
    """Validate a 26-character Turkish IBAN using ISO 13616 mod-97 == 1."""
    cleaned = re.sub(r"[\s\u00a0]+", "", value).upper()
    if len(cleaned) != 26 or not cleaned.startswith("TR") or not cleaned[2:].isdigit():
        return False
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return int(numeric) % 97 == 1


def is_valid_tr_plate(
    value: str,
    false_positive_codes: frozenset[str] | None = None,
) -> bool:
    """Validate a spaced standard Turkish vehicle license plate (``01..81`` + letters + digits)."""
    cleaned = normalize_whitespace(value)
    match = _TR_PLATE_RE.fullmatch(cleaned)
    if match is None:
        return False
    province, letters, digits = match.groups()
    prov_num = int(province)
    if not (1 <= prov_num <= 81):
        return False
    blocked = (
        false_positive_codes
        if false_positive_codes is not None
        else load_profile().plate_false_positive_codes
    )
    if letters in blocked:
        return False
    min_d, max_d = _PLATE_DIGIT_LEN_BY_LETTERS[len(letters)]
    return min_d <= len(digits) <= max_d


def _spans_overlap(start: int, end: int, occupied: list[tuple[int, int]]) -> bool:
    return any(start < occ_end and end > occ_start for occ_start, occ_end in occupied)


def _is_whitelisted(text: str, whitelist_folded: set[str]) -> bool:
    return normalize_whitespace(tr_casefold(text)) in whitelist_folded


def _has_safe_boundaries(text: str, start: int, end: int) -> bool:
    """Return True if ``text[start:end]`` is not glued to surrounding letters/digits."""
    before_ok = start == 0 or not text[start - 1].isalnum()
    after_ok = end >= len(text) or not text[end].isalnum()
    return before_ok and after_ok


def _iter_term_match_spans(
    folded_text: str,
    folded_term: str,
    *,
    allow_whitespace_flex: bool,
) -> list[tuple[int, int]]:
    if allow_whitespace_flex and " " in folded_term:
        parts = [re.escape(part) for part in folded_term.split(" ")]
        pattern = re.compile(r"[\s\u00a0]+".join(parts))
        return [match.span() for match in pattern.finditer(folded_text)]

    spans: list[tuple[int, int]] = []
    search_from = 0
    while (pos := folded_text.find(folded_term, search_from)) != -1:
        f_end = pos + len(folded_term)
        spans.append((pos, f_end))
        search_from = f_end
    return spans


def _add_term_list_matches(
    text: str,
    folded_text: str,
    offsets: list[tuple[int, int]],
    terms: list[tuple[str, str, str]],
    whitelist_folded: set[str],
    occupied: list[tuple[int, int]],
    found: list[Detection],
    *,
    allow_whitespace_flex: bool = True,
    require_boundaries: bool = False,
    source: str = "rules",
) -> None:
    if not terms or not folded_text:
        return

    for category, term, explicit_alias in terms:
        folded_term = normalize_whitespace(tr_casefold(term))
        if not folded_term or folded_term in whitelist_folded:
            continue
        for f_start, f_end in _iter_term_match_spans(
            folded_text, folded_term, allow_whitespace_flex=allow_whitespace_flex
        ):
            orig_start = offsets[f_start][0]
            orig_end = offsets[f_end - 1][1]
            if require_boundaries and not _has_safe_boundaries(text, orig_start, orig_end):
                continue
            raw = text[orig_start:orig_end]
            if _is_whitelisted(raw, whitelist_folded) or _spans_overlap(
                orig_start, orig_end, occupied
            ):
                continue
            found.append(Detection(category, orig_start, orig_end, raw, explicit_alias, source))
            occupied.append((orig_start, orig_end))


def _is_dated_invoice_no_not_mersis(text: str, start: int, end: int) -> bool:
    """Return True for 16-digit e-invoice numbers immediately following ``date-``."""
    raw = text[start:end]
    if len(raw) != 16 or not raw.isdigit():
        return False
    label_window = text[max(0, start - 20) : start]
    if _MERSIS_LABEL_NEAR_RE.search(label_window):
        return False
    prefix = text[max(0, start - 12) : start]
    date_match = _PRECEDING_DATE_DASH_RE.search(prefix)
    if date_match is None:
        return False
    year = date_match.group("y1") or date_match.group("y2")
    return raw[3:7] == year


def _add_regex_matches(
    text: str,
    pattern: re.Pattern[str],
    category: str,
    validator,
    whitelist_folded: set[str],
    occupied: list[tuple[int, int]],
    found: list[Detection],
    *,
    source: str = "regex",
) -> None:
    for match in pattern.finditer(text):
        start, end = match.span()
        raw = match.group(0)
        if _spans_overlap(start, end, occupied):
            continue
        if _is_whitelisted(raw, whitelist_folded):
            continue
        if category == "MERSIS" and _is_dated_invoice_no_not_mersis(text, start, end):
            continue
        if validator is not None and not validator(raw):
            continue
        found.append(Detection(category, start, end, raw, source=source))
        occupied.append((start, end))


def _add_entity_matches(
    spans: list[tuple[int, int, str]],
    category: str,
    whitelist_folded: set[str],
    occupied: list[tuple[int, int]],
    found: list[Detection],
    *,
    source: str = "legal_suffix",
) -> None:
    for start, end, raw in spans:
        if _spans_overlap(start, end, occupied):
            continue
        if _is_whitelisted(raw, whitelist_folded):
            continue
        found.append(Detection(category, start, end, raw, source=source))
        occupied.append((start, end))


def _collect_ner_terms(
    rules: AnonRules,
    active_profile: ProfileConfig,
) -> list[tuple[str, str, str]]:
    ner_terms: list[tuple[str, str, str]] = []
    for comp in rules.ner_companies:
        c_clean = comp.strip()
        if c_clean and not is_non_entity_company(c_clean, profile=active_profile):
            ner_terms.append(("FIRMA", c_clean, ""))
    for person in rules.ner_persons:
        p_clean = person.strip()
        if p_clean and not is_stopword_or_company_like_person(p_clean, profile=active_profile):
            ner_terms.append(("KISI", p_clean, ""))
    ner_terms.sort(key=lambda item: (-len(item[1]), item[0], item[1]))
    return ner_terms


def _collect_mapper_known_terms(
    mapper: AnonMapper,
    active_profile: ProfileConfig,
) -> list[tuple[str, str, str]]:
    known_terms: list[tuple[str, str, str]] = []
    for cat, term, alias in mapper.iter_known_terms(("KISI", "FIRMA")):
        t_clean = term.strip()
        if (
            cat == "KISI"
            and len(t_clean) >= 4
            and (" " in t_clean or len(t_clean) >= 6)
            and not is_stopword_or_company_like_person(t_clean, profile=active_profile)
        ):
            known_terms.append(("KISI", t_clean, alias))
        elif (
            cat == "FIRMA"
            and len(t_clean) >= 5
            and not is_non_entity_company(t_clean, profile=active_profile)
        ):
            known_terms.append(("FIRMA", t_clean, alias))
    known_terms.sort(key=lambda item: (-len(item[1]), item[0], item[1]))
    return known_terms


def _detect_structured_patterns(
    text: str,
    rules: AnonRules,
    active_profile: ProfileConfig,
    whitelist_folded: set[str],
    occupied: list[tuple[int, int]],
    found: list[Detection],
) -> None:
    det = rules.detectors

    def _plate_validator(value: str) -> bool:
        return is_valid_tr_plate(value, active_profile.plate_false_positive_codes)

    specs = (
        (det.iban, _IBAN_RE, "IBAN", is_valid_tr_iban, "checksum"),
        (det.email, _EMAIL_RE, "EPOSTA", None, "regex"),
        (det.mersis, _MERSIS_RE, "MERSIS", None, "regex"),
        (det.phone, _PHONE_RE, "TEL", None, "regex"),
        (det.tckn, _TCKN_RE, "TCKN", is_valid_tckn, "checksum"),
        (det.vkn, _VKN_RE, "VKN", is_valid_vkn, "checksum"),
        (det.enable_plate, _TR_PLATE_RE, "PLAKA", _plate_validator, "regex"),
    )
    for enabled, pattern, category, validator, src_tag in specs:
        if enabled:
            _add_regex_matches(
                text,
                pattern,
                category,
                validator,
                whitelist_folded,
                occupied,
                found,
                source=src_tag,
            )


def detect_sensitive_spans(
    text: str,
    rules: AnonRules,
    *,
    mapper: AnonMapper | None = None,
    profile: ProfileConfig | None = None,
) -> list[Detection]:
    """Detect all non-overlapping sensitive spans in ``text`` ordered by position.

    Priority order (highest first):
    1. Explicit ``rules.toml`` dictionary entries (longest first)
    2. Structured checksum/regex detectors (IBAN, E-mail, MERSİS, Phone, TCKN, VKN, PLAKA)
    3. Automatic Turkish/international company title extraction (``detect_companies``)
    4. Optional local Ollama NER / Pass-1 entities (companies then persons)
    5. Existing ``mapper`` ``FIRMA``/``KISI`` entries (cross-sheet/cross-file reuse)
    6. Automatic person name extraction (labeled, then ``--aggressive-names`` if enabled)
    """
    if not text:
        return []

    active_profile = profile if profile is not None else load_profile()
    whitelist_folded = {normalize_whitespace(tr_casefold(w)) for w in rules.whitelist if w.strip()}
    folded_text, offsets = tr_casefold_with_offsets(text)
    occupied: list[tuple[int, int]] = []
    found: list[Detection] = []

    # 1. Explicit rules.toml dictionary matches (highest priority)
    _add_term_list_matches(
        text,
        folded_text,
        offsets,
        rules.iter_dictionary_terms(),
        whitelist_folded,
        occupied,
        found,
        source="rules",
    )

    # 2. Structured regex/checksum detectors (PLAKA runs after ID/bank/phone patterns)
    _detect_structured_patterns(text, rules, active_profile, whitelist_folded, occupied, found)

    # 3. Automatic company title extractor
    if rules.detectors.detect_companies:
        _add_entity_matches(
            extract_company_spans(text, profile=active_profile),
            "FIRMA",
            whitelist_folded,
            occupied,
            found,
            source="legal_suffix",
        )

    # 4. Optional NER / Pass-1 entities (companies before persons, filtered strictly)
    if rules.ner_companies or rules.ner_persons:
        _add_term_list_matches(
            text,
            folded_text,
            offsets,
            _collect_ner_terms(rules, active_profile),
            whitelist_folded,
            occupied,
            found,
            require_boundaries=True,
            source="table_anchor",
        )

    # 4b. Cross-sheet / cross-file known FIRMA & KISI entries from mapper (incl. --map-file)
    if mapper is not None:
        known_terms = _collect_mapper_known_terms(mapper, active_profile)
        if known_terms:
            _add_term_list_matches(
                text,
                folded_text,
                offsets,
                known_terms,
                whitelist_folded,
                occupied,
                found,
                require_boundaries=True,
                source="mapper_known",
            )

    # 5. Automatic person name extractor (labeled first, aggressive mode opt-in)
    if rules.detectors.detect_persons:
        _add_entity_matches(
            extract_labeled_person_spans(text, profile=active_profile),
            "KISI",
            whitelist_folded,
            occupied,
            found,
            source="profile_rule",
        )
        if rules.aggressive_names:
            _add_entity_matches(
                extract_aggressive_person_spans(text, profile=active_profile),
                "KISI",
                whitelist_folded,
                occupied,
                found,
                source="profile_rule",
            )

    found.sort(key=lambda d: (d.start, d.end))
    return found


def anonymize_text(
    text: str,
    rules: AnonRules,
    mapper: AnonMapper,
    counts: dict[str, int] | None = None,
) -> tuple[str, dict[str, int]]:
    """Replace detected sensitive spans in ``text`` using deterministic aliases."""
    local_counts = counts if counts is not None else {}
    spans = detect_sensitive_spans(text, rules, mapper=mapper)
    if not spans:
        return text, local_counts

    parts: list[str] = []
    cursor = 0
    for span in spans:
        parts.append(text[cursor : span.start])
        alias = mapper.get_or_create(span.category, span.text, span.explicit_alias)
        parts.append(alias)
        local_counts[span.category] = local_counts.get(span.category, 0) + 1
        cursor = span.end
    parts.append(text[cursor:])
    return "".join(parts), local_counts
