"""Concise terminal reports backed by the same domain results as JSON."""

from __future__ import annotations

from collections.abc import Iterable

from erosionguard.domain.comparison import ComparisonReport
from erosionguard.domain.models import SnapshotMetric
from erosionguard.reporting.json_report import round_half_even


def _number(value: float) -> str:
    return f"{round_half_even(value):.6f}"


def render_snapshot_human(
    snapshot: SnapshotMetric,
    *,
    diagnostics: Iterable[str] = (),
) -> str:
    """Render a snapshot summary suitable for an interactive terminal."""

    lines = [
        f"ErosionGuard snapshot: {snapshot.source_label}",
        (
            f"Files: {snapshot.analyzed_file_count} | "
            f"Functions: {len(snapshot.functions)} | "
            f"Threshold: CC > {snapshot.complexity_threshold}"
        ),
        (
            f"Total mass: {_number(snapshot.total_mass)} | "
            f"High-complexity mass: {_number(snapshot.high_complexity_mass)} | "
            f"Erosion: {_number(snapshot.erosion_ratio)}"
        ),
    ]
    for diagnostic in diagnostics:
        lines.append(f"Warning: {diagnostic}")
    return "\n".join(lines) + "\n"


def render_comparison_human(report: ComparisonReport) -> str:
    """Render comparison deltas, contributors, and the policy verdict."""

    lines = [
        (
            f"ErosionGuard comparison: {report.base.source_label} -> "
            f"{report.head.source_label}"
        ),
        (
            f"Erosion delta: {_number(report.erosion_delta)} | "
            f"Mass delta: {_number(report.total_mass_delta)} | "
            f"High-complexity mass delta: "
            f"{_number(report.high_complexity_mass_delta)}"
        ),
        f"New high-complexity functions: {report.new_high_complexity_count}",
        f"Policy: {'PASS' if report.policy_passed else 'FAIL'}",
    ]
    for reason in report.policy_reasons:
        lines.append(f"Reason: {reason}")
    if report.contributors:
        lines.append("Contributors:")
        for item in report.contributors:
            lines.append(
                f"  {item.path}:{item.qualified_name} "
                f"mass {item.mass_delta:+.6f} "
                f"CC {item.cyclomatic_complexity_delta:+d} "
                f"SLOC {item.sloc_delta:+d}"
            )
    else:
        lines.append("Contributors: none")
    return "\n".join(lines) + "\n"
