"""Optional targeted local Ollama NER client using only Python stdlib."""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence

from .config import AnonRules, ProfileConfig
from .entities import is_non_entity_company, is_stopword_or_company_like_person
from .mapper import normalize_key, normalize_whitespace, tr_casefold
from .models import Candidate

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_TIMEOUT = 180.0
_CLASSIFY_BATCH_SIZE = 40
_CLASSIFY_SYSTEM_PROMPT = (
    "Sen Türkçe muhasebe belgelerindeki kısa belirsiz açıklamaları sınıflandıran bir "
    "varlık motorusun. Verilen her metin öğesini yalnızca şunlardan biri olarak etiketle: "
    '"KISI" (gerçek kişi adı), "FIRMA" (şirket/kurum/işletme adı) veya "NONE" '
    "(açıklama, başlık, vergi terimi veya özel ad değil). "
    "Yanıtını yalnızca geçerli JSON olarak ver: "
    '{"classifications": [{"text": "...", "label": "KISI|FIRMA|NONE"}]}.'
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


def _extract_http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace").strip()
    except (OSError, ValueError):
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
    req = urllib.request.Request(f"{url.rstrip('/')}/api/tags", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = data.get("models", []) if isinstance(data, dict) else []
        return [
            m["name"].strip()
            for m in models
            if isinstance(m, dict) and isinstance(m.get("name"), str) and m["name"].strip()
        ]
    except (OSError, urllib.error.URLError, json.JSONDecodeError, UnicodeDecodeError):
        return []


def _send_chat_request(endpoint: str, body: dict[str, object], timeout: float) -> bytes:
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


def _format_missing_model_error(model: str, url: str, detail: str) -> str:
    installed = _list_installed_models(url)
    suggestion = (
        f"yüklü modeller: {', '.join(installed)}"
        if installed
        else "yüklü model listesi alınamadı (/api/tags)"
    )
    return f"Ollama model '{model}' bulunamadı (HTTP 404: {detail}); {suggestion}"


def _send_or_wrap_network_error(endpoint: str, body: dict[str, object], timeout: float) -> bytes:
    """Send a chat request and convert transport errors into fatal ``OllamaError``."""
    try:
        return _send_chat_request(endpoint, body, timeout)
    except urllib.error.HTTPError:
        raise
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


def _retry_without_think(
    endpoint: str,
    body: dict[str, object],
    timeout: float,
) -> bytes:
    fallback_body = dict(body)
    fallback_body.pop("think", None)
    try:
        return _send_or_wrap_network_error(endpoint, fallback_body, timeout)
    except urllib.error.HTTPError as retry_exc:
        r_detail = _extract_http_error_detail(retry_exc)
        raise OllamaError(
            f"Ollama HTTP hatası ({retry_exc.code}): {r_detail} ({endpoint})",
            fatal=retry_exc.code == 404,
        ) from retry_exc


def _parse_chat_envelope(raw_bytes: bytes) -> str:
    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OllamaError(f"Ollama yanıt zarfı okunamadı: {exc}") from exc

    if not isinstance(envelope, dict):
        raise OllamaError("Ollama yanıt zarfı geçersiz.")
    msg = envelope.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
        return msg["content"]
    if isinstance(envelope.get("response"), str):
        return envelope["response"]
    raise OllamaError("Ollama yanıtında 'message.content' veya 'response' alanı bulunamadı.")


def _post_json_chat(
    system_prompt: str,
    user_content: str,
    model: str,
    url: str,
    timeout: float,
) -> str:
    endpoint = f"{url.rstrip('/')}/api/chat"
    body: dict[str, object] = {
        "model": model,
        "stream": False,
        "think": False,
        "format": "json",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    try:
        raw_bytes = _send_or_wrap_network_error(endpoint, body, timeout)
    except urllib.error.HTTPError as exc:
        detail = _extract_http_error_detail(exc)
        if _should_retry_without_think(exc.code, detail):
            raw_bytes = _retry_without_think(endpoint, body, timeout)
        elif exc.code == 404:
            raise OllamaError(_format_missing_model_error(model, url, detail), fatal=True) from exc
        else:
            raise OllamaError(f"Ollama HTTP hatası ({exc.code}): {detail} ({endpoint})") from exc
    return _parse_chat_envelope(raw_bytes)


def _collect_unique_bodies(
    bodies: Sequence[str],
    whitelist: Sequence[str],
) -> tuple[list[str], dict[str, str]]:
    whitelist_folded = {normalize_whitespace(tr_casefold(w)) for w in whitelist if w.strip()}
    unique_items: list[str] = []
    allowed_by_folded: dict[str, str] = {}
    for raw in bodies:
        cleaned = normalize_whitespace(raw)
        folded = normalize_whitespace(tr_casefold(cleaned))
        if (
            not cleaned
            or len(cleaned) < 3
            or len(cleaned) > 80
            or folded in whitelist_folded
            or folded in allowed_by_folded
        ):
            continue
        allowed_by_folded[folded] = cleaned
        unique_items.append(cleaned)
    return unique_items, allowed_by_folded


def _parse_classification_entry(
    entry: object,
    allowed_by_folded: dict[str, str],
    profile: ProfileConfig | None,
) -> Candidate | None:
    if not isinstance(entry, dict):
        return None
    text_raw = entry.get("text")
    label_raw = entry.get("label")
    if not isinstance(text_raw, str) or not isinstance(label_raw, str):
        return None
    label = label_raw.strip().upper()
    if label not in ("KISI", "FIRMA"):
        return None
    original = allowed_by_folded.get(normalize_whitespace(tr_casefold(text_raw)))
    if original is None:
        return None
    if label == "KISI" and is_stopword_or_company_like_person(original, profile=profile):
        return None
    if label == "FIRMA" and is_non_entity_company(original, profile=profile):
        return None
    return Candidate(
        text=original,
        kind=label,
        source="ollama",
        confidence=0.78,
        reason="ambiguous_body_classified",
    )


def _parse_batch_classifications(
    raw_content: str,
    allowed_by_folded: dict[str, str],
    seen_keys: set[tuple[str, str]],
    profile: ProfileConfig | None,
) -> list[Candidate]:
    try:
        payload = json.loads(raw_content)
    except json.JSONDecodeError as exc:
        raise OllamaError(f"Ollama geçersiz JSON döndürdü: {exc}") from exc
    entries = payload.get("classifications") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise OllamaError("Ollama JSON yanıtında 'classifications' liste olmalıdır.")

    out: list[Candidate] = []
    for entry in entries:
        cand = _parse_classification_entry(entry, allowed_by_folded, profile)
        if cand is None:
            continue
        key = (cand.kind, normalize_key(cand.kind, cand.text))
        if key not in seen_keys:
            seen_keys.add(key)
            out.append(cand)
    return out


def classify_ambiguous_bodies(
    bodies: Sequence[str],
    model: str | None,
    url: str = DEFAULT_OLLAMA_URL,
    *,
    timeout: float = DEFAULT_OLLAMA_TIMEOUT,
    whitelist: Sequence[str] = (),
    profile: ProfileConfig | None = None,
) -> tuple[list[Candidate], list[str]]:
    """Classify only ambiguous short voucher bodies via local Ollama (``KISI``/``FIRMA``/``NONE``).

    Returns ``(candidates, warnings)`` with ``source="ollama"``. Returns ``([], [])`` immediately
    when ``model`` is disabled or ``bodies`` is empty.
    """
    if not model or not bodies:
        return [], []

    warnings: list[str] = []
    if not is_loopback_url(url):
        warnings.append(
            f"Uyarı: Ollama URL yerel değil ({url}); belge metni dış sunucuya gönderilebilir."
        )

    unique_items, allowed_by_folded = _collect_unique_bodies(bodies, whitelist)
    if not unique_items:
        return [], warnings

    candidates: list[Candidate] = []
    seen_keys: set[tuple[str, str]] = set()
    for start in range(0, len(unique_items), _CLASSIFY_BATCH_SIZE):
        batch = unique_items[start : start + _CLASSIFY_BATCH_SIZE]
        prompt = "Öğeler:\n" + json.dumps(batch, ensure_ascii=False)
        raw_content = _post_json_chat(_CLASSIFY_SYSTEM_PROMPT, prompt, model, url, timeout)
        candidates.extend(
            _parse_batch_classifications(raw_content, allowed_by_folded, seen_keys, profile)
        )
    return candidates, warnings


def apply_ambiguous_ollama_candidates(
    rules: AnonRules,
    ambiguous: Sequence[str],
    model: str | None,
    url: str,
    timeout: float,
    source_overrides: dict[str, str],
    warnings: list[str],
    *,
    profile: ProfileConfig | None = None,
) -> AnonRules:
    """Classify ambiguous short bodies via Ollama and merge discovered entities into ``rules``."""
    if not model or not ambiguous:
        return rules
    ollama_cands, ner_warnings = classify_ambiguous_bodies(
        ambiguous,
        model,
        url,
        timeout=timeout,
        whitelist=rules.whitelist,
        profile=profile,
    )
    warnings.extend(ner_warnings)
    o_comps = [c.text for c in ollama_cands if c.kind == "FIRMA"]
    o_pers = [c.text for c in ollama_cands if c.kind == "KISI"]
    for cand in ollama_cands:
        source_overrides[normalize_whitespace(cand.text).casefold()] = "ollama"
    return rules.with_ner_entities(o_comps, o_pers) if (o_comps or o_pers) else rules
