import hashlib
import logging
import time
from typing import List, Optional, Tuple

from app.child_agent.llm_agent import generate_child_response
from app.child_agent.models import ConversationTurn
from app.child_agent.prompt_builder import build_prompt
from app.child_agent.templated_responses import generate_fallback_response, generate_response_text
from app.child_agent.results import AttemptRecord, ChildTurnResult, TurnFailure
from app.child_state_engine.models import ChildState, TurnOutcome
from app.config import settings
from app.curriculum.models import CurriculumTopicDTO
from app.experiment.config import ExperimentConfig
from app.llm_runtime.ollama_client import LlmGenerationError, LlmUnavailableError, build_options
from app.response_validator.validator import validate_response

logger = logging.getLogger(__name__)


def produce_child_response(
    outcome: TurnOutcome,
    state: ChildState,
    topic: CurriculumTopicDTO,
    teacher_utterance: str,
    history: Optional[List[ConversationTurn]] = None,
    facts: Optional[List[str]] = None,
) -> Tuple[str, bool]:
    """(response_text, validation_passed) qaytarır. validation_passed=False yalnız fallback işlədildikdə."""
    result = produce_child_response_detailed(outcome, state, topic, teacher_utterance, history, facts=facts)
    if result.validation_passed and result.final_text is not None:
        return result.final_text, True
    return generate_fallback_response(outcome), False


def produce_child_response_detailed(
    outcome: TurnOutcome,
    state: ChildState,
    topic: CurriculumTopicDTO,
    teacher_utterance: str,
    history: Optional[List[ConversationTurn]] = None,
    config: Optional[ExperimentConfig] = None,
    facts: Optional[List[str]] = None,
) -> ChildTurnResult:
    experiment_config = config if config is not None else ExperimentConfig()
    started_at = time.perf_counter()
    prompt = build_prompt(
        outcome,
        state,
        topic,
        teacher_utterance,
        history=history,
        config=experiment_config,
        facts=facts,
    )
    prompt_sha256 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    attempts: List[AttemptRecord] = []

    def make_result(
        status: str,
        final_text: Optional[str] = None,
        validation_passed: bool = False,
        failure: Optional[TurnFailure] = None,
    ) -> ChildTurnResult:
        return ChildTurnResult(
            status=status,
            final_text=final_text,
            validation_passed=validation_passed,
            attempts=attempts,
            failure=failure,
            prompt_sha256=prompt_sha256,
            latency_ms=(time.perf_counter() - started_at) * 1000,
            model_name=settings.ollama_model if settings.llm_enabled else None,
            ollama_options=build_options(seed=experiment_config.seed) if settings.llm_enabled else {},
        )

    if not settings.llm_enabled:
        text = generate_response_text(outcome, topic)
        if not experiment_config.use_validator:
            attempts.append(AttemptRecord(text=text))
            return make_result("ok", text, True)
        validation = validate_response(text, outcome, topic, state)
        attempts.append(AttemptRecord(text=text, violated_rule_ids=validation.violated_rule_ids))
        if validation.is_valid:
            return make_result("ok", text, True)
        logger.warning("Template response failed validation (unexpected): %s", validation.issues)
        return make_result(
            "validation_failed",
            failure=TurnFailure(
                status="validation_failed",
                message="Template response failed validation.",
                violated_rule_ids=validation.violated_rule_ids,
            ),
        )

    correction_notes = None
    attempt_limit = 1 + experiment_config.max_retries if experiment_config.use_validator else 1
    for attempt_number in range(attempt_limit):
        try:
            text = generate_child_response(
                outcome,
                state,
                topic,
                teacher_utterance,
                correction_notes,
                history,
                config=experiment_config,
                seed=experiment_config.seed,
                facts=facts,
            )
        except LlmUnavailableError as exc:
            logger.error("LLM unavailable: %s", exc)
            attempts.append(AttemptRecord())
            return make_result(
                "llm_error",
                failure=TurnFailure(status="llm_error", message=str(exc)),
            )
        except LlmGenerationError as exc:
            logger.error("LLM generation error: %s", exc)
            attempts.append(AttemptRecord())
            return make_result(
                "llm_error",
                failure=TurnFailure(status="llm_error", message=str(exc)),
            )

        if not experiment_config.use_validator:
            attempts.append(AttemptRecord(text=text))
            return make_result("ok", text, True)

        validation = validate_response(text, outcome, topic, state)
        attempts.append(AttemptRecord(text=text, violated_rule_ids=validation.violated_rule_ids))
        if validation.is_valid:
            return make_result("ok", text, True)

        if attempt_number < attempt_limit - 1:
            logger.info("LLM response failed validation, retrying with feedback: %s", validation.issues)
            correction_notes = validation.issues
            continue

        logger.warning("LLM response failed validation after retries: %s", validation.issues)
        return make_result(
            "validation_failed",
            failure=TurnFailure(
                status="validation_failed",
                message="LLM response failed validation.",
                violated_rule_ids=validation.violated_rule_ids,
            ),
        )

    return make_result(
        "llm_error",
        failure=TurnFailure(status="llm_error", message="LLM did not produce a response."),
    )