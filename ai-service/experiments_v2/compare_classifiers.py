#!/usr/bin/env python3
"""Compare teacher-intent classifiers on the pooled experiments_v2 data.

Classifiers evaluated:
  A. analyze_teacher_text  (current rule + embedding baseline; no CV)
  B. kNN over nomic-embed-text embeddings                      (5-fold stratified CV)
  C. llama3.2:3b zero/few-shot, temperature 0, fixed seed      (5-fold stratified CV)
  D. hybrid: strong rules for encouragement/hint/explanation,
     otherwise kNN (B)                                          (5-fold stratified CV)

Data contract:
  * The pool is dev + test + test2 minus the 10 test2 items labelled
    wrong_info (those are false statements, not corrections).
  * All pooled data is development data. The original JSON files are only
    read, never modified.
  * A test item never appears among its own training / few-shot examples.

Ollama contract:
  * Ollama is required (embeddings for B/D, generation for C).
  * Unavailable Ollama -> loud failure; no silent TF-IDF fallback.
  * Invalid LLM labels are counted as errors and reported.

Notes:
  * Classifier A (analyze_teacher_text) was tuned on part of this data, so
    its score is optimistic.

Results are written to experiments_v2/out_compare/.
"""

from __future__ import annotations

import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import requests

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.teacher_nlp import analyze_teacher_text, _rule_based_intent  # noqa: E402

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE = Path(__file__).resolve().parent
DATA_DIR = BASE
OUT_DIR = BASE / "out_compare"

SEED = 42
N_FOLDS = 5
K_NEIGHBORS = 3
FEW_SHOTS_PER_INTENT = 2

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
EMBED_MODEL = "nomic-embed-text"
LLM_MODEL = "llama3.2:3b"
REQUEST_TIMEOUT = 60

INTENTS = ["hint", "explanation", "encouragement", "question", "wrong_info", "off_topic"]

BOOST_CORRECT_INTENTS = {"hint", "explanation"}
REDUCE_DISTRACTED_INTENTS = {"encouragement"}

# ---------------------------------------------------------------------------
# Ollama helpers (fail loudly)
# ---------------------------------------------------------------------------

def _ollama_request(method: str, path: str, payload: Optional[dict] = None) -> requests.Response:
    url = f"{OLLAMA_BASE_URL}{path}"
    try:
        if method == "GET":
            return requests.get(url, timeout=REQUEST_TIMEOUT)
        return requests.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    except requests.exceptions.RequestException as exc:
        raise SystemExit(f"FATAL: Ollama is not reachable at {OLLAMA_BASE_URL}: {exc}")


def ensure_ollama() -> None:
    """Verify Ollama is up and the required models are available; fail loudly."""
    r = _ollama_request("GET", "/api/tags")
    if r.status_code != 200:
        raise SystemExit(
            f"FATAL: Ollama /api/tags returned HTTP {r.status_code}: {r.text[:300]}"
        )
    raw_names = [m["name"] for m in r.json().get("models", [])]
    # Normalise by stripping only the ":latest" default tag so that
    # "nomic-embed-text:latest" satisfies "nomic-embed-text", while
    # meaningful tags like "llama3.2:3b" are preserved.
    base_names = {n.removesuffix(":latest") for n in raw_names}
    missing = [m for m in (EMBED_MODEL, LLM_MODEL) if m not in base_names]
    if missing:
        raise SystemExit(
            f"FATAL: Ollama is missing required model(s): {missing}. "
            f"Available: {sorted(raw_names)}"
        )


def embed_texts(texts: List[str]) -> np.ndarray:
    """Embed a list of texts via Ollama nomic-embed-text. Returns (n, d) array."""
    r = _ollama_request(
        "POST",
        "/api/embed",
        {"model": EMBED_MODEL, "input": texts},
    )
    if r.status_code != 200:
        raise SystemExit(
            f"FATAL: Ollama /api/embed returned HTTP {r.status_code}: {r.text[:300]}"
        )
    data = r.json()
    embeddings = data.get("embeddings")
    if not embeddings:
        raise SystemExit("FATAL: Ollama /api/embed returned no embeddings.")
    return np.asarray(embeddings, dtype=float)


