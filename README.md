# ErosionGuard

ErosionGuard is an offline Python CLI that compares two source snapshots and reports whether structural complexity is becoming concentrated in already-complex functions.

It is for maintainers of Python repositories who need a deterministic local or CI check for complexity drift, including teams reviewing changes made with coding agents.

## What problem does it solve?

A codebase can become harder to change even when each pull request looks small. Complexity can accumulate inside a few functions until they become the places where defects, review time, and future changes concentrate.

Traditional linters usually show a function’s current complexity. They do not answer the review question: did this change make complexity more concentrated than it was before?

ErosionGuard compares a base snapshot with a head snapshot. It reports the overall concentration change, the absolute mass change, and the functions responsible.

## Why this project exists

Cyclomatic-complexity tools are useful, but a single threshold is not a change-oriented guard:

- A function can grow substantially while staying below a fixed threshold.
- A repository-level average can hide a newly problematic function.
- Many hosted analysis products require uploading source or configuring a service.
- A linter normally analyzes one tree, not the direction of change between two revisions.

ErosionGuard is intentionally narrower. It runs locally, supports directory snapshots and immutable Git refs, and treats a new high-complexity function as a policy failure even if the global ratio improves.

> Scope: ErosionGuard measures one structural signal. It is not an AI-authorship detector, security scanner, duplication detector, general maintainability score, formatter, or autofixer.

## Quick start

Requirements:

- Python 3.11 or newer
- Git, only when using Git-ref mode
- Network access to the Python package index for the first install

~~~powershell
git clone https://github.com/MateoHdzC/erosionguard.git
cd erosionguard
python -m pip install .
erosionguard --version
erosionguard analyze examples/reproducible-demo/head --complexity-threshold 2
~~~

Expected terminal summary:

~~~text
ErosionGuard snapshot: .../examples/reproducible-demo/head
Files: 1 | Functions: 1 | Threshold: CC > 2
Total mass: 10.583005 | High-complexity mass: 10.583005 | Erosion: 1.000000
~~~

The path in the first line is absolute, so it differs by machine.

## How it works

For each Python function or method, ErosionGuard calculates:

- CC: cyclomatic complexity from Python AST control-flow nodes.
- SLOC: physical source lines containing code, excluding comments, decorators, leading docstrings, and nested independent bodies.
- Mass: CC × √SLOC.
- High complexity: CC > complexity_threshold; the default threshold is 10.
- Erosion ratio: total high-complexity mass divided by total mass.

It matches functions by normalized path plus qualified name. A move or rename is deliberately reported as one removal and one addition; ErosionGuard does not guess rename intent.

~~~mermaid
flowchart LR
    A["Directory or Git ref"] --> B["Safe source snapshot"]
    B --> C["Python AST and token analysis"]
    C --> D["Function metrics: CC, SLOC, mass"]
    D --> E["Snapshot"]
    E --> F["Compare base and head"]
    F --> G["Policy verdict and report"]
~~~

### Reproducible demo

The tracked fixture in examples/reproducible-demo demonstrates analysis, comparison, and a policy failure.

~~~powershell
erosionguard analyze examples/reproducible-demo/head --complexity-threshold 2
erosionguard compare examples/reproducible-demo/base examples/reproducible-demo/head --complexity-threshold 2 --max-erosion-increase 1 --max-new-high-complexity 0
erosionguard check examples/reproducible-demo/base examples/reproducible-demo/head --complexity-threshold 2 --max-erosion-increase 1 --max-new-high-complexity 0
echo $LASTEXITCODE
~~~

Compare produces a report and exits 0. Check produces the same report but exits 1 because one function newly crosses the high-complexity threshold:

~~~text
Erosion delta: 1.000000 | Mass delta: 7.754578 | High-complexity mass delta: 10.583005
New high-complexity functions: 1
Policy: FAIL
Reason: new high-complexity functions 1 exceeds maximum 0
Contributors:
  service.py:decide mass +7.754578 CC +2 SLOC +5
~~~

The test suite exercises this fixture, so the documented behavior is checked with the product.

## Features

- Offline analysis with no telemetry or source upload.
- Python 3.11+ analysis for functions, async functions, methods, and nested scopes.
- Directory snapshots with normalized include and exclude paths, containment checks, and atomic parse failure.
- Immutable Git-ref snapshots without checkout, reset, clean, stash, or worktree writes.
- Directory and Git-ref comparison by path plus qualified name.
- Human-readable and deterministic JSON schema-v1 reports.
- Policy checks for erosion increase and newly high-complexity functions.
- Tool configuration in pyproject.toml.

## Architecture

~~~mermaid
flowchart TB
    CLI["CLI and configuration"] --> APP["Application service"]
    APP --> DIR["Directory source provider"]
    APP --> GIT["Git archive source provider"]
    DIR --> AST["AST and token analyzer"]
    GIT --> AST
    AST --> DOMAIN["Pure metrics and comparison domain"]
    DOMAIN --> REPORT["Human and JSON reporters"]
~~~

| Component | Responsibility | Why it is separate |
|---|---|---|
| CLI and configuration | Parses commands and maps failures to exit codes. | Keeps user interaction out of analysis logic. |
| Source providers | Read a directory or archived Git commit. | Directory and Git safety rules remain isolated from metrics. |
| AST and token analyzer | Finds functions and computes CC and SLOC inputs. | Uses Python standard-library parsing. |
| Domain | Aggregates mass, compares snapshots, and applies policy. | Deterministic logic can be tested without files, Git, or terminal output. |
| Reporters | Render human summaries or JSON. | Formatting cannot change analysis decisions. |

This separation keeps I/O-specific failure modes at the boundary and makes the metric calculation independently testable.

