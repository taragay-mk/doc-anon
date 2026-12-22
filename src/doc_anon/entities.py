"""Zero-config Turkish & international company and person entity extractors."""

from __future__ import annotations

import re
import unicodedata

from .mapper import normalize_whitespace, tr_ascii_fold

# Turkish + Latin letter class (NFC)
_TR_UPPER = "A-ZÇĞİÖŞÜÂÎÛ"
_TR_LOWER = "a-zçğıöşüâîû"
_TR_LETTER = f"{_TR_UPPER}{_TR_LOWER}"
_TR_WORD_CHAR = f"{_TR_LETTER}0-9"

# Legal suffix patterns applied to whitespace-normalized ASCII-folded or NFC text.
# Using ASCII-folded forms avoids Turkish İ/i and I/ı mismatches as well as A.Ş./A.S. variants.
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
    r")(?=$|[\s,;:|)\]/\-]|\.(?:\s|$))",
    re.IGNORECASE,
)

# Dotless uppercase suffixes matched directly against the original (case-sensitive) text
# so ordinary words like lowercase "as" / "aş" are never misclassified as companies.
_UPPER_DOTLESS_SUFFIX_RE = re.compile(
    r"(?<![A-Za-zÇĞİÖŞÜçğıöşü0-9])(?:AŞ|AS|OSB)(?=$|[\s,;:|)\]/\-]|\.(?:\s|$))"
)

# Software, worksheet tab, and accounting headings that must never be tagged as FIRMA
COMPANY_NON_ENTITY_STOPWORDS = frozenset(
    {
        "luca",
        "luca defter",
        "luca mutabakat",
        "mutabakat",
        "mizan",
        "muavin",
        "yevmiye",
        "yevmiye fisi",
        "mahsup fisi",
        "acilis fisi",
        "kapanis fisi",
        "tahsilat fisi",
        "tediye fisi",
        "kdv",
        "kdv kontrol",
        "kdv beyanname",
        "kdv beyannamesi",
        "kdv matrahi",
        "hesaplanan kdv",
        "indirilecek kdv",
        "devreden kdv",
        "odenecek kdv",
        "gelir tablosu",
        "bilanco",
        "cari hesap",
        "hesap plani",
        "hesap kodu",
        "hesap adi",
        "genel toplam",
        "ara toplam",
        "borc bakiye",
        "alacak bakiye",
        "belge turu",
        "belge no",
        "fis tarihi",
        "odeme tarihi",
        "duzenleme tarihi",
        "vergi dairesi",
        "turkiye cumhuriyeti",
        "hazine ve maliye",
        "sheet",
        "sayfa",
        "ozet",
        "rapor",
        "detay",
        "liste",
        "kontrol",
        "taslak",
        "tablo",
        "grafik",
        "logo",
        "onay kodu",
        "tahakkuk no",
        "beyanname",
        "donem",
        "vergi donemi",
        "hesap donemi",
        "beyan donemi",
        "dosya tarih araligi",
        "secilen ay",
        "rapor tarihi",
        "baski tarihi",
        "saat",
        "zirve",
        "mikro",
        "parasut",
        "netsis",
        "nebim",
        "eta",
    }
)

_LEADING_NUMBER_PREFIX_RE = re.compile(r"^\d+[.)\-]\s*")

# Leading date / invoice-number prefixes glued directly to brand names with '-'
# e.g. "03/11/2026-76-ALFA", "10/11/2026-XYZ2026000010127-Kuzey",
# "25/11/2026-0092026000012345-Deneme", "09/11/2026-KL0202600001-KRM".
_DOC_PREFIX_RE = re.compile(
    r"^(?:"
    r"(?:\d{2}[./]\d{2}[./]\d{4}|\d{4}-\d{2}-\d{2})"
    r"(?:-[A-Za-z0-9]*\d[A-Za-z0-9]*)*-"
    r"|[A-Za-z0-9]{1,5}20\d{6,14}-"
    r"|\d{16}-"
    r"|\d+-"
    r")"
)


def strip_doc_prefix(text: str) -> str:
    """Strip a leading glued date/invoice-number prefix (e.g. ``DD/MM/YYYY-No-``)."""
    match = _DOC_PREFIX_RE.match(text)
    if match is None:
        return text
    remainder = text[match.end() :]
    return remainder if remainder else text


# Standalone labels / separators that terminate backward company name collection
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

# Leading glue words stripped from the start of a collected company span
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

# Words allowed inside company names even though they end with a period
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
        "plst.",
        "st.",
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

# Tokens that indicate a company body continues across a single newline.
# Terminal legal suffixes (a.s., ltd.sti., sti., dooel, gmbh, etc.) are intentionally excluded
# so two separate companies on consecutive lines are never merged together.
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
        "ins.",
        "muh.",
        "paz.",
        "ith.",
        "ihr.",
        "taah.",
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

