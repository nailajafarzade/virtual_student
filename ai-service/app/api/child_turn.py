import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException

from app.child_agent.child_agent import produce_child_response
from app.child_agent.models import ConversationTurn
from app.child_state_engine.engine import apply_outcome, decide_turn_outcome
from app.child_state_engine.models import ChildState, TurnOutcome
from app.common.camel_model import CamelModel
from app.curriculum.models import CurriculumTopicDTO
from app.config import settings
from app.teacher_nlp import analyze_teacher_text
from app.rag import KnowledgeBase

logger = logging.getLogger(__name__)

router = APIRouter()


class ChildTurnRequest(CamelModel):
    session_id: int
    turn_sequence_no: int
    teacher_utterance: str
    curriculum_topic: CurriculumTopicDTO
    current_state: Optional[ChildState] = None
    # Əvvəlki növbələr (köhnədən yeniyə). Göndərilməsə, kontekstsiz işləyir.
    recent_turns: List[ConversationTurn] = []


class ChildTurnResponse(CamelModel):
    child_response_text: str
    outcome: TurnOutcome
    updated_state: ChildState
    validation_passed: bool


_knowledge_base: Optional[KnowledgeBase] = None


def _get_knowledge_base() -> KnowledgeBase:
    """Build the KnowledgeBase once and reuse it across requests."""
    global _knowledge_base
    if _knowledge_base is None:
        kb = KnowledgeBase.from_dir()
        kb.embed_once()
        _knowledge_base = kb
    return _knowledge_base


def reset_knowledge_base_cache() -> None:
    """Drop the cached KnowledgeBase so it is rebuilt on the next request (for tests)."""
    global _knowledge_base
    _knowledge_base = None


@router.post("/internal/child-turn", response_model=ChildTurnResponse, response_model_by_alias=True)
def child_turn(request: ChildTurnRequest) -> ChildTurnResponse:
    if not settings.llm_enabled:
        raise HTTPException(status_code=503, detail="AI responses are disabled. Enable the LLM service to continue.")
    current_state = request.current_state or ChildState()
    topic = request.curriculum_topic

    teacher_signal = None
    if settings.teacher_nlp:
        teacher_signal = analyze_teacher_text(request.teacher_utterance)
        logger.info(
            "teacher_nlp applied session=%s turn=%s intent=%s confidence=%s",
            request.session_id, request.turn_sequence_no,
            teacher_signal.intent, teacher_signal.confidence,
        )

    facts: Optional[List[str]] = None
    if settings.rag:
        kb = _get_knowledge_base()
        query = f"{topic.name} {request.teacher_utterance}"
        retrieved = kb.retrieve(query, top_k=2)
        facts = [chunk.text for chunk, _, _ in retrieved]
        logger.info(
            "rag applied session=%s turn=%s chunk_ids=%s",
            request.session_id, request.turn_sequence_no,
            [chunk.id for chunk, _, _ in retrieved],
        )

    outcome = decide_turn_outcome(
        current_state, topic.id,
        teacher_signal=teacher_signal,
    )
    updated_state = apply_outcome(current_state, topic.id, outcome)

    response_text, validation_passed = produce_child_response(
        outcome, updated_state, topic, request.teacher_utterance, request.recent_turns,
        facts=facts,
    )

    if not validation_passed:
        logger.warning(
            "AI response unavailable or rejected (session=%s turn=%s outcome=%s)",
            request.session_id, request.turn_sequence_no, outcome.value,
        )
        # Do not send or persist a fixed reply as a successful AI interaction.
        raise HTTPException(status_code=502, detail="The AI could not produce a valid response. Please try again.")

    return ChildTurnResponse(
        child_response_text=response_text,
        outcome=outcome,
        updated_state=updated_state,
        validation_passed=validation_passed,
    )
