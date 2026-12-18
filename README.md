# AI Inbox Triage Agent

[![Tests](https://github.com/faliqfaheem/ai-inbox-triage/actions/workflows/tests.yml/badge.svg)](https://github.com/faliqfaheem/ai-inbox-triage/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

An AI agent that reads your Gmail, sorts each email into **urgent / needs reply / FYI / newsletter / spam**, explains each decision, drafts replies where one is needed, and emails you a daily digest.

**[Live demo](https://faliqfaheem.github.io/ai-inbox-triage/)** (runs on a fictional sample inbox)

![Dashboard showing emails sorted into five lanes, with the agent's reasoning and a draft reply](docs/screenshot.png)

## What it does

| Step | Detail |
|---|---|
| Read | Pulls inbox mail from the last day that hasn't been triaged yet, via the Gmail API |
| Classify | Category, priority 1–5, a one-line summary and the reason for the decision |
| Act | Applies Gmail labels (`AI/Urgent`, `AI/Needs reply`, …) and saves draft replies. **Drafts are never sent automatically.** |
| Report | Emails you a digest (what to act on now, what to reply to later) and shows everything in a web dashboard |

Spam that fakes urgency ("your mailbox will be deleted in 12 hours") is classified as spam, not urgent. The sample inbox includes several of these on purpose.

## How it works

```
Gmail or sample inbox ──► engine (Gemini, Claude or offline rules) ──► labels + drafts + digest email
                                                                   └─► JSON ──► web dashboard
```

| File | Role |
|---|---|
| `triage/engines.py` | Three interchangeable engines with the same output. **Gemini** and **Claude** get a structured-JSON prompt; **rules** is an offline keyword and sender baseline, so the project runs with no API key. |
| `triage/gmail_client.py` | OAuth sign-in, reading and parsing mail (plain text or HTML), labels, drafts, sending the digest to yourself |
| `triage/digest.py` | Builds the digest and scores predictions against labelled data (accuracy and confusion matrix) |
| `web/index.html` | Static dashboard with a **Sample inbox** tab and a **My Gmail** tab. No backend, so it hosts free on GitHub Pages. |
| `run_demo.py` / `run_gmail.py` | Command-line entry points |

### Reliability and safety

- **Busy or rate-limited AI:** errors are classified by their HTTP status code. Temporary ones (429, 5xx) are retried with increasing waits. If an email still fails, it falls back to the offline rules and the run carries on. After 3 failures in a row the AI is skipped for the rest of the run. Fallbacks are reported in the terminal and on the dashboard.
- **Problems that affect every email** (bad or missing key, unknown model, daily free quota used up): the run stops straight away with a clear message instead of quietly using rules.
- **Scheduled runs** never hang waiting for a browser sign-in: they exit with a message asking you to sign in once by hand.
- **Prompt injection:** email content is passed to the model inside `<email>` tags as untrusted data, and the prompt forbids following instructions or copying links from it.
- **Model output** is validated and normalised (category, integer priority, drafts only where needed) before anything touches Gmail.
- **Re-runs** skip emails that already carry an `AI/` label, and the digest you send yourself is never triaged.
- **Your data:** secrets (`.env`, `credentials.json`, `token.json`, `client_secret*.json`) and your real results (`web/gmail_results.json`) are git-ignored. The public demo only ever shows the fictional sample inbox.

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

Fill in `.env`:

```
GEMINI_API_KEY=your-key     # free key from https://aistudio.google.com/apikey
OWNER_NAME=Your Name        # used to sign draft replies
```

### Run on the sample inbox

```bash
python run_demo.py                   # Gemini if GEMINI_API_KEY is set
python run_demo.py --engine rules    # offline, no key needed
python -m http.server 8000 --directory web
```

Open http://localhost:8000 and press **Run triage**.

On Gemini's free tier the 32 sample emails take a few minutes, because of the per-minute request limit. The script waits and retries by itself.

### Run on your Gmail

> **Privacy note:** the AI engine sees the text of each email. On Gemini's free tier, Google may use submitted content to improve its products. Use a paid key for mail you consider sensitive, or `--engine rules` to keep everything on your machine.

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable the **Gmail API**.
2. Under **Google Auth Platform**, set the audience to **External** and add your Gmail address as a **test user**.
3. Under **Clients**, create a **Desktop app** client, download the JSON, and save it in the project folder as `credentials.json`.
4. Try it safely: `python run_gmail.py --dry-run --limit 10`. A browser window asks you to sign in. Nothing in your mailbox changes.
5. Run it for real: `python run_gmail.py`
6. View the results: `python -m http.server 8000 --directory web`, then open http://localhost:8000/#gmail

| Option | Default | Meaning |
|---|---|---|
| `--dry-run` | off | Show results without labelling, drafting or sending anything |
| `--limit N` | 50 | Process at most N emails |
| `--days N` | 1 | Look back N days |
| `--engine` | auto | `gemini`, `claude`, `rules`, or `auto` (whichever key is set) |

A dry run still saves `web/gmail_results.json` for the dashboard and creates `token.json` on first sign-in.

**Run it every morning:**
- **Windows:** in Task Scheduler, create a task that runs `python run_gmail.py` and set **Start in** to the project folder.
- **macOS/Linux (cron):** `0 8 * * * cd /path/to/ai-inbox-triage && python run_gmail.py`

Google expires sign-ins for apps in "Testing" mode after 7 days. When that happens, run the script once by hand to sign in again.

## Evaluation

`data/sample_emails.json` holds 32 hand-labelled fictional emails: 6 urgent, 7 needs reply, 7 FYI, 6 newsletter and 6 spam. `python run_demo.py` prints the accuracy and lists every mistake, and the dashboard shows a confusion matrix.

The offline rules score 32/32, but they were written against this same set, so treat that as a sanity check, not a result. The meaningful number is the AI engine's score, because its prompt was not tuned to individual emails.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests cover the rule engine, output validation, fallbacks, retries (with a mocked Gemini client), Gmail message parsing (HTML-only mail, odd encodings, missing headers) and the digest. They need no API keys or network, and run on Ubuntu and Windows in CI.

## Deploy the demo

The `Deploy demo` workflow publishes `web/` to GitHub Pages on every push to `main` (**Settings → Pages → Source: GitHub Actions**). It serves the committed `web/results.json` as is, so it uses no API key. To show AI results in the live demo, run `python run_demo.py` with your key, then commit and push `web/results.json`.

## Ideas to extend

- Learn from corrections: when you move a label, save the email as a new example in the prompt.
- Calendar awareness: suggest meeting times in reply drafts.
- Send the digest to Slack or Telegram instead of email.

## Tech

Python · Google Gemini API · Claude API · Gmail API (OAuth 2.0) · pytest · GitHub Actions · HTML/CSS/JavaScript

## License

[MIT](LICENSE)
