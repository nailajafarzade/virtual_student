"""Engine simulation with and without teacher signals.

Deterministic: fixed seeds, no Ollama, no LLM calls.
For each intent, runs N=10000 seeded turns with and without the teacher signal,
outputting a CSV with outcome counts and rates.
"""

from __future__ import annotations

import csv
import os
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.child_state_engine.engine import decide_turn_outcome
from app.child_state_engine.models import ChildState, TurnOutcome
from app.teacher_nlp import TeacherSignal, load_nlp_weights

NLP_WEIGHTS = load_nlp_weights(Path(__file__).resolve().parents[1] / "app" / "teacher_nlp_weights.json")

INTENTS: List[str] = ["hint", "explanation", "encouragement", "question", "wrong_info", "off_topic"]
N = 10000
TOPIC_ID = 1
BASE_STATE = ChildState(attention=0.5, fatigue=0.1, confidence=0.5)


def make_signal(intent: str) -> TeacherSignal:
    return TeacherSignal(intent=intent, numbers_mentioned=[], confidence=0.9, method="rules")


def run_sim(intent: str, signal: TeacherSignal | None, n: int = N) -> Dict[str, int]:
    counts: Dict[str, int] = defaultdict(int)
    for seed in range(n):
        rng = random.Random(seed)
        outcome = decide_turn_outcome(BASE_STATE, TOPIC_ID, rng=rng, teacher_signal=signal, nlp_weights=NLP_WEIGHTS)
        counts[outcome.value] += 1
    return dict(counts)


def main() -> int:
    base = Path(__file__).resolve().parent
    out_dir = base / "out"
    os.makedirs(out_dir, exist_ok=True)

    csv_path = out_dir / "engine_simulation.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "intent", "condition", "correct", "incorrect", "needs_clarification",
            "distracted", "correct_rate", "incorrect_rate",
            "needs_clarification_rate", "distracted_rate", "diff_correct_rate",
        ])

        for intent in INTENTS:
            signal = make_signal(intent)
            counts_no = run_sim(intent, None)
            counts_with = run_sim(intent, signal)

            total = N
            for condition, counts in (("no_signal", counts_no), ("with_signal", counts_with)):
                c = counts.get("correct", 0)
                ic = counts.get("incorrect", 0)
                nc = counts.get("needs_clarification", 0)
                d = counts.get("distracted", 0)
                writer.writerow([
                    intent, condition, c, ic, nc, d,
                    f"{c / total:.6f}", f"{ic / total:.6f}",
                    f"{nc / total:.6f}", f"{d / total:.6f}", "",
                ])

            diff_correct = (counts_with.get("correct", 0) - counts_no.get("correct", 0)) / total
            writer.writerow([
                intent, "diff_correct_rate", "", "", "", "",
                "", "", "", "", f"{diff_correct:.6f}",
            ])

    print(f"Simulation results written to {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
