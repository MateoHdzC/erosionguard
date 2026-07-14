"""Command-line entry point for ErosionGuard."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Never

from erosionguard import __version__
from erosionguard.application import (
    analyze_directory,
    analyze_git,
    compare_directories,
    compare_git,
)
from erosionguard.config import ConfigurationError, ErosionGuardConfig, load_config
from erosionguard.reporting.human import (
    render_comparison_human,
    render_snapshot_human,
)
from erosionguard.reporting.json_report import (
    render_comparison_json,
    render_snapshot_json,
)
from erosionguard.sources.directory import DirectorySnapshotError
from erosionguard.sources.git import GitSnapshotError

EXIT_SUCCESS = 0
EXIT_POLICY = 1
EXIT_USAGE = 2
EXIT_SOURCE = 3
EXIT_INTERNAL = 4


class UsageError(ValueError):
    """Raised when command-line arguments cannot describe one valid operation."""


class Parser(argparse.ArgumentParser):
    """Argument parser that lets the command return documented exit codes."""

    def error(self, message: str) -> Never:
        raise UsageError(message)


def _add_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", metavar="PATH")
    parser.add_argument("--format", choices=("human", "json"), default="human")
    parser.add_argument("--include", action="append", metavar="PATH")
    parser.add_argument("--exclude", action="append", metavar="GLOB")
    parser.add_argument("--complexity-threshold", type=int)
    parser.add_argument("--max-erosion-increase", type=float)
    parser.add_argument("--max-new-high-complexity", type=int)


def build_parser() -> argparse.ArgumentParser:
    """Build the ErosionGuard command parser."""

    parser = Parser(
        prog="erosionguard",
        description="Analyze structural erosion in Python repositories.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    analyze = commands.add_parser("analyze", help="analyze one directory or Git ref")
    analyze.add_argument("path", nargs="?", metavar="PATH")
    analyze.add_argument("--ref", metavar="REF")
    _add_options(analyze)

    for name, help_text in (
        ("compare", "compare two directories or Git refs"),
        ("check", "compare and fail when policy limits are exceeded"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("base", metavar="BASE")
        command.add_argument("head", metavar="HEAD")
        _add_options(command)
    return parser


def _error(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)


def _config_root(arguments: argparse.Namespace) -> Path:
    if arguments.repo is not None:
        return Path(arguments.repo)
    if arguments.command == "analyze":
        if arguments.path is None:
            raise UsageError("analyze requires PATH unless --repo is supplied")
        return Path(arguments.path)
    return Path(arguments.base)


def _effective_config(arguments: argparse.Namespace) -> ErosionGuardConfig:
    configured = load_config(_config_root(arguments))
    return configured.with_overrides(
        include=tuple(arguments.include) if arguments.include is not None else None,
        exclude=tuple(arguments.exclude) if arguments.exclude is not None else None,
        complexity_threshold=arguments.complexity_threshold,
        max_erosion_increase=arguments.max_erosion_increase,
        max_new_high_complexity=arguments.max_new_high_complexity,
    )


def _validate_mode(arguments: argparse.Namespace) -> None:
    if arguments.command == "analyze":
        if arguments.repo is None and arguments.path is None:
            raise UsageError("analyze requires PATH unless --repo is supplied")
        if arguments.repo is not None and arguments.path is not None:
            raise UsageError("analyze accepts PATH or --repo, not both")
        if arguments.repo is None and arguments.ref is not None:
            raise UsageError("--ref requires --repo")
        if arguments.repo is not None and arguments.ref is None:
            raise UsageError("--repo requires --ref")
        return
    if arguments.repo is not None and not arguments.repo.strip():
        raise UsageError("--repo must not be empty")


def _snapshot_output(arguments: argparse.Namespace, config: ErosionGuardConfig) -> str:
    if arguments.repo is None:
        result = analyze_directory(arguments.path, config)
    else:
        result = analyze_git(arguments.repo, arguments.ref, config)
    if arguments.format == "json":
        return render_snapshot_json(result.snapshot, diagnostics=result.diagnostics)
    return render_snapshot_human(result.snapshot, diagnostics=result.diagnostics)


def _comparison_output(
    arguments: argparse.Namespace, config: ErosionGuardConfig
) -> tuple[str, bool]:
    if arguments.repo is None:
        result = compare_directories(arguments.base, arguments.head, config)
    else:
        result = compare_git(arguments.repo, arguments.base, arguments.head, config)
    if arguments.format == "json":
        output = render_comparison_json(result.report)
    else:
        output = render_comparison_human(result.report)
    return output, result.report.policy_passed


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the documented process exit code."""

    try:
        parser = build_parser()
        arguments = parser.parse_args(argv)
        _validate_mode(arguments)
        config = _effective_config(arguments)
        if arguments.command == "analyze":
            print(_snapshot_output(arguments, config), end="")
            return EXIT_SUCCESS
        output, policy_passed = _comparison_output(arguments, config)
        print(output, end="")
        if arguments.command == "check" and not policy_passed:
            return EXIT_POLICY
        return EXIT_SUCCESS
    except SystemExit as error:
        code = error.code
        return code if isinstance(code, int) else EXIT_USAGE
    except UsageError as error:
        _error(str(error))
        return EXIT_USAGE
    except ConfigurationError as error:
        _error(str(error))
        return EXIT_USAGE
    except (DirectorySnapshotError, GitSnapshotError, OSError, SyntaxError) as error:
        _error(str(error))
        return EXIT_SOURCE
    except Exception as error:
        _error(f"internal error: {error}")
        return EXIT_INTERNAL
