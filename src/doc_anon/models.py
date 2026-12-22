"""Shared pipeline data models for segmentation and candidate detection."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TextSegment:
    """A slice of a raw record string with exact character offsets.

    Always satisfies ``raw[start:end] == text``.
    Valid roles: ``"prefix"``, ``"account"``, ``"bucket"``, ``"doc_prefix"``,
    ``"party"``, ``"body"``, ``"separator"``.
    """

    text: str
    start: int
    end: int
    role: str


@dataclass(frozen=True, slots=True)
class SegmentedRecord:
    """Structured offset-preserving segmentation of a single cell or text line."""

    raw: str
    segments: tuple[TextSegment, ...]
    voucher_type: str | None = None
    bucket_tag: str | None = None
    has_einvoice_prefix: bool = False

    @property
    def party_segments(self) -> tuple[TextSegment, ...]:
        """Return only segments tagged with ``role == 'party'``."""
        return tuple(seg for seg in self.segments if seg.role == "party")


@dataclass(frozen=True, slots=True)
class Candidate:
    """A unified anonymization candidate emitted by any detector or extractor.

    Common ``source`` values: ``"rules"``, ``"checksum"``, ``"regex"``,
    ``"table_anchor"``, ``"einvoice_prefix"``, ``"bucket_rule"``, ``"legal_suffix"``,
    ``"mapper_known"``, ``"profile_rule"``, ``"ollama"``.
    """

    text: str
    kind: str
    source: str
    confidence: float
    start: int = 0
    end: int = 0
    reason: str = ""
