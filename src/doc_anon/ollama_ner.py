"""Optional local Ollama NER client using only Python stdlib."""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence

from .entities import is_non_entity_company, is_stopword_or_company_like_person
from .mapper import normalize_key, normalize_whitespace, tr_casefold

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_TIMEOUT = 180.0
_DEFAULT_CHUNK_SIZE = 3500
_SYSTEM_PROMPT = (
    "Sen Türkçe ve uluslararası belgelerde yalnızca kişi ve şirket/kurum adlarını bulan "
    "bir varlık çıkarma (NER) motorusun. "
    "Sadece verilen metinde birebir geçen özel şirket unvanlarını ve gerçek kişi adlarını çıkar. "
    "Muhasebe başlıklarını, yazılım/sekme adlarını (ör. LUCA, mizan, muavin), tarihleri, "
    "şehir/ülke adlarını, vergi terimlerini veya sayısal kodları ekleme. "
    'Yanıtını yalnızca geçerli JSON olarak ver: {"companies": [...], "persons": [...]}.'
)


class OllamaError(RuntimeError):
    """Raised when Ollama is unreachable, times out, or returns invalid output."""

    def __init__(self, message: str, *, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal


def is_loopback_url(url: str) -> bool:
    """Return True if ``url`` points to a loopback address (localhost / 127.x / ::1)."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def chunk_text(text: str, max_chars: int = _DEFAULT_CHUNK_SIZE) -> list[str]:
    """Split text into chunks up to ``max_chars`` preferring line boundaries."""
    if not text or not text.strip():
        return []
    chunks: list[str] = []
    current: list[str] = []
    cur_len = 0

    for line in text.splitlines(keepends=True):
        if len(line) > max_chars:
            if current:
                chunks.append("".join(current))
                current = []
                cur_len = 0
            for start in range(0, len(line), max_chars):
                piece = line[start : start + max_chars]
                if piece.strip():
                    chunks.append(piece)
            continue

        if cur_len + len(line) > max_chars and current:
            chunks.append("".join(current))
            current = [line]
            cur_len = len(line)
        else:
            current.append(line)
            cur_len += len(line)

    if current and "".join(current).strip():
        chunks.append("".join(current))
    return chunks


def _validate_ner_payload(raw_json_text: str) -> tuple[list[str], list[str]]:
    try:
        data = json.loads(raw_json_text)
    except json.JSONDecodeError as exc:
        raise OllamaError(f"Ollama geçersiz JSON döndürdü: {exc}") from exc

    if not isinstance(data, dict):
        raise OllamaError("Ollama JSON yanıtı bir nesne (dict) olmalıdır.")

    companies_raw = data.get("companies", [])
    persons_raw = data.get("persons", [])
    if not isinstance(companies_raw, list) or not isinstance(persons_raw, list):
        raise OllamaError("Ollama JSON yanıtında 'companies' ve 'persons' liste olmalıdır.")

    companies = [c.strip() for c in companies_raw if isinstance(c, str) and c.strip()]
    persons = [p.strip() for p in persons_raw if isinstance(p, str) and p.strip()]
    return companies, persons


def _extract_http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        return exc.reason or ""
    if not body:
        return exc.reason or ""
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
            return parsed["error"].strip()
    except json.JSONDecodeError:
        pass
    return body[:240]


def _list_installed_models(url: str, timeout: float = 5.0) -> list[str]:
    tags_url = f"{url.rstrip('/')}/api/tags"
    req = urllib.request.Request(tags_url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        data = json.loads(raw.decode("utf-8"))
        models = data.get("models", []) if isinstance(data, dict) else []
        names = [
            m["name"].strip()
            for m in models
            if isinstance(m, dict) and isinstance(m.get("name"), str) and m["name"].strip()
        ]
        return names
    except Exception:
        return []


def _send_chat_request(
    endpoint: str,
    body: dict[str, object],
    timeout: float,
) -> bytes:
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _should_retry_without_think(code: int, detail: str) -> bool:
    if code not in (400, 422):
        return False
    low = detail.lower()
    return "think" in low or "unknown field" in low or "not supported" in low or "invalid" in low


def _call_ollama_chat(
    chunk: str,
    model: str,
    url: str,
    timeout: float,
) -> tuple[list[str], list[str]]:
    endpoint = f"{url.rstrip('/')}/api/chat"
    body: dict[str, object] = {
        "model": model,
        "stream": False,
        "think": False,
        "format": "json",
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"Metin:\n{chunk}"},
        ],
    }

    try:
        raw_bytes = _send_chat_request(endpoint, body, timeout)
    except urllib.error.HTTPError as exc:
        detail = _extract_http_error_detail(exc)
        if _should_retry_without_think(exc.code, detail):
            fallback_body = dict(body)
            fallback_body.pop("think", None)
            try:
                raw_bytes = _send_chat_request(endpoint, fallback_body, timeout)
            except urllib.error.HTTPError as retry_exc:
                retry_detail = _extract_http_error_detail(retry_exc)
                raise OllamaError(
                    f"Ollama HTTP hatası ({retry_exc.code}): {retry_detail} ({endpoint})",
                    fatal=retry_exc.code == 404,
                ) from retry_exc
            except TimeoutError as retry_exc:
                raise OllamaError(
                    f"Ollama isteği zaman aşımına uğradı ({timeout:.0f}s): {endpoint}",
                    fatal=True,
                ) from retry_exc
            except urllib.error.URLError as retry_exc:
                raise OllamaError(
                    f"Ollama sunucusuna bağlanılamadı ({endpoint}): {retry_exc.reason}",
                    fatal=True,
                ) from retry_exc
            except OSError as retry_exc:
                raise OllamaError(f"Ollama ağ hatası ({endpoint}): {retry_exc}", fatal=True) from (
                    retry_exc
                )
        elif exc.code == 404:
            installed = _list_installed_models(url)
            if installed:
                suggestion = f"yüklü modeller: {', '.join(installed)}"
            else:
                suggestion = "yüklü model listesi alınamadı (/api/tags)"
            raise OllamaError(
                f"Ollama model '{model}' bulunamadı (HTTP 404: {detail}); {suggestion}",
                fatal=True,
            ) from exc
        else:
            raise OllamaError(f"Ollama HTTP hatası ({exc.code}): {detail} ({endpoint})") from exc
    except TimeoutError as exc:
        raise OllamaError(
            f"Ollama isteği zaman aşımına uğradı ({timeout:.0f}s): {endpoint}",
            fatal=True,
        ) from exc
    except urllib.error.URLError as exc:
        raise OllamaError(
            f"Ollama sunucusuna bağlanılamadı ({endpoint}): {exc.reason}",
            fatal=True,
        ) from exc
    except OSError as exc:
        raise OllamaError(f"Ollama ağ hatası ({endpoint}): {exc}", fatal=True) from exc

    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OllamaError(f"Ollama yanıt zarfı okunamadı: {exc}") from exc

    if not isinstance(envelope, dict):
        raise OllamaError("Ollama yanıt zarfı geçersiz.")

    content: str | None = None
    message = envelope.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        content = message["content"]
    elif isinstance(envelope.get("response"), str):
        content = envelope["response"]

    if content is None:
        raise OllamaError("Ollama yanıtında 'message.content' veya 'response' alanı bulunamadı.")

    return _validate_ner_payload(content)


def extract_ner_entities(
    text: str,
    model: str,
    url: str = DEFAULT_OLLAMA_URL,
    *,
    timeout: float = DEFAULT_OLLAMA_TIMEOUT,
    whitelist: Sequence[str] = (),
    max_chars: int = _DEFAULT_CHUNK_SIZE,
) -> tuple[list[str], list[str], list[str]]:
    """Run local Ollama NER on ``text`` and return ``(companies, persons, warnings)``."""
    warnings: list[str] = []
    if not is_loopback_url(url):
        warnings.append(
            f"Uyarı: Ollama URL yerel değil ({url}); belge metni dış sunucuya gönderilebilir."
        )

    chunks = chunk_text(text, max_chars=max_chars)
    if not chunks:
        return [], [], warnings

    whitelist_folded = {normalize_whitespace(tr_casefold(w)) for w in whitelist if w.strip()}
    text_folded = normalize_whitespace(tr_casefold(text))

    seen_companies: set[str] = set()
    seen_persons: set[str] = set()
    companies: list[str] = []
    persons: list[str] = []
    single_word_company_warnings: list[str] = []

    for chunk in chunks:
        found_companies, found_persons = _call_ollama_chat(chunk, model, url, timeout)

        for comp in found_companies:
            cleaned = normalize_whitespace(comp)
            folded = normalize_whitespace(tr_casefold(cleaned))
            if len(cleaned) < 2 or cleaned.isdigit():
                continue
            if is_non_entity_company(cleaned):
                continue
            if folded in whitelist_folded or folded not in text_folded:
                continue
            if len(cleaned.split()) == 1:
                single_word_company_warnings.append(cleaned)
                continue
            key = normalize_key("FIRMA", cleaned)
            if key not in seen_companies:
                seen_companies.add(key)
                companies.append(cleaned)

        for person in found_persons:
            cleaned = normalize_whitespace(person)
            folded = normalize_whitespace(tr_casefold(cleaned))
            if len(cleaned) < 2 or is_stopword_or_company_like_person(cleaned):
                continue
            if folded in whitelist_folded or folded not in text_folded:
                continue
            key = normalize_key("KISI", cleaned)
            if key not in seen_persons:
                seen_persons.add(key)
                persons.append(cleaned)

    if single_word_company_warnings:
        unique_single = sorted(set(single_word_company_warnings))
        preview = ", ".join(unique_single[:5])
        warnings.append(f"Ollama tek kelimelik FIRMA adayı elendi (doğrulayın): {preview}")

    return companies, persons, warnings
