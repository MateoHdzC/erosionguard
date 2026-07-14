"""Analyze independently scored Python function-like units with ast.

SLOC is the number of unique physical lines in the unit's AST range containing
at least one Python code token. Comments, encoding markers, indentation and
newline markers, decorator lines, and the leading docstring statement are
excluded. Function signatures, including multiline signatures, are included.
Paths use POSIX separators and results use a stable public ordering.
"""

from __future__ import annotations

import ast
import io
import token
import tokenize
from pathlib import PurePosixPath

from erosionguard.analysis.complexity import calculate_complexity
from erosionguard.domain.metrics import calculate_mass
from erosionguard.domain.models import FunctionMetric, function_sort_key

_IGNORED_TOKEN_TYPES = frozenset(
    {
        token.ENDMARKER,
        token.ENCODING,
        token.INDENT,
        token.DEDENT,
        token.NEWLINE,
        tokenize.NL,
        token.COMMENT,
    }
)


def normalize_source_path(path: str) -> str:
    """Normalize a source identity to a non-empty POSIX-style path."""

    normalized = PurePosixPath(path.replace("\\", "/")).as_posix()
    if normalized in {"", "."}:
        raise ValueError("source path must not be empty")
    return normalized


def _is_leading_docstring(node: ast.Expr) -> bool:
    return isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _character_column(line: str, byte_column: int) -> int:
    """Convert a CPython UTF-8 byte offset into a Python string column."""

    if byte_column < 0:
        raise ValueError("AST column offsets must not be negative")
    consumed_bytes = 0
    for character_column, character in enumerate(line):
        if consumed_bytes == byte_column:
            return character_column
        consumed_bytes += len(character.encode("utf-8"))
        if consumed_bytes > byte_column:
            raise ValueError("AST column offset splits a UTF-8 character")
    if consumed_bytes == byte_column:
        return len(line)
    raise ValueError("AST column offset exceeds its source line")


def _node_span(
    node: ast.stmt | ast.expr,
    source_lines: tuple[str, ...],
) -> tuple[tuple[int, int], tuple[int, int]]:
    start_line = node.lineno
    start_byte_column = node.col_offset
    decorators: list[ast.expr] = []
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        decorators = node.decorator_list
    if decorators:
        start_line = min(decorator.lineno for decorator in decorators)
    end_line = node.end_lineno
    end_byte_column = node.end_col_offset
    if end_line is None or end_byte_column is None:
        raise ValueError("AST node does not expose a complete source span")
    start_column = _character_column(
        source_lines[start_line - 1],
        start_byte_column,
    )
    end_column = _character_column(
        source_lines[end_line - 1],
        end_byte_column,
    )
    return (start_line, start_column), (end_line, end_column)


def _span_interval(
    span: tuple[tuple[int, int], tuple[int, int]],
    line_number: int,
    line_length: int,
) -> tuple[int, int] | None:
    (start_line, start_column), (end_line, end_column) = span
    if line_number < start_line or line_number > end_line:
        return None
    start = start_column if line_number == start_line else 0
    end = end_column if line_number == end_line else line_length
    return min(start, line_length), min(end, line_length)


def _token_interval(
    item: tokenize.TokenInfo,
    line_number: int,
    line_length: int,
) -> tuple[int, int]:
    start = item.start[1] if line_number == item.start[0] else 0
    end = item.end[1] if line_number == item.end[0] else line_length
    return min(start, line_length), min(end, line_length)


def _line_has_unexcluded_code(
    item: tokenize.TokenInfo,
    line_number: int,
    source_lines: tuple[str, ...],
    excluded_spans: tuple[tuple[tuple[int, int], tuple[int, int]], ...],
) -> bool:
    line = source_lines[line_number - 1]
    token_start, token_end = _token_interval(item, line_number, len(line))
    overlapping = tuple(
        interval
        for span in excluded_spans
        if (interval := _span_interval(span, line_number, len(line))) is not None
    )
    if not overlapping:
        return True

    for column in range(token_start, token_end):
        if line[column].isspace():
            continue
        if not any(start <= column < end for start, end in overlapping):
            return True
    return False


