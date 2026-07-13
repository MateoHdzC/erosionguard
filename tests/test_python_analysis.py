from __future__ import annotations

from dataclasses import FrozenInstanceError
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from erosionguard.analysis.python_ast import analyze_python_source
from erosionguard.domain.metrics import aggregate_snapshot
from erosionguard.domain.models import FunctionMetric, SnapshotMetric


def metric(name: str, cc: int, *, high: bool) -> FunctionMetric:
    return FunctionMetric(
        path="example.py",
        qualified_name=name,
        start_line=1,
        end_line=1,
        is_async=False,
        cyclomatic_complexity=cc,
        sloc=1,
        mass=float(cc),
        high_complexity=high,
    )


class ComplexityConformanceTest(unittest.TestCase):
    def test_every_counted_construct(self) -> None:
        cases = {
            "if": ("def target(flag):\n    if flag:\n        pass\n", 2),
            "for": ("def target(items):\n    for item in items:\n        pass\n", 2),
            "async for": (
                "async def target(items):\n    async for item in items:\n        pass\n",
                2,
            ),
            "while": ("def target(flag):\n    while flag:\n        break\n", 2),
            "exception handler": (
                "def target():\n    try:\n        pass\n    except Exception:\n        pass\n",
                2,
            ),
            "guarded match case": (
                "def target(value):\n    match value:\n"
                "        case item if item > 0:\n            pass\n",
                2,
            ),
            "comprehension generator": (
                "def target(items):\n    return [item for item in items]\n",
                2,
            ),
            "comprehension filter": (
                "def target(items):\n    return [item for item in items if item]\n",
                3,
            ),
            "boolean and transitions": (
                "def target(a, b, c):\n    return a and b and c\n",
                3,
            ),
            "boolean or transitions": (
                "def target(a, b, c):\n    return a or b or c\n",
                3,
            ),
            "conditional expression": (
                "def target(flag):\n    return 1 if flag else 0\n",
                2,
            ),
            "multiple generators and filters": (
                "def target(xs, ys):\n"
                "    return [(x, y) for x in xs if x for y in ys if y]\n",
                5,
            ),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label=label):
                result = analyze_python_source("sample.py", source)
                self.assertEqual(result[0].cyclomatic_complexity, expected)

    def test_every_non_counted_construct(self) -> None:
        cases = {
            "assert": ("def target(flag):\n    assert flag\n", 1),
            "with": ("def target(ctx):\n    with ctx:\n        pass\n", 1),
            "plain wildcard case": (
                "def target(value):\n    match value:\n        case _:\n            pass\n",
                1,
            ),
            "else": (
                "def target(flag):\n    if flag:\n        pass\n    else:\n        pass\n",
                2,
            ),
            "finally": (
                "def target():\n    try:\n        pass\n    finally:\n        pass\n",
                1,
            ),
            "function call": ("def target():\n    helper()\n", 1),
            "decorator": ("@decorate\ndef target():\n    pass\n", 1),
            "try": ("def target():\n    try:\n        pass\n    finally:\n        pass\n", 1),
        }
        for label, (source, expected) in cases.items():
            with self.subTest(label=label):
                result = analyze_python_source("sample.py", source)
                self.assertEqual(result[0].cyclomatic_complexity, expected)

    def test_nested_functions_have_independent_complexity(self) -> None:
        source = (
            "def outer(flag):\n"
            "    if flag:\n"
            "        pass\n"
            "    def inner(items):\n"
            "        while items:\n"
            "            items.pop()\n"
            "    return inner\n"
        )
        by_name = {
            item.qualified_name: item for item in analyze_python_source("sample.py", source)
        }
        self.assertEqual(by_name["outer"].cyclomatic_complexity, 2)
        self.assertEqual(by_name["outer.inner"].cyclomatic_complexity, 2)

    def test_nested_function_sloc_and_mass_are_not_charged_to_outer(self) -> None:
        source = (
            "def outer():\n"
            "    marker = 1\n"
            "    def inner():\n"
            "        nested = 1\n"
            "        nested += 1\n"
            "    return marker\n"
        )
        by_name = {
            item.qualified_name: item
            for item in analyze_python_source("sample.py", source)
        }
        self.assertEqual(by_name["outer"].sloc, 3)
        self.assertEqual(by_name["outer"].mass, math.sqrt(3))
        self.assertEqual(by_name["outer.inner"].sloc, 3)

    def test_nested_async_function_sloc_is_not_charged_to_outer(self) -> None:
        source = (
            "async def outer():\n"
            "    marker = 1\n"
            "    async def inner():\n"
            "        await first()\n"
            "        await second()\n"
            "    return marker\n"
        )
        by_name = {
            item.qualified_name: item
            for item in analyze_python_source("sample.py", source)
        }
        self.assertEqual(by_name["outer"].sloc, 3)
        self.assertEqual(by_name["outer.inner"].sloc, 3)
        self.assertTrue(by_name["outer.inner"].is_async)

    def test_nested_lambda_owns_its_body_but_not_the_enclosing_line(self) -> None:
        source = (
            "def outer():\n"
            "    transform = lambda value: (\n"
            "        value\n"
            "        if value\n"
            "        else 0\n"
            "    )\n"
            "    return transform\n"
        )
        result = analyze_python_source("sample.py", source)
        outer = next(item for item in result if item.qualified_name == "outer")
        nested_lambda = next(
            item for item in result if item.qualified_name.startswith("outer.<lambda>@")
        )
        self.assertEqual(outer.sloc, 3)
        self.assertEqual(outer.mass, math.sqrt(3))
        self.assertEqual(nested_lambda.sloc, 5)

    def test_nested_class_and_method_sloc_are_not_charged_to_outer(self) -> None:
        source = (
            "def outer():\n"
            "    marker = 1\n"
            "    class Worker:\n"
            "        def run(self):\n"
            "            result = 1\n"
            "            return result\n"
            "    return marker\n"
        )
        by_name = {
            item.qualified_name: item
            for item in analyze_python_source("sample.py", source)
        }
        self.assertEqual(by_name["outer"].sloc, 3)
        self.assertEqual(by_name["outer"].mass, math.sqrt(3))
        self.assertEqual(by_name["outer.Worker.run"].sloc, 3)

    def test_decorated_nested_function_sloc_is_not_charged_to_outer(self) -> None:
        source = (
            "def outer():\n"
            "    marker = 1\n"
            "    @decorate\n"
            "    def inner():\n"
            "        return 1\n"
            "    return marker\n"
        )
        by_name = {
            item.qualified_name: item
            for item in analyze_python_source("sample.py", source)
        }
        self.assertEqual(by_name["outer"].sloc, 3)
        self.assertEqual(by_name["outer"].mass, math.sqrt(3))

    def test_decorated_nested_class_sloc_is_not_charged_to_outer(self) -> None:
        source = (
            "def outer():\n"
            "    marker = 1\n"
            "    @decorate\n"
            "    class Worker:\n"
            "        def run(self):\n"
            "            return 1\n"
            "    return marker\n"
        )
        by_name = {
            item.qualified_name: item
            for item in analyze_python_source("sample.py", source)
        }
        self.assertEqual(by_name["outer"].sloc, 3)
        self.assertEqual(by_name["outer"].mass, math.sqrt(3))
        self.assertEqual(by_name["outer.Worker.run"].sloc, 2)

    def test_unicode_docstring_does_not_hide_same_line_code(self) -> None:
        source = (
            "def sample():\n"
            "    \"\"\"🙂\"\"\"; 0\n"
            "    return 1\n"
        )
        result = analyze_python_source("sample.py", source)
        self.assertEqual(result[0].sloc, 3)
        self.assertEqual(result[0].mass, math.sqrt(3))

    def test_unicode_and_ascii_have_equal_nested_lambda_boundaries(self) -> None:
        template = (
            "def outer():\n"
            "    rendered = f\"\"\"{(\n"
            "        lambda: {literal})()\n"
            "    }\"\"\"\n"
            "    return rendered\n"
        )
        ascii_result = analyze_python_source(
            "sample.py",
            template.replace("{literal}", '"x"'),
        )
        unicode_result = analyze_python_source(
            "sample.py",
            template.replace("{literal}", '"🙂"'),
        )
        ascii_outer = next(
            item for item in ascii_result if item.qualified_name == "outer"
        )
        unicode_outer = next(
            item for item in unicode_result if item.qualified_name == "outer"
        )
        self.assertEqual(ascii_outer.sloc, 5)
        self.assertEqual(unicode_outer.sloc, ascii_outer.sloc)
        self.assertEqual(unicode_outer.mass, ascii_outer.mass)

    def test_multiline_fstring_lambda_has_deterministic_line_ownership(self) -> None:
        source = (
            "def outer():\n"
            "    rendered = f\"\"\"{(\n"
            "        lambda value: (\n"
            "            value\n"
            "            if value\n"
            "            else 0\n"
            "        )\n"
            "    )(1)}\"\"\"\n"
            "    return rendered\n"
        )
        result = analyze_python_source("sample.py", source)
        outer = next(item for item in result if item.qualified_name == "outer")
        nested_lambda = next(
            item for item in result if item.qualified_name.startswith("outer.<lambda>@")
        )
        self.assertEqual(outer.sloc, 4)
        self.assertEqual(outer.mass, math.sqrt(4))
        self.assertEqual(nested_lambda.sloc, 5)
        self.assertEqual(nested_lambda.cyclomatic_complexity, 2)

    def test_lambdas_are_independent_units(self) -> None:
        source = (
            "module_value = lambda value: 1 if value else 0\n"
            "def outer():\n"
            "    return lambda left, right: left and right\n"
        )
        result = analyze_python_source("sample.py", source)
        module_lambda = next(item for item in result if item.qualified_name.startswith("<lambda>@"))
        nested_lambda = next(
            item for item in result if item.qualified_name.startswith("outer.<lambda>@")
        )
        outer = next(item for item in result if item.qualified_name == "outer")
        self.assertEqual(module_lambda.cyclomatic_complexity, 2)
        self.assertEqual(nested_lambda.cyclomatic_complexity, 2)
        self.assertEqual(outer.cyclomatic_complexity, 1)

    def test_async_methods_and_nested_qualified_names_are_normalized(self) -> None:
        source = (
            "class Worker:\n"
            "    def run(self):\n"
            "        def step():\n"
            "            pass\n"
            "        return step\n"
            "\n"
            "async def fetch():\n"
            "    pass\n"
        )
        result = analyze_python_source(r"pkg\module.py", source)
        self.assertEqual(
            [item.qualified_name for item in result],
            ["Worker.run", "Worker.run.step", "fetch"],
        )
        self.assertTrue(next(item for item in result if item.qualified_name == "fetch").is_async)
        self.assertEqual({item.path for item in result}, {"pkg/module.py"})

    def test_sloc_uses_code_tokens_and_multiline_signature(self) -> None:
        source = (
            "@decorate\n"
            "def sample(\n"
            "    first,\n"
            "    second,\n"
            "):\n"
            "    \"\"\"Summary.\n"
            "    More details.\n"
            "    \"\"\"\n"
            "    # ignored comment\n"
            "\n"
            "    total = first + second\n"
            "    return total\n"
        )
        result = analyze_python_source("sample.py", source)
        self.assertEqual(result[0].sloc, 6)
        self.assertEqual((result[0].start_line, result[0].end_line), (2, 12))

    def test_mass_formula_and_configurable_threshold(self) -> None:
        source = "def branch(flag):\n    if flag:\n        return 1\n    return 0\n"
        low_threshold = analyze_python_source("sample.py", source, complexity_threshold=1)[0]
        equal_threshold = analyze_python_source("sample.py", source, complexity_threshold=2)[0]
        self.assertEqual(low_threshold.cyclomatic_complexity, 2)
        self.assertEqual(low_threshold.sloc, 4)
        self.assertEqual(low_threshold.mass, 2 * math.sqrt(4))
        self.assertTrue(low_threshold.high_complexity)
        self.assertFalse(equal_threshold.high_complexity)

    def test_invalid_threshold_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            analyze_python_source("sample.py", "def ok():\n    pass\n", complexity_threshold=-1)