## Technologies

| Technology | Why it is used |
|---|---|
| Python 3.11+ | Portable CLI runtime; tomllib is in the standard library. |
| Python AST and tokenize | Structural analysis without a parser dependency or source upload. |
| Standard-library tarfile and subprocess calls | Git-ref mode reads git archive output in memory instead of modifying a worktree. |
| unittest | Dependency-free test harness for a fresh Python installation. |
| Ruff and mypy | CI linting and strict static type checking. |
| GitHub Actions | Cross-platform CI on supported Python versions. |

## Installation

### Published package

After a release is available:

~~~powershell
python -m pip install erosionguard
erosionguard --version
~~~

### Clone

~~~powershell
git clone https://github.com/MateoHdzC/erosionguard.git
cd erosionguard
python -m pip install .
erosionguard --version
~~~

### Development

~~~powershell
python -m pip install -e ".[dev]"
python -m unittest discover -s tests -v
ruff check .
mypy src
~~~

## Usage

### Analyze one directory

~~~powershell
erosionguard analyze path/to/project
erosionguard analyze path/to/project --format json
~~~

### Compare two directories

~~~powershell
erosionguard compare path/to/base path/to/head
erosionguard check path/to/base path/to/head
~~~

Compare exits 0 after a valid comparison, even if its report says Policy: FAIL. Check exits 1 on a policy failure, making it suitable for CI.

### Compare immutable Git refs

~~~powershell
erosionguard analyze --repo path/to/repository --ref main
erosionguard compare main HEAD --repo path/to/repository
erosionguard check v0.1.0 HEAD --repo path/to/repository --format json
~~~

Git mode resolves each ref to a commit and reads a Git archive in memory. It does not alter the working tree. Directory mode is appropriate for a local working copy but assumes the tree remains unchanged while it is read.

### JSON output

~~~powershell
erosionguard compare path/to/base path/to/head --format json
~~~

JSON output is deterministic: keys and function ordering are stable, numeric values are rounded to six decimal places with round-half-even behavior, and the schema version is 1.

## Configuration

Put configuration in pyproject.toml at the analyzed directory root. Directory comparisons read configuration from the base directory; Git comparisons read it from --repo. Command-line values override the file.

~~~toml
[tool.erosionguard]
include = ["src"]
exclude = ["**/generated/**"]
complexity_threshold = 10
max_erosion_increase = 0.02
max_new_high_complexity = 0
~~~

| Key | Default | Meaning |
|---|---:|---|
| include | ["."] | Relative paths to analyze. |
| exclude | [] | Relative glob patterns to skip. |
| complexity_threshold | 10 | A function is high complexity only when CC is greater than this value. |
| max_erosion_increase | 0.02 | Maximum allowed increase in erosion ratio. |
| max_new_high_complexity | 0 | Maximum allowed count newly above the threshold. |

## CI and tests

GitHub Actions runs unittest, Ruff, and mypy on Ubuntu, Windows, and macOS with Python 3.11, 3.12, and 3.13.

~~~powershell
python -m unittest discover -s tests -v
python -m compileall -q src tests
ruff check .
mypy src
~~~

Tests cover AST analysis, Unicode source offsets, directory containment, PEP 263 decoding, Git archive safety, comparison policy, JSON determinism, CLI exit codes, and the reproducible demo fixture.

## Exit codes

| Code | Meaning |
|---:|---|
| 0 | Successful analysis or comparison; compare can still report a failed policy. |
| 1 | Check completed but policy limits were exceeded. |
| 2 | Invalid arguments or configuration. |
| 3 | Source, parse, decode, directory, or Git-ref error. |
| 4 | Unexpected internal error or invariant failure. |

## Use cases

- A maintainer adds erosionguard check main HEAD --repo . to a pull-request workflow and blocks a newly high-complexity function.
- A team compares a release tag with the current branch before a refactor to find functions where complexity mass grew the most.
- A researcher evaluates structural trajectory across local Git commits without sending source code to an external service.

## Limitations

- Python source only; other languages are not analyzed.
- Static structure only; mass is not a defect predictor or a complete maintainability measure.
- No rename or move inference.
- No baseline storage, trend dashboard, hosted service, or autofix.
- Dynamic runtime behavior, generated code quality, duplication, security, and style are outside scope.
- A directory can change during a scan; use Git-ref mode for an immutable snapshot.
- The Git archive is held in memory, so extremely large repositories can require substantial memory.

## Roadmap

- Package release and signed release artifacts.
- CI-ready example workflow for a consuming repository.
- Additional language support only after validating that the metric remains meaningful across parsers.
- Optional baseline and trend workflow with an explicit versioned storage format.

## Contributing

1. Create a branch for one focused work unit.
2. Add or update tests with behavior changes.
3. Run the local checks in CI and tests.
4. Keep documentation aligned with observed behavior.
5. Open a pull request that explains the user-visible change and verification.

Do not add telemetry, source upload, or broad analyzer features without validating that they preserve the offline, change-oriented boundary.

## License

ErosionGuard is released under the [MIT License](LICENSE).

## Credits and references

- [McCabe, A Complexity Measure](https://www.literateprograms.org/mccabe.pdf) introduced cyclomatic complexity.
- [Python ast documentation](https://docs.python.org/3/library/ast.html) and [tokenize documentation](https://docs.python.org/3/library/tokenize.html) inform the parser and source-line implementation.
- [Git archive documentation](https://git-scm.com/docs/git-archive) describes the immutable snapshot mechanism used for Git-ref mode.
- [SlopCodeBench](https://arxiv.org/abs/2505.17548) inspired the structural-concentration framing. ErosionGuard does not claim benchmark parity or predictive validity.
