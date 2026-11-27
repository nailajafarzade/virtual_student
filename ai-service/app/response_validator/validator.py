from dataclasses import dataclass, field
from typing import List

from app.child_state_engine.models import ChildState, TurnOutcome
from app.curriculum.models import CurriculumTopicDTO
from app.response_validator.rules import ALL_RULES


@dataclass
class ValidationResult:
    is_valid: bool
    issues: List[str] = field(default_factory=list)
    violated_rule_ids: List[str] = field(default_factory=list)


def validate_response(text: str, outcome: TurnOutcome, topic: CurriculumTopicDTO, state: ChildState) -> ValidationResult:
    violations = []
    for rule in ALL_RULES:
        issue = rule(text, outcome, topic, state)
        if issue:
            violations.append((rule.__name__, issue))
    return ValidationResult(
        is_valid=len(violations) == 0,
        issues=[issue for _, issue in violations],
        violated_rule_ids=[rule_id for rule_id, _ in violations],
    )