"""Pure domain models and structural-erosion metric policy."""

from erosionguard.domain.comparison import (
    ComparisonReport,
    FunctionDelta,
    PolicyConfig,
    compare_snapshots,
)
from erosionguard.domain.models import FunctionMetric, SnapshotMetric

__all__ = [
    "ComparisonReport",
    "FunctionDelta",
    "FunctionMetric",
    "PolicyConfig",
    "SnapshotMetric",
    "compare_snapshots",
]
