"""Unit tests for the format-agnostic PipelineContext orchestration layer."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from doc_anon.config import AnonRules, load_profile
from doc_anon.mapper import AnonMapper
from doc_anon.pipeline import PipelineContext


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def test_pipeline_context_isolates_tr_muhasebe_and_generic_profiles() -> None:
    ctx_tr = PipelineContext.create(AnonRules(), AnonMapper(), load_profile("tr-muhasebe"))
    ctx_gen = PipelineContext.create(AnonRules(), AnonMapper(), load_profile("generic"))

    assert ctx_tr.profile.name == "tr-muhasebe"
    assert "UTTS (PS)" in ctx_tr.profile.bucket_tags
    assert ctx_gen.profile.name == "generic"
    assert ctx_gen.profile.bucket_tags == ()
    assert ctx_gen.profile.plate_false_positive_codes == frozenset()


def test_finalize_pass1_skips_ollama_when_disabled_and_applies_mock_source() -> None:
    ctx = PipelineContext.create(AnonRules(), AnonMapper())
    ctx.ingest_segmented_rows([["MF 66 23/11 DENİZ YILMAZ"]])
    assert ctx.ambiguous_bodies == ["DENİZ YILMAZ"]

    # Disabled Ollama makes zero network calls
    with patch("urllib.request.urlopen") as mock_open:
        ctx.finalize_pass1(ollama_model=None)
    mock_open.assert_not_called()
    assert "DENİZ YILMAZ" not in ctx.effective_rules.ner_persons

    # Enabled Ollama classifies ambiguous body and records source="ollama"
    fake_resp = _FakeHTTPResponse(
        {
            "message": {
                "content": json.dumps(
                    {"classifications": [{"text": "DENİZ YILMAZ", "label": "KISI"}]},
                    ensure_ascii=False,
                )
            }
        }
    )
    with patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
        ctx.finalize_pass1(ollama_model="gemma4:e4b")
    assert mock_open.call_count == 1
    assert "DENİZ YILMAZ" in ctx.effective_rules.ner_persons
    assert ctx.resolve_source("DENİZ YILMAZ", "fallback") == "ollama"


def test_pipeline_context_preview_and_cross_reference_kisi_consistency(tmp_path: Path) -> None:
    mapper = AnonMapper()
    assert mapper.get_or_create("KISI", "DENİZ YILMAZ") == "KISI_01"

    ctx = PipelineContext.create(AnonRules(), mapper)
    masked = ctx.anonymize_text_value("05/11/2026-2026000000123-DENİZ YILMAZ")
    assert masked == "05/11/2026-2026000000123-KISI_01"

    res = ctx.build_result(tmp_path / "a.xlsx", tmp_path / "a_anon.xlsx", dry_run=True)
    assert res.status == "Önizleme"
    assert res.counts == {"KISI": 1}
    assert len(res.previews) == 1
    assert res.previews[0].alias == "KISI_01"
    assert res.previews[0].source == "mapper_known"
