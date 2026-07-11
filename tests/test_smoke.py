from __future__ import annotations

import importlib
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

erosionguard = importlib.import_module("erosionguard")
main = importlib.import_module("erosionguard.cli").main


class PackageSmokeTest(unittest.TestCase):
    def test_package_and_cli_are_importable(self) -> None:
        self.assertEqual(erosionguard.__version__, "0.1.0")
        self.assertEqual(main([]), 0)


if __name__ == "__main__":
    unittest.main()
