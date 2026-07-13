from __future__ import annotations

from dataclasses import FrozenInstanceError
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from erosionguard.sources.directory import (
    DirectorySnapshotError,
    DirectorySourceProvider,
    analyze_directory_snapshot,
)


class DirectorySnapshotTest(unittest.TestCase):
    def test_discovers_python_files_in_stable_normalized_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "zeta.py").write_text("def zeta():\n    pass\n", encoding="utf-8")
            package = root / "pkg"
            package.mkdir()
            (package / "alpha.py").write_text(
                "def alpha(flag):\n    if flag:\n        return 1\n    return 0\n",
                encoding="utf-8",
            )
            (root / "ignored.txt").write_text("def nope(): pass\n", encoding="utf-8")

            result = analyze_directory_snapshot(root)

            self.assertEqual(
                [(item.path, item.qualified_name) for item in result.snapshot.functions],
                [("pkg/alpha.py", "alpha"), ("zeta.py", "zeta")],
            )
            self.assertEqual(result.snapshot.analyzed_file_count, 2)
            self.assertEqual(result.diagnostics, ())
            self.assertEqual(
                result.snapshot.total_mass,
                math.fsum(item.mass for item in result.snapshot.functions),
            )

    def test_default_and_custom_exclusions_apply_with_include_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for directory in ("src", "tests", "generated", "vendor"):
                (root / directory).mkdir()
            (root / "src" / "keep.py").write_text("def keep():\n    pass\n")
            (root / "src" / "skip_generated.py").write_text("def skip():\n    pass\n")
            (root / "tests" / "test_skip.py").write_text("def skip():\n    pass\n")
            (root / "generated" / "skip.py").write_text("def skip():\n    pass\n")
            (root / "vendor" / "skip.py").write_text("def skip():\n    pass\n")

            result = analyze_directory_snapshot(
                root,
                include_roots=("src", "."),
                exclude_globs=("**/skip_*.py",),
            )

            self.assertEqual(
                [item.path for item in result.snapshot.functions],
                ["src/keep.py"],
            )
            self.assertEqual(result.snapshot.analyzed_file_count, 1)

    def test_explicit_include_path_cannot_escape_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "root"
            outside = parent / "outside"
            root.mkdir()
            outside.mkdir()

            with self.assertRaisesRegex(DirectorySnapshotError, "outside root"):
                DirectorySourceProvider(root, include_roots=(outside,)).load()

    def test_pep263_utf8_and_non_utf8_sources_are_decoded(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "utf8.py").write_bytes(
                "# coding: utf-8\n\ndef café():\n    return '☕'\n".encode("utf-8")
            )
            (root / "latin.py").write_bytes(
                "# -*- coding: latin-1 -*-\n\ndef olé():\n    return 'sí'\n".encode(
                    "latin-1"
                )
            )

            result = analyze_directory_snapshot(root)

            self.assertEqual(
                [(item.path, item.qualified_name) for item in result.snapshot.functions],
                [("latin.py", "olé"), ("utf8.py", "café")],
            )
            self.assertEqual(result.snapshot.analyzed_file_count, 2)

    def test_syntax_error_aborts_snapshot_with_normalized_location(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            nested = root / "pkg"
            nested.mkdir()
            (root / "good.py").write_text("def good():\n    pass\n")
            (nested / "bad.py").write_text("def broken(:\n    pass\n")

            with self.assertRaises(DirectorySnapshotError) as raised:
                analyze_directory_snapshot(root)

            message = str(raised.exception)
            self.assertIn("syntax error in pkg/bad.py:1:", message)
            self.assertNotIn(str(root), message)

    def test_decode_failure_aborts_without_partial_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "good.py").write_text("def good():\n    pass\n")
            (root / "bad.py").write_bytes(b"# coding: ascii\nvalue = '\xff'\n")

            with self.assertRaisesRegex(
                DirectorySnapshotError,
                "cannot decode bad.py using ascii",
            ):
                analyze_directory_snapshot(root)

    def test_read_failure_aborts_without_partial_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "blocked.py"
            target.write_text("def blocked():\n    pass\n")

            with patch.object(Path, "read_bytes", side_effect=PermissionError("denied")):
                with self.assertRaisesRegex(
                    DirectorySnapshotError,
                    "cannot read blocked.py: denied",
                ):
                    analyze_directory_snapshot(root)

    def test_external_symlink_is_reported_and_internal_duplicate_is_analyzed_once(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "root"
            root.mkdir()
            source = root / "source.py"
            source.write_text("def target():\n    pass\n")
            outside = parent / "outside.py"
            outside.write_text("def outside():\n    pass\n")
            internal_link = root / "alias.py"
            external_link = root / "external.py"
            try:
                os.symlink(source, internal_link)
                os.symlink(outside, external_link)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable: {exc}")

            result = analyze_directory_snapshot(root)

            self.assertEqual(result.snapshot.analyzed_file_count, 1)
            self.assertEqual(len(result.snapshot.functions), 1)
            self.assertEqual(
                result.diagnostics,
                ("skipped symlink outside root: external.py",),
            )
            self.assertIn(result.snapshot.functions[0].path, {"alias.py", "source.py"})

    def test_resolved_entry_outside_root_is_skipped_even_without_symlink_flag(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "root"
            root.mkdir()
            escaped = root / "escaped.py"
            escaped.write_text("def should_not_run():\n    pass\n")
            outside = parent / "outside.py"
            outside.write_text("def outside():\n    pass\n")
            outside_resolved = outside.resolve()
            original_resolve = Path.resolve

            def controlled_resolve(
                candidate: Path,
                strict: bool = False,
            ) -> Path:
                if candidate == escaped:
                    return outside_resolved
                return original_resolve(candidate, strict=strict)

            with patch.object(Path, "resolve", controlled_resolve):
                result = analyze_directory_snapshot(root)

            self.assertEqual(result.snapshot.analyzed_file_count, 0)
            self.assertEqual(result.snapshot.functions, ())
            self.assertEqual(
                result.diagnostics,
                ("skipped filesystem entry outside root: escaped.py",),
            )

    @unittest.skipUnless(
        os.name == "nt" and hasattr(Path, "is_junction"),
        "Windows junction support required",
    )
    def test_windows_junction_escape_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "root"
            outside = parent / "outside"
            root.mkdir()
            outside.mkdir()
            (outside / "escaped.py").write_text("def escaped():\n    pass\n")
            junction = root / "junction"
            creation = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                capture_output=True,
                check=False,
                text=True,
            )
            if creation.returncode != 0 or not junction.is_junction():
                self.skipTest(f"junction creation unavailable: {creation.stderr}")

            result = analyze_directory_snapshot(root)

            self.assertEqual(result.snapshot.analyzed_file_count, 0)
            self.assertEqual(
                result.diagnostics,
                ("skipped filesystem entry outside root: junction",),
            )

    def test_backslash_custom_glob_uses_posix_path_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "pkg"
            package.mkdir()
            (package / "skip.py").write_text("def skip():\n    pass\n")
            (package / "keep.py").write_text("def keep():\n    pass\n")

            result = analyze_directory_snapshot(
                root,
                exclude_globs=(r"pkg\skip.py",),
            )

            self.assertEqual(
                [item.path for item in result.snapshot.functions],
                ["pkg/keep.py"],
            )

    def test_empty_and_absolute_custom_globs_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for pattern, message in (
                ("", "must not be empty"),
                ("   ", "must not be empty"),
                ("/absolute/*.py", "must be relative"),
            ):
                with self.subTest(pattern=pattern):
                    with self.assertRaisesRegex(DirectorySnapshotError, message):
                        DirectorySourceProvider(
                            root,
                            exclude_globs=(pattern,),
                        ).load()

    def test_max_files_allows_exact_limit_and_rejects_one_over(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.py").write_text("def a():\n    pass\n")
            (root / "b.py").write_text("def b():\n    pass\n")

            exact = DirectorySourceProvider(root, max_files=2).load()
            self.assertEqual([source.path for source in exact.sources], ["a.py", "b.py"])

            with self.assertRaisesRegex(
                DirectorySnapshotError,
                "Python file limit exceeded: 1",
            ):
                DirectorySourceProvider(root, max_files=1).load()

    def test_empty_and_no_function_trees_are_zero_safe(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "empty.py").write_text("")
            (root / "constants.py").write_text("VALUE = 1\n")

            result = analyze_directory_snapshot(root)

            self.assertEqual(result.snapshot.analyzed_file_count, 2)
            self.assertEqual(result.snapshot.functions, ())
            self.assertEqual(result.snapshot.total_mass, 0.0)
            self.assertEqual(result.snapshot.erosion_ratio, 0.0)

    def test_result_and_source_records_are_immutable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "sample.py").write_text("def sample():\n    pass\n")
            loaded = DirectorySourceProvider(root).load()
            result = analyze_directory_snapshot(root)

            with self.assertRaises(FrozenInstanceError):
                loaded.sources = ()  # type: ignore[misc]
            with self.assertRaises(FrozenInstanceError):
                loaded.sources[0].text = ""  # type: ignore[misc]
            with self.assertRaises(FrozenInstanceError):
                result.diagnostics = ()  # type: ignore[misc]

    def test_aggregate_threshold_and_mass_are_forwarded(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "branch.py").write_text(
                "def branch(flag):\n"
                "    if flag:\n"
                "        return 1\n"
                "    return 0\n"
            )

            result = analyze_directory_snapshot(root, complexity_threshold=1)

            function = result.snapshot.functions[0]
            self.assertEqual(function.cyclomatic_complexity, 2)
            self.assertEqual(function.mass, 4.0)
            self.assertTrue(function.high_complexity)
            self.assertEqual(result.snapshot.high_complexity_mass, 4.0)
            self.assertEqual(result.snapshot.erosion_ratio, 1.0)


if __name__ == "__main__":
    unittest.main()
