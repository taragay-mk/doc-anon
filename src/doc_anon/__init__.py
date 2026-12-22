"""doc-anon: Deterministic anonymizer for text-based PDF and XLSX/XLSM files."""

from .config import AnonRules, DetectorConfig, load_rules
from .detectors import detect_sensitive_spans, is_valid_tckn, is_valid_tr_iban, is_valid_vkn
from .mapper import AnonMapper, AnonResult, EntityPreview, tr_casefold

__version__ = "0.1.0"

__all__ = [
    "AnonMapper",
    "AnonResult",
    "AnonRules",
    "DetectorConfig",
    "EntityPreview",
    "__version__",
    "detect_sensitive_spans",
    "is_valid_tckn",
    "is_valid_tr_iban",
    "is_valid_vkn",
    "load_rules",
    "tr_casefold",
]
