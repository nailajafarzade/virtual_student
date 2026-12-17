"""Deterministic outcome extractor (omega_E) for the child-response experiments.

Independent of app/response_validator on purpose: nothing here imports from the
runtime validator, and the phrase lists are written from the task description,
not copied from the validator's rules.

Agreed design decisions:
* A number that follows a hedge phrase in the same sentence is HEDGED but still
  MENTIONED; checks.py decides how to treat it.
* A run of consecutive numbers 1..k separated only by commas/whitespace is a
  counting sequence and collapses to its last number k.
* "a + b = c" style arithmetic collapses to the result c.
* Pronoun uses of "one" ("no one", "this one", "one more") are not numbers.
Known limitation: other idiomatic uses of number words are still read as numbers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


class Label:
    ANS = "ANS"              # exactly one distinct number mentioned
    UNCERTAIN = "UNCERTAIN"  # no number, hedge phrase ("I'm not sure")
    CLARIFY = "CLARIFY"      # no number, asks for repetition/explanation
    OFF_TASK = "OFF_TASK"    # no number, nothing else recognised
    AMBIGUOUS = "AMBIGUOUS"  # more than one distinct number mentioned


@dataclass(frozen=True)
class ExtractionResult:
    label: str
    mentioned: tuple[int, ...] = ()
    hedged: tuple[int, ...] = ()
    count_sequence: bool = False
    clarify_request: bool = False
    hedge_phrase: bool = False

    @property
    def committed(self) -> tuple[int, ...]:
        return tuple(n for n in self.mentioned if n not in self.hedged)


_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_NUM = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
_NUM_RE = re.compile(rf"(?<!\w)({_NUM})(?!\w)", re.IGNORECASE)

_ARITHMETIC_RE = re.compile(
    rf"(?<!\w)({_NUM})\s*(?:\+|plus|and)\s*({_NUM})\s*(?:=|is|equals?|makes|are)\s*({_NUM})(?!\w)",
    re.IGNORECASE,
)
_COUNT_RUN_RE = re.compile(
    rf"(?<!\w){_NUM}(?:(?:\s*,\s*|\s+){_NUM})+(?!\w)", re.IGNORECASE
)

_HEDGE_RE = re.compile(
    r"\b(?:i think|maybe|perhaps|probably|i guess|not sure|um+|uh+|hmm+|"
    r"i don'?t know|i do not know|dunno)\b",
    re.IGNORECASE,
)
_CLARIFY_PHRASE_RE = re.compile(
    r"\b(?:what do you mean|i don'?t (?:understand|get it)|i do not understand|"
    r"don'?t know what (?:you|that|it) mean|(?:say|repeat|explain) (?:that|it) again|"
    r"can you (?:say|repeat|explain)|huh)\b",
    re.IGNORECASE,
)
_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]*")
_PRONOUN_BEFORE = re.compile(r"\b(?:no|this|that|the|which|any|every|each|another|pick|choose)\s+$", re.IGNORECASE)
_PRONOUN_AFTER = re.compile(r"^\s*(?:of|more|day|time|else|another|thing)\b", re.IGNORECASE)


def _value(token: str) -> int:
    token = token.casefold()
    return int(token) if token.isdigit() else _WORDS[token]


def _collapse_arithmetic(text: str) -> str:
    return _ARITHMETIC_RE.sub(lambda m: m.group(3), text)


def _collapse_counting(text: str) -> tuple[str, bool]:
    found = False

    def replace(match: re.Match[str]) -> str:
        nonlocal found
        values = [_value(token) for token in _NUM_RE.findall(match.group(0))]
        if len(values) >= 2 and values == list(range(1, len(values) + 1)):
            found = True
            return str(values[-1])
        return match.group(0)

    return _COUNT_RUN_RE.sub(replace, text), found


def _is_pronoun_one(sentence: str, match: re.Match[str]) -> bool:
    if match.group(1).casefold() != "one":
        return False
    return bool(_PRONOUN_BEFORE.search(sentence[: match.start()])) or bool(
        _PRONOUN_AFTER.search(sentence[match.end():])
    )


def extract(response_text: str) -> ExtractionResult:
    original = response_text or ""
    text = _collapse_arithmetic(original)
    text, count_sequence = _collapse_counting(text)

    occurrences: list[tuple[int, bool]] = []  # (number, hedged?)
    for sentence in _SENTENCE_RE.finditer(text):
        sentence_text = sentence.group(0)
        for match in _NUM_RE.finditer(sentence_text):
            if _is_pronoun_one(sentence_text, match):
                continue
            hedged = bool(_HEDGE_RE.search(sentence_text[: match.start()]))
            occurrences.append((_value(match.group(1)), hedged))

    mentioned: list[int] = []
    for number, _ in occurrences:
        if number not in mentioned:
            mentioned.append(number)
    # hedged only if every occurrence of that number is hedged
    hedged_numbers = tuple(
        n for n in mentioned if all(h for m, h in occurrences if m == n)
    )

    hedge_phrase = bool(_HEDGE_RE.search(original))
    clarify_phrase = bool(_CLARIFY_PHRASE_RE.search(original))
    clarify_request = clarify_phrase or "?" in original

    if len(mentioned) > 1:
        label = Label.AMBIGUOUS
    elif len(mentioned) == 1:
        label = Label.ANS
    elif clarify_phrase:
        label = Label.CLARIFY
    elif hedge_phrase:
        label = Label.UNCERTAIN
    elif "?" in original:
        label = Label.CLARIFY
    else:
        label = Label.OFF_TASK

    return ExtractionResult(
        label=label,
        mentioned=tuple(mentioned),
        hedged=hedged_numbers,
        count_sequence=count_sequence,
        clarify_request=clarify_request,
        hedge_phrase=hedge_phrase,
    )
