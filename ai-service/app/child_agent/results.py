from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class AttemptRecord:
    text: Optional[str] = None
    violated_rule_ids: List[str] = field(default_factory=list)


@dataclass
class TurnFailure:
    status: str
    message: str
    violated_rule_ids: List[str] = field(default_factory=list)


@dataclass
class ChildTurnResult:
    status: str
    final_text: Optional[str] = None
    validation_passed: bool = False
    attempts: List[AttemptRecord] = field(default_factory=list)
    failure: Optional[TurnFailure] = None
    prompt_sha256: str = ""
    latency_ms: float = 0.0
    model_name: Optional[str] = None
    ollama_options: Dict[str, object] = field(default_factory=dict)
