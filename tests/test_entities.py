"""Comprehensive synthetic tests for zero-config Turkish/international entity extractors."""

from __future__ import annotations

from doc_anon.config import AnonRules, load_profile
from doc_anon.detectors import detect_sensitive_spans
from doc_anon.entities import (
    extract_aggressive_person_spans,
    extract_company_spans,
    extract_labeled_person_spans,
    has_company_legal_suffix,
    is_non_entity_company,
    is_stopword_or_company_like_person,
    strip_doc_prefix,
)
from doc_anon.mapper import AnonMapper
from doc_anon.xlsx_anon import _is_person_label_cell


def test_extracts_turkish_and_international_companies_without_rules() -> None:
    samples = [
        ("Satıcı: ORNEK METAL SAN. VE TİC. A.Ş.", "ORNEK METAL SAN. VE TİC. A.Ş."),
        ("Alıcı: Marmara Lojistik LTD. ŞTİ.", "Marmara Lojistik LTD. ŞTİ."),
        ("Firma: Anadolu Enerji ANONİM ŞİRKETİ", "Anadolu Enerji ANONİM ŞİRKETİ"),
        ("Tedarikçi: Kuzey Yapı Ltd.Sti.", "Kuzey Yapı Ltd.Sti."),
        ("Vendor: Skopje Tech DOOEL", "Skopje Tech DOOEL"),
        ("Company: Example Systems GmbH", "Example Systems GmbH"),
        ("Bill To: Alpha Holdings A.G.", "Alpha Holdings A.G."),
        ("Payer: Acme Analytics LLC", "Acme Analytics LLC"),
        ("Client: Global Widget INC.", "Global Widget INC."),
        ("Counterparty: Star Trade CORP.", "Star Trade CORP."),
        ("Birim: Denizli Tarım KOOP.", "Denizli Tarım KOOP."),
    ]
    for line, expected in samples:
        spans = extract_company_spans(line)
        assert spans, f"Expected company match in: {line!r}"
        assert any(expected in s[2] for s in spans), f"Got {spans!r} for {line!r}"


def test_regression_first_word_preserved_and_stuck_or_dotless_suffixes() -> None:
    cases = [
        "ALFA PETROL A.Ş.",
        "BETA LOJİSTİK TİC.A.Ş.",
        "GAMA MADENCİLİK VE ENERJİ ANONİM ŞİRKETİ",
        "DELTA PETROL TİCARET LTD.ŞTİ.",
        "EPSİLON MAĞAZACILIK GIDA AŞ",
        "KUZEY ORGANİZE SANAYİ BÖLGE MÜDÜRLÜĞÜ",
        "ÖRNEK SAN.VE TİC.A.Ş.",
        "ÖRNEK SAN.VE.TİC.A.Ş.",
        "1.BETA LOJİSTİK TİC.A.Ş.",
    ]
    expected_full = {
        "1.BETA LOJİSTİK TİC.A.Ş.": "BETA LOJİSTİK TİC.A.Ş.",
    }
    for raw in cases:
        spans = extract_company_spans(raw)
        assert len(spans) == 1, f"Expected 1 span for {raw!r}, got {spans!r}"
        expected = expected_full.get(raw, raw)
        assert spans[0][2] == expected, f"Expected {expected!r}, got {spans[0][2]!r}"


def test_satici_prefix_and_cell_zero_map_to_same_firma_alias() -> None:
    mapper = AnonMapper()
    a_spans = extract_company_spans("Satıcı: ALFA PETROL A.Ş.")
    b_spans = extract_company_spans("ALFA PETROL A.Ş.")
    assert len(a_spans) == 1 and len(b_spans) == 1
    assert mapper.get_or_create("FIRMA", a_spans[0][2]) == "FIRMA_01"
    assert mapper.get_or_create("FIRMA", b_spans[0][2]) == "FIRMA_01"


