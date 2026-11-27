"""Checks whether Ollama returns identical text for the same prompt and seed, also
after other prompts ran in between (KV-cache reuse can change results).

Usage (same backend as the experiment, e.g. $env:OLLAMA_NUM_GPU='0'):
    python -m experiments.check_determinism
If any line says DIFFERENT, do not derive C1/C2 from C3's first attempt; run every
condition separately and report the backend.
"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.llm_runtime import ollama_client

PROMPTS = (
    'Teacher just said: "What is 2 + 3?"\n\nThe child gives a wrong answer. Do NOT state the correct answer.\n\nChild\'s response:',
    'Teacher just said: "How many apples are there? \U0001F34E \U0001F34E \U0001F34E"\n\nThe child figured out the right answer.\n\nChild\'s response:',
    'Teacher just said: "What is 6 + 4?"\n\nThe child does not understand the question and asks to repeat it.\n\nChild\'s response:',
)
FILLER = 'Teacher just said: "Hello!"\n\nReact briefly.\n\nChild\'s response:'


def main() -> int:
    different = 0
    for seed in (0, 1, 2):
        for prompt in PROMPTS:
            first = ollama_client.generate(prompt, seed=seed)
            again = ollama_client.generate(prompt, seed=seed)                       # immediate repeat
            ollama_client.generate(FILLER, seed=seed + 100)                           # something else in between
            after_other = ollama_client.generate(prompt, seed=seed)                   # after other work
            same = first == again == after_other
            different += 0 if same else 1
            print(("SAME     " if same else "DIFFERENT"), f"seed={seed}", repr(first), "|", repr(again), "|", repr(after_other))
    print(f"\n{different} of {3 * len(PROMPTS)} cases were not reproducible")
    return 1 if different else 0


if __name__ == "__main__":
    raise SystemExit(main())
