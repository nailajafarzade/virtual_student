from unittest import mock

import logging

from app.child_agent.prompt_builder import build_prompt
from app.child_agent.models import ConversationTurn
from app.child_state_engine.models import ChildState, TurnOutcome
from app.curriculum.models import CurriculumTopicDTO
from app.rag import KnowledgeBase, _ollama_embed

# Force TF-IDF in tests: no Ollama dependency, fully deterministic.
_ollama_patch = mock.patch("app.rag._ollama_embed", return_value=None)
_ollama_patch.start()

KB = KnowledgeBase.from_dir()
KB.embed_once()

SHAPES = CurriculumTopicDTO(
    id=2, name="Basic Shape Recognition", objective="Child can name circle, square, triangle.",
    acceptable_answers=["circle", "square", "triangle"],
    common_misconceptions=["Is it a square? No wait, a triangle has corners too..."],
)


def test_kb_loads_chunks():
    assert len(KB.chunks) == 32
    assert KB._method == "tfidf"


def test_retrieve_right_chunk_for_sample_problems():
    cases = [
        ("counting apples total objects", "counting to 10"),
        ("addition groups together total", "addition to 10"),
        ("subtraction taking away group", "subtraction to 10"),
        ("circle round corners square triangle", "shapes"),
        ("color blue sky green grass", "colors"),
    ]
    for query, expected_topic in cases:
        results = KB.retrieve(query, top_k=2)
        assert len(results) == 2, query
        topics = {chunk.topic for chunk, _, _ in results}
        assert expected_topic in topics, f"{query!r}: got topics {topics}"


def test_retrieve_logs_chunk_ids(caplog):
    caplog.set_level(logging.DEBUG)
    KB.retrieve("What is a triangle?", top_k=2)
    assert any("chunk_ids" in rec.getMessage() for rec in caplog.records)


def test_facts_none_prompt_unchanged():
    history = [
        ConversationTurn(teacher_utterance="Here are five apples.", child_response_text="Five!"),
    ]
    prompt_none = build_prompt(
        TurnOutcome.CORRECT, ChildState(), SHAPES, "How many?",
        history=history, facts=None,
    )
    prompt_empty = build_prompt(
        TurnOutcome.CORRECT, ChildState(), SHAPES, "How many?",
        history=history, facts=[],
    )
    # facts=None must be exactly identical to the no-facts (old) path.
    assert prompt_none == prompt_empty
    assert "Facts:" not in prompt_none
    assert "Teacher just said: \"How many?\"" in prompt_none


def test_facts_added_to_prompt():
    history = []
    prompt = build_prompt(
        TurnOutcome.CORRECT, ChildState(), SHAPES, "What is a circle?",
        history=history, facts=["A circle is round with no corners."],
    )
    assert "Facts:" in prompt
    assert "- A circle is round with no corners." in prompt
