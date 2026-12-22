"""Tests for targeted Ollama classification, HTTP 404/tags, think:false, and circuit breaker."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest

from doc_anon.cli import main
from doc_anon.ollama_ner import OllamaError, classify_ambiguous_bodies


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def _http_error(url: str, code: int, body: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url,
        code,
        "Error",
        hdrs=None,  # type: ignore[arg-type]
        fp=io.BytesIO(json.dumps(body, ensure_ascii=False).encode("utf-8")),
    )


def test_http_404_reads_error_body_and_lists_installed_models() -> None:
    def fake_urlopen(req, timeout=0):
        if req.full_url.endswith("/api/chat"):
            raise _http_error(req.full_url, 404, {"error": "model 'gemma4' not found"})
        if req.full_url.endswith("/api/tags"):
            return _FakeHTTPResponse({"models": [{"name": "gemma4:e4b"}, {"name": "qwen3:8b"}]})
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    with (
        patch("urllib.request.urlopen", side_effect=fake_urlopen),
        pytest.raises(OllamaError) as exc_info,
    ):
        classify_ambiguous_bodies(["DENİZ YILMAZ"], model="gemma4")

    msg = str(exc_info.value)
    assert exc_info.value.fatal is True
    assert "model 'gemma4' not found" in msg
    assert "gemma4:e4b" in msg
    assert "qwen3:8b" in msg


def test_sends_think_false_and_retries_without_think_when_rejected() -> None:
    seen_payloads: list[dict] = []

    def fake_urlopen(req, timeout=0):
        payload = json.loads(req.data.decode("utf-8"))
        seen_payloads.append(payload)
        if len(seen_payloads) == 1:
            assert payload.get("think") is False
            raise _http_error(req.full_url, 400, {"error": "unknown field: think"})
        assert "think" not in payload
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "classifications": [
                                {"text": "Yıldızlar Grubu", "label": "FIRMA"},
                                {"text": "LUCA DEFTER", "label": "FIRMA"},
                                {"text": "Kaan Yavuz", "label": "KISI"},
                            ]
                        },
                        ensure_ascii=False,
                    )
                }
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        cands, _warnings = classify_ambiguous_bodies(
            ["Yıldızlar Grubu", "LUCA DEFTER", "Kaan Yavuz"],
            model="gemma4:e4b",
        )

    assert len(seen_payloads) == 2
    assert [(c.text, c.kind, c.source) for c in cands] == [
        ("Yıldızlar Grubu", "FIRMA", "ollama"),
        ("Kaan Yavuz", "KISI", "ollama"),
    ]


def test_cli_circuit_breaker_stops_waiting_after_first_timeout(tmp_path: Path, capsys) -> None:
    for idx in (1, 2, 3):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws["A1"] = f"MF {idx} 15/11 DENİZ YILMAZ"
        wb.save(tmp_path / f"dosya_{idx}.xlsx")
        wb.close()

    call_count = 0

    def fake_timeout(req, timeout=0):
        nonlocal call_count
        call_count += 1
        raise TimeoutError("timed out")

    with patch("urllib.request.urlopen", side_effect=fake_timeout):
        rc = main(
            [
                str(tmp_path / "*.xlsx"),
                "--dry-run",
                "--ollama-model",
                "gemma4:e4b",
                "--ollama-timeout",
                "5",
            ]
        )

    out_text = capsys.readouterr().out
    assert rc == 1
    assert call_count == 1
    assert "devre kesici" in out_text.lower() or "devre dışı" in out_text.lower()


def test_classify_ambiguous_bodies_disabled_returns_empty() -> None:
    cands_off, warns_off = classify_ambiguous_bodies(["DENİZ YILMAZ"], model=None)
    assert cands_off == []
    assert warns_off == []
