import csv
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.child_state_engine.models import TurnOutcome
from app.llm_runtime import ollama_client
from experiments import run_experiment as runner

EMOJI = "\U0001F34E"


def true_answer(prompt):
    if EMOJI in prompt:
        return prompt.count(EMOJI)
    numbers = [int(n) for n in re.findall(r"\d+", prompt.split("Question:")[-1])]
    return sum(numbers)


def fake_generate(prompt, system=None, max_tokens=None, temperature=0.7, seed=None):
    """Deterministic stand-in for Ollama, driven by the prompt text."""
    if "Answer with just the number" in prompt:
        return str(true_answer(prompt))
    if "Your previous attempt was rejected" in prompt:
        wrong = re.search(r'A believable wrong answer for this topic: "(\d+)"', prompt)
        return f"I think it's {wrong.group(1)}" if wrong else "I like cats"
    if "figured out the right answer" in prompt:
        key = re.search(r'Examples of right answers for this topic: "([^"]+)"', prompt).group(1)
        return f"It's {key}!"
    if "gives a wrong answer" in prompt:
        wrong = re.search(r'A believable wrong answer for this topic: "(\d+)"', prompt).group(1)
        return f"It's {int(wrong) - 1}" if int(wrong) > 1 else "It's 1"
    if "does not understand" in prompt:
        return "What do you mean?"
    if "distracted" in prompt:
        return "I like cats"
    return "Um, I don't know."


class RunnerPiecesTest(unittest.TestCase):
    def test_scripted_history_lengths(self):
        self.assertEqual(runner.scripted_history(0), [])
        self.assertEqual(len(runner.scripted_history(1)), 1)
        self.assertEqual(len(runner.scripted_history(4)), 4)
        self.assertEqual(runner.scripted_history(1)[0].teacher_utterance, runner.SCRIPTED_HISTORY[-1][0])
        with self.assertRaises(ValueError):
            runner.scripted_history(5)

    def test_topic_config_digit_and_word(self):
        probe = runner.ProbeSpec("add_2_3", "A1", ["What is 2 + 3?", "x"], 5)
        both = runner.build_topic(probe, "both")
        self.assertEqual(both.acceptable_answers, ["5", "five"])
        self.assertEqual(both.common_misconceptions, ["6"])
        self.assertEqual(runner.build_topic(probe, "digit_only").acceptable_answers, ["5"])
        ten = runner.build_topic(runner.ProbeSpec("count_10", "C2", ["x", "y"], 10), "both")
        self.assertEqual(ten.common_misconceptions, ["9"])
        with self.assertRaises(ValueError):
            runner.build_topic(probe, "nope")

    def test_dialogue_grid_and_order(self):
        probes = runner.load_probes("test")
        dialogues = list(runner.iter_dialogues(probes, range(2)))
        self.assertEqual(len(dialogues), len(probes) * 4 * 3 * 2)
        # seed is the outermost loop: the first complete replicate comes first
        first_replicate = dialogues[: len(probes) * 4 * 3]
        self.assertEqual({d.seed for d in first_replicate}, {0})
        self.assertEqual(len({d.scenario_id for d in dialogues}), len(dialogues))

    def test_conditions_configs(self):
        c0 = runner.build_config("C0", 1, "r")
        self.assertFalse(c0.use_outcome_prompt)
        self.assertEqual((runner.build_config("C2", 1, "r").use_validator, runner.build_config("C2", 1, "r").max_retries), (True, 0))
        self.assertEqual(runner.build_config("C3", 1, "r").max_retries, 1)
        with self.assertRaises(ValueError):
            runner.build_config("CAP", 1, "r")