# Suffix keywords used to detect company phrases erroneously captured as person names
_COMPANY_ONLY_TOKENS = frozenset(
    {
        "a.s.",
        "a.s",
        "as.",
        "ltd",
        "ltd.",
        "sti",
        "sti.",
        "ltd.sti.",
        "ltd.sti",
        "anonim",
        "limited",
        "sirketi",
        "sirket",
        "kollektif",
        "komandit",
        "koll",
        "koll.",
        "kom",
        "kom.",
        "koop",
        "koop.",
        "kooperatifi",
        "holding",
        "gmbh",
        "dooel",
        "doo",
        "llc",
        "inc",
        "inc.",
        "corp",
        "corp.",
        "a.g.",
        "san",
        "san.",
        "tic",
        "tic.",
        "sanayi",
        "ticaret",
        "firma",
        "firması",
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

# Accounting, finance, document heading, date, and geographic stopwords (ASCII-folded)
PERSON_PHRASE_STOPWORDS = frozenset(
    {
        "genel toplam",
        "ara toplam",
        "hesap kodu",
        "hesap adi",
        "hesap plani",
        "kdv matrahi",
        "hesaplanan kdv",
        "indirilecek kdv",
        "devreden kdv",
        "odenecek kdv",
        "borc bakiye",
        "alacak bakiye",
        "gelir tablosu",
        "bilanco",
        "mizan",
        "muavin",
        "cari hesap",
        "yevmiye fisi",
        "mahsup fisi",
        "belge turu",
        "belge no",
        "fis tarihi",
        "odeme tarihi",
        "duzenleme tarihi",
        "vergi dairesi",
        "turkiye cumhuriyeti",
        "hazine ve maliye",
        "maliye bakanligi",
        "ticaret sicil",
        "ticaret odasi",
        "sanayi odasi",
        "vergi no",
        "kimlik no",
        "mersis no",
        "fatura no",
        "sira no",
        "tarih araligi",
        "rapor tarihi",
        "kdv orani",
        "kdv tutari",
        "genel mudur",
        "yetkili kisi",
        "ilgili kisi",
        "adi soyadi",
        "ad soyad",
        "hesap sahibi",
        "kontrol eden",
        "mali musavir",
        "yeminli mali musavir",
        "serbest muhasebeci",
        "diger gelirler",
        "diger giderler",
        "donem net",
        "oz kaynaklar",
        "donen varliklar",
        "duran varliklar",
        "kisa vadeli",
        "uzun vadeli",
        "yabanci kaynaklar",
        "aktif toplam",
        "pasif toplam",
        "nakit akis",
        "tahsilat fisi",
        "tediye fisi",
        "acilis fisi",
        "kapanis fisi",
    }
)

PERSON_WORD_STOPWORDS = frozenset(
    {
        # Accounting & finance
        "genel",
        "ara",
        "toplam",
        "toplami",
        "hesap",
        "kodu",
        "kod",
        "adi",
        "ad",
        "plani",
        "plan",
        "kdv",
        "matrah",
        "matrahi",
        "hesaplanan",
        "indirilecek",
        "devreden",
        "odenecek",
        "borc",
        "alacak",
        "bakiye",
        "bakiyesi",
        "gelir",
        "gelirler",
        "gider",
        "giderler",
        "tablo",
        "tablosu",
        "bilanco",
        "mizan",
        "muavin",
        "cari",
        "yevmiye",
        "mahsup",
        "fis",
        "fisi",
        "belge",
        "turu",
        "tur",
        "no",
        "numara",
        "numarasi",
        "tarih",
        "tarihi",
        "odeme",
        "duzenleme",
        "vergi",
        "dairesi",
        "daire",
        "turkiye",
        "cumhuriyeti",
        "cumhuriyet",
        "hazine",
        "maliye",
        "bakanlik",
        "bakanligi",
        "fatura",
        "efatura",
        "earsiv",
        "edefter",
        "ebeyan",
        "beyanname",
        "stopaj",
        "muhtasar",
        "damga",
        "kurumlar",
        "tevkifat",
        "istisna",
        "muafiyet",
        "oran",
        "orani",
        "tutar",
        "tutari",
        "miktar",
        "birim",
        "fiyat",
        "iskonto",
        "iade",
        "alis",
        "satis",
        "stok",
        "kasa",
        "banka",
        "sube",
        "subesi",
        "cek",
        "senet",
        "nakit",
        "doviz",
        "tl",
        "try",
        "usd",
        "eur",
        "gbp",
        "donem",
        "aylik",
        "yillik",
        "acilis",
        "kapanis",
        "devir",
        "aktif",
        "pasif",
        "varlik",
        "varliklar",
        "kaynak",
        "kaynaklar",
        "ozkaynak",
        "ozkaynaklar",
        "donen",
        "duran",
        "brut",
        "net",
        "kar",
        "zarar",
        "masraf",
        "ucret",
        "maas",
        "prim",
        "sigorta",
        "sgk",
        "bagkur",
        "personel",
        "calisan",
        "isveren",
        "ortaklar",
        "alicilar",
        "saticilar",
        "borclar",
        "alacaklar",
        "amortisman",
        "karsilik",
        "tahsilat",
        "tediye",
        "hareket",
        "hareketler",
        "kayit",
        "kalem",
        "aciklama",
        "detay",
        "ozet",
        "rapor",
        "raporu",
        "liste",
        "listesi",
        "kontrol",
        "onay",
        "imza",
        "sayfa",
        "satir",
        "sutun",
        "durum",
        "sonuc",
        "fark",
        "musteri",
        "satici",
        "alici",
        "tedarikci",
        "yetkili",
        "ilgili",
        "sayin",
        "mudur",
        "yonetici",
        "baskan",
        "kurum",
        "merkez",
        "merkezi",
        "bolum",
        "bolumu",
        "adres",
        "sehir",
        "ilce",
        "mahalle",
        "cadde",
        "sokak",
        "kat",
        "telefon",
        "faks",
        "eposta",
        "posta",
        "iban",
        "mersis",
        "vkn",
        "tckn",
        "gib",
        "smmm",
        "ymm",
        "musavir",
        "muhasebe",
        "finans",
        "yonetim",
        "defter",
        "defteri",
        "beyan",
        "tahakkuk",
        "ekstre",
        "dekont",
        "makbuz",
        "irsaliye",
        "siparis",
        "sozlesme",
        "teklif",
        "proje",
        "subat",
        "mali",
        "ticari",
        "resmi",
        "ozel",
        "yeni",
        "eski",
        "buyuk",
        "kucuk",
        "kismi",
        "tam",
        "ilk",
        "son",
        "tum",
        "butun",
        "diger",
        "sicil",
        "odasi",
        "sayili",
        "nolu",
        "soyadi",
        "soyad",
        "unvan",
        "duzenleyen",
        "hazirlayan",
        "onaylayan",
        "gonderen",
        "sahibi",
        "kisi",
        "not",
        "notlar",
        "bilgi",
        "ek",
        "ekler",
        "tumu",
        "hareketsiz",
        "gecerli",
        "gecersiz",
        "iptal",
        "taslak",
        "kopya",
        "asil",
        "birlesik",
        "konsolide",
        "gecici",
        "kesin",
        "kapanmis",
        "acik",
        "kapali",
        "mevcut",
        "onceki",
        "sonraki",
        "yuksek",
        "dusuk",
        "orta",
        "hedef",
        "gerceklesen",
        "planlanan",
        "bekleyen",
        "tamamlanan",
        "baslik",
        "konu",
        "korunmalidir",
        "komsu",
        "gizli",
        # Months & Days
        "ocak",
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
        # Major cities & countries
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
        "sanliurfa",
        "malatya",
        "erzurum",
        "van",
        "sakarya",
        "tekirdag",
        "manisa",
        "balikesir",
        "kahramanmaras",
        "hatay",
        "mugla",
        "edirne",
        "canakkale",
        "kuzey",
        "guney",
        "dogu",
        "bati",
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
        "japonya",
        "yunanistan",
        "bulgaristan",
        "romanya",
        "ukrayna",
        "avusturya",
        "isvicre",
        "belcika",
        "polonya",
        "irlanda",
        "isvec",
        "norvec",
        "danimarka",
        "finlandiya",
        "avrupa",
        "asya",
        "amerika",
        "uskup",
        "skopje",
        "berlin",
        "londra",
        "paris",
        "amsterdam",
    }
)

# Label / title anchors for default person extraction
_PERSON_LABEL_RE = re.compile(
    r"(?<![A-Za-z0-9ÇĞİÖŞÜçğıöşü])("
    r"ad[ıi]\s+soyad[ıi]"
    r"|ad\s+soyad"
    r"|yetkili\s+ki[şs]i"
    r"|ilgili\s+ki[şs]i"
    r"|hesap\s+sahibi"
    r"|kontrol\s+eden"
    r"|genel\s+m[üu]d[üu]r"
    r"|mali\s+m[üu][şs]avir"
    r"|muhasebe\s+sorumlusu"
    r"|s\.\s*m\.\s*m\.\s*m\."
    r"|y\.\s*m\.\s*m\."
    r"|smmm"
    r"|ymm"
    r"|say[ıi]n"
    r"|sn\."
    r"|yetkili"
    r"|ilgili"
    r"|y[öo]netici"
    r"|m[üu]d[üu]r"
    r"|d[üu]zenleyen"
    r"|haz[ıi]rlayan"
    r"|onaylayan"
    r"|g[öo]nderen"
    r"|al[ıi]c[ıi]"
    r"|sat[ıi]c[ıi]"
    r"|tedarik[çc]i"
    r"|imza"
    r"|ad[ıi]"
    r"|soyad[ıi]"
    r"|prof\.\s*dr\."
    r"|do[çc]\.\s*dr\."
    r"|av\."
    r"|dr\."
    r"|m[üu]h\."
    r")(?:\s*[:\-–—]\s*|\s+)",
    re.IGNORECASE,
)

# Standalone XLSX cell labels that indicate the adjacent cell holds a person name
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

_TOKEN_RE = re.compile(r"\S+")
_NAME_WORD_TITLE_RE = re.compile(rf"^[{_TR_UPPER}][{_TR_LOWER}'’\-]*\.?$")
_NAME_WORD_UPPER_RE = re.compile(rf"^[{_TR_UPPER}][{_TR_UPPER}'’\-]*\.?$")
_NAME_WORD_ANY_RE = re.compile(rf"^[{_TR_UPPER}][{_TR_LETTER}'’\-]*\.?$")


def has_company_legal_suffix(text: str) -> bool:
    """Return True if ``text`` contains an explicit Turkish or international legal suffix."""
    cleaned = normalize_whitespace(text)
    if not cleaned:
        return False
    folded = tr_ascii_fold(cleaned)
    return bool(_LEGAL_SUFFIX_RE.search(folded) or _UPPER_DOTLESS_SUFFIX_RE.search(cleaned))


def is_non_entity_company(text: str) -> bool:
    """Return True if ``text`` is a software/tab/accounting heading rather than a company."""
    cleaned = normalize_whitespace(text)
    if not cleaned or len(cleaned) < 2:
        return True
    if re.fullmatch(r"[\d.,/\-–—\s%]+", cleaned):
        return True
    if has_company_legal_suffix(cleaned):
        return False
    # Reject underscore-joined tab/code names like "Luca_Mutabakat" or "kdv_kontrol"
    if len(cleaned.split()) == 1 and "_" in cleaned:
        return True
    folded = re.sub(r"[_\W]+", " ", tr_ascii_fold(cleaned))
    folded = re.sub(r"\s+", " ", folded).strip()
    if not folded:
        return True
    if folded in COMPANY_NON_ENTITY_STOPWORDS:
        return True
    return folded in PERSON_PHRASE_STOPWORDS


def _strip_word_edge_punct(token: str) -> str:
    return token.strip(" ,;:|()[]{}<>\"'«»“”`—–-")


def _is_person_stopword_phrase(text: str) -> bool:
    folded = re.sub(r"[^\w\s]+", " ", tr_ascii_fold(text))
    folded = re.sub(r"\s+", " ", folded).strip()
    if not folded:
        return True
    if folded in PERSON_PHRASE_STOPWORDS:
        return True
    words = folded.split()
    return any(w in PERSON_WORD_STOPWORDS or w in _COMPANY_ONLY_TOKENS for w in words)


def is_stopword_or_company_like_person(text: str) -> bool:
    """Return True if ``text`` looks like a heading, accounting label, or company name."""
    cleaned = normalize_whitespace(text)
    if not cleaned or len(cleaned) < 2:
        return True
    if any(ch.isdigit() for ch in cleaned):
        return True
    if "@" in cleaned:
        return True
    raw_tokens = [_strip_word_edge_punct(t) for t in cleaned.split()]
    tokens = [t for t in raw_tokens if t]
    if not tokens:
        return True
    for tok in tokens:
        low = tr_ascii_fold(tok)
        if low in _COMPANY_ONLY_TOKENS:
            return True
    return _is_person_stopword_phrase(" ".join(tokens))


def is_valid_person_candidate(text: str, *, allow_single: bool = False) -> bool:
    """Check whether ``text`` is a plausible 2–4 word Turkish/international person name."""
    cleaned = normalize_whitespace(text)
    if not cleaned or "\n" in text:
        return False
    if re.search(r"[:;|/\\@=<>\d]", cleaned):
        return False
    tokens = [_strip_word_edge_punct(t) for t in cleaned.split()]
    tokens = [t for t in tokens if t]
    min_words = 1 if allow_single else 2
    if not (min_words <= len(tokens) <= 4):
        return False
    # Reject single-letter words except middle initials like "M."
    for tok in tokens:
        bare = tok.rstrip(".")
        if len(bare) < 2 and not (len(bare) == 1 and tok.endswith(".") and tok[0].isupper()):
            return False
        if not _NAME_WORD_ANY_RE.match(tok):
            return False
    return not is_stopword_or_company_like_person(" ".join(tokens))


def _fold_preserving_length(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Fold Turkish chars to ASCII lowercase keeping span mapping back to ``text``."""
    out: list[str] = []
    spans: list[tuple[int, int]] = []
    i = 0
    n = len(text)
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
        folded = tr_ascii_fold(unicodedata.normalize("NFC", text[i:end]))
        if not folded:
            i = end
            continue
        for fc in folded:
            out.append(fc)
            spans.append((i, end))
        i = end
    return "".join(out), spans


def _is_boundary_before(folded_prefix: str) -> bool:
    return bool(re.search(r"[:;|\t\r]\s*$|\n\s*\n\s*$", folded_prefix))


def _token_looks_company_body(raw_tok: str, folded_tok: str) -> bool:
    stripped = raw_tok.strip(".,;:|()[]{}<>\"'«»“”")
    if not stripped:
        return False
    # Strip inline numbering prefix like "1.BETA" before evaluating the brand token
    stripped = _LEADING_NUMBER_PREFIX_RE.sub("", stripped)
    if not stripped:
        return False
    low = tr_ascii_fold(stripped)
    if low in _BOUNDARY_WORDS:
        return False
    if re.search(r"[:;|\t]", raw_tok):
        return False
    # Allow pure digits only if short? No, avoid pulling amounts/VKN/dates into company names
    if re.fullmatch(r"[\d.,/\-]+", stripped):
        return False
    # Allow '&', '-', '/' between company body words only when surrounded (handled by caller)
    if stripped in ("&", "-"):
        return True
    # Reject email/URL-like tokens
    if "@" in raw_tok or "http://" in low or "https://" in low or "www." in low:
        return False
    # Company words generally start with an uppercase letter, are abbreviations, or are 've'
    if low in ("ve", "of", "and", "the", "for", "und", "de", "la") or low in _COMPANY_ABBREVS:
        return True
    # Reject lowercase sentence words like 'olan', 'icin', 'tarafindan'
    return stripped[0].isupper() or (len(stripped) >= 2 and stripped.isupper())


def _ends_with_sentence_punct(raw_tok: str) -> bool:
    if not raw_tok.endswith((".", "!", "?")):
        return False
    low = tr_ascii_fold(raw_tok.strip(" ,;:|()[]{}"))
    return low not in _COMPANY_ABBREVS


def _is_plausible_company_body(body_text: str) -> bool:
    cleaned = body_text.strip(" ,;:|()[]{}<>\"'-–—")
    if not cleaned:
        return False
    words = [w.strip(".,;:|()[]{}\"'") for w in cleaned.split() if w.strip(".,;:|()[]{}\"'")]
    meaningful = [
        w
        for w in words
        if len(w) >= 2
        and not w.isdigit()
        and tr_ascii_fold(w) not in _LEADING_GLUE_WORDS
        and tr_ascii_fold(w) not in _BOUNDARY_WORDS
        and tr_ascii_fold(w) not in _COMPANY_ONLY_TOKENS
    ]
    if not meaningful:
        return False
    # Avoid capturing a standalone generic heading like "Ticaret A.Ş."? No, keep "Ticaret" if
    # paired with another word, but reject bare "Anonim", "Limited", "Sirketi", "Firma".
    alpha_count = sum(1 for ch in cleaned if ch.isalpha())
    return alpha_count >= 2


def extract_company_spans(text: str) -> list[tuple[int, int, str]]:
    """Detect Turkish & international company names (including 2-line wrapped titles)."""
    if not text:
        return []

    folded, spans = _fold_preserving_length(text)
    if not folded:
        return []

    raw_results: list[tuple[int, int, str]] = []
    suffix_spans: list[tuple[int, int]] = [m.span() for m in _LEGAL_SUFFIX_RE.finditer(folded)]

    # Include uppercase dotless suffixes (AŞ, AS, OSB) mapped back to folded coordinates
    for um in _UPPER_DOTLESS_SUFFIX_RE.finditer(text):
        u_start, u_end = um.span()
        f_positions = [idx for idx, (os_, oe) in enumerate(spans) if oe > u_start and os_ < u_end]
        if f_positions:
            fs, fe = f_positions[0], f_positions[-1] + 1
            if not any(fs < se and fe > ss for ss, se in suffix_spans):
                suffix_spans.append((fs, fe))

    if not suffix_spans:
        return []

    suffix_spans.sort(key=lambda pair: (pair[0], pair[1]))

    # Merge contiguous/adjacent suffixes like "HOLDING A.S." or "SAN. VE TIC. A.S."
    merged_suffixes: list[tuple[int, int]] = []
    for s, e in suffix_spans:
        if merged_suffixes:
            prev_s, prev_e = merged_suffixes[-1]
            between = folded[prev_e:s]
            if re.fullmatch(r"[\s,/\-.]*", between) and len(between) <= 6:
                merged_suffixes[-1] = (prev_s, e)
                continue
            # Also bridge "HOLDING\nA.S." or "SAN. VE TIC.\nLTD. STI."
            if between.count("\n") == 1 and re.fullmatch(r"\s*\n\s*", between):
                merged_suffixes[-1] = (prev_s, e)
                continue
        merged_suffixes.append((s, e))

    for suf_start, suf_end in merged_suffixes:
        # Look backward up to ~180 chars (max 12 tokens), expanding to word boundary
        window_start = max(0, suf_start - 180)
        while window_start > 0 and not folded[window_start - 1].isspace():
            window_start -= 1
        prefix_folded = folded[window_start:suf_start]
        prefix_orig_start = spans[window_start][0] if window_start < len(spans) else 0
        suf_orig_start = spans[suf_start][0]
        suf_orig_end = spans[suf_end - 1][1]

        # Track whether suffix starts near the beginning of a line (wrapped 2-line title)
        line_start_before_suf = suf_start - len(prefix_folded.split("\n")[-1])
        same_line_before_suf = folded[line_start_before_suf:suf_start]
        newline_bridged = False

        # Scan backward token by token over the prefix in original coordinates
        orig_prefix = text[prefix_orig_start:suf_orig_start]
        tokens = list(_TOKEN_RE.finditer(orig_prefix))
        collected: list[re.Match[str]] = []
        max_tokens = 12
        last_tok_end = len(orig_prefix)
        crossed_newline = False

        for tok_match in reversed(tokens):
            if len(collected) >= max_tokens:
                break
            gap = orig_prefix[tok_match.end() : last_tok_end]
            # Stop at hard separators in the gap
            if re.search(r"[:;|\t\r]|--", gap):
                break
            if gap.count("\n") >= 2 or "\n\n" in gap:
                break
            if "\n" in gap:
                if crossed_newline:
                    break
                # Bridge across a single newline only if the next piece starts with a suffix
                # or the previous line ends with a company continuation token (and is not a
                # heading or the end of a previous company's legal suffix).
                tok_low = tr_ascii_fold(tok_match.group(0).strip(".,;:|()[]{}"))
                same_line_stripped = same_line_before_suf.strip()
                prev_is_terminal_suffix = tok_low in _TERMINAL_LEGAL_TOKENS
                prev_is_heading = (
                    tok_low in PERSON_WORD_STOPWORDS and tok_low not in _COMPANY_CONTINUATION_TAIL
                )
                can_bridge = (
                    not prev_is_terminal_suffix
                    and not prev_is_heading
                    and (
                        (not same_line_stripped and tok_match.group(0)[:1].isupper())
                        or tok_low in _COMPANY_CONTINUATION_TAIL
                    )
                )
                if not can_bridge:
                    break
                crossed_newline = True
                newline_bridged = True

            raw_tok = tok_match.group(0)
            # Stop if token ends with separator or unmatched opening bracket
            if raw_tok.endswith((":", ";", "|", "—", "–")):
                break
            if raw_tok.startswith(("(", "[", "{")):
                inner = raw_tok.lstrip("([{")
                if not inner:
                    break
                raw_tok_check = inner
            else:
                raw_tok_check = raw_tok

            if _ends_with_sentence_punct(raw_tok_check) and collected:
                break
            if _ends_with_sentence_punct(raw_tok_check) and not collected:
                # Punctuation like "Örnek." right before suffix is unlikely unless abbrev
                break

            tok_folded = tr_ascii_fold(raw_tok_check.strip(".,;:|()[]{}\"'"))
            if tok_folded in _BOUNDARY_WORDS:
                break
            # Stop on "Adı:", "Satıcı:", etc. even if punctuation was attached inside
            if ":" in raw_tok_check or ";" in raw_tok_check or "|" in raw_tok_check:
                after_sep = re.split(r"[:;|]", raw_tok_check)[-1].strip()
                if after_sep and _token_looks_company_body(after_sep, tr_ascii_fold(after_sep)):
                    # Keep only the part after separator
                    sep_pos = max(raw_tok.rfind(":"), raw_tok.rfind(";"), raw_tok.rfind("|"))
                    sub_start = tok_match.start() + sep_pos + 1
                    while (
                        sub_start < tok_match.end()
                        and text[prefix_orig_start + sub_start].isspace()
                    ):
                        sub_start += 1
                    collected.append(
                        _TOKEN_RE.match(orig_prefix, sub_start)  # type: ignore[arg-type]
                    )
                break

            # Stop on glued date/invoice-number prefix ("10/11/2026-XYZ2026000010127-Kuzey")
            # keeping only the brand portion after the trailing '-'.
            doc_prefix = _DOC_PREFIX_RE.match(raw_tok_check)
            if doc_prefix is not None:
                after_doc = raw_tok_check[doc_prefix.end() :]
                if after_doc and _token_looks_company_body(after_doc, tr_ascii_fold(after_doc)):
                    sub_start = (
                        tok_match.start() + (len(raw_tok) - len(raw_tok_check)) + doc_prefix.end()
                    )
                    collected.append(
                        _TOKEN_RE.match(orig_prefix, sub_start)  # type: ignore[arg-type]
                    )
                break

            # Stop on "1.BETA" glued numbering prefix while keeping "BETA"
            num_prefix = _LEADING_NUMBER_PREFIX_RE.match(raw_tok_check)
            if num_prefix is not None:
                after_num = raw_tok_check[num_prefix.end() :]
                if after_num and _token_looks_company_body(after_num, tr_ascii_fold(after_num)):
                    sub_start = (
                        tok_match.start() + (len(raw_tok) - len(raw_tok_check)) + num_prefix.end()
                    )
                    collected.append(
                        _TOKEN_RE.match(orig_prefix, sub_start)  # type: ignore[arg-type]
                    )
                break

            if not _token_looks_company_body(raw_tok_check, tok_folded):
                break

            # Stop before unmatched leading bracket after capturing its inner word
            collected.append(tok_match)
            last_tok_end = tok_match.start()
            if raw_tok.startswith(("(", "[", "{")):
                break

        # Drop None entries defensively
        clean_collected = [m for m in collected if m is not None]
        # Reverse to reading order
        clean_collected.reverse()

        # Trim leading glue words, '&', '-', quotes (keep ALL-CAPS brand words like "BİR")
        while clean_collected:
            head_raw = clean_collected[0].group(0).strip(" ,;:|()[]{}<>\"'-–—")
            head_low = tr_ascii_fold(head_raw.rstrip("."))
            is_glue = head_low in _LEADING_GLUE_WORDS and not (
                head_raw.isupper() and head_low in ("bir", "bu", "su", "o", "da", "de")
            )
            if not head_raw or head_raw in ("&", "-") or is_glue:
                clean_collected.pop(0)
            else:
                break

        # Trim leading bare opening bracket inside first token
        if not clean_collected:
            continue

        # Ensure if newline was bridged that we didn't accidentally pull a heading line
        if newline_bridged and len(clean_collected) == 1:
            only_tok = tr_ascii_fold(clean_collected[0].group(0).strip(".,;:|()[]{}"))
            if only_tok in _BOUNDARY_WORDS or only_tok in PERSON_WORD_STOPWORDS:
                continue

        body_start_orig = prefix_orig_start + clean_collected[0].start()
        # Skip any leading opening paren/quote/space
        while body_start_orig < suf_orig_start and text[body_start_orig] in " ([{<\"'«“\t\n ":
            body_start_orig += 1

        span_text = text[body_start_orig:suf_orig_end]
        # Strip trailing unmatched punctuation, preserving legal suffix period
        body_only = text[body_start_orig:suf_orig_start]
        if not _is_plausible_company_body(body_only):
            continue
        if is_non_entity_company(span_text):
            continue

        # If a match spans a newline, make sure the first line isn't just a person/label stopword
        if "\n" in span_text:
            first_line = span_text.split("\n", 1)[0].strip()
            if _is_person_stopword_phrase(first_line) and not any(
                tr_ascii_fold(w.rstrip(".")) in _COMPANY_CONTINUATION_TAIL
                for w in first_line.split()
            ):
                # Re-try using only text after the newline
                nl_pos = span_text.find("\n")
                tail_start = body_start_orig + nl_pos + 1
                while tail_start < suf_orig_start and text[tail_start].isspace():
                    tail_start += 1
                tail_body = text[tail_start:suf_orig_start]
                if _is_plausible_company_body(tail_body):
                    body_start_orig = tail_start
                    span_text = text[body_start_orig:suf_orig_end]
                else:
                    continue

        raw_results.append((body_start_orig, suf_orig_end, span_text))

    # Resolve overlaps: prefer longest spans first
    raw_results.sort(key=lambda item: (-(item[1] - item[0]), item[0]))
    accepted: list[tuple[int, int, str]] = []
    for start, end, val in raw_results:
        if any(start < ae and end > as_ for as_, ae, _ in accepted):
            continue
        accepted.append((start, end, val))
    accepted.sort(key=lambda item: (item[0], item[1]))
    return accepted


def _collect_name_tokens_after(
    text: str,
    start_pos: int,
    *,
    max_words: int = 4,
    require_uniform_case: bool = False,
) -> tuple[int, int, str] | None:
    """Collect 2–4 consecutive person name words starting at ``start_pos`` on the same line."""
    # Stop at newline
    nl_pos = text.find("\n", start_pos)
    line_slice = text[start_pos:] if nl_pos == -1 else text[start_pos:nl_pos]

    # Stop at hard delimiters inside the line
    delim = re.search(r"[;|/\t<>@=]", line_slice)
    if delim:
        line_slice = line_slice[: delim.start()]

    # Stop at colon except trailing whitespace right at start
    colon = line_slice.find(":")
    if colon != -1:
        line_slice = line_slice[:colon]

    tokens = list(_TOKEN_RE.finditer(line_slice))
    if len(tokens) < 2:
        return None

    picked: list[re.Match[str]] = []
    for tok_match in tokens:
        if len(picked) >= max_words:
            break
        raw = tok_match.group(0)
        # Stop if token starts with separator/digit
        cleaned = raw.strip(" ,()[]{}\"'«»“”")
        if not cleaned or any(ch.isdigit() for ch in cleaned):
            break
        # Reject the entire candidate if a company legal token appears immediately
        if tr_ascii_fold(cleaned) in _COMPANY_ONLY_TOKENS:
            return None
        if require_uniform_case:
            if not (_NAME_WORD_TITLE_RE.match(cleaned) or _NAME_WORD_UPPER_RE.match(cleaned)):
                break
        else:
            if not _NAME_WORD_ANY_RE.match(cleaned):
                break
        # Reject stopwords immediately so "Sayın Genel Müdür" or "Alıcı KDV Matrahı" stop cleanly
        if tr_ascii_fold(cleaned.rstrip(".")) in PERSON_WORD_STOPWORDS:
            break
        picked.append(tok_match)
        # Stop after trailing comma or period (unless single-letter initial like "M.")
        if raw.endswith((",", ";", ")")) or (raw.endswith(".") and len(cleaned.rstrip(".")) > 1):
            break

    if len(picked) < 2:
        return None

    # Trim trailing whitespace/punctuation on the exact slice
    span_start = start_pos + picked[0].start()
    while span_start < start_pos + picked[0].end() and text[span_start] in " ,()[]{}\"'«»“”":
        span_start += 1
    span_end = start_pos + picked[-1].end()
    while span_end > span_start and text[span_end - 1] in " ,.;:()[]{}\"'«»“”":
        span_end -= 1

    candidate = text[span_start:span_end]
    if not is_valid_person_candidate(candidate):
        return None
    return (span_start, span_end, candidate)


def extract_labeled_person_spans(text: str) -> list[tuple[int, int, str]]:
    """Extract person names anchored by Turkish labels or professional titles."""
    if not text:
        return []

    found: list[tuple[int, int, str]] = []
    for match in _PERSON_LABEL_RE.finditer(text):
        res = _collect_name_tokens_after(text, match.end(), max_words=4)
        if res is not None:
            found.append(res)

    found.sort(key=lambda item: (-(item[1] - item[0]), item[0]))
    accepted: list[tuple[int, int, str]] = []
    for start, end, val in found:
        if any(start < ae and end > as_ for as_, ae, _ in accepted):
            continue
        accepted.append((start, end, val))
    accepted.sort(key=lambda item: (item[0], item[1]))
    return accepted


def extract_aggressive_person_spans(text: str) -> list[tuple[int, int, str]]:
    """Extract label-less 2–4 word Title Case or ALL CAPS Turkish person name candidates."""
    if not text:
        return []

    found: list[tuple[int, int, str]] = []
    line_offset = 0
    for line in text.splitlines(keepends=True):
        clean_line = line.rstrip("\r\n")
        tokens = list(_TOKEN_RE.finditer(clean_line))
        idx = 0
        while idx < len(tokens):
            run: list[tuple[re.Match[str], str, str]] = []
            mode: str | None = None
            j = idx
            while j < len(tokens) and len(run) < 4:
                tok_m = tokens[j]
                raw = tok_m.group(0)
                if re.search(r"[:;|/\\@=<>]", raw):
                    break
                cleaned = raw.strip(" ,()[]{}\"'«»“”")
                if not cleaned or any(ch.isdigit() for ch in cleaned):
                    break
                tok_bare = cleaned.rstrip(".")
                if len(tok_bare) < 2 and not (
                    len(tok_bare) == 1 and cleaned.endswith(".") and cleaned[0].isupper()
                ):
                    break
                folded = tr_ascii_fold(tok_bare)
                if (
                    folded in PERSON_WORD_STOPWORDS
                    or tr_ascii_fold(cleaned) in _COMPANY_ONLY_TOKENS
                ):
                    break
                if _NAME_WORD_TITLE_RE.match(cleaned) and not cleaned.isupper():
                    tok_mode = "title"
                elif _NAME_WORD_UPPER_RE.match(cleaned):
                    tok_mode = "upper"
                else:
                    break
                if mode is None:
                    mode = tok_mode
                elif mode != tok_mode:
                    break
                run.append((tok_m, raw, cleaned))
                if raw.endswith((",", ";", ")")) or (raw.endswith(".") and len(tok_bare) > 1):
                    j += 1
                    break
                j += 1

            if len(run) >= 2:
                s = line_offset + run[0][0].start()
                e = line_offset + run[-1][0].end()
                while s < e and text[s] in " ,()[]{}\"'«»“”":
                    s += 1
                while e > s and text[e - 1] in " ,.;:()[]{}\"'«»“”":
                    e -= 1
                candidate = text[s:e]
                if is_valid_person_candidate(candidate):
                    found.append((s, e, candidate))
                idx = j
            else:
                idx += 1
        line_offset += len(line)

    found.sort(key=lambda item: (-(item[1] - item[0]), item[0]))
    accepted: list[tuple[int, int, str]] = []
    for start, end, val in found:
        if any(start < ae and end > as_ for as_, ae, _ in accepted):
            continue
        accepted.append((start, end, val))
    accepted.sort(key=lambda item: (item[0], item[1]))
    return accepted
