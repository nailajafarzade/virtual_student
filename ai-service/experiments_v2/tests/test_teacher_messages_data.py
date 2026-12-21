"""Fast, deterministic tests for the teacher message datasets.

Checks teacher_messages_test2.json: loads as JSON, has 60 items, exactly 10
messages per intent, and its item keys match the dev split format
(text, gold_intent, gold_numbers). No Ollama, no LLM calls.
"""

import json
from collections import Counter
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1]

EXPECTED_KEYS = {"text", "gold_intent", "gold_numbers"}
INTENTS = ["hint", "explanation", "encouragement", "question", "wrong_info", "off_topic"]


def _load(name: str) -> list:
    with open(DATA_DIR / name, "r", encoding="utf-8") as f:
        return json.load(f)


def test_test2_json_loads():
    messages = _load("teacher_messages_test2.json")
    assert isinstance(messages, list)
    assert all(isinstance(m, dict) for m in messages)


def test_test2_has_60_items():
    messages = _load("teacher_messages_test2.json")
    assert len(messages) == 60


def test_test2_has_10_messages_per_intent():
    messages = _load("teacher_messages_test2.json")
    counts = Counter(m["gold_intent"] for m in messages)
    for intent in INTENTS:
        assert counts[intent] == 10, f"{intent}: expected 10, got {counts.get(intent, 0)}"
    assert sum(counts.values()) == 60


def test_test2_keys_match_dev_format():
    dev = _load("teacher_messages_dev.json")
    test2 = _load("teacher_messages_test2.json")
    for name, messages in (("dev", dev), ("test2", test2)):
        for msg in messages:
            assert set(msg.keys()) == EXPECTED_KEYS, f"{name}: got {sorted(msg.keys())}"