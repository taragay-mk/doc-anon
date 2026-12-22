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


def _wrap_trimmed_segment(raw: str, start: int, end: int, role: str) -> list[TextSegment]:
    t_start, t_end = _trim_slice(raw, start, end)
    out: list[TextSegment] = []
    if t_start > start:
        out.append(TextSegment(raw[start:t_start], start, t_start, "separator"))
    out.append(TextSegment(raw[t_start:t_end], t_start, t_end, role))
    if t_end < end:
        out.append(TextSegment(raw[t_end:end], t_end, end, "separator"))
    return out


def _consume_leading_prefixes(
    raw: str,
    start: int,
    end: int,
    profile: ProfileConfig,
) -> tuple[list[TextSegment], int, str | None, str | None, bool]:
    out: list[TextSegment] = []
    cur = start
    voucher_type: str | None = None
    found_bucket: str | None = None
    has_einvoice = False

    slice_text = raw[cur:end]
    lead_ws = len(slice_text) - len(slice_text.lstrip())
    if lead_ws:
        out.append(TextSegment(raw[cur : cur + lead_ws], cur, cur + lead_ws, "prefix"))
        cur += lead_ws
        slice_text = raw[cur:end]

    date_match = DATE_DOC_PREFIX_RE.match(slice_text)
    if date_match is not None:
        doc_no = date_match.group(1)
        has_einvoice = bool(
            profile.einvoice_no_regex
            and re.fullmatch(profile.einvoice_no_regex, doc_no, re.IGNORECASE)
        )
        p_end = cur + date_match.end()
        out.append(TextSegment(raw[cur:p_end], cur, p_end, "doc_prefix"))
        cur = p_end
        slice_text = raw[cur:end]

    voucher_re = _build_voucher_prefix_re(profile)
    v_match = voucher_re.match(slice_text) if voucher_re is not None else None
    if v_match is not None:
        voucher_type = v_match.group("vtype").upper()
        if v_match.group("utts"):
            found_bucket = "UTTS"
        p_end = cur + v_match.end()
        out.append(TextSegment(raw[cur:p_end], cur, p_end, "doc_prefix"))
        cur = p_end

    return out, cur, voucher_type, found_bucket, has_einvoice


def _split_body_on_slash(raw: str, cur: int, end: int, slash_idx: int) -> list[TextSegment]:
    l_start, l_end = _trim_slice(raw, cur, slash_idx)
    r_start, r_end = _trim_slice(raw, slash_idx + 1, end)
    out: list[TextSegment] = []
    if l_end > l_start:
        out.append(TextSegment(raw[l_start:l_end], l_start, l_end, "party"))
    out.append(TextSegment(raw[l_end:r_start], l_end, r_start, "separator"))
    if r_end > r_start:
        out.append(TextSegment(raw[r_start:r_end], r_start, r_end, "party"))
    if r_end < end:
        out.append(TextSegment(raw[r_end:end], r_end, end, "separator"))
    return out


def _segment_body_span(
    raw: str,
    cur: int,
    end: int,
    profile: ProfileConfig,
    *,
    as_party: bool,
    disable_party: bool,
) -> list[TextSegment]:
    if not disable_party:
        slash_idx = _find_party_slash_split(raw, cur, end, profile)
        if slash_idx is not None:
            return _split_body_on_slash(raw, cur, end, slash_idx)

    body_text = raw[cur:end]
    body_stripped = body_text.strip()
    if not body_stripped:
        return [TextSegment(body_text, cur, end, "separator")]

    is_plate_or_hgs = bool(_TR_PLATE_LIKE_RE.search(body_stripped)) or "hgs" in _fold_norm(
        body_stripped
    )
    role = "party" if (not disable_party and as_party and not is_plate_or_hgs) else "body"
    return _wrap_trimmed_segment(raw, cur, end, role)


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
    out, cur, voucher_type, found_bucket, has_einvoice = _consume_leading_prefixes(
        raw, start, end, profile
    )
    if cur < end:
        out.extend(
            _segment_body_span(
                raw,
                cur,
                end,
                profile,
                as_party=(force_party or has_einvoice),
                disable_party=disable_party,
            )
        )
    return out, voucher_type, found_bucket, has_einvoice


def _find_pipe_bucket_state(
    parts: list[re.Match[str]],
    profile: ProfileConfig,
) -> tuple[str | None, bool, int]:
    non_sep_indices = [i for i, m in enumerate(parts) if m.group(0) != "|"]
    bucket_tag: str | None = None
    has_inactive = False
    last_bucket_idx = -1

    for idx in non_sep_indices:
        seg_text = parts[idx].group(0).strip()
        if _matches_bucket_list(seg_text, profile.bucket_tags) is not None:
            bucket_tag = seg_text
            last_bucket_idx = idx
        elif _is_inactive_bucket(seg_text, profile):
            has_inactive = True

    target_idx = non_sep_indices[-1] if non_sep_indices else -1
    if last_bucket_idx != -1 and target_idx <= last_bucket_idx:
        target_idx = -1
    return bucket_tag, has_inactive, target_idx


def _segment_pipe_metadata_part(
    raw: str,
    start: int,
    end: int,
    profile: ProfileConfig,
) -> list[TextSegment]:
    stripped = raw[start:end].strip()
    if ACCOUNT_CODE_RE.fullmatch(stripped):
        return _wrap_trimmed_segment(raw, start, end, "account")
    if _matches_bucket_list(stripped, profile.bucket_tags) is not None or _is_inactive_bucket(
        stripped, profile
    ):
        return _wrap_trimmed_segment(raw, start, end, "bucket")
    return [TextSegment(raw[start:end], start, end, "prefix")]


def _segment_pipe_record(raw: str, profile: ProfileConfig) -> SegmentedRecord:
    parts = list(_PIPE_PART_RE.finditer(raw))
    bucket_tag, has_inactive, target_idx = _find_pipe_bucket_state(parts, profile)
    segments: list[TextSegment] = []
    voucher_type: str | None = None
    has_einvoice = False

    for idx, match in enumerate(parts):
        s, e = match.span()
        txt = match.group(0)
        if txt == "|":
            segments.append(TextSegment(txt, s, e, "separator"))
        elif idx == target_idx and txt.strip():
            content_segs, vtype, inline_bucket, einv = _segment_content_span(
                raw,
                s,
                e,
                profile,
                force_party=(bucket_tag is not None),
                disable_party=(has_inactive and bucket_tag is None),
            )
            segments.extend(content_segs)
            voucher_type = vtype or voucher_type
            bucket_tag = bucket_tag or inline_bucket
            has_einvoice = has_einvoice or einv
        else:
            segments.extend(_segment_pipe_metadata_part(raw, s, e, profile))

    return SegmentedRecord(
        raw=raw,
        segments=tuple(segments),
        voucher_type=voucher_type,
        bucket_tag=bucket_tag,
        has_einvoice_prefix=has_einvoice,
    )


def segment_text(raw: str, profile: ProfileConfig | None = None) -> SegmentedRecord:
    """Segment ``raw`` preserving exact character offsets (``raw[s.start:s.end] == s.text``)."""
    active_profile = profile if profile is not None else load_profile()
    if not raw:
        return SegmentedRecord(raw=raw, segments=())
    if "|" in raw:
        return _segment_pipe_record(raw, active_profile)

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
