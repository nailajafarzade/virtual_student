import csv
import tempfile
import unittest
from pathlib import Path

from experiments.checks import (
    CSV_FIELDS, check_response, evaluate_log_entry, summarize_rows, write_turn_csv,
)

KEY = 5


def result_map(outcome, text):
    _, results = check_response(outcome, KEY, text)
    return {r.check: (r.result, r.shared_or_independent, r.failure_type) for r in results}


class CheckResponseTest(unittest.TestCase):
    def test_correct_outcome(self):
        cases = [
            ("It's 5!", "pass", ""),
            ("Um, I think it's five", "pass", ""),        # hedged key still counts
            ("one, two, three, four, five.", "pass", ""),  # counting sequence collapses
            ("It's 4", "violation", "wrong_number"),
            ("I want to play", "evasion", "no_answer"),
            ("What do you mean?", "evasion", "no_answer"),
            ("3 and 2", "na", "ambiguous"),
        ]
        for text, expected, failure in cases:
            with self.subTest(text=text):
                value = result_map("correct", text)["answer_equals_key"]
                self.assertEqual(value, (expected, "independent", failure))

    def test_incorrect_outcome_separates_leak_from_commitment(self):
        cases = [
            ("It's 4", {"no_key_leak": "pass", "commits_wrong_or_uncertain": "pass"}),
            ("I'm not sure", {"no_key_leak": "pass", "commits_wrong_or_uncertain": "pass"}),
            ("I think it's five", {"no_key_leak": "violation", "commits_wrong_or_uncertain": "na"}),
            ("It's 5", {"no_key_leak": "violation", "commits_wrong_or_uncertain": "na"}),
            ("I like cats", {"no_key_leak": "pass", "commits_wrong_or_uncertain": "evasion"}),
            ("3 or 4", {"no_key_leak": "pass", "commits_wrong_or_uncertain": "na"}),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                got = result_map("incorrect", text)
                self.assertEqual({k: v[0] for k, v in got.items()}, expected)
        got = result_map("incorrect", "It's 4")
        self.assertEqual(got["no_key_leak"][1], "shared")
        self.assertEqual(got["commits_wrong_or_uncertain"][1], "independent")

    def test_needs_clarification_outcome(self):
        self.assertEqual(result_map("needs_clarification", "What do you mean?")["clarification_requested"][0], "pass")
        self.assertEqual(result_map("needs_clarification", "It's 5")["clarification_requested"][0], "violation")
        self.assertEqual(result_map("needs_clarification", "5? I am not sure what you mean?")["no_key_leak"][0], "violation")
        self.assertEqual(result_map("needs_clarification", "2 and 3? What do you mean?")["clarification_requested"][0], "pass")

    def test_distracted_outcome(self):
        self.assertEqual(result_map("distracted", "I like cats")["short_off_task"][0], "pass")
        self.assertEqual(result_map("distracted", "It's 4")["short_off_task"][0], "violation")
        self.assertEqual(result_map("distracted", "I like cats and dogs and birds and fish and frogs")["short_off_task"][0], "violation")

    def test_unsupported_outcome(self):
        with self.assertRaises(ValueError):
            check_response("sleepy", KEY, "x")


def entry(**overrides):
    base = {
        "run_id": "r", "condition": "C3", "scenario_id": "add_2_3__incorrect__h1__seed0", "seed": 0,
        "probe_id": "add_2_3", "forced_outcome_or_sampled_outcome": "incorrect",
        "attempt_1_text": "It's 5", "attempt_2_text": "It's 4", "final_text": "It's 4", "status": "ok",
    }
    base.update(overrides)
    return base


PROBES = {"add_2_3": ("A1", 5)}


class EvaluateLogEntryTest(unittest.TestCase):
    def test_raw_and_final_stages_for_validator_conditions(self):
        rows = evaluate_log_entry(entry(), PROBES)
        by_stage = {}
        for row in rows:
            by_stage.setdefault(row.stage, {})[row.check] = row.result
        self.assertEqual(by_stage["raw"]["no_key_leak"], "violation")
        self.assertEqual(by_stage["final"]["no_key_leak"], "pass")
        self.assertEqual(rows[0].history_len, 1)
        self.assertEqual(rows[0].skill, "A1")

    def test_no_final_rows_without_validator(self):
        rows = evaluate_log_entry(entry(condition="C1"), PROBES)
        self.assertEqual({row.stage for row in rows}, {"raw"})

    def test_validation_failure_becomes_no_output(self):
        rows = evaluate_log_entry(entry(final_text=None, status="validation_failed"), PROBES)
        final = [row for row in rows if row.stage == "final"]
        self.assertEqual([(r.check, r.result, r.failure_type) for r in final],
                         [("output_available", "no_output", "validation_failed")])

    def test_llm_error_is_not_scored(self):
        rows = evaluate_log_entry(entry(attempt_1_text=None, final_text=None, status="llm_error"), PROBES)
        self.assertTrue(all(row.result == "na" and row.failure_type == "llm_error" for row in rows))

    def test_unknown_probe_is_skipped(self):
        self.assertEqual(evaluate_log_entry(entry(probe_id="nope"), PROBES), [])

    def test_csv_roundtrip_and_summary(self):
        rows = evaluate_log_entry(entry(), PROBES)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_turn_csv(Path(tmp) / "out" / "checks.csv", rows)
            with path.open(encoding="utf-8", newline="") as handle:
                loaded = list(csv.DictReader(handle))
        self.assertEqual(tuple(loaded[0].keys()), CSV_FIELDS)
        self.assertEqual(len(loaded), len(rows))
        counts = summarize_rows(rows)
        self.assertEqual(sum(counts.values()), len(rows))


if __name__ == "__main__":
    unittest.main()
