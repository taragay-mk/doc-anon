"""Turkish tax/identity validators and non-overlapping text detectors."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import AnonRules
from .mapper import AnonMapper, tr_casefold

_IBAN_RE = re.compile(
    r"(?<![A-Za-z0-9])TR\d{2}(?:\s?\d{4}){5}\s?\d{2}(?![A-Za-z0-9])", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_MERSIS_RE = re.compile(r"(?<!\d)\d{16}(?!\d)")
_PHONE_RE = re.compile(
    r"(?<![\d+])(?:\+90|0090|0)[\s.\-]?\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{2}[\s.\-]?\d{2}(?!\d)"
)
_TCKN_RE = re.compile(r"(?<!\d)\d{11}(?!\d)")
_VKN_RE = re.compile(r"(?<!\d)\d{10}(?!\d)")


@dataclass(frozen=True, slots=True)
class Detection:
    """A single detected sensitive span inside a text string."""

    category: str
    start: int
    end: int
    text: str
    explicit_alias: str = ""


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
    cleaned = re.sub(r"\s+", "", value).upper()
    if len(cleaned) != 26 or not cleaned.startswith("TR") or not cleaned[2:].isdigit():
        return False
    rearranged = cleaned[4:] + cleaned[:4]
    numeric = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return int(numeric) % 97 == 1


def _spans_overlap(start: int, end: int, occupied: list[tuple[int, int]]) -> bool:
    return any(start < occ_end and end > occ_start for occ_start, occ_end in occupied)


def _is_whitelisted(text: str, whitelist_folded: set[str]) -> bool:
    return re.sub(r"\s+", " ", tr_casefold(text)).strip() in whitelist_folded


def _add_dictionary_matches(
    text: str,
    folded_text: str,
    rules: AnonRules,
    whitelist_folded: set[str],
    occupied: list[tuple[int, int]],
    found: list[Detection],
) -> None:
    for category, term, explicit_alias in rules.iter_dictionary_terms():
        folded_term = tr_casefold(term)
        if not folded_term or folded_term in whitelist_folded:
            continue
        search_from = 0
        while True:
            pos = folded_text.find(folded_term, search_from)
            if pos == -1:
                break
            end = pos + len(folded_term)
            if not _spans_overlap(pos, end, occupied):
                found.append(Detection(category, pos, end, text[pos:end], explicit_alias))
                occupied.append((pos, end))
            search_from = end


def _add_regex_matches(
    text: str,
    pattern: re.Pattern[str],
    category: str,
    validator,
    whitelist_folded: set[str],
    occupied: list[tuple[int, int]],
    found: list[Detection],
) -> None:
    for match in pattern.finditer(text):
        start, end = match.span()
        raw = match.group(0)
        if _spans_overlap(start, end, occupied):
            continue
        if _is_whitelisted(raw, whitelist_folded):
            continue
        if validator is not None and not validator(raw):
            continue
        found.append(Detection(category, start, end, raw))
        occupied.append((start, end))


def detect_sensitive_spans(text: str, rules: AnonRules) -> list[Detection]:
    """Detect all non-overlapping sensitive spans in ``text`` ordered by position."""
    if not text:
        return []

    whitelist_folded = {re.sub(r"\s+", " ", tr_casefold(w)).strip() for w in rules.whitelist}
    folded_text = tr_casefold(text)
    occupied: list[tuple[int, int]] = []
    found: list[Detection] = []

    _add_dictionary_matches(text, folded_text, rules, whitelist_folded, occupied, found)

    det = rules.detectors
    specs = (
        (det.iban, _IBAN_RE, "IBAN", is_valid_tr_iban),
        (det.email, _EMAIL_RE, "EPOSTA", None),
        (det.mersis, _MERSIS_RE, "MERSIS", None),
        (det.phone, _PHONE_RE, "TEL", None),
        (det.tckn, _TCKN_RE, "TCKN", is_valid_tckn),
        (det.vkn, _VKN_RE, "VKN", is_valid_vkn),
    )
    for enabled, pattern, category, validator in specs:
        if enabled:
            _add_regex_matches(
                text, pattern, category, validator, whitelist_folded, occupied, found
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
    spans = detect_sensitive_spans(text, rules)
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


def find_replacement_pairs(
    text: str,
    rules: AnonRules,
    mapper: AnonMapper,
) -> list[tuple[str, str, str]]:
    """Return unique ``(category, raw_text, alias)`` pairs found in ``text``, longest first."""
    seen: set[tuple[str, str]] = set()
    pairs: list[tuple[str, str, str]] = []
    for span in detect_sensitive_spans(text, rules):
        alias = mapper.get_or_create(span.category, span.text, span.explicit_alias)
        exact_key = (span.category, span.text)
        if exact_key not in seen:
            seen.add(exact_key)
            pairs.append((span.category, span.text, alias))
    pairs.sort(key=lambda item: (-len(item[1]), item[0], item[1]))
    return pairs
