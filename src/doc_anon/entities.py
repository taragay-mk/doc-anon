"""Profile-driven Turkish & international company and person entity extractors."""

from __future__ import annotations

import re
import unicodedata

from .config import ProfileConfig, load_profile
from .mapper import normalize_whitespace, tr_ascii_fold
from .segmenter import DATE_DOC_PREFIX_RE

_TR_UPPER = "A-ZÇĞİÖŞÜÂÎÛ"
_TR_LOWER = "a-zçğıöşüâîû"
_TR_LETTER = f"{_TR_UPPER}{_TR_LOWER}"

# Full + truncated legal suffix matcher (dot-chained and uppercase dotless handled separately)
_LEGAL_SUFFIX_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"organize\s+sanayi\s+bolge\s+mudurlugu"
    r"|organize\s+sanayi\s+bolgesi"
    r"|bolge\s+mudurlugu"
    r"|anonim\s+sirketi"
    r"|limited\s+sirketi"
    r"|kollektif\s+sirketi"
    r"|komandit\s+sirketi"
    r"|san\.?\s*ve\.?\s*tic\.?\s*a\.\s*s\.?"
    r"|tic\.?\s*ve\.?\s*san\.?\s*a\.\s*s\.?"
    r"|san\.?\s*ve\.?\s*tic\.?\s*ltd\.?\s*sti\.?"
    r"|tic\.?\s*ve\.?\s*san\.?\s*ltd\.?\s*sti\.?"
    r"|san\.?\s*tic\.?\s*a\.\s*s\.?"
    r"|san\.?\s*tic\.?\s*ltd\.?\s*sti\.?"
    r"|dis\s+tic\.?\s*a\.\s*s\.?"
    r"|dis\s+tic\.?\s*ltd\.?\s*sti\.?"
    r"|san\.?\s*ve\.?\s*tic\.?"
    r"|tic\.?\s*ve\.?\s*san\.?"
    r"|dis\s+tic\.?"
    r"|koll\.?\s*sti\.?"
    r"|kom\.?\s*sti\.?"
    r"|ltd\.?\s*sti\.?"
    r"|ltd\.\s*s\.?"
    r"|a\.\s*s\.?"
    r"|o\.\s*s\.\s*b\.?"
    r"|koop\.?"
    r"|kooperatifi"
    r"|holding"
    r"|a\.\s*g\."
    r"|gmbh"
    r"|d\.?o\.?o\.?e\.?l\.?"
    r"|d\.?o\.?o\.?"
    r"|l\.?l\.?c\.?"
    r"|inc\.?"
    r"|corp\.?"
    r"|limited\s+s(?:i(?:r(?:k(?:e(?:t)?)?)?)?)?"
    r"|anonim\s+s(?:i(?:r(?:k(?:e(?:t)?)?)?)?)?"
    r"|limit(?:e(?:d)?)?"
    r"|ltd\.?\s*st"
    r")(?=$|[\s,;:|)\]/\-…\u2026]|\.(?:\s|$|[…\u2026]))",
    re.IGNORECASE,
)
_UPPER_DOTLESS_SUFFIX_RE = re.compile(
    r"(?<![A-Za-zÇĞİÖŞÜçğıöşü0-9])(?:AŞ|AS|OSB)(?=$|[\s,;:|)\]/\-]|\.(?:\s|$))"
)
_PS_UTTS_PREFIX_RE = re.compile(
    r"^(?:UTTS\s+)?(?:PS|MF|SF|AF|YF)\s+\d+\s+\d{2}[./]\d{2}(?:[./]\d{2,4})?\s+",
    re.IGNORECASE,
)
_LEADING_NUMBER_PREFIX_RE = re.compile(r"^\d+[.)\-]\s*")
_SHORT_DOC_PREFIX_RE = re.compile(r"^(?:[A-Za-z0-9]{1,5}20\d{6,14}-|\d{16}-|\d+-)")
_BULLET_START_RE = re.compile(r"^[•·▪▸►*–—]\s*|^\-\s+")
_TOKEN_RE = re.compile(r"\S+")
_NAME_WORD_TITLE_RE = re.compile(rf"^[{_TR_UPPER}][{_TR_LOWER}'’\-]*\.?$")
_NAME_WORD_UPPER_RE = re.compile(rf"^[{_TR_UPPER}][{_TR_UPPER}'’\-]*\.?$")
_NAME_WORD_ANY_RE = re.compile(rf"^[{_TR_UPPER}][{_TR_LETTER}'’\-]*\.?$")

