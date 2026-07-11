"""Allow `python -m erosionguard` execution."""

from __future__ import annotations

from erosionguard.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
