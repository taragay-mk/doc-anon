"""Deterministic Turkish-aware mapping store with JSON persistence."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class EntityPreview:
    """Single deduplicated entity preview row for ``--dry-run`` output."""

    category: str
    raw_text: str
    alias: str
    count: int
    source: str = ""


@dataclass(slots=True)
class AnonResult:
    """Summary of anonymizing (or previewing) a single document."""

    source_path: Path
    output_path: Path
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    status: str = "İşlendi"
    previews: list[EntityPreview] = field(default_factory=list)


_WHITESPACE_RE = re.compile(r"[\s\u00a0\u2007\u202f]+")
_NUMERIC_CATEGORIES = frozenset({"VKN", "TCKN", "MERSIS", "TEL"})
_INNER_PUNCT_RE = re.compile(r"[.,;:|/\\\-–—_()\[\]{}]+")
_MIN_PREFIX_CHARS = 18

# Applied AFTER punctuation is normalized to single spaces and text is ASCII-folded.
_LEGAL_SUFFIX_CANON: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\banonim\s+sirketi\b"), "a s"),
    (re.compile(r"\ba\s+s(?=$|\s)"), "a s"),
    (re.compile(r"\bas$"), "a s"),
    (re.compile(r"\blimited\s+sirketi\b"), "ltd sti"),
    (re.compile(r"\bltd\s+s\s+t\s+i(?=$|\s)"), "ltd sti"),
    (re.compile(r"\bltd\s+s(?=$|\s)"), "ltd sti"),
    (re.compile(r"\bltdsti(?=$|\s)"), "ltd sti"),
    (re.compile(r"\bkollektif\s+sirketi\b"), "koll sti"),
    (re.compile(r"\bkomandit\s+sirketi\b"), "kom sti"),
    (re.compile(r"\bkoll\s+sti(?=$|\s)"), "koll sti"),
    (re.compile(r"\bkom\s+sti(?=$|\s)"), "kom sti"),
    (re.compile(r"\bsan\s+ve\s+tic(?=$|\s)"), "san ve tic"),
    (re.compile(r"\btic\s+ve\s+san(?=$|\s)"), "tic ve san"),
    (re.compile(r"\bticaret\b"), "tic"),
    (re.compile(r"\bsanayi\b"), "san"),
    (re.compile(r"\bd\s+o\s+o\s+e\s+l(?=$|\s)"), "dooel"),
    (re.compile(r"\bd\s+o\s+o(?=$|\s)"), "doo"),
    (re.compile(r"\bl\s+l\s+c(?=$|\s)"), "llc"),
    (re.compile(r"\ba\s+g(?=$|\s)"), "a g"),
    (re.compile(r"\bo\s+s\s+b(?=$|\s)"), "osb"),
)

_TRUNCATED_SUFFIX_MAP: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\blimited\s+s(?:i(?:r(?:k(?:e(?:t)?)?)?)?)?$"), "ltd sti"),
    (re.compile(r"\blimit(?:e(?:d)?)?$"), "ltd sti"),
    (re.compile(r"\banonim\s+s(?:i(?:r(?:k(?:e(?:t)?)?)?)?)?$"), "a s"),
    (re.compile(r"\bltd\s+st$"), "ltd sti"),
)

_TR_ASCII_TABLE = str.maketrans(
    {
        "ç": "c",
        "ğ": "g",
        "ı": "i",
        "ö": "o",
        "ş": "s",
        "ü": "u",
        "â": "a",
        "î": "i",
        "û": "u",
    }
)


def normalize_whitespace(text: str) -> str:
    """Normalize Unicode to NFC and collapse spaces including NBSP."""
    nfc = unicodedata.normalize("NFC", text)
    return _WHITESPACE_RE.sub(" ", nfc).strip()


def record_preview(
    preview_map: dict[tuple[str, str], tuple[str, int, str]],
    category: str,
    raw_text: str,
    alias: str,
    source: str,
) -> None:
    """Aggregate preview occurrences sharing the same ``(category, alias)`` key."""
    display = normalize_whitespace(raw_text)
    key = (category, alias)
    if key in preview_map:
        existing_display, count, existing_src = preview_map[key]
        best = display if len(display) > len(existing_display) else existing_display
        preview_map[key] = (best, count + 1, existing_src or source)
    else:
        preview_map[key] = (display, 1, source)


def tr_casefold(text: str) -> str:
    """Lowercase text with Turkish ``İ/i`` and ``I/ı`` rules after NFC normalization."""
    nfc = unicodedata.normalize("NFC", text)
    return nfc.replace("İ", "i").replace("I", "ı").lower()


def tr_ascii_fold(text: str) -> str:
    """Fold Turkish letters to ASCII equivalents for tolerant comparisons."""
    return tr_casefold(text).translate(_TR_ASCII_TABLE)


def tr_casefold_with_offsets(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Fold text character-by-character preserving original ``(start, end)`` spans.

    Handles combining marks (NFD ``I\\u0307`` -> ``i``) and ``İ/I`` without shifting
    offsets against the original string.
    """
    out_chars: list[str] = []
    offsets: list[tuple[int, int]] = []
    idx = 0
    length = len(text)
    while idx < length:
        ch = text[idx]
        if ch in ("I", "i") and idx + 1 < length and text[idx + 1] == "\u0307":
            out_chars.append("i")
            offsets.append((idx, idx + 2))
            idx += 2
            continue
        end = idx + 1
        while end < length and unicodedata.combining(text[end]):
            end += 1
        cluster = unicodedata.normalize("NFC", text[idx:end])
        folded = cluster.replace("İ", "i").replace("I", "ı").lower()
        if len(folded) == 1:
            out_chars.append(folded)
            offsets.append((idx, end))
        else:
            for fc in folded:
                out_chars.append(fc)
                offsets.append((idx, end))
        idx = end
    return "".join(out_chars), offsets


