from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from erosionguard.cli import main
from erosionguard.config import ConfigurationError, ErosionGuardConfig, load_config
from erosionguard.domain.comparison import PolicyConfig, compare_snapshots
from erosionguard.domain.metrics import aggregate_snapshot, calculate_mass
from erosionguard.domain.models import FunctionMetric
from erosionguard.reporting.human import render_comparison_human, render_snapshot_human
from erosionguard.reporting.json_report import (
    render_comparison_json,
    render_snapshot_json,
    round_half_even,
)


def metric(path: str, name: str, cc: int, sloc: int, threshold: int = 10) -> FunctionMetric:
    return FunctionMetric(
        path=path,
        qualified_name=name,
        start_line=1,
        end_line=sloc,
        is_async=False,
        cyclomatic_complexity=cc,
        sloc=sloc,
        mass=calculate_mass(cc, sloc),
        high_complexity=cc > threshold,
    )


def invoke(*arguments: str) -> tuple[int, str, str]:
    stdout = StringIO()
    stderr = StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(arguments)
    return code, stdout.getvalue(), stderr.getvalue()


class ConfigurationTest(unittest.TestCase):
    def test_loads_defaults_and_valid_pyproject(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(load_config(root), ErosionGuardConfig())
            (root / "pyproject.toml").write_text(
                "[tool.erosionguard]\n"
                "include = [\"src\", \"tools\"]\n"
                "exclude = [\"**/generated/**\"]\n"
                "complexity_threshold = 8\n"
                "max_erosion_increase = 0.125\n"
                "max_new_high_complexity = 2\n",
                encoding="utf-8",
            )
            loaded = load_config(root)

        self.assertEqual(loaded.include, ("src", "tools"))
        self.assertEqual(loaded.exclude, ("**/generated/**",))
        self.assertEqual(loaded.complexity_threshold, 8)
        self.assertEqual(loaded.max_erosion_increase, 0.125)
        self.assertEqual(loaded.max_new_high_complexity, 2)

    def test_rejects_unknown_keys_invalid_toml_and_invalid_ranges(self) -> None:
        cases = (
            ("[tool.erosionguard]\nunknown = 1\n", "unknown configuration keys"),
            ("[tool.erosionguard\n", "invalid pyproject.toml"),
            (
                "[tool.erosionguard]\ncomplexity_threshold = -1\n",
                "complexity_threshold",
            ),
            ("[tool.erosionguard]\ninclude = \"src\"\n", "include"),
            (
                "[tool.erosionguard]\nmax_erosion_increase = \"low\"\n",
                "max_erosion_increase",
            ),
        )
        for content, message in cases:
            with self.subTest(message=message):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    (root / "pyproject.toml").write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(ConfigurationError, message):
                        load_config(root)

    def test_explicit_overrides_replace_file_values(self) -> None:
        config = ErosionGuardConfig(
            include=("src",),
            exclude=("old",),
            complexity_threshold=8,
            max_erosion_increase=0.2,
            max_new_high_complexity=3,
        )
        overridden = config.with_overrides(
            include=("app",),
            exclude=("new",),
            complexity_threshold=4,
            max_erosion_increase=0.1,
            max_new_high_complexity=1,
        )
        self.assertEqual(
            overridden,
            ErosionGuardConfig(
                include=("app",),
                exclude=("new",),
                complexity_threshold=4,
                max_erosion_increase=0.1,
                max_new_high_complexity=1,
            ),
        )


class ReportingTest(unittest.TestCase):
    def test_round_half_even_is_six_places_and_rejects_nonfinite(self) -> None:
        self.assertEqual(round_half_even(1.2345645), 1.234564)
        self.assertEqual(round_half_even(1.2345655), 1.234566)
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                round_half_even(value)

    def test_snapshot_json_schema_is_deterministic_and_contains_no_source(self) -> None:
        item = metric("pkg/module.py", "branch", 2, 3)
        snapshot = aggregate_snapshot(
            "working-tree",
            (item,),
            analyzed_file_count=1,
            complexity_threshold=10,
        )
        first = render_snapshot_json(snapshot, diagnostics=("skipped external",))
        second = render_snapshot_json(snapshot, diagnostics=("skipped external",))
        payload = json.loads(first)

        self.assertEqual(first, second)
        self.assertTrue(first.endswith("\n"))
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["kind"], "snapshot")
        self.assertEqual(payload["snapshot"]["functions"][0]["path"], "pkg/module.py")
        self.assertEqual(payload["diagnostics"], ["skipped external"])
        self.assertNotIn("source", payload["snapshot"]["functions"][0])

    def test_comparison_json_and_human_include_policy_and_contributors(self) -> None:
        base = aggregate_snapshot(
            "base",
            (),
            analyzed_file_count=0,
            complexity_threshold=10,
        )
        added = metric("new.py", "new", 11, 1)
        head = aggregate_snapshot(
            "head",
            (added,),
            analyzed_file_count=1,
            complexity_threshold=10,
        )
        report = compare_snapshots(
            base,
            head,
            PolicyConfig(max_erosion_increase=0, max_new_high_complexity=0),
        )
        payload = json.loads(render_comparison_json(report))
        human = render_comparison_human(report)

        self.assertFalse(payload["comparison"]["policy"]["passed"])
        self.assertEqual(
            payload["comparison"]["contributors"][0]["qualified_name"],
            "new",
        )
        self.assertIn("Policy: FAIL", human)
        self.assertIn("new.py:new", human)
        self.assertIn("ErosionGuard snapshot", render_snapshot_human(head))


