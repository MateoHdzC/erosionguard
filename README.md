# ErosionGuard

ErosionGuard is an early-stage, offline Python CLI for detecting whether structural complexity becomes more concentrated in already-complex functions.

## Current state

Version 0.1.0 is being built in reviewable work units. This bootstrap provides the installable package, console entry point, test harness, typing configuration, and CI quality gates. **Complexity analysis is not implemented yet.**

## Requirements

- Python 3.11 or newer
- No runtime dependencies

## Development quick path

```powershell
python -m pip install -e ".[dev]"
python -m unittest discover -s tests -v
ruff check .
mypy src
```

Run `erosionguard --version` after installation to verify the console entry point.

## Product boundary

ErosionGuard will analyze Python source locally. It will not identify AI authorship, upload code, provide telemetry, or act as a general-purpose linter.

## License

MIT
