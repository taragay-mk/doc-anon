from __future__ import annotations

from conftest import (
    VALID_EMAIL,
    VALID_IBAN,
    VALID_MERSIS,
    VALID_PHONE,
    VALID_TCKN,
    VALID_VKN,
)

from doc_anon.config import AnonRules
from doc_anon.detectors import (
    detect_sensitive_spans,
    is_valid_tckn,
    is_valid_tr_iban,
    is_valid_vkn,
)


def _invalid_last_digit(num: str) -> str:
    wrong = (int(num[-1]) + 1) % 10
    return f"{num[:-1]}{wrong}"


def test_checksum_validators_accept_valid_and_reject_invalid() -> None:
    assert is_valid_vkn(VALID_VKN) is True
    assert is_valid_vkn(_invalid_last_digit(VALID_VKN)) is False
    assert is_valid_vkn("0000000000") is False

    assert is_valid_tckn(VALID_TCKN) is True
    assert is_valid_tckn(_invalid_last_digit(VALID_TCKN)) is False
    assert is_valid_tckn("01234567890") is False

    spaced_iban = " ".join(VALID_IBAN[i : i + 4] for i in range(0, 26, 4))
    assert is_valid_tr_iban(VALID_IBAN) is True
    assert is_valid_tr_iban(spaced_iban) is True
    assert is_valid_tr_iban(f"TR00{VALID_IBAN[4:]}") is False


def test_detects_all_categories_and_ignores_invalid_numbers() -> None:
    invalid_vkn = _invalid_last_digit(VALID_VKN)
    invalid_tckn = _invalid_last_digit(VALID_TCKN)
    spaced_iban = " ".join(VALID_IBAN[i : i + 4] for i in range(0, 26, 4))
    text = (
        f"VKN={VALID_VKN} FATURA={invalid_vkn} TCKN={VALID_TCKN} BARKOD={invalid_tckn} "
        f"IBAN={spaced_iban} MERSIS={VALID_MERSIS} MAIL={VALID_EMAIL} TEL={VALID_PHONE} ANKARA"
    )
    rules = AnonRules(whitelist=["ANKARA"])
    spans = detect_sensitive_spans(text, rules)
    by_cat = {s.category: s.text for s in spans}

    assert by_cat["VKN"] == VALID_VKN
    assert by_cat["TCKN"] == VALID_TCKN
    assert by_cat["IBAN"] == spaced_iban
    assert by_cat["MERSIS"] == VALID_MERSIS
    assert by_cat["EPOSTA"] == VALID_EMAIL
    assert by_cat["TEL"] == VALID_PHONE
    assert invalid_vkn not in [s.text for s in spans]
    assert invalid_tckn not in [s.text for s in spans]
    assert "ANKARA" not in [s.text for s in spans]


def test_turkish_license_plate_detection_and_false_positives() -> None:
    from doc_anon.detectors import anonymize_text, is_valid_tr_plate
    from doc_anon.mapper import AnonMapper

    for valid in ("06 AB 123", "34 KLM 45", "01 A 1234", "34 B 12345"):
        assert is_valid_tr_plate(valid) is True, f"Should accept {valid!r}"

    for invalid in (
        "00 AB 123",
        "82 AB 123",
        "50 TL 100",
        "20 KG 250",
        "12 NO 100",
        "30/11/2026",
        "ABC2026000001468",
        "06 QWE 12",
    ):
        assert is_valid_tr_plate(invalid) is False, f"Should reject {invalid!r}"

    rules = AnonRules()
    mapper = AnonMapper()
    masked, counts = anonymize_text("MF 1 04/11 06 AB 123 HGS YÜKLEME", rules, mapper)
    assert masked == "MF 1 04/11 PLAKA_01 HGS YÜKLEME"
    assert counts["PLAKA"] == 1

    # Different spacing maps to the exact same PLAKA alias
    masked2, _ = anonymize_text("Araç 06  AB   123 yakıt", rules, mapper)
    assert masked2 == "Araç PLAKA_01 yakıt"

    # Must not collide with VKN, TCKN, IBAN, or false-positive unit codes
    safe_text = (
        f"50 TL 100 | 20 KG 250 | 12 NO 100 | 30/11/2026 | "
        f"ABC2026000001468 | {VALID_VKN} | {VALID_TCKN} | {VALID_IBAN}"
    )
    spans = detect_sensitive_spans(safe_text, rules)
    assert all(s.category != "PLAKA" for s in spans)


def test_dated_16_digit_invoice_number_is_not_mersis() -> None:
    rules = AnonRules()
    inv_line = "25/11/2026-0092026000012345-Deneme Iletisim Hizmetleri A.S."
    spans = detect_sensitive_spans(inv_line, rules)
    assert all(s.category != "MERSIS" for s in spans)
    assert any(s.category == "FIRMA" and s.text == "Deneme Iletisim Hizmetleri A.S." for s in spans)

    # Explicit MERSİS label and standalone 16-digit MERSİS must still be detected
    labeled = detect_sensitive_spans("MERSİS: 0123456789012345", rules)
    assert any(s.category == "MERSIS" and s.text == "0123456789012345" for s in labeled)

    standalone = detect_sensitive_spans("0123456789012345", rules)
    assert any(s.category == "MERSIS" and s.text == "0123456789012345" for s in standalone)
