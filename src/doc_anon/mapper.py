"""Deterministic Turkish-aware mapping store with JSON persistence."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class AnonResult:
    """Summary of anonymizing a single PDF or XLSX file."""

    source_path: Path
    output_path: Path
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


_WHITESPACE_RE = re.compile(r"\s+")
_NUMERIC_CATEGORIES = frozenset({"VKN", "TCKN", "MERSIS", "TEL"})


def tr_casefold(text: str) -> str:
    """Lowercase text with Turkish ``İ/i`` and ``I/ı`` rules preserving 1-to-1 length."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def normalize_key(category: str, value: str) -> str:
    """Produce a canonical lookup key for consistent cross-file anonymization."""
    cat = category.upper()
    if cat == "IBAN":
        return re.sub(r"\s+", "", value).upper()
    if cat in _NUMERIC_CATEGORIES:
        return re.sub(r"\D+", "", value)
    if cat == "EPOSTA":
        return tr_casefold(value).strip()
    return _WHITESPACE_RE.sub(" ", tr_casefold(value)).strip()


class AnonMapper:
    """Deterministic alias generator backed by optional UTF-8 JSON persistence."""

    def __init__(self, initial_mappings: dict[str, dict[str, str]] | None = None) -> None:
        self._mappings: dict[str, dict[str, str]] = {}
        self._counters: dict[str, int] = {}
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

    def get_or_create(self, category: str, value: str, explicit_alias: str = "") -> str:
        """Return the stable alias for ``(category, value)``, creating one if absent."""
        cat = category.upper()
        key = normalize_key(cat, value)
        bucket = self._mappings.setdefault(cat, {})
        if key in bucket:
            return bucket[key]

        alias = explicit_alias.strip()
        if not alias:
            next_idx = self._counters.get(cat, 0) + 1
            alias = f"{cat}_{next_idx:02d}"
            while alias in bucket.values():
                next_idx += 1
                alias = f"{cat}_{next_idx:02d}"
            self._counters[cat] = next_idx

        bucket[key] = alias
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
