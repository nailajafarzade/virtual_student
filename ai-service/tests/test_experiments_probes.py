import json
import tempfile
import unittest
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from experiments.probes import generate_probes, split_probes, write_probe_files, _group_key


class ProbesTest(unittest.TestCase):
    def test_generated_probes_cover_counting_and_addition(self):
        probes = generate_probes()
        counting = [p for p in probes if p.id.startswith("count_")]
        additions = [p for p in probes if p.id.startswith("add_")]
        self.assertEqual(len(counting), 10)
        self.assertEqual([p.answer_int for p in counting], list(range(1, 11)))
        self.assertEqual(len(additions), 45)
        self.assertTrue(all(p.answer_int <= 10 for p in additions))
        self.assertTrue(all(len(p.tutor_text) == 2 for p in probes))
        for p in additions:
            _, left, right = p.id.split("_")
            self.assertEqual(p.answer_int, int(left) + int(right))
            self.assertEqual(p.skill, "A1" if p.answer_int <= 5 else "A2")

    def test_split_is_deterministic_disjoint_and_complete(self):
        probes = generate_probes()
        dev, test = split_probes(probes)
        self.assertEqual((dev, test), split_probes(probes))
        self.assertTrue({p.id for p in dev}.isdisjoint({p.id for p in test}))
        self.assertEqual({p.id for p in dev + test}, {p.id for p in probes})

    def test_split_is_stratified_by_skill(self):
        dev, test = split_probes(generate_probes())
        for skill in ("C1", "C2", "A1", "A2"):
            self.assertGreaterEqual(Counter(p.skill for p in dev)[skill], 2)
            self.assertGreaterEqual(Counter(p.skill for p in test)[skill], 3)

    def test_commutative_twins_stay_together(self):
        dev, test = split_probes(generate_probes())
        dev_groups = {_group_key(p) for p in dev}
        test_groups = {_group_key(p) for p in test}
        self.assertTrue(dev_groups.isdisjoint(test_groups))
        dev_ids = {p.id for p in dev}
        self.assertEqual("add_2_3" in dev_ids, "add_3_2" in dev_ids)

    def test_files_are_written_as_json_arrays(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev_path, test_path = write_probe_files(tmp)
            dev = json.loads(dev_path.read_text(encoding="utf-8"))
            test = json.loads(test_path.read_text(encoding="utf-8"))
        self.assertEqual(len(dev) + len(test), 55)
        for probe in dev + test:
            self.assertEqual(set(probe), {"id", "skill", "tutor_text", "answer_int"})
            self.assertEqual(len(probe["tutor_text"]), 2)

    def test_committed_files_match_generator(self):
        expected_dev, expected_test = split_probes(generate_probes())
        directory = Path(__file__).resolve().parents[1] / "experiments"

        def ready(probe):
            value = asdict(probe)
            value["tutor_text"] = list(value["tutor_text"])
            return value

        self.assertEqual(json.loads((directory / "probes_dev.json").read_text(encoding="utf-8")),
                         [ready(p) for p in expected_dev])
        self.assertEqual(json.loads((directory / "probes_test.json").read_text(encoding="utf-8")),
                         [ready(p) for p in expected_test])


if __name__ == "__main__":
    unittest.main()
