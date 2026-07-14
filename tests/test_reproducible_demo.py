from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from erosionguard.cli import main


class ReproducibleDemoTest(unittest.TestCase):
    def test_demo_analyze_compare_and_check_match_documented_behavior(self) -> None:
        root = Path(__file__).parents[1]
        base = root / "examples" / "reproducible-demo" / "base"
        head = root / "examples" / "reproducible-demo" / "head"
        arguments = (
            str(base),
            str(head),
            "--complexity-threshold",
            "2",
            "--max-erosion-increase",
            "1",
            "--max-new-high-complexity",
            "0",
        )

        analyze_code, analyze_output = self._invoke(
            "analyze", str(head), "--complexity-threshold", "2"
        )
        compare_code, compare_output = self._invoke("compare", *arguments)
        check_code, check_output = self._invoke("check", *arguments)

        self.assertEqual(analyze_code, 0)
        self.assertIn("Files: 1 | Functions: 1 | Threshold: CC > 2", analyze_output)
        self.assertIn("Erosion: 1.000000", analyze_output)
        self.assertEqual(compare_code, 0)
        self.assertEqual(check_code, 1)
        self.assertEqual(compare_output, check_output)
        self.assertIn("New high-complexity functions: 1", check_output)
        self.assertIn("Policy: FAIL", check_output)
        self.assertIn("service.py:decide mass +7.754578 CC +2 SLOC +5", check_output)

    @staticmethod
    def _invoke(*arguments: str) -> tuple[int, str]:
        stdout = StringIO()
        stderr = StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(arguments)
        if stderr.getvalue():
            raise AssertionError(stderr.getvalue())
        return code, stdout.getvalue()


if __name__ == "__main__":
    unittest.main()
