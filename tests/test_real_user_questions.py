"""Shoppers type the way they talk. On those questions the assistant may hand off, but it must never answer wrongly.

The questions are in tests/real_user_questions.json and are scored by scripts/real_user_eval.py, which uses the
live /chat assistant. Baseline 2026-12-30: 64 of 80 correct, 16 safe handoffs, 0 wrong.
"""
import importlib.util
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("real_user_eval", ROOT / "scripts" / "real_user_eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

BASELINE_CORRECT = 64  # raise it when a change answers more; never lower it to let a change land


def test_no_real_user_question_gets_a_wrong_answer():
    rows = ev.run()
    wrong = [(r["q"], r["got"], r["expect"]) for r in rows if r["result"] == "wrong"]
    assert wrong == []
    assert Counter(r["result"] for r in rows)["correct"] >= BASELINE_CORRECT


def test_the_set_is_labelled_as_imitation_and_kept_apart_from_training():
    data = json.loads((ROOT / "tests" / "real_user_questions.json").read_text(encoding="utf-8"))
    assert "NOT real shopper messages" in data["_meta"]["provenance"]
    trained = (ROOT / "data" / "basic_ecom.json").read_text(encoding="utf-8").lower()
    leaked = [x["q"] for x in data["questions"] if f'"{x["q"].lower()}"' in trained]
    assert leaked == []
