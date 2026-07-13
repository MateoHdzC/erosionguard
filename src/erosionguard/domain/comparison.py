"""Pure comparison and policy evaluation for structural erosion snapshots."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Literal

from erosionguard.domain.models import FunctionMetric, SnapshotMetric

DeltaClassification = Literal["added", "removed", "changed", "unchanged"]


def _metric_state(metric: FunctionMetric) -> tuple[bool, int, int, float, bool]:
    return (
        metric.is_async,
        metric.cyclomatic_complexity,
        metric.sloc,
        metric.mass,
        metric.high_complexity,
    )


def _classification(
    base: FunctionMetric | None,
    head: FunctionMetric | None,
) -> DeltaClassification:
    if base is None:
        return "added"
    if head is None:
        return "removed"
    return "unchanged" if _metric_state(base) == _metric_state(head) else "changed"


@dataclass(frozen=True, slots=True)
class FunctionDelta:
    """One identity-matched function change with explicit structural deltas."""

    path: str
    qualified_name: str
    classification: DeltaClassification
    base: FunctionMetric | None
    head: FunctionMetric | None
    mass_delta: float
    cyclomatic_complexity_delta: int
    sloc_delta: int
    became_high_complexity: bool
    ceased_high_complexity: bool

    def __post_init__(self) -> None:
        if not self.path or "\\" in self.path or not self.qualified_name:
            raise ValueError("function delta identity must be normalized and non-empty")
        if self.base is None and self.head is None:
            raise ValueError("function delta requires a base or head metric")
        for metric in (self.base, self.head):
            if metric is not None and (
                metric.path != self.path
                or metric.qualified_name != self.qualified_name
            ):
                raise ValueError("function delta metrics must match its identity")

        expected_classification = _classification(self.base, self.head)
        if self.classification != expected_classification:
            raise ValueError("function delta classification is inconsistent")

        base_mass = self.base.mass if self.base is not None else 0.0
        head_mass = self.head.mass if self.head is not None else 0.0
        expected_mass_delta = head_mass - base_mass
        if not math.isfinite(self.mass_delta) or not math.isclose(
            self.mass_delta,
            expected_mass_delta,
            rel_tol=1e-12,
            abs_tol=1e-12,
        ):
            raise ValueError("function mass delta is invalid")

        base_cc = self.base.cyclomatic_complexity if self.base is not None else 0
        head_cc = self.head.cyclomatic_complexity if self.head is not None else 0
        if self.cyclomatic_complexity_delta != head_cc - base_cc:
            raise ValueError("function complexity delta is inconsistent")
        base_sloc = self.base.sloc if self.base is not None else 0
        head_sloc = self.head.sloc if self.head is not None else 0
        if self.sloc_delta != head_sloc - base_sloc:
            raise ValueError("function SLOC delta is inconsistent")

        base_high = self.base.high_complexity if self.base is not None else False
        head_high = self.head.high_complexity if self.head is not None else False
        if self.became_high_complexity != (
            self.head is not None and head_high and not base_high
        ):
            raise ValueError("became-high state is inconsistent")
        if self.ceased_high_complexity != (
            self.base is not None and base_high and not head_high
        ):
            raise ValueError("ceased-high state is inconsistent")


@dataclass(frozen=True, slots=True)
class PolicyConfig:
    """Explicit CI regression budgets applied to one comparison."""

    max_erosion_increase: float = 0.02
    max_new_high_complexity: int = 0

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_erosion_increase, bool)
            or not isinstance(self.max_erosion_increase, (int, float))
            or not math.isfinite(self.max_erosion_increase)
            or self.max_erosion_increase < 0
        ):
            raise ValueError(
                "max_erosion_increase must be finite and non-negative"
            )
        if (
            isinstance(self.max_new_high_complexity, bool)
            or not isinstance(self.max_new_high_complexity, int)
            or self.max_new_high_complexity < 0
        ):
            raise ValueError(
                "max_new_high_complexity must be a non-negative integer"
            )


@dataclass(frozen=True, slots=True)
class ComparisonReport:
    """Complete deterministic comparison and policy verdict."""

    base: SnapshotMetric
    head: SnapshotMetric
    function_deltas: tuple[FunctionDelta, ...]
    contributors: tuple[FunctionDelta, ...]
    erosion_delta: float
    total_mass_delta: float
    high_complexity_mass_delta: float
    new_high_complexity_count: int
    policy_passed: bool
    policy_reasons: tuple[str, ...]

    def __post_init__(self) -> None:
        values = (
            self.erosion_delta,
            self.total_mass_delta,
            self.high_complexity_mass_delta,
        )
        if not all(math.isfinite(value) for value in values):
            raise ValueError("comparison deltas must be finite")
        if self.base.complexity_threshold != self.head.complexity_threshold:
            raise ValueError("snapshot complexity thresholds differ")
        if self.new_high_complexity_count < 0:
            raise ValueError("new high-complexity count must not be negative")
        if self.policy_passed != (not self.policy_reasons):
            raise ValueError("policy verdict and reasons are inconsistent")

        base_by_identity = _index_functions(self.base)
        head_by_identity = _index_functions(self.head)
        expected_identities = (
            base_by_identity.keys() | head_by_identity.keys()
        )
        delta_by_identity = {
            (item.path, item.qualified_name): item
            for item in self.function_deltas
        }
        if (
            len(delta_by_identity) != len(self.function_deltas)
            or delta_by_identity.keys() != expected_identities
        ):
            raise ValueError(
                "function deltas do not provide exact snapshot identity coverage"
            )
        for identity, delta in delta_by_identity.items():
            if (
                delta.base != base_by_identity.get(identity)
                or delta.head != head_by_identity.get(identity)
            ):
                raise ValueError(
                    "function delta does not match source snapshot metrics"
                )

        expected_function_order = tuple(
            sorted(
                self.function_deltas,
                key=lambda item: (item.path, item.qualified_name),
            )
        )
        if self.function_deltas != expected_function_order:
            raise ValueError("function deltas must use deterministic identity order")
        expected_contributors = tuple(
            sorted(
                (
                    item
                    for item in self.function_deltas
                    if item.classification != "unchanged" and item.mass_delta > 0
                ),
                key=lambda item: (
                    -item.mass_delta,
                    item.path,
                    item.qualified_name,
                ),
            )
        )
        if self.contributors != expected_contributors:
            raise ValueError("contributors are incomplete or incorrectly ordered")

        expected_erosion = self.head.erosion_ratio - self.base.erosion_ratio
        expected_total = self.head.total_mass - self.base.total_mass
        expected_high = (
            self.head.high_complexity_mass
            - self.base.high_complexity_mass
        )
        for actual, expected, label in (
            (self.erosion_delta, expected_erosion, "erosion"),
            (self.total_mass_delta, expected_total, "total mass"),
            (
                self.high_complexity_mass_delta,
                expected_high,
                "high-complexity mass",
            ),
        ):
            if not math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError(f"{label} delta is inconsistent")

        expected_new_high = sum(
            item.became_high_complexity for item in self.function_deltas
        )
        if self.new_high_complexity_count != expected_new_high:
            raise ValueError("new high-complexity count is inconsistent")


def _index_functions(
    snapshot: SnapshotMetric,
) -> dict[tuple[str, str], FunctionMetric]:
    indexed: dict[tuple[str, str], FunctionMetric] = {}
    for metric in snapshot.functions:
        identity = (metric.path, metric.qualified_name)
        if identity in indexed:
            raise ValueError(
                "duplicate function identity: "
                f"{metric.path}:{metric.qualified_name}"
            )
        indexed[identity] = metric
    return indexed


def _build_delta(
    path: str,
    qualified_name: str,
    base: FunctionMetric | None,
    head: FunctionMetric | None,
) -> FunctionDelta:
    base_mass = base.mass if base is not None else 0.0
    head_mass = head.mass if head is not None else 0.0
    base_cc = base.cyclomatic_complexity if base is not None else 0
    head_cc = head.cyclomatic_complexity if head is not None else 0
    base_sloc = base.sloc if base is not None else 0
    head_sloc = head.sloc if head is not None else 0
    base_high = base.high_complexity if base is not None else False
    head_high = head.high_complexity if head is not None else False
    return FunctionDelta(
        path=path,
        qualified_name=qualified_name,
        classification=_classification(base, head),
        base=base,
        head=head,
        mass_delta=head_mass - base_mass,
        cyclomatic_complexity_delta=head_cc - base_cc,
        sloc_delta=head_sloc - base_sloc,
        became_high_complexity=(
            head is not None and head_high and not base_high
        ),
        ceased_high_complexity=(
            base is not None and base_high and not head_high
        ),
    )


def compare_snapshots(
    base: SnapshotMetric,
    head: SnapshotMetric,
    policy: PolicyConfig | None = None,
) -> ComparisonReport:
    """Match exact identities, calculate regressions, and evaluate policy."""

    if base.complexity_threshold != head.complexity_threshold:
        raise ValueError("snapshot complexity thresholds differ")
    policy = policy or PolicyConfig()
    base_by_identity = _index_functions(base)
    head_by_identity = _index_functions(head)
    identities = sorted(base_by_identity.keys() | head_by_identity.keys())
    function_deltas = tuple(
        _build_delta(
            path,
            qualified_name,
            base_by_identity.get((path, qualified_name)),
            head_by_identity.get((path, qualified_name)),
        )
        for path, qualified_name in identities
    )
    contributors = tuple(
        sorted(
            (
                item
                for item in function_deltas
                if item.classification != "unchanged" and item.mass_delta > 0
            ),
            key=lambda item: (
                -item.mass_delta,
                item.path,
                item.qualified_name,
            ),
        )
    )

    erosion_delta = head.erosion_ratio - base.erosion_ratio
    new_high_count = sum(
        item.became_high_complexity for item in function_deltas
    )
    reasons: list[str] = []
    if erosion_delta > policy.max_erosion_increase:
        reasons.append(
            f"erosion increase {erosion_delta:.6f} exceeds maximum "
            f"{policy.max_erosion_increase:.6f}"
        )
    if new_high_count > policy.max_new_high_complexity:
        reasons.append(
            f"new high-complexity functions {new_high_count} exceeds maximum "
            f"{policy.max_new_high_complexity}"
        )

    return ComparisonReport(
        base=base,
        head=head,
        function_deltas=function_deltas,
        contributors=contributors,
        erosion_delta=erosion_delta,
        total_mass_delta=head.total_mass - base.total_mass,
        high_complexity_mass_delta=(
            head.high_complexity_mass - base.high_complexity_mass
        ),
        new_high_complexity_count=new_high_count,
        policy_passed=not reasons,
        policy_reasons=tuple(reasons),
    )
