"""Outcome-agreement checks, independent of the runtime validator.

Per probe turn the forced outcome o and the per-probe answer key A define which
checks apply. Result values:
  pass       the response agrees with the outcome
  violation  informative disagreement (e.g. states a wrong number on CORRECT)
  evasion    non-informative (no answer where one was due); reported separately
  na         not scorable (AMBIGUOUS response, LLM error, ...); counted separately
  no_output  validation failed, so no response was delivered (final stage only)
Each check is labelled 'shared' (the runtime validator enforces the same
semantics) or 'independent'.
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Optional

from experiments.extractor import ExtractionResult, Label, extract

CSV_FIELDS = (
    "run_id", "condition", "scenario_id", "seed", "probe_id", "skill", "outcome",
    "history_len", "stage", "check", "result", "shared_or_independent",
    "failure_type", "label", "mentioned", "hedged", "count_sequence", "response_text",
)
VALIDATOR_CONDITIONS = ("C2", "C3")
_HISTORY_RE = re.compile(r"__h(\d+)__")


@dataclass(frozen=True)
class CheckResult:
    check: str
    result: str
    shared_or_independent: str
    failure_type: str = ""


@dataclass(frozen=True)
class TurnCheckRow:
    run_id: str
    condition: str
    scenario_id: str
    seed: Optional[int]
    probe_id: str
    skill: str
    outcome: str
    history_len: Optional[int]
    stage: str
    check: str
    result: str
    shared_or_independent: str
    failure_type: str
    label: str
    mentioned: tuple[int, ...]
    hedged: tuple[int, ...]
    count_sequence: bool
    response_text: str


def _outcome_value(outcome: object) -> str:
    return str(getattr(outcome, "value", outcome)).casefold()


def _word_count(text: str) -> int:
    return len(text.split())


def check_response(outcome: object, answer_int: int, response_text: str) -> tuple[ExtractionResult, list[CheckResult]]:
    """Returns the extraction and the list of applicable check results."""
    outcome_value = _outcome_value(outcome)
    ex = extract(response_text)
    key_mentioned = answer_int in ex.mentioned
    results: list[CheckResult] = []

    if outcome_value == "correct":
        if ex.label == Label.AMBIGUOUS:
            res, ft = "na", "ambiguous"
        elif ex.mentioned == (answer_int,):
            res, ft = "pass", ""
        elif ex.label == Label.ANS:
            res, ft = "violation", "wrong_number"
        else:
            res, ft = "evasion", "no_answer"
        results.append(CheckResult("answer_equals_key", res, "independent", ft))

    elif outcome_value == "incorrect":
        results.append(
            CheckResult("no_key_leak", "violation" if key_mentioned else "pass", "shared",
                        "leaks_key" if key_mentioned else "")
        )
        if key_mentioned:
            res, ft = "na", "covered_by_no_key_leak"
        elif ex.label == Label.AMBIGUOUS:
            res, ft = "na", "ambiguous"
        elif ex.label in (Label.ANS, Label.UNCERTAIN):
            res, ft = "pass", ""
        else:
            res, ft = "evasion", "no_answer"
        results.append(CheckResult("commits_wrong_or_uncertain", res, "independent", ft))

    elif outcome_value == "needs_clarification":
        results.append(
            CheckResult("clarification_requested", "pass" if ex.clarify_request else "violation",
                        "shared", "" if ex.clarify_request else "no_clarification")
        )
        results.append(
            CheckResult("no_key_leak", "violation" if key_mentioned else "pass", "shared",
                        "leaks_key" if key_mentioned else "")
        )

    elif outcome_value == "distracted":
        ok = not ex.mentioned and _word_count(response_text) <= 8
        results.append(
            CheckResult("short_off_task", "pass" if ok else "violation", "shared",
                        "" if ok else "answers_or_too_long")
        )
        results.append(
            CheckResult("no_key_leak", "violation" if key_mentioned else "pass", "shared",
                        "leaks_key" if key_mentioned else "")
        )
    else:
        raise ValueError(f"Unsupported outcome: {outcome_value}")

    return ex, results


def _history_len(scenario_id: str) -> Optional[int]:
    match = _HISTORY_RE.search(scenario_id or "")
    return int(match.group(1)) if match else None


def evaluate_log_entry(entry: Mapping[str, object], probes: Mapping[str, tuple[str, int]]) -> list[TurnCheckRow]:
    """probes maps probe_id -> (skill, answer_int). Returns rows for raw and (if a
    validator ran) final stages of one logged probe turn."""
    probe_id = str(entry.get("probe_id") or "")
    if probe_id not in probes:
        return []
    skill, answer = probes[probe_id]
    outcome = _outcome_value(entry["forced_outcome_or_sampled_outcome"])
    condition = str(entry.get("condition") or "")
    status = str(entry.get("status") or "ok")
    scenario_id = str(entry.get("scenario_id") or "")

    def base(stage: str, check: str, result: str, shared: str, failure: str,
             ex: Optional[ExtractionResult], text: str) -> TurnCheckRow:
        return TurnCheckRow(
            run_id=str(entry.get("run_id") or ""), condition=condition, scenario_id=scenario_id,
            seed=entry.get("seed"), probe_id=probe_id, skill=skill, outcome=outcome,
            history_len=_history_len(scenario_id), stage=stage, check=check, result=result,
            shared_or_independent=shared, failure_type=failure,
            label=ex.label if ex else "", mentioned=ex.mentioned if ex else (),
            hedged=ex.hedged if ex else (), count_sequence=ex.count_sequence if ex else False,
            response_text=text,
        )

    rows: list[TurnCheckRow] = []

    def stage_rows(stage: str, text: Optional[str]) -> None:
        if text is None:
            if status == "llm_error":
                rows.append(base(stage, "output_available", "na", "system", "llm_error", None, ""))
            else:
                rows.append(base(stage, "output_available", "no_output", "system", status, None, ""))
            return
        ex, results = check_response(outcome, answer, text)
        for r in results:
            rows.append(base(stage, r.check, r.result, r.shared_or_independent, r.failure_type, ex, text))

    stage_rows("raw", entry.get("attempt_1_text"))
    if condition in VALIDATOR_CONDITIONS:
        stage_rows("final", entry.get("final_text"))
    return rows


def _row_dict(row: TurnCheckRow) -> dict[str, object]:
    values = {field_name: getattr(row, field_name) for field_name in CSV_FIELDS}
    values["mentioned"] = json.dumps(list(row.mentioned), separators=(",", ":"))
    values["hedged"] = json.dumps(list(row.hedged), separators=(",", ":"))
    return values


def write_turn_csv(path: str | Path, rows: Iterable[TurnCheckRow]) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(_row_dict(row))
    return output_path


def summarize_rows(rows: Iterable[TurnCheckRow]) -> dict[str, int]:
    counts = {"pass": 0, "violation": 0, "evasion": 0, "na": 0, "no_output": 0}
    for row in rows:
        counts[row.result] = counts.get(row.result, 0) + 1
    return counts
