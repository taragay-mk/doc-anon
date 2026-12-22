"""Offset-preserving record segmenter for structured accounting text lines and cells."""

from __future__ import annotations

import re

from .config import ProfileConfig, load_profile
from .mapper import normalize_whitespace, tr_ascii_fold
from .models import SegmentedRecord, TextSegment

ACCOUNT_CODE_RE = re.compile(r"^\d{2,4}(?:[.\-]\d{1,6})+$")
DATE_DOC_PREFIX_RE = re.compile(
    r"^(?:\d{2}[./]\d{2}[./]\d{4}|\d{4}-\d{2}-\d{2})"
    r"-([A-Za-z0-9]*\d[A-Za-z0-9]*)"
    r"(?:-[A-Za-z0-9]*\d[A-Za-z0-9]*)*-"
)
_PIPE_PART_RE = re.compile(r"[^|]+|\|")
_TR_PLATE_LIKE_RE = re.compile(r"\b(?:0[1-9]|[1-7][0-9]|8[01])\s+[A-PRSTUVYZ]{1,3}\s+\d{2,5}\b")
_SLASH_NON_PARTY_RE = re.compile(
    r"^(?:mf|okc|ps|utts|binek|kkeg|ters|virman|kapanis|mahsup|iptal|fis|"
    r"masraf|gumruk|dekont|z\s*raporu|kantar|xml(?:\s+disi)?|durum|kova|"
    r"borc|alacak|evet|hayir|e|h)$",
    re.IGNORECASE,
)


def _trim_slice(raw: str, start: int, end: int) -> tuple[int, int]:
    while start < end and raw[start].isspace():
        start += 1
    while end > start and raw[end - 1].isspace():
        end -= 1
    return start, end


def _fold_norm(text: str) -> str:
    return normalize_whitespace(tr_ascii_fold(text))


def _matches_bucket_list(text: str, candidates: tuple[str, ...]) -> str | None:
    folded = _fold_norm(text)
    stripped_acct = re.sub(r"^\d{3}\s+", "", folded).strip()
    for item in candidates:
        item_folded = _fold_norm(item)
        if folded == item_folded or stripped_acct == item_folded:
            return item
    return None


def _is_inactive_bucket(text: str, profile: ProfileConfig) -> bool:
    folded = _fold_norm(text)
    return any(_fold_norm(marker) in folded for marker in profile.inactive_bucket_markers)


def _build_voucher_prefix_re(profile: ProfileConfig) -> re.Pattern[str] | None:
    if not profile.voucher_prefixes:
        return None
    joined = "|".join(re.escape(p) for p in profile.voucher_prefixes)
    return re.compile(
        rf"^(?:(?P<utts>UTTS)\s+)?(?P<vtype>{joined})\s+\d+\s+\d{{2}}[./]\d{{2}}(?:[./]\d{{2,4}})?\s+",
        re.IGNORECASE,
    )


def _find_party_slash_split(raw: str, start: int, end: int, profile: ProfileConfig) -> int | None:
    """Return index of an in-body ``/`` separating exactly two party names, or ``None``."""
    sub = raw[start:end]
    slash_positions = [idx for idx, ch in enumerate(sub) if ch == "/"]
    if len(slash_positions) != 1:
        return None

    pos = slash_positions[0]
    left_raw = sub[:pos]
    right_raw = sub[pos + 1 :]
    left = left_raw.strip()
    right = right_raw.strip()
    if not left or not right:
        return None

    # Reject dates (03/11), fractions (3/4, 7/24), and legal citations (m. 231/5)
    left_edge = left.rsplit(None, 1)[-1]
    right_edge = right.split(None, 1)[0]
    if left_edge.isdigit() and right_edge.isdigit():
        return None

    # Require letter content on both sides and reject known bucket/header tags
    if sum(1 for ch in left if ch.isalpha()) < 2 or sum(1 for ch in right if ch.isalpha()) < 2:
        return None

    left_f = _fold_norm(left)
    right_f = _fold_norm(right)
    if _SLASH_NON_PARTY_RE.match(left_f) or _SLASH_NON_PARTY_RE.match(right_f):
        return None
    if left_f in {_fold_norm(h) for h in profile.header_stopwords}:
        return None
    if right_f in {_fold_norm(h) for h in profile.header_stopwords}:
        return None

    # Reject glued slash between non-space tokens when one side is just 1-3 char tag (e.g. PS/UTTS)
    if " " not in left_raw and " " not in right_raw and (len(left) <= 3 or len(right) <= 3):
        return None

    return start + pos


