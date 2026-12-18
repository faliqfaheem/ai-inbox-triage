"""Thin wrapper around the Gmail API: read recent mail, apply labels, save drafts, send the digest.

The first run opens a browser for Google sign-in and saves token.json in the project folder.
Scope: gmail.modify (read, label, create drafts, send). The token could send any mail;
this code only ever sends the digest to your own address and never sends drafts.
"""
import base64
import html
import re
import sys
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

ROOT = Path(__file__).resolve().parents[1]  # project folder, so scheduled runs find the files
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
LABEL_NAMES = {
    "urgent": "AI/Urgent",
    "needs_reply": "AI/Needs reply",
    "fyi": "AI/FYI",
    "newsletter": "AI/Newsletter",
    "spam": "AI/Suspicious",
}


class Gmail:
    def __init__(self, creds_file=ROOT / "credentials.json", token_file=ROOT / "token.json"):
        creds_file, token_file = Path(creds_file), Path(token_file)
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES) if token_file.exists() else None
        if creds and not creds.valid and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError:
                # Apps in Google's "Testing" mode get tokens that expire after 7 days.
                print("Your Gmail sign-in expired. Signing in again...", flush=True)
                creds = None
        if not creds or not creds.valid:
            if not sys.stdin or not sys.stdin.isatty():
                raise SystemExit("Gmail sign-in needed. Run `python run_gmail.py --dry-run` once by hand to sign in.")
            if not creds_file.exists():
                raise SystemExit(f"credentials.json not found in {ROOT}. See 'Use it on your real Gmail' in README.md.")
            creds = InstalledAppFlow.from_client_secrets_file(str(creds_file), SCOPES).run_local_server(port=0)
            token_file.write_text(creds.to_json(), encoding="utf-8")
        self.api = build("gmail", "v1", credentials=creds).users()
        self._labels = None

    # ---- reading
    def recent(self, days=1, limit=50):
        """Inbox mail from the last `days` days that has no AI/ label yet, newest first.

        Skips mail you sent yourself (so the digest is never triaged).
        """
        query = f"in:inbox newer_than:{days}d -from:me " + " ".join(
            f"-label:{search_name(n)}" for n in LABEL_NAMES.values())
        res = self.api.messages().list(userId="me", q=query, maxResults=limit).execute()
        done = set(self._existing_label_ids().values())
        emails = []
        for m in res.get("messages", []):
            msg = self.api.messages().get(userId="me", id=m["id"], format="full").execute()
            if done.intersection(msg.get("labelIds", [])):
                continue  # backstop: already triaged on an earlier run
            emails.append(parse_message(msg))
        return emails

    # ---- writing
    def label(self, msg_id, category):
        self.api.messages().modify(userId="me", id=msg_id,
                                   body={"addLabelIds": [self._label_id(LABEL_NAMES[category])]}).execute()

    def draft_reply(self, email, text):
        m = EmailMessage()
        m["To"] = email.get("reply_to") or email["from_email"]
        subject = email["subject"]
        m["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}"
        if email.get("message_id"):
            m["In-Reply-To"] = email["message_id"]
            m["References"] = " ".join(f"{email.get('references', '')} {email['message_id']}".split())
        m.set_content(text)
        raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
        self.api.drafts().create(userId="me", body={"message": {"raw": raw, "threadId": email["thread_id"]}}).execute()

    def send_to_self(self, subject, text):
        me = self.api.getProfile(userId="me").execute()["emailAddress"]
        m = EmailMessage()
        m["To"] = me
        m["Subject"] = subject
        m.set_content(text)
        raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
        self.api.messages().send(userId="me", body={"raw": raw}).execute()

    def _existing_label_ids(self):
        if self._labels is None:
            self._labels = {l["name"]: l["id"] for l in self.api.labels().list(userId="me").execute()["labels"]}
        return {n: i for n, i in self._labels.items() if n in LABEL_NAMES.values()}

    def _label_id(self, name):
        self._existing_label_ids()
        if name not in self._labels:
            self._labels[name] = self.api.labels().create(userId="me", body={"name": name}).execute()["id"]
        return self._labels[name]


def search_name(label):
    """How Gmail search spells a label: "AI/Needs reply" becomes ai-needs-reply."""
    return re.sub(r"[/\s]+", "-", label.lower())


# ---- parsing (plain functions so they can be tested without Google)

def parse_message(msg):
    headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
    name, addr = parseaddr(headers.get("from", ""))
    _, reply_to = parseaddr(headers.get("reply-to", ""))
    received = datetime.fromtimestamp(int(msg.get("internalDate", 0)) / 1000, timezone.utc)
    return {
        "id": msg["id"],
        "thread_id": msg.get("threadId"),
        "message_id": headers.get("message-id"),
        "references": headers.get("references", ""),
        "reply_to": reply_to or None,
        "from_name": name or addr or "Unknown sender",
        "from_email": addr,
        "subject": headers.get("subject") or "(no subject)",
        "body": (body_text(msg["payload"]) or html.unescape(msg.get("snippet", "")))[:4000],
        "received_at": received.isoformat(timespec="seconds"),
    }


def body_text(payload):
    """Plain-text body of a message; falls back to HTML with the tags stripped."""
    plain = _find_part(payload, "text/plain")
    if plain:
        return plain.strip()
    rich = _find_part(payload, "text/html")
    if rich:
        rich = re.sub(r"(?is)<(script|style).*?</\1>", " ", rich)
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", rich))).strip()
    return ""


def _find_part(part, mime):
    if part.get("mimeType") == mime and part.get("body", {}).get("data"):
        return _decode(part["body"]["data"], _charset(part))
    for p in part.get("parts", []) or []:
        found = _find_part(p, mime)
        if found:
            return found
    return ""


def _charset(part):
    for h in part.get("headers", []):
        if h["name"].lower() == "content-type":
            match = re.search(r'charset="?([\w-]+)', h["value"], re.I)
            if match:
                return match.group(1)
    return "utf-8"


def _decode(data, charset):
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    try:
        return raw.decode(charset, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")