# ---------------------------------------------------------------------------
# Data loading (read-only)
# ---------------------------------------------------------------------------

def load_messages(path: Path) -> List[Dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_pool() -> List[Dict[str, Any]]:
    """Pool dev + test + test2, excluding the 10 test2 wrong_info items.

    Each item is a shallow copy with an added ``_source`` field
    (``"dev"``, ``"test"`` or ``"test2"``). The original JSON files are only
    read, never modified.
    """
    dev = load_messages(DATA_DIR / "teacher_messages_dev.json")
    test = load_messages(DATA_DIR / "teacher_messages_test.json")
    test2 = load_messages(DATA_DIR / "teacher_messages_test2.json")
    test2_usable = [m for m in test2 if m.get("gold_intent") != "wrong_info"]
    pool: List[Dict[str, Any]] = []
    for m in dev:
        item = dict(m)
        item["_source"] = "dev"
        pool.append(item)
    for m in test:
        item = dict(m)
        item["_source"] = "test"
        pool.append(item)
    for m in test2_usable:
        item = dict(m)
        item["_source"] = "test2"
        pool.append(item)
    return pool
# ---------------------------------------------------------------------------
# Stratified k-fold (no sklearn dependency)
# ---------------------------------------------------------------------------

def stratified_folds(labels: List[str], n_folds: int, seed: int) -> List[List[int]]:
    """Return `n_folds` test-index lists, stratified by label, deterministic."""
    rng = random.Random(seed)
    by_label: Dict[str, List[int]] = defaultdict(list)
    for i, label in enumerate(labels):
        by_label[label].append(i)

    folds: List[List[int]] = [[] for _ in range(n_folds)]
    for label in INTENTS:
        indices = list(by_label.get(label, []))
        rng.shuffle(indices)
        n = len(indices)
        base = n // n_folds
        rem = n % n_folds
        start = 0
        for f in range(n_folds):
            size = base + (1 if f < rem else 0)
            folds[f].extend(indices[start:start + size])
            start += size
    return folds


# ---------------------------------------------------------------------------
# Classifier B: kNN over nomic-embed-text embeddings
# ---------------------------------------------------------------------------

def knn_predict(
    train_embeddings: np.ndarray,
    train_labels: List[str],
    test_embedding: np.ndarray,
    k: int = K_NEIGHBORS,
) -> str:
    """Predict one intent by cosine-similarity k-NN over training embeddings."""
    train_norm = train_embeddings / np.linalg.norm(
        train_embeddings, axis=1, keepdims=True
    )
    test_vec = test_embedding / np.linalg.norm(test_embedding)
    sims = train_norm @ test_vec  # (n_train,)

    top_idx = np.argsort(-sims, kind="stable")[:k]
    neighbor_labels = [train_labels[i] for i in top_idx]
    neighbor_sims = [float(sims[i]) for i in top_idx]

    votes = Counter(neighbor_labels)
    max_votes = max(votes.values())
    tied = [lbl for lbl, cnt in votes.items() if cnt == max_votes]
    if len(tied) == 1:
        return tied[0]

    # Tie-break: highest single similarity among neighbours of each tied intent.
    best_sim = -1.0
    best_lbl = tied[0]
    for lbl in tied:
        lbl_sims = [s for l, s in zip(neighbor_labels, neighbor_sims) if l == lbl]
        max_sim = max(lbl_sims)
        if max_sim > best_sim:
            best_sim = max_sim
            best_lbl = lbl
    return best_lbl

# ---------------------------------------------------------------------------
# Classifier C: llama3.2:3b zero/few-shot
# ---------------------------------------------------------------------------

def build_llm_prompt(few_shots: List[Tuple[str, str]], text: str) -> str:
    lines = [
        "You are a teacher-intent classifier. Classify the teacher's utterance",
        "into exactly ONE of these intents: hint, explanation, encouragement,",
        "question, wrong_info, off_topic. Reply with ONLY the intent label.",
        "",
    ]
    for ex_text, ex_label in few_shots:
        lines.append(f"Text: {ex_text}")
        lines.append(f"Intent: {ex_label}")
        lines.append("")
    lines.append(f"Text: {text}")
    lines.append("Intent:")
    return "\n".join(lines)


def parse_llm_label(raw: str) -> Optional[str]:
    """Extract an intent label from the LLM response; None if invalid."""
    raw = raw.strip()
    token = (raw.split()[0] if raw.split() else "").strip(".,:;\"'").lower()
    if token in INTENTS:
        return token
    for intent in INTENTS:
        if re.search(rf"\b{re.escape(intent)}\b", raw.lower()):
            return intent
    return None


def llm_classify(
    text: str, few_shots: List[Tuple[str, str]]
) -> Tuple[Optional[str], float, str, str]:
    """Return (predicted_intent_or_None, latency_seconds, raw_output, prompt)."""
    prompt = build_llm_prompt(few_shots, text)
    payload = {
        "model": LLM_MODEL,
        "prompt": prompt,
        "stream": False,
        "temperature": 0.0,
        "seed": SEED,
    }
    start = time.perf_counter()
    r = _ollama_request("POST", "/api/generate", payload)
    if r.status_code != 200:
        raise SystemExit(
            f"FATAL: Ollama /api/generate returned HTTP {r.status_code}: {r.text[:300]}"
        )
    latency = time.perf_counter() - start
    raw = r.json().get("response", "")
    return parse_llm_label(raw), latency, raw, prompt


# ---------------------------------------------------------------------------
# Few-shot example selection
# ---------------------------------------------------------------------------

def select_few_shots(
    pool: List[Dict[str, Any]], train_idx: List[int], per_intent: int = FEW_SHOTS_PER_INTENT
) -> List[Tuple[str, str]]:
    """Pick up to `per_intent` labelled examples per intent from the train fold."""
    by_intent: Dict[str, List[int]] = defaultdict(list)
    for i in train_idx:
        by_intent[pool[i]["gold_intent"]].append(i)
    shots: List[Tuple[str, str]] = []
    for intent in INTENTS:
        for i in by_intent.get(intent, [])[:per_intent]:
            shots.append((pool[i]["text"], intent))
    return shots

# ---------------------------------------------------------------------------
# Metrics (same conventions as eval_teacher_nlp.py)
# ---------------------------------------------------------------------------

def compute_metrics(
    y_true: List[str],
    y_pred: List[Optional[str]],
    latencies: List[float],
    invalid_count: int = 0,
) -> Dict[str, Any]:
    """Accuracy, per-intent P/R/F1, engine-effect accuracy, mean latency."""
    n = len(y_true)
    tp: Dict[str, int] = defaultdict(int)
    fp: Dict[str, int] = defaultdict(int)
    fn: Dict[str, int] = defaultdict(int)
    correct = 0

    for t, p in zip(y_true, y_pred):
        if p is not None and p == t:
            correct += 1
            tp[t] += 1
        else:
            fn[t] += 1
            if p is not None and p in INTENTS:
                fp[p] += 1

    accuracy = correct / n if n else 0.0

    per_intent: Dict[str, Dict[str, Any]] = {}
    for intent in INTENTS:
        t_p, f_p, f_n = tp[intent], fp[intent], fn[intent]
        precision = t_p / (t_p + f_p) if (t_p + f_p) else 0.0
        recall = t_p / (t_p + f_n) if (t_p + f_n) else 0.0
        f1 = (
            2 * precision * recall / (precision + recall)
            if (precision + recall)
            else 0.0
        )
        per_intent[intent] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "tp": t_p,
            "fp": f_p,
            "fn": f_n,
        }

    def group_accuracy(group_intents: set) -> float:
        total = sum(1 for t in y_true if t in group_intents)
        if total == 0:
            return 0.0
        ok = sum(
            1
            for t, p in zip(y_true, y_pred)
            if t in group_intents and p is not None and p in group_intents
        )
        return round(ok / total, 4)

    engine_effect = {
        "boost_correct": group_accuracy(BOOST_CORRECT_INTENTS),
        "reduce_distracted": group_accuracy(REDUCE_DISTRACTED_INTENTS),
    }

    mean_latency = round(sum(latencies) / len(latencies), 4) if latencies else 0.0

    return {
        "n": n,
        "accuracy": round(accuracy, 4),
        "correct": correct,
        "per_intent": per_intent,
        "engine_effect": engine_effect,
        "mean_latency": mean_latency,
        "invalid_count": invalid_count,
    }


