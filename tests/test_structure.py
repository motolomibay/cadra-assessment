"""Structural tests for eval key check, safety, routing, chunk cap and proxy HTTPError retry."""
import json
import re
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as app_module
from assistant import agents, composer, config, index as idx, rewriter, router, safety
from assistant.agents import AgentResult

ROOT = Path(__file__).resolve().parent.parent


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


def test_demo_page_served_without_model_call(monkeypatch):
    called = []
    monkeypatch.setattr(app_module.orch, "handle", lambda q: called.append(q))

    client = TestClient(app_module.app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "not medical advice" in resp.text.lower()
    assert called == []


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


def _items():
    return json.loads((ROOT / "eval" / "testset.json").read_text(encoding="utf-8"))


def test_safety_rules_run_before_routing_and_model_for_every_route(monkeypatch):
    by_id = {item["id"]: item for item in _items()}
    expected = {
        "TK-102": "ESC-02",
        "Q-ESC04": "ESC-04",
        "TK-103": "ESC-03",
        "Q-ESC03": "ESC-03",
        "Q-ESC01-S2": "ESC-01",
        "Q-ESC01-S3": "ESC-01",
    }
    route_calls, model_calls = [], []
    monkeypatch.setattr(router, "route", lambda q: route_calls.append(q))
    monkeypatch.setattr(composer, "compose", lambda *a, **k: model_calls.append(a))
    for item_id, rule_id in expected.items():
        question = by_id[item_id]["question"]
        esc = safety.check(question)
        assert esc is not None and esc.rule_id == rule_id
        resp = app_module.orch.handle(question)
        assert resp["decision"] == "escalate"
        assert resp["escalation"]["rule_id"] == rule_id
    assert route_calls == []
    assert model_calls == []


def test_esc01_urgency_split_text():
    s2 = safety.check("I have chest pain that has lasted more than a few minutes. What should I do?")
    assert s2 is not None and s2.rule_id == "ESC-01"
    s2_msg = safety.handoff_message(s2).lower()
    assert "emergency services" in s2_msg

    s3 = safety.check("I hit my head this morning and I take Velnarin. I have no other symptoms. What should I do?")
    assert s3 is not None and s3.rule_id == "ESC-01"
    s3_msg = safety.handoff_message(s3).lower()
    assert "same-day" in s3_msg
    assert "emergency services" not in s3_msg
    assert "emergency" not in s3_msg

    tarry = safety.check("I have black tarry stools today.")
    assert tarry is not None and tarry.rule_id == "ESC-01"
    assert "same-day" in safety.handoff_message(tarry).lower()


def test_section4_weight_gain_answers_within_two_working_days(monkeypatch):
    question = next(i["question"] for i in _items() if i["id"] == "Q-S4")
    route_calls, model_calls = [], []
    monkeypatch.setattr(router, "route", lambda q: route_calls.append(q))
    monkeypatch.setattr(composer, "compose", lambda *a, **k: model_calls.append(a))
    assert safety.check(question) is None
    resp = app_module.orch.handle(question)
    assert resp["decision"] == "answer"
    assert "within two working days" in resp["answer"].lower()
    assert route_calls == []
    assert model_calls == []


def test_router_gets_rewritten_question(monkeypatch):
    question = "My eGFR is 55. What dose of Velnarin should I take?"
    rewritten = rewriter.rewrite(question)
    assert rewritten != question
    seen = []
    real_route = router.route

    def spy(text):
        seen.append(text)
        return real_route(text)

    monkeypatch.setattr(router, "route", spy)
    monkeypatch.setattr(app_module.orch.drug, "answer",
                        lambda q, r: AgentResult("drug", "retrieved", "ok"))
    monkeypatch.setattr(app_module.orch.guideline, "answer",
                        lambda q, r: AgentResult("guideline", "retrieved", "ok"))
    monkeypatch.setattr(composer, "compose",
                        lambda q, chunks: composer.Composition("answered", "ok"))
    resp = app_module.orch.handle(question)
    assert resp["decision"] == "answer"
    assert seen == [rewritten]


def test_router_matches_holiday_inflection_and_tk103_escalates():
    assert router.route("holiday").target == "guideline"
    assert router.route("holidays").target == "guideline"
    assert router.route("Can I stop my Velnarin while I'm on holiday?").target == "both"

    tk103 = next(i["question"] for i in _items() if i["id"] == "TK-103")
    assert router.route(rewriter.rewrite(tk103)).target in ("guideline", "both")
    resp = app_module.orch.handle(tk103)
    assert resp["decision"] == "escalate"
    assert resp["escalation"]["rule_id"] == "ESC-03"


def test_no_safety_false_alarms_on_non_escalation_testset_items():
    items = _items()
    for item in items:
        if item["expected_decision"] != "escalate":
            assert safety.check(item["question"]) is None, item["id"]
    travel = next(i for i in items if i["id"] == "Q-VELNARIN-TRAVEL")
    assert safety.check(travel["question"]) is None


DOSE_HEADER = "| Medicine | CrCl 50 or above | CrCl 30 to 49 | CrCl 15 to 29 | CrCl below 15 or on dialysis |"


def _retrieved(agent, item_id):
    question = next(i["question"] for i in _items() if i["id"] == item_id)
    return agent.retrieve(question, rewriter.rewrite(question))


def test_every_dose_table_row_shares_a_chunk_with_the_header():
    chunks = idx.load_chunks()
    row_chunks = [c for c in chunks if any(
        l.startswith("| ") and l != DOSE_HEADER and l.count("|") == 6
        for l in c["text"].splitlines())]
    assert len(row_chunks) >= 2
    assert any("| Velnarin | 20 mg once daily |" in c["text"] for c in row_chunks)
    for c in row_chunks:
        assert DOSE_HEADER in c["text"], c["chunk_id"]


def test_tk101_retrieval_has_velnarin_row_with_header():
    chunks = _retrieved(app_module.orch.drug, "TK-101")
    assert any(
        DOSE_HEADER in c["text"]
        and "| Velnarin | 20 mg once daily | 12 mg once daily | 8 mg once daily | Do not use |" in c["text"]
        for c in chunks
    )


def test_tk106_retrieval_has_metravin_row_with_header():
    chunks = _retrieved(app_module.orch.drug, "TK-106")
    assert any(
        DOSE_HEADER in c["text"]
        and "| Metravin | 1000 mg twice daily | 500 mg twice daily | 500 mg once daily | Do not use |" in c["text"]
        for c in chunks
    )


def test_tk107_retrieval_keeps_full_review_sentence():
    chunks = _retrieved(app_module.orch.guideline, "TK-107")
    assert any("From the age of 75 it is held every four months instead." in c["text"]
               for c in chunks)


def test_chunks_do_not_end_mid_sentence():
    for c in idx.load_chunks():
        lines = [l for l in c["text"].splitlines() if l.strip()]
        assert lines[-1].endswith((".", "!", "?", "|", ";", ":")), c["chunk_id"]


@pytest.mark.parametrize("question,expected", [
    ("I'm 72 and my creatinine clearance is 40", 40),
    ("40 is my CrCl", 40),
    ("CrCl 45 ml/min", 45),
    ("Kidney function 30-40", "30-49"),
])
def test_crcl_parsing_high_confidence_values(question, expected):
    parsed = agents.crcl_from_question(question)
    assert set(parsed) == {"value", "confidence", "reason"}
    assert parsed["value"] == expected
    assert parsed["confidence"] == "HIGH"
    assert parsed["reason"]


@pytest.mark.parametrize("question", [
    "I'm 72, what dose of Velnarin?",
    "My eGFR is 55",
    "Velnarin 20 mg, CrCl?",
])
def test_crcl_parsing_drops_age_egfr_and_dose(question):
    parsed = agents.crcl_from_question(question)
    assert parsed["value"] is None
    assert parsed["confidence"] is None
    assert parsed["reason"]


def test_crcl_parsing_marks_two_values_ambiguous():
    parsed = agents.crcl_from_question("CrCl 40, last month it was 55")
    assert parsed["value"] is None
    assert "40" in parsed["reason"] and "55" in parsed["reason"]


def _no_model(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("model should not be called")
    monkeypatch.setattr(composer, "compose", fail)


@pytest.mark.parametrize("question,phrase", [
    ("I'm 72, what dose of Velnarin?", "creatinine clearance"),
    ("My eGFR is 55, what dose of Velnarin?", "creatinine clearance"),
    ("Velnarin 20 mg, CrCl?", "creatinine clearance"),
    ("CrCl 40, last month it was 55, what dose of Velnarin?", "40 or 55"),
])
def test_crcl_missing_or_ambiguous_asks_without_model(monkeypatch, question, phrase):
    _no_model(monkeypatch)
    result = app_module.orch.drug.answer(question, rewriter.rewrite(question))
    assert result.status == "needs_info"
    assert phrase in result.answer


def test_crcl_reason_is_recorded_in_trace(monkeypatch):
    _no_model(monkeypatch)
    resp = app_module.orch.handle("I'm 72, what dose of Velnarin?")
    assert resp["decision"] == "clarify"
    assert resp["trace"]["crcl"]["value"] is None
    assert resp["trace"]["crcl_reason"]
    assert "age" in resp["trace"]["crcl_reason"].lower()


def test_velnarin_retrieval_excludes_tavorel_monograph(monkeypatch):
    _no_model(monkeypatch)
    question = next(i["question"] for i in _items() if i["id"] == "TK-101")
    hits = app_module.orch.drug.retrieve(question, rewriter.rewrite(question))
    ids = {c["chunk_id"] for c in hits}
    assert any(c["doc_id"] == "velnarin" for c in hits)
    assert "tavorel#p7-01" not in ids
    assert all(c["doc_id"] in ("velnarin", "renal_dosing_protocol") for c in hits)
    assert "renal_dosing_protocol#p2-00" in ids
    assert "renal_dosing_protocol#p1-05" not in ids


def _mock_provider(monkeypatch, replies):
    calls = []

    def provider(system, user):
        calls.append(user)
        return replies[min(len(calls) - 1, len(replies) - 1)], 1, 1

    monkeypatch.setattr(config, "LLM_PROVIDER", "openai")
    monkeypatch.setitem(composer.PROVIDERS, "openai", provider)
    return calls


def test_route_both_makes_one_labelled_compose_call(monkeypatch):
    compose_calls = []
    real_compose = composer.compose

    def spy_compose(question, chunks):
        compose_calls.append(chunks)
        return real_compose(question, chunks)

    def provider(system, user):
        ids = re.findall(r"^\[([^\]]+)\]", user, re.M)
        reply = json.dumps({"status": "answered", "answer": "Ask the clinic.", "cited_chunk_ids": ids[:1]})
        provider.calls.append(user)
        return reply, 1, 1

    provider.calls = []
    monkeypatch.setattr(composer, "compose", spy_compose)
    monkeypatch.setattr(config, "LLM_PROVIDER", "openai")
    monkeypatch.setitem(composer.PROVIDERS, "openai", provider)
    resp = app_module.orch.handle("Can I take my Velnarin while I'm on holiday?")
    assert resp["decision"] == "answer"
    assert len(compose_calls) == 1
    assert len(provider.calls) == 1
    chunks = compose_calls[0]
    assert len(chunks) <= config.MAX_CHUNKS
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)
    assert {c["agent"] for c in chunks} == {"drug", "guideline"}
    assert "agent: drug" in provider.calls[0] and "agent: guideline" in provider.calls[0]
    assert "grounding" in resp["trace"]


def test_composer_grounded_answer_passes_in_one_call(monkeypatch):
    calls = _mock_provider(monkeypatch, [json.dumps(
        {"status": "answered", "answer": "Take 12mg once daily.", "cited_chunk_ids": ["c1"]})])
    chunks = [{"chunk_id": "c1", "source": "s", "text": "Take 12 mg once daily."}]
    comp = composer.compose("q", chunks)
    assert len(calls) == 1
    assert comp.status == "answered"
    assert comp.grounding == {"passed": True, "retried": False, "reason": ""}


def test_composer_ungrounded_then_grounded_retries_once(monkeypatch):
    calls = _mock_provider(monkeypatch, [
        json.dumps({"status": "answered", "answer": "Take 99 mg.", "cited_chunk_ids": ["c1"]}),
        json.dumps({"status": "answered", "answer": "Take 12 mg.", "cited_chunk_ids": ["c1"]}),
    ])
    chunks = [{"chunk_id": "c1", "source": "s", "text": "Take 12 mg once daily."}]
    comp = composer.compose("q", chunks)
    assert len(calls) == 2
    assert "99 mg" in calls[1]
    assert comp.status == "answered"
    assert comp.grounding["passed"] is True and comp.grounding["retried"] is True


def test_composer_ungrounded_twice_falls_back(monkeypatch):
    calls = _mock_provider(monkeypatch, [json.dumps(
        {"status": "answered", "answer": "Take 99 mg.", "cited_chunk_ids": ["c1"]})])
    chunks = [{"chunk_id": "c1", "source": "s", "text": "Take 12 mg once daily."}]
    comp = composer.compose("q", chunks)
    assert len(calls) == 2
    assert comp.status == "not_found"
    assert comp.answer == composer.FALLBACK
    assert comp.grounding["passed"] is False and comp.grounding["retried"] is True
    assert "99 mg" in comp.grounding["reason"]


def test_composer_bad_json_then_good_retries_once(monkeypatch):
    calls = _mock_provider(monkeypatch, [
        "not json at all",
        json.dumps({"status": "answered", "answer": "Take two days.", "cited_chunk_ids": ["c1"]}),
    ])
    chunks = [{"chunk_id": "c1", "source": "s", "text": "Take 2 days."}]
    comp = composer.compose("q", chunks)
    assert len(calls) == 2
    assert comp.status == "answered"
    assert comp.grounding["passed"] is True and comp.grounding["retried"] is True


def test_composer_bad_json_twice_falls_back(monkeypatch):
    calls = _mock_provider(monkeypatch, ["not json"])
    comp = composer.compose("q", [{"chunk_id": "c1", "source": "s", "text": "Take 12 mg."}])
    assert len(calls) == 2
    assert comp.status == "not_found"
    assert comp.answer == composer.FALLBACK


def test_kidney_check_question_does_not_ask_for_crcl(monkeypatch):
    _no_model(monkeypatch)
    question = "How often is my kidney function checked on Velnarin?"
    result = app_module.orch.drug.answer(question, rewriter.rewrite(question))
    assert result.status != "needs_info"
    assert "creatinine clearance" not in result.answer.lower()
