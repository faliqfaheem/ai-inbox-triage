"""Gmail message parsing, tested on hand-built API responses (no Google account needed)."""
import base64

import pytest

pytest.importorskip("googleapiclient")
from triage.gmail_client import body_text, parse_message  # noqa: E402


def b64(text, strip_padding=False):
    data = base64.urlsafe_b64encode(text.encode("utf-8")).decode()
    return data.rstrip("=") if strip_padding else data


def message(payload, **extra):
    return {"id": "m1", "threadId": "t1", "internalDate": "1797580800000", "snippet": "", "payload": payload, **extra}


def test_plain_text_message():
    msg = message({
        "mimeType": "text/plain",
        "headers": [{"name": "From", "value": "Priya Nair <priya@example.com>"},
                    {"name": "Subject", "value": "Server down"},
                    {"name": "Message-ID", "value": "<abc@example.com>"}],
        "body": {"data": b64("The API is down.")},
    })
    e = parse_message(msg)
    assert e["from_name"] == "Priya Nair"
    assert e["from_email"] == "priya@example.com"
    assert e["subject"] == "Server down"
    assert e["body"] == "The API is down."
    assert e["received_at"].endswith("+00:00")


def test_html_only_message_is_stripped():
    html = "<html><style>p{color:red}</style><body><p>Hello&nbsp;<b>Hafiz</b>, it&#39;s ready</p></body></html>"
    payload = {"mimeType": "multipart/alternative", "parts": [{"mimeType": "text/html", "body": {"data": b64(html)}}]}
    assert body_text(payload) == "Hello Hafiz , it's ready"


def test_plain_part_preferred_over_html():
    payload = {"mimeType": "multipart/alternative", "parts": [
        {"mimeType": "text/html", "body": {"data": b64("<p>html</p>")}},
        {"mimeType": "text/plain", "body": {"data": b64("plain")}},
    ]}
    assert body_text(payload) == "plain"


def test_unpadded_base64_and_declared_charset():
    payload = {"mimeType": "text/plain",
               "headers": [{"name": "Content-Type", "value": 'text/plain; charset="latin-1"'}],
               "body": {"data": base64.urlsafe_b64encode("café".encode("latin-1")).decode().rstrip("=")}}
    assert body_text(payload) == "café"


def test_missing_headers_and_body_do_not_crash():
    e = parse_message(message({"mimeType": "text/plain", "headers": []}, snippet="It&#39;s a snippet"))
    assert e["from_name"] == "Unknown sender"
    assert e["from_email"] == ""
    assert e["subject"] == "(no subject)"
    assert e["body"] == "It's a snippet"


def test_reply_to_and_references_are_kept():
    e = parse_message(message({"mimeType": "text/plain", "headers": [
        {"name": "From", "value": "List <list@example.com>"},
        {"name": "Reply-To", "value": "help@example.com"},
        {"name": "References", "value": "<a@x>"},
    ], "body": {"data": b64("hi")}}))
    assert e["reply_to"] == "help@example.com"
    assert e["references"] == "<a@x>"


# ---- Gmail client against a fake API (no network)

from triage import gmail_client  # noqa: E402


class FakeCall:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result


class FakeApi:
    def __init__(self, messages, labels):
        self._messages, self._labels, self.sent = messages, labels, {}

    def messages(self):
        api = self

        class Messages:
            def list(self, userId, q, maxResults):
                api.sent["query"] = q
                return FakeCall({"messages": [{"id": m["id"]} for m in api._messages]})

            def get(self, userId, id, format):
                return FakeCall(next(m for m in api._messages if m["id"] == id))
        return Messages()

    def labels(self):
        api = self

        class Labels:
            def list(self, userId):
                return FakeCall({"labels": api._labels})
        return Labels()

    def drafts(self):
        api = self

        class Drafts:
            def create(self, userId, body):
                api.sent["draft"] = body
                return FakeCall({})
        return Drafts()


def fake_gmail(messages, labels=()):
    g = gmail_client.Gmail.__new__(gmail_client.Gmail)  # skip OAuth
    g.api, g._labels = FakeApi(messages, list(labels)), None
    return g


def test_recent_excludes_triaged_mail_in_query_and_by_label():
    old = message({"mimeType": "text/plain", "headers": [], "body": {"data": b64("x")}}, labelIds=["L1"])
    new = message({"mimeType": "text/plain", "headers": [], "body": {"data": b64("y")}}, labelIds=["INBOX"])
    new["id"] = "m2"
    g = fake_gmail([old, new], labels=[{"name": "AI/Urgent", "id": "L1"}])
    emails = g.recent()
    assert [e["id"] for e in emails] == ["m2"]
    query = g.api.sent["query"]
    assert "-from:me" in query and "-label:ai-needs-reply" in query and "-label:ai-urgent" in query


def test_draft_reply_is_threaded_and_uses_reply_to():
    g = fake_gmail([])
    email = {"from_email": "list@example.com", "reply_to": "help@example.com", "subject": "Question",
             "message_id": "<m@x>", "references": "<a@x>", "thread_id": "t9"}
    g.draft_reply(email, "Thanks!")
    body = g.api.sent["draft"]
    raw = base64.urlsafe_b64decode(body["message"]["raw"]).decode()
    assert body["message"]["threadId"] == "t9"
    assert "To: help@example.com" in raw
    assert "Subject: Re: Question" in raw
    assert "In-Reply-To: <m@x>" in raw
    assert "References: <a@x> <m@x>" in raw
