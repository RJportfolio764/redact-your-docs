"""Deep scan (local LLM) detector against a fake Ollama HTTP server; graceful degradation without one."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import pairwise

import pytest

from redactyourdocs.detect.base import DetectContext
from redactyourdocs.detect import llm as llmmod
from redactyourdocs.detect.llm import (LLM_TYPES, OllamaDetector, iter_chunks, locate, map_type, parse_entities,
                                    parse_reply)
from redactyourdocs.models import EntityType, JobOptions
from redactyourdocs.pipeline.text_flow import scrub_string
from redactyourdocs.pseudonyms import PseudonymMap

TEXT = ("Employee: John Q. Public, SSN 536-22-1234.\n"
        "Email JOHN.PUBLIC@EXAMPLE.COM or call (415) 555-0198.\n"
        "Employer: Acme Widgets Inc, 123 Main St, Springfield IL 62701. Wages 84,210.00")


class FakeOllama:
    """Minimal /api/tags + /api/chat stand-in. `reply` is what the model 'says'; `seen` records the prompts."""

    def __init__(self, models=("gemma4:e4b",), reply=None):
        self.models = list(models)
        self.reply = reply if reply is not None else {"entities": []}
        self.seen: list[dict] = []
        self.done_reason: str | None = None
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/tags":
                    self._send(200, {"models": [{"name": m, "model": m} for m in srv.models]})
                else:
                    self._send(404, {"error": "nope"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                srv.seen.append(body)
                if self.path != "/api/chat":
                    return self._send(404, {"error": "nope"})
                reply = srv.reply(body) if callable(srv.reply) else srv.reply
                content = reply if isinstance(reply, str) else json.dumps(reply)
                out = {"model": body.get("model"), "message": {"role": "assistant", "content": content}, "done": True}
                if srv.done_reason:
                    out["done_reason"] = srv.done_reason
                self._send(200, out)

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


class Recorder:
    """Tiny HTTP server that records every request it gets and answers with a fixed status (optionally a redirect)."""

    def __init__(self, status: int = 502, location: str | None = None):
        self.hits: list[str] = []
        rec = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _any(self):
                rec.hits.append(f"{self.command} {self.path}")
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = _any

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------------------------------- pure helpers
def test_map_type_enum_and_aliases():
    assert map_type("PERSON") is EntityType.PERSON
    assert map_type("person") is EntityType.PERSON
    assert map_type("credit card number") is EntityType.CARD
    assert map_type("Date of Birth") is EntityType.DOB
    assert map_type("phone_numbers") is EntityType.PHONE
    assert map_type("MONEY") is None and map_type(None) is None


def test_map_type_only_llm_types():
    assert map_type("FACE") is None and map_type("CUSTOM") is None
    assert map_type("DATE") is None and EntityType.DATE not in LLM_TYPES
    assert map_type("DOB") is EntityType.DOB and map_type("birthdate") is EntityType.DOB


def test_parse_entities_tolerates_shapes():
    assert parse_entities({"entities": [{"type": "SSN", "text": "1"}]}) == [(EntityType.SSN, "1")]
    assert parse_entities([{"label": "email", "value": "a@b.c"}]) == [(EntityType.EMAIL, "a@b.c")]
    assert parse_entities({"PERSON": ["Ann", "Bob"], "junk": 3}) == [(EntityType.PERSON, "Ann"), (EntityType.PERSON, "Bob")]
    assert parse_entities('noise {"entities": [{"type": "PHONE", "text": "555"}]} noise') == [(EntityType.PHONE, "555")]
    assert parse_entities("not json at all") == []
    assert parse_entities({"entities": [{"type": "PERSON"}, {"type": "???", "text": "x"}]}) == []


def test_locate_exact_then_case_insensitive_then_whitespace():
    s0 = TEXT.index("John Q. Public")
    assert locate(TEXT, "John Q. Public") == [(s0, s0 + 14)]
    (s, e), = locate(TEXT, "john.public@example.com")
    assert TEXT[s:e] == "JOHN.PUBLIC@EXAMPLE.COM"
    (s, e), = locate(TEXT, "Acme   Widgets Inc")
    assert TEXT[s:e] == "Acme Widgets Inc"
    assert locate(TEXT, "Nobody Here") == []
    assert locate(TEXT, "J") == []


def test_locate_all_occurrences_on_word_boundaries():
    t = "Annual report for Ann Lee. Ann called."
    hits = locate(t, "Ann")
    assert [t[s:e] for s, e in hits] == ["Ann", "Ann"]
    assert hits == [(t.index("Ann Lee"), t.index("Ann Lee") + 3), (t.index("Ann called"), t.index("Ann called") + 3)]
    assert all(s != 0 for s, _ in hits)                      # nothing inside "Annual"
    assert locate("xx555-0198yy", "555-0198") == []           # digits flanked by word chars
    assert len(locate("tel (415) 555-0198; (415) 555-0198", "(415) 555-0198")) == 2   # non-alnum edge: no boundary needed


def test_parse_reply_salvages_truncated_json():
    cut = '{"entities": [{"type": "PERSON", "text": "Ann Lee"}, {"type": "SSN", "text": "536-22-1234"}, {"type": "EMAI'
    items, ok = parse_reply(cut)
    assert ok and items == [(EntityType.PERSON, "Ann Lee"), (EntityType.SSN, "536-22-1234")]
    assert parse_reply("I cannot help with that.") == ([], False)
    assert parse_reply('{"entities": []}') == ([], True)
    assert parse_reply("") == ([], True)


def test_iter_chunks_covers_text_with_overlap():
    text = ("word " * 400 + "\n") * 3
    chunks = list(iter_chunks(text, size=600, overlap=100))
    assert chunks[0][0] == 0 and chunks[-1][0] + len(chunks[-1][1]) == len(text)
    for (o1, c1), (o2, _) in pairwise(chunks):
        assert o2 < o1 + len(c1)   # overlapping
    assert "".join(c for _, c in iter_chunks("short", size=600)) == "short"


# ---------------------------------------------------------------------------------------------- fake server
def test_spans_map_back_to_offsets():
    reply = {"entities": [
        {"type": "PERSON", "text": "John Q. Public"},
        {"type": "SSN", "text": "536-22-1234"},
        {"type": "email", "text": "john.public@example.com"},       # wrong case → case-insensitive fallback
        {"type": "ORGANIZATION", "text": "Acme Widgets Inc"},         # alias
        {"type": "ADDRESS", "text": "123 Main St, Springfield IL 62701"},
        {"type": "PERSON", "text": "Jane Nobody"},                    # not in text → dropped
        {"type": "MONEY", "text": "84,210.00"},                       # unknown type → dropped
    ]}
    with FakeOllama(reply=reply) as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b")
        assert det.available and det.status()["model_present"]
        out, err = det.detect_ex(TEXT, DetectContext(file_id="t"))
        assert err is None and out == det.detect(TEXT, DetectContext(file_id="t"))
        got = {(m.type, TEXT[m.start:m.end]) for m in out}
        assert got == {
            (EntityType.PERSON, "John Q. Public"), (EntityType.SSN, "536-22-1234"),
            (EntityType.EMAIL, "JOHN.PUBLIC@EXAMPLE.COM"), (EntityType.ORG, "Acme Widgets Inc"),
            (EntityType.ADDRESS, "123 Main St, Springfield IL 62701"),
        }
        assert all(m.score == 0.7 and m.source == "llm" and m.text == TEXT[m.start:m.end] for m in out)
        assert out == sorted(out, key=lambda m: (m.start, -m.end))
        # request shape: JSON mode, no streaming, the configured model, the text in the user turn
        body = srv.seen[-1]
        assert body["model"] == "gemma4:e4b" and body["format"] == "json" and body["stream"] is False
        assert TEXT in body["messages"][-1]["content"]
        assert body["options"]["num_predict"] == 2048


def test_chunks_offsets_and_dedupe_across_overlap():
    text = ("Line about nothing in particular.\n" * 60) + "Contact: Mary Jones\n" + ("filler text line.\n" * 60)
    assert len(text) > 1800

    def reply(body):
        chunk = body["messages"][-1]["content"]
        return {"entities": [{"type": "PERSON", "text": "Mary Jones"}]} if "Mary Jones" in chunk else {"entities": []}

    with FakeOllama(reply=reply) as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b")
        out = det.detect(text, DetectContext(file_id="t"))
        assert len(srv.seen) >= 2                      # chunked
        assert [(text[m.start:m.end], m.type) for m in out] == [("Mary Jones", EntityType.PERSON)]
        assert m_start_is_global(out[0].start, text)


def m_start_is_global(start: int, text: str) -> bool:
    return text[start:start + 10] == "Mary Jones"


def test_excluded_spans_respected_for_numeric_types():
    reply = {"entities": [{"type": "ACCOUNT", "text": "84,210.00"}, {"type": "PERSON", "text": "John Q. Public"}]}
    with FakeOllama(reply=reply) as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b")
        i = TEXT.index("84,210.00")
        out = det.detect(TEXT, DetectContext(file_id="t", excluded_spans=[(i, i + 9)]))
        assert [m.type for m in out] == [EntityType.PERSON]


def test_unreachable_server_yields_nothing_and_a_warning():
    det = OllamaDetector(f"http://127.0.0.1:{_free_port()}", "gemma4:e4b")
    assert det.available is False
    st = det.status()
    assert st["reachable"] is False and "not reachable" in st["error"]
    warnings: list[str] = []
    out = det.run(TEXT, DetectContext(file_id="t"), warnings)
    assert out == []
    assert len(warnings) == 1 and warnings[0].startswith("deep scan (local LLM) skipped:") and "not reachable" in warnings[0]
    det.run(TEXT, DetectContext(file_id="t"), warnings)
    assert len(warnings) == 1   # deduplicated


def test_model_missing_yields_warning_with_pull_hint():
    with FakeOllama(models=("llama3.2:3b",)) as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b")
        st = det.status()
        assert st["reachable"] and not st["model_present"] and "ollama pull gemma4:e4b" in st["error"]
        warnings: list[str] = []
        assert det.run(TEXT, DetectContext(file_id="t"), warnings) == []
        assert warnings and "ollama pull gemma4:e4b" in warnings[0]
        assert not srv.seen   # never called /api/chat


def test_garbage_reply_is_ignored():
    with FakeOllama(reply="I cannot help with that.") as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b")
        warnings: list[str] = []
        assert det.run(TEXT, DetectContext(file_id="t"), warnings) == []
        assert warnings == ["deep scan: unreadable reply, chunk skipped"]
        # an empty (but valid) answer is not a warning
        srv.reply = {"entities": []}
        warnings = []
        assert det.run(TEXT, DetectContext(file_id="t2"), warnings) == [] and warnings == []


def test_truncated_reply_is_salvaged():
    cut = '{"entities": [{"type": "PERSON", "text": "John Q. Public"}, {"type": "SSN", "text": "536-22-12'
    with FakeOllama(reply=cut) as srv:
        srv.done_reason = "length"
        det = OllamaDetector(srv.url, "gemma4:e4b")
        warnings: list[str] = []
        out = det.run(TEXT, DetectContext(file_id="t"), warnings)
        assert [(m.type, m.text) for m in out] == [(EntityType.PERSON, "John Q. Public")]
        assert any("cut off" in w for w in warnings) and not any("unreadable" in w for w in warnings)


def test_every_occurrence_is_matched_and_plausibility_applied():
    text = "Annual report for Ann Lee. Ann called about 1 and 12345678901234567890."
    reply = {"entities": [{"type": "PERSON", "text": "Ann"}, {"type": "SSN", "text": "1"},
                          {"type": "FACE", "text": "Ann Lee"}, {"type": "DATE", "text": "Annual"},
                          {"type": "PERSON", "text": "12"}]}
    with FakeOllama(reply=reply) as srv:
        out = OllamaDetector(srv.url, "gemma4:e4b").detect(text, DetectContext(file_id="t"))
        assert [(m.type, m.start) for m in out] == [(EntityType.PERSON, text.index("Ann Lee")),
                                                    (EntityType.PERSON, text.index("Ann called"))]   # SSN "1", FACE, DATE, PERSON "12" dropped


def test_server_error_mid_run_degrades():
    with FakeOllama() as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b", timeout=2)
        assert det.available
        srv.httpd.shutdown()   # goes away after the ping
        srv.httpd.server_close()
        warnings: list[str] = []
        assert det.run(TEXT, DetectContext(file_id="t"), warnings) == []
        assert warnings and "deep scan (local LLM) skipped" in warnings[0]


# ---------------------------------------------------------------------------------------------- network hardening
def test_proxy_env_is_bypassed(monkeypatch):
    with Recorder(status=502) as proxy, FakeOllama(reply={"entities": [{"type": "PERSON", "text": "John Q. Public"}]}) as srv:
        for var in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(var, proxy.url)
        for var in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(var, raising=False)
        # control: a stock opener does go through the proxy, so the assertion below is meaningful
        with pytest.raises(Exception):
            urllib.request.build_opener().open(srv.url + "/api/tags", timeout=3)
        assert proxy.hits, "control request should have hit the stub proxy"
        proxy.hits.clear()
        det = OllamaDetector(srv.url, "gemma4:e4b")
        assert det.available
        out = det.detect(TEXT, DetectContext(file_id="t"))
        assert [m.text for m in out] == ["John Q. Public"]
        assert srv.seen and proxy.hits == []


def test_redirects_are_never_followed():
    with Recorder(status=200) as target:
        with Recorder(status=302, location=target.url + "/api/tags") as hop:
            det = OllamaDetector(hop.url, "gemma4:e4b")
            assert det.available is False
            assert hop.hits and target.hits == []
            assert "not reachable" in det.status()["error"]


@pytest.mark.parametrize("url", ["http://example.com:11434", "http://192.168.1.5:11434", "https://127.0.0.1:11434",
                                 "http://localhost.evil.com:11434", "http://127.0.0.1@evil.com:11434", "file:///etc/passwd",
                                 "ftp://127.0.0.1", "not a url"])
def test_non_loopback_url_rejected(url, monkeypatch):
    monkeypatch.delenv("REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA", raising=False)
    det = OllamaDetector(url, "gemma4:e4b")
    assert det.base_url == llmmod.LOOPBACK_URL
    assert det.config_error and url in det.config_error


@pytest.mark.parametrize("url", ["http://127.0.0.1:1234", "http://localhost:11434/", "http://[::1]:11434", "http://127.0.0.2:9"])
def test_loopback_urls_accepted(url, monkeypatch):
    monkeypatch.delenv("REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA", raising=False)
    det = OllamaDetector(url, "gemma4:e4b")
    assert det.config_error is None and det.base_url == url.rstrip("/")


def test_remote_override_env(monkeypatch):
    monkeypatch.setenv("REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA", "1")
    det = OllamaDetector("http://ollama.lan:11434", "gemma4:e4b")
    assert det.config_error is None and det.base_url == "http://ollama.lan:11434"
    assert OllamaDetector("file:///etc/passwd").config_error      # scheme rule still applies


def test_rejected_url_is_reported_in_status_and_warnings(monkeypatch):
    monkeypatch.delenv("REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA", raising=False)
    det = OllamaDetector("http://example.com:11434", "gemma4:e4b")
    assert "not a loopback address" in det.status()["error"] or "not reachable" in det.status()["error"]
    warnings: list[str] = []
    det.run(TEXT, DetectContext(file_id="t"), warnings)
    assert any("not a loopback address" in w for w in warnings)


# ---------------------------------------------------------------------------------------------- circuit breaker
def test_hung_model_costs_one_timeout_per_job():
    text = ("Line about nothing in particular.\n" * 120)      # several chunks
    assert len(list(iter_chunks(text))) >= 3

    def slow(body):
        time.sleep(1.2)
        return {"entities": []}

    with FakeOllama(reply=slow) as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b", timeout=0.3)
        assert det.available
        warnings: list[str] = []
        t0 = time.time()
        for _ in range(4):                                      # "pages" of the same job
            assert det.run(text, DetectContext(file_id="job1"), warnings) == []
        assert time.time() - t0 < 1.0                           # one 0.3 s timeout, then everything is skipped
        assert len(srv.seen) == 1
        assert len(warnings) == 1 and "request failed" in warnings[0]
        assert det.available is False                           # cooldown is in effect
        # even after the cooldown the same job stays skipped
        det._ping_at = float("-inf")
        det._set_ping({"reachable": True, "models": ["gemma4:e4b"], "model_present": True, "error": None})
        assert det.run(text, DetectContext(file_id="job1"), []) == [] and len(srv.seen) == 1


def test_dropped_connection_trips_breaker():
    def boom(body):
        raise RuntimeError("boom")

    with FakeOllama() as srv:
        srv.reply = boom   # handler raises -> connection dropped without a reply
        det = OllamaDetector(srv.url, "gemma4:e4b", timeout=2)
        out, err = det.detect_ex(TEXT, DetectContext(file_id="j"))
        assert out == [] and err and "request failed" in err
        out, err2 = det.detect_ex(TEXT, DetectContext(file_id="j"))
        assert err2 == err and len(srv.seen) == 1


def test_detect_ex_error_is_per_call_not_shared():
    det = OllamaDetector(f"http://127.0.0.1:{_free_port()}", "gemma4:e4b")
    out, err = det.detect_ex(TEXT, DetectContext(file_id="t"))
    assert out == [] and err and "not reachable" in err
    assert not hasattr(det, "last_error")


# ---------------------------------------------------------------------------------------------- wiring
def test_scrub_string_uses_llm_only_when_opted_in(tmp_path, monkeypatch):
    monkeypatch.setattr("redactyourdocs.config.MAPS_DIR", tmp_path)
    reply = {"entities": [{"type": "PERSON", "text": "Zed Quux"}]}
    text = "Our contact Zed Quux will call about the invoice next week."   # nothing for the regexes
    with FakeOllama(reply=reply) as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b")
        out, findings = scrub_string(text, JobOptions(use_ml=False), PseudonymMap(name="t"), llm=det)
        assert "Zed Quux" in out and not srv.seen                         # off by default
        warnings: list[str] = []
        out, findings = scrub_string(text, JobOptions(use_ml=False, use_llm=True), PseudonymMap(name="t"), llm=det,
                                     warnings=warnings)
        assert "[PERSON_1]" in out and "Zed Quux" not in out and warnings == []
        f = next(x for x in findings if x.text == "Zed Quux")
        assert f.sources[0] == "llm" and f.score == 0.7


def test_job_options_default_off():
    assert JobOptions().use_llm is False
    assert JobOptions.model_validate({"use_llm": True}).use_llm is True


@pytest.mark.parametrize("path", ["/api/health"])
def test_health_reports_ollama(path):
    from fastapi.testclient import TestClient

    from redactyourdocs.api import app as appmod

    with FakeOllama(models=("gemma4:e4b",)) as srv:
        det = OllamaDetector(srv.url, "gemma4:e4b")
        app = appmod.create_app(ner_enabled=False, faces_enabled=False, warm=False, llm=det)
        with TestClient(app, base_url="http://127.0.0.1:8731") as c:
            h = c.get(path, headers={"X-RedactYourDocs-Token": appmod.TOKEN}).json()
            assert h["ollama"]["reachable"] is True and h["ollama"]["model"] == "gemma4:e4b" and h["ollama"]["model_present"]
    det2 = OllamaDetector(f"http://127.0.0.1:{_free_port()}", "gemma4:e4b")
    app = appmod.create_app(ner_enabled=False, faces_enabled=False, warm=False, llm=det2)
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        h = c.get(path, headers={"X-RedactYourDocs-Token": appmod.TOKEN}).json()
        assert h["ollama"]["reachable"] is False and h["ollama"]["error"]
        # a text job with use_llm on still completes, with a warning on the file
        r = c.post("/api/jobs", files=[("files", ("n.txt", b"Call John Q. Public at 415-555-0198.", "text/plain"))],
                   data={"options": json.dumps({"use_ml": False, "faces": False, "use_llm": True})},
                   headers={"X-RedactYourDocs-Token": appmod.TOKEN})
        assert r.status_code == 200
        import time
        t0 = time.time()
        while time.time() - t0 < 60:
            p = c.get(f"/api/jobs/{r.json()['job_id']}", headers={"X-RedactYourDocs-Token": appmod.TOKEN}).json()
            if p["status"] in ("ready", "error"):
                break
            time.sleep(0.2)
        assert p["status"] == "ready"
        f = p["files"][0]
        assert any(x["type"] == "PHONE" for x in f["findings"])
        assert any("deep scan (local LLM) skipped" in w for w in f["warnings"])