def normalize_company_key(value: str) -> str:
    """Canonicalize Turkish/international company names for deterministic mapping."""
    cleaned = normalize_whitespace(value)
    folded = tr_ascii_fold(cleaned).replace("…", " ")
    folded = _INNER_PUNCT_RE.sub(" ", folded)
    folded = _WHITESPACE_RE.sub(" ", folded).strip(" \"'<>«»“”")
    folded = re.sub(r"\bticas$", "tic a s", folded)
    folded = re.sub(r"\bsanas$", "san a s", folded)
    folded = re.sub(r"\bltdsti$", "ltd sti", folded)
    folded = re.sub(r"\bsanve\b", "san ve", folded)
    for pattern, repl in _LEGAL_SUFFIX_CANON:
        folded = pattern.sub(repl, folded)
    return _WHITESPACE_RE.sub(" ", folded).strip()


def normalize_key(category: str, value: str) -> str:
    """Produce a canonical lookup key for consistent cross-file anonymization."""
    cat = category.upper()
    if cat in ("IBAN", "PLAKA"):
        return _WHITESPACE_RE.sub("", value).upper()
    if cat in _NUMERIC_CATEGORIES:
        return re.sub(r"\D+", "", value)
    if cat == "EPOSTA":
        return tr_casefold(value).strip()
    if cat == "FIRMA":
        return normalize_company_key(value)
    return normalize_whitespace(tr_casefold(value))


def _is_prefix_eligible(key: str) -> bool:
    words = len(key.split())
    return (len(key) >= _MIN_PREFIX_CHARS and words >= 2) or words >= 3


def _canonical_truncated_key(key: str) -> str | None:
    """If ``key`` ends with a truncated Turkish legal suffix, map it to its full form."""
    for pattern, repl in _TRUNCATED_SUFFIX_MAP:
        if pattern.search(key):
            return pattern.sub(repl, key)
    return None


def _match_unique_firma_prefix(key: str, bucket: dict[str, str]) -> str | None:
    """Reconcile a truncated PDF company name against a unique full ``FIRMA`` key.

    Returns an existing alias only when there is a single unambiguous match
    (either ``key`` is a unique prefix of one longer existing key, or a unique
    eligible shorter existing key is a prefix of ``key``). Also reconciles truncated
    Turkish legal suffixes (``limited si`` -> ``ltd sti``, ``anonim si`` -> ``a s``)
    when the body matches exactly one existing ``FIRMA`` entry.
    """
    if not bucket:
        return None

    # Direction 0: truncated legal suffix mapped to canonical full suffix
    if _is_prefix_eligible(key):
        expanded = _canonical_truncated_key(key)
        if expanded is not None and expanded in bucket:
            return bucket[expanded]
        reverse_matches = {
            alias
            for existing_key, alias in bucket.items()
            if _is_prefix_eligible(existing_key) and _canonical_truncated_key(existing_key) == key
        }
        if len(reverse_matches) == 1:
            return next(iter(reverse_matches))

    # Direction 1: new (possibly truncated) key is a prefix of existing longer key(s)
    if _is_prefix_eligible(key):
        longer_aliases = {
            alias
            for existing_key, alias in bucket.items()
            if len(existing_key) > len(key) and existing_key.startswith(key)
        }
        if len(longer_aliases) == 1:
            return next(iter(longer_aliases))
        if len(longer_aliases) > 1:
            return None

    # Direction 2: an existing eligible shorter key is a prefix of the new longer key
    shorter_matches = [
        (existing_key, alias)
        for existing_key, alias in bucket.items()
        if _is_prefix_eligible(existing_key)
        and len(key) > len(existing_key)
        and key.startswith(existing_key)
    ]
    shorter_aliases = {alias for _ek, alias in shorter_matches}
    if len(shorter_aliases) == 1:
        matched_short = shorter_matches[0][0]
        competing = {
            alias
            for existing_key, alias in bucket.items()
            if existing_key.startswith(matched_short) and existing_key != matched_short
        }
        if len(competing) == 0:
            return next(iter(shorter_aliases))
    return None


