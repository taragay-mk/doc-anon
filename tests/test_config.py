"""Tests for built-in domain profile loading and isolation."""

from __future__ import annotations

import pytest

from doc_anon.config import load_profile


def test_load_tr_muhasebe_profile() -> None:
    prof = load_profile("tr-muhasebe")
    assert prof.name == "tr-muhasebe"
    assert prof.version == 1
    assert "PS" in prof.voucher_prefixes
    assert "MF" in prof.voucher_prefixes
    assert "UTTS (PS)" in prof.bucket_tags
    assert "XML DIŞI" in prof.inactive_bucket_markers
    assert "TL" in prof.plate_false_positive_codes
    assert "KG" in prof.plate_false_positive_codes
    assert "NO" in prof.plate_false_positive_codes
    assert "petrol" in prof.sector_hints
    assert prof.optional_institutions == ()
    assert "A.Ş." in prof.legal_suffixes_full
    assert "LİMİTED Şİ" in prof.legal_suffixes_truncated
    assert "istanbul" in prof.geo_month_day_words
    assert "ocak" in prof.geo_month_day_words
    assert "pazartesi" in prof.geo_month_day_words
    assert "limited" in prof.legal_suffix_regex
    assert "AŞ" in prof.upper_dotless_suffix_regex


def test_load_generic_profile_is_isolated_and_rejects_unknown() -> None:
    generic = load_profile("generic")
    assert generic.name == "generic"
    assert generic.voucher_prefixes == ()
    assert generic.bucket_tags == ()
    assert generic.inactive_bucket_markers == ()
    assert generic.einvoice_no_regex == ""
    assert generic.account_category_regex == ""
    assert generic.header_stopwords == frozenset()
    assert generic.warning_keywords == frozenset()
    assert generic.sector_hints == frozenset()
    assert generic.plate_false_positive_codes == frozenset()
    assert generic.geo_month_day_words == frozenset()
    assert generic.legal_suffixes_full == ()
    assert generic.legal_suffixes_truncated == ()
    assert generic.legal_suffix_regex == ""
    assert generic.upper_dotless_suffix_regex == ""

    with pytest.raises(ValueError, match="Bilinmeyen profil"):
        load_profile("nonexistent-profile")