def compute_confusion_matrix(
    y_true: List[str], y_pred: List[Optional[str]]
) -> List[List[int]]:
    """Confusion matrix over INTENTS. Invalid/None predictions are not placed."""
    idx = {i: k for k, i in enumerate(INTENTS)}
    cm = [[0] * len(INTENTS) for _ in INTENTS]
    for t, p in zip(y_true, y_pred):
        if p is not None and p in idx:
            cm[idx[t]][idx[p]] += 1
    return cm


# ---------------------------------------------------------------------------
# Classifier runners
# ---------------------------------------------------------------------------

def run_baseline_A(pool: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A: analyze_teacher_text on the full pool (no CV)."""
    y_true: List[str] = []
    y_pred: List[Optional[str]] = []
    latencies: List[float] = []
    sources: List[str] = []
    for m in pool:
        start = time.perf_counter()
        sig = analyze_teacher_text(m["text"])
        latencies.append(time.perf_counter() - start)
        y_true.append(m["gold_intent"])
        y_pred.append(sig.intent)
        sources.append(m["_source"])
    return {
        "metrics": compute_metrics(y_true, y_pred, latencies),
        "y_true": y_true,
        "y_pred": y_pred,
        "latencies": latencies,
        "sources": sources,
        "invalid_count": 0,
    }


def run_knn_B(
    pool: List[Dict[str, Any]], embeddings: np.ndarray, folds: List[List[int]]
) -> Dict[str, Any]:
    """B: kNN over embeddings, 5-fold stratified CV."""
    n = len(pool)
    all_idx = set(range(n))
    y_true: List[str] = []
    y_pred: List[Optional[str]] = []
    latencies: List[float] = []
    sources: List[str] = []
    for f in range(N_FOLDS):
        test_idx = folds[f]
        train_idx = sorted(all_idx - set(test_idx))
        train_emb = embeddings[train_idx]
        train_labels = [pool[i]["gold_intent"] for i in train_idx]
        for i in test_idx:
            start = time.perf_counter()
            pred = knn_predict(train_emb, train_labels, embeddings[i])
            latencies.append(time.perf_counter() - start)
            y_true.append(pool[i]["gold_intent"])
            y_pred.append(pred)
            sources.append(pool[i]["_source"])
    return {
        "metrics": compute_metrics(y_true, y_pred, latencies),
        "y_true": y_true,
        "y_pred": y_pred,
        "latencies": latencies,
        "sources": sources,
        "invalid_count": 0,
    }


def run_llm_C(
    pool: List[Dict[str, Any]], folds: List[List[int]]
) -> Dict[str, Any]:
    """C: llama3.2:3b few-shot, 5-fold stratified CV.

    Latency is end-to-end per message: prompt construction + Ollama generate call.
    No query embeddings are used or timed.
    """
    n = len(pool)
    all_idx = set(range(n))
    y_true: List[str] = []
    y_pred: List[Optional[str]] = []
    latencies: List[float] = []
    sources: List[str] = []
    raw_outputs: List[str] = []
    prompts: List[str] = []
    wrong_predictions: List[Dict[str, Any]] = []
    invalid_count = 0
    for f in range(N_FOLDS):
        test_idx = folds[f]
        train_idx = sorted(all_idx - set(test_idx))
        few_shots = select_few_shots(pool, train_idx)
        for i in test_idx:
            start = time.perf_counter()
            pred, lat, raw, prompt = llm_classify(pool[i]["text"], few_shots)
            latencies.append(time.perf_counter() - start)
            raw_outputs.append(raw)
            prompts.append(prompt)
            if pred is None:
                invalid_count += 1
            y_true.append(pool[i]["gold_intent"])
            y_pred.append(pred)
            sources.append(pool[i]["_source"])
            if pred != pool[i]["gold_intent"]:
                wrong_predictions.append(
                    {
                        "text": pool[i]["text"],
                        "gold": pool[i]["gold_intent"],
                        "pred": pred,
                        "raw": raw,
                        "prompt": prompt,
                        "source": pool[i]["_source"],
                    }
                )
    return {
        "metrics": compute_metrics(y_true, y_pred, latencies, invalid_count),
        "y_true": y_true,
        "y_pred": y_pred,
        "latencies": latencies,
        "sources": sources,
        "invalid_count": invalid_count,
        "raw_outputs": raw_outputs,
        "prompts": prompts,
        "wrong_predictions": wrong_predictions,
    }


def run_hybrid_D(
    pool: List[Dict[str, Any]], embeddings: np.ndarray, folds: List[List[int]]
) -> Dict[str, Any]:
    """D: strong rules for encouragement/hint/explanation, otherwise kNN (B)."""
    n = len(pool)
    all_idx = set(range(n))
    y_true: List[str] = []
    y_pred: List[Optional[str]] = []
    latencies: List[float] = []
    sources: List[str] = []
    for f in range(N_FOLDS):
        test_idx = folds[f]
        train_idx = sorted(all_idx - set(test_idx))
        train_emb = embeddings[train_idx]
        train_labels = [pool[i]["gold_intent"] for i in train_idx]
        for i in test_idx:
            text = pool[i]["text"]
            start = time.perf_counter()
            rule_intent, _rule_conf = _rule_based_intent(text)
            if rule_intent in ("encouragement", "hint", "explanation"):
                pred: Optional[str] = rule_intent
            else:
                pred = knn_predict(train_emb, train_labels, embeddings[i])
            latencies.append(time.perf_counter() - start)
            y_true.append(pool[i]["gold_intent"])
            y_pred.append(pred)
            sources.append(pool[i]["_source"])
    return {
        "metrics": compute_metrics(y_true, y_pred, latencies),
        "y_true": y_true,
        "y_pred": y_pred,
        "latencies": latencies,
        "sources": sources,
        "invalid_count": 0,
    }


# ---------------------------------------------------------------------------
# Leave-one-source-out evaluation (B, C, D)
# ---------------------------------------------------------------------------

SOURCE_ORDER = ["dev", "test", "test2"]


def source_groups(pool: List[Dict[str, Any]]) -> Dict[str, List[int]]:
    """Return indices of pool items grouped by their ``_source`` field."""
    groups: Dict[str, List[int]] = {s: [] for s in SOURCE_ORDER}
    for i, m in enumerate(pool):
        groups[m["_source"]].append(i)
    return groups


def _run_loso_single(
    pool: List[Dict[str, Any]],
    train_idx: List[int],
    test_idx: List[int],
    classifier: str,
    embeddings: Optional[np.ndarray] = None,
) -> Tuple[List[str], List[Optional[str]], List[float], int]:
    """Run one classifier on one train/test split; return predictions + latencies."""
    y_true: List[str] = []
    y_pred: List[Optional[str]] = []
    latencies: List[float] = []
    invalid_count = 0

    if classifier == "B":
        assert embeddings is not None
        train_emb = embeddings[train_idx]
        train_labels = [pool[i]["gold_intent"] for i in train_idx]
        for i in test_idx:
            start = time.perf_counter()
            pred = knn_predict(train_emb, train_labels, embeddings[i])
            latencies.append(time.perf_counter() - start)
            y_true.append(pool[i]["gold_intent"])
            y_pred.append(pred)

    elif classifier == "C":
        few_shots = select_few_shots(pool, train_idx)
        for i in test_idx:
            start = time.perf_counter()
            pred, lat, _raw, _prompt = llm_classify(pool[i]["text"], few_shots)
            latencies.append(time.perf_counter() - start)
            if pred is None:
                invalid_count += 1
            y_true.append(pool[i]["gold_intent"])
            y_pred.append(pred)

    elif classifier == "D":
        assert embeddings is not None
        train_emb = embeddings[train_idx]
        train_labels = [pool[i]["gold_intent"] for i in train_idx]
        for i in test_idx:
            text = pool[i]["text"]
            start = time.perf_counter()
            rule_intent, _rule_conf = _rule_based_intent(text)
            if rule_intent in ("encouragement", "hint", "explanation"):
                pred: Optional[str] = rule_intent
            else:
                pred = knn_predict(train_emb, train_labels, embeddings[i])
            latencies.append(time.perf_counter() - start)
            y_true.append(pool[i]["gold_intent"])
            y_pred.append(pred)

    else:
        raise ValueError(f"Unknown classifier: {classifier}")

    return y_true, y_pred, latencies, invalid_count


def run_loso(
    pool: List[Dict[str, Any]],
    classifier: str,
    embeddings: Optional[np.ndarray] = None,
) -> Dict[str, Dict[str, Any]]:
    """Leave-one-source-out: train on two sources, test on the third.

    Returns {test_source: metrics_dict}.
    """
    groups = source_groups(pool)
    results: Dict[str, Dict[str, Any]] = {}
    for test_source in SOURCE_ORDER:
        train_sources = [s for s in SOURCE_ORDER if s != test_source]
        train_idx = sorted(i for s in train_sources for i in groups[s])
        test_idx = sorted(groups[test_source])
        y_true, y_pred, latencies, invalid_count = _run_loso_single(
            pool, train_idx, test_idx, classifier, embeddings
        )
        results[test_source] = compute_metrics(y_true, y_pred, latencies, invalid_count)
    return results


def metrics_for_source(
    y_true: List[str],
    y_pred: List[Optional[str]],
    latencies: List[float],
    sources: List[str],
    source: str,
    invalid_count: int = 0,
) -> Optional[Dict[str, Any]]:
    """Compute accuracy/engine-effect metrics for items from one source file."""
    idx = [i for i, s in enumerate(sources) if s == source]
    if not idx:
        return None
    sub_true = [y_true[i] for i in idx]
    sub_pred = [y_pred[i] for i in idx]
    sub_lat = [latencies[i] for i in idx]
    return compute_metrics(sub_true, sub_pred, sub_lat, 0)


def format_confusion_matrix(cm: List[List[int]]) -> str:
    lines = ["      " + " ".join(f"{i:>6s}" for i in INTENTS)]
    for i, gold in enumerate(INTENTS):
        row = " ".join(f"{v:6d}" for v in cm[i])
        lines.append(f"  {gold:14s} {row}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def format_per_intent(metrics: Dict[str, Any]) -> str:
    lines = []
    for intent in INTENTS:
        m = metrics["per_intent"][intent]
        lines.append(
            f"  {intent:14s} P={m['precision']:.4f} R={m['recall']:.4f} "
            f"F1={m['f1']:.4f} (tp={m['tp']} fp={m['fp']} fn={m['fn']})"
        )
    return "\n".join(lines)


def write_report(
    results: Dict[str, Dict[str, Any]],
    pool_sizes: Dict[str, int],
    loso_results: Dict[str, Dict[str, Dict[str, Any]]],
) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = OUT_DIR / "compare_report.txt"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("=" * 72 + "\nTEACHER-INTENT CLASSIFIER COMPARISON REPORT\n" + "=" * 72 + "\n\n")
        f.write(
            f"Pool: dev={pool_sizes['dev']} test={pool_sizes['test']} "
            f"test2*={pool_sizes['test2_usable']} total={pool_sizes['total']}  "
            "*10 test2 wrong_info excluded (not corrections)\n"
        )
        f.write(
            f"Intents: {', '.join(INTENTS)} | CV folds={N_FOLDS} (seed={SEED}) | "
            f"kNN k={K_NEIGHBORS} | LLM={LLM_MODEL} (temp=0, seed={SEED}) | "
            f"embed={EMBED_MODEL}\n\n"
        )
        f.write("NOTES: A was tuned on part of this data (optimistic). D's rules are "
                "fixed/tuned on dev/test; LOSO with dev/test in train may benefit.\n\n")

        for label, key in (
            ("A. analyze_teacher_text (baseline, no CV)", "A"),
            ("B. kNN over nomic-embed-text embeddings (5-fold CV)", "B"),
            ("C. llama3.2:3b few-shot, temp=0, seed=42 (5-fold CV)", "C"),
            ("D. hybrid: rules for encouragement/hint/explanation, else kNN (5-fold CV)", "D"),
        ):
            r = results[key]
            m = r["metrics"]
            f.write("-" * 72 + "\n" + f"{label}\n" + "-" * 72 + "\n")
            f.write(
                f"  Messages={m['n']} acc={m['accuracy']:.4f} ({m['correct']}/{m['n']}) "
                f"lat={m['mean_latency']:.4f}s\n"
            )
            if m["invalid_count"]:
                f.write(f"  Invalid labels={m['invalid_count']} (counted as errors)\n")
            f.write("  Engine-effect (overall): " +
                    ", ".join(f"{g}={a:.4f}" for g, a in m["engine_effect"].items()) + "\n")
            f.write("  Per-source acc / boost / reduce_distracted:\n")
            for source in SOURCE_ORDER:
                sm = metrics_for_source(
                    r["y_true"], r["y_pred"], r["latencies"], r["sources"], source
                )
                if sm is None:
                    f.write(f"    {source}: (no items)\n")
                    continue
                f.write(
                    f"    {source}: n={sm['n']} acc={sm['accuracy']:.4f} "
                    f"boost={sm['engine_effect']['boost_correct']:.4f} "
                    f"redistr={sm['engine_effect']['reduce_distracted']:.4f}\n"
                )
            f.write("  Per-intent P/R/F1 (overall):\n" + format_per_intent(m) + "\n")

            cm = compute_confusion_matrix(r["y_true"], r["y_pred"])
            cm_path = OUT_DIR / f"confusion_{key}.csv"
            with open(cm_path, "w", encoding="utf-8") as cf:
                cf.write(",," + ",".join(INTENTS) + "\n")
                for i, gold in enumerate(INTENTS):
                    cf.write(gold + "," + ",".join(str(v) for v in cm[i]) + "\n")
            f.write(f"  Confusion matrix: {cm_path.name}\n\n")

        f.write("-" * 72 + "\nLEAVE-ONE-SOURCE-OUT (train on two, test on third)\n" + "-" * 72 + "\n")
        for key in ("B", "C", "D"):
            f.write(f"  Classifier {key}:\n")
            for test_source in SOURCE_ORDER:
                m = loso_results[key][test_source]
                f.write(
                    f"    test on {test_source}: n={m['n']} acc={m['accuracy']:.4f} "
                    f"boost={m['engine_effect']['boost_correct']:.4f} "
                    f"redistr={m['engine_effect']['reduce_distracted']:.4f}\n"
                )
        f.write("\n")

    summary = {
        "pool_sizes": pool_sizes,
        "config": {
            "seed": SEED, "n_folds": N_FOLDS, "k_neighbors": K_NEIGHBORS,
            "llm_model": LLM_MODEL, "embed_model": EMBED_MODEL,
        },
        "note": ("A tuned on part of this data (optimistic). D's rules fixed/tuned on dev/test."),
        "results": {},
        "loso_results": loso_results,
    }
    for key in ("A", "B", "C", "D"):
        r = results[key]
        cm = compute_confusion_matrix(r["y_true"], r["y_pred"])
        summary["results"][key] = {
            "overall": r["metrics"],
            "by_source": {
                source: metrics_for_source(
                    r["y_true"], r["y_pred"], r["latencies"], r["sources"], source
                )
                for source in SOURCE_ORDER
            },
            "confusion_matrix": cm,
        }
    with open(OUT_DIR / "compare_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    with open(OUT_DIR / "per_intent.csv", "w", encoding="utf-8") as f:
        f.write("classifier,intent,precision,recall,f1,tp,fp,fn\n")
        for key in ("A", "B", "C", "D"):
            for intent in INTENTS:
                m = results[key]["metrics"]["per_intent"][intent]
                f.write(
                    f"{key},{intent},{m['precision']},{m['recall']},"
                    f"{m['f1']},{m['tp']},{m['fp']},{m['fn']}\n"
                )

    print(f"Outputs written to {OUT_DIR}")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    ensure_ollama()

    pool = load_pool()
    dev = load_messages(DATA_DIR / "teacher_messages_dev.json")
    test = load_messages(DATA_DIR / "teacher_messages_test.json")
    test2 = load_messages(DATA_DIR / "teacher_messages_test2.json")
    test2_usable = [m for m in test2 if m.get("gold_intent") != "wrong_info"]
    pool_sizes = {
        "dev": len(dev),
        "test": len(test),
        "test2_usable": len(test2_usable),
        "total": len(pool),
    }
    print(f"Pool: dev={pool_sizes['dev']} test={pool_sizes['test']} "
          f"test2_usable={pool_sizes['test2_usable']} total={pool_sizes['total']}")

    labels = [m["gold_intent"] for m in pool]
    folds = stratified_folds(labels, N_FOLDS, SEED)
    print(f"Stratified {N_FOLDS}-fold CV prepared (seed={SEED}).")

    results: Dict[str, Dict[str, Any]] = {}

    print("\n[A] Running baseline analyze_teacher_text on full pool ...")
    results["A"] = run_baseline_A(pool)
    print(f"    accuracy={results['A']['metrics']['accuracy']:.4f} "
          f"latency={results['A']['metrics']['mean_latency']:.4f}s")

    print("\n[B] Embedding all pool texts via nomic-embed-text ...")
    embeddings = embed_texts([m["text"] for m in pool])
    print(f"    embeddings shape: {embeddings.shape}")
    print("[B] Running kNN 5-fold CV ...")
    results["B"] = run_knn_B(pool, embeddings, folds)
    print(f"    accuracy={results['B']['metrics']['accuracy']:.4f} "
          f"latency={results['B']['metrics']['mean_latency']:.4f}s")

    print("\n[C] Running llama3.2:3b few-shot 5-fold CV ...")
    results["C"] = run_llm_C(pool, folds)
    print(f"    accuracy={results['C']['metrics']['accuracy']:.4f} "
          f"invalid={results['C']['invalid_count']} "
          f"latency={results['C']['metrics']['mean_latency']:.4f}s")

    print("\n[D] Running hybrid (rules else kNN) 5-fold CV ...")
    results["D"] = run_hybrid_D(pool, embeddings, folds)
    print(f"    accuracy={results['D']['metrics']['accuracy']:.4f} "
          f"latency={results['D']['metrics']['mean_latency']:.4f}s")

    print("\n[LOSO] Leave-one-source-out for B, C, D ...")
    loso_results: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for key, cls_name, emb_needed in (
        ("B", "B", True), ("C", "C", False), ("D", "D", True),
    ):
        emb = embeddings if emb_needed else None
        print(f"    LOSO classifier {cls_name} ...")
        loso_results[key] = run_loso(pool, cls_name, emb)
        for ts in SOURCE_ORDER:
            m = loso_results[key][ts]
            print(
                f"      test on {ts}: acc={m['accuracy']:.4f} "
                f"boost={m['engine_effect']['boost_correct']:.4f} "
                f"redistr={m['engine_effect']['reduce_distracted']:.4f}"
            )

    write_report(results, pool_sizes, loso_results)

    # --- Print C prompt example + 10 wrong predictions with raw output ---
    c = results["C"]
    print("\n" + "=" * 72)
    print("EXAMPLE PROMPT USED FOR CLASSIFIER C (llama3.2:3b few-shot):")
    print("=" * 72)
    if c["prompts"]:
        print(c["prompts"][0])
    else:
        print("(no prompts captured)")

    print("\n" + "=" * 72)
    print("CLASSIFIER C: 10 WRONG PREDICTIONS (with raw model output):")
    print("=" * 72)
    wrong = [w for w in c["wrong_predictions"] if w["pred"] is not None]
    invalid = [w for w in c["wrong_predictions"] if w["pred"] is None]
    shown = 0
    for w in wrong:
        if shown >= 10:
            break
        shown += 1
        print(f"\n  [{shown}] text={w['text']!r}")
        print(f"      gold={w['gold']} pred={w['pred']} source={w['source']}")
        print(f"      raw_output={w['raw']!r}")
    if invalid:
        print(f"\n  ({len(invalid)} additional predictions were invalid/None.)")
    if shown < 10:
        print(f"\n  (only {shown} wrong predictions available; need 10)")
    print("=" * 72)

    print("\n=== SUMMARY ===")
    for key in ("A", "B", "C", "D"):
        m = results[key]["metrics"]
        print(
            f"  {key}: acc={m['accuracy']:.4f} "
            f"boost={m['engine_effect']['boost_correct']:.4f} "
            f"reduce_distracted={m['engine_effect']['reduce_distracted']:.4f} "
            f"lat={m['mean_latency']:.4f}s invalid={m['invalid_count']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

