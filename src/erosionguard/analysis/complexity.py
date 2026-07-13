"""Auditable project-owned cyclomatic-complexity counting rules.

Complexity starts at one. One decision is added for each if; for, async for,
or while loop; exception handler; guarded match case; comprehension generator
or filter; boolean operand transition after the first operand in and or or;
and conditional expression.

Assert, with, plain case, else, finally, calls, decorators, and try itself add
nothing. Decisions inside those constructs still count normally. Nested
functions, lambdas, and classes are independent units and are never traversed
as part of an enclosing function.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable

COUNTED_CONSTRUCTS = (
    "if",
    "for",
    "async for",
    "while",
    "exception handler",
    "guarded match case",
    "comprehension generator",
    "comprehension filter",
    "boolean transition",
    "conditional expression",
)

NON_COUNTED_CONSTRUCTS = (
    "assert",
    "with",
    "plain case",
    "else",
    "finally",
    "function call",
    "decorator",
    "try",
)


class _DecisionVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.decisions = 0

    def visit_If(self, node: ast.If) -> None:
        self.decisions += 1
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.decisions += 1
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.decisions += 1
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self.decisions += 1
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        self.decisions += 1
        self.generic_visit(node)

    def visit_match_case(self, node: ast.match_case) -> None:
        if node.guard is not None:
            self.decisions += 1
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:
        self.decisions += 1 + len(node.ifs)
        self.generic_visit(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        self.decisions += max(0, len(node.values) - 1)
        self.generic_visit(node)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.decisions += 1
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        return

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        return

    def visit_Lambda(self, node: ast.Lambda) -> None:
        return

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        return


def calculate_complexity(nodes: Iterable[ast.stmt] | ast.expr) -> int:
    """Return CC starting at one for a function body or lambda expression."""

    visitor = _DecisionVisitor()
    if isinstance(nodes, ast.expr):
        visitor.visit(nodes)
    else:
        for node in nodes:
            visitor.visit(node)
    return 1 + visitor.decisions
