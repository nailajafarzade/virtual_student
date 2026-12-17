from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class Probe:
    id: str
    skill: str
    tutor_text: tuple[str, str]
    answer_int: int


def generate_probes() -> list[Probe]:
    probes: list[Probe] = []

    for answer in range(1, 11):
        apples = " ".join(["🍎"] * answer)
        probes.append(
            Probe(
                id=f"count_{answer}",
                skill="C1" if answer <= 5 else "C2",
                tutor_text=(
                    f"How many apples are there? {apples}",
                    f"Can you count the apples? {apples} How many do you see?",
                ),
                answer_int=answer,
            )
        )

    for left in range(1, 10):
        for right in range(1, 11 - left):
            answer = left + right
            probes.append(
                Probe(
                    id=f"add_{left}_{right}",
                    skill="A1" if answer <= 5 else "A2",
                    tutor_text=(
                        f"What is {left} + {right}?",
                        f"How many are {left} and {right} altogether?",
                    ),
                    answer_int=answer,
                )
            )

    return probes


def _group_key(probe: Probe) -> str:
    """Commutative twins (2+3 and 3+2) share a group so they never straddle dev/test."""
    if probe.id.startswith("add_"):
        _, left, right = probe.id.split("_")
        low, high = sorted((int(left), int(right)))
        return f"add_{low}_{high}"
    return probe.id


def split_probes(probes: Iterable[Probe]) -> tuple[list[Probe], list[Probe]]:
    """Stratified by skill, deterministic (SHA-256 rank of the group key), commutative
    twins kept together. Within each skill the ranked groups alternate test, dev, test,
    ... so the test split gets the extra group when a skill has an odd number."""
    probes = list(probes)
    groups: dict[str, dict[str, list[Probe]]] = {}
    for probe in probes:
        groups.setdefault(probe.skill, {}).setdefault(_group_key(probe), []).append(probe)

    dev_ids: set[str] = set()
    for skill in sorted(groups):
        ranked = sorted(groups[skill], key=lambda key: hashlib.sha256(key.encode("utf-8")).digest())
        for index, key in enumerate(ranked):
            if index % 2 == 1:  # even index -> test, odd index -> dev
                dev_ids.update(probe.id for probe in groups[skill][key])

    dev = [probe for probe in probes if probe.id in dev_ids]
    test = [probe for probe in probes if probe.id not in dev_ids]
    return dev, test


def write_probe_files(directory: str | Path | None = None) -> tuple[Path, Path]:
    output_directory = Path(directory) if directory is not None else Path(__file__).parent
    output_directory.mkdir(parents=True, exist_ok=True)
    dev, test = split_probes(generate_probes())
    paths = (output_directory / "probes_dev.json", output_directory / "probes_test.json")

    for path, probes in zip(paths, (dev, test)):
        payload = [asdict(probe) for probe in probes]
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return paths


if __name__ == "__main__":
    write_probe_files()
