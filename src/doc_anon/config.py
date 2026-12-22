"""Configuration schema, TOML rule loader, and built-in domain profile loader."""

from __future__ import annotations

import importlib.resources as resources
import tomllib
from dataclasses import dataclass, field, replace
from functools import lru_cache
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
    enable_plate: bool = True
    detect_companies: bool = True
    detect_persons: bool = True


@dataclass(frozen=True, slots=True)
class ProfileConfig:
    """Loaded domain profile controlling voucher prefixes, stopwords, and hints."""

    name: str
    version: int = 1
    voucher_prefixes: tuple[str, ...] = ()
    bucket_tags: tuple[str, ...] = ()
    inactive_bucket_markers: tuple[str, ...] = ()
    ps_utts_prefix_regex: str = ""
    einvoice_no_regex: str = ""
    account_category_regex: str = ""
    person_label_regex: str = ""
    header_stopwords: frozenset[str] = frozenset()
    warning_keywords: frozenset[str] = frozenset()
    sector_hints: frozenset[str] = frozenset()
    plate_false_positive_codes: frozenset[str] = frozenset()
    geo_month_day_words: frozenset[str] = frozenset()
    legal_suffixes_full: tuple[str, ...] = ()
    legal_suffixes_truncated: tuple[str, ...] = ()
    legal_suffix_regex: str = ""
    upper_dotless_suffix_regex: str = ""
    terminal_legal_tokens: frozenset[str] = frozenset()
    company_only_tokens: frozenset[str] = frozenset()
    boundary_words: frozenset[str] = frozenset()
    leading_glue_words: frozenset[str] = frozenset()
    company_abbrevs: frozenset[str] = frozenset()
    company_continuation_tail: frozenset[str] = frozenset()
    xlsx_person_adjacent_labels: frozenset[str] = frozenset()
    optional_institutions: tuple[str, ...] = ()


def _load_str_tuple(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(item.strip() for item in raw if isinstance(item, str) and item.strip())


def _load_str_frozenset(raw: object, *, uppercase: bool = False) -> frozenset[str]:
    items = _load_str_tuple(raw)
    if uppercase:
        return frozenset(item.upper() for item in items)
    return frozenset(items)


@lru_cache(maxsize=8)
def load_profile(name: str = "tr-muhasebe") -> ProfileConfig:
    """Load a built-in profile by name via ``importlib.resources``.

    Supports ``"tr-muhasebe"`` (default) and ``"generic"`` (isolated minimal profile).
    """
    key = name.strip().lower()
    if key == "generic":
        return ProfileConfig(name="generic", version=1)

    filename_map = {
        "tr-muhasebe": "tr_muhasebe.toml",
        "tr_muhasebe": "tr_muhasebe.toml",
    }
    filename = filename_map.get(key)
    if filename is None:
        raise ValueError(
            f"Bilinmeyen profil: '{name}'. Desteklenen profiller: tr-muhasebe, generic"
        )

    resource = resources.files("doc_anon").joinpath("profiles", filename)
    raw_text = resource.read_text(encoding="utf-8")
    data = tomllib.loads(raw_text)

    profile_sec = data.get("profile", {}) if isinstance(data.get("profile"), dict) else {}
    vouchers_sec = data.get("vouchers", {}) if isinstance(data.get("vouchers"), dict) else {}
    patterns_sec = data.get("patterns", {}) if isinstance(data.get("patterns"), dict) else {}
    stop_sec = data.get("stopwords", {}) if isinstance(data.get("stopwords"), dict) else {}
    legal_sec = (
        data.get("legal_suffixes", {}) if isinstance(data.get("legal_suffixes"), dict) else {}
    )
    entities_sec = data.get("entities", {}) if isinstance(data.get("entities"), dict) else {}
    inst_sec = (
        data.get("optional_institutions", {})
        if isinstance(data.get("optional_institutions"), dict)
        else {}
    )
    terminal_tokens = _load_str_frozenset(legal_sec.get("terminal_tokens"))

    return ProfileConfig(
        name=str(profile_sec.get("name", key)),
        version=int(profile_sec.get("version", 1)),
        voucher_prefixes=_load_str_tuple(vouchers_sec.get("prefixes")),
        bucket_tags=_load_str_tuple(vouchers_sec.get("bucket_tags")),
        inactive_bucket_markers=_load_str_tuple(vouchers_sec.get("inactive_bucket_markers")),
        ps_utts_prefix_regex=str(vouchers_sec.get("ps_utts_prefix_regex", "")),
        einvoice_no_regex=str(patterns_sec.get("einvoice_no_regex", "")),
        account_category_regex=str(patterns_sec.get("account_category_regex", "")),
        person_label_regex=str(patterns_sec.get("person_label_regex", "")),
        header_stopwords=_load_str_frozenset(stop_sec.get("headers")),
        warning_keywords=_load_str_frozenset(stop_sec.get("warning_keywords")),
        sector_hints=_load_str_frozenset(stop_sec.get("sector_hints")),
        plate_false_positive_codes=_load_str_frozenset(
            stop_sec.get("plate_false_positive_codes"), uppercase=True
        ),
        geo_month_day_words=_load_str_frozenset(stop_sec.get("geo_month_day_words")),
        legal_suffixes_full=_load_str_tuple(legal_sec.get("full")),
        legal_suffixes_truncated=_load_str_tuple(legal_sec.get("truncated")),
        legal_suffix_regex=str(legal_sec.get("regex", "")),
        upper_dotless_suffix_regex=str(legal_sec.get("upper_dotless_regex", "")),
        terminal_legal_tokens=terminal_tokens,
        company_only_tokens=terminal_tokens
        | _load_str_frozenset(legal_sec.get("company_only_tokens")),
        boundary_words=_load_str_frozenset(entities_sec.get("boundary_words")),
        leading_glue_words=_load_str_frozenset(entities_sec.get("leading_glue_words")),
        company_abbrevs=_load_str_frozenset(entities_sec.get("company_abbrevs")),
        company_continuation_tail=_load_str_frozenset(
            entities_sec.get("company_continuation_tail")
        ),
        xlsx_person_adjacent_labels=_load_str_frozenset(
            entities_sec.get("xlsx_person_adjacent_labels")
        ),
        optional_institutions=_load_str_tuple(inst_sec.get("names")),
    )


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
        "enable_plate",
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