_BOUNDARY_WORDS = frozenset(
    {
        "satici",
        "alici",
        "musteri",
        "cari",
        "unvan",
        "sayin",
        "firma",
        "duzenleyen",
        "odeme",
        "hesap",
        "tedarikci",
        "gonderen",
        "gonderici",
        "muhatap",
        "borclu",
        "alacakli",
        "ad",
        "adi",
        "soyadi",
        "kurum",
        "sirket",
        "vkn",
        "tckn",
        "vn",
        "mersis",
        "iban",
        "tarih",
        "konu",
        "aciklama",
        "not",
        "tel",
        "telefon",
        "faks",
        "eposta",
        "e-posta",
        "adres",
        "belge",
        "fatura",
        "sira",
        "yetkili",
        "ilgili",
        "taraf",
        "kime",
        "kimden",
        "ps",
        "utts",
        "mf",
        "sf",
        "af",
        "yf",
        "to",
        "from",
        "company",
        "vendor",
        "customer",
        "client",
        "bill",
        "invoice",
        "payer",
        "payee",
        "beneficiary",
    }
)
_LEADING_GLUE_WORDS = frozenset(
    {
        "ve",
        "ile",
        "veya",
        "ya",
        "icin",
        "tarafindan",
        "olan",
        "ait",
        "uzerine",
        "hakkinda",
        "nezdinde",
        "odenen",
        "kesilen",
        "gonderilen",
        "alinan",
        "ilgili",
        "sayili",
        "nolu",
        "no",
        "tarihli",
        "tutarindaki",
        "adli",
        "unvanli",
        "firmasina",
        "firmasindan",
        "sirketine",
        "sirketinden",
        "da",
        "de",
        "ki",
        "bu",
        "su",
        "o",
        "bir",
    }
)
_COMPANY_ABBREVS = frozenset(
    {
        "san.",
        "tic.",
        "dis.",
        "ic.",
        "ltd.",
        "sti.",
        "a.",
        "s.",
        "koll.",
        "kom.",
        "koop.",
        "ins.",
        "muh.",
        "oto.",
        "tek.",
        "paz.",
        "tur.",
        "taah.",
        "ith.",
        "ihr.",
        "end.",
        "elek.",
        "mak.",
        "nak.",
        "loj.",
        "amb.",
        "kim.",
        "co.",
        "inc.",
        "corp.",
        "gmbh.",
        "a.g.",
        "a.s.",
        "a.s",
        "ltd.sti.",
    }
)
_COMPANY_CONTINUATION_TAIL = frozenset(
    {
        "ve",
        "san",
        "san.",
        "tic",
        "tic.",
        "dis",
        "dis.",
        "ic",
        "ic.",
        "koll",
        "koll.",
        "kom",
        "kom.",
        "anonim",
        "limited",
        "kollektif",
        "komandit",
        "holding",
        "metal",
        "otomotiv",
        "gida",
        "tekstil",
        "insaat",
        "enerji",
        "lojistik",
        "turizm",
        "teknoloji",
        "yazilim",
        "kimya",
        "makina",
        "makine",
        "elektrik",
        "elektronik",
        "plastik",
        "ambalaj",
        "saglik",
        "medikal",
        "tarim",
        "madencilik",
        "danismanlik",
        "muhendislik",
        "mimarlik",
        "iletisim",
        "ticaret",
        "sanayi",
    }
)
_TERMINAL_LEGAL_TOKENS = frozenset(
    {
        "a.s.",
        "a.s",
        "s.",
        "sti.",
        "sti",
        "ltd.sti.",
        "ltd.sti",
        "sirketi",
        "koop.",
        "koop",
        "kooperatifi",
        "gmbh",
        "dooel",
        "doo",
        "llc",
        "inc.",
        "inc",
        "corp.",
        "corp",
        "a.g.",
    }
)
_COMPANY_ONLY_TOKENS = _TERMINAL_LEGAL_TOKENS | frozenset(
    {
        "ltd",
        "ltd.",
        "anonim",
        "limited",
        "sirket",
        "kollektif",
        "komandit",
        "koll",
        "koll.",
        "kom",
        "kom.",
        "holding",
        "san",
        "san.",
        "tic",
        "tic.",
        "sanayi",
        "ticaret",
        "firma",
        "firmasi",
        "vakfi",
        "vakif",
        "dernegi",
        "dernek",
        "odasi",
        "bakanligi",
        "belediyesi",
        "mudurlugu",
    }
)
_GEO_MONTH_DAY_WORDS = frozenset(
    {
        # Months & days
        "ocak",
        "subat",
        "mart",
        "nisan",
        "mayis",
        "haziran",
        "temmuz",
        "agustos",
        "eylul",
        "ekim",
        "kasim",
        "aralik",
        "pazartesi",
        "sali",
        "carsamba",
        "persembe",
        "cuma",
        "cumartesi",
        "pazar",
        # Major cities & countries (common surnames like Aydın/Denizli intentionally omitted)
        "istanbul",
        "ankara",
        "izmir",
        "bursa",
        "antalya",
        "adana",
        "konya",
        "gaziantep",
        "kocaeli",
        "mersin",
        "kayseri",
        "eskisehir",
        "diyarbakir",
        "samsun",
        "trabzon",
        "turkiye",
        "cumhuriyeti",
        "hazine",
        "maliye",
        "bakanligi",
        "makedonya",
        "almanya",
        "ingiltere",
        "hollanda",
        "fransa",
        "italya",
        "ispanya",
        "abd",
        "rusya",
        "cin",
        "avrupa",
        "asya",
        "amerika",
        "uskup",
        "skopje",
        "berlin",
        "londra",
        "paris",
        "amsterdam",
        "korunmalidir",
        "komsu",
        "satir",
        "gizli",
        "mali",
        "yeni",
        "eski",
        "vergi",
        "dairesi",
        "daire",
        "plani",
        "kodu",
        "adi",
        "soyadi",
        "tarihi",
        "turu",
        "numarasi",
        "numara",
        "yevmiye",
        "fisi",
        "cari",
        "hesap",
        "belge",
        "fatura",
        "odeme",
        "duzenleme",
        "devreden",
        "odenecek",
        "indirilecek",
        "hesaplanan",
        "gelir",
        "tablosu",
        "bilanco",
        "mizan",
        "muavin",
        "luca",
        "kdv",
        "matrah",
        "matrahi",
        "borc",
        "alacak",
        "bakiye",
        "toplam",
        "genel",
        "ara",
        "no",
        "sayfa",
        "rapor",
        "raporu",
        "liste",
        "ozet",
        "yetkili",
        "ilgili",
        "sayin",
        "mudur",
        "yonetici",
        "duzenleyen",
        "hazirlayan",
        "onaylayan",
        "kontrol",
        "gonderen",
        "imza",
        "smmm",
        "ymm",
        "musavir",
        "muhasebe",
        "iban",
        "mersis",
        "vkn",
        "tckn",
        "gib",
        "hgs",
        "yukleme",
        "kaydi",
        "su",
        "elektrik",
        "dogalgaz",
    }
)
_PERSON_LABEL_RE = re.compile(
    r"(?<![A-Za-z0-9ÇĞİÖŞÜçğıöşü])("
    r"ad[ıi]\s+soyad[ıi]|ad\s+soyad|yetkili\s+ki[şs]i|ilgili\s+ki[şs]i|hesap\s+sahibi"
    r"|kontrol\s+eden|genel\s+m[üu]d[üu]r|mali\s+m[üu][şs]avir|muhasebe\s+sorumlusu"
    r"|s\.\s*m\.\s*m\.\s*m\.|y\.\s*m\.\s*m\.|smmm|ymm|say[ıi]n|sn\.|yetkili|ilgili"
    r"|y[öo]netici|m[üu]d[üu]r|d[üu]zenleyen|haz[ıi]rlayan|onaylayan|g[öo]nderen"
    r"|al[ıi]c[ıi]|sat[ıi]c[ıi]|tedarik[çc]i|imza|ad[ıi]|soyad[ıi]"
    r"|prof\.\s*dr\.|do[çc]\.\s*dr\.|av\.|dr\.|m[üu]h\."
    r")(?:\s*[:\-–—]\s*|\s+)",
    re.IGNORECASE,
)

