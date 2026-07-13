from __future__ import annotations

from dataclasses import FrozenInstanceError
import math
import os
from pathlib import Path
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
