from __future__ import annotations

from dataclasses import FrozenInstanceError
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from erosionguard.sources.git import (
    GitCommandResult,
    GitSnapshotError,
    GitSourceProvider,
    SubprocessGitCommandRunner,
    analyze_git_snapshot,
)


COMMIT = "a" * 40


class FakeRunner:
    def __init__(self, responses: list[GitCommandResult]) -> None:
        self.responses = responses
        self.calls: list[tuple[tuple[str, ...], Path, float]] = []

    def run(
        self,
        arguments: tuple[str, ...],
        *,
        cwd: Path,
        timeout_seconds: float,
    ) -> GitCommandResult:
        self.calls.append((arguments, cwd, timeout_seconds))
        return self.responses.pop(0)


def tar_bytes(
    entries: list[tuple[str, bytes, bytes | None]],
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data, kind in entries:
            member = tarfile.TarInfo(name)
            member.type = kind or tarfile.REGTYPE
            member.size = len(data) if member.isreg() else 0
            if member.issym():
                member.linkname = "target.py"
            archive.addfile(member, io.BytesIO(data) if member.isreg() else None)
    return buffer.getvalue()


def successful_runner(archive: bytes) -> FakeRunner:
    return FakeRunner(
        [
            GitCommandResult(0, f"{COMMIT}\n".encode(), b""),
            GitCommandResult(0, archive, b""),
        ]
    )


class GitRunnerTest(unittest.TestCase):
    def test_subprocess_runner_uses_exact_safe_options(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["git", "status"],
            returncode=0,
            stdout=b"output",
            stderr=b"",
        )
        with patch("subprocess.run", return_value=completed) as invoked:
            result = SubprocessGitCommandRunner().run(
                ("git", "status", "--porcelain"),
                cwd=Path("repo"),
                timeout_seconds=12.5,
            )

        self.assertEqual(result, GitCommandResult(0, b"output", b""))
        invoked.assert_called_once_with(
            ["git", "status", "--porcelain"],
            cwd=Path("repo"),
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=12.5,
            check=False,
        )

    def test_subprocess_failures_are_mapped_clearly(self) -> None:
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(["git"], timeout=2),
        ):
            with self.assertRaisesRegex(GitSnapshotError, "timed out after 2"):
                SubprocessGitCommandRunner().run(
                    ("git", "archive"),
                    cwd=Path("."),
                    timeout_seconds=2,
                )
        with patch("subprocess.run", side_effect=FileNotFoundError("missing")):
            with self.assertRaisesRegex(GitSnapshotError, "cannot execute git"):
                SubprocessGitCommandRunner().run(
                    ("git", "archive"),
                    cwd=Path("."),
                    timeout_seconds=2,
                )


