from dataclasses import dataclass, field
from typing import Optional
from uuid import uuid4


@dataclass
class ExperimentConfig:
    use_outcome_prompt: bool = True
    use_validator: bool = True
    max_retries: int = 1
    seed: Optional[int] = None
    run_id: str = field(default_factory=lambda: str(uuid4()))
    condition: Optional[str] = None

    def __post_init__(self) -> None:
        if self.max_retries not in (0, 1):
            raise ValueError("max_retries must be 0 or 1")

    @property
    def condition_id(self) -> str:
        if self.condition:
            return self.condition
        return "C0" if not self.use_outcome_prompt else "default"
