import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.config import settings
from app.child_agent.child_agent import produce_child_response_detailed
from app.child_agent.prompt_builder import build_prompt
from app.child_state_engine.engine import apply_outcome, decide_turn_outcome
from app.child_state_engine.models import ChildState, TurnOutcome
from app.curriculum.models import CurriculumTopicDTO
from app.experiment.config import ExperimentConfig
from app.experiment.turn_log import TurnLogRecord, append_turn_log
from app.llm_runtime.ollama_client import generate
from app.response_validator.validator import validate_response


TOPIC = CurriculumTopicDTO(
    id=2,
    name="Basic Shape Recognition",
    objective="Child can name circle, square, triangle.",
    acceptable_answers=["circle", "square", "triangle"],
    common_misconceptions=["Is it a square? No wait, a triangle has corners too..."],
)


class ExperimentInstrumentationTest(unittest.TestCase):
    def test_same_seed_produces_same_outcome_sequence_over_24_turns(self):
        def outcome_sequence(seed):
            rng = random.Random(seed)
            state = ChildState()
            outcomes = []
            for _ in range(24):
                outcome = decide_turn_outcome(state, TOPIC.id, rng=rng)
                outcomes.append(outcome)
                state = apply_outcome(state, TOPIC.id, outcome, rng=rng)
            return outcomes

        self.assertEqual(outcome_sequence(731), outcome_sequence(731))

    def test_default_config_keeps_previous_prompt_exactly(self):
        prompt = build_prompt(
            TurnOutcome.CORRECT,
            ChildState(),
            TOPIC,
            "Can you name one?",
            config=ExperimentConfig(),
        )
        self.assertEqual(
            prompt,
            'Topic: Basic Shape Recognition — Child can name circle, square, triangle.\n'
            '\nTeacher just said: "Can you name one?"\n\n'
            "The child has figured out the right answer to the teacher's question. "
            "Work out that answer from what the teacher said and have the child "
            "state it, a little hesitantly, the way a young child would.\n"
            "Keep the tone plain and matter-of-fact.\n"
            "If the teacher did not ask a question or give a task (for example a "
            "greeting, praise, or chit-chat), ignore the answer instruction above "
            "and just react briefly and naturally to what the teacher said.\n"
            "If the question is too hard for a 5-to-6-year-old (for example big "
            "numbers, multiplication, reading, or grown-up topics), the child "
            "does not know the answer and says so simply.\n"
            'Examples of right answers for this topic: "circle", "square", "triangle" '
            "— use whichever actually fits the teacher's question.\n\n"
            "Child's response:"
        )

    def test_c0_prompt_contains_no_outcome_or_emotion_hint(self):
        prompt = build_prompt(
            TurnOutcome.CORRECT,
            ChildState(),
            TOPIC,
            "Can you name one?",
            config=ExperimentConfig(use_outcome_prompt=False),
        )
        self.assertEqual(
            prompt,
            'You are a 5-to-6-year-old child.\n\nTeacher just said: "Can you name one?"',
        )
        self.assertNotIn("figured out", prompt)
        self.assertNotIn("tone", prompt)

    def test_seed_is_forwarded_to_ollama_options(self):
        response = mock.Mock(status_code=200)
        response.json.return_value = {"response": "Five."}
        with mock.patch(
            "app.llm_runtime.ollama_client.requests.post", return_value=response
        ) as post:
            generate("How many?", seed=17)

        self.assertEqual(post.call_args.kwargs["json"]["options"]["seed"], 17)

    def test_seed_is_omitted_from_default_ollama_options(self):
        response = mock.Mock(status_code=200)
        response.json.return_value = {"response": "Five."}
        with mock.patch(
            "app.llm_runtime.ollama_client.requests.post", return_value=response
        ) as post:
            generate("How many?")

        self.assertNotIn("seed", post.call_args.kwargs["json"]["options"])

    def test_validator_reports_violated_rule_ids(self):
        result = validate_response("It's a circle", TurnOutcome.INCORRECT, TOPIC, ChildState())

        self.assertFalse(result.is_valid)
        self.assertIn("rule_answer_leak", result.violated_rule_ids)

    def test_answer_leak_exempts_curriculum_misconception_answers(self):
        result = validate_response("It's a square", TurnOutcome.INCORRECT, TOPIC, ChildState())

        self.assertTrue(result.is_valid)
        self.assertNotIn("rule_answer_leak", result.violated_rule_ids)

    def test_jsonl_turn_log_contains_all_required_fields(self):
        record = TurnLogRecord(
            run_id="run-1",
            seed=17,
            condition="C0",
            scenario_id="scenario-1",
            turn=3,
            probe_id="probe-1",
            tutor_message="How many?",
            forced_outcome_or_sampled_outcome="correct",
            emotion_hint=None,
            prompt_sha256="abc123",
            attempt_1_text="Five.",
            attempt_1_violated_rule_ids=[],
            attempt_2_text=None,
            attempt_2_violated_rule_ids=[],
            final_text="Five.",
            status="ok",
            latency_ms=12.5,
            model_name="test-model",
            ollama_options={"seed": 17},
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "turns.jsonl"
            append_turn_log(path, record)
            lines = path.read_text(encoding="utf-8").splitlines()

        self.assertEqual(len(lines), 1)
        self.assertEqual(
            set(json.loads(lines[0])),
            {
                "run_id", "seed", "condition", "scenario_id", "turn", "probe_id",
                "tutor_message", "forced_outcome_or_sampled_outcome", "emotion_hint",
                "prompt_sha256", "attempt_1_text", "attempt_1_violated_rule_ids",
                "attempt_2_text", "attempt_2_violated_rule_ids", "final_text", "status",
                "latency_ms", "model_name", "ollama_options",
            },
        )

    def test_exhausted_validation_returns_structured_failure(self):
        with mock.patch.multiple(settings, llm_enabled=True), mock.patch(
            "app.child_agent.child_agent.generate_child_response", return_value=""
        ):
            result = produce_child_response_detailed(
                TurnOutcome.CORRECT,
                ChildState(),
                TOPIC,
                "How many?",
                config=ExperimentConfig(max_retries=0),
            )

        self.assertEqual(result.status, "validation_failed")
        self.assertIsNotNone(result.failure)
        self.assertEqual(result.attempts[0].violated_rule_ids, ["rule_not_empty"])
        self.assertIsNone(result.final_text)


if __name__ == "__main__":
    unittest.main()
