import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rag_service import config  # noqa: E402


class Smoke(unittest.TestCase):
    def test_thresholds_ordered(self):
        self.assertLess(config.T_OFFTOPIC, config.T_LOW)


if __name__ == "__main__":
    unittest.main()
