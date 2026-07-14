"""Immutable domain models with finite, internally consistent metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FunctionMetric:
    """Metrics for one independently analyzed Python function-like unit."""

    path: str
    qualified_name: str
    start_line: int
    end_line: int
    is_async: bool
    cyclomatic_complexity: int
    sloc: int
    mass: float
    high_complexity: bool

    def __post_init__(self) -> None:
        if not self.path or "\\" in self.path:
            raise ValueError("path must be a normalized non-empty POSIX path")
        if not self.qualified_name:
            raise ValueError("qualified_name must not be empty")
        if self.start_line < 1 or self.end_line < self.start_line:
            raise ValueError("function line range is invalid")
        if self.cyclomatic_complexity < 1:
            raise ValueError("cyclomatic complexity must be at least 1")
        if self.sloc < 1:
            raise ValueError("SLOC must be at least 1")
        expected_mass = self.cyclomatic_complexity * math.sqrt(self.sloc)
        if not math.isfinite(self.mass) or not math.isclose(
            self.mass,
            expected_mass,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError("mass must be finite and equal CC * sqrt(SLOC)")


@dataclass(frozen=True, slots=True)
class SnapshotMetric:
    """Deterministically ordered aggregate metrics for one source snapshot."""

    source_label: str
    functions: tuple[FunctionMetric, ...]
    total_mass: float
    high_complexity_mass: float
    erosion_ratio: float
    parse_failures: tuple[str, ...]
    analyzed_file_count: int
    complexity_threshold: int = 10

    def __post_init__(self) -> None:
        if not self.source_label:
            raise ValueError("source_label must not be empty")
        if (
            isinstance(self.complexity_threshold, bool)
            or not isinstance(self.complexity_threshold, int)
            or self.complexity_threshold < 0
        ):
            raise ValueError("complexity threshold must be a non-negative integer")
        if self.analyzed_file_count < 0:
            raise ValueError("analyzed_file_count must not be negative")
        values = (self.total_mass, self.high_complexity_mass, self.erosion_ratio)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("snapshot metrics must be finite")
        if self.total_mass < 0.0 or self.high_complexity_mass < 0.0:
            raise ValueError("snapshot masses must not be negative")
        if self.high_complexity_mass > self.total_mass:
            raise ValueError("high-complexity mass cannot exceed total mass")
        if not 0.0 <= self.erosion_ratio <= 1.0:
            raise ValueError("erosion ratio must be within [0, 1]")
        if tuple(sorted(self.functions, key=function_sort_key)) != self.functions:
            raise ValueError("functions must use deterministic sort order")

        if any(
            item.high_complexity
            != (item.cyclomatic_complexity > self.complexity_threshold)
            for item in self.functions
        ):
            raise ValueError(
                "function high-complexity state does not match snapshot threshold"
            )

        expected_total = math.fsum(item.mass for item in self.functions)
        expected_high = math.fsum(
            item.mass for item in self.functions if item.high_complexity
        )
        expected_ratio = expected_high / expected_total if expected_total else 0.0
        if not math.isclose(self.total_mass, expected_total, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("total mass does not match function metrics")
        if not math.isclose(
            self.high_complexity_mass,
            expected_high,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError("high-complexity mass does not match function metrics")
        if not math.isclose(
            self.erosion_ratio,
            expected_ratio,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError("erosion ratio does not match snapshot masses")


def function_sort_key(metric: FunctionMetric) -> tuple[str, str, int, int]:
    """Return the public stable ordering key used for function metrics."""

    return (
        metric.path,
        metric.qualified_name,
        metric.start_line,
        metric.end_line,
    )
