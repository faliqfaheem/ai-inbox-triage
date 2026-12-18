"""End-to-end run_gmail.main() with a fake Gmail and fake engines (no network)."""
import json
import sys

import pytest

pytest.importorskip("googleapiclient")
import run_gmail  # noqa: E402
from triage import engines  # noqa: E402


class FakeGmail:
    def __init__(self, emails):
        self.emails, self.labelled, self.drafts, self.digests = emails, [], [], []

    def recent(self, days, limit):
        return self.emails[:limit]

    def label(self, msg_id, category):
        self.labelled.append(msg_id)

    def draft_reply(self, email, text):
        self.drafts.append(email["id"])

    def send_to_self(self, subject, text):
        self.digests.append(text)


def make_emails(n):
    return [{"id": f"m{i}", "thread_id": f"t{i}", "from_name": "Priya Nair", "from_email": "priya@example.com",
             "subject": f"Can you review PR {i}?", "body": "Could you review it?",
             "received_at": "2026-12-18T00:00:00+00:00"} for i in range(n)]


@pytest.fixture
def run(monkeypatch, tmp_path):
    (tmp_path / "web").mkdir()
    monkeypatch.setattr(run_gmail, "ROOT", tmp_path)

    def _run(engine, gmail, *argv):
        monkeypatch.setattr(run_gmail, "get_engine", lambda name: engine)
        monkeypatch.setattr(run_gmail, "Gmail", lambda: gmail)
        monkeypatch.setattr(sys, "argv", ["run_gmail.py", *argv])
        code = 0
        try:
            run_gmail.main()
        except SystemExit as exit_:
            code = exit_.code
        results = tmp_path / "web" / "gmail_results.json"
        return code, json.loads(results.read_text(encoding="utf-8")) if results.exists() else None

    return _run


def test_full_run_labels_drafts_and_sends_digest(run):
    gmail = FakeGmail(make_emails(3))
    code, results = run(engines.RuleEngine(), gmail)
    assert code == 0
    assert gmail.labelled == ["m0", "m1", "m2"]
    assert gmail.drafts == ["m0", "m1", "m2"]
    assert len(gmail.digests) == 1
    assert len(results["emails"]) == 3


def test_dry_run_changes_nothing_in_gmail(run):
    gmail = FakeGmail(make_emails(2))
    code, results = run(engines.RuleEngine(), gmail, "--dry-run")
    assert code == 0
    assert gmail.labelled == gmail.drafts == gmail.digests == []
    assert len(results["emails"]) == 2


def test_quota_running_out_midway_still_reports_finished_emails(run):
    class QuotaEngine:
        name = "gemini"

        def __init__(self):
            self.calls = 0

        def triage(self, email):
            self.calls += 1
            if self.calls == 3:
                raise engines.EngineSetupError("daily quota used up")
            return engines.RuleEngine().triage(email)

    gmail = FakeGmail(make_emails(5))
    code, results = run(QuotaEngine(), gmail)
    assert code == 1                              # signals the early stop
    assert gmail.labelled == ["m0", "m1"]         # the two finished emails were updated...
    assert len(gmail.digests) == 1                # ...and still reported
    assert [e["id"] for e in results["emails"]] == ["m0", "m1"]


def test_empty_inbox_keeps_previous_results(run, tmp_path):
    previous = tmp_path / "web" / "gmail_results.json"
    previous.write_text('{"emails": ["earlier run"]}', encoding="utf-8")
    code, results = run(engines.RuleEngine(), FakeGmail([]))
    assert code is None or code == 0
    assert results == {"emails": ["earlier run"]}