XLSX_PERSON_ADJACENT_LABELS = frozenset(
    {
        "adi soyadi",
        "ad soyad",
        "yetkili",
        "yetkili kisi",
        "ilgili",
        "ilgili kisi",
        "yonetici",
        "genel mudur",
        "mudur",
        "duzenleyen",
        "hazirlayan",
        "onaylayan",
        "kontrol eden",
        "gonderen",
        "hesap sahibi",
        "imza",
        "smmm",
        "s.m.m.m.",
        "ymm",
        "y.m.m.",
        "mali musavir",
        "muhasebe sorumlusu",
        "adi",
        "soyadi",
    }
)


def _fold_words(text: str) -> list[str]:
    cleaned = re.sub(r"[_\W]+", " ", tr_ascii_fold(text))
    return [w for w in cleaned.split() if w]


def _profile_header_sets(profile: ProfileConfig) -> tuple[frozenset[str], frozenset[str]]:
    phrases = frozenset(" ".join(_fold_words(h)) for h in profile.header_stopwords if h.strip())
    tokens = frozenset(tok for phrase in phrases for tok in phrase.split() if len(tok) >= 2)
    return phrases, tokens


def _profile_warning_keywords(profile: ProfileConfig) -> frozenset[str]:
    return frozenset(" ".join(_fold_words(k)) for k in profile.warning_keywords if k.strip())


