"""doc-anon: Deterministic anonymizer for text-based PDF and XLSX files."""

from .config import AnonRules, DetectorConfig, load_rules
from .detectors import is_valid_tckn, is_valid_tr_iban, is_valid_vkn
from .mapper import AnonMapper, tr_casefold

__version__ = "0.1.0"

__all__ = [
    "AnonMapper",
    "AnonRules",
    "DetectorConfig",
    "__version__",
    "is_valid_tckn",
    "is_valid_tr_iban",
    "is_valid_vkn",
    "load_rules",
    "tr_casefold",
]
