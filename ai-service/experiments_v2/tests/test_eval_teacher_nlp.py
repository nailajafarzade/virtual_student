"""Fast, deterministic tests for eval_teacher_nlp.py. No Ollama, no LLM calls."""

import json
import math
import os
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from experiments_v2.eval_teacher_nlp import _metrics, evaluate, INTENTS


def _make_messages() -> list:
    return [
        {"text": "Great job!", "gold_intent": "encouragement", "gold_numbers": []},
        {"text": "How many apples?", "gold_intent": "question", "gold_numbers": []},
        {"text": "No, that is wrong.", "gold_intent": "wrong_info", "gold_numbers": []},
        {"text": "The sky is blue.", "gold_intent": "off_topic", "gold_numbers": []},
        {"text": "Here is a hint: try again.", "gold_intent": "hint", "gold_numbers": []},
        {"text": "Because 2 + 2 = 4.", "gold_intent": "explanation", "gold_numbers": [2, 2, 4]},
    ]


def test_metrics_perfect():
    y_true = ["hint", "question", "hint"]
    y_pred = ["hint", "question", "hint"]
    acc, per_intent, cm = _metrics(y_true, y_pred)
    assert acc == 1.0
    # Only intents that appear in the data should have perfect scores
    assert per_intent["hint"]["precision"] == 1.0
    assert per_intent["hint"]["recall"] == 1.0
    assert per_intent["hint"]["f1"] == 1.0
    assert per_intent["question"]["precision"] == 1.0
    assert per_intent["question"]["recall"] == 1.0
    assert per_intent["question"]["f1"] == 1.0


def test_metrics_partial():
    y_true = ["hint", "question", "hint"]
    y_pred = ["question", "question", "hint"]
    acc, per_intent, cm = _metrics(y_true, y_pred)
    assert acc == 2 / 3
    # hint: tp=1, fp=0, fn=1 -> P=1.0, R=0.5, F1=0.666...
    assert per_intent["hint"]["tp"] == 1
    assert per_intent["hint"]["fp"] == 0
    assert per_intent["hint"]["fn"] == 1
    assert math.isclose(per_intent["hint"]["precision"], 1.0)
    assert math.isclose(per_intent["hint"]["recall"], 0.5)


def test_evaluate_runs_and_writes_outputs():
    messages = _make_messages()
    with tempfile.TemporaryDirectory() as tmpdir:
        out_dir = Path(tmpdir)
        weights_path = Path(__file__).resolve().parents[2] / "app" / "teacher_nlp_weights.json"
        result = evaluate(messages, "dev", out_dir, weights_path)

        assert result["split"] == "dev"
        assert result["messages"] == 6
        assert 0.0 <= result["accuracy"] <= 1.0
        assert "weights_sha256" in result
        assert len(result["weights_sha256"]) == 64  # SHA256 hex

        # Output files exist
        assert (out_dir / "eval_dev_summary.txt").exists()
        assert (out_dir / "confusion_dev.csv").exists()
        assert (out_dir / "per_intent_dev.csv").exists()

        # Confusion matrix has correct shape
        cm_text = (out_dir / "confusion_dev.csv").read_text(encoding="utf-8")
        rows = [line for line in cm_text.strip().splitlines() if line]
        assert len(rows) == len(INTENTS) + 1  # header + 6 intents


def test_method_usage_recorded():
    messages = _make_messages()
    with tempfile.TemporaryDirectory() as tmpdir:
        out_dir = Path(tmpdir)
        weights_path = Path(__file__).resolve().parents[2] / "app" / "teacher_nlp_weights.json"
        result = evaluate(messages, "dev", out_dir, weights_path)

        total = sum(result["method_counts"].values())
        assert total == len(messages)
        for method, count in result["method_counts"].items():
            assert method in ("rules", "tfidf")
            assert count >= 0


def test_number_extraction_accuracy():
    messages = [
        {"text": "I see three apples.", "gold_intent": "question", "gold_numbers": [3]},
        {"text": "No numbers here.", "gold_intent": "off_topic", "gold_numbers": []},
        {"text": "There are 5 blocks.", "gold_intent": "question", "gold_numbers": [5]},
    ]
    with tempfile.TemporaryDirectory() as tmpdir:
        out_dir = Path(tmpdir)
        weights_path = Path(__file__).resolve().parents[2] / "app" / "teacher_nlp_weights.json"
        result = evaluate(messages, "dev", out_dir, weights_path)

        # Only messages with non-empty gold_numbers count
        assert result["number_total"] == 2
        assert 0.0 <= result["number_accuracy"] <= 1.0


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
