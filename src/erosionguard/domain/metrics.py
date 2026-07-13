"""Structural mass and snapshot aggregation policy."""

from __future__ import annotations

from collections.abc import Iterable
import math

from erosionguard.domain.models import FunctionMetric, SnapshotMetric, function_sort_key


def calculate_mass(cyclomatic_complexity: int, sloc: int) -> float:
    """Calculate finite structural mass as CC multiplied by sqrt(SLOC)."""

    if cyclomatic_complexity < 1:
        raise ValueError("cyclomatic complexity must be at least 1")
    if sloc < 1:
        raise ValueError("SLOC must be at least 1")
    mass = cyclomatic_complexity * math.sqrt(sloc)
    if not math.isfinite(mass):
        raise ValueError("calculated mass must be finite")
    return mass


def aggregate_snapshot(
    source_label: str,
    functions: Iterable[FunctionMetric],
    *,
    analyzed_file_count: int,
    parse_failures: Iterable[str] = (),
    complexity_threshold: int = 10,
) -> SnapshotMetric:
    """Aggregate functions into a deterministic, zero-safe snapshot metric."""

    ordered = tuple(sorted(functions, key=function_sort_key))
    total_mass = math.fsum(item.mass for item in ordered)
    high_mass = math.fsum(item.mass for item in ordered if item.high_complexity)
    erosion_ratio = high_mass / total_mass if total_mass else 0.0
    return SnapshotMetric(
        source_label=source_label,
        functions=ordered,
        total_mass=total_mass,
        high_complexity_mass=high_mass,
        erosion_ratio=erosion_ratio,
        parse_failures=tuple(parse_failures),
        analyzed_file_count=analyzed_file_count,
        complexity_threshold=complexity_threshold,
    )
