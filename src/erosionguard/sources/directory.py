"""Deterministic, atomic analysis of Python source directory snapshots."""

from __future__ import annotations

import ast
from dataclasses import dataclass
import io
from pathlib import Path, PurePosixPath
import tokenize
from typing import Iterable

from erosionguard.analysis.python_ast import analyze_python_source
from erosionguard.domain.metrics import aggregate_snapshot
from erosionguard.domain.models import FunctionMetric, SnapshotMetric

DEFAULT_EXCLUDE_GLOBS = (
    "**/.git/**",
    "**/.venv/**",
    "**/venv/**",
    "**/__pycache__/**",
    "**/node_modules/**",
    "**/build/**",
    "**/dist/**",
    "**/tests/**",
    "**/migrations/**",
    "**/generated/**",
    "**/vendor/**",
)


class DirectorySnapshotError(RuntimeError):
    """Raised when a complete and trustworthy directory snapshot cannot be built."""


@dataclass(frozen=True, slots=True)
class SourceRecord:
    """One decoded Python source file with a normalized repository-relative identity."""

    path: str
    text: str
    encoding: str

    def __post_init__(self) -> None:
        if not self.path or "\\" in self.path:
            raise ValueError("source path must be normalized POSIX text")
        if not self.encoding:
            raise ValueError("source encoding must not be empty")


@dataclass(frozen=True, slots=True)
class DirectorySourceResult:
    """Immutable, deterministic output from directory source discovery."""

    source_label: str
    sources: tuple[SourceRecord, ...]
    diagnostics: tuple[str, ...]

    def __post_init__(self) -> None:
        paths = tuple(source.path for source in self.sources)
        if paths != tuple(sorted(paths)):
            raise ValueError("source records must use deterministic path order")
        if self.diagnostics != tuple(sorted(self.diagnostics)):
            raise ValueError("diagnostics must use deterministic order")


@dataclass(frozen=True, slots=True)
class DirectorySnapshotResult:
    """A complete aggregate snapshot plus non-fatal discovery diagnostics."""

    snapshot: SnapshotMetric
    diagnostics: tuple[str, ...]