class GitSourceProviderTest(unittest.TestCase):
    def test_exact_commands_and_single_archive_process_per_ref(self) -> None:
        archive = tar_bytes([("sample.py", b"def sample():\n    pass\n", None)])
        runner = successful_runner(archive)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = GitSourceProvider(root, runner=runner, timeout_seconds=7).load(
                "feature"
            )

        self.assertEqual(result.resolved_commit, COMMIT)
        self.assertEqual([source.path for source in result.sources], ["sample.py"])
        self.assertEqual(
            [call[0] for call in runner.calls],
            [
                (
                    "git",
                    "rev-parse",
                    "--verify",
                    "--end-of-options",
                    "feature^{commit}",
                ),
                ("git", "archive", "--format=tar", COMMIT),
            ],
        )
        self.assertEqual([call[2] for call in runner.calls], [7, 7])

    def test_command_failures_and_invalid_resolved_ref_are_clear(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            failed = FakeRunner([GitCommandResult(128, b"", b"fatal: bad revision\n")])
            with self.assertRaisesRegex(
                GitSnapshotError,
                "cannot resolve ref missing: fatal: bad revision",
            ):
                GitSourceProvider(root, runner=failed).load("missing")

            malformed = FakeRunner([GitCommandResult(0, b"not-a-commit\n", b"")])
            with self.assertRaisesRegex(GitSnapshotError, "invalid commit id"):
                GitSourceProvider(root, runner=malformed).load("HEAD")

    def test_non_python_empty_archive_is_zero_source_result(self) -> None:
        archive = tar_bytes(
            [
                ("README.md", b"docs", None),
                ("assets/data.json", b"{}", None),
            ]
        )
        runner = successful_runner(archive)
        with tempfile.TemporaryDirectory() as temporary:
            result = GitSourceProvider(temporary, runner=runner).load("HEAD")

        self.assertEqual(result.sources, ())
        self.assertEqual(result.resolved_commit, COMMIT)

    def test_exclusions_encoding_and_order_are_deterministic(self) -> None:
        archive = tar_bytes(
            [
                ("zeta.py", b"def zeta():\n    pass\n", None),
                (
                    "pkg/latin.py",
                    "# coding: latin-1\n\ndef olé():\n    return 'sí'\n".encode(
                        "latin-1"
                    ),
                    None,
                ),
                ("tests/skip.py", b"def skip():\n    pass\n", None),
                ("pkg/custom.py", b"def custom():\n    pass\n", None),
            ]
        )
        runner = successful_runner(archive)
        with tempfile.TemporaryDirectory() as temporary:
            result = GitSourceProvider(
                temporary,
                runner=runner,
                exclude_globs=(r"pkg\custom.py",),
            ).load("HEAD")

        self.assertEqual(
            [(source.path, source.encoding) for source in result.sources],
            [("pkg/latin.py", "iso-8859-1"), ("zeta.py", "utf-8")],
        )

    def test_include_roots_limit_files_and_reject_unsafe_paths(self) -> None:
        archive = tar_bytes(
            [
                ("pkg/kept.py", b"def kept():\n    pass\n", None),
                ("other.py", b"def other():\n    pass\n", None),
            ]
        )
        with tempfile.TemporaryDirectory() as temporary:
            result = GitSourceProvider(
                temporary,
                runner=successful_runner(archive),
                include_roots=("pkg",),
            ).load("HEAD")
            self.assertEqual([source.path for source in result.sources], ["pkg/kept.py"])
            with self.assertRaisesRegex(GitSnapshotError, "invalid Git include root"):
                GitSourceProvider(
                    temporary,
                    runner=successful_runner(archive),
                    include_roots=("../outside",),
                )

    def test_malicious_member_paths_are_rejected(self) -> None:
        malicious = (
            "../escape.py",
            "/absolute.py",
            r"C:\drive.py",
            r"pkg\backslash.py",
            "pkg/../traversal.py",
            "./dot.py",
            "pkg//empty.py",
        )
        for name in malicious:
            with self.subTest(name=name):
                archive = tar_bytes([(name, b"def bad():\n    pass\n", None)])
                runner = successful_runner(archive)
                with tempfile.TemporaryDirectory() as temporary:
                    with self.assertRaisesRegex(
                        GitSnapshotError,
                        "unsafe archive member path",
                    ):
                        GitSourceProvider(temporary, runner=runner).load("HEAD")

    def test_python_non_regular_members_are_rejected(self) -> None:
        for kind in (tarfile.SYMTYPE, tarfile.DIRTYPE):
            with self.subTest(kind=kind):
                archive = tar_bytes([("malicious.py", b"", kind)])
                runner = successful_runner(archive)
                with tempfile.TemporaryDirectory() as temporary:
                    with self.assertRaisesRegex(
                        GitSnapshotError,
                        "Python archive member is not a regular file",
                    ):
                        GitSourceProvider(temporary, runner=runner).load("HEAD")

    def test_archive_member_and_file_count_boundaries(self) -> None:
        one = tar_bytes([("a.py", b"x", None)])
        two = tar_bytes([("a.py", b"x", None), ("b.py", b"y", None)])
        with tempfile.TemporaryDirectory() as temporary:
            exact_archive = GitSourceProvider(
                temporary,
                runner=successful_runner(one),
                max_archive_bytes=len(one),
                max_member_bytes=1,
                max_files=1,
            ).load("HEAD")
            self.assertEqual(len(exact_archive.sources), 1)

            with self.assertRaisesRegex(GitSnapshotError, "archive byte limit"):
                GitSourceProvider(
                    temporary,
                    runner=successful_runner(one),
                    max_archive_bytes=len(one) - 1,
                ).load("HEAD")
            with self.assertRaisesRegex(GitSnapshotError, "member size limit"):
                GitSourceProvider(
                    temporary,
                    runner=successful_runner(one),
                    max_member_bytes=0,
                ).load("HEAD")
            with self.assertRaisesRegex(GitSnapshotError, "Python file limit"):
                GitSourceProvider(
                    temporary,
                    runner=successful_runner(two),
                    max_files=1,
                ).load("HEAD")

    def test_empty_and_malformed_archives_are_handled_explicitly(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            empty = GitSourceProvider(
                temporary,
                runner=successful_runner(tar_bytes([])),
            ).load("HEAD")
            self.assertEqual(empty.sources, ())

            with self.assertRaisesRegex(GitSnapshotError, "invalid Git archive"):
                GitSourceProvider(
                    temporary,
                    runner=successful_runner(b"not a tar archive"),
                ).load("HEAD")

    def test_archive_command_failure_is_mapped_clearly(self) -> None:
        runner = FakeRunner(
            [
                GitCommandResult(0, f"{COMMIT}\n".encode(), b""),
                GitCommandResult(128, b"", b"fatal: archive failed\n"),
            ]
        )
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(
                GitSnapshotError,
                f"cannot archive commit {COMMIT}: fatal: archive failed",
            ):
                GitSourceProvider(temporary, runner=runner).load("HEAD")

    def test_result_models_are_frozen(self) -> None:
        archive = tar_bytes([("sample.py", b"def sample():\n    pass\n", None)])
        with tempfile.TemporaryDirectory() as temporary:
            result = GitSourceProvider(
                temporary,
                runner=successful_runner(archive),
            ).load("HEAD")
        with self.assertRaises(FrozenInstanceError):
            result.resolved_commit = "b" * 40
        with self.assertRaises(FrozenInstanceError):
            result.sources[0].text = ""


class GitSnapshotAnalysisTest(unittest.TestCase):
    def test_syntax_and_decode_errors_abort_atomically(self) -> None:
        cases = (
            (
                tar_bytes(
                    [
                        ("good.py", b"def good():\n    pass\n", None),
                        ("bad.py", b"def broken(:\n    pass\n", None),
                    ]
                ),
                "syntax error in bad.py:1:",
            ),
            (
                tar_bytes(
                    [
                        ("good.py", b"def good():\n    pass\n", None),
                        ("bad.py", b"# coding: ascii\nvalue = '\xff'\n", None),
                    ]
                ),
                "cannot decode bad.py using ascii",
            ),
        )
        for archive, message in cases:
            with self.subTest(message=message):
                with tempfile.TemporaryDirectory() as temporary:
                    with self.assertRaisesRegex(GitSnapshotError, message):
                        analyze_git_snapshot(
                            temporary,
                            "HEAD",
                            runner=successful_runner(archive),
                        )

    def test_analysis_uses_resolved_commit_label_and_stable_metrics(self) -> None:
        archive = tar_bytes(
            [
                (
                    "branch.py",
                    b"def branch(flag):\n"
                    b"    if flag:\n"
                    b"        return 1\n"
                    b"    return 0\n",
                    None,
                )
            ]
        )
        with tempfile.TemporaryDirectory() as temporary:
            result = analyze_git_snapshot(
                temporary,
                "HEAD",
                runner=successful_runner(archive),
                complexity_threshold=1,
            )

        self.assertEqual(result.snapshot.source_label, COMMIT)
        self.assertEqual(result.resolved_commit, COMMIT)
        self.assertEqual(result.snapshot.analyzed_file_count, 1)
        self.assertEqual(result.snapshot.total_mass, 4.0)
        self.assertEqual(result.snapshot.erosion_ratio, 1.0)

    def test_real_repository_analysis_never_mutates_worktree_or_git_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._git(root, "init")
            self._git(root, "config", "user.name", "ErosionGuard Test")
            self._git(root, "config", "user.email", "test@example.invalid")
            tracked = root / "module.py"
            tracked.write_text("def base():\n    return 1\n", encoding="utf-8")
            self._git(root, "add", "module.py")
            self._git(root, "commit", "-m", "base")
            base = self._git(root, "rev-parse", "HEAD").stdout.decode().strip()

            tracked.write_text(
                "def head(flag):\n    if flag:\n        return 2\n    return 1\n",
                encoding="utf-8",
            )
            (root / "second.py").write_text("def second():\n    pass\n")
            self._git(root, "add", "module.py", "second.py")
            self._git(root, "commit", "-m", "head")
            head = self._git(root, "rev-parse", "HEAD").stdout.decode().strip()

            tracked.write_text("DIRTY\n", encoding="utf-8")
            (root / "untracked.txt").write_bytes(b"untracked")
            before = self._repository_state(root)

            base_result = analyze_git_snapshot(root, base)
            head_result = analyze_git_snapshot(root, "HEAD")

            after = self._repository_state(root)
            self.assertEqual(after, before)
            self.assertEqual(
                [item.qualified_name for item in base_result.snapshot.functions],
                ["base"],
            )
            self.assertEqual(
                [item.qualified_name for item in head_result.snapshot.functions],
                ["head", "second"],
            )

    def test_real_invalid_ref_and_non_repository_are_clear(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._git(root, "init")
            with self.assertRaisesRegex(GitSnapshotError, "cannot resolve ref missing"):
                analyze_git_snapshot(root, "missing")
            with self.assertRaisesRegex(GitSnapshotError, "cannot resolve ref --help"):
                analyze_git_snapshot(root, "--help")
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(GitSnapshotError, "cannot resolve ref HEAD"):
                analyze_git_snapshot(temporary, "HEAD")

    @staticmethod
    def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", *arguments],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    @classmethod
    def _repository_state(cls, root: Path) -> tuple[bytes, bytes, bytes, bytes, dict[str, bytes]]:
        head = cls._git(root, "rev-parse", "HEAD").stdout
        branch = cls._git(root, "symbolic-ref", "--short", "HEAD").stdout
        status = cls._git(root, "status", "--porcelain=v1", "-uall").stdout
        index = (root / ".git" / "index").read_bytes()
        files = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file() and ".git" not in path.relative_to(root).parts
        }
        return head, branch, status, index, files


if __name__ == "__main__":
    unittest.main()
