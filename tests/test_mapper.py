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


def test_company_legal_suffix_punctuation_and_newline_variants_share_alias() -> None:
    mapper = AnonMapper()
    assert mapper.get_or_create("FIRMA", "ORNEK METAL A.Ş.") == "FIRMA_01"
    assert mapper.get_or_create("FIRMA", "ornek metal a.s.") == "FIRMA_01"
    assert mapper.get_or_create("FIRMA", "Ornek Metal A.Ş") == "FIRMA_01"
    assert mapper.get_or_create("FIRMA", "ORNEK\nMETAL   AŞ,") == "FIRMA_01"
    assert mapper.get_or_create("FIRMA", "Ornek Metal Anonim Şirketi") == "FIRMA_01"

    assert mapper.get_or_create("FIRMA", "MARMARA LOJİSTİK LTD. ŞTİ.") == "FIRMA_02"
    assert mapper.get_or_create("FIRMA", "marmara lojistik ltd.şti.") == "FIRMA_02"
    assert mapper.get_or_create("FIRMA", "Marmara Lojistik LTD ŞTİ") == "FIRMA_02"
    assert mapper.get_or_create("FIRMA", "Marmara Lojistik Limited Şirketi") == "FIRMA_02"

    assert mapper.get_or_create("FIRMA", "Kuzey Lojistik Ticaret A.Ş.") == "FIRMA_03"
    assert mapper.get_or_create("FIRMA", "KUZEY LOJİSTİK TİC.A.Ş.") == "FIRMA_03"


def test_unique_truncated_pdf_prefix_reconciles_with_full_xlsx_name() -> None:
    mapper = AnonMapper()
    full_name = "KUZEY MARMARA ENERJİ VE LOJİSTİK LTD. ŞTİ."
    truncated_pdf = "KUZEY MARMARA ENERJİ VE LO"  # >= 18 chars

    assert mapper.get_or_create("FIRMA", full_name) == "FIRMA_01"
    assert mapper.get_or_create("FIRMA", truncated_pdf) == "FIRMA_01"

    # Ambiguous prefix matching two distinct companies MUST keep separate aliases
    mapper2 = AnonMapper()
    assert mapper2.get_or_create("FIRMA", "AKDENİZ TEKNOLOJİ VE İNŞAAT A.Ş.") == "FIRMA_01"
    assert mapper2.get_or_create("FIRMA", "AKDENİZ TEKNOLOJİ VE GIDA LTD. ŞTİ.") == "FIRMA_02"
    ambiguous = "AKDENİZ TEKNOLOJİ VE"
    assert mapper2.get_or_create("FIRMA", ambiguous) == "FIRMA_03"


def test_person_turkish_case_fold_consistency() -> None:
    mapper = AnonMapper()
    assert mapper.get_or_create("KISI", "İSMAİL IŞIK") == "KISI_01"
    assert mapper.get_or_create("KISI", "ismail ışık") == "KISI_01"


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


def test_normalize_company_key_symmetric_parens_and_truncated_suffix() -> None:
    from doc_anon.mapper import normalize_company_key

    for raw in (
        "Tutar (TL)",
        "391 XML DIŞI (Ters / Virman / Kapanış)",
        "Örnek (Grup) A.Ş.",
    ):
        key = normalize_company_key(raw)
        assert "(" not in key
        assert ")" not in key

    mapper = AnonMapper()
    full = "KARTAL MAKİNA VE ENDÜSTRİYEL ÜRÜNLER SANAYİ DIŞ TİCARET LİMİTED ŞİRKETİ"
    trunc = "KARTAL MAKİNA VE ENDÜSTRİYEL ÜRÜNLER SANAYİ DIŞ TİCARET LİMİT"
    assert mapper.get_or_create("FIRMA", full) == "FIRMA_01"
    assert mapper.get_or_create("FIRMA", trunc) == "FIRMA_01"


def test_mapper_iter_known_terms_and_plaka_normalization() -> None:
    mapper = AnonMapper()
    assert mapper.get_or_create("PLAKA", "06 ab 123") == "PLAKA_01"
    assert mapper.get_or_create("PLAKA", "06  AB  123") == "PLAKA_01"
    assert mapper.get_or_create("PLAKA", "06AB123") == "PLAKA_01"
    assert mapper.get_or_create("KISI", "DENİZ YILMAZ") == "KISI_01"

    known = mapper.iter_known_terms(("KISI", "FIRMA"))
    assert known == [("KISI", "DENİZ YILMAZ", "KISI_01")]