def _normalized_relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _normalize_custom_globs(patterns: Iterable[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    for pattern in patterns:
        if not pattern.strip():
            raise DirectorySnapshotError("exclusion glob must not be empty")
        candidate = pattern.replace("\\", "/")
        pure = PurePosixPath(candidate)
        if pure.is_absolute() or (pure.parts and pure.parts[0].endswith(":")):
            raise DirectorySnapshotError(
                f"exclusion glob must be relative: {pattern}"
            )
        normalized.append(candidate)
    return tuple(normalized)


def _outside_diagnostic(entry: Path, relative: str) -> str:
    kind = "symlink" if entry.is_symlink() else "filesystem entry"
    return f"skipped {kind} outside root: {relative}"


def _matches_pattern(path: str, pattern: str) -> bool:
    candidate = PurePosixPath(path)
    if candidate.match(pattern):
        return True
    if pattern.startswith("**/") and candidate.match(pattern[3:]):
        return True
    return False


def _is_excluded(path: str, patterns: tuple[str, ...], *, directory: bool) -> bool:
    if any(_matches_pattern(path, pattern) for pattern in patterns):
        return True
    if directory:
        probe = f"{path}/__erosionguard_probe__"
        return any(_matches_pattern(probe, pattern) for pattern in patterns)
    return False


def _inside_root(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _error_detail(error: OSError) -> str:
    return error.strerror or str(error)


class DirectorySourceProvider:
    """Discover and decode Python files under explicit roots without escaping."""

    def __init__(
        self,
        root: str | Path,
        *,
        include_roots: Iterable[str | Path] = (".",),
        exclude_globs: Iterable[str] = (),
        max_files: int = 10_000,
    ) -> None:
        self._root = Path(root)
        self._include_roots = tuple(Path(item) for item in include_roots)
        self._exclude_globs = (
            *DEFAULT_EXCLUDE_GLOBS,
            *_normalize_custom_globs(exclude_globs),
        )
        self._max_files = max_files

    def load(self) -> DirectorySourceResult:
        root = self._resolve_root()
        include_roots = self._resolve_include_roots(root)
        candidates, diagnostics = self._discover(root, include_roots)
        sources = tuple(
            self._read_source(path, relative_path)
            for relative_path, path in candidates
        )
        return DirectorySourceResult(
            source_label=root.as_posix(),
            sources=sources,
            diagnostics=tuple(sorted(diagnostics)),
        )

    def _resolve_root(self) -> Path:
        if self._max_files < 1:
            raise DirectorySnapshotError("max_files must be at least 1")
        try:
            root = self._root.expanduser().resolve(strict=True)
        except OSError as error:
            raise DirectorySnapshotError(
                f"cannot resolve analysis root: {_error_detail(error)}"
            ) from error
        if not root.is_dir():
            raise DirectorySnapshotError(f"analysis root is not a directory: {root}")
        return root

    def _resolve_include_roots(self, root: Path) -> tuple[Path, ...]:
        if not self._include_roots:
            raise DirectorySnapshotError("at least one include root is required")
        resolved: list[Path] = []
        for configured in self._include_roots:
            candidate = configured if configured.is_absolute() else root / configured
            unchecked = candidate.resolve(strict=False)
            if not _inside_root(unchecked, root):
                raise DirectorySnapshotError(
                    f"include path is outside root: {configured.as_posix()}"
                )
            try:
                checked = candidate.resolve(strict=True)
            except OSError as error:
                raise DirectorySnapshotError(
                    f"cannot resolve include path {configured.as_posix()}: "
                    f"{_error_detail(error)}"
                ) from error
            if not _inside_root(checked, root):
                raise DirectorySnapshotError(
                    f"include path is outside root: {configured.as_posix()}"
                )
            if not checked.is_dir():
                raise DirectorySnapshotError(
                    f"include path is not a directory: {configured.as_posix()}"
                )
            resolved.append(checked)
        return tuple(
            sorted(
                set(resolved),
                key=lambda path: _normalized_relative(path, root),
            )
        )

    def _discover(
        self,
        root: Path,
        include_roots: tuple[Path, ...],
    ) -> tuple[tuple[tuple[str, Path], ...], tuple[str, ...]]:
        pending = list(include_roots)
        visited_directories: set[Path] = set()
        seen_files: set[Path] = set()
        candidates: list[tuple[str, Path]] = []
        diagnostics: set[str] = set()

        while pending:
            directory = pending.pop(0)
            try:
                resolved_directory = directory.resolve(strict=True)
            except OSError as error:
                relative = _normalized_relative(directory, root)
                raise DirectorySnapshotError(
                    f"cannot resolve {relative}: {_error_detail(error)}"
                ) from error
            if not _inside_root(resolved_directory, root):
                relative = _normalized_relative(directory, root)
                diagnostics.add(_outside_diagnostic(directory, relative))
                continue
            if resolved_directory in visited_directories:
                continue
            visited_directories.add(resolved_directory)
            try:
                entries = sorted(
                    directory.iterdir(),
                    key=lambda item: _normalized_relative(item, root),
                )
            except OSError as error:
                relative = _normalized_relative(directory, root) or "."
                raise DirectorySnapshotError(
                    f"cannot read directory {relative}: {_error_detail(error)}"
                ) from error

            for entry in entries:
                relative = _normalized_relative(entry, root)
                try:
                    resolved = entry.resolve(strict=True)
                except OSError as error:
                    raise DirectorySnapshotError(
                        f"cannot resolve {relative}: {_error_detail(error)}"
                    ) from error

                if not _inside_root(resolved, root):
                    diagnostics.add(_outside_diagnostic(entry, relative))
                    continue

                is_directory = resolved.is_dir()
                if _is_excluded(
                    relative,
                    self._exclude_globs,
                    directory=is_directory,
                ):
                    continue
                if is_directory:
                    pending.append(entry)
                    pending.sort(key=lambda item: _normalized_relative(item, root))
                    continue
                if entry.suffix != ".py" or not resolved.is_file():
                    continue
                if resolved in seen_files:
                    continue
                seen_files.add(resolved)
                candidates.append((relative, entry))
                if len(candidates) > self._max_files:
                    raise DirectorySnapshotError(
                        f"Python file limit exceeded: {self._max_files}"
                    )

        return tuple(sorted(candidates)), tuple(sorted(diagnostics))

    @staticmethod
    def _read_source(path: Path, relative_path: str) -> SourceRecord:
        try:
            data = path.read_bytes()
        except OSError as error:
            raise DirectorySnapshotError(
                f"cannot read {relative_path}: {_error_detail(error)}"
            ) from error

        try:
            encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        except (SyntaxError, UnicodeDecodeError) as error:
            raise DirectorySnapshotError(
                f"cannot detect encoding for {relative_path}: {error}"
            ) from error
        try:
            text = data.decode(encoding)
        except (LookupError, UnicodeDecodeError) as error:
            raise DirectorySnapshotError(
                f"cannot decode {relative_path} using {encoding}: {error}"
            ) from error
        return SourceRecord(path=relative_path, text=text, encoding=encoding)


def analyze_directory_snapshot(
    root: str | Path,
    *,
    include_roots: Iterable[str | Path] = (".",),
    exclude_globs: Iterable[str] = (),
    complexity_threshold: int = 10,
    source_label: str | None = None,
) -> DirectorySnapshotResult:
    """Build one atomic snapshot; any source or parse failure aborts the result."""

    if complexity_threshold < 0:
        raise ValueError("complexity_threshold must not be negative")

    loaded = DirectorySourceProvider(
        root,
        include_roots=include_roots,
        exclude_globs=exclude_globs,
    ).load()
    functions: list[FunctionMetric] = []
    for source in loaded.sources:
        try:
            functions.extend(
                analyze_python_source(
                    source.path,
                    source.text,
                    complexity_threshold=complexity_threshold,
                )
            )
        except SyntaxError as error:
            line = error.lineno or 0
            column = error.offset or 0
            raise DirectorySnapshotError(
                f"syntax error in {source.path}:{line}:{column}: {error.msg}"
            ) from error
        except tokenize.TokenError as error:
            raise DirectorySnapshotError(
                f"tokenization error in {source.path}: {error}"
            ) from error
        except (ValueError, OverflowError) as error:
            raise DirectorySnapshotError(
                f"analysis error in {source.path}: {error}"
            ) from error

    snapshot = aggregate_snapshot(
        source_label or loaded.source_label,
        functions,
        analyzed_file_count=len(loaded.sources),
        complexity_threshold=complexity_threshold,
    )
    return DirectorySnapshotResult(
        snapshot=snapshot,
        diagnostics=loaded.diagnostics,
    )
