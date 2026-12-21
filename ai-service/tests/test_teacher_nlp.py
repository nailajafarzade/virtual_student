import random
from unittest import mock

from app.child_state_engine.engine import decide_turn_outcome
from app.child_state_engine.models import ChildState, TurnOutcome
from app.teacher_nlp import (
    TeacherSignal,
    analyze_teacher_text,
    apply_nlp_to_engine,
)

# Force TF-IDF fallback in tests (no Ollama dependency, fully deterministic).
_ollama_patch = mock.patch("app.teacher_nlp._ollama_embedding", return_value=None)
_ollama_patch.start()

# 22 example teacher messages (English) -> expected intent.
TEACHER_MESSAGES = [
    ("That's right, well done!", "encouragement"),
    ("Great job, you got it!", "encouragement"),
    ("Here is a hint: try counting again.", "hint"),
    ("Maybe you could take a look at the first group.", "hint"),
    ("Because five plus three equals eight, the answer is eight.", "explanation"),
    ("Let me show you how it works.", "explanation"),
    ("How many apples do you see?", "question"),
    ("What is two plus two?", "question"),
    ("Can you count to ten?", "question"),
    ("No, that is wrong. Actually it is five.", "wrong_info"),
    ("That's wrong, not quite. Let's try again.", "wrong_info"),
    ("The weather is nice today.", "off_topic"),
    ("Do you like pizza more than math?", "off_topic"),
    ("I see three apples and two oranges.", "question"),
    ("There are five blocks on the table.", "off_topic"),
    ("Look at the number seven.", "hint"),
    ("Excellent work!", "encouragement"),
    ("Way to go!", "encouragement"),
    ("It equals ten.", "explanation"),
    ("Which shape is a circle?", "question"),
    ("Close, almost there.", "wrong_info"),
]

NUMBER_CASES = [
    ("I see three apples and two oranges.", [3, 2]),
    ("There are 5 blocks on the table.", [5]),
    ("Count from 1 to 10 please.", [1, 10]),
    ("No numbers here.", []),
    ("zero one twenty", [0, 1, 20]),
]


def test_extracts_numbers_digits_and_words():
    for text, expected in NUMBER_CASES:
        signal = analyze_teacher_text(text)
        assert signal.numbers_mentioned == expected, f"{text!r}: {signal.numbers_mentioned}"


def test_confidence_in_range():
    for text, _ in TEACHER_MESSAGES:
        signal = analyze_teacher_text(text)
        assert 0.0 <= signal.confidence <= 1.0, text
        assert signal.method in ("rules", "ollama_embedding", "tfidf"), text


def test_classifies_intents():
    # With Ollama unreachable, rules/tfidf must classify the clear cases exactly;
    # every message must still yield a valid signal.
    allowed = {"hint", "explanation", "encouragement", "question", "wrong_info", "off_topic"}
    clear = {
        "That's right, well done!": "encouragement",
        "Great job, you got it!": "encouragement",
        "Here is a hint: try counting again.": "hint",
        "Maybe you could take a look at the first group.": "hint",
        "Because five plus three equals eight, the answer is eight.": "explanation",
        "Let me show you how it works.": "explanation",
        "How many apples do you see?": "question",
        "What is two plus two?": "question",
        "Can you count to ten?": "question",
        "No, that is wrong. Actually it is five.": "wrong_info",
        "That's wrong, not quite. Let's try again.": "wrong_info",
        "It equals ten.": "explanation",
        "Which shape is a circle?": "question",
        "Close, almost there.": "wrong_info",
        "Excellent work!": "encouragement",
        "Way to go!": "encouragement",
    }
    with mock.patch("app.teacher_nlp._ollama_embedding", return_value=None):
        for text, _ in TEACHER_MESSAGES:
            signal = analyze_teacher_text(text)
            assert signal.intent in allowed, text
            assert signal.method != "ollama_embedding", text
        for text, expected in clear.items():
            signal = analyze_teacher_text(text)
            assert signal.intent == expected, f"{text!r}: got {signal.intent}, expected {expected}"


def test_analyze_returns_teacher_signal():
    signal = analyze_teacher_text("How many apples?")
    assert isinstance(signal, TeacherSignal)
    assert signal.intent == "question"
    assert signal.numbers_mentioned == []
    assert 0.0 <= signal.confidence <= 1.0


def test_empty_text():
    signal = analyze_teacher_text("")
    assert signal.intent == "off_topic"
    assert signal.numbers_mentioned == []
    assert signal.confidence == 0.0


def test_engine_flag_off_unchanged_with_seed():
    state = ChildState(attention=0.4, fatigue=0.6, confidence=0.5)
    rng = random.Random(7)
    base = decide_turn_outcome(state, 1, rng=rng)
    rng2 = random.Random(7)
    again = decide_turn_outcome(state, 1, rng=rng2)
    assert base == again


def test_hint_raises_correct_chance():
    state = ChildState(attention=0.5, fatigue=0.1, confidence=0.5)
    signal = TeacherSignal(intent="hint", numbers_mentioned=[], confidence=0.9, method="rules")
    base_outcomes = []
    boosted_outcomes = []
    for seed in range(200):
        rng = random.Random(seed)
        base_outcomes.append(decide_turn_outcome(state, 1, rng=rng))
    for seed in range(200):
        rng = random.Random(seed)
        boosted_outcomes.append(
            decide_turn_outcome(state, 1, rng=rng, teacher_signal=signal)
        )
    base_correct = sum(1 for o in base_outcomes if o == TurnOutcome.CORRECT)
    boosted_correct = sum(1 for o in boosted_outcomes if o == TurnOutcome.CORRECT)
    assert boosted_correct >= base_correct, (base_correct, boosted_correct)


