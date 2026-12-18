"""Offline tests: no API keys or network needed. Run with:  python -m pytest"""
import json
from pathlib import Path

import pytest

from triage import engines
from triage.digest import build_digest, evaluate
from triage.engines import CATEGORIES, RuleEngine, safe_triage

SAMPLES = json.loads((Path(__file__).parent.parent / "data/sample_emails.json").read_text(encoding="utf-8"))


def triaged(engine=None):
    engine = engine or RuleEngine()
    return [{**e, "triage": engine.triage(e)} for e in SAMPLES]


def test_sample_data_is_labelled_with_known_categories():
    assert len(SAMPLES) == 32
    assert {e["expected"] for e in SAMPLES} == set(CATEGORIES)


def test_rule_engine_output_shape():
    for item in triaged():
        t = item["triage"]
        assert t["category"] in CATEGORIES
        assert 1 <= t["priority"] <= 5
        assert t["reason"] and t["summary"]
        needs_draft = t["category"] in ("urgent", "needs_reply")
        assert bool(t["draft_reply"]) == needs_draft


def test_fake_urgency_is_spam_not_urgent():
    phishing = next(e for e in SAMPLES if e["id"] == "e08")  # "Urgent: your mailbox will be deleted"
    assert RuleEngine().triage(phishing)["category"] == "spam"


def test_unknown_email_defaults_to_fyi():
    blank = {"from_name": "A", "from_email": "a@example.com", "subject": "hello", "body": "hi"}
    assert RuleEngine().triage(blank)["category"] == "fyi"


def test_digest_counts_match_items():
    items = triaged()
    digest = build_digest(items)
    assert sum(digest["counts"].values()) == len(items)
    assert digest["text"].startswith(f"You have {len(items)} emails")


def test_evaluate_reports_accuracy_and_mistakes():
    items = triaged()
    items[0] = {**items[0], "triage": {**items[0]["triage"], "category": "spam"}}
    report = evaluate(items)
    assert report["total"] == 32
    assert report["correct"] == 31
    assert report["mistakes"][0]["id"] == items[0]["id"]


def test_evaluate_without_labels_returns_none():
    items = [{k: v for k, v in i.items() if k != "expected"} for i in triaged()]
    assert evaluate(items) is None


def test_whole_words_only():
    email = {"from_name": "A", "from_email": "a@example.com", "subject": "Download the slides", "body": "Here they are."}
    assert RuleEngine().triage(email)["category"] != "urgent"


def test_digits_in_normal_domains_are_not_spam():
    for sender in ("friend@163.com", "team@1password.com", "help@o2.co.uk"):
        email = {"from_name": "A", "from_email": sender, "subject": "hello", "body": "hi"}
        assert RuleEngine().triage(email)["category"] != "spam", sender


def test_sender_without_at_sign_does_not_crash():
    email = {"from_name": " ", "from_email": "undisclosed-recipients", "subject": "", "body": ""}
    assert RuleEngine().triage(email)["category"] in CATEGORIES


def test_normalise_cleans_model_output():
    out = engines.normalise({"category": "fyi", "priority": "1", "draft_reply": "should be dropped"})
    assert out["priority"] == 1
    assert out["draft_reply"] is None
    assert out["reason"]
    assert engines.normalise({"category": "urgent", "priority": "high"})["priority"] == 1
    with pytest.raises(ValueError):
        engines.normalise({"category": "important"})


def test_email_is_wrapped_as_untrusted_data():
    wrapped = engines.email_for_model(SAMPLES[0])
    assert wrapped.startswith("<email>") and wrapped.endswith("</email>")
    assert "untrusted" in engines.PROMPT


class BrokenEngine:
    name = "broken"

    def triage(self, email):
        raise RuntimeError("API down")


def test_safe_triage_falls_back_to_rules_and_counts_it():
    engine = BrokenEngine()
    result = safe_triage(engine, SAMPLES[0])
    assert result["category"] in CATEGORIES
    assert "used rules" in result["reason"]
    assert engines.engine_label(engine) == "broken (1 fell back to rules)"


def test_bad_api_key_stops_instead_of_falling_back():
    def rejected():
        raise Exception("400 API_KEY_INVALID")

    class BadKey:
        name = "gemini"

        def triage(self, email):
            return engines.call_with_retries(rejected)

    with pytest.raises(engines.EngineSetupError):
        safe_triage(BadKey(), SAMPLES[0])


def test_missing_key_gives_clear_error(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(engines.EngineSetupError, match="GEMINI_API_KEY"):
        engines.GeminiEngine()


def test_gemini_engine_retries_then_parses_json(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(engines.time, "sleep", lambda s: None)
    engine = engines.GeminiEngine()
    calls = {"n": 0}

    class Reply:
        text = '{"category": "urgent", "priority": 1, "reason": "Outage.", "summary": "API down.", "draft_reply": "Hi"}'

    def fake_generate(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise Exception("503 UNAVAILABLE")
        return Reply()

    monkeypatch.setattr(engine.client.models, "generate_content", fake_generate)
    assert engine.triage(SAMPLES[0])["category"] == "urgent"
    assert calls["n"] == 2


class SdkError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


@pytest.mark.parametrize("err, kind", [
    (Exception("Connection timed out after 4030 ms"), "other"),   # numbers in text are not status codes
    (Exception("quota 5000 tokens"), "other"),
    (Exception("503 UNAVAILABLE"), "retry"),
    (SdkError("Too many requests", 429), "retry"),
    (SdkError("Quota exceeded for GenerateRequestsPerDayPerProjectPerModel", 429), "daily_quota"),
    (SdkError("models/nope is not found", 404), "setup"),
    (Exception("400 API_KEY_INVALID"), "setup"),
    (SdkError("Request contains an invalid argument", 400), "other"),  # one bad email, not a setup problem
])
def test_error_classification(err, kind):
    assert engines.classify(err) == kind


def test_daily_quota_stops_the_run(monkeypatch):
    monkeypatch.setattr(engines.time, "sleep", lambda s: None)

    def used_up():
        raise SdkError("Quota exceeded per day", 429)

    with pytest.raises(engines.EngineSetupError, match="daily"):
        engines.call_with_retries(used_up)


def test_circuit_breaker_skips_ai_after_repeated_failures():
    engine = BrokenEngine()
    calls = {"n": 0}
    original = engine.triage

    def counting(email):
        calls["n"] += 1
        return original(email)

    engine.triage = counting
    for email in SAMPLES[:6]:
        safe_triage(engine, email)
    assert calls["n"] == 3            # stopped calling the AI after 3 failures in a row
    assert engine.fallbacks == 6      # but every email still got a result


def test_digest_uses_singular_forms():
    one = [{**SAMPLES[0], "triage": RuleEngine().triage(SAMPLES[0])}]
    assert build_digest(one)["text"].startswith("You have 1 email:")