class SnapshotMetricTest(unittest.TestCase):
    def test_empty_snapshot_is_zero_safe(self) -> None:
        snapshot = aggregate_snapshot("empty", (), analyzed_file_count=0)
        self.assertEqual(snapshot.total_mass, 0.0)
        self.assertEqual(snapshot.high_complexity_mass, 0.0)
        self.assertEqual(snapshot.erosion_ratio, 0.0)
        self.assertEqual(snapshot.functions, ())

    def test_snapshot_aggregates_mass_and_stays_bounded(self) -> None:
        low = metric("low", 2, high=False)
        high = metric("high", 12, high=True)
        snapshot = aggregate_snapshot("head", (low, high), analyzed_file_count=1)
        self.assertEqual(snapshot.total_mass, 14.0)
        self.assertEqual(snapshot.high_complexity_mass, 12.0)
        self.assertEqual(snapshot.erosion_ratio, 12.0 / 14.0)
        self.assertGreaterEqual(snapshot.erosion_ratio, 0.0)
        self.assertLessEqual(snapshot.erosion_ratio, 1.0)

    def test_snapshot_order_is_deterministic(self) -> None:
        first = FunctionMetric(
            path="b.py",
            qualified_name="zeta",
            start_line=4,
            end_line=4,
            is_async=False,
            cyclomatic_complexity=1,
            sloc=1,
            mass=1.0,
            high_complexity=False,
        )
        second = FunctionMetric(
            path="a.py",
            qualified_name="alpha",
            start_line=2,
            end_line=2,
            is_async=False,
            cyclomatic_complexity=1,
            sloc=1,
            mass=1.0,
            high_complexity=False,
        )
        forward = aggregate_snapshot("head", (first, second), analyzed_file_count=2)
        reverse = aggregate_snapshot("head", (second, first), analyzed_file_count=2)
        self.assertEqual(forward, reverse)
        self.assertEqual(
            [(item.path, item.qualified_name) for item in forward.functions],
            [("a.py", "alpha"), ("b.py", "zeta")],
        )

    def test_domain_models_are_frozen(self) -> None:
        item = metric("stable", 1, high=False)
        snapshot = aggregate_snapshot("head", (item,), analyzed_file_count=1)
        with self.assertRaises(FrozenInstanceError):
            item.sloc = 2  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            snapshot.erosion_ratio = 1.0  # type: ignore[misc]

    def test_function_metric_rejects_non_finite_or_inconsistent_values(self) -> None:
        with self.assertRaises(ValueError):
            FunctionMetric(
                path="sample.py",
                qualified_name="broken",
                start_line=1,
                end_line=1,
                is_async=False,
                cyclomatic_complexity=1,
                sloc=1,
                mass=math.inf,
                high_complexity=False,
            )
        with self.assertRaises(ValueError):
            FunctionMetric(
                path="sample.py",
                qualified_name="broken",
                start_line=1,
                end_line=1,
                is_async=False,
                cyclomatic_complexity=2,
                sloc=4,
                mass=3.0,
                high_complexity=False,
            )

    def test_snapshot_rejects_non_finite_or_out_of_bounds_values(self) -> None:
        with self.assertRaises(ValueError):
            SnapshotMetric(
                source_label="broken",
                functions=(),
                total_mass=math.nan,
                high_complexity_mass=0.0,
                erosion_ratio=0.0,
                parse_failures=(),
                analyzed_file_count=0,
            )
        with self.assertRaises(ValueError):
            SnapshotMetric(
                source_label="broken",
                functions=(),
                total_mass=1.0,
                high_complexity_mass=2.0,
                erosion_ratio=2.0,
                parse_failures=(),
                analyzed_file_count=0,
            )


if __name__ == "__main__":
    unittest.main()
