"""Real mode: triage your Gmail inbox.

    python run_gmail.py --dry-run             # show the results, change nothing in Gmail
    python run_gmail.py                       # label emails, save draft replies, email yourself the digest
    python run_gmail.py --dry-run --limit 10  # quick test on 10 emails

Drafts are only saved, never sent. You review and send them yourself.
Results are also saved to web/gmail_results.json (git-ignored) for the dashboard's "My Gmail" tab.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from triage.digest import build_digest
from triage.engines import EngineSetupError, engine_label, get_engine, safe_triage
from triage.gmail_client import Gmail

ROOT = Path(__file__).resolve().parent


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles and Task Scheduler
    parser = argparse.ArgumentParser(description="Triage your Gmail inbox with AI.")
    parser.add_argument("--engine", choices=["auto", "rules", "gemini", "claude"], default="auto")
    parser.add_argument("--dry-run", action="store_true", help="change nothing in Gmail")
    parser.add_argument("--limit", type=int, default=50, help="max emails to process (default 50)")
    parser.add_argument("--days", type=int, default=1, help="look back this many days (default 1)")
    args = parser.parse_args()

    print("1/3 Loading AI engine...", flush=True)
    try:
        engine = get_engine(args.engine)
    except EngineSetupError as err:
        sys.exit(f"Error: {err}")
    print(f"    engine: {engine.name}", flush=True)
    print("2/3 Connecting to Gmail...", flush=True)
    gmail = Gmail()
    print(f"3/3 Reading untriaged emails from the last {args.days} day(s)...", flush=True)
    emails = gmail.recent(days=args.days, limit=args.limit)
    if not emails:
        print("No new emails to triage.")
        return

    print(f"Found {len(emails)} emails. Sorting them with {engine.name}...\n", flush=True)
    items, updated, stopped = [], 0, None
    for e in emails:
        try:
            t = safe_triage(engine, e)
        except EngineSetupError as err:
            stopped = err  # e.g. daily quota used up: still report what was already done
            break
        items.append({**e, "triage": t})
        print(f"[{t['category']:<11}] {e['subject'][:70]}", flush=True)
        if args.dry_run:
            continue
        try:
            # Draft first, label last: a labelled email is skipped on later runs, so a failed draft
            # gets retried. (If only the label fails, the next run may create a second draft.)
            if t.get("draft_reply"):
                gmail.draft_reply(e, t["draft_reply"])
            gmail.label(e["id"], t["category"])
            updated += 1
        except Exception as err:
            print(f"  could not update this email in Gmail ({type(err).__name__}); it will be retried next run",
                  flush=True)

    if stopped:
        print(f"\nStopped early: {stopped}")
    if not items:
        sys.exit(1)

    digest = build_digest(items)
    print("\n" + digest["text"])

    out = ROOT / "web" / "gmail_results.json"  # git-ignored: it holds your real email
    out.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "engine": engine_label(engine),
        "source": "gmail",
        "emails": items,
        "digest": digest,
        "evaluation": None,
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    if not args.dry_run:
        gmail.send_to_self("Your inbox digest", digest["text"])
        print(f"\nUpdated {updated} of {len(items)} emails in Gmail (labels and drafts). Digest sent to you.")
    print("\nSee it in the browser:  python -m http.server 8000 --directory web")
    print("then open  http://localhost:8000/#gmail")
    if stopped:
        sys.exit(1)


if __name__ == "__main__":
    main()
