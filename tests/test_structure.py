"""Structural tests for eval key check, chunk cap and proxy HTTPError retry."""
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient

import app as app_module
from assistant import composer, config


class _FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


def _success_payload(text='{"status":"not_found","answer":"x","cited_chunk_ids":[]}'):
    return {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 4},
    }


def _http_error(code):
    return urllib.error.HTTPError("http://example.invalid", code, "err", None, None)


def test_ask_requires_valid_eval_key_and_health_is_open(monkeypatch):
    monkeypatch.setattr(app_module.config, "EVAL_KEY", "test-secret")
    called = []
    monkeypatch.setattr(app_module.orch, "handle", lambda q: called.append(q))

    client = TestClient(app_module.app)
    assert client.post("/ask", json={"question": "hi"}).status_code == 401
    assert client.post("/ask", json={"question": "hi"},
                       headers={"X-Cadra-Eval-Key": "wrong"}).status_code == 401
    assert called == []

    assert client.get("/health").status_code == 200


def test_model_receives_at_most_eight_chunks(monkeypatch):
    seen = {}

    def fake_provider(system, user):
        seen["user"] = user
        return _success_payload()["choices"][0]["message"]["content"], 1, 1

    monkeypatch.setattr(config, "LLM_PROVIDER", "openai")
    monkeypatch.setitem(composer.PROVIDERS, "openai", fake_provider)

    chunks = [{"chunk_id": f"c{i}", "source": "s", "text": f"marker{i}"} for i in range(12)]
    comp = composer.compose("question", chunks)

    assert comp.status == "not_found"
    assert "marker7" in seen["user"]
    assert "marker8" not in seen["user"]


@pytest.mark.parametrize("code", [429, 500, 503])
def test_http_error_retried_once_after_two_seconds(monkeypatch, code):
    sleeps = []
    responses = [_http_error(code), _FakeResponse(_success_payload())]
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(composer.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(composer.time, "sleep", lambda s: sleeps.append(s))

    text, tokens_in, tokens_out = composer._openai_compatible("sys", "user")
    assert "not_found" in text
    assert (tokens_in, tokens_out) == (3, 4)
    assert len(calls) == 2
    assert sleeps == [2]


def test_non_retryable_errors_are_not_retried(monkeypatch):
    sleeps = []
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req)
        raise _http_error(400)

    monkeypatch.setattr(composer.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(composer.time, "sleep", lambda s: sleeps.append(s))

    with pytest.raises(urllib.error.HTTPError):
        composer._openai_compatible("sys", "user")
    assert len(calls) == 1
    assert sleeps == []

    calls.clear()

    def fake_urlopen_other(req, timeout=None):
        calls.append(req)
        raise urllib.error.URLError("boom")

    monkeypatch.setattr(composer.urllib.request, "urlopen", fake_urlopen_other)
    with pytest.raises(urllib.error.URLError):
        composer._openai_compatible("sys", "user")
    assert len(calls) == 1
    assert sleeps == []


def test_http_error_status_code_recorded_in_trace(monkeypatch, tmp_path):
    monkeypatch.setattr(app_module.config, "EVAL_KEY", "test-secret")
    monkeypatch.setattr(app_module.config, "TRACE_LOG", tmp_path / "traces.jsonl")

    def fail(question):
        raise _http_error(502)

    monkeypatch.setattr(app_module.orch, "handle", fail)

    client = TestClient(app_module.app)
    resp = client.post("/ask", json={"question": "hi"},
                       headers={"X-Cadra-Eval-Key": "test-secret"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["decision"] == "refuse"
    assert body["trace"]["error"] == "HTTPError"
    assert body["trace"]["status_code"] == 502
