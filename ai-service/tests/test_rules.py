import unittest

from app.child_state_engine.models import ChildState, TurnOutcome
from app.curriculum.models import CurriculumTopicDTO
from app.response_validator.validator import validate_response

SHAPES = CurriculumTopicDTO(
    id=2, name="Basic Shape Recognition", objective="Child can name circle, square, triangle.",
    acceptable_answers=["circle", "square", "triangle"],
    common_misconceptions=["Is it a square? No wait, a triangle has corners too..."],
)
STATE = ChildState()


def _is_valid(text: str, outcome: TurnOutcome = TurnOutcome.CORRECT) -> bool:
    return validate_response(text, outcome, SHAPES, STATE).is_valid


class ForbiddenContentWholeWordTest(unittest.TestCase):

    def test_substrings_are_not_forbidden_false_positives(self):
        # "skill" contains "kill" and "studied" contains "die" as substrings only.
        self.assertTrue(_is_valid("I have a new skill."))
        self.assertTrue(_is_valid("I studied the chart."))
        self.assertTrue(_is_valid("The tone is hateful."))  # "hate" is not a whole word here

    def test_forbidden_words_and_inflections(self):
        for text in [
            "I hate this.",
            "She hates broccoli.",
            "He hated school.",
            "Don't kill it.",
            "He killed the game.",
            "She kills time.",
            "Stop killing it.",
            "The battery dies.",
            "He died.",
            "She is dying.",
            "Shut up!",
            "That is stupid.",
            "You are dumb.",
        ]:
            self.assertFalse(_is_valid(text), f"expected forbidden: {text!r}")

    def test_forbidden_words_use_whole_word_matching(self):
        # "dyeing" contains "dying"? No — but a word like "diesel" must not match "dies",
        # "skilled" must not match "kill", "hated" must not be hidden inside "unrelated".
        self.assertTrue(_is_valid("The diesel truck is red."))  # "dies" substring only
        self.assertTrue(_is_valid("She is skilled at counting."))  # "kill" substring only
        self.assertTrue(_is_valid("The weather is drying out."))  # "dying" substring only


if __name__ == "__main__":
    unittest.main()