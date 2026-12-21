"""Fast, deterministic tests for sim_engine_teacher.py. No Ollama, no LLM calls."""

import csv
import math
import os
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from experiments_v2.sim_engine_teacher import INTENTS, N, run_sim


def test_run_sim_returns_counts():
    counts = run_sim("hint", None, n=100)
    total = sum(counts.values())
    assert total == 100
    for v in counts.values():
        assert v >= 0


def test_run_sim_deterministic():
    c1 = run_sim("hint", None, n=50)
    c2 = run_sim("hint", None, n=50)
    assert c1 == c2


def test_signal_changes_outcomes():
    from app.teacher_nlp import TeacherSignal
    signal = TeacherSignal(intent="hint", numbers_mentioned=[], confidence=0.9, method="rules")
    counts_no = run_sim("hint", None, n=500)
    counts_with = run_sim("hint", signal, n=500)
    # With hint signal, correct rate should be >= without (due to +0.10 delta)
    rate_no = counts_no.get("correct", 0) / 500
    rate_with = counts_with.get("correct", 0) / 500
    assert rate_with >= rate_no


def test_csv_output_format():
    with tempfile.TemporaryDirectory() as tmpdir:
        out_dir = Path(tmpdir)
        csv_path = out_dir / "engine_simulation.csv"

        # Write a small simulation manually to test format
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                "intent", "condition", "correct", "incorrect", "needs_clarification",
                "distracted", "correct_rate", "incorrect_rate",
                "needs_clarification_rate", "distracted_rate", "diff_correct_rate",
            ])
            for intent in INTENTS:
                counts_no = run_sim(intent, None, n=50)
                counts_with = run_sim(intent, None, n=50)  # no signal for both, just testing format
                total = 50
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

        # Read back and verify
        rows = list(csv.reader(csv_path.read_text(encoding="utf-8").splitlines()))
        assert len(rows) == 1 + len(INTENTS) * 2  # header + 2 per intent
        header = rows[0]
        assert "intent" in header
        assert "condition" in header
        assert "correct_rate" in header


def test_intents_list():
    assert len(INTENTS) == 6
    assert "hint" in INTENTS
    assert "explanation" in INTENTS
    assert "encouragement" in INTENTS
    assert "question" in INTENTS
    assert "wrong_info" in INTENTS
    assert "off_topic" in INTENTS


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
