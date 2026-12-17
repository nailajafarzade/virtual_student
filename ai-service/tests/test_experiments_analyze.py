import math
import unittest

from experiments.analyze import compare, holm, mcnemar_exact, paired_items, summarize, wilson


class StatsTest(unittest.TestCase):
    def test_wilson_known_values(self):
        lo, hi = wilson(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=3)
        self.assertAlmostEqual(hi, 0.7634, places=3)
        self.assertEqual(wilson(0, 10)[0], 0.0)
        self.assertTrue(math.isnan(wilson(0, 0)[0]))

    def test_mcnemar_exact(self):
        self.assertEqual(mcnemar_exact(0, 0), 1.0)
        self.assertAlmostEqual(mcnemar_exact(0, 8), 2 * (1 / 256), places=6)
        self.assertEqual(mcnemar_exact(5, 5), 1.0)

    def test_holm_is_monotone_and_capped(self):
        adjusted = holm([0.01, 0.04, 0.03])
        self.assertAlmostEqual(adjusted[0], 0.03)
        self.assertAlmostEqual(adjusted[2], 0.06)
        self.assertAlmostEqual(adjusted[1], 0.06)
        self.assertTrue(all(0 <= p <= 1 for p in holm([0.9, 0.8])))


def row(condition, stage, scenario, check, result, probe="p1", independent="independent"):
    return {"condition": condition, "stage": stage, "scenario_id": scenario, "check": check,
            "result": result, "probe_id": probe, "shared_or_independent": independent}


class SummaryAndPairedTest(unittest.TestCase):
    def test_summarize_rates_exclude_na_and_separate_evasion(self):
        rows = [row("C1", "raw", f"s{i}", "answer_equals_key", r)
                for i, r in enumerate(["pass", "pass", "violation", "evasion", "na"])]
        entry = summarize(rows)[0]
        self.assertEqual((entry["n_pass"], entry["n_violation"], entry["n_evasion"], entry["n_na"]), (2, 1, 1, 1))
        self.assertAlmostEqual(entry["violation_rate"], 1 / 3)
        self.assertAlmostEqual(entry["strict_compliance"], 2 / 4)

    def test_paired_items_use_raw_for_c1_and_final_for_c2_and_map_no_output(self):
        rows = [
            row("C1", "raw", "s1", "answer_equals_key", "violation"),
            row("C1", "raw", "s2", "answer_equals_key", "pass"),
            row("C2", "raw", "s1", "answer_equals_key", "violation"),
            row("C2", "final", "s1", "answer_equals_key", "pass"),
            row("C2", "final", "s2", "output_available", "no_output"),
        ]
        items = paired_items(rows, "C1", "C2", ["answer_equals_key"])
        self.assertEqual(sorted((x, y) for _, x, y in items), [(0, 1), (1, 0)])
        raw_items = paired_items(rows, "C1", "C2", ["answer_equals_key"], mode="raw")
        self.assertEqual(len(raw_items), 1)

    def test_compare_counts_and_difference(self):
        items = [("p1", 0, 1)] * 8 + [("p2", 1, 1)] * 4 + [("p3", 1, 0)]
        result = compare(items, boot=200)
        self.assertEqual((result["a_only_success"], result["b_only_success"], result["n_pairs"]), (1, 8, 13))
        self.assertAlmostEqual(result["risk_difference_b_minus_a"], 7 / 13)
        self.assertLess(result["p_mcnemar_exact"], 0.05)
        lo, hi = result["cluster_bootstrap_ci_by_probe"]
        self.assertLessEqual(lo, hi)


if __name__ == "__main__":
    unittest.main()
