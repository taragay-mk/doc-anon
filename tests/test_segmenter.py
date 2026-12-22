"""Unit tests for the offset-preserving record segmenter."""

from __future__ import annotations

from doc_anon.segmenter import segment_text


def _assert_offset_invariant(raw: str, record) -> None:
    assert record.raw == raw
    for seg in record.segments:
        assert raw[seg.start : seg.end] == seg.text
    assert "".join(seg.text for seg in record.segments) == raw


def test_pipe_utts_ps_with_date_doc_prefix() -> None:
    raw = "191.108.20 | UTTS (PS) | 03/11/2026-153-BULUT EV GEREÇLERİ"
    rec = segment_text(raw)
    _assert_offset_invariant(raw, rec)

    assert rec.bucket_tag == "UTTS (PS)"
    by_role = [(s.role, s.text) for s in rec.segments if s.role != "separator"]
    assert ("account", "191.108.20") in by_role
    assert ("bucket", "UTTS (PS)") in by_role
    assert ("doc_prefix", "03/11/2026-153-") in by_role
    assert [s.text for s in rec.party_segments] == ["BULUT EV GEREÇLERİ"]


def test_pipe_inactive_bucket_xml_disi_does_not_emit_party() -> None:
    raw = "191.108.20 | XML DIŞI | 01/11/2026-1-Deneme virmanı"
    rec = segment_text(raw)
    _assert_offset_invariant(raw, rec)

    assert rec.bucket_tag is None
    assert rec.party_segments == ()
    assert any(s.role == "bucket" and s.text == "XML DIŞI" for s in rec.segments)


def test_einvoice_16_char_prefix_detected() -> None:
    raw = "21/11/2026-XYZ2026000000177-DENİZ YILMAZ"
    rec = segment_text(raw)
    _assert_offset_invariant(raw, rec)

    assert rec.has_einvoice_prefix is True
    assert any(
        s.role == "doc_prefix" and s.text == "21/11/2026-XYZ2026000000177-" for s in rec.segments
    )
    assert [s.text for s in rec.party_segments] == ["DENİZ YILMAZ"]


def test_ps_and_mf_voucher_prefixes_and_slash_split() -> None:
    ps_raw = "PS 96 03/11 YILDIZ PETROL A.Ş."
    ps_rec = segment_text(ps_raw)
    _assert_offset_invariant(ps_raw, ps_rec)
    assert ps_rec.voucher_type == "PS"
    assert any(s.role == "doc_prefix" and s.text == "PS 96 03/11 " for s in ps_rec.segments)

    mf_split_raw = "MF 584 26/11 CAN KAYA / YILDIZ ŞEKERLEME"
    mf_rec = segment_text(mf_split_raw)
    _assert_offset_invariant(mf_split_raw, mf_rec)
    assert mf_rec.voucher_type == "MF"
    assert any(s.role == "doc_prefix" and s.text == "MF 584 26/11 " for s in mf_rec.segments)
    assert [s.text for s in mf_rec.party_segments] == ["CAN KAYA", "YILDIZ ŞEKERLEME"]
    assert any(s.role == "separator" and s.text == " / " for s in mf_rec.segments)


def test_mf_plate_hgs_keeps_body_for_plate_detector() -> None:
    raw = "MF 1 04/11 06 AB 123 HGS YÜKLEME"
    rec = segment_text(raw)
    _assert_offset_invariant(raw, rec)

    assert rec.voucher_type == "MF"
    assert rec.party_segments == ()
    assert any(s.role == "doc_prefix" and s.text == "MF 1 04/11 " for s in rec.segments)
    assert any(s.role == "body" and s.text == "06 AB 123 HGS YÜKLEME" for s in rec.segments)


def test_slash_negative_cases_dates_ratios_and_three_part_lists() -> None:
    cases = [
        "03/11 tarihli kayıt",
        "7/24 servis bedeli",
        "VUK m. 231/5 uyarısı",
        "Z Raporu / Kantar / Fiş",
        "MF/ÖKC",
        "PS/UTTS",
        "Durum / Kova",
    ]
    for raw in cases:
        rec = segment_text(raw)
        _assert_offset_invariant(raw, rec)
        assert rec.party_segments == (), f"Unexpected party split for {raw!r}: {rec.segments}"
