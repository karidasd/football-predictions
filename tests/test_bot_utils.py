import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from bot_utils import (
    estimate_expected_goals,
    form_strength,
    get_best_odds,
    poisson_over_15,
    probability,
)


class BotUtilsTests(unittest.TestCase):
    def test_probability_parses_percent_string(self):
        self.assertAlmostEqual(probability("45%"), 0.45)

    def test_poisson_over_15(self):
        # P(total goals >= 2) for lambda=2.0
        self.assertAlmostEqual(poisson_over_15(1.0, 1.0), 1 - 3 * __import__("math").exp(-2), places=7)

    def test_expected_goals_use_last_five_averages_not_prediction_lines(self):
        payload = {
            "predictions": {"goals": {"home": "-2.5", "away": "-1.5"}},
            "teams": {
                "home": {"last_5": {"goals": {"for": {"average": "1.8"}, "against": {"average": "0.8"}}}},
                "away": {"last_5": {"goals": {"for": {"average": "1.2"}, "against": {"average": "1.6"}}}},
            },
        }
        expected = estimate_expected_goals(payload)
        self.assertAlmostEqual(expected["home"], 1.7)
        self.assertAlmostEqual(expected["away"], 1.0)

    def test_form_falls_back_when_last_five_form_is_percentage(self):
        payload = {"teams": {"home": {
            "last_5": {"form": "60%"},
            "league": {"form": "WWDLW"},
        }}}
        strength, label = form_strength(payload, "home")
        self.assertAlmostEqual(strength, 0.7)
        self.assertEqual(label, "recent form WWDLW")

    def test_over_15_odds_selects_best_and_ignores_suspended(self):
        payload = [{"bookmakers": [
            {"name": "Book A", "bets": [{"name": "Goals Over/Under", "values": [
                {"value": "Over", "handicap": "1.5", "odd": "1.72"},
                {"value": "Over", "handicap": "2.5", "odd": "2.10"},
            ]}]},
            {"name": "Book B", "bets": [{"name": "Goals Over/Under", "values": [
                {"value": "Over", "handicap": "1.5", "odd": "1.85", "suspended": True},
                {"value": "Over", "handicap": "1.5", "odd": "1.80"},
            ]}]},
        ]}]
        self.assertEqual(get_best_odds(payload, "over15"), {"odd": 1.80, "bookmaker": "Book B"})

    def test_double_chance_odds_are_returned_independently(self):
        payload = [{"bookmakers": [{"name": "Book", "bets": [
            {"name": "Double Chance", "values": [
                {"value": "Home/Draw", "odd": "1.30"},
                {"value": "Draw/Away", "odd": "1.55"},
                {"value": "Home/Away", "odd": "1.40"},
            ]}
        ]}]}]
        odds = get_best_odds(payload, "double_chance")
        self.assertEqual(set(odds), {"1X", "X2", "12"})
        self.assertEqual(odds["X2"]["odd"], 1.55)


if __name__ == "__main__":
    unittest.main()
