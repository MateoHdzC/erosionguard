"""Stable JSON schema version 1 for ErosionGuard results."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any

from erosionguard.domain.comparison import ComparisonReport, FunctionDelta
from erosionguard.domain.models import FunctionMetric, SnapshotMetric

SCHEMA_VERSION = 1
_QUANTUM = Decimal("0.000001")


def round_half_even(value: float) -> float:
    """Round one finite value to six decimal places using decimal half-even."""

    if not math.isfinite(value):
        raise ValueError("report values must be finite")
    with localcontext() as context:
        context.prec = 400
        rounded = Decimal(str(value)).quantize(_QUANTUM, rounding=ROUND_HALF_EVEN)
    result = float(rounded)
    if not math.isfinite(result):
        raise ValueError("rounded report value must be finite")
    return result


def _function(metric: FunctionMetric) -> dict[str, Any]:
    return {
        "async": metric.is_async,
        "cyclomatic_complexity": metric.cyclomatic_complexity,
        "end_line": metric.end_line,
        "high_complexity": metric.high_complexity,
        "mass": round_half_even(metric.mass),
        "path": metric.path,
        "qualified_name": metric.qualified_name,
        "sloc": metric.sloc,
        "start_line": metric.start_line,
    }


def _snapshot(snapshot: SnapshotMetric) -> dict[str, Any]:
    return {
        "analyzed_file_count": snapshot.analyzed_file_count,
        "complexity_threshold": snapshot.complexity_threshold,
        "erosion_ratio": round_half_even(snapshot.erosion_ratio),
        "functions": [_function(item) for item in snapshot.functions],
        "high_complexity_mass": round_half_even(snapshot.high_complexity_mass),
        "parse_failures": list(snapshot.parse_failures),
        "source_label": snapshot.source_label,
        "total_mass": round_half_even(snapshot.total_mass),
    }


def _delta(delta: FunctionDelta) -> dict[str, Any]:
    return {
        "base": _function(delta.base) if delta.base is not None else None,
        "became_high_complexity": delta.became_high_complexity,
        "ceased_high_complexity": delta.ceased_high_complexity,
        "classification": delta.classification,
        "cyclomatic_complexity_delta": delta.cyclomatic_complexity_delta,
        "head": _function(delta.head) if delta.head is not None else None,
        "mass_delta": round_half_even(delta.mass_delta),
        "path": delta.path,
        "qualified_name": delta.qualified_name,
        "sloc_delta": delta.sloc_delta,
    }


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ) + "\n"


def render_snapshot_json(
    snapshot: SnapshotMetric,
    *,
    diagnostics: Iterable[str] = (),
) -> str:
    """Render a complete snapshot as deterministic schema-v1 JSON."""

    return _dump(
        {
            "diagnostics": list(diagnostics),
            "kind": "snapshot",
            "schema_version": SCHEMA_VERSION,
            "snapshot": _snapshot(snapshot),
        }
    )


def render_comparison_json(report: ComparisonReport) -> str:
    """Render a comparison and policy verdict as schema-v1 JSON."""

    return _dump(
        {
            "comparison": {
                "base": _snapshot(report.base),
                "contributors": [_delta(item) for item in report.contributors],
                "erosion_delta": round_half_even(report.erosion_delta),
                "function_deltas": [_delta(item) for item in report.function_deltas],
                "head": _snapshot(report.head),
                "high_complexity_mass_delta": round_half_even(
                    report.high_complexity_mass_delta
                ),
                "new_high_complexity_count": report.new_high_complexity_count,
                "policy": {
                    "passed": report.policy_passed,
                    "reasons": list(report.policy_reasons),
                },
                "total_mass_delta": round_half_even(report.total_mass_delta),
            },
            "kind": "comparison",
            "schema_version": SCHEMA_VERSION,
        }
    )
