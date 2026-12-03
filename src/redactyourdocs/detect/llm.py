"""Opt-in "deep scan": a second-opinion PII pass by a local LLM served by Ollama (http://127.0.0.1:11434).

The model is asked to list PII spans as JSON; each returned string is mapped back to character offsets in the
chunk it came from. Findings are scored 0.7 with source "llm" and merged like any other detector's.

Nothing here is required: if Ollama is not running (or the model is not pulled) the detector disables itself,
records a warning on the file, and the deterministic + GLiNER path carries on unchanged. Only a loopback address is
ever contacted (a non-loopback URL is rejected unless REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA=1), the system/env HTTP proxy is
bypassed, and HTTP redirects are never followed. The URL is configurable for people who run Ollama on another port.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

from ..models import EntityType
from .base import DetectContext, RawMatch
from .ner import _plausible

LOOPBACK_URL = "http://127.0.0.1:11434"
DEFAULT_URL = os.environ.get("REDACTYOURDOCS_OLLAMA_URL", LOOPBACK_URL)
ALLOW_REMOTE_ENV = "REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA"
DEFAULT_MODEL = os.environ.get("REDACTYOURDOCS_LLM_MODEL", "gemma4:e4b")
TIMEOUT_S = float(os.environ.get("REDACTYOURDOCS_LLM_TIMEOUT", "180"))   # first call also loads the model from disk
PING_TIMEOUT_S = 1.5
PING_CACHE_S = 10.0          # also the circuit-breaker cooldown after a failed request
NUM_PREDICT = 2048
_FAILED_JOBS_MAX = 256
SCORE = 0.7
SOURCE = "llm"

CHUNK_CHARS = 1800
OVERLAP_CHARS = 250

# types the model may return (FACE/CUSTOM are not text entities; bare DATE is too noisy, DOB is kept)
LLM_TYPES: list[EntityType] = [t for t in EntityType if t not in (EntityType.FACE, EntityType.CUSTOM, EntityType.DATE)]
_TYPE_ALIASES: dict[str, EntityType] = {
    "NAME": EntityType.PERSON, "PERSON_NAME": EntityType.PERSON, "FULL_NAME": EntityType.PERSON,
    "ORGANIZATION": EntityType.ORG, "ORGANISATION": EntityType.ORG, "COMPANY": EntityType.ORG, "EMPLOYER": EntityType.ORG,
    "LOCATION": EntityType.ADDRESS, "STREET_ADDRESS": EntityType.ADDRESS, "POSTAL_ADDRESS": EntityType.ADDRESS,
    "EMAIL_ADDRESS": EntityType.EMAIL, "PHONE_NUMBER": EntityType.PHONE, "TELEPHONE": EntityType.PHONE,
    "SOCIAL_SECURITY_NUMBER": EntityType.SSN, "SOCIAL_SECURITY": EntityType.SSN,
    "EMPLOYER_ID": EntityType.EIN, "EMPLOYER_IDENTIFICATION_NUMBER": EntityType.EIN,
    "TAX_IDENTIFICATION_NUMBER": EntityType.TAX_ID, "TIN": EntityType.TAX_ID,
    "ROUTING_NUMBER": EntityType.ROUTING, "ABA": EntityType.ROUTING,
    "ACCOUNT_NUMBER": EntityType.ACCOUNT, "BANK_ACCOUNT": EntityType.ACCOUNT, "BANK_ACCOUNT_NUMBER": EntityType.ACCOUNT,
    "CREDIT_CARD": EntityType.CARD, "CREDIT_CARD_NUMBER": EntityType.CARD, "CARD_NUMBER": EntityType.CARD,
    "DATE_OF_BIRTH": EntityType.DOB, "BIRTHDATE": EntityType.DOB, "BIRTH_DATE": EntityType.DOB,
    "ID": EntityType.ID_NUMBER, "PASSPORT": EntityType.ID_NUMBER, "PASSPORT_NUMBER": EntityType.ID_NUMBER,
    "DRIVER_LICENSE": EntityType.ID_NUMBER, "DRIVERS_LICENSE": EntityType.ID_NUMBER, "LICENSE_NUMBER": EntityType.ID_NUMBER,
    "MEDICAL_RECORD_NUMBER": EntityType.ID_NUMBER, "PASSWORD": EntityType.CREDENTIAL, "API_KEY": EntityType.CREDENTIAL,
    "TOKEN": EntityType.CREDENTIAL, "SECRET": EntityType.CREDENTIAL, "USERNAME": EntityType.CREDENTIAL,
    "IP_ADDRESS": EntityType.IP, "MAC_ADDRESS": EntityType.MAC, "WEBSITE": EntityType.URL, "LINK": EntityType.URL,
}

SYSTEM_PROMPT = (
    "You are a privacy auditor. Find every piece of personally identifiable information (PII) in the user's text.\n"
    "Return ONLY a JSON object of the form {\"entities\": [{\"type\": T, \"text\": S}, ...]}.\n"
    "T must be one of: " + ", ".join(t.value for t in LLM_TYPES) + ".\n"
    "S must be the exact substring as it appears in the text (same spelling, spacing and punctuation), as short as "
    "possible while still being the whole value (a full name, a full number, a full street address).\n"
    "Do NOT include: money amounts, generic words, form labels (e.g. 'Social security number', 'Employer'), "
    "government agencies, bare years, or anything that is not about a specific person or account.\n"
    "If there is no PII return {\"entities\": []}."
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: a loopback Ollama has no reason to send one, and following would escape the loopback rule."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


# One opener for every request: no system/env proxy (ProxyHandler({}) replaces the default env-reading one), no redirects.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def check_base_url(url: str, allow_remote: bool = False) -> str | None:
    """None if `url` is an acceptable Ollama base URL (http, loopback host), else a human-readable reason.

    `allow_remote` (REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA=1) lifts only the host rule; the scheme must still be http(s).
    """
    try:
        u = urllib.parse.urlsplit(url.strip())
        host = u.hostname
        u.port  # noqa: B018  (raises ValueError on a bad port)
    except ValueError:
        return f"unparseable Ollama URL {url!r}"
    if u.scheme != "http" and not (allow_remote and u.scheme == "https"):
        return f"Ollama URL {url!r} must use http://"
    if not host:
        return f"Ollama URL {url!r} has no host"
    if not allow_remote and not _is_loopback_host(host):
        return f"Ollama URL {url!r} is not a loopback address (127.0.0.1 / localhost / ::1)"
    return None


def iter_chunks(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS):
    """Yield (offset, chunk) pairs, breaking on newlines/spaces where possible. Same scheme as detect/ner.py."""
    n = len(text)
    if n <= size:
        yield 0, text
        return
    start = 0
    while start < n:
        end = min(n, start + size)
        if end < n:
            cut = text.rfind("\n", start + size // 2, end)
            if cut == -1:
                cut = text.rfind(" ", start + size // 2, end)
            if cut != -1:
                end = cut + 1
        yield start, text[start:end]
        if end >= n:
            break
        start = max(start + 1, end - overlap)


def map_type(label: object) -> EntityType | None:
    if not isinstance(label, str):
        return None
    key = re.sub(r"[\s\-]+", "_", label.strip()).upper()
    try:
        etype = EntityType(key)
        return etype if etype in LLM_TYPES else None
    except ValueError:
        pass
    etype = _TYPE_ALIASES.get(key)
    if etype is None and key.endswith("S"):
        etype = _TYPE_ALIASES.get(key[:-1])
    return etype if etype in LLM_TYPES else None


def locate(chunk: str, needle: str) -> list[tuple[int, int]]:
    """Every occurrence of `needle` in `chunk` as (start, end) offsets.

    Tries exact, then case-insensitive, then whitespace-tolerant matching and returns the occurrences of the first
    that finds any. Where the needle starts/ends with an alphanumeric the match must sit on a word boundary, so
    "Ann" is not found inside "Annual".
    """
    needle = needle.strip()
    if len(needle) < 2:
        return []
    pre = r"(?<!\w)" if needle[0].isalnum() else ""
    post = r"(?!\w)" if needle[-1].isalnum() else ""
    exact = re.escape(needle)
    spaced = r"\s+".join(re.escape(p) for p in needle.split())
    for body, flags in ((exact, 0), (exact, re.IGNORECASE), (spaced, re.IGNORECASE)):
        hits = [(m.start(), m.end()) for m in re.finditer(pre + body + post, chunk, flags)]
        if hits:
            return hits
    return []


_OBJ_RE = re.compile(
    r'\{\s*"(?:type|label|category|entity)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"(?:text|value|span)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}')
_OBJ_RE_REV = re.compile(
    r'\{\s*"(?:text|value|span)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"(?:type|label|category|entity)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}')


def _unjson(s: str) -> str:
    try:
        return json.loads('"' + s + '"')
    except json.JSONDecodeError:
        return s


def salvage_entities(content: str) -> list[tuple[EntityType, str]]:
    """Recover complete {"type":..,"text":..} objects from a truncated or otherwise invalid JSON reply."""
    pairs = [(a, b) for a, b in _OBJ_RE.findall(content)] + [(b, a) for a, b in _OBJ_RE_REV.findall(content)]
    out: list[tuple[EntityType, str]] = []
    for label, txt in pairs:
        etype, val = map_type(_unjson(label)), _unjson(txt)
        if etype is not None and val.strip():
            out.append((etype, val))
    return out


def parse_reply(content: object) -> tuple[list[tuple[EntityType, str]], bool]:
    """(entities, readable). readable is False when a non-empty string reply yielded no JSON and nothing to salvage."""
    if not isinstance(content, str):
        return parse_entities(content), True
    if not content.strip():
        return [], True
    braces = re.search(r"\{.*\}", content, re.DOTALL)
    for cand in (content, braces.group(0) if braces else None):
        if cand is None:
            continue
        try:
            obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        return (parse_entities(obj) if not isinstance(obj, str) else []), True
    salvaged = salvage_entities(content)
    return salvaged, bool(salvaged)


def parse_entities(payload: object) -> list[tuple[EntityType, str]]:
    """Tolerant reader of the model's JSON: {"entities": [...]}, {"pii": [...]}, a bare list, or {"PERSON": [..]}."""
    items: list = []
    if isinstance(payload, str):
        return parse_reply(payload)[0]
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        for key in ("entities", "pii", "findings", "results", "items"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        else:
            # {"PERSON": ["John"], "SSN": ["123-45-6789"]}
            for k, v in payload.items():
                if isinstance(v, list):
                    items += [{"type": k, "text": x} for x in v]
                elif isinstance(v, str):
                    items.append({"type": k, "text": v})
    out: list[tuple[EntityType, str]] = []
    for it in items:
        if isinstance(it, dict):
            etype = map_type(it.get("type") or it.get("label") or it.get("category") or it.get("entity"))
            txt = it.get("text") or it.get("value") or it.get("span")
        elif isinstance(it, (list, tuple)) and len(it) >= 2:
            etype, txt = map_type(it[0]), it[1]
        else:
            continue
        if etype is None or not isinstance(txt, str) or not txt.strip():
            continue
        out.append((etype, txt))
    return out


class OllamaDetector:
    """TextDetector backed by a local Ollama server. Never raises from detect(); see `run()` for warnings."""

    name = SOURCE

    def __init__(self, base_url: str = DEFAULT_URL, model: str = DEFAULT_MODEL, timeout: float = TIMEOUT_S) -> None:
        allow_remote = os.environ.get(ALLOW_REMOTE_ENV) == "1"
        base_url = (base_url or LOOPBACK_URL).strip().rstrip("/")
        self.config_error: str | None = None
        why = check_base_url(base_url, allow_remote=allow_remote)
        if why:
            self.config_error = f"{why}; using {LOOPBACK_URL} instead (set {ALLOW_REMOTE_ENV}=1 to override)"
            base_url = LOOPBACK_URL
        self.base_url = base_url
        self.model = model
        self.timeout = timeout
        self._lock = threading.Lock()          # one inference at a time
        self._state = threading.Lock()         # guards the ping cache and the failed-job set
        self._ping_at = float("-inf")
        self._ping: dict = {"reachable": False, "models": [], "error": "not checked yet"}
        self._failed_jobs: OrderedDict[str, str] = OrderedDict()

    # ------------------------------------------------------------------ availability
    def _get(self, path: str, timeout: float):
        req = urllib.request.Request(self.base_url + path, headers={"Accept": "application/json"})
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")

    def _post(self, path: str, body: dict, timeout: float):
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")

    def _set_ping(self, ping: dict) -> None:
        with self._state:
            self._ping, self._ping_at = ping, time.monotonic()

    def ping(self, force: bool = False) -> dict:
        """Cheap reachability probe (GET /api/tags), cached for a few seconds. Never raises."""
        if not force and time.monotonic() - self._ping_at < PING_CACHE_S:
            return self._ping
        try:
            tags = self._get("/api/tags", PING_TIMEOUT_S)
            names = [m.get("name") or m.get("model") or "" for m in tags.get("models", [])]
            present = self._model_present(names)
            self._set_ping({"reachable": True, "models": names, "model_present": present,
                            "error": None if present else f"model {self.model!r} is not pulled (run: ollama pull {self.model})"})
        except Exception as exc:  # noqa: BLE001
            self._set_ping({"reachable": False, "models": [], "model_present": False,
                            "error": f"Ollama not reachable at {self.base_url} ({_short(exc)})"})
        return self._ping

    def _model_present(self, names: list[str]) -> bool:
        want = self.model if ":" in self.model else self.model + ":latest"
        return any(n == want or n == self.model for n in names)

    @property
    def available(self) -> bool:
        p = self.ping()
        return bool(p["reachable"] and p.get("model_present"))

    def status(self) -> dict:
        p = self.ping()
        return {"url": self.base_url, "model": self.model, "reachable": p["reachable"],
                "model_present": bool(p.get("model_present")), "models": p["models"][:50],
                "error": p["error"] or self.config_error}

    # ------------------------------------------------------------------ circuit breaker
    def _trip(self, file_id: str, message: str) -> None:
        """A request failed: mark the server down for PING_CACHE_S and stop calling it for the rest of this job."""
        with self._state:
            self._ping = {"reachable": False, "models": [], "model_present": False, "error": message}
            self._ping_at = time.monotonic()
            self._failed_jobs[file_id] = message
            self._failed_jobs.move_to_end(file_id)
            while len(self._failed_jobs) > _FAILED_JOBS_MAX:
                self._failed_jobs.popitem(last=False)

    def _blocked(self, file_id: str) -> str | None:
        """Why calls should be skipped right now (an earlier failure in this job, or a cooldown), else None."""
        with self._state:
            if file_id in self._failed_jobs:
                return self._failed_jobs[file_id]
            if not self._ping["reachable"] and time.monotonic() - self._ping_at < PING_CACHE_S:
                return self._ping["error"]
        return None

    # ------------------------------------------------------------------ inference
    def _ask(self, chunk: str) -> tuple[object, bool]:
        """(reply content, truncated). Raises on any transport/HTTP/JSON failure."""
        body = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "keep_alive": "10m",
            "options": {"temperature": 0, "num_predict": NUM_PREDICT},
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": "TEXT:\n" + chunk}],
        }
        res = self._post("/api/chat", body, self.timeout)
        if not isinstance(res, dict):
            raise ValueError("unexpected reply from Ollama")
        msg = res.get("message") or {}
        content = msg.get("content") if isinstance(msg, dict) else res.get("response")
        return content, res.get("done_reason") == "length"

    def _scan(self, text: str, ctx: DetectContext) -> tuple[list[RawMatch], str | None, list[str]]:
        """(matches, error, notes). `error`: the pass could not (fully) run. `notes`: chunk-level warnings."""
        file_id = getattr(ctx, "file_id", "") or ""
        blocked = self._blocked(file_id)
        if blocked:
            return [], blocked, []
        if not self.available:
            return [], self.ping()["error"], []
        out: list[RawMatch] = []
        notes: list[str] = []
        error: str | None = None
        seen: set[tuple[int, int, str]] = set()
        with self._lock:
            for offset, chunk in iter_chunks(text):
                if len(chunk.strip()) < 3:
                    continue
                blocked = self._blocked(file_id)   # another job may have tripped the breaker while we waited for the lock
                if blocked:
                    error = blocked
                    break
                try:
                    content, truncated = self._ask(chunk)
                except Exception as exc:  # noqa: BLE001  (URLError, HTTPError, TimeoutError, bad JSON, ...)
                    error = f"Ollama request failed ({_short(exc)}); deep scan skipped for the rest of this job"
                    self._trip(file_id, error)
                    break
                items, readable = parse_reply(content)
                if not readable:
                    notes.append("deep scan: unreadable reply, chunk skipped")
                    continue
                if truncated:
                    notes.append("deep scan: reply was cut off by the output limit, some findings may be missing")
                for etype, needle in items:
                    for ls, le in locate(chunk, needle):
                        gs, ge = offset + ls, offset + le
                        while gs < ge and text[gs].isspace():
                            gs += 1
                        while ge > gs and (text[ge - 1].isspace() or text[ge - 1] in ",;:"):
                            ge -= 1
                        if ge <= gs or not _plausible(etype, text[gs:ge]):
                            continue
                        if etype not in (EntityType.PERSON, EntityType.ORG, EntityType.ADDRESS) and ctx.overlaps_excluded(gs, ge):
                            continue
                        key = (gs, ge, etype.value)
                        if key in seen:
                            continue
                        seen.add(key)
                        out.append(RawMatch(gs, ge, etype, SCORE, SOURCE, text[gs:ge], f"LLM ({self.model}): {etype.value}"))
        out.sort(key=lambda r: (r.start, -r.end))
        return out, error, notes

    def detect_ex(self, text: str, ctx: DetectContext) -> tuple[list[RawMatch], str | None]:
        """(matches, error). `error` is set when Ollama could not be used (matches may still hold partial results)."""
        try:
            matches, error, _ = self._scan(text, ctx)
        except Exception as exc:  # noqa: BLE001
            return [], f"deep scan failed: {_short(exc)}"
        return matches, error

    def detect(self, text: str, ctx: DetectContext) -> list[RawMatch]:
        """TextDetector interface. Returns [] when Ollama cannot be used; never raises."""
        return self.detect_ex(text, ctx)[0]

    def run(self, text: str, ctx: DetectContext, warnings: list[str] | None = None) -> list[RawMatch]:
        """detect_ex() plus: append (deduplicated) warnings to `warnings` when the pass could not run or a reply was bad."""
        try:
            matches, error, notes = self._scan(text, ctx)
        except Exception as exc:  # noqa: BLE001  (belt and braces: _scan() should not raise)
            matches, error, notes = [], f"deep scan failed: {_short(exc)}", []
        if warnings is not None:
            msgs = ([f"deep scan (local LLM) skipped: {error}"] if error else []) + notes
            if self.config_error:
                msgs.insert(0, f"deep scan (local LLM): {self.config_error}")
            for msg in msgs:
                if msg not in warnings:
                    warnings.append(msg)
        return matches


def _short(exc: BaseException) -> str:
    s = str(exc) or type(exc).__name__
    return s if len(s) < 160 else s[:157] + "..."


_singleton: OllamaDetector | None = None
_singleton_lock = threading.Lock()


def get_llm(base_url: str | None = None, model: str | None = None) -> OllamaDetector:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = OllamaDetector(base_url or DEFAULT_URL, model or DEFAULT_MODEL)
        return _singleton