class _NestedUnitCollector(ast.NodeVisitor):
    """Collect independently owned units without descending into their bodies."""

    def __init__(self) -> None:
        self.nodes: list[ast.stmt | ast.expr] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.nodes.append(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.nodes.append(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.nodes.append(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.nodes.append(node)


def _nested_units(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda,
) -> tuple[ast.stmt | ast.expr, ...]:
    collector = _NestedUnitCollector()
    if isinstance(node, ast.Lambda):
        collector.visit(node.body)
    else:
        for statement in node.body:
            collector.visit(statement)
    return tuple(collector.nodes)


def _code_tokens(source: str) -> tuple[tokenize.TokenInfo, ...]:
    return tuple(
        item
        for item in tokenize.generate_tokens(io.StringIO(source).readline)
        if item.type not in _IGNORED_TOKEN_TYPES
    )


def _physical_sloc(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda,
    tokens: tuple[tokenize.TokenInfo, ...],
    source_lines: tuple[str, ...],
) -> int:
    excluded_docstring: ast.Expr | None = None
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
        first = node.body[0]
        if isinstance(first, ast.Expr) and _is_leading_docstring(first):
            excluded_docstring = first

    excluded_nodes: tuple[ast.stmt | ast.expr, ...] = _nested_units(node)
    if excluded_docstring is not None:
        excluded_nodes = (*excluded_nodes, excluded_docstring)
    excluded_spans = tuple(
        _node_span(item, source_lines) for item in excluded_nodes
    )
    lines: set[int] = set()
    end_line = node.end_lineno
    if end_line is None:
        raise ValueError("AST node does not expose an end line")
    for item in tokens:
        if item.end[0] < node.lineno or item.start[0] > end_line:
            continue
        first_line = max(item.start[0], node.lineno)
        last_line = min(item.end[0], end_line)
        for line_number in range(first_line, last_line + 1):
            if _line_has_unexcluded_code(
                item,
                line_number,
                source_lines,
                excluded_spans,
            ):
                lines.add(line_number)
    if not lines:
        raise ValueError("function-like unit must contain at least one code line")
    return len(lines)


class _FunctionCollector(ast.NodeVisitor):
    def __init__(
        self,
        path: str,
        tokens: tuple[tokenize.TokenInfo, ...],
        complexity_threshold: int,
        source_lines: tuple[str, ...],
    ) -> None:
        self.path = path
        self.tokens = tokens
        self.complexity_threshold = complexity_threshold
        self.source_lines = source_lines
        self.scope: list[str] = []
        self.metrics: list[FunctionMetric] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._record_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._record_function(node, is_async=True)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        local_name = f"<lambda>@{node.lineno}:{node.col_offset}"
        qualified_name = ".".join((*self.scope, local_name))
        self._append_metric(
            node,
            qualified_name=qualified_name,
            is_async=False,
            complexity=calculate_complexity(node.body),
        )
        self.scope.append(local_name)
        self.visit(node.body)
        self.scope.pop()

    def _record_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        *,
        is_async: bool,
    ) -> None:
        qualified_name = ".".join((*self.scope, node.name))
        self._append_metric(
            node,
            qualified_name=qualified_name,
            is_async=is_async,
            complexity=calculate_complexity(node.body),
        )
        self.scope.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.scope.pop()

    def _append_metric(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda,
        *,
        qualified_name: str,
        is_async: bool,
        complexity: int,
    ) -> None:
        end_line = node.end_lineno
        if end_line is None:
            raise ValueError("AST node does not expose an end line")
        sloc = _physical_sloc(node, self.tokens, self.source_lines)
        self.metrics.append(
            FunctionMetric(
                path=self.path,
                qualified_name=qualified_name,
                start_line=node.lineno,
                end_line=end_line,
                is_async=is_async,
                cyclomatic_complexity=complexity,
                sloc=sloc,
                mass=calculate_mass(complexity, sloc),
                high_complexity=complexity > self.complexity_threshold,
            )
        )


def analyze_python_source(
    path: str,
    source: str,
    *,
    complexity_threshold: int = 10,
) -> tuple[FunctionMetric, ...]:
    """Parse one source string and return stable per-function metrics.

    Functions, async functions, methods, nested functions, and lambdas are
    independent units. Nested unit bodies never contribute decisions to their
    enclosing unit. Module-level statements are not scored.
    """

    if complexity_threshold < 0:
        raise ValueError("complexity_threshold must not be negative")
    normalized_path = normalize_source_path(path)
    tree = ast.parse(source, filename=normalized_path, type_comments=True)
    collector = _FunctionCollector(
        normalized_path,
        _code_tokens(source),
        complexity_threshold,
        tuple(source.splitlines()),
    )
    collector.visit(tree)
    return tuple(sorted(collector.metrics, key=function_sort_key))
