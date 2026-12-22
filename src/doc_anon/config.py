"""Configuration schema and TOML loader for doc-anon rules."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path


@dataclass(slots=True)
class DetectorConfig:
    """Toggle switches for built-in regex/checksum and entity detectors."""

    vkn: bool = True
    tckn: bool = True
    iban: bool = True
    mersis: bool = True
    email: bool = True
    phone: bool = True
    detect_companies: bool = True
    detect_persons: bool = True


@dataclass(slots=True)
class AnonRules:
    """Validated anonymization rules loaded from rules.toml."""

    companies: dict[str, str] = field(default_factory=dict)
    people: dict[str, str] = field(default_factory=dict)
    addresses: dict[str, str] = field(default_factory=dict)
    custom: dict[str, str] = field(default_factory=dict)
    whitelist: list[str] = field(default_factory=list)
    detectors: DetectorConfig = field(default_factory=DetectorConfig)
    font_file: Path | None = None
    aggressive_names: bool = False
    ner_companies: list[str] = field(default_factory=list)
    ner_persons: list[str] = field(default_factory=list)

    def iter_dictionary_terms(self) -> list[tuple[str, str, str]]:
        """Return ``(category, original_term, explicit_alias)`` tuples, longest term first."""
        entries: list[tuple[str, str, str]] = []
        mapping_groups = (
            ("FIRMA", self.companies),
            ("KISI", self.people),
            ("ADRES", self.addresses),
            ("OZEL", self.custom),
        )
        for category, group in mapping_groups:
            for term, alias in group.items():
                cleaned = term.strip()
                if cleaned:
                    entries.append((category, cleaned, alias.strip()))
        entries.sort(key=lambda item: (-len(item[1]), item[0], item[1]))
        return entries

    def with_ner_entities(
        self,
        companies: list[str],
        persons: list[str],
    ) -> AnonRules:
        """Return a shallow copy with additional NER-discovered entity candidates."""
        return replace(
            self,
            ner_companies=list(self.ner_companies) + list(companies),
            ner_persons=list(self.ner_persons) + list(persons),
        )


def _validate_str_dict(raw: object, section: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"'{section}' bölümü bir tablo (dict) olmalıdır.")
    out: dict[str, str] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or not isinstance(val, str):
            raise ValueError(f"'{section}' içindeki tüm anahtar ve değerler metin olmalıdır.")
        out[key.strip()] = val.strip()
    return out


def _validate_whitelist(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError("'rules.whitelist' bir metin listesi olmalıdır.")
    return [item.strip() for item in raw if item.strip()]


def _validate_detectors(raw: object) -> DetectorConfig:
    if raw is None:
        return DetectorConfig()
    if not isinstance(raw, dict):
        raise ValueError("'detectors' bölümü bir tablo (dict) olmalıdır.")
    allowed = {
        "vkn",
        "tckn",
        "iban",
        "mersis",
        "email",
        "phone",
        "detect_companies",
        "detect_persons",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"Bilinmeyen detector anahtarı: {', '.join(sorted(unknown))}")
    kwargs: dict[str, bool] = {}
    for key, val in raw.items():
        if not isinstance(val, bool):
            raise ValueError(f"'detectors.{key}' değeri true/false olmalıdır.")
        kwargs[key] = val
    return DetectorConfig(**kwargs)


def load_rules(path: Path | None) -> AnonRules:
    """Load and validate a TOML rules file, or return defaults if missing/empty."""
    if path is None:
        return AnonRules()
    rules_path = Path(path)
    if not rules_path.is_file():
        return AnonRules()

    raw_bytes = rules_path.read_bytes()
    if not raw_bytes.strip():
        return AnonRules()

    data = tomllib.loads(raw_bytes.decode("utf-8"))

    rules_section = data.get("rules", {})
    if not isinstance(rules_section, dict):
        raise ValueError("'rules' bölümü bir tablo (dict) olmalıdır.")

    font_raw = rules_section.get("font_file", data.get("font_file", ""))
    if not isinstance(font_raw, str):
        raise ValueError("'rules.font_file' metin olmalıdır.")
    font_file: Path | None = None
    if font_raw.strip():
        candidate = Path(font_raw.strip()).expanduser()
        if not candidate.is_absolute():
            candidate = (rules_path.parent / candidate).resolve()
        font_file = candidate

    whitelist_raw = rules_section.get("whitelist", data.get("whitelist"))
    return AnonRules(
        companies=_validate_str_dict(data.get("companies"), "companies"),
        people=_validate_str_dict(data.get("people"), "people"),
        addresses=_validate_str_dict(data.get("addresses"), "addresses"),
        custom=_validate_str_dict(data.get("custom"), "custom"),
        whitelist=_validate_whitelist(whitelist_raw),
        detectors=_validate_detectors(data.get("detectors")),
        font_file=font_file,
    )
