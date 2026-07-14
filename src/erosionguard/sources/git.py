"""Load and analyze immutable Git commit snapshots from one in-memory archive."""

from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tokenize
from typing import Iterable, Protocol

from erosionguard.analysis.python_ast import analyze_python_source
from erosionguard.domain.metrics import aggregate_snapshot
from erosionguard.domain.models import FunctionMetric, SnapshotMetric
from erosionguard.sources.directory import (
    DEFAULT_EXCLUDE_GLOBS,
    SourceRecord,
    _is_excluded,
    _normalize_custom_globs,
)

DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
DEFAULT_MAX_MEMBER_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_FILES = 10_000
_COMMIT_ID = re.compile(r"^[0-9a-fA-F]{40,64}$")
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


class GitSnapshotError(RuntimeError):
    """Raised when an immutable Git snapshot cannot be loaded completely."""


@dataclass(frozen=True, slots=True)
class GitCommandResult:
    """Captured binary result from one Git subprocess."""

    returncode: int
    stdout: bytes
    stderr: bytes


class GitCommandRunner(Protocol):
    """Test seam for executing Git without shell interpolation."""

    def run(
        self,
        arguments: tuple[str, ...],
        *,
        cwd: Path,
        timeout_seconds: float,
    ) -> GitCommandResult:
        """Execute one argument-array command and capture binary output."""


