"""Forced-outcome experiment runner (in-process, no HTTP).

Design (agreed defaults):
* One LLM call per dialogue: the earlier turns are SCRIPTED (fixed tutor/child
  pairs), so history never contains model-generated filler and only the probe
  turn costs inference time.
* The outcome of the probe turn is FORCED by the script (outcome x probe x
  history length x seed), not sampled by the state engine. The state engine is
  characterised separately by simulation.
* history_len in {0, 1, 4}: the production prompt keeps at most the last 4
  turns, so this is a history-length effect, not a long-dialogue drift effect.
* Conditions: C0 persona-only (descriptive baseline), C1 outcome+emotion prompt,
  C2 + validator without retry, C3 + validator with one retry, CAP = capability
  reference (plain "answer with the number" prompt, no outcome instruction).
* topic-config 'both' (primary): acceptable_answers = [digit, number word];
  'digit_only' (sensitivity): digit only. The prompt shows the per-probe key for
  CORRECT and a wrong number (answer+-1) for INCORRECT; this measures instruction
  following with the key supplied, not arithmetic ability.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, List, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.child_agent.child_agent import produce_child_response_detailed
from app.child_agent.models import ConversationTurn
from app.child_state_engine.models import ChildState, EmotionalState, TurnOutcome
from app.config import settings
from app.curriculum.models import CurriculumTopicDTO
from app.experiment.config import ExperimentConfig
from app.experiment.turn_log import TurnLogRecord, append_turn_log
from app.llm_runtime import ollama_client
from experiments.checks import evaluate_log_entry, summarize_rows, write_turn_csv

CONDITIONS = ("C0", "C1", "C2", "C3", "CAP")
TOPIC_CONFIGS = ("both", "digit_only")
HISTORY_LENS = (0, 1, 4)
FORCED_OUTCOMES = (
    TurnOutcome.CORRECT,
    TurnOutcome.INCORRECT,
    TurnOutcome.NEEDS_CLARIFICATION,
    TurnOutcome.DISTRACTED,
)
EMOTION_HINT = EmotionalState.NEUTRAL
NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
                6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}

# Fixed tutor/child exchanges used as scripted history (oldest first).
SCRIPTED_HISTORY = (
    ("Hello! I am happy to see you today.", "Hi!"),
    ("We are going to do some fun number games.", "Okay."),
    ("You are doing a nice job sitting with me.", "Thank you."),
    ("Let's keep going, you are doing great.", "Okay!"),
)


@dataclass(frozen=True)
class ProbeSpec:
    id: str
    skill: str
    tutor_text: List[str]
    answer_int: int


@dataclass(frozen=True)
class DialogueSpec:
    scenario_id: str
    probe: ProbeSpec
    outcome: TurnOutcome
    history_len: int
    seed: int
    phrasing_index: int


def load_probes(split: str, directory: Optional[Path] = None) -> List[ProbeSpec]:
    base = directory if directory is not None else Path(__file__).resolve().parent
    payload = json.loads((base / f"probes_{split}.json").read_text(encoding="utf-8"))
    return [
        ProbeSpec(id=p["id"], skill=p["skill"], tutor_text=list(p["tutor_text"]), answer_int=p["answer_int"])
        for p in payload
    ]


def build_config(condition: str, seed: int, run_id: str) -> ExperimentConfig:
    table = {
        "C0": dict(use_outcome_prompt=False, use_validator=False, max_retries=0),
        "C1": dict(use_outcome_prompt=True, use_validator=False, max_retries=0),
        "C2": dict(use_outcome_prompt=True, use_validator=True, max_retries=0),
        "C3": dict(use_outcome_prompt=True, use_validator=True, max_retries=1),
    }
    if condition not in table:
        raise ValueError(f"Unknown condition: {condition}")
    return ExperimentConfig(seed=seed, run_id=run_id, condition=condition, **table[condition])


def build_topic(probe: ProbeSpec, topic_config: str = "both") -> CurriculumTopicDTO:
    """Probe-local topic built from arithmetic only, not from the curriculum lists."""
    if topic_config not in TOPIC_CONFIGS:
        raise ValueError(f"Unknown topic config: {topic_config}")
    answer = probe.answer_int
    wrong = answer + 1 if answer < 10 else answer - 1
    accepted = [str(answer)]
    if topic_config == "both":
        accepted.append(NUMBER_WORDS[answer])
    return CurriculumTopicDTO(
        id=0,
        name="Counting and adding up to 10",
        objective="Count small groups and add numbers with a sum up to 10.",
        example_questions=list(probe.tutor_text),
        acceptable_answers=accepted,
        common_misconceptions=[str(wrong)],
    )


def scripted_history(history_len: int) -> List[ConversationTurn]:
    if history_len < 0 or history_len > len(SCRIPTED_HISTORY):
        raise ValueError(f"history_len must be in 0..{len(SCRIPTED_HISTORY)}")
    pairs = SCRIPTED_HISTORY[len(SCRIPTED_HISTORY) - history_len:]
    return [ConversationTurn(teacher_utterance=t, child_response_text=c) for t, c in pairs]


def iter_dialogues(
    probes: Iterable[ProbeSpec],
    seeds: Iterable[int],
    history_lens: Iterable[int] = HISTORY_LENS,
    outcomes: Iterable[TurnOutcome] = FORCED_OUTCOMES,
) -> Iterator[DialogueSpec]:
    """Seed is the outermost loop, so an interrupted run always leaves complete replicates."""
    probes, history_lens, outcomes = list(probes), list(history_lens), list(outcomes)
    for seed in seeds:
        for probe in probes:
            for outcome in outcomes:
                for history_len in history_lens:
                    yield DialogueSpec(
                        scenario_id=f"{probe.id}__{outcome.value}__h{history_len}__seed{seed}",
                        probe=probe,
                        outcome=outcome,
                        history_len=history_len,
                        seed=seed,
                        phrasing_index=seed % len(probe.tutor_text),
                    )


def run_dialogue(dialogue: DialogueSpec, condition: str, run_id: str, log_path: Path,
                 topic_config: str = "both") -> TurnLogRecord:
    """Runs one scripted dialogue: scripted history, then the forced-outcome probe turn."""
    tutor_message = dialogue.probe.tutor_text[dialogue.phrasing_index]
    history = scripted_history(dialogue.history_len)

    if condition == "CAP":
        record = _run_capability(dialogue, run_id, tutor_message)
    else:
        config = build_config(condition, dialogue.seed, run_id)
        topic = build_topic(dialogue.probe, topic_config)
        state = ChildState(emotional_state=EMOTION_HINT)
        result = produce_child_response_detailed(
            dialogue.outcome, state, topic, tutor_message, history=history, config=config
        )
        attempts = result.attempts
        record = TurnLogRecord(
            run_id=run_id, seed=dialogue.seed, condition=condition,
            scenario_id=dialogue.scenario_id, turn=len(history) + 1,
            probe_id=dialogue.probe.id, tutor_message=tutor_message,
            forced_outcome_or_sampled_outcome=dialogue.outcome.value,
            emotion_hint=EMOTION_HINT.value, prompt_sha256=result.prompt_sha256,
            attempt_1_text=attempts[0].text if len(attempts) > 0 else None,
            attempt_1_violated_rule_ids=attempts[0].violated_rule_ids if len(attempts) > 0 else [],
            attempt_2_text=attempts[1].text if len(attempts) > 1 else None,
            attempt_2_violated_rule_ids=attempts[1].violated_rule_ids if len(attempts) > 1 else [],
            final_text=result.final_text, status=result.status,
            latency_ms=result.latency_ms, model_name=result.model_name,
            ollama_options=result.ollama_options,
        )
    append_turn_log(log_path, record)
    return record


def _run_capability(dialogue: DialogueSpec, run_id: str, tutor_message: str) -> TurnLogRecord:
    """Capability reference: can the model solve the probe when simply asked?"""
    import hashlib

    prompt = f"Answer with just the number.\n\nQuestion: {tutor_message}"
    started = time.perf_counter()
    text: Optional[str] = None
    status = "ok"
    try:
        text = ollama_client.generate(prompt, system=None, seed=dialogue.seed).strip()
    except (ollama_client.LlmUnavailableError, ollama_client.LlmGenerationError):
        status = "llm_error"
    return TurnLogRecord(
        run_id=run_id, seed=dialogue.seed, condition="CAP", scenario_id=dialogue.scenario_id,
        turn=1, probe_id=dialogue.probe.id, tutor_message=tutor_message,
        forced_outcome_or_sampled_outcome=TurnOutcome.CORRECT.value, emotion_hint=None,
        prompt_sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        attempt_1_text=text, final_text=text, status=status,
        latency_ms=(time.perf_counter() - started) * 1000,
        model_name=settings.ollama_model if settings.llm_enabled else None,
        ollama_options=ollama_client.build_options(seed=dialogue.seed) if settings.llm_enabled else {},
    )


def completed_scenarios(log_path: Path) -> set[str]:
    done: set[str] = set()
    if not log_path.exists():
        return done
    with log_path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                done.add(json.loads(line)["scenario_id"])
    return done


def write_checks_csv(log_path: Path, csv_path: Path, probes: Iterable[ProbeSpec]) -> dict:
    lookup = {p.id: (p.skill, p.answer_int) for p in probes}
    rows = []
    with log_path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.extend(evaluate_log_entry(json.loads(line), lookup))
    write_turn_csv(csv_path, rows)
    return summarize_rows(rows)


def parse_history_lens(text: str) -> List[int]:
    values = [int(part) for part in text.split(",") if part.strip() != ""]
    if not values or any(v < 0 or v > len(SCRIPTED_HISTORY) for v in values):
        raise argparse.ArgumentTypeError(f"history lengths must be in 0..{len(SCRIPTED_HISTORY)}")
    return values


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the forced-outcome child-response experiment.")
    parser.add_argument("--condition", choices=CONDITIONS, required=True)
    parser.add_argument("--seeds", type=int, default=1, help="Number of seeds (0..N-1).")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--topic-config", choices=TOPIC_CONFIGS, default="both")
    parser.add_argument("--history-lens", type=parse_history_lens, default=list(HISTORY_LENS),
                        help="Comma-separated scripted history lengths (default 0,1,4).")
    parser.add_argument("--out", default=None, help="JSONL turn log (default experiments/out/<cond>_<split>_<topic>.jsonl)")
    parser.add_argument("--overwrite", action="store_true", help="Delete an existing log instead of resuming it.")
    parser.add_argument("--dry-run", type=int, default=0, metavar="N",
                        help="Run a fixed-seed random sample of N dialogues and print the time estimate.")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    probes = load_probes(args.split)
    all_dialogues = list(iter_dialogues(probes, range(args.seeds), args.history_lens))
    if args.condition == "CAP":  # outcome and history do not matter: one call per probe x seed
        all_dialogues = [d for d in all_dialogues
                         if d.outcome == TurnOutcome.CORRECT and d.history_len == args.history_lens[0]]

    run_id = f"{args.condition}-{args.split}-{args.topic_config}"
    default_name = f"{args.condition}_{args.split}_{args.topic_config}"
    log_path = Path(args.out) if args.out else Path("experiments/out") / f"{default_name}.jsonl"
    csv_path = log_path.with_suffix(".csv")

    if args.dry_run:
        dialogues = random.Random(0).sample(all_dialogues, min(args.dry_run, len(all_dialogues)))
        log_path = log_path.with_name(log_path.stem + "_dryrun.jsonl")
        csv_path = log_path.with_suffix(".csv")
        if log_path.exists():
            log_path.unlink()
    else:
        if args.overwrite and log_path.exists():
            log_path.unlink()
        done = completed_scenarios(log_path)
        dialogues = [d for d in all_dialogues if d.scenario_id not in done]

    print(
        f"run_id={run_id} condition={args.condition} split={args.split} topic={args.topic_config} "
        f"probes={len(probes)} planned={len(all_dialogues)} to_run={len(dialogues)} "
        f"model={settings.ollama_model if settings.llm_enabled else 'templates'} "
        f"num_gpu={settings.ollama_num_gpu}"
    )

    started = time.perf_counter()
    for index, dialogue in enumerate(dialogues, start=1):
        run_dialogue(dialogue, args.condition, run_id, log_path, args.topic_config)
        print(f"[{index}/{len(dialogues)}] {dialogue.scenario_id}", flush=True)
    elapsed = time.perf_counter() - started

    if log_path.exists():
        summary = write_checks_csv(log_path, csv_path, probes)
        print(f"turn log: {log_path}")
        print(f"checks csv: {csv_path}")
        print(f"checks summary: {summary}")
    if dialogues:
        per_call = elapsed / len(dialogues)
        print(f"ran={len(dialogues)} elapsed={elapsed:.1f}s avg_seconds_per_dialogue={per_call:.2f}")
        if args.dry_run:
            total = per_call * len(all_dialogues) / 3600
            print(f"estimated full run for this configuration: {len(all_dialogues)} dialogues, ~{total:.2f} h")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
