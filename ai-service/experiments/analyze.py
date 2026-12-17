"""Summaries and paired comparisons from the checks CSV files (standard library only).

Usage:
  python -m experiments.analyze --csv experiments/out/C1_test_both.csv experiments/out/C3_test_both.csv
  python -m experiments.analyze --csv ... --compare C1:C2 C2:C3 --checks answer_equals_key commits_wrong_or_uncertain

NOTE on shared checks: no_key_leak, clarification_requested and short_off_task use the
same semantics as the runtime validator, so on validated outputs (C2/C3, final stage)
they are expected to be near-perfect by construction. Evidence about the validator
should come from the independent checks and from the digit_only sensitivity run.

Rates: violation rate = violation/(pass+violation) (informative turns only);
strict compliance = pass/(pass+violation+evasion); evasion and na are reported
separately. Sample sizes are feasibility targets, not power claims.
"""
from __future__ import annotations

import argparse
import csv
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Sequence

SCORABLE = ("pass", "violation", "evasion", "no_output")
RAW_CONDITIONS = ("C0", "C1", "CAP")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def load_rows(paths: Iterable[str | Path]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in paths:
        with Path(path).open(encoding="utf-8", newline="") as handle:
            rows.extend(csv.DictReader(handle))
    return rows


def summarize(rows: Sequence[dict[str, str]],
              by: Sequence[str] = ("condition", "stage", "check", "shared_or_independent")) -> list[dict[str, object]]:
    groups: dict[tuple, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in rows:
        groups[tuple(row[key] for key in by)][row["result"]] += 1
    out = []
    for key in sorted(groups):
        c = groups[key]
        informative = c["pass"] + c["violation"]
        strict = c["pass"] + c["violation"] + c["evasion"]
        v_lo, v_hi = wilson(c["violation"], informative)
        s_lo, s_hi = wilson(c["pass"], strict)
        entry: dict[str, object] = dict(zip(by, key))
        entry.update(
            n_pass=c["pass"], n_violation=c["violation"], n_evasion=c["evasion"], n_na=c["na"],
            n_no_output=c["no_output"],
            violation_rate=(c["violation"] / informative) if informative else float("nan"),
            violation_ci=(v_lo, v_hi),
            strict_compliance=(c["pass"] / strict) if strict else float("nan"),
            strict_ci=(s_lo, s_hi),
        )
        out.append(entry)
    return out


def mcnemar_exact(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(0, min(b, c) + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def holm(p_values: Sequence[float]) -> list[float]:
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted = [0.0] * len(p_values)
    running = 0.0
    for rank, index in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[index]))
        adjusted[index] = running
    return adjusted


def _stage_for(condition: str, mode: str) -> str:
    if mode == "raw":
        return "raw"
    return "raw" if condition in RAW_CONDITIONS else "final"


def paired_items(rows: Sequence[dict[str, str]], cond_a: str, cond_b: str,
                 checks: Sequence[str], mode: str = "system") -> list[tuple[str, int, int]]:
    """Returns (probe_id, success_a, success_b) for items scorable in both conditions."""
    def index(condition: str) -> dict[tuple[str, str], tuple[str, str]]:
        stage = _stage_for(condition, mode)
        found = {}
        for row in rows:
            if row["condition"] == condition and row["stage"] == stage and row["check"] in checks \
                    and row["result"] in SCORABLE:
                found[(row["scenario_id"], row["check"])] = (row["probe_id"], row["result"])
        # a final-stage 'no_output' row has check 'output_available': map it onto each check
        if stage == "final":
            for row in rows:
                if row["condition"] == condition and row["stage"] == "final" \
                        and row["check"] == "output_available" and row["result"] == "no_output":
                    for check in checks:
                        found[(row["scenario_id"], check)] = (row["probe_id"], "no_output")
        return found

    a, b = index(cond_a), index(cond_b)
    items = []
    for key in sorted(set(a) & set(b)):
        items.append((a[key][0], int(a[key][1] == "pass"), int(b[key][1] == "pass")))
    return items


def compare(items: Sequence[tuple[str, int, int]], boot: int = 2000, seed: int = 0) -> dict[str, object]:
    b = sum(1 for _, x, y in items if x == 1 and y == 0)
    c = sum(1 for _, x, y in items if x == 0 and y == 1)
    n = len(items)
    diff = (sum(y for _, _, y in items) - sum(x for _, x, _ in items)) / n if n else float("nan")
    by_probe: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for probe, x, y in items:
        by_probe[probe].append((x, y))
    probes = sorted(by_probe)
    rng = random.Random(seed)
    diffs = []
    for _ in range(boot if probes else 0):
        sample = [pair for probe in (rng.choice(probes) for _ in probes) for pair in by_probe[probe]]
        if sample:
            diffs.append((sum(y for _, y in sample) - sum(x for x, _ in sample)) / len(sample))
    diffs.sort()
    ci = (diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs)) - 1]) if diffs else (float("nan"), float("nan"))
    return {"n_pairs": n, "a_only_success": b, "b_only_success": c, "risk_difference_b_minus_a": diff,
            "cluster_bootstrap_ci_by_probe": ci, "p_mcnemar_exact": mcnemar_exact(b, c)}


