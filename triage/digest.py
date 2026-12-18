"""Build the daily digest and accuracy report from triaged emails."""
from collections import Counter

from .engines import CATEGORIES


def plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def build_digest(items):
    counts = Counter(i["triage"]["category"] for i in items)
    by_priority = sorted(items, key=lambda i: (i["triage"]["priority"], i["received_at"]))
    act_now = [i for i in by_priority if i["triage"]["category"] == "urgent"]
    to_reply = [i for i in by_priority if i["triage"]["category"] == "needs_reply"]

    lines = [f"You have {plural(len(items), 'email')}: {counts['urgent']} urgent, "
             f"{counts['needs_reply']} {'needs' if counts['needs_reply'] == 1 else 'need'} a reply, "
             f"{counts['fyi']} FYI, {plural(counts['newsletter'], 'newsletter')} and {counts['spam']} spam."]
    if act_now:
        lines.append("\nAct now:")
        lines += [f"  - {i['subject']} ({i['from_name']})" for i in act_now]
    if to_reply:
        lines.append("\nReply when you can:")
        lines += [f"  - {i['subject']} ({i['from_name']})" for i in to_reply]

    return {"counts": {c: counts[c] for c in CATEGORIES}, "text": "\n".join(lines)}


def evaluate(items):
    """Compare predicted categories with the 'expected' labels in the sample data."""
    labelled = [i for i in items if i.get("expected")]
    if not labelled:
        return None
    correct = sum(i["triage"]["category"] == i["expected"] for i in labelled)
    confusion = {e: {p: 0 for p in CATEGORIES} for e in CATEGORIES}
    for i in labelled:
        confusion[i["expected"]][i["triage"]["category"]] += 1
    return {
        "total": len(labelled),
        "correct": correct,
        "accuracy": round(correct / len(labelled), 3),
        "confusion": confusion,
        "mistakes": [{"id": i["id"], "subject": i["subject"], "expected": i["expected"],
                      "predicted": i["triage"]["category"]}
                     for i in labelled if i["triage"]["category"] != i["expected"]],
    }
