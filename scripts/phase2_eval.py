"""Score the Phase 2 model (main.py) on held-out questions: tests/phase2_heldout.json.

Needs the Phase 2 packages (tensorflow==2.15.0 tflearn==0.5.0 nltk numpy<2), not the shop's. Run from the
repository root:  python scripts/phase2_eval.py
It asks the model directly and writes nothing: main.get_response would log to market_intelligence.csv.
Use it before replacing the model files: a retrain must give no wrong answers and at least as many correct.
"""
import contextlib
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)  # main.py opens its files by relative path

with contextlib.redirect_stdout(io.StringIO()):
    import main  # loads model.tflearn*; trains first if data_processed.pickle is missing
import numpy as np

PRODUCT = {"name": "Samsung Microwave", "grade": "B"}


def main_():
    with open(os.path.join(ROOT, "tests", "phase2_heldout.json"), encoding="utf-8") as f:
        questions = json.load(f)["questions"]
    correct = wrong = 0
    for x in questions:
        stems = {main.stemmer.stem(w.lower()) for w in main.nltk.word_tokenize(x["q"])}
        probs = main.model.predict([[1 if w in stems else 0 for w in main.words]])[0]
        i = int(np.argmax(probs))
        r = main.answers.answer(x["q"], main.labels[i], float(probs[i]), "03_Product", PRODUCT)
        got = "handoff" if r["handoff"] else r["source"]
        ok = got == x["expect"]
        correct += ok
        wrong += (not ok) and got != "handoff"
        print(f"{'ok ' if ok else 'XX '} {x['q'][:42]:42} {main.labels[i]:16} {probs[i]:.2f}  {got:20} want {x['expect']}")
    print(f"\n{correct}/{len(questions)} correct, {wrong} wrong answers, {len(questions) - correct - wrong} handoffs")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main_())