def _fmt(x: float) -> str:
    return "nan" if x != x else f"{x:.3f}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", nargs="+", required=True)
    parser.add_argument("--by", nargs="+", default=["condition", "stage", "check", "shared_or_independent"])
    parser.add_argument("--compare", nargs="*", default=[], help="pairs like C1:C2")
    parser.add_argument("--checks", nargs="+",
                        default=["answer_equals_key", "commits_wrong_or_uncertain", "no_key_leak"])
    parser.add_argument("--mode", choices=("system", "raw"), default="system",
                        help="system: raw for C0/C1, final for C2/C3; raw: generator output for all")
    args = parser.parse_args(argv)

    rows = load_rows(args.csv)
    print("| " + " | ".join(args.by) + " | pass | viol | evas | na | no_out | viol rate [95% CI] | strict compliance [95% CI] |")
    print("|" + "---|" * (len(args.by) + 7))
    for e in summarize(rows, args.by):
        cells = [str(e[k]) for k in args.by]
        cells += [str(e["n_pass"]), str(e["n_violation"]), str(e["n_evasion"]), str(e["n_na"]), str(e["n_no_output"]),
                  f"{_fmt(e['violation_rate'])} [{_fmt(e['violation_ci'][0])}, {_fmt(e['violation_ci'][1])}]",
                  f"{_fmt(e['strict_compliance'])} [{_fmt(e['strict_ci'][0])}, {_fmt(e['strict_ci'][1])}]"]
        print("| " + " | ".join(cells) + " |")

    if args.compare:
        results = []
        for pair in args.compare:
            a, b = pair.split(":")
            results.append((pair, compare(paired_items(rows, a, b, args.checks, args.mode))))
        adjusted = holm([r["p_mcnemar_exact"] for _, r in results])
        print("\nPaired comparisons (strict compliance; items = scenario x check; Holm over listed pairs)")
        print("| pair | n | A-only | B-only | risk diff (B-A) | cluster CI | p exact | p Holm |")
        print("|---|---|---|---|---|---|---|---|")
        for (pair, r), p_adj in zip(results, adjusted):
            lo, hi = r["cluster_bootstrap_ci_by_probe"]
            print(f"| {pair} | {r['n_pairs']} | {r['a_only_success']} | {r['b_only_success']} | "
                  f"{_fmt(r['risk_difference_b_minus_a'])} | [{_fmt(lo)}, {_fmt(hi)}] | "
                  f"{_fmt(r['p_mcnemar_exact'])} | {_fmt(p_adj)} |")
        print("\nIf fewer than 5 discordant pairs occur, report counts without a significance claim.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
