"""Teacher-NLP evaluation on dev and test splits.

Deterministic: forces TF-IDF fallback (no Ollama, no LLM calls).
Evaluates analyze_teacher_text on dev and test splits, reporting accuracy,
per-intent precision/recall/F1, confusion matrix (CSV), number-extraction
accuracy, and method usage (rules / tfidf).

Rules and weights may be tuned on DEV only. After that, freeze them and run
TEST once. The SHA256 of teacher_nlp_weights.json is saved in every output.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.teacher_nlp import analyze_teacher_text

BOOST_CORRECT_INTENTS = {"hint", "explanation"}
REDUCE_DISTRACTED_INTENTS = {"encouragement"}
NO_EFFECT_INTENTS = {"question", "wrong_info", "off_topic"}

INTENTS = ["hint", "explanation", "encouragement", "question", "wrong_info", "off_topic"]


def _engine_effect_accuracy(y_true: List[str], y_pred: List[str]) -> Dict[str, float]:
    """Accuracy grouped by engine effect: boost_correct, reduce_distracted, no_effect."""
    groups = {
        "boost_correct": BOOST_CORRECT_INTENTS,
        "reduce_distracted": REDUCE_DISTRACTED_INTENTS,
        "no_effect": NO_EFFECT_INTENTS,
    }
    result: Dict[str, float] = {}
    for group_name, group_intents in groups.items():
        total = sum(1 for t in y_true if t in group_intents)
        if total == 0:
            result[group_name] = 0.0
            continue
        correct = sum(
            1 for t, p in zip(y_true, y_pred) if t in group_intents and p in group_intents
        )
        result[group_name] = round(correct / total, 4)
    return result


def load_messages(path: Path) -> List[Dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def _metrics(y_true: List[str], y_pred: List[str]) -> Tuple[float, Dict[str, Dict[str, float]], List[List[int]]]:
    n = len(y_true)
    correct = sum(1 for t, p in zip(y_true, y_pred) if t == p)
    accuracy = correct / n if n else 0.0

    idx = {i: k for k, i in enumerate(INTENTS)}
    cm = [[0] * len(INTENTS) for _ in INTENTS]
    for t, p in zip(y_true, y_pred):
        cm[idx[t]][idx[p]] += 1

    per_intent: Dict[str, Dict[str, float]] = {}
    for intent in INTENTS:
        i = idx[intent]
        tp = cm[i][i]
        fp = sum(cm[r][i] for r in range(len(INTENTS)) if r != i)
        fn = sum(cm[i][c] for c in range(len(INTENTS)) if c != i)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        per_intent[intent] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "tp": tp,
            "fp": fp,
            "fn": fn,
        }

    return accuracy, per_intent, cm


def evaluate(
    messages: List[Dict[str, Any]],
    split: str,
    out_dir: Path,
    weights_path: Path,
) -> Dict[str, Any]:
    y_true: List[str] = []
    y_pred: List[str] = []
    method_counts: Dict[str, int] = defaultdict(int)
    number_correct = 0
    number_total = 0

    for msg in messages:
        text = msg["text"]
        gold_intent = msg["gold_intent"]
        gold_numbers = msg.get("gold_numbers", [])

        signal = analyze_teacher_text(text)

        y_true.append(gold_intent)
        y_pred.append(signal.intent)
        method_counts[signal.method] += 1

        if gold_numbers:
            number_total += 1
            if signal.numbers_mentioned == gold_numbers:
                number_correct += 1

    accuracy, per_intent, cm = _metrics(y_true, y_pred)
    engine_effect = _engine_effect_accuracy(y_true, y_pred)
    number_accuracy = number_correct / number_total if number_total else 0.0
    weights_sha256 = hashlib.sha256(weights_path.read_bytes()).hexdigest()

    os.makedirs(out_dir, exist_ok=True)

    summary_path = out_dir / f"eval_{split}_summary.txt"
    with open(summary_path, "w", encoding="utf-8") as f:
        f.write(f"Split: {split}\n")
        f.write(f"Messages: {len(messages)}\n")
        f.write(f"Accuracy: {accuracy:.4f}\n")
        f.write(f"Number extraction accuracy: {number_accuracy:.4f} ({number_correct}/{number_total})\n")
        f.write(f"Weights SHA256: {weights_sha256}\n")
        f.write("\nMethod usage:\n")
        for method in sorted(method_counts):
            f.write(f"  {method}: {method_counts[method]}\n")
        f.write("\nEngine-effect accuracy:\n")
        for group_name, acc in engine_effect.items():
            f.write(f"  {group_name}: {acc:.4f}\n")
        f.write("\nPer-intent metrics:\n")
        for intent in INTENTS:
            m = per_intent[intent]
            f.write(
                f"  {intent}: P={m['precision']:.4f} R={m['recall']:.4f} "
                f"F1={m['f1']:.4f} (tp={m['tp']} fp={m['fp']} fn={m['fn']})\n"
            )

    cm_path = out_dir / f"confusion_{split}.csv"
    with open(cm_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["gold\\pred"] + INTENTS)
        for i, gold in enumerate(INTENTS):
            writer.writerow([gold] + cm[i])

    pi_path = out_dir / f"per_intent_{split}.csv"
    with open(pi_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["intent", "precision", "recall", "f1", "tp", "fp", "fn"])
        for intent in INTENTS:
            m = per_intent[intent]
            writer.writerow([intent, m["precision"], m["recall"], m["f1"], m["tp"], m["fp"], m["fn"]])

    return {
        "split": split,
        "messages": len(messages),
        "accuracy": round(accuracy, 4),
        "number_accuracy": round(number_accuracy, 4),
        "number_correct": number_correct,
        "number_total": number_total,
        "method_counts": dict(method_counts),
        "engine_effect": engine_effect,
        "weights_sha256": weights_sha256,
        "per_intent": per_intent,
    }


def main() -> int:
    base = Path(__file__).resolve().parent
    out_dir = base / "out"
    weights_path = Path(__file__).resolve().parents[1] / "app" / "teacher_nlp_weights.json"

    dev = load_messages(base / "teacher_messages_dev.json")
    test = load_messages(base / "teacher_messages_test.json")
    test2 = load_messages(base / "teacher_messages_test2.json")

    dev_result = evaluate(dev, "dev", out_dir, weights_path)
    test_result = evaluate(test, "test", out_dir, weights_path)
    test2_result = evaluate(test2, "test2", out_dir, weights_path)

    report_path = out_dir / "eval_report.txt"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("=" * 60 + "\n")
        f.write("TEACHER-NLP EVALUATION REPORT\n")
        f.write("=" * 60 + "\n\n")
        f.write(f"Weights file: {weights_path}\n")
        f.write(f"Weights SHA256: {dev_result['weights_sha256']}\n\n")

        for label, result in (("DEV", dev_result), ("TEST", test_result), ("TEST2", test2_result)):
            f.write("-" * 40 + "\n")
            f.write(f"{label} SET\n")
            f.write("-" * 40 + "\n")
            f.write(f"Messages: {result['messages']}\n")
            f.write(f"Accuracy: {result['accuracy']:.4f}\n")
            f.write(f"Number extraction: {result['number_correct']}/{result['number_total']} = {result['number_accuracy']:.4f}\n")
            f.write(f"Method usage: {result['method_counts']}\n")
            f.write("\nEngine-effect accuracy:\n")
            for group_name, acc in result["engine_effect"].items():
                f.write(f"  {group_name}: {acc:.4f}\n")
            f.write("\nPer-intent:\n")
            for intent in INTENTS:
                m = result["per_intent"][intent]
                f.write(
                    f"  {intent:14s} P={m['precision']:.4f} R={m['recall']:.4f} "
                    f"F1={m['f1']:.4f} (tp={m['tp']} fp={m['fp']} fn={m['fn']})\n"
                )
            f.write("\n")

    print("=== DEV RESULTS ===")
    print(f"  Messages: {dev_result['messages']}")
    print(f"  Accuracy: {dev_result['accuracy']:.4f}")
    print(f"  Number extraction: {dev_result['number_correct']}/{dev_result['number_total']} = {dev_result['number_accuracy']:.4f}")
    print(f"  Method usage: {dev_result['method_counts']}")
    print(f"  Engine-effect accuracy: {dev_result['engine_effect']}")
    print(f"  Weights SHA256: {dev_result['weights_sha256']}")

    print("\n=== TEST RESULTS ===")
    print(f"  Messages: {test_result['messages']}")
    print(f"  Accuracy: {test_result['accuracy']:.4f}")
    print(f"  Number extraction: {test_result['number_correct']}/{test_result['number_total']} = {test_result['number_accuracy']:.4f}")
    print(f"  Method usage: {test_result['method_counts']}")
    print(f"  Engine-effect accuracy: {test_result['engine_effect']}")
    print(f"  Weights SHA256: {test_result['weights_sha256']}")

    print("\n=== TEST2 RESULTS ===")
    print(f"  Messages: {test2_result['messages']}")
    print(f"  Accuracy: {test2_result['accuracy']:.4f}")
    print(f"  Number extraction: {test2_result['number_correct']}/{test2_result['number_total']} = {test2_result['number_accuracy']:.4f}")
    print(f"  Method usage: {test2_result['method_counts']}")
    print(f"  Engine-effect accuracy: {test2_result['engine_effect']}")
    print(f"  Weights SHA256: {test2_result['weights_sha256']}")

    print(f"\nOutputs written to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())