def test_encouragement_lowers_distracted():
    state = ChildState(attention=0.1, fatigue=0.9, confidence=0.5)
    signal = TeacherSignal(intent="encouragement", numbers_mentioned=[], confidence=0.9, method="rules")
    base_distracted = 0
    boosted_distracted = 0
    for seed in range(300):
        rng = random.Random(seed)
        if decide_turn_outcome(state, 1, rng=rng) == TurnOutcome.DISTRACTED:
            base_distracted += 1
    for seed in range(300):
        rng = random.Random(seed)
        if decide_turn_outcome(state, 1, rng=rng, teacher_signal=signal) == TurnOutcome.DISTRACTED:
            boosted_distracted += 1
    assert boosted_distracted <= base_distracted, (base_distracted, boosted_distracted)


def test_wrong_info_and_off_topic_change_nothing():
    state = ChildState(attention=0.5, fatigue=0.1, confidence=0.5)
    for intent in ("wrong_info", "off_topic", "question"):
        signal = TeacherSignal(intent=intent, numbers_mentioned=[], confidence=0.9, method="rules")
        outcomes = []
        for seed in range(100):
            rng = random.Random(seed)
            outcomes.append(decide_turn_outcome(state, 1, rng=rng, teacher_signal=signal))
        baseline = [decide_turn_outcome(state, 1, rng=random.Random(s)) for s in range(100)]
        assert outcomes == baseline, intent


def test_apply_nlp_to_engine_clamps():
    p_c, p_d = apply_nlp_to_engine(
        TeacherSignal(intent="hint", confidence=1.0, method="rules"), 0.98, 0.5
    )
    assert p_c == 1.0
    p_c, p_d = apply_nlp_to_engine(
        TeacherSignal(intent="encouragement", confidence=1.0, method="rules"), 0.5, 0.02
    )
    assert abs(p_d - 0.01) < 1e-9


def test_encouragement_reduces_distracted_regression():
    """Regression test: encouragement must lower distracted rate (tuple-order bug).

    Uses the same state setup as experiments_v2/sim_engine_teacher.py.
    Runs 5000 seeded turns with no signal and 5000 with an encouragement signal
    (same seeds). Asserts the DISTRACTED rate with the signal is > 0 and is
    between 40% and 60% of the no-signal rate.
    """
    state = ChildState(attention=0.5, fatigue=0.1, confidence=0.5)
    signal = TeacherSignal(
        intent="encouragement", numbers_mentioned=[], confidence=0.9, method="rules"
    )
    n = 5000

    base_distracted = 0
    boosted_distracted = 0
    for seed in range(n):
        rng = random.Random(seed)
        if decide_turn_outcome(state, 1, rng=rng) == TurnOutcome.DISTRACTED:
            base_distracted += 1
    for seed in range(n):
        rng = random.Random(seed)
        if decide_turn_outcome(
            state, 1, rng=rng, teacher_signal=signal
        ) == TurnOutcome.DISTRACTED:
            boosted_distracted += 1

    base_rate = base_distracted / n
    boosted_rate = boosted_distracted / n
    assert boosted_rate > 0, f"boosted distracted rate is 0 (base_rate={base_rate})"
    ratio = boosted_rate / base_rate if base_rate > 0 else 0.0
    assert 0.40 <= ratio <= 0.60, (
        f"encouragement distracted ratio {ratio:.3f} not in [0.40, 0.60] "
        f"(base_rate={base_rate:.4f}, boosted_rate={boosted_rate:.4f})"
    )


def test_strong_cues_win_before_question_cues():
    """Strong wrong_info / hint / explanation cues are checked before the
    generic question cues, so a correction or hint is not swallowed by
    ``question`` just because it contains a question word or ends with "?"."""
    with mock.patch("app.teacher_nlp._ollama_embedding", return_value=None):
        assert (
            analyze_teacher_text("No wait, what is the real answer?").intent
            == "wrong_info"
        )
        assert (
            analyze_teacher_text("Because seven minus two equals five, right?").intent
            == "explanation"
        )
        assert (
            analyze_teacher_text("Maybe try counting from the other end, ok?").intent
            == "hint"
        )


def test_trailing_tag_question_does_not_make_it_a_question():
    """A trailing tag question ("..., right?", "..., is it?") does not by
    itself decide the intent."""
    with mock.patch("app.teacher_nlp._ollama_embedding", return_value=None):
        assert analyze_teacher_text("The total is ten, right?").intent != "question"
        assert (
            analyze_teacher_text("The blocks add up to eight, is it?").intent
            != "question"
        )


def test_genuine_questions_still_detected():
    """Genuine questions that open with an interrogative are still questions."""
    with mock.patch("app.teacher_nlp._ollama_embedding", return_value=None):
        assert analyze_teacher_text("How many blocks are in the box?").intent == "question"
        assert analyze_teacher_text("What is seven plus two?").intent == "question"
        assert analyze_teacher_text("Could you show me the total?").intent == "question"


if __name__ == "__main__":
    import unittest
    unittest.main()

