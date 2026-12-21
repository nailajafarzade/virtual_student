"""Rule-based NLP for the teacher's utterance.

Public entry point: :func:`analyze_teacher_text`.

Intent categories: hint, explanation, encouragement, question, wrong_info, off_topic.
Numbers are extracted in digits (``5``) and words (``five``).

When the keyword rules are unsure, embedding similarity against short intent
prototypes is used as a fallback (Ollama ``nomic-embed-text`` when reachable,
TF-IDF bag-of-words cosine otherwise). The method used is logged for every call.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.config import load_nlp_weights, settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Keyword rules
# ---------------------------------------------------------------------------

_INTENT_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "encouragement": (
        "good job", "well done", "great job", "nice work", "that's right",
        "you got it", "excellent", "good try", "nice try", "you can do it",
        "great thinking", "well tried", "way to go", "awesome", "fantastic",
        "keep going", "proud of you", "brilliant", "superb",
        "great effort", "super job", "super work", "wonderful",
        "getting better", "keep practicing", "keep it up",
    ),
    "wrong_info": (
        "no", "not", "incorrect", "wrong", "that's wrong", "that is wrong",
        "mistake", "actually", "no wait", "let's try again", "close", "almost there",
    ),
    "hint": (
        "hint", "clue", "try", "think", "consider", "what if", "maybe",
        "perhaps", "could it be", "take a look",
        "look at", "tip", "might be", "a small tip",
    ),
    "explanation": (
        "because", "explain", "means", "that is", "in other words", "let me show",
        "the answer is", "answer is", "it equals", "here is how", "here's how",
        "notice that",
    ),
    "question": (
        "how many", "what", "why", "how", "can you", "do you", "are there",
        "is there", "could you", "would you", "which", "who",
    ),
    "off_topic": (),
}

# Interrogative openers (question words and auxiliary verbs). An utterance is
# only treated as a direct question when it OPENS with one of these (or with
# ``how many``). Question words like ``what``/``how``/``which`` that appear
# mid-sentence inside a statement do NOT by themselves make it a question.
_QUESTION_OPENERS = (
    "what", "why", "how", "which", "who", "where", "when",
    "can", "could", "would", "will", "should", "may", "might",
    "do", "does", "did", "is", "are", "was", "were", "has", "have",
)

# A trailing tag question after a comma, e.g. "..., right?", "..., is it?".
# By itself it must not decide the intent.
_TAG_QUESTION_RE = re.compile(
    r",\s*(?:right|correct|ok|okay|true|is it|aren't they|isn't it|don't you|can you)\s*\?\s*$",
    re.IGNORECASE,
)

_MATH_WORDS = (
    "count", "number", "plus", "minus", "add", "subtract", "total", "sum",
    "times", "multiply", "divide", "equal", "shape", "circle", "square",
    "triangle", "color", "red", "blue", "green", "yellow", "apple", "apples",
    "orange", "oranges", "banana", "bananas", "group", "groups", "block",
    "blocks", "object", "objects",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten",
)

_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
}

_DIGIT_RE = re.compile(r"\d+")
_TOKEN_RE = re.compile(r"\d+|[a-z']+")
_WORD_RE = re.compile(r"[a-z']+")


def _normalize(text: str) -> str:
    return text.strip().lower()


def _phrase_matches(phrase: str, normalized: str) -> bool:
    """Return True if phrase appears as whole word(s) in normalized text.

    Uses regex word boundaries so that e.g. ``no`` does not match inside
    ``know`` or ``notice``, and ``almost`` does not match inside
    ``almost there`` (use the full phrase instead).
    """
    pattern = r"\b" + re.escape(phrase) + r"\b"
    return re.search(pattern, normalized) is not None


def _extract_numbers(text: str) -> List[int]:
    """Numbers in digits and words, in order of appearance in the text."""
    normalized = _normalize(text)
    numbers: List[int] = []
    for match in _TOKEN_RE.finditer(normalized):
        token = match.group()
        if token.isdigit():
            numbers.append(int(token))
        elif token in _NUMBER_WORDS:
            numbers.append(_NUMBER_WORDS[token])
    return numbers


def _starts_with_question_opener(normalized: str) -> bool:
    """True if the normalized sentence opens with an interrogative word/auxiliary.

    Only sentence-initial interrogatives count, so mid-sentence ``what``/``how``/
    ``which`` inside a statement or explanation is not mistaken for a question.
    ``how many`` is treated as a two-word opener.
    """
    tokens = _WORD_RE.findall(normalized)
    if not tokens:
        return False
    first = tokens[0]
    if first in _QUESTION_OPENERS:
        return True
    if len(tokens) >= 2 and tokens[0] == "how" and tokens[1] == "many":
        return True
    return False


def _rule_based_intent(text: str) -> Tuple[Optional[str], float]:
    """Return (intent, confidence) from keyword rules, or (None, 0.0) if unsure."""
    normalized = _normalize(text)
    stripped = text.strip()
    words = set(_WORD_RE.findall(normalized))
    has_lesson_words = (
        any(_phrase_matches(mw, normalized) for mw in _MATH_WORDS)
        or bool(_DIGIT_RE.search(normalized))
    )

    # Strong phrase match takes precedence (encouragement, wrong_info, hint,
    # explanation — original dict order, minus question/off_topic). These are
    # checked before any generic question cue so that a correction, explanation
    # or hint is not swallowed by the question bucket just because it contains
    # a question word or ends with "?".
    for intent in ("encouragement", "wrong_info", "hint", "explanation"):
        phrases = _INTENT_KEYWORDS[intent]
        if any(_phrase_matches(phrase, normalized) for phrase in phrases):
            return intent, 0.9

    # If there are no lesson words (numbers, count, add, plus, minus, how many,
    # shape, color, etc.), the message is off_topic even if it contains "?".
    if words and not has_lesson_words:
        return "off_topic", 0.85

    # A genuine direct question: opens with an interrogative word/auxiliary and
    # ends with "?". A trailing tag question ("..., right?", "..., is it?") does
    # not by itself decide the intent, and question words (what/how/which) that
    # appear mid-sentence inside a statement do not make it a question.
    if (
        stripped.endswith("?")
        and not _TAG_QUESTION_RE.search(stripped)
        and _starts_with_question_opener(normalized)
    ):
        return "question", 0.85

    return None, 0.0


_INTENT_PROTOTYPES: Dict[str, str] = {
    "hint": "here is a hint think about it try this maybe you could",
    "explanation": "this means because the answer is let me show you how it works",
    "encouragement": "good job well done great work you can do it excellent",
    "question": "how many what why how can you do you are there",
    "wrong_info": "no that is wrong incorrect mistake actually not quite",
    "off_topic": "the weather today is nice do you like pizza",
}


def _tokenize(text: str) -> List[str]:
    return [w for w in _WORD_RE.findall(_normalize(text)) if w]


def _tfidf_cosine_similarity(text: str, prototype: str) -> float:
    """Simple TF-IDF cosine similarity between two short strings."""
    text_tokens = _tokenize(text)
    proto_tokens = _tokenize(prototype)
    if not text_tokens or not proto_tokens:
        return 0.0

    vocab = set(text_tokens) | set(proto_tokens)
    df = {term: int(term in text_tokens) + int(term in proto_tokens) for term in vocab}
    n_docs = 2

    def vector(tokens: List[str]) -> Dict[str, float]:
        counts: Dict[str, int] = {}
        for term in tokens:
            counts[term] = counts.get(term, 0) + 1
        vec: Dict[str, float] = {}
        for term, count in counts.items():
            tf = count / len(tokens)
            idf = math.log(n_docs / df[term]) + 1.0
            vec[term] = tf * idf
        return vec

    v1 = vector(text_tokens)
    v2 = vector(proto_tokens)
    dot = sum(v1.get(t, 0.0) * v2.get(t, 0.0) for t in set(v1) | set(v2))
    norm1 = math.sqrt(sum(v * v for v in v1.values()))
    norm2 = math.sqrt(sum(v * v for v in v2.values()))
    if norm1 == 0.0 or norm2 == 0.0:
        return 0.0
    return dot / (norm1 * norm2)


_PROTOTYPE_EMBEDDING_CACHE: Dict[str, List[float]] = {}


def _ollama_embedding(text: str) -> Optional[List[float]]:
    """Embed via Ollama /api/embed (nomic-embed-text). None if unavailable."""
    try:
        response = requests.post(
            f"{settings.ollama_base_url}/api/embed",
            json={"model": "nomic-embed-text", "input": text},
            timeout=settings.ollama_timeout_seconds,
        )
        if response.status_code != 200:
            return None
        data = response.json()
        embeddings = data.get("embeddings")
        if not embeddings:
            return None
        return [float(x) for x in embeddings[0]]
    except requests.exceptions.RequestException:
        return None


def _ollama_embedding_cached(text: str) -> Optional[List[float]]:
    """Cached wrapper for prototype embeddings only (prototypes are fixed strings)."""
    if text in _PROTOTYPE_EMBEDDING_CACHE:
        return _PROTOTYPE_EMBEDDING_CACHE[text]
    emb = _ollama_embedding(text)
    if emb is not None:
        _PROTOTYPE_EMBEDDING_CACHE[text] = emb
    return emb


def _cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _embedding_fallback_intent(text: str) -> Tuple[str, float, str]:
    """Embedding-based fallback. Returns (intent, confidence, method)."""
    text_emb = _ollama_embedding(text)
    method = "ollama_embedding" if text_emb is not None else "tfidf"

    best_intent: Optional[str] = None
    best_score = -1.0
    for intent, prototype in _INTENT_PROTOTYPES.items():
        if method == "ollama_embedding" and text_emb is not None:
            proto_emb = _ollama_embedding_cached(prototype)
            if proto_emb is None:
                continue
            score = _cosine(text_emb, proto_emb)
        else:
            score = _tfidf_cosine_similarity(text, prototype)
        if score > best_score:
            best_score = score
            best_intent = intent

    if best_intent is None:
        best_intent = "off_topic"
        best_score = 0.0

    confidence = min(max(best_score, 0.0), 1.0)
    return best_intent, confidence, method


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@dataclass
class TeacherSignal:
    intent: str
    numbers_mentioned: List[int] = field(default_factory=list)
    confidence: float = 0.0
    method: str = "rules"  # rules | ollama_embedding | tfidf


def analyze_teacher_text(text: str) -> TeacherSignal:
    """Analyze the teacher's utterance.

    Returns a :class:`TeacherSignal` with intent, numbers mentioned (digits and
    words), confidence (0-1), and the method used (rules / ollama_embedding /
    tfidf). The result is logged.
    """
    if not text or not text.strip():
        signal = TeacherSignal(intent="off_topic", numbers_mentioned=[], confidence=0.0, method="rules")
        logger.info("teacher_nlp signal=%s", signal)
        return signal

    rule_intent, rule_conf = _rule_based_intent(text)
    numbers = _extract_numbers(text)

    if rule_intent is not None and rule_conf >= 0.8:
        signal = TeacherSignal(
            intent=rule_intent,
            numbers_mentioned=numbers,
            confidence=rule_conf,
            method="rules",
        )
    else:
        intent, conf, method = _embedding_fallback_intent(text)
        # Blend rule confidence when rules had a weak opinion on the same intent.
        if rule_intent == intent and rule_conf > 0:
            conf = max(conf, rule_conf + 0.05)
        signal = TeacherSignal(
            intent=intent,
            numbers_mentioned=numbers,
            confidence=round(conf, 3),
            method=method,
        )

    logger.info(
        "teacher_nlp intent=%s numbers=%s confidence=%s method=%s text=%r",
        signal.intent, signal.numbers_mentioned, signal.confidence, signal.method, text,
    )
    return signal


def apply_nlp_to_engine(
    signal: TeacherSignal,
    p_correct: float,
    p_distracted: float,
    weights: Optional[Dict[str, Any]] = None,
) -> Tuple[float, float]:
    """Adjust engine probabilities from a teacher signal (TEACHER_NLP=1 only).

    hint / explanation -> raise p_correct.
    encouragement -> lower p_distracted.
    question / wrong_info / off_topic -> no change.

    Returns (p_correct, p_distracted), clamped to [0, 1].
    """
    if weights is None:
        weights = load_nlp_weights(settings.teacher_nlp_weights_path)
    intent_weights = weights.get("intent_weights", {})
    entry = intent_weights.get(signal.intent, {})

    new_p_correct = p_correct
    new_p_distracted = p_distracted

    if signal.intent in ("hint", "explanation"):
        delta = entry.get("correct_delta", 0.0)
        if isinstance(delta, (int, float)):
            new_p_correct = min(1.0, max(0.0, p_correct + float(delta)))
    elif signal.intent == "encouragement":
        multiplier = entry.get("distracted_multiplier", None)
        if multiplier is not None and isinstance(multiplier, (int, float)):
            new_p_distracted = min(1.0, max(0.0, p_distracted * float(multiplier)))
        else:
            delta = entry.get("distracted_delta", 0.0)
            if isinstance(delta, (int, float)):
                new_p_distracted = min(1.0, max(0.0, p_distracted + float(delta)))

    logger.info(
        "teacher_nlp applied intent=%s p_correct=%s p_distracted=%s",
        signal.intent, new_p_correct, new_p_distracted,
    )
    return new_p_correct, new_p_distracted