class AnonMapper:
    """Deterministic alias generator backed by optional UTF-8 JSON persistence."""

    def __init__(self, initial_mappings: dict[str, dict[str, str]] | None = None) -> None:
        self._mappings: dict[str, dict[str, str]] = {}
        self._counters: dict[str, int] = {}
        self._originals: dict[tuple[str, str], str] = {}
        if initial_mappings:
            for category, entries in initial_mappings.items():
                cat = category.upper()
                self._mappings[cat] = dict(entries)
                max_idx = 0
                prefix = f"{cat}_"
                for alias in entries.values():
                    if alias.startswith(prefix):
                        suffix = alias[len(prefix) :]
                        if suffix.isdigit():
                            max_idx = max(max_idx, int(suffix))
                self._counters[cat] = max_idx

    def lookup(self, category: str, value: str) -> str | None:
        """Return existing alias for ``(category, value)`` without creating a new one."""
        cat = category.upper()
        key = normalize_key(cat, value)
        bucket = self._mappings.get(cat)
        if not bucket:
            return None
        if key in bucket:
            return bucket[key]
        if cat == "FIRMA":
            return _match_unique_firma_prefix(key, bucket)
        return None

    def iter_known_terms(
        self,
        categories: tuple[str, ...] = ("FIRMA", "KISI"),
    ) -> list[tuple[str, str, str]]:
        """Return ``(category, term, alias)`` entries already registered in this mapper.

        Prefers the original surface form seen during the current session when available;
        falls back to the persisted normalized key for entries loaded from ``mapping.json``.
        """
        out: list[tuple[str, str, str]] = []
        for cat in categories:
            c_up = cat.upper()
            bucket = self._mappings.get(c_up)
            if not bucket:
                continue
            for key, alias in bucket.items():
                term = self._originals.get((c_up, key), key)
                if term and alias:
                    out.append((c_up, term, alias))
        out.sort(key=lambda item: (-len(item[1]), item[0], item[1]))
        return out

    def get_or_create(self, category: str, value: str, explicit_alias: str = "") -> str:
        """Return the stable alias for ``(category, value)``, creating one if absent."""
        cat = category.upper()
        key = normalize_key(cat, value)
        bucket = self._mappings.setdefault(cat, {})
        if key in bucket:
            self._originals.setdefault((cat, key), normalize_whitespace(value))
            return bucket[key]

        if cat == "FIRMA" and not explicit_alias.strip():
            matched_alias = _match_unique_firma_prefix(key, bucket)
            if matched_alias is not None:
                bucket[key] = matched_alias
                self._originals.setdefault((cat, key), normalize_whitespace(value))
                return matched_alias

        alias = explicit_alias.strip()
        if not alias:
            next_idx = self._counters.get(cat, 0) + 1
            alias = f"{cat}_{next_idx:02d}"
            while alias in bucket.values():
                next_idx += 1
                alias = f"{cat}_{next_idx:02d}"
            self._counters[cat] = next_idx

        bucket[key] = alias
        self._originals[(cat, key)] = normalize_whitespace(value)
        return alias

    def to_dict(self) -> dict[str, dict[str, str]]:
        """Return a deterministically sorted serializable copy of all mappings."""
        return {
            cat: dict(sorted(bucket.items()))
            for cat, bucket in sorted(self._mappings.items())
            if bucket
        }

    def save(self, path: Path) -> None:
        """Persist mappings to UTF-8 JSON with sorted keys."""
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        out_path.write_text(payload, encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> AnonMapper:
        """Load mappings from UTF-8 JSON if present; otherwise return an empty mapper."""
        map_path = Path(path)
        if not map_path.is_file():
            return cls()
        data = json.loads(map_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Eşleme dosyası geçersiz (JSON nesnesi bekleniyor): {map_path}")
        cleaned: dict[str, dict[str, str]] = {}
        for cat, entries in data.items():
            if not isinstance(entries, dict):
                raise ValueError(f"Eşleme kategorisi geçersiz: {cat}")
            cleaned[str(cat)] = {str(k): str(v) for k, v in entries.items()}
        return cls(cleaned)
