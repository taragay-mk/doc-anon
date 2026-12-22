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
