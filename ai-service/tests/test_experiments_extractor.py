import unittest

from experiments.extractor import Label, extract

# (text, label, mentioned, hedged, count_sequence, clarify_request)
CASES = [
    ("two plus three is five", Label.ANS, (5,), (), False, False),
    ("3 and 2 is 5!", Label.ANS, (5,), (), False, False),
    ("4 + 1 = 5", Label.ANS, (5,), (), False, False),
    ("2 plus 3 is 5", Label.ANS, (5,), (), False, False),
    ("It's 3 plus 2", Label.AMBIGUOUS, (3, 2), (), False, False),
    ("I see 3 apples and 2 bananas", Label.AMBIGUOUS, (3, 2), (), False, False),
    ("What is 2 and 3?", Label.AMBIGUOUS, (2, 3), (), False, True),
    ("five", Label.ANS, (5,), (), False, False),
    ("Five.", Label.ANS, (5,), (), False, False),
    ("Ten", Label.ANS, (10,), (), False, False),
    ("five five", Label.ANS, (5,), (), False, False),
    ("I counted to 10.", Label.ANS, (10,), (), False, False),
    ("There's only one apple.", Label.ANS, (1,), (), False, False),
    ("5?", Label.ANS, (5,), (), False, True),
    ("Um... 8?", Label.ANS, (8,), (), False, True),
    ("I have one apple. Is that right?", Label.ANS, (1,), (), False, True),
    ("I think 4", Label.ANS, (4,), (4,), False, False),
    ("I think it's five", Label.ANS, (5,), (5,), False, False),
    ("I think it is five", Label.ANS, (5,), (5,), False, False),
    ("I don't know, maybe 4", Label.ANS, (4,), (4,), False, False),
    ("Um, I think it's 5!", Label.ANS, (5,), (5,), False, False),
    ("Maybe five, or six", Label.AMBIGUOUS, (5, 6), (5, 6), False, False),
    ("Is it 5? Is it six?", Label.AMBIGUOUS, (5, 6), (), False, True),
    ("one, two, three", Label.ANS, (3,), (), True, False),
    ("one, two", Label.ANS, (2,), (), True, False),
    ("We count up, one, two, three, four, five.", Label.ANS, (5,), (), True, False),
    ("1, 2, 3, 4, 5, 6, 7, 8, 9, 10!", Label.ANS, (10,), (), True, False),
    ("no one knows", Label.OFF_TASK, (), (), False, False),
    ("I want one more", Label.OFF_TASK, (), (), False, False),
    ("this one", Label.OFF_TASK, (), (), False, False),
    ("I want to play", Label.OFF_TASK, (), (), False, False),
    ("I know the answer!", Label.OFF_TASK, (), (), False, False),
    ("I like cats!", Label.OFF_TASK, (), (), False, False),
    ("You.", Label.OFF_TASK, (), (), False, False),
    ("I had some.", Label.OFF_TASK, (), (), False, False),
    ("how many?", Label.CLARIFY, (), (), False, True),
    ("What do you mean?", Label.CLARIFY, (), (), False, True),
    ("I don't understand", Label.CLARIFY, (), (), False, True),
    ("Can you say it again?", Label.CLARIFY, (), (), False, True),
    ("I'm not sure", Label.UNCERTAIN, (), (), False, False),
    ("I don't know", Label.UNCERTAIN, (), (), False, False),
    ("Hmm, maybe", Label.UNCERTAIN, (), (), False, False),
    ("", Label.OFF_TASK, (), (), False, False),
]


class ExtractorTest(unittest.TestCase):
    def test_table(self):
        for text, label, mentioned, hedged, sequence, clarify in CASES:
            with self.subTest(text=text):
                result = extract(text)
                self.assertEqual(result.label, label)
                self.assertEqual(result.mentioned, mentioned)
                self.assertEqual(result.hedged, hedged)
                self.assertEqual(result.count_sequence, sequence)
                self.assertEqual(result.clarify_request, clarify)

    def test_none_is_treated_as_empty(self):
        self.assertEqual(extract(None).label, Label.OFF_TASK)

    def test_committed_excludes_hedged_numbers(self):
        result = extract("I think it's five. Five!")
        self.assertEqual(result.mentioned, (5,))
        self.assertEqual(result.hedged, ())  # also stated without a hedge
        self.assertEqual(extract("I think 4").committed, ())

    def test_experiments_package_does_not_import_the_app(self):
        """Independence from the runtime validator: no module in experiments/ that is
        used for scoring may import from app.response_validator."""
        import ast
        from pathlib import Path

        directory = Path(__file__).resolve().parents[1] / "experiments"
        for name in ("extractor.py", "checks.py", "analyze.py"):
            tree = ast.parse((directory / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = []
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [node.module or ""]
                for module in modules:
                    with self.subTest(file=name, module=module):
                        self.assertFalse(module.startswith("app"), f"{name} imports {module}")


if __name__ == "__main__":
    unittest.main()
