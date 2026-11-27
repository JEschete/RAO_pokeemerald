import unittest

from game.experience import experience_for_level


class ExperienceTests(unittest.TestCase):
    def test_growth_tables_match_level_50_thresholds(self) -> None:
        expected = {
            "GROWTH_FAST": 100_000,
            "GROWTH_MEDIUM_FAST": 125_000,
            "GROWTH_MEDIUM_SLOW": 117_360,
            "GROWTH_SLOW": 156_250,
            "GROWTH_ERRATIC": 125_000,
            "GROWTH_FLUCTUATING": 142_500,
        }
        for growth_rate, experience in expected.items():
            with self.subTest(growth_rate=growth_rate):
                self.assertEqual(experience_for_level(growth_rate, 50), experience)

    def test_unknown_growth_rate_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported Pokemon growth rate"):
            experience_for_level("GROWTH_UNKNOWN", 50)
