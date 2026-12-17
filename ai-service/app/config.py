import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional


class Settings:
    llm_enabled: bool = os.environ.get("LLM_ENABLED", "true").lower() == "true"
    ollama_base_url: str = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model: str = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
    # Unset uses Ollama's automatic GPU selection; 0 forces CPU inference.
    ollama_num_gpu: Optional[int] = int(os.environ["OLLAMA_NUM_GPU"]) if "OLLAMA_NUM_GPU" in os.environ else None
    ollama_timeout_seconds: float = float(os.environ.get("OLLAMA_TIMEOUT_SECONDS", "30"))
    llm_max_tokens: int = int(os.environ.get("LLM_MAX_TOKENS", "60"))

    whisper_model_size: str = os.environ.get("WHISPER_MODEL_SIZE", "tiny")
    whisper_device: str = os.environ.get("WHISPER_DEVICE", "cpu")
    whisper_compute_type: str = os.environ.get("WHISPER_COMPUTE_TYPE", "int8")

    piper_base_url: str = os.environ.get("PIPER_BASE_URL", "http://localhost:5001")
    piper_timeout_seconds: float = float(os.environ.get("PIPER_TIMEOUT_SECONDS", "15"))

    # New feature flags (OFF by default). "1" enables, anything else / unset disables.
    teacher_nlp: bool = os.environ.get("TEACHER_NLP", "0") == "1"
    rag: bool = os.environ.get("RAG", "0") == "1"

    # Path to the teacher-NLP weights JSON (rules are the default source of truth).
    teacher_nlp_weights_path: str = os.environ.get(
        "TEACHER_NLP_WEIGHTS_PATH",
        str(Path(__file__).resolve().parent / "teacher_nlp_weights.json"),
    )


def load_nlp_weights(path: str) -> Dict[str, Any]:
    """Load teacher-NLP intent -> weight overrides from a JSON config file.

    Returns an empty dict if the file is missing or unreadable (weights in code
    stay the source of truth). Never raises.
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        logging.getLogger(__name__).warning("Could not load teacher-NLP weights from %s", path)
    return {}


settings = Settings()
