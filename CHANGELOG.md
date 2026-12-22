# Changelog

Bu proje [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) ve [Semantic Versioning](https://semver.org/) ilkelerini izler.

## [0.2.2] - 2026-12-22

### Changed
- **Profil izolasyonu (`tr_muhasebe.toml`):** `entities.py` içinde kalan 9 Türkçe sabit (`_BOUNDARY_WORDS`, `_LEADING_GLUE_WORDS`, `_COMPANY_ABBREVS`, `_COMPANY_CONTINUATION_TAIL`, `_TERMINAL_LEGAL_TOKENS`, `_COMPANY_ONLY_TOKENS`, `_PERSON_LABEL_RE`, `_PS_UTTS_PREFIX_RE`, `XLSX_PERSON_ADJACENT_LABELS`) `profiles/tr_muhasebe.toml` dosyasına taşındı; `generic` profil izolasyonu tamamlandı.
- **Tek kaynak ve çağırıcı bağlama:** `company_only_tokens` yalnızca ek tokenları tutacak şekilde düzenlenip `load_profile()` içinde `terminal_tokens | company_only_tokens` olarak birleştirildi; `XLSX_PERSON_ADJACENT_LABELS` bağımlılığı `_is_person_label_cell(val, ctx.profile)` üzerinden profile bağlandı; `[vouchers].ps_utts_prefix_regex` eklendi ve `strip_doc_prefix(text, profile)` boş regex durumunda eşleşmeyi atlar.
- **Lint (`C901`):** `pyproject.toml` içinde Ruff `C901` (McCabe karmaşıklık) kuralı `max-complexity = 12` ile kalıcı olarak etkinleştirildi.

## [0.2.1] - 2026-12-22

### Changed
- **Ortak orkestrasyon (`pipeline.py`):** `pdf_anon.py` ve `xlsx_anon.py` içindeki Pass 1 / Pass 2 akışı, Ollama sınıflandırması ve `EntityPreview` kaydı format bağımsız `PipelineContext` katmanında birleştirildi (#1).
- **Profil izolasyonu (`tr_muhasebe.toml`):** Coğrafya/ay/gün stopword listesi ile hukuki ek regex desenleri `entities.py` dosyasından `profiles/tr_muhasebe.toml` dosyasına taşındı; `generic` profil sızıntısı kapatıldı (#2).
- **Karmaşıklık azaltımı (`C901`):** Yüksek karmaşıklıklı 21 fonksiyon davranış değişikliği olmadan küçük özel yardımcılara bölündü (#3).

## [0.2.0] - Unreleased (`refactor/pipeline`)

### Eklendi
- **Ortak veri modelleri (`src/doc_anon/models.py`):** Offset korumalı `TextSegment`, `SegmentedRecord` (`party_segments`) ve `Candidate` (`text`, `kind`, `source`, `confidence`) yapıları.
- **Yerleşik alan profili (`src/doc_anon/profiles/tr_muhasebe.toml` + `--profile`):** Genel Türkçe muhasebe stopword'leri, fiş önekleri (`PS`/`MF`/`SF`/`AF`/`YF`), kova etiketleri (`UTTS`, `PS/UTTS`, `UTTS (PS)`), pasif kova belirteçleri (`XML DIŞI`, `MF/ÖKC`, `KKEG`, `BİNEK`), sektör ipuçları ve plaka yanlış pozitif kodları. `generic` profili desteklenir.
- **Offset korumalı `Segmenter` (`src/doc_anon/segmenter.py`):** `|` ayırıcısı, tarih+belge no (`has_einvoice_prefix`), `PS`/`MF` fiş+tarih önekleri ve güvenli gövde içi ` / ` çift taraf ayracını karakter offset'lerini koruyarak parçalar.
- **Deterministik Türk araç plakası dedektörü (`PLAKA_XX`):** `01..81` il kodu, `[A-PRSTUVYZ]` harf/rakam uzunluk doğrulaması, birim kodu yanlış pozitif süzgeci (`TL`, `KG`, `NO` vb.) ve boşluksuz büyük harf normalizasyonu.
- **`--dry-run` `Kaynak` sütunu:** Her tespitin hangi katmandan (`rules`, `checksum`, `regex`, `legal_suffix`, `table_anchor`, `bucket_rule`, `einvoice_prefix`, `mapper_known`, `profile_rule`, `ollama`) geldiği gösterilir.
- **Sentetik uçtan uca golden testi (`tests/test_pipeline_e2e.py`):** Ortak `mapping.json` ile ardışık PDF → XLSX anonimleştirme akışı.

### Değiştirildi
- **`entities.py` sadeleştirmesi (`1536` → `987` satır):** Sabit kodlanmış büyük muhasebe stopword listeleri `tr-muhasebe` profiline taşındı; nokta-zincirli kısaltmalar ve kesik hukuki ekler (`LİMİTED Şİ`, `LİMİT`) korundu.
- **`table_context.py` yeniden kurulumu:** Yapışkan `in_utts_section` durum kilidi tamamen kaldırıldı; tüm çıkarım `segment_text()` üzerine taşındı.
- **Hedefli Ollama NER (`ollama_ner.py`):** Tüm belgeyi chunk'lar halinde göndermek yerine yalnızca `Segmenter` ve kural motorundan artakalan belirsiz kısa gövdeler (`MF 66 23/11 ...` gibi) `classify_ambiguous_bodies()` ile tek toplu JSON çağrısında sınıflandırılır (`source="ollama"`).
- **`mapper.py` ve `detectors.py`:** Simetrik parantez temizliği, `iter_known_terms()` ile çapraz dosya/sekme `KISI_XX`/`FIRMA_XX` yayılımı, `_TRUNCATED_SUFFIX_MAP` tekil önek uzlaştırması ve Unicode-uyumlu güvenli sınır eşleşmesi.
- **`pdf_anon.py` ve `xlsx_anon.py`:** Dar tek satırlık PDF kutularında `4.0pt` kademeli küçültme + sessiz `insert_text` baseline yedeği; XLSX'te sekme bazlı kompakt formül uyarısı gruplaması ve `SUMIF`/`COUNTIF` yanlış pozitif önleme.
