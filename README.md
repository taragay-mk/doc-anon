# doc-anon

**[Türkçe](#türkçe) · [English](#english)**

---

## Türkçe

Metin bazlı PDF, XLSX ve XLSM dosyalarındaki şirket adı, kişi adı ve hassas verileri **sıfır ayarlı (zero-config) otomatik tespit** ve deterministik takma adlarla anonimleştiren Python CLI aracı.

- **Saf standart kütüphane + `pymupdf` + `openpyxl` + `rich`:** `pandas`, `tqdm` veya `xlsxwriter` kullanılmaz.
- **Sıfır ayarlı Türkçe/uluslararası varlık tespiti:** `rules.toml` olmadan da `A.Ş.`, `LTD. ŞTİ.`, `ANONİM ŞİRKETİ`, `LİMİTED ŞİRKETİ`, `KOOP.`, `HOLDİNG`, `GmbH`, `DOOEL`, `LLC`, `INC.`, `CORP.`, `A.G.` unvanlarını (iki satıra bölünmüşler dahil) ve etiketli/unvanlı kişi adlarını otomatik yakalar.
- **Doğrulamalı Türkçe algılayıcılar:** GİB kontrol basamaklı 10 haneli VKN, 11 haneli TCKN, ISO 13616 mod-97 doğrulamalı `TR` IBAN, 16 haneli MERSİS, standart Türk araç plakası (`PLAKA_XX`), e-posta ve telefon numaraları.
- **Alan profili ve ortak bölümleme:** Yerleşik `tr-muhasebe` profili (`--profile tr-muhasebe` / `generic`) ile `|`, `DD/MM/YYYY-belge_no-`, `PS`/`MF` fiş+tarih önekleri ve gövde içi ` / ` taraf ayracı offset korunarak parçalanır.
- **Deterministik takma adlar:** Unicode NFC, NBSP ve Türkçe `İ/i`, `I/ı` + noktalama duyarlı normalizasyonla aynı değer dosya içinde ve `--map-file mapping.json` ile dosyalar arasında hep aynı takma ada (`FIRMA_01`, `KISI_01`, `VKN_01`, `TCKN_01`, `IBAN_01`, `MERSIS_01`, `PLAKA_01`, `EPOSTA_01`, `TEL_01`) dönüşür.
- **Kalıcı PDF temizliği:** Kelime/satır koordinatlı eşleme, iki adımlı redaction (`add_redact_annot` → `apply_redactions`) + ayrı metin yerleştirme (çok satırlı unvanlarda takma ad ilk satıra yazılır), `set_small_glyph_heights(True)`, `/Info` ve XMP metadata temizliği ve `garbage=4, deflate=True` kaydı.
- **Kapsamlı XLSX/XLSM koruması:** Hücre metinleri, yorumlar, sekme adları (31 karakter sınırı + formül referans güncellemesi), üstbilgi/altbilgi, gizli sekmeler, `.xlsm` için `keep_vba=True`, `wb.properties` temizliği ve opsiyonel `--scale-amounts` (`Decimal` tabanlı, tarih/yüzde/yıl/hesap kodu korumalı).
- **Önizleme ve hedefli yerel AI NER:** `--dry-run` ile hiçbir dosya yazmadan `Kaynak` sütunlu önizleme; varsayılan kapalı `--ollama-model` ile yalnızca `Segmenter` ve kural motorundan artakalan **belirsiz kısa gövdeleri** (`MF 66 23/11 ...` gibi) `classify_ambiguous_bodies` üzerinden sınıflandırır.

### Kurulum

#### CachyOS / Arch Linux (Fish shell)

```fish
sudo pacman -S git uv
uv tool install git+https://github.com/taragay-mk/doc-anon.git
doc-anon --help
```

*(Komut bulunamazsa `uv tool update-shell` çalıştırıp terminali yeniden açın.)*

#### Windows 11 (PowerShell)

```powershell
winget install --id Git.Git -e --source winget
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
uv tool install git+https://github.com/taragay-mk/doc-anon.git
doc-anon --help
```

*(Kurulum sonrası PowerShell penceresini kapatıp yeniden açın.)*

### Kullanım

`rules.toml` **zorunlu değildir**; verilmezse, yoksa veya boşsa otomatik tespit + desen tabanlı yakalayıcılar doğrudan çalışır. Ek manuel kurallar veya `whitelist` tanımlamak için `rules.example.toml` dosyasını kopyalayın (`rules.toml` ve `mapping.json` `.gitignore` altındadır):

```fish
cp rules.example.toml rules.toml
```

#### CachyOS / Arch Linux (Fish)

```fish
# Tek PDF dosyasını sıfır ayarla önizle (hiçbir dosya veya mapping.json yazılmaz)
doc-anon ./kopya/rapor.pdf --dry-run

# Birden fazla XLSX dosyasını glob ile işle (çıktı: *_anon.xlsx)
doc-anon *.xlsx --output-dir ./kopya_anon --map-file mapping.json

# Karışık dosya listesi (PDF + XLSX/XLSM)
doc-anon a.pdf b.xlsx --output-dir ./kopya_anon --map-file mapping.json

# Tüm klasörü tutarları 1.35 ile ölçekleyerek işle
doc-anon ./kopya/ --output-dir ./kopya_anon --scale-amounts 1.35 --map-file mapping.json

# Sıkı kişi adı tespiti + opsiyonel yerel Ollama NER
doc-anon ./kopya/*.pdf --aggressive-names --ollama-model gemma4:e4b --dry-run
doc-anon ./kopya/*.xlsx --ollama-model gemma4:e4b --ollama-url http://127.0.0.1:11434 --ollama-timeout 180
```

#### Windows 11 (PowerShell)

PowerShell `*.xlsx` desenini kendisi genişletmediği için deseni tırnak içinde verin; `doc-anon` deseni Python içinde otomatik genişletir:

```powershell
doc-anon "*.xlsx" --output-dir C:\Kopya_anon --map-file mapping.json
doc-anon "C:\Kopya\*.pdf" --dry-run
doc-anon C:\Kopya\a.pdf C:\Kopya\b.xlsx --output-dir C:\Kopya_anon
doc-anon C:\Kopya --output-dir C:\Kopya_anon --scale-amounts 1.35 --map-file mapping.json
doc-anon "C:\Kopya\*.xlsx" --aggressive-names --ollama-model gemma4:e4b --ollama-timeout 180
```

### CLI Seçenekleri

| Seçenek | Açıklama |
| --- | --- |
| `inputs` | Bir veya daha fazla `.pdf` / `.xlsx` / `.xlsm` dosyası, glob deseni veya klasör |
| `-o`, `--output` | Yalnızca tek dosya girişinde çıktı dosya yolu |
| `--output-dir` | Çıktı klasörü (tekli, çoklu ve klasör girişlerinde kullanılır) |
| `--profile` | Yerleşik alan profili: `tr-muhasebe` (varsayılan) veya `generic` |
| `--rules` | Opsiyonel TOML kural dosyası (verilmezse/yoksa/boşsa otomatik tespit kullanılır) |
| `--map-file` | Dosyalar arası tutarlı takma ad için UTF-8 JSON eşleme dosyası |
| `--scale-amounts` | XLSX/XLSM parasal sayısal hücreleri verilen katsayıyla çarpar (`Decimal`) |
| `--aggressive-names` | Etiket olmadan 2–4 kelimelik Title Case / ALL CAPS Türkçe isim adaylarını da yakala |
| `--dry-run` | Hiçbir dosya (verilse bile `mapping.json`) yazmadan tespit edilen varlıkları `Kaynak` sütunuyla önizle |
| `--ollama-model` | Opsiyonel yerel Ollama modeli; yalnızca belirsiz kısa gövdeleri sınıflandırır (varsayılan: kapalı; ör. `gemma4:e4b`, `qwen3:8b`) |
| `--ollama-url` | Ollama sunucu adresi (varsayılan: `http://127.0.0.1:11434`) |
| `--ollama-timeout` | Ollama istek zaman aşımı saniyesi (varsayılan: `180`) |
| `--version` | Sürüm bilgisini göster |

### Önemli Uyarılar

- **Eski `.xls` biçimi:** Eski ikili `.xls` dosyaları işlenmez; klasör veya glob taramasında sessizce atlanmak yerine `Atlandı` durumuyla *"önce .xlsx biçimine dönüştürün"* uyarısı verilir.
- **Kopya dosya ve yerel kurallar:** Gerçek belgelerle çalışırken her zaman **kopya dosyalar** üzerinde çalışın ve `rules.toml` ile `mapping.json` dosyalarını kesinlikle sürüm kontrolüne eklemeyin. Çıktıları paylaşmadan önce `--dry-run` ve manuel kontrol yapın.
- **Taranmış (görsel bazlı) PDF'ler ve gömülü görseller:** `doc-anon` yalnızca **metin katmanlı** PDF'leri redakte eder. Düşük metinli/taranmış PDF'lerde `OCR gerekli` uyarısı üretilir. Gömülü logo/görsel üzerindeki yazılar ve diğer PDF annotation/form katmanları metin redaction kapsamı dışındadır.
- **`openpyxl` OOXML notu:** `openpyxl`, standart hücre ve yapı bilgilerini (`.xlsm` için `keep_vba=True` ile makrolar dahil) korur; ancak desteklemediği bazı gelişmiş OOXML eklentilerini (bazı şekiller, Sparkline veya gelişmiş Data Validation uzantıları) kaydetme sırasında düşürebilir.
- **Ollama gizlilik notu:** `--ollama-model` varsayılan kapalıdır. Yerel `127.0.0.1` dışındaki bir `--ollama-url` kullanırsanız araç açık uyarı verir.
- **PDF Türkçe font:** Varsayılan takma adlar (`FIRMA_01`, `KISI_01`, `VKN_01` vb.) ASCII uyumludur. `rules.toml` içinde Türkçe karakterli özel takma ad kullanıyorsanız Unicode destekli bir TTF font (`font_file`) tanımlamanız önerilir.

### Geliştirme ve Hook Etkinleştirme

```bash
git clone https://github.com/taragay-mk/doc-anon.git
cd doc-anon
git config core.hooksPath .githooks
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

`.github/workflows/ci.yml` ve `.githooks/pre-push` birebir aynı kontrol sırasını çalıştırır (`uv sync --locked` → `ruff check .` → `ruff format --check .` → `pytest`).

### Lisans

Bu projenin kaynak kodu [MIT Lisansı](LICENSE) ile lisanslanmıştır.

> **Üçüncü taraf lisans notu:** Çalışma zamanı bağımlılığı olan `pymupdf` paketi **GNU AGPL v3** (veya Artifex ticari lisansı) altında dağıtılmaktadır.

---

## English

A Python CLI tool that deterministically anonymizes company names, person names, and sensitive data in text-based PDF, XLSX, and XLSM documents with **zero-config automatic detection**.

- **Pure stdlib + `pymupdf` + `openpyxl` + `rich`:** No `pandas`, `tqdm`, or `xlsxwriter` dependencies.
- **Zero-config Turkish/international entity detection:** Works out of the box without `rules.toml`, detecting legal suffixes (`A.Ş.`, `LTD. ŞTİ.`, `ANONİM ŞİRKETİ`, `LİMİTED ŞİRKETİ`, `KOOP.`, `HOLDİNG`, `GmbH`, `DOOEL`, `LLC`, `INC.`, `CORP.`, `A.G.`, including 2-line wrapped titles) and labeled/title-anchored person names.
- **Validated Turkish detectors:** GIB check-digit 10-digit VKN, 11-digit TCKN, ISO 13616 mod-97 validated `TR` IBAN, 16-digit MERSIS, standard Turkish license plates (`PLAKA_XX`), email, and phone numbers.
- **Domain profile & shared segmenter:** Built-in `tr-muhasebe` profile (`--profile tr-muhasebe` / `generic`) with offset-preserving segmentation for `|`, `DD/MM/YYYY-doc_no-`, `PS`/`MF` voucher+date prefixes, and in-body ` / ` party separators.
- **Deterministic aliases:** Unicode NFC, NBSP, Turkish `İ/i` – `I/ı`, and legal suffix punctuation normalization ensure identical values map to the same alias (`FIRMA_01`, `KISI_01`, `VKN_01`, `TCKN_01`, `IBAN_01`, `MERSIS_01`, `PLAKA_01`, `EPOSTA_01`, `TEL_01`) within and across files via `--map-file mapping.json`.
- **Permanent PDF redaction:** Word/line-coordinate matching, two-step redaction (`add_redact_annot` → `apply_redactions`) followed by separate text insertion (wrapped titles write the alias into the first line box), `set_small_glyph_heights(True)`, `/Info` and XMP metadata cleanup, and `garbage=4, deflate=True` saving.
- **Comprehensive XLSX/XLSM protection:** Anonymizes cell text, comments, sheet titles (31-character limit + formula reference rewriting), headers/footers, hidden sheets, `keep_vba=True` for `.xlsm`, `wb.properties` metadata, and optional `--scale-amounts` (`Decimal`-based, preserving dates, percentages, years 1990–2050, and account codes).
- **Preview & targeted local AI NER:** `--dry-run` previews detections with a `Kaynak` (source) column without writing any file or `mapping.json`; opt-in `--ollama-model` classifies only **ambiguous short bodies** remaining after segmentation and rule-based detection via `classify_ambiguous_bodies`.

### Installation

#### CachyOS / Arch Linux (Fish shell)

```fish
sudo pacman -S git uv
uv tool install git+https://github.com/taragay-mk/doc-anon.git
doc-anon --help
```

*(If the command is not found, run `uv tool update-shell` and restart your terminal.)*

#### Windows 11 (PowerShell)

```powershell
winget install --id Git.Git -e --source winget
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
uv tool install git+https://github.com/taragay-mk/doc-anon.git
doc-anon --help
```

*(Close and reopen PowerShell after installation.)*

### Usage

`rules.toml` is **optional**; when omitted, missing, or empty, automatic entity + regex detectors run immediately. To add manual overrides or a `whitelist`, copy `rules.example.toml` (`rules.toml` and `mapping.json` are gitignored):

```fish
cp rules.example.toml rules.toml
```

#### CachyOS / Arch Linux (Fish)

```fish
# Preview a single PDF without writing any files or mapping.json
doc-anon ./kopya/rapor.pdf --dry-run

# Process multiple XLSX files via glob
doc-anon *.xlsx --output-dir ./kopya_anon --map-file mapping.json

# Mixed file list (PDF + XLSX/XLSM)
doc-anon a.pdf b.xlsx --output-dir ./kopya_anon --map-file mapping.json

# Process an entire folder and scale monetary amounts by 1.35
doc-anon ./kopya/ --output-dir ./kopya_anon --scale-amounts 1.35 --map-file mapping.json

# Aggressive name detection + optional local Ollama NER
doc-anon ./kopya/*.pdf --aggressive-names --ollama-model gemma4:e4b --dry-run
doc-anon ./kopya/*.xlsx --ollama-model gemma4:e4b --ollama-url http://127.0.0.1:11434 --ollama-timeout 180
```

#### Windows 11 (PowerShell)

PowerShell does not expand `*.xlsx` automatically, so quote glob patterns; `doc-anon` expands them internally via Python `glob`:

```powershell
doc-anon "*.xlsx" --output-dir C:\Kopya_anon --map-file mapping.json
doc-anon "C:\Kopya\*.pdf" --dry-run
doc-anon C:\Kopya\a.pdf C:\Kopya\b.xlsx --output-dir C:\Kopya_anon
doc-anon C:\Kopya --output-dir C:\Kopya_anon --scale-amounts 1.35 --map-file mapping.json
doc-anon "C:\Kopya\*.xlsx" --aggressive-names --ollama-model gemma4:e4b --ollama-timeout 180
```

### CLI Options

| Option | Description |
| --- | --- |
| `inputs` | One or more `.pdf` / `.xlsx` / `.xlsm` files, glob patterns, or folders |
| `-o`, `--output` | Output file path (single-file input only) |
| `--output-dir` | Output directory (for single, multi-file, or folder inputs) |
| `--profile` | Built-in domain profile: `tr-muhasebe` (default) or `generic` |
| `--rules` | Optional TOML rules file (defaults to zero-config auto-detection if missing/empty) |
| `--map-file` | UTF-8 JSON mapping file for consistent cross-file aliases |
| `--scale-amounts` | Multiply XLSX/XLSM numeric monetary cells by the given positive factor (`Decimal`) |
| `--aggressive-names` | Also capture label-less 2–4 word Title Case / ALL CAPS Turkish name candidates |
| `--dry-run` | Preview detected entities with their `Kaynak` (source) without writing output files or `mapping.json` |
| `--ollama-model` | Optional local Ollama model classifying only ambiguous short bodies (default: off; e.g. `gemma4:e4b`, `qwen3:8b`) |
| `--ollama-url` | Ollama server base URL (default: `http://127.0.0.1:11434`) |
| `--ollama-timeout` | Ollama request timeout in seconds (default: `180`) |
| `--version` | Show version information |

### Important Notes

- **Legacy `.xls` format:** Legacy binary `.xls` files are not modified; instead of silently skipping them, `doc-anon` reports them as `Atlandı` with a warning to convert to `.xlsx` first.
- **Work on copies & keep rules local:** Always run on **copies** of real documents and never commit `rules.toml` or `mapping.json`. Review outputs with `--dry-run` and manual inspection before sharing.
- **Scanned PDFs & embedded images:** `doc-anon` only redacts **text-based** PDFs and emits an OCR warning when extracted text is too low. Text inside embedded images/logos and non-text PDF annotations/form fields are outside text redaction scope.
- **`openpyxl` OOXML note:** `openpyxl` preserves standard cell data and structure (including VBA blobs via `keep_vba=True` for `.xlsm`), but may drop unsupported advanced OOXML extensions (certain shapes, Sparklines, or extended Data Validation rules) on save.
- **Ollama privacy note:** `--ollama-model` is off by default. A warning is emitted if `--ollama-url` points to a non-loopback host.
- **Turkish characters in PDF aliases:** Default aliases (`FIRMA_01`, `KISI_01`, `VKN_01`, etc.) are ASCII-safe. If you configure custom Turkish aliases in `rules.toml`, specify a Unicode-capable TTF font (`font_file`).

### Development & Hook Setup

```bash
git clone https://github.com/taragay-mk/doc-anon.git
cd doc-anon
git config core.hooksPath .githooks
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

`.github/workflows/ci.yml` and `.githooks/pre-push` run the exact same check sequence (`uv sync --locked` → `ruff check .` → `ruff format --check .` → `pytest`).

### License

The source code of this project is licensed under the [MIT License](LICENSE).

> **Third-party license note:** The runtime dependency `pymupdf` is distributed under **GNU AGPL v3** (or a commercial license from Artifex).