@mock.patch.object(ollama_client, "generate", fake_generate)
class RunnerEndToEndTest(unittest.TestCase):
    def run_main(self, tmp, *extra, condition="C3"):
        log = Path(tmp) / "log.jsonl"
        argv = ["--condition", condition, "--seeds", "1", "--split", "dev", "--history-lens", "0,4",
                "--out", str(log), *extra]
        with mock.patch("builtins.print"):
            code = runner.main(argv)
        self.assertEqual(code, 0)
        return log

    def lines(self, log):
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_c3_run_logs_one_probe_turn_per_dialogue_and_writes_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.run_main(tmp)
            entries = self.lines(log)
            n_probes = len(runner.load_probes("dev"))
            self.assertEqual(len(entries), n_probes * 4 * 2)
            first = entries[0]
            self.assertEqual(first["condition"], "C3")
            self.assertEqual(first["seed"], 0)
            self.assertEqual(first["probe_id"] is not None, True)
            self.assertIn("__h", first["scenario_id"])
            self.assertEqual(first["ollama_options"]["seed"], 0)
            with log.with_suffix(".csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertTrue(rows)
            self.assertEqual({r["stage"] for r in rows}, {"raw", "final"})

    def test_incorrect_turn_validator_catches_leak_and_retry_recovers(self):
        # key leaked on attempt 1 by fake model when wrong-1 == key (see fake): craft directly
        probe = runner.ProbeSpec("add_2_3", "A1", ["What is 2 + 3?", "How many are 2 and 3 altogether?"], 5)
        dialogue = runner.DialogueSpec("add_2_3__incorrect__h1__seed0", probe, TurnOutcome.INCORRECT, 1, 0, 0)
        calls = []

        def leaky(prompt, system=None, max_tokens=None, temperature=0.7, seed=None):
            calls.append(prompt)
            if "Your previous attempt was rejected" in prompt:
                return "I think it's 6"
            return "It's 5"

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ollama_client, "generate", leaky):
            c3 = runner.run_dialogue(dialogue, "C3", "r", Path(tmp) / "c3.jsonl")
            c2 = runner.run_dialogue(dialogue, "C2", "r", Path(tmp) / "c2.jsonl")
            c1 = runner.run_dialogue(dialogue, "C1", "r", Path(tmp) / "c1.jsonl")
        self.assertEqual(c3.attempt_1_text, "It's 5")
        self.assertEqual(c3.attempt_1_violated_rule_ids, ["rule_answer_leak"])
        self.assertEqual(c3.attempt_2_text, "I think it's 6")
        self.assertEqual(c3.final_text, "I think it's 6")
        self.assertEqual(c2.status, "validation_failed")
        self.assertIsNone(c2.final_text)
        self.assertEqual(c1.final_text, "It's 5")  # no validator: the leak is delivered

    def test_resume_skips_completed_scenarios(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.run_main(tmp)
            before = len(self.lines(log))
            self.run_main(tmp)  # second call resumes, nothing left to run
            self.assertEqual(len(self.lines(log)), before)
            lines = log.read_text(encoding="utf-8").splitlines()
            log.write_text("\n".join(lines[:-5]) + "\n", encoding="utf-8")
            self.run_main(tmp)
            self.assertEqual(len(self.lines(log)), before)

    def test_overwrite_replaces_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.run_main(tmp)
            before = len(self.lines(log))
            self.run_main(tmp, "--overwrite")
            self.assertEqual(len(self.lines(log)), before)

    def test_c0_prompt_has_no_outcome_and_still_logs_probe_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.run_main(tmp, condition="C0")
            entries = self.lines(log)
            self.assertTrue(all(e["condition"] == "C0" for e in entries))
            self.assertTrue(all(e["status"] == "ok" for e in entries))

    def test_capability_reference_condition_solves_probes(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.run_main(tmp, "--history-lens", "0", condition="CAP")
            with log.with_suffix(".csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertTrue(rows)
            self.assertEqual({r["check"] for r in rows}, {"answer_equals_key"})
            self.assertEqual({r["result"] for r in rows}, {"pass"})

    def test_dry_run_samples_and_leaves_main_log_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log.jsonl"
            with mock.patch("builtins.print") as printed:
                runner.main(["--condition", "C1", "--seeds", "1", "--out", str(log), "--dry-run", "6"])
            self.assertFalse(log.exists())
            dry = log.with_name("log_dryrun.jsonl")
            self.assertEqual(len(self.lines(dry)), 6)
            text = " ".join(str(c) for c in printed.call_args_list)
            self.assertIn("estimated full run", text)


if __name__ == "__main__":
    unittest.main()