def _resolve_profile(profile: ProfileConfig | None) -> ProfileConfig:
    return profile if profile is not None else load_profile()


def strip_doc_prefix(text: str) -> str:
    """Strip leading pipe headers, ``PS``/``MF`` voucher prefixes, and glued date/doc numbers."""
    cur = text.strip()
    if "|" in cur:
        rightmost = cur.rsplit("|", 1)[-1].strip()
        if rightmost:
            cur = rightmost
    ps_match = _PS_UTTS_PREFIX_RE.match(cur)
    if ps_match is not None and cur[ps_match.end() :].strip():
        cur = cur[ps_match.end() :].strip()
    for doc_re in (DATE_DOC_PREFIX_RE, _SHORT_DOC_PREFIX_RE):
        doc_match = doc_re.match(cur)
        if doc_match is not None and cur[doc_match.end() :].strip():
            cur = cur[doc_match.end() :].strip()
            break
    return cur


def has_company_legal_suffix(text: str) -> bool:
    """Return True if ``text`` contains an explicit or truncated Turkish/intl legal suffix."""
    cleaned = normalize_whitespace(text)
    if not cleaned:
        return False
    return bool(
        _LEGAL_SUFFIX_RE.search(tr_ascii_fold(cleaned)) or _UPPER_DOTLESS_SUFFIX_RE.search(cleaned)
    )


def is_structural_non_entity(text: str, profile: ProfileConfig | None = None) -> bool:
    """Return True for table headers, bucket labels, bullet warnings, or account categories."""
    cleaned = normalize_whitespace(text)
    if not cleaned or len(cleaned) < 2:
        return True
    if has_company_legal_suffix(cleaned):
        return False
    if _BULLET_START_RE.match(cleaned) or any(ch in cleaned for ch in (">", "<", "%", "=")):
        return True
    prof = _resolve_profile(profile)
    folded_raw = tr_ascii_fold(cleaned)
    if prof.account_category_regex and re.match(
        prof.account_category_regex, folded_raw, re.IGNORECASE
    ):
        return True

    words = _fold_words(cleaned)
    if not words:
        return True
    folded_phrase = " ".join(words)
    header_phrases, header_tokens = _profile_header_sets(prof)
    if folded_phrase in header_phrases:
        return True
    warn_kw = _profile_warning_keywords(prof)
    if len(words) >= 5 and any(kw in folded_phrase for kw in warn_kw):
        return True
    if "fatura dedektifi" in folded_phrase or "xml vs muavin" in folded_phrase:
        return True
    if len(words) >= 8 and sum(1 for w in cleaned.split() if w[:1].islower()) >= 3:
        return True
    inactive_tokens = {
        tok for m in prof.inactive_bucket_markers for tok in _fold_words(m) if len(tok) >= 2
    }
    label_tokens = header_tokens | inactive_tokens | {"tl", "usd", "eur", "try", "vs", "fark"}
    return all(w in label_tokens for w in words)