def test_glued_date_and_invoice_prefix_stripped_from_company_spans() -> None:
    mapper = AnonMapper()
    alfa_prefixed = extract_company_spans("03/11/2026-76-ALFA PETROL A.Ş.")
    alfa_plain = extract_company_spans("ALFA PETROL A.Ş.")
    assert alfa_prefixed == [(14, 30, "ALFA PETROL A.Ş.")]
    assert mapper.get_or_create("FIRMA", alfa_prefixed[0][2]) == mapper.get_or_create(
        "FIRMA", alfa_plain[0][2]
    )

    beta1 = extract_company_spans("05/11/2026-ABC2026000001234-BETA GIDA A.Ş.")
    beta2 = extract_company_spans("12/11/2026-ABC2026000009876-BETA GIDA A.Ş.")
    assert len(beta1) == 1 and beta1[0][2] == "BETA GIDA A.Ş."
    assert len(beta2) == 1 and beta2[0][2] == "BETA GIDA A.Ş."
    assert mapper.get_or_create("FIRMA", beta1[0][2]) == mapper.get_or_create("FIRMA", beta2[0][2])

    cases = [
        (
            "10/11/2026-XYZ2026000010127-Kuzey Lojistik Ticaret A.Ş.",
            "Kuzey Lojistik Ticaret A.Ş.",
        ),
        (
            "25/11/2026-SP92026001777254-Ornek Satış ve Dijital İş Servisleri A.Ş.",
            "Ornek Satış ve Dijital İş Servisleri A.Ş.",
        ),
        (
            "25/11/2026-0092026000012345-Deneme Iletisim Hizmetleri A.S.",
            "Deneme Iletisim Hizmetleri A.S.",
        ),
        (
            "30/11/2026-P092026006207864-Bulut Telekomünikasyon A.S",
            "Bulut Telekomünikasyon A.S",
        ),
        (
            "09/11/2026-KL0202600001-KRM Birleşik Mağazalar A.Ş.",
            "KRM Birleşik Mağazalar A.Ş.",
        ),
    ]
    for raw, expected in cases:
        spans = extract_company_spans(raw)
        assert len(spans) == 1, f"Expected 1 span for {raw!r}, got {spans!r}"
        assert spans[0][2] == expected, f"Expected {expected!r}, got {spans[0][2]!r}"


def test_software_and_tab_names_rejected_as_companies() -> None:
    for bad in ("LUCA", "LUCA DEFTER", "LUCA MUTABAKAT", "Luca_Mutabakat", "KDV Kontrol", "Mizan"):
        assert is_non_entity_company(bad) is True, f"Should reject {bad!r}"
    assert is_non_entity_company("MİZAN LOJİSTİK A.Ş.") is False


def test_extracts_two_line_wrapped_company_title() -> None:
    text = "Mali Özet Raporu\nORNEK METAL SAN. VE TİC.\nA.Ş.\nVKN bilgisi aşağıdadır."
    spans = extract_company_spans(text)
    assert len(spans) == 1
    assert "ORNEK METAL SAN. VE TİC." in spans[0][2]
    assert "A.Ş." in spans[0][2]
    assert "Mali Özet" not in spans[0][2]

    text2 = "Rapor Başlığı\nMarmara Teknoloji\nLİMİTED ŞİRKETİ"
    spans2 = extract_company_spans(text2)
    assert len(spans2) == 1
    assert "Marmara Teknoloji" in spans2[0][2]
    assert "LİMİTED ŞİRKETİ" in spans2[0][2]


def test_company_punct_and_nfd_variants_match() -> None:
    nfd_text = "O\u0308rnek Ticaret A.S\u0327."
    spans = extract_company_spans(nfd_text)
    assert len(spans) == 1
    assert spans[0][2] == nfd_text

    nbsp_text = "Düzenleyen:\u00a0Akdeniz\u00a0Gıda\u00a0LTD.\u00a0ŞTİ."
    spans2 = extract_company_spans(nbsp_text)
    assert len(spans2) == 1
    assert "Akdeniz" in spans2[0][2]
    assert "ŞTİ." in spans2[0][2]


def test_extracts_labeled_persons_and_skips_company_after_label() -> None:
    text = (
        "Sayın Ahmet Yılmaz\n"
        "Yetkili: Mehmet Ali Demir\n"
        "Hazırlayan: Ayşe Kaya\n"
        "SMMM: Fatma Öztürk\n"
        "Av. Caner Aydın\n"
        "Satıcı: ORNEK METAL A.Ş.\n"
    )
    person_spans = extract_labeled_person_spans(text)
    names = [s[2] for s in person_spans]
    assert "Ahmet Yılmaz" in names
    assert "Mehmet Ali Demir" in names
    assert "Ayşe Kaya" in names
    assert "Fatma Öztürk" in names
    assert "Caner Aydın" in names
    assert all("ORNEK METAL" not in name for name in names)

    rules = AnonRules()
    spans = detect_sensitive_spans(text, rules)
    by_text = {s.text: s.category for s in spans}
    assert by_text["ORNEK METAL A.Ş."] == "FIRMA"
    assert by_text["Ahmet Yılmaz"] == "KISI"


def test_aggressive_names_and_accounting_stopwords() -> None:
    text = (
        "Genel Toplam\n"
        "Ara Toplam\n"
        "Hesap Kodu\n"
        "Hesap Adı\n"
        "Hesap Planı\n"
        "KDV Matrahı\n"
        "Hesaplanan KDV\n"
        "İndirilecek KDV\n"
        "Devreden KDV\n"
        "Ödenecek KDV\n"
        "Borç Bakiye\n"
        "Alacak Bakiye\n"
        "Gelir Tablosu\n"
        "Cari Hesap\n"
        "Yevmiye Fişi\n"
        "Mahsup Fişi\n"
        "Belge Türü\n"
        "Belge No\n"
        "Fiş Tarihi\n"
        "Ödeme Tarihi\n"
        "Düzenleme Tarihi\n"
        "Vergi Dairesi\n"
        "Türkiye Cumhuriyeti\n"
        "Hazine ve Maliye\n"
        "İstanbul Ankara\n"
        "Ocak Pazartesi\n"
        "Kerem Şahin\n"
        "ZEYNEP ARSLAN\n"
    )
    assert extract_labeled_person_spans(text) == []

    agg = extract_aggressive_person_spans(text)
    names = [s[2] for s in agg]
    assert "Kerem Şahin" in names
    assert "ZEYNEP ARSLAN" in names
    assert len(names) == 2


