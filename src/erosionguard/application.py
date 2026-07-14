"""Application orchestration between configuration, sources, and domain policy."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from erosionguard.config import ErosionGuardConfig
from erosionguard.domain.comparison import ComparisonReport, PolicyConfig, compare_snapshots
from erosionguard.domain.models import SnapshotMetric
from erosionguard.sources.directory import analyze_directory_snapshot
from erosionguard.sources.git import analyze_git_snapshot


@dataclass(frozen=True, slots=True)
class SnapshotRun:
    """One analyzed snapshot plus non-fatal diagnostics."""

    snapshot: SnapshotMetric
    diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ComparisonRun:
    """One comparison plus non-fatal diagnostics from either source."""

    report: ComparisonReport
    diagnostics: tuple[str, ...] = ()


def _policy(config: ErosionGuardConfig) -> PolicyConfig:
    return PolicyConfig(
        max_erosion_increase=config.max_erosion_increase,
        max_new_high_complexity=config.max_new_high_complexity,
    )


def analyze_directory(path: str | Path, config: ErosionGuardConfig) -> SnapshotRun:
    """Analyze one working directory snapshot."""

    result = analyze_directory_snapshot(
        path,
        include_roots=config.include,
        exclude_globs=config.exclude,
        complexity_threshold=config.complexity_threshold,
    )
    return SnapshotRun(result.snapshot, result.diagnostics)


def analyze_git(
    repository: str | Path,
    ref: str,
    config: ErosionGuardConfig,
) -> SnapshotRun:
    """Analyze one immutable Git ref."""

    result = analyze_git_snapshot(
        repository,
        ref,
        include_roots=config.include,
        exclude_globs=config.exclude,
        complexity_threshold=config.complexity_threshold,
    )
    return SnapshotRun(result.snapshot)


def compare_directories(
    base_path: str | Path,
    head_path: str | Path,
    config: ErosionGuardConfig,
) -> ComparisonRun:
    """Compare two independent directory snapshots with one metric policy."""

    base = analyze_directory(base_path, config)
    head = analyze_directory(head_path, config)
    diagnostics = tuple(
        [f"base: {item}" for item in base.diagnostics]
        + [f"head: {item}" for item in head.diagnostics]
    )
    return ComparisonRun(
        compare_snapshots(base.snapshot, head.snapshot, _policy(config)),
        diagnostics,
    )


def compare_git(
    repository: str | Path,
    base_ref: str,
    head_ref: str,
    config: ErosionGuardConfig,
) -> ComparisonRun:
    """Compare two immutable refs without consulting the working tree."""

    base = analyze_git(repository, base_ref, config)
    head = analyze_git(repository, head_ref, config)
    return ComparisonRun(
        compare_snapshots(base.snapshot, head.snapshot, _policy(config))
    )