def is_non_entity_company(text: str, profile: ProfileConfig | None = None) -> bool:
    """Return True if ``text`` is a software, tab, or accounting heading rather than a company."""
    cleaned = normalize_whitespace(text)
    if not cleaned or len(cleaned) < 2 or re.fullmatch(r"[\d.,/\-–—\s%]+", cleaned):
        return True
    if has_company_legal_suffix(cleaned):
        return False
    if is_structural_non_entity(cleaned, profile):
        return True
    if len(cleaned.split()) == 1 and "_" in cleaned:
        return True
    folded_phrase = " ".join(_fold_words(cleaned))
    return folded_phrase in {"luca", "luca defter", "luca mutabakat", "sheet", "sayfa", "logo"}


def is_stopword_or_company_like_person(text: str, profile: ProfileConfig | None = None) -> bool:
    """Return True if ``text`` looks like a heading, accounting label, or company name."""
    cleaned = normalize_whitespace(text)
    if not cleaned or len(cleaned) < 2 or any(ch.isdigit() for ch in cleaned) or "@" in cleaned:
        return True
    tokens = [t.strip(" ,;:|()[]{}<>\"'«»“”`—–-") for t in cleaned.split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return True
    if any(tr_ascii_fold(t) in _COMPANY_ONLY_TOKENS for t in tokens):
        return True
    if is_structural_non_entity(cleaned, profile):
        return True
    prof = _resolve_profile(profile)
    header_phrases, header_tokens = _profile_header_sets(prof)
    words = _fold_words(" ".join(tokens))
    if " ".join(words) in header_phrases:
        return True
    stop_words = _GEO_MONTH_DAY_WORDS | header_tokens | _COMPANY_ONLY_TOKENS
    return any(w in stop_words for w in words)


def is_valid_person_candidate(
    text: str,
    *,
    allow_single: bool = False,
    profile: ProfileConfig | None = None,
) -> bool:
    """Check whether ``text`` is a plausible 2–4 word Turkish/international person name."""
    cleaned = normalize_whitespace(text)
    if not cleaned or "\n" in text or re.search(r"[:;|/\\@=<>\d]", cleaned):
        return False
    tokens = [t.strip(" ,;:|()[]{}<>\"'«»“”`—–-") for t in cleaned.split()]
    tokens = [t for t in tokens if t]
    if not ((1 if allow_single else 2) <= len(tokens) <= 4):
        return False
    for tok in tokens:
        bare = tok.rstrip(".")
        if len(bare) < 2 and not (len(bare) == 1 and tok.endswith(".") and tok[0].isupper()):
            return False
        if not _NAME_WORD_ANY_RE.match(tok):
            return False
    return not is_stopword_or_company_like_person(" ".join(tokens), profile)


def _fold_preserving_length(text: str) -> tuple[str, list[tuple[int, int]]]:
    out: list[str] = []
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ("I", "i") and i + 1 < n and text[i + 1] == "\u0307":
            out.append("i")
            spans.append((i, i + 2))
            i += 2
            continue
        end = i + 1
        while end < n and unicodedata.combining(text[end]):
            end += 1
        for fc in tr_ascii_fold(unicodedata.normalize("NFC", text[i:end])):
            out.append(fc)
            spans.append((i, end))
        i = end
    return "".join(out), spans


def _is_dotted_company_abbrev(raw_tok: str) -> bool:
    stripped = raw_tok.strip(" ,;:|()[]{}<>\"'«»“”")
    if not stripped:
        return False
    if tr_ascii_fold(stripped) in _COMPANY_ABBREVS:
        return True
    bare = stripped.rstrip(".")
    alpha = [ch for ch in (bare if stripped.endswith(".") else stripped) if ch.isalpha()]
    if "." in bare and alpha and (all(ch.isupper() for ch in alpha) or stripped[0].isupper()):
        return True
    return bool(stripped.endswith(".") and alpha and all(ch.isupper() for ch in alpha))


def _ends_with_sentence_punct(raw_tok: str) -> bool:
    if raw_tok.endswith(("!", "?")):
        return True
    return raw_tok.endswith(".") and not _is_dotted_company_abbrev(raw_tok)


def _token_looks_company_body(raw_tok: str) -> bool:
    stripped = _LEADING_NUMBER_PREFIX_RE.sub("", raw_tok.strip(".,;:|()[]{}<>\"'«»“”"))
    if not stripped or re.search(r"[:;|\t]", raw_tok) or re.fullmatch(r"[\d.,/\-]+", stripped):
        return False
    low = tr_ascii_fold(stripped)
    if low in _BOUNDARY_WORDS or "@" in raw_tok or "http://" in low or "https://" in low:
        return False
    if (
        stripped in ("&", "-")
        or low in ("ve", "of", "and", "the", "for")
        or low in _COMPANY_ABBREVS
    ):
        return True
    return stripped[0].isupper() or (len(stripped) >= 2 and stripped.isupper())


def _is_plausible_company_body(body_text: str) -> bool:
    cleaned = body_text.strip(" ,;:|()[]{}<>\"'-–—")
    meaningful = [
        w.strip(".,;:|()[]{}\"'")
        for w in cleaned.split()
        if len(w.strip(".,;:|()[]{}\"'")) >= 2
        and not w.strip(".,;:|()[]{}\"'").isdigit()
        and tr_ascii_fold(w.strip(".,;:|()[]{}\"'")) not in _LEADING_GLUE_WORDS
        and tr_ascii_fold(w.strip(".,;:|()[]{}\"'")) not in _BOUNDARY_WORDS
        and tr_ascii_fold(w.strip(".,;:|()[]{}\"'")) not in _COMPANY_ONLY_TOKENS
    ]
    return bool(meaningful) and sum(1 for ch in cleaned if ch.isalpha()) >= 2


def _dedupe_longest(items: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    items.sort(key=lambda it: (-(it[1] - it[0]), it[0]))
    accepted: list[tuple[int, int, str]] = []
    for start, end, val in items:
        if not any(start < ae and end > as_ for as_, ae, _ in accepted):
            accepted.append((start, end, val))
    accepted.sort(key=lambda it: (it[0], it[1]))
    return accepted


def extract_company_spans(
    text: str,
    profile: ProfileConfig | None = None,
) -> list[tuple[int, int, str]]:
    """Detect Turkish & international company names (dot-chained, truncated, 2-line wrapped)."""
    if not text:
        return []
    folded, spans = _fold_preserving_length(text)
    if not folded:
        return []

    suffix_spans: list[tuple[int, int]] = [m.span() for m in _LEGAL_SUFFIX_RE.finditer(folded)]
    for um in _UPPER_DOTLESS_SUFFIX_RE.finditer(text):
        f_pos = [idx for idx, (os_, oe) in enumerate(spans) if oe > um.start() and os_ < um.end()]
        if f_pos and not any(f_pos[0] < se and f_pos[-1] + 1 > ss for ss, se in suffix_spans):
            suffix_spans.append((f_pos[0], f_pos[-1] + 1))
    if not suffix_spans:
        return []

    suffix_spans.sort()
    merged: list[tuple[int, int]] = []
    for s, e in suffix_spans:
        if merged:
            between = folded[merged[-1][1] : s]
            if (re.fullmatch(r"[\s,/\-.]*", between) and len(between) <= 6) or (
                between.count("\n") == 1 and re.fullmatch(r"\s*\n\s*", between)
            ):
                merged[-1] = (merged[-1][0], e)
                continue
        merged.append((s, e))

    results: list[tuple[int, int, str]] = []
    for suf_start, suf_end in merged:
        win = max(0, suf_start - 260)
        while win > 0 and not folded[win - 1].isspace():
            win -= 1
        prefix_folded = folded[win:suf_start]
        prefix_orig_start = spans[win][0] if win < len(spans) else 0
        suf_orig_start = spans[suf_start][0]
        suf_orig_end = spans[suf_end - 1][1]
        same_line_before = folded[
            suf_start - len(prefix_folded.split("\n")[-1]) : suf_start
        ].strip()

        orig_prefix = text[prefix_orig_start:suf_orig_start]
        tokens = list(_TOKEN_RE.finditer(orig_prefix))
        collected: list[re.Match[str]] = []
        last_end = len(orig_prefix)
        crossed_nl = False

        for tm in reversed(tokens):
            if len(collected) >= 18:
                break
            gap = orig_prefix[tm.end() : last_end]
            if re.search(r"[:;|\t\r]|--", gap) or gap.count("\n") >= 2:
                break
            if "\n" in gap:
                if crossed_nl:
                    break
                tok_low = tr_ascii_fold(tm.group(0).strip(".,;:|()[]{}"))
                is_heading = (
                    tok_low in _GEO_MONTH_DAY_WORDS and tok_low not in _COMPANY_CONTINUATION_TAIL
                )
                if (
                    tok_low in _TERMINAL_LEGAL_TOKENS
                    or is_heading
                    or not (
                        (not same_line_before and tm.group(0)[:1].isupper())
                        or tok_low in _COMPANY_CONTINUATION_TAIL
                    )
                ):
                    break
                crossed_nl = True

            raw_tok = tm.group(0)
            if raw_tok.endswith((":", ";", "|", "—", "–")):
                break
            check = raw_tok.lstrip("([{")
            if not check or _ends_with_sentence_punct(check):
                break
            tok_folded = tr_ascii_fold(check.strip(".,;:|()[]{}\"'"))
            if tok_folded in _BOUNDARY_WORDS:
                break

            if ":" in check or ";" in check or "|" in check:
                after = re.split(r"[:;|]", check)[-1].strip()
                if after and _token_looks_company_body(after):
                    sep = max(raw_tok.rfind(":"), raw_tok.rfind(";"), raw_tok.rfind("|"))
                    sub = tm.start() + sep + 1
                    while sub < tm.end() and orig_prefix[sub].isspace():
                        sub += 1
                    if m := _TOKEN_RE.match(orig_prefix, sub):
                        collected.append(m)
                break

            for prefix_re in (DATE_DOC_PREFIX_RE, _SHORT_DOC_PREFIX_RE, _LEADING_NUMBER_PREFIX_RE):
                if pm := prefix_re.match(check):
                    after = check[pm.end() :]
                    if after and _token_looks_company_body(after):
                        sub = tm.start() + (len(raw_tok) - len(check)) + pm.end()
                        if m := _TOKEN_RE.match(orig_prefix, sub):
                            collected.append(m)
                    break
            else:
                if not _token_looks_company_body(check):
                    break
                collected.append(tm)
                last_end = tm.start()
                if raw_tok.startswith(("(", "[", "{")):
                    break
                continue
            break

        collected.reverse()
        while collected:
            head = collected[0].group(0).strip(" ,;:|()[]{}<>\"'-–—")
            head_low = tr_ascii_fold(head.rstrip("."))
            keep_brand = head.isupper() and head_low in ("bir", "bu", "su", "o", "da", "de")
            if (
                not head
                or head in ("&", "-")
                or (head_low in _LEADING_GLUE_WORDS and not keep_brand)
            ):
                collected.pop(0)
            else:
                break
        if not collected:
            continue

        body_start = prefix_orig_start + collected[0].start()
        while body_start < suf_orig_start and text[body_start] in " ([{<\"'«“\t\n":
            body_start += 1
        span_text = text[body_start:suf_orig_end]
        if _is_plausible_company_body(
            text[body_start:suf_orig_start]
        ) and not is_non_entity_company(span_text, profile):
            results.append((body_start, suf_orig_end, span_text))

    return _dedupe_longest(results)


def _collect_name_tokens_after(
    text: str,
    start_pos: int,
    profile: ProfileConfig | None,
) -> tuple[int, int, str] | None:
    nl = text.find("\n", start_pos)
    line = text[start_pos:] if nl == -1 else text[start_pos:nl]
    if delim := re.search(r"[;|/\t<>@=:]", line):
        line = line[: delim.start()]
    tokens = list(_TOKEN_RE.finditer(line))
    if len(tokens) < 2:
        return None
    picked: list[re.Match[str]] = []
    for tm in tokens[:4]:
        raw = tm.group(0)
        cleaned = raw.strip(" ,()[]{}\"'«»“”")
        if not cleaned or any(ch.isdigit() for ch in cleaned):
            break
        if tr_ascii_fold(cleaned) in _COMPANY_ONLY_TOKENS:
            return None
        if not _NAME_WORD_ANY_RE.match(cleaned):
            break
        if tr_ascii_fold(cleaned.rstrip(".")) in _GEO_MONTH_DAY_WORDS:
            break
        picked.append(tm)
        if raw.endswith((",", ";", ")")) or (raw.endswith(".") and len(cleaned.rstrip(".")) > 1):
            break
    if len(picked) < 2:
        return None
    s = start_pos + picked[0].start()
    while s < start_pos + picked[0].end() and text[s] in " ,()[]{}\"'«»“”":
        s += 1
    e = start_pos + picked[-1].end()
    while e > s and text[e - 1] in " ,.;:()[]{}\"'«»“”":
        e -= 1
    cand = text[s:e]
    return (s, e, cand) if is_valid_person_candidate(cand, profile=profile) else None


def extract_labeled_person_spans(
    text: str,
    profile: ProfileConfig | None = None,
) -> list[tuple[int, int, str]]:
    """Extract person names anchored by Turkish labels or professional titles."""
    if not text:
        return []
    found = [
        res
        for m in _PERSON_LABEL_RE.finditer(text)
        if (res := _collect_name_tokens_after(text, m.end(), profile)) is not None
    ]
    return _dedupe_longest(found)


def extract_aggressive_person_spans(
    text: str,
    profile: ProfileConfig | None = None,
) -> list[tuple[int, int, str]]:
    """Extract label-less 2–4 word Title Case or ALL CAPS Turkish person name candidates."""
    if not text:
        return []
    prof = _resolve_profile(profile)
    _, header_tokens = _profile_header_sets(prof)
    stop_tokens = _GEO_MONTH_DAY_WORDS | header_tokens | _COMPANY_ONLY_TOKENS
    found: list[tuple[int, int, str]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        tokens = list(_TOKEN_RE.finditer(line.rstrip("\r\n")))
        i = 0
        while i < len(tokens):
            run: list[re.Match[str]] = []
            mode: str | None = None
            j = i
            while j < len(tokens) and len(run) < 4:
                raw = tokens[j].group(0)
                cleaned = raw.strip(" ,()[]{}\"'«»“”")
                bare = cleaned.rstrip(".")
                if (
                    re.search(r"[:;|/\\@=<>]", raw)
                    or not cleaned
                    or any(ch.isdigit() for ch in cleaned)
                    or (len(bare) < 2 and not (len(bare) == 1 and cleaned.endswith(".")))
                    or tr_ascii_fold(bare) in stop_tokens
                    or tr_ascii_fold(cleaned) in _COMPANY_ONLY_TOKENS
                ):
                    break
                tok_mode = (
                    "title"
                    if _NAME_WORD_TITLE_RE.match(cleaned) and not cleaned.isupper()
                    else "upper"
                    if _NAME_WORD_UPPER_RE.match(cleaned)
                    else ""
                )
                if not tok_mode or (mode is not None and mode != tok_mode):
                    break
                mode = tok_mode
                run.append(tokens[j])
                j += 1
                if raw.endswith((",", ";", ")")) or (raw.endswith(".") and len(bare) > 1):
                    break
            if len(run) >= 2:
                s, e = offset + run[0].start(), offset + run[-1].end()
                while s < e and text[s] in " ,()[]{}\"'«»“”":
                    s += 1
                while e > s and text[e - 1] in " ,.;:()[]{}\"'«»“”":
                    e -= 1
                cand = text[s:e]
                if is_valid_person_candidate(cand, profile=profile):
                    found.append((s, e, cand))
                i = j
            else:
                i += 1
        offset += len(line)
    return _dedupe_longest(found)
