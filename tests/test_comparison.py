from __future__ import annotations

from dataclasses import FrozenInstanceError
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from erosionguard.domain.comparison import (
    ComparisonReport,
    FunctionDelta,
    PolicyConfig,
    compare_snapshots,
)
from erosionguard.domain.metrics import aggregate_snapshot, calculate_mass
from erosionguard.domain.models import FunctionMetric, SnapshotMetric


def function(
    path: str,
    name: str,
    cc: int,
    sloc: int,
    *,
    threshold: int = 10,
    start_line: int = 1,
) -> FunctionMetric:
    return FunctionMetric(
        path=path,
        qualified_name=name,
        start_line=start_line,
        end_line=start_line + sloc - 1,
        is_async=False,
        cyclomatic_complexity=cc,
        sloc=sloc,
        mass=calculate_mass(cc, sloc),
        high_complexity=cc > threshold,
    )


def snapshot(
    label: str,
    *functions: FunctionMetric,
    threshold: int = 10,
) -> SnapshotMetric:
    return aggregate_snapshot(
        label,
        functions,
        analyzed_file_count=len({item.path for item in functions}),
        complexity_threshold=threshold,
    )


class FunctionComparisonTest(unittest.TestCase):
    def test_every_classification_and_delta_field(self) -> None:
        base_unchanged = function("a.py", "stable", 1, 2)
        head_unchanged = function("a.py", "stable", 1, 2, start_line=20)
        base_changed = function("b.py", "changed", 2, 4)
        head_changed = function("b.py", "changed", 12, 9)
        removed = function("c.py", "removed", 11, 1)
        added = function("d.py", "added", 3, 4)

        report = compare_snapshots(
            snapshot("base", base_unchanged, base_changed, removed),
            snapshot("head", head_unchanged, head_changed, added),
            PolicyConfig(max_erosion_increase=1.0, max_new_high_complexity=10),
        )
        by_name = {item.qualified_name: item for item in report.function_deltas}

        self.assertEqual(by_name["stable"].classification, "unchanged")
        self.assertEqual(by_name["changed"].classification, "changed")
        self.assertEqual(by_name["removed"].classification, "removed")
        self.assertEqual(by_name["added"].classification, "added")
        self.assertEqual(by_name["changed"].cyclomatic_complexity_delta, 10)
        self.assertEqual(by_name["changed"].sloc_delta, 5)
        self.assertTrue(by_name["changed"].became_high_complexity)
        self.assertFalse(by_name["changed"].ceased_high_complexity)
        self.assertTrue(by_name["removed"].ceased_high_complexity)
        self.assertEqual(by_name["added"].mass_delta, added.mass)
        self.assertEqual(by_name["removed"].mass_delta, -removed.mass)

    def test_rename_and_move_are_remove_plus_add(self) -> None:
        original = function("old.py", "before", 2, 4)
        renamed = function("new.py", "after", 2, 4)

        report = compare_snapshots(
            snapshot("base", original),
            snapshot("head", renamed),
        )

        self.assertEqual(
            [
                (item.path, item.qualified_name, item.classification)
                for item in report.function_deltas
            ],
            [
                ("new.py", "after", "added"),
                ("old.py", "before", "removed"),
            ],
        )

    def test_contributors_are_positive_and_deterministically_ordered(self) -> None:
        base = snapshot(
            "base",
            function("same.py", "stable", 1, 1),
            function("down.py", "shrinks", 10, 100),
        )
        head = snapshot(
            "head",
            function("same.py", "stable", 1, 1),
            function("down.py", "shrinks", 2, 1),
            function("z.py", "tie", 2, 4),
            function("a.py", "tie", 2, 4),
            function("largest.py", "largest", 5, 4),
        )

        report = compare_snapshots(
            base,
            head,
            PolicyConfig(max_erosion_increase=1, max_new_high_complexity=10),
        )

        self.assertEqual(
            [(item.path, item.qualified_name) for item in report.contributors],
            [("largest.py", "largest"), ("a.py", "tie"), ("z.py", "tie")],
        )
        self.assertTrue(all(item.mass_delta > 0 for item in report.contributors))
        self.assertNotIn(
            "stable",
            [item.qualified_name for item in report.contributors],
        )
        self.assertNotIn(
            "shrinks",
            [item.qualified_name for item in report.contributors],
        )

    def test_added_and_removed_high_functions_update_explicit_counts(self) -> None:
        removed_high = function("old.py", "old_high", 12, 4)
        added_high = function("new.py", "new_high", 11, 9)
        report = compare_snapshots(
            snapshot("base", removed_high),
            snapshot("head", added_high),
            PolicyConfig(max_erosion_increase=1, max_new_high_complexity=1),
        )

        self.assertEqual(report.new_high_complexity_count, 1)
        self.assertEqual(
            report.high_complexity_mass_delta,
            added_high.mass - removed_high.mass,
        )
        self.assertTrue(report.policy_passed)

    def test_global_ratio_improvement_does_not_hide_new_high_function(self) -> None:
        existing_high = function("core.py", "existing", 20, 100)
        base = snapshot("base", existing_high, function("tiny.py", "tiny", 1, 1))
        new_high = function("new.py", "regression", 11, 1)
        large_low = function("large.py", "large_low", 10, 10_000)
        head = snapshot("head", existing_high, new_high, large_low)

        report = compare_snapshots(
            base,
            head,
            PolicyConfig(max_erosion_increase=0, max_new_high_complexity=0),
        )

        self.assertLess(report.erosion_delta, 0)
        self.assertEqual(report.new_high_complexity_count, 1)
        self.assertFalse(report.policy_passed)
        self.assertEqual(
            report.policy_reasons,
            ("new high-complexity functions 1 exceeds maximum 0",),
        )
        self.assertIn(
            "regression",
            [item.qualified_name for item in report.contributors],
        )


