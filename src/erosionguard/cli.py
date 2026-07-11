"""Command-line entry point for ErosionGuard."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from erosionguard import __version__


def build_parser() -> argparse.ArgumentParser:
    """Build the bootstrap command-line parser."""
    parser = argparse.ArgumentParser(
        prog="erosionguard",
        description="Analyze structural erosion in Python repositories.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the bootstrap CLI."""
    build_parser().parse_args(argv)
    return 0