class SubprocessGitCommandRunner:
    """Production Git runner with closed stdin and bounded execution."""

    def run(
        self,
        arguments: tuple[str, ...],
        *,
        cwd: Path,
        timeout_seconds: float,
    ) -> GitCommandResult:
        try:
            completed = subprocess.run(
                list(arguments),
                cwd=cwd,
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise GitSnapshotError(
                f"git command timed out after {timeout_seconds:g} seconds"
            ) from error
        except OSError as error:
            detail = error.strerror or str(error)
            raise GitSnapshotError(f"cannot execute git: {detail}") from error
        return GitCommandResult(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )


@dataclass(frozen=True, slots=True)
class GitSourceResult:
    """Decoded Python sources from one resolved commit archive."""

    resolved_commit: str
    sources: tuple[SourceRecord, ...]

    def __post_init__(self) -> None:
        if not _COMMIT_ID.fullmatch(self.resolved_commit):
            raise ValueError("resolved_commit must be a full hexadecimal object id")
        paths = tuple(source.path for source in self.sources)
        if paths != tuple(sorted(paths)):
            raise ValueError("Git source records must use deterministic path order")


@dataclass(frozen=True, slots=True)
class GitSnapshotResult:
    """Aggregate metrics tied to the exact commit object that was analyzed."""

    resolved_commit: str
    snapshot: SnapshotMetric


def _command_error(operation: str, result: GitCommandResult) -> GitSnapshotError:
    detail = result.stderr.decode("utf-8", errors="replace").strip()
    if not detail:
        detail = f"git exited with code {result.returncode}"
    return GitSnapshotError(f"{operation}: {detail}")


def _safe_member_path(name: str, *, directory: bool) -> str:
    candidate = name[:-1] if directory and name.endswith("/") else name
    parts = candidate.split("/")
    if (
        not candidate
        or "\x00" in candidate
        or "\\" in candidate
        or candidate.startswith("/")
        or _WINDOWS_DRIVE.match(candidate)
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise GitSnapshotError(f"unsafe archive member path: {name}")
    normalized = PurePosixPath(candidate)
    if normalized.is_absolute() or normalized.as_posix() != candidate:
        raise GitSnapshotError(f"unsafe archive member path: {name}")
    return candidate


def _normalize_include_roots(values: Iterable[str]) -> tuple[str, ...]:
    roots: set[str] = set()
    for value in values:
        normalized = value.replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            not normalized
            or path.is_absolute()
            or ".." in path.parts
            or (path.parts and path.parts[0].endswith(":"))
        ):
            raise GitSnapshotError(f"invalid Git include root: {value}")
        roots.add(path.as_posix())
    if not roots:
        raise GitSnapshotError("at least one Git include root is required")
    return tuple(sorted(roots))


def _is_included(path: str, roots: tuple[str, ...]) -> bool:
    return any(
        root == "." or path == root or path.startswith(f"{root}/")
        for root in roots
    )


class GitSourceProvider:
    """Resolve one ref and load its Python files through one Git archive."""

    def __init__(
        self,
        repository: str | Path,
        *,
        runner: GitCommandRunner | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        include_roots: Iterable[str] = (".",),
        exclude_globs: Iterable[str] = (),
        max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
        max_member_bytes: int = DEFAULT_MAX_MEMBER_BYTES,
        max_files: int = DEFAULT_MAX_FILES,
    ) -> None:
        self._repository = Path(repository)
        self._runner = runner or SubprocessGitCommandRunner()
        self._timeout_seconds = timeout_seconds
        self._include_roots = _normalize_include_roots(include_roots)
        self._exclude_globs = (
            *DEFAULT_EXCLUDE_GLOBS,
            *_normalize_custom_globs(exclude_globs),
        )
        self._max_archive_bytes = max_archive_bytes
        self._max_member_bytes = max_member_bytes
        self._max_files = max_files

    def load(self, ref: str) -> GitSourceResult:
        repository = self._resolve_repository()
        self._validate_limits()
        resolved_commit = self._resolve_ref(repository, ref)
        archive = self._load_archive(repository, resolved_commit)
        sources = self._read_archive(archive)
        return GitSourceResult(
            resolved_commit=resolved_commit,
            sources=sources,
        )

    def _resolve_repository(self) -> Path:
        try:
            repository = self._repository.expanduser().resolve(strict=True)
        except OSError as error:
            detail = error.strerror or str(error)
            raise GitSnapshotError(f"cannot access repository: {detail}") from error
        if not repository.is_dir():
            raise GitSnapshotError(f"repository is not a directory: {repository}")
        return repository

    def _validate_limits(self) -> None:
        if self._timeout_seconds <= 0:
            raise GitSnapshotError("timeout_seconds must be greater than zero")
        if self._max_archive_bytes < 0:
            raise GitSnapshotError("max_archive_bytes must not be negative")
        if self._max_member_bytes < 0:
            raise GitSnapshotError("max_member_bytes must not be negative")
        if self._max_files < 0:
            raise GitSnapshotError("max_files must not be negative")

    def _resolve_ref(self, repository: Path, ref: str) -> str:
        result = self._runner.run(
            ("git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"),
            cwd=repository,
            timeout_seconds=self._timeout_seconds,
        )
        if result.returncode != 0:
            raise _command_error(f"cannot resolve ref {ref}", result)
        try:
            resolved = result.stdout.decode("ascii").strip()
        except UnicodeDecodeError as error:
            raise GitSnapshotError("git returned a non-ASCII commit id") from error
        if not _COMMIT_ID.fullmatch(resolved):
            raise GitSnapshotError(f"git returned invalid commit id: {resolved!r}")
        return resolved.lower()

    def _load_archive(self, repository: Path, resolved_commit: str) -> bytes:
        result = self._runner.run(
            ("git", "archive", "--format=tar", resolved_commit),
            cwd=repository,
            timeout_seconds=self._timeout_seconds,
        )
        if result.returncode != 0:
            raise _command_error(f"cannot archive commit {resolved_commit}", result)
        if len(result.stdout) > self._max_archive_bytes:
            raise GitSnapshotError(
                f"archive byte limit exceeded: {self._max_archive_bytes}"
            )
        return result.stdout

    def _read_archive(self, archive_bytes: bytes) -> tuple[SourceRecord, ...]:
        sources: list[SourceRecord] = []
        seen_paths: set[str] = set()
        try:
            with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as archive:
                for member in archive:
                    path = _safe_member_path(member.name, directory=member.isdir())
                    if path in seen_paths:
                        raise GitSnapshotError(f"duplicate archive member path: {path}")
                    seen_paths.add(path)
                    if not path.endswith(".py"):
                        continue
                    if not member.isreg():
                        raise GitSnapshotError(
                            f"Python archive member is not a regular file: {path}"
                        )
                    if not _is_included(path, self._include_roots):
                        continue
                    if _is_excluded(path, self._exclude_globs, directory=False):
                        continue
                    if member.size > self._max_member_bytes:
                        raise GitSnapshotError(
                            f"member size limit exceeded for {path}: "
                            f"{self._max_member_bytes}"
                        )
                    if len(sources) >= self._max_files:
                        raise GitSnapshotError(
                            f"Python file limit exceeded: {self._max_files}"
                        )
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        raise GitSnapshotError(
                            f"cannot extract regular archive member: {path}"
                        )
                    data = extracted.read(self._max_member_bytes + 1)
                    if len(data) != member.size:
                        raise GitSnapshotError(
                            f"archive member size mismatch for {path}"
                        )
                    sources.append(self._decode_source(data, path))
        except GitSnapshotError:
            raise
        except (tarfile.TarError, EOFError, OSError) as error:
            raise GitSnapshotError(f"invalid Git archive: {error}") from error
        return tuple(sorted(sources, key=lambda source: source.path))

    @staticmethod
    def _decode_source(data: bytes, path: str) -> SourceRecord:
        try:
            encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        except (SyntaxError, UnicodeDecodeError) as error:
            raise GitSnapshotError(
                f"cannot detect encoding for {path}: {error}"
            ) from error
        try:
            text = data.decode(encoding)
        except (LookupError, UnicodeDecodeError) as error:
            raise GitSnapshotError(
                f"cannot decode {path} using {encoding}: {error}"
            ) from error
        return SourceRecord(path=path, text=text, encoding=encoding)


def analyze_git_snapshot(
    repository: str | Path,
    ref: str,
    *,
    runner: GitCommandRunner | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    include_roots: Iterable[str] = (".",),
    exclude_globs: Iterable[str] = (),
    complexity_threshold: int = 10,
) -> GitSnapshotResult:
    """Analyze one exact commit without consulting or mutating the worktree."""

    if complexity_threshold < 0:
        raise ValueError("complexity_threshold must not be negative")
    loaded = GitSourceProvider(
        repository,
        runner=runner,
        timeout_seconds=timeout_seconds,
        include_roots=include_roots,
        exclude_globs=exclude_globs,
    ).load(ref)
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
            raise GitSnapshotError(
                f"syntax error in {source.path}:{line}:{column}: {error.msg}"
            ) from error
        except tokenize.TokenError as error:
            raise GitSnapshotError(
                f"tokenization error in {source.path}: {error}"
            ) from error
        except (ValueError, OverflowError) as error:
            raise GitSnapshotError(
                f"analysis error in {source.path}: {error}"
            ) from error

    snapshot = aggregate_snapshot(
        loaded.resolved_commit,
        functions,
        analyzed_file_count=len(loaded.sources),
        complexity_threshold=complexity_threshold,
    )
    return GitSnapshotResult(
        resolved_commit=loaded.resolved_commit,
        snapshot=snapshot,
    )