class PolicyComparisonTest(unittest.TestCase):
    def test_policy_equal_boundaries_pass_and_above_boundaries_fail(self) -> None:
        base = snapshot("base")
        added_high = function("new.py", "new_high", 11, 1)
        head = snapshot("head", added_high)
        erosion_increase = head.erosion_ratio - base.erosion_ratio

        equal = compare_snapshots(
            base,
            head,
            PolicyConfig(
                max_erosion_increase=erosion_increase,
                max_new_high_complexity=1,
            ),
        )
        self.assertTrue(equal.policy_passed)
        self.assertEqual(equal.policy_reasons, ())

        above = compare_snapshots(
            base,
            head,
            PolicyConfig(
                max_erosion_increase=erosion_increase - 0.01,
                max_new_high_complexity=0,
            ),
        )
        self.assertFalse(above.policy_passed)
        self.assertEqual(
            above.policy_reasons,
            (
                "erosion increase 1.000000 exceeds maximum 0.990000",
                "new high-complexity functions 1 exceeds maximum 0",
            ),
        )

    def test_empty_snapshots_compare_to_zero_deltas(self) -> None:
        report = compare_snapshots(snapshot("base"), snapshot("head"))

        self.assertEqual(report.function_deltas, ())
        self.assertEqual(report.contributors, ())
        self.assertEqual(report.erosion_delta, 0.0)
        self.assertEqual(report.total_mass_delta, 0.0)
        self.assertEqual(report.high_complexity_mass_delta, 0.0)
        self.assertEqual(report.new_high_complexity_count, 0)
        self.assertTrue(report.policy_passed)

    def test_threshold_mismatch_is_rejected(self) -> None:
        base = snapshot("base", threshold=10)
        head = snapshot("head", threshold=5)
        with self.assertRaisesRegex(ValueError, "complexity thresholds differ"):
            compare_snapshots(base, head)

    def test_duplicate_function_identity_is_rejected(self) -> None:
        first = function("same.py", "duplicate", 1, 1, start_line=1)
        second = function("same.py", "duplicate", 2, 1, start_line=10)
        duplicated = aggregate_snapshot(
            "bad",
            (first, second),
            analyzed_file_count=1,
            complexity_threshold=10,
        )
        with self.assertRaisesRegex(ValueError, "duplicate function identity"):
            compare_snapshots(duplicated, snapshot("head"))

    def test_policy_config_rejects_non_finite_negative_or_boolean_values(self) -> None:
        invalid = (
            {"max_erosion_increase": math.nan},
            {"max_erosion_increase": math.inf},
            {"max_erosion_increase": -0.01},
            {"max_new_high_complexity": -1},
            {"max_new_high_complexity": 1.5},
            {"max_new_high_complexity": True},
        )
        for values in invalid:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    PolicyConfig(**values)  # type: ignore[arg-type]

    def test_snapshot_threshold_invariant_and_frozen_models(self) -> None:
        inconsistent = function("bad.py", "bad", 11, 1, threshold=10)
        with self.assertRaisesRegex(ValueError, "high-complexity state"):
            aggregate_snapshot(
                "bad",
                (inconsistent,),
                analyzed_file_count=1,
                complexity_threshold=20,
            )

        report = compare_snapshots(snapshot("base"), snapshot("head"))
        delta = FunctionDelta(
            path="a.py",
            qualified_name="a",
            classification="added",
            base=None,
            head=function("a.py", "a", 1, 1),
            mass_delta=1.0,
            cyclomatic_complexity_delta=1,
            sloc_delta=1,
            became_high_complexity=False,
            ceased_high_complexity=False,
        )
        with self.assertRaises(FrozenInstanceError):
            report.policy_passed = False  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            delta.mass_delta = 0.0  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            PolicyConfig().max_new_high_complexity = 3  # type: ignore[misc]

    def test_comparison_report_requires_exact_snapshot_identity_coverage(self) -> None:
        stable = function("stable.py", "stable", 1, 1)
        base = snapshot("base", stable)
        head = snapshot("head", stable)

        with self.assertRaisesRegex(ValueError, "identity coverage"):
            ComparisonReport(
                base=base,
                head=head,
                function_deltas=(),
                contributors=(),
                erosion_delta=0.0,
                total_mass_delta=0.0,
                high_complexity_mass_delta=0.0,
                new_high_complexity_count=0,
                policy_passed=True,
                policy_reasons=(),
            )

    def test_comparison_report_rejects_substituted_snapshot_metrics(self) -> None:
        actual = function("added.py", "added", 2, 1)
        substituted = function("added.py", "added", 3, 1)
        base = snapshot("base")
        head = snapshot("head", actual)
        false_delta = FunctionDelta(
            path="added.py",
            qualified_name="added",
            classification="added",
            base=None,
            head=substituted,
            mass_delta=substituted.mass,
            cyclomatic_complexity_delta=3,
            sloc_delta=1,
            became_high_complexity=False,
            ceased_high_complexity=False,
        )

        with self.assertRaisesRegex(ValueError, "snapshot metrics"):
            ComparisonReport(
                base=base,
                head=head,
                function_deltas=(false_delta,),
                contributors=(false_delta,),
                erosion_delta=0.0,
                total_mass_delta=actual.mass,
                high_complexity_mass_delta=0.0,
                new_high_complexity_count=0,
                policy_passed=True,
                policy_reasons=(),
            )

    def test_comparison_report_rejects_non_finite_derived_values(self) -> None:
        empty = snapshot("empty")
        with self.assertRaises(ValueError):
            ComparisonReport(
                base=empty,
                head=empty,
                function_deltas=(),
                contributors=(),
                erosion_delta=math.nan,
                total_mass_delta=0.0,
                high_complexity_mass_delta=0.0,
                new_high_complexity_count=0,
                policy_passed=True,
                policy_reasons=(),
            )


if __name__ == "__main__":
    unittest.main()
