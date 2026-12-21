from __future__ import annotations

from pathlib import Path

from doc_anon.mapper import AnonMapper


def test_turkish_case_insensitive_consistent_mapping() -> None:
    mapper = AnonMapper()
    a1 = mapper.get_or_create("FIRMA", "İSTANBUL TİCARET A.Ş.")
    a2 = mapper.get_or_create("FIRMA", "istanbul ticaret a.ş.")
    a3 = mapper.get_or_create("FIRMA", "IĞDIR TARIM LTD.")
    a4 = mapper.get_or_create("FIRMA", "ığdır tarım ltd.")

    assert a1 == "FIRMA_01"
    assert a2 == "FIRMA_01"
    assert a3 == "FIRMA_02"
    assert a4 == "FIRMA_02"


def test_iban_spaced_and_compact_share_alias_and_persist(tmp_path: Path) -> None:
    map_path = tmp_path / "mapping.json"
    mapper = AnonMapper()
    compact = "TR330006100519786457841326"
    spaced = "TR33 0006 1005 1978 6457 8413 26"

    alias1 = mapper.get_or_create("IBAN", compact)
    alias2 = mapper.get_or_create("IBAN", spaced)
    assert alias1 == "IBAN_01"
    assert alias2 == "IBAN_01"

    mapper.save(map_path)
    loaded = AnonMapper.load(map_path)
    assert loaded.get_or_create("IBAN", compact) == "IBAN_01"
    assert loaded.get_or_create("IBAN", "TR000000000000000000000001") == "IBAN_02"
