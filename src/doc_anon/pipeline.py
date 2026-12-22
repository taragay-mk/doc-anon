"""Format-agnostic Pass 1 / Pass 2 anonymization pipeline orchestration."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .config import AnonRules, ProfileConfig, load_profile
from .detectors import Detection, detect_sensitive_spans
from .mapper import (
    AnonMapper,
    AnonResult,
    EntityPreview,
    normalize_whitespace,
    record_preview,
    tr_ascii_fold,
)
from .ollama_ner import (
    DEFAULT_OLLAMA_TIMEOUT,
    DEFAULT_OLLAMA_URL,
    apply_ambiguous_ollama_candidates,
)
from .table_context import extract_segmented_party_entities


@dataclass(slots=True)
class PipelineContext:
    """Shared state and orchestration helpers for PDF and XLSX anonymization pipelines."""

    base_rules: AnonRules
    mapper: AnonMapper
    profile: ProfileConfig
    effective_rules: AnonRules
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    preview_map: dict[tuple[str, str], tuple[str, int, str]] = field(default_factory=dict)
    source_overrides: dict[str, str] = field(default_factory=dict)
    table_companies: list[str] = field(default_factory=list)
    table_persons: list[str] = field(default_factory=list)
    ambiguous_bodies: list[str] = field(default_factory=list)
    _seen_companies: set[str] = field(default_factory=set)
    _seen_persons: set[str] = field(default_factory=set)
    _seen_ambiguous: set[str] = field(default_factory=set)

    @classmethod
    def create(
        cls,
        rules: AnonRules,
        mapper: AnonMapper,
        profile: ProfileConfig | None = None,
    ) -> PipelineContext:
        """Create a fresh context with the requested (or default) domain profile."""
        active_profile = profile if profile is not None else load_profile()
        return cls(
            base_rules=rules,
            mapper=mapper,
            profile=active_profile,
            effective_rules=rules,
        )

    def merge_entities(
        self,
        companies: Sequence[str],
        persons: Sequence[str],
        source_tag: str = "",
    ) -> None:
        """Record Pass-1 companies and persons without duplicates, tagging their source."""
        for company in companies:
            if company not in self._seen_companies:
                self._seen_companies.add(company)
                self.table_companies.append(company)
            if source_tag:
                self.source_overrides.setdefault(
                    normalize_whitespace(company).casefold(), source_tag
                )
        for person in persons:
            if person not in self._seen_persons:
                self._seen_persons.add(person)
                self.table_persons.append(person)
            if source_tag:
                self.source_overrides.setdefault(
                    normalize_whitespace(person).casefold(), source_tag
                )

    def ingest_segmented_rows(
        self,
        rows: Sequence[Sequence[object]],
        *,
        number_formats: Sequence[Sequence[str | None]] | None = None,
    ) -> None:
        """Run segmenter-based Pass-1 extraction on ``rows`` and merge results into context."""
        seg_res = extract_segmented_party_entities(
            rows,
            whitelist=self.base_rules.whitelist,
            number_formats=number_formats,
            known_persons=self.table_persons,
            known_companies=self.table_companies,
            mapper=self.mapper,
            profile=self.profile,
        )
        for cand in seg_res.candidates:
            self.source_overrides.setdefault(
                normalize_whitespace(cand.text).casefold(), cand.source
            )
        self.merge_entities(seg_res.companies, seg_res.persons)
        for body in seg_res.ambiguous_bodies:
            folded = tr_ascii_fold(body)
            if folded not in self._seen_ambiguous:
                self._seen_ambiguous.add(folded)
                self.ambiguous_bodies.append(body)

    def finalize_pass1(
        self,
        *,
        ollama_model: str | None = None,
        ollama_url: str = DEFAULT_OLLAMA_URL,
        ollama_timeout: float = DEFAULT_OLLAMA_TIMEOUT,
    ) -> AnonRules:
        """Merge Pass-1 discoveries and optional Ollama results into ``effective_rules``."""
        merged = (
            self.base_rules.with_ner_entities(self.table_companies, self.table_persons)
            if (self.table_companies or self.table_persons)
            else self.base_rules
        )
        self.effective_rules = apply_ambiguous_ollama_candidates(
            merged,
            self.ambiguous_bodies,
            ollama_model,
            ollama_url,
            ollama_timeout,
            self.source_overrides,
            self.warnings,
            profile=self.profile,
        )
        return self.effective_rules

    def detect_spans(self, text: str) -> list[Detection]:
        """Run Pass-2 detection using ``effective_rules``, ``mapper``, and ``profile``."""
        return detect_sensitive_spans(
            text,
            self.effective_rules,
            mapper=self.mapper,
            profile=self.profile,
        )

    def resolve_source(self, raw_text: str, default_source: str) -> str:
        """Return the highest-priority source tag recorded for ``raw_text``."""
        return self.source_overrides.get(normalize_whitespace(raw_text).casefold(), default_source)

    def record_hit(self, category: str, raw_text: str, alias: str, source: str) -> None:
        """Increment category count and aggregate the deduplicated preview entry."""
        self.counts[category] = self.counts.get(category, 0) + 1
        record_preview(self.preview_map, category, raw_text, alias, source)

    def anonymize_text_value(self, text: str) -> str:
        """Replace all detected sensitive spans in ``text`` while updating counts and previews."""
        spans = self.detect_spans(text)
        if not spans:
            return text
        parts: list[str] = []
        cursor = 0
        for span in spans:
            parts.append(text[cursor : span.start])
            alias = self.mapper.get_or_create(span.category, span.text, span.explicit_alias)
            parts.append(alias)
            src = self.resolve_source(span.text, span.source)
            self.record_hit(span.category, span.text, alias, src)
            cursor = span.end
        parts.append(text[cursor:])
        return "".join(parts)

    def build_result(
        self,
        source_path: Path,
        output_path: Path,
        *,
        dry_run: bool,
        add_zero_match_warning: bool = True,
    ) -> AnonResult:
        """Build the final sorted ``AnonResult`` for a processed or previewed document."""
        if add_zero_match_warning and not self.counts:
            self.warnings.append("0 eşleşme")
        previews = [
            EntityPreview(category=cat, raw_text=display, alias=alias, count=cnt, source=src_tag)
            for (cat, alias), (display, cnt, src_tag) in sorted(
                self.preview_map.items(), key=lambda kv: (kv[0][0], kv[0][1])
            )
        ]
        return AnonResult(
            source_path=source_path,
            output_path=output_path,
            counts=self.counts,
            warnings=self.warnings,
            status="Önizleme" if dry_run else "İşlendi",
            previews=previews,
        )
