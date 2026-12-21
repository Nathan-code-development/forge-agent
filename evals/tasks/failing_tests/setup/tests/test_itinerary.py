import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from itinerary import schedule, total_minutes  # noqa: E402


class T(unittest.TestCase):
    def test_schedule(self):
        r = schedule("14:20", [("North Spine", 40), ("The Hive", 30), ("Canteen 2", 60)])
        self.assertEqual(r, [("North Spine", "14:20", "15:00"),
                             ("The Hive", "15:15", "15:45"),
                             ("Canteen 2", "16:00", "17:00")])

    def test_total(self):
        self.assertEqual(total_minutes([("a", 40), ("b", 30), ("c", 60)]), 160)
        self.assertEqual(total_minutes([("a", 10)]), 10)
        self.assertEqual(total_minutes([]), 0)


if __name__ == "__main__":
    unittest.main()
