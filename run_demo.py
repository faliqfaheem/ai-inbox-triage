"""Demo mode: triage the sample inbox and write web/results.json for the dashboard.

    python run_demo.py                 # Gemini or Claude if a key is in .env, else offline rules
    python run_demo.py --engine rules  # force the offline baseline
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from triage.digest import build_digest, evaluate
from triage.engines import EngineSetupError, engine_label, get_engine, safe_triage

ROOT = Path(__file__).resolve().parent


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    parser = argparse.ArgumentParser(description="Triage the sample inbox and score the result.")
    parser.add_argument("--engine", choices=["auto", "rules", "gemini", "claude"], default="auto")
    args = parser.parse_args()

    try:
        engine = get_engine(args.engine)
        emails = json.loads((ROOT / "data/sample_emails.json").read_text(encoding="utf-8"))
        print(f"Sorting {len(emails)} sample emails with {engine.name}...\n", flush=True)
        items = []
        for n, e in enumerate(emails, 1):
            t = safe_triage(engine, e)
            items.append({**e, "triage": t})
            print(f"[{n:>2}/{len(emails)}] {t['category']:<11} {e['subject'][:60]}", flush=True)
    except EngineSetupError as err:
        sys.exit(f"Error: {err}")
    print()

    report = evaluate(items)
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "engine": engine_label(engine),
        "emails": items,
        "digest": build_digest(items),
        "evaluation": report,
    }
    out = ROOT / "web/results.json"
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    print(result["digest"]["text"])
    if report:
        print(f"\nEngine: {result['engine']}  Accuracy: {report['correct']}/{report['total']} "
              f"({report['accuracy']:.0%})")
        for m in report["mistakes"]:
            print(f"  miss {m['id']}: expected {m['expected']}, got {m['predicted']} - {m['subject']}")
    print(f"\nWrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