class CliTest(unittest.TestCase):
    def test_analyze_directory_json_uses_config_and_cli_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "src"
            source.mkdir()
            (source / "branch.py").write_text(
                "def branch(flag):\n"
                "    if flag:\n"
                "        return 1\n"
                "    return 0\n",
                encoding="utf-8",
            )
            (root / "ignored.py").write_text("def ignored():\n    pass\n")
            (root / "pyproject.toml").write_text(
                "[tool.erosionguard]\ninclude = [\"src\"]\n"
                "complexity_threshold = 10\n",
                encoding="utf-8",
            )
            code, stdout, stderr = invoke(
                "analyze",
                str(root),
                "--format",
                "json",
                "--complexity-threshold",
                "1",
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertEqual(payload["snapshot"]["analyzed_file_count"], 1)
        self.assertEqual(payload["snapshot"]["complexity_threshold"], 1)
        self.assertTrue(payload["snapshot"]["functions"][0]["high_complexity"])

    def test_compare_reports_policy_but_check_enforces_exit_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            base = parent / "base"
            head = parent / "head"
            base.mkdir()
            head.mkdir()
            (head / "new.py").write_text(
                "def new(flag):\n    if flag:\n        return 1\n    return 0\n"
            )
            arguments = (
                str(base),
                str(head),
                "--format",
                "json",
                "--complexity-threshold",
                "1",
                "--max-erosion-increase",
                "1",
                "--max-new-high-complexity",
                "0",
            )
            compare_code, compare_out, compare_err = invoke("compare", *arguments)
            check_code, check_out, check_err = invoke("check", *arguments)

        self.assertEqual(compare_code, 0)
        self.assertEqual(check_code, 1)
        self.assertEqual(compare_err, "")
        self.assertEqual(check_err, "")
        self.assertFalse(json.loads(compare_out)["comparison"]["policy"]["passed"])
        self.assertEqual(compare_out, check_out)

    def test_git_ref_mode_analyzes_committed_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._git(root, "init")
            self._git(root, "config", "user.name", "CLI Test")
            self._git(root, "config", "user.email", "cli@example.invalid")
            source = root / "module.py"
            source.write_text("def committed():\n    pass\n")
            self._git(root, "add", "module.py")
            self._git(root, "commit", "-m", "base")
            committed = self._git(root, "rev-parse", "HEAD").stdout.decode().strip()
            source.write_text("DIRTY\n")

            code, stdout, stderr = invoke(
                "analyze",
                "--repo",
                str(root),
                "--ref",
                committed,
                "--format",
                "json",
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        functions = json.loads(stdout)["snapshot"]["functions"]
        self.assertEqual([item["qualified_name"] for item in functions], ["committed"])

    def test_exit_codes_cover_usage_config_source_and_internal_errors(self) -> None:
        usage, _, usage_error = invoke("analyze", "--repo", ".")
        self.assertEqual(usage, 2)
        self.assertIn("error:", usage_error)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pyproject.toml").write_text(
                "[tool.erosionguard]\nunknown = true\n"
            )
            config, _, config_error = invoke("analyze", str(root))
            self.assertEqual(config, 2)
            self.assertIn("unknown configuration keys", config_error)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bad.py").write_text("def broken(:\n")
            source, _, source_error = invoke("analyze", str(root))
            self.assertEqual(source, 3)
            self.assertIn("syntax error", source_error)

        with patch(
            "erosionguard.cli.analyze_directory",
            side_effect=RuntimeError("unexpected"),
        ):
            internal, _, internal_error = invoke("analyze", ".")
            self.assertEqual(internal, 4)
            self.assertIn("internal error", internal_error)

    @staticmethod
    def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", *arguments],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )


if __name__ == "__main__":
    unittest.main()