def _segment_content_span(
    raw: str,
    start: int,
    end: int,
    profile: ProfileConfig,
    *,
    force_party: bool,
    disable_party: bool,
) -> tuple[list[TextSegment], str | None, str | None, bool]:
    """Segment the main content slice into ``doc_prefix``, ``party``/``body``, and ``separator``."""
    out: list[TextSegment] = []
    cur = start
    voucher_type: str | None = None
    found_bucket: str | None = None
    has_einvoice = False

    # Step 2: leading date + invoice/document number prefix
    slice_text = raw[cur:end]
    lead_ws = len(slice_text) - len(slice_text.lstrip())
    if lead_ws:
        out.append(TextSegment(raw[cur : cur + lead_ws], cur, cur + lead_ws, "prefix"))
        cur += lead_ws
        slice_text = raw[cur:end]

    date_match = DATE_DOC_PREFIX_RE.match(slice_text)
    if date_match is not None:
        doc_no = date_match.group(1)
        if profile.einvoice_no_regex and re.fullmatch(
            profile.einvoice_no_regex, doc_no, re.IGNORECASE
        ):
            has_einvoice = True
        p_end = cur + date_match.end()
        out.append(TextSegment(raw[cur:p_end], cur, p_end, "doc_prefix"))
        cur = p_end
        slice_text = raw[cur:end]

    # Step 3: leading voucher prefix (PS / MF / SF / AF / YF)
    voucher_re = _build_voucher_prefix_re(profile)
    if voucher_re is not None:
        v_match = voucher_re.match(slice_text)
        if v_match is not None:
            voucher_type = v_match.group("vtype").upper()
            if v_match.group("utts"):
                found_bucket = "UTTS"
            p_end = cur + v_match.end()
            out.append(TextSegment(raw[cur:p_end], cur, p_end, "doc_prefix"))
            cur = p_end

    if cur >= end:
        return out, voucher_type, found_bucket, has_einvoice

    # Step 4: in-body '/' party separator (exactly two clean party sides)
    if not disable_party:
        slash_idx = _find_party_slash_split(raw, cur, end, profile)
        if slash_idx is not None:
            l_start, l_end = _trim_slice(raw, cur, slash_idx)
            r_start, r_end = _trim_slice(raw, slash_idx + 1, end)
            # Keep separator with any adjacent spaces so offsets tile ``raw`` seamlessly
            if l_end > l_start:
                out.append(TextSegment(raw[l_start:l_end], l_start, l_end, "party"))
            out.append(TextSegment(raw[l_end:r_start], l_end, r_start, "separator"))
            if r_end > r_start:
                out.append(TextSegment(raw[r_start:r_end], r_start, r_end, "party"))
            if r_end < end:
                out.append(TextSegment(raw[r_end:end], r_end, end, "separator"))
            return out, voucher_type, found_bucket, has_einvoice

    body_text = raw[cur:end]
    body_stripped = body_text.strip()
    if not body_stripped:
        out.append(TextSegment(body_text, cur, end, "separator"))
        return out, voucher_type, found_bucket, has_einvoice

    is_plate_or_hgs = bool(_TR_PLATE_LIKE_RE.search(body_stripped)) or "hgs" in _fold_norm(
        body_stripped
    )
    role = (
        "party"
        if (not disable_party and (force_party or has_einvoice) and not is_plate_or_hgs)
        else "body"
    )
    t_start, t_end = _trim_slice(raw, cur, end)
    if t_start > cur:
        out.append(TextSegment(raw[cur:t_start], cur, t_start, "separator"))
    out.append(TextSegment(raw[t_start:t_end], t_start, t_end, role))
    if t_end < end:
        out.append(TextSegment(raw[t_end:end], t_end, end, "separator"))
    return out, voucher_type, found_bucket, has_einvoice


