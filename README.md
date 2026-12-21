# doc-anon

**[Türkçe](#türkçe) · [English](#english)**

---

## Türkçe

Metin bazlı PDF ve XLSX dosyalarındaki şirket adı ve hassas verileri deterministik (tutarlı) şekilde anonimleştiren Python CLI aracı.

- **Saf standart kütüphane + `pymupdf` + `openpyxl` + `rich`:** `pandas`, `tqdm` veya `xlsxwriter` kullanılmaz.
- **Doğrulamalı Türkçe algılayıcılar:** GİB kontrol basamaklı 10 haneli VKN, 11 haneli TCKN, ISO 13616 mod-97 doğrulamalı `TR` IBAN, 16 haneli MERSİS, e-posta ve telefon numaraları.
- **Deterministik takma adlar:** Türkçe `İ/i`, `I/ı` duyarlı normalizasyonla aynı değer dosya içinde ve `--map-file mapping.json` ile dosyalar arasında hep aynı takma ada (`FIRMA_01`, `VKN_01`, `TCKN_01`, `IBAN_01`, `MERSIS_01`, `EPOSTA_01`, `TEL_01`) dönüşür.
- **Kalıcı PDF temizliği:** İki adımlı redaction (`add_redact_annot` → `apply_redactions`) + ayrı metin yerleştirme, `set_small_glyph_heights(True)`, `/Info` ve XMP metadata temizliği ve `garbage=4, deflate=True` kaydı.
- **Kapsamlı XLSX koruması:** Hücre metinleri, yorumlar, sekme adları (31 karakter sınırı), üstbilgi/altbilgi, gizli sekmeler, `wb.properties` temizliği ve opsiyonel `--scale-amounts` (`Decimal` tabanlı, tarih/yüzde/yıl/hesap kodu korumalı).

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

Örnek kural dosyasını kopyalayıp kendi eşleşmelerinizi yerel olarak düzenleyin (`rules.toml` ve `mapping.json` `.gitignore` altındadır):

```fish
cp rules.example.toml rules.toml
```

#### CachyOS / Arch Linux (Fish)

```fish
# Tek PDF dosyasını anonimleştir (varsayılan çıktı: rapor_anon.pdf)
doc-anon ./kopya/rapor.pdf --rules rules.toml --map-file mapping.json

# Tek XLSX dosyasını tutarları 1.35 ile ölçekleyerek anonimleştir
doc-anon ./kopya/mizan.xlsx --rules rules.toml --map-file mapping.json --scale-amounts 1.35

# Tüm klasörü belirli bir çıktı klasörüne işle
doc-anon ./kopya/ --output-dir ./kopya_anon --rules rules.toml --map-file mapping.json
```

#### Windows 11 (PowerShell)

```powershell
doc-anon C:\Kopya\rapor.pdf --rules rules.toml --map-file mapping.json
doc-anon C:\Kopya\mizan.xlsx -o C:\Kopya\mizan_anon.xlsx --scale-amounts 1.35
doc-anon C:\Kopya --output-dir C:\Kopya_anon --rules rules.toml --map-file mapping.json
```

### CLI Seçenekleri

| Seçenek | Açıklama |
| --- | --- |
| `input` | Anonimleştirilecek `.pdf` / `.xlsx` dosyası veya klasör |
| `-o`, `--output` | Tek dosya girişi için çıktı dosya yolu |
| `--output-dir` | Çıktı klasörü (varsayılan: kaynak klasör, `<ad>_anon.<uzantı>`) |
| `--rules` | TOML kural dosyası (bkz. `rules.example.toml`) |
| `--map-file` | Dosyalar arası tutarlı takma ad için UTF-8 JSON eşleme dosyası |
| `--scale-amounts` | XLSX parasal sayısal hücreleri verilen katsayıyla çarpar (`Decimal`) |
| `--version` | Sürüm bilgisini göster |

### Önemli Uyarılar

- **Kopya dosya ve yerel kurallar:** Gerçek belgelerle çalışırken her zaman **kopya dosyalar** üzerinde çalışın ve `rules.toml` ile `mapping.json` dosyalarını kesinlikle sürüm kontrolüne eklemeyin. Çıktıları paylaşmadan önce manuel kontrol edin.
- **Taranmış (görsel bazlı) PDF'ler:** `doc-anon` yalnızca **metin bazlı** PDF'leri destekler. Taranmış/resim içerikli PDF'ler için önce OCR uygulanması gerekir.
- **`openpyxl` OOXML notu:** `openpyxl`, standart hücre ve yapı bilgilerini korur; ancak desteklemediği bazı gelişmiş OOXML eklentilerini (bazı şekiller, Sparkline veya gelişmiş Data Validation uzantıları) kaydetme sırasında düşürebilir.
- **PDF Türkçe font:** Varsayılan takma adlar (`FIRMA_01`, `VKN_01` vb.) ASCII uyumludur. `rules.toml` içinde Türkçe karakterli özel takma ad kullanıyorsanız Unicode destekli bir TTF font (`font_file`) tanımlamanız önerilir.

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

A Python CLI tool that deterministically anonymizes company names and sensitive data in text-based PDF and XLSX documents.

- **Pure stdlib + `pymupdf` + `openpyxl` + `rich`:** No `pandas`, `tqdm`, or `xlsxwriter` dependencies.
- **Validated Turkish detectors:** GIB check-digit 10-digit VKN, 11-digit TCKN, ISO 13616 mod-97 validated `TR` IBAN, 16-digit MERSIS, email, and phone numbers.
- **Deterministic aliases:** With Turkish `İ/i`, `I/ı` case-insensitive normalization, the same value always maps to the same alias (`FIRMA_01`, `VKN_01`, `TCKN_01`, `IBAN_01`, `MERSIS_01`, `EPOSTA_01`, `TEL_01`) within a file and across files via `--map-file mapping.json`.
- **Permanent PDF redaction:** Two-step redaction (`add_redact_annot` → `apply_redactions`) followed by separate text insertion, `set_small_glyph_heights(True)`, `/Info` and XMP metadata cleanup, and `garbage=4, deflate=True` saving.
- **Comprehensive XLSX protection:** Anonymizes cell text, comments, sheet titles (respecting Excel's 31-character limit), headers/footers, hidden sheets, `wb.properties` metadata, and supports optional `--scale-amounts` (`Decimal`-based, preserving dates, percentages, years 1990–2050, and account codes).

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

Copy the example rules file and edit your mappings locally (`rules.toml` and `mapping.json` are gitignored):

```fish
cp rules.example.toml rules.toml
```

#### CachyOS / Arch Linux (Fish)

```fish
# Anonymize a single PDF (default output: rapor_anon.pdf)
doc-anon ./kopya/rapor.pdf --rules rules.toml --map-file mapping.json

# Anonymize an XLSX file and scale monetary amounts by 1.35
doc-anon ./kopya/mizan.xlsx --rules rules.toml --map-file mapping.json --scale-amounts 1.35

# Process an entire folder into an output directory
doc-anon ./kopya/ --output-dir ./kopya_anon --rules rules.toml --map-file mapping.json
```

#### Windows 11 (PowerShell)

```powershell
doc-anon C:\Kopya\rapor.pdf --rules rules.toml --map-file mapping.json
doc-anon C:\Kopya\mizan.xlsx -o C:\Kopya\mizan_anon.xlsx --scale-amounts 1.35
doc-anon C:\Kopya --output-dir C:\Kopya_anon --rules rules.toml --map-file mapping.json
```

### CLI Options

| Option | Description |
| --- | --- |
| `input` | Input `.pdf` / `.xlsx` file or folder to anonymize |
| `-o`, `--output` | Output file path for single-file input |
| `--output-dir` | Output directory (default: source folder, `<name>_anon.<ext>`) |
| `--rules` | TOML rules file (see `rules.example.toml`) |
| `--map-file` | UTF-8 JSON mapping file for consistent cross-file aliases |
| `--scale-amounts` | Multiply XLSX numeric monetary cells by the given positive factor (`Decimal`) |
| `--version` | Show version information |

### Important Notes

- **Work on copies & keep rules local:** Always run on **copies** of real documents and never commit `rules.toml` or `mapping.json`. Review anonymized outputs manually before sharing.
- **Scanned (image-based) PDFs:** `doc-anon` only supports **text-based** PDFs. Scanned/image PDFs require OCR first.
- **`openpyxl` OOXML note:** `openpyxl` preserves standard cell data and structure, but may drop unsupported advanced OOXML extensions (such as certain shapes, Sparklines, or extended Data Validation rules) on save.
- **Turkish characters in PDF aliases:** Default aliases (`FIRMA_01`, `VKN_01`, etc.) are ASCII-safe. If you configure custom Turkish aliases in `rules.toml`, specify a Unicode-capable TTF font (`font_file`).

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