def test_detect_priority_rules_over_auto_and_company_over_person() -> None:
    text = "Satıcı: Özel Proje A.Ş. - Yetkili: Ahmet Yılmaz"
    rules = AnonRules(custom={"Özel Proje A.Ş.": "OZEL_01"})
    spans = detect_sensitive_spans(text, rules)
    by_text = {s.text: s.category for s in spans}
    assert by_text["Özel Proje A.Ş."] == "OZEL"
    assert by_text["Ahmet Yılmaz"] == "KISI"


def test_generic_profile_does_not_trigger_tr_legal_suffixes_or_geo_stopwords() -> None:
    generic = load_profile("generic")
    for sample in (
        "ORNEK A.Ş.",
        "Marmara Lojistik LTD. ŞTİ.",
        "YILDIZ TİCARET LİMİTED Şİ",
        "ORNEK İNŞ.NAK.TAAH.SAN.VE.TİC.LTD.ŞTİ.",
        "A.B.C.D.E.F.LTD ŞTİ",
        "DENEME ENERJİ AŞ",
    ):
        assert has_company_legal_suffix(sample, profile=generic) is False
        assert extract_company_spans(sample, profile=generic) == []

    # Full end-to-end detector call with generic profile must not detect TR legal suffix firms
    spans = detect_sensitive_spans("Satıcı: ORNEK A.Ş.", AnonRules(), profile=generic)
    assert all(s.category != "FIRMA" for s in spans)

    # TR geo/month/day words are NOT stopwords under the isolated generic profile
    for tr_word_pair in ("Ocak Pazartesi", "İstanbul Ankara"):
        assert is_stopword_or_company_like_person(tr_word_pair, profile=generic) is False
        assert is_stopword_or_company_like_person(tr_word_pair) is True

    # Under generic, person_label_regex is empty so labeled extraction is disabled
    assert extract_labeled_person_spans("Sayın Deniz Yılmaz", profile=generic) == []
    assert [s[2] for s in extract_labeled_person_spans("Sayın Deniz Yılmaz")] == ["Deniz Yılmaz"]

    # Under generic, ps_utts_prefix_regex is empty so PS/UTTS voucher prefixes are not stripped
    ps_line = "PS 96 03/11 ORNEK A.Ş."
    assert strip_doc_prefix(ps_line, profile=generic) == ps_line
    assert strip_doc_prefix(ps_line) == "ORNEK A.Ş."

    # Under generic, company_only_tokens / terminal_legal_tokens are empty
    assert is_stopword_or_company_like_person("Anadolu Holding", profile=generic) is False
    assert is_stopword_or_company_like_person("Anadolu Holding") is True

    # Under generic, xlsx_person_adjacent_labels is empty
    assert _is_person_label_cell("Adı Soyadı:", generic) is False
    assert _is_person_label_cell("Adı Soyadı:", load_profile("tr-muhasebe")) is True


def test_tr_muhasebe_dot_chained_and_truncated_legal_suffixes() -> None:
    tr_prof = load_profile("tr-muhasebe")
    cases = [
        "ORNEK İNŞ.NAK.TAAH.SAN.VE.TİC.LTD.ŞTİ.",
        "DENEME A.B.C.D.E.F.LTD ŞTİ",
        "YILDIZ EV GEREÇLERİ LİMİTED Şİ",
        "KUZEY PETROL DIŞ TİCARET LİMİT",
    ]
    for sample in cases:
        assert has_company_legal_suffix(sample, profile=tr_prof) is True
        spans = extract_company_spans(sample, profile=tr_prof)
        assert len(spans) == 1, f"Expected 1 span for {sample!r}, got {spans!r}"
        assert spans[0][2] == sample


def test_tr_muhasebe_person_labels_ps_utts_and_xlsx_adjacent_labels() -> None:
    tr_prof = load_profile("tr-muhasebe")
    assert [
        s[2] for s in extract_labeled_person_spans("Yetkili: DENİZ YILMAZ", profile=tr_prof)
    ] == ["DENİZ YILMAZ"]
    assert strip_doc_prefix("UTTS PS 18 05/11 ORNEK A.Ş.", profile=tr_prof) == "ORNEK A.Ş."
    assert strip_doc_prefix("PS 42 12/11 YILDIZ ŞEKERLEME", profile=tr_prof) == "YILDIZ ŞEKERLEME"
    assert _is_person_label_cell("Yetkili Kişi:", tr_prof) is True
    assert _is_person_label_cell("SMMM", tr_prof) is True
    assert _is_person_label_cell("Toplam", tr_prof) is False