def segment_text(raw: str, profile: ProfileConfig | None = None) -> SegmentedRecord:
    """Segment ``raw`` preserving exact character offsets (``raw[s.start:s.end] == s.text``)."""
    active_profile = profile if profile is not None else load_profile()
    if not raw:
        return SegmentedRecord(raw=raw, segments=())

    # Step 1: pipe ('|') segmentation
    if "|" in raw:
        parts = list(_PIPE_PART_RE.finditer(raw))
        non_sep_indices = [i for i, m in enumerate(parts) if m.group(0) != "|"]
        bucket_tag: str | None = None
        has_inactive_bucket = False
        last_bucket_part_idx = -1

        for idx in non_sep_indices:
            seg_text = parts[idx].group(0).strip()
            matched_tag = _matches_bucket_list(seg_text, active_profile.bucket_tags)
            if matched_tag is not None:
                bucket_tag = seg_text
                last_bucket_part_idx = idx
            elif _is_inactive_bucket(seg_text, active_profile):
                has_inactive_bucket = True

        target_part_idx = non_sep_indices[-1] if non_sep_indices else -1
        if last_bucket_part_idx != -1 and target_part_idx <= last_bucket_part_idx:
            target_part_idx = -1

        segments: list[TextSegment] = []
        voucher_type: str | None = None
        has_einvoice = False

        for idx, match in enumerate(parts):
            s, e = match.span()
            txt = match.group(0)
            if txt == "|":
                segments.append(TextSegment(txt, s, e, "separator"))
                continue

            stripped = txt.strip()
            if idx == target_part_idx and stripped:
                content_segs, vtype, inline_bucket, einv = _segment_content_span(
                    raw,
                    s,
                    e,
                    active_profile,
                    force_party=(bucket_tag is not None),
                    disable_party=(has_inactive_bucket and bucket_tag is None),
                )
                segments.extend(content_segs)
                voucher_type = vtype or voucher_type
                bucket_tag = bucket_tag or inline_bucket
                has_einvoice = has_einvoice or einv
            elif ACCOUNT_CODE_RE.fullmatch(stripped):
                t_s, t_e = _trim_slice(raw, s, e)
                if t_s > s:
                    segments.append(TextSegment(raw[s:t_s], s, t_s, "separator"))
                segments.append(TextSegment(raw[t_s:t_e], t_s, t_e, "account"))
                if t_e < e:
                    segments.append(TextSegment(raw[t_e:e], t_e, e, "separator"))
            elif _matches_bucket_list(
                stripped, active_profile.bucket_tags
            ) is not None or _is_inactive_bucket(stripped, active_profile):
                t_s, t_e = _trim_slice(raw, s, e)
                if t_s > s:
                    segments.append(TextSegment(raw[s:t_s], s, t_s, "separator"))
                segments.append(TextSegment(raw[t_s:t_e], t_s, t_e, "bucket"))
                if t_e < e:
                    segments.append(TextSegment(raw[t_e:e], t_e, e, "separator"))
            else:
                segments.append(TextSegment(txt, s, e, "prefix"))

        return SegmentedRecord(
            raw=raw,
            segments=tuple(segments),
            voucher_type=voucher_type,
            bucket_tag=bucket_tag,
            has_einvoice_prefix=has_einvoice,
        )

    # Non-pipe single text line / cell
    segs, voucher_type, bucket_tag, has_einvoice = _segment_content_span(
        raw,
        0,
        len(raw),
        active_profile,
        force_party=False,
        disable_party=False,
    )
    return SegmentedRecord(
        raw=raw,
        segments=tuple(segs),
        voucher_type=voucher_type,
        bucket_tag=bucket_tag,
        has_einvoice_prefix=has_einvoice,
    )
