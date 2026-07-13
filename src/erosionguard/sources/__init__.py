"""Immutable directory and Git source providers."""

from erosionguard.sources.directory import (
    DEFAULT_EXCLUDE_GLOBS,
    DirectorySnapshotError,
    DirectorySnapshotResult,
    DirectorySourceProvider,
    DirectorySourceResult,
    SourceRecord,
    analyze_directory_snapshot,
)
from erosionguard.sources.git import (
    GitCommandResult,
    GitCommandRunner,
    GitSnapshotError,
    GitSnapshotResult,
    GitSourceProvider,
    GitSourceResult,
    SubprocessGitCommandRunner,
    analyze_git_snapshot,
)

__all__ = [
    "DEFAULT_EXCLUDE_GLOBS",
    "DirectorySnapshotError",
    "DirectorySnapshotResult",
    "DirectorySourceProvider",
    "DirectorySourceResult",
    "GitCommandResult",
    "GitCommandRunner",
    "GitSnapshotError",
    "GitSnapshotResult",
    "GitSourceProvider",
    "GitSourceResult",
    "SourceRecord",
    "SubprocessGitCommandRunner",
    "analyze_directory_snapshot",
    "analyze_git_snapshot",
]
