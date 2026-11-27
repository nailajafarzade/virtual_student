import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class TurnLogRecord:
    run_id: Optional[str] = None
    seed: Optional[int] = None
    condition: Optional[str] = None
    scenario_id: Optional[str] = None
    turn: Optional[int] = None
    probe_id: Optional[str] = None
    tutor_message: Optional[str] = None
    forced_outcome_or_sampled_outcome: Optional[str] = None
    emotion_hint: Optional[str] = None
    prompt_sha256: Optional[str] = None
    attempt_1_text: Optional[str] = None
    attempt_1_violated_rule_ids: List[str] = field(default_factory=list)
    attempt_2_text: Optional[str] = None
    attempt_2_violated_rule_ids: List[str] = field(default_factory=list)
    final_text: Optional[str] = None
    status: str = "ok"
    latency_ms: Optional[float] = None
    model_name: Optional[str] = None
    ollama_options: Dict[str, Any] = field(default_factory=dict)


def append_turn_log(path: str | Path, record: TurnLogRecord) -> None:
    log_path = Path(path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
