"""Ask the live shop assistant the questions in tests/real_user_questions.json, typed the way shoppers type.

Run from the repository root:  python scripts/real_user_eval.py   (add --json for machine-readable output)
It uses the same Assistant that /chat uses (store/knowledge.py), with the shop's own facts and catalogue,
and writes nothing. Every question is scored:
  correct  the answer came from the expected source
  handoff  the assistant said it isn't sure and offered WhatsApp: a safe miss
  wrong    it answered from something else: the failure that matters, since the shopper is misled
Exit code 1 when any answer is wrong, so a change that makes it guess can't land quietly
(tests/test_real_user_questions.py holds the baseline).
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from store.catalog import load_store  # noqa: E402
from store.knowledge import Assistant  # noqa: E402

QUESTIONS = os.path.join(ROOT, "tests", "real_user_questions.json")


def outcome(result):
    """What the assistant actually did, in the same words as 'expect'."""
    if result["handoff"]:
        return "handoff"
    if not result["sources"] and result["confidence"] == 1.0 and result["reply"].startswith("Hello!"):
        return "greeting"
    return ",".join(result["sources"]) or "no-source"


def score(expect, got):
    """expect may list alternatives, "fact:payment|fact:collection"; any one of them is correct."""
    for want in expect.split("|"):
        if got == want or (want != "handoff" and want in got.split(",")):
            return "correct"
    return "handoff" if got == "handoff" else "wrong"


def run(bot=None):
    with open(QUESTIONS, encoding="utf-8") as f:
        questions = json.load(f)["questions"]
    bot = bot or Assistant(load_store(), whatsapp_number="")
    rows = []
    for x in questions:
        got = outcome(bot.answer(x["q"], frame="03_Product" if x.get("page") else "01_Home", product_id=x.get("page")))
        rows.append({**x, "got": got, "result": score(x["expect"], got)})
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    rows = run()
    totals = Counter(r["result"] for r in rows)
    if args.json:
        print(json.dumps({"totals": totals, "rows": rows}, indent=1))
    else:
        for r in rows:
            mark = {"correct": "ok ", "handoff": "-- ", "wrong": "XX "}[r["result"]]
            page = f" [{r['page']}]" if r.get("page") else ""
            print(f"{mark} {(r['q'] + page)[:44]:44} {r['got'][:26]:26} want {r['expect']}")
        by_style = defaultdict(Counter)
        for r in rows:
            by_style[r["style"]][r["result"]] += 1
        print("\nBy style:  correct / handoff / wrong")
        for style, c in sorted(by_style.items()):
            print(f"  {style:16} {c['correct']:3} {c['handoff']:3} {c['wrong']:3}")
        print(f"\n{totals['correct']}/{len(rows)} correct, {totals['handoff']} safe handoffs, {totals['wrong']} wrong answers")
    return 1 if totals["wrong"] else 0


if __name__ == "__main__":
    sys.exit(main())
