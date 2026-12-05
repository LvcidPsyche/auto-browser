"""The strings of a Python module, read the same way by both page-script scans."""

from __future__ import annotations

import ast

PY = "{PY}"


def _docstrings(tree: ast.AST) -> set[int]:
    kinds = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, kinds) and node.body and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str)
    }  # fmt: skip


def module_strings(tree: ast.AST) -> list[tuple[ast.expr, str]]:
    """Every string of a module, docstrings aside, each with the node that holds it; an f-string is read whole, with
    each interpolation as PY."""
    skip = _docstrings(tree)
    texts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            texts.append((node, "".join(part.value if isinstance(part, ast.Constant) else PY for part in node.values)))
            skip.update(id(part) for part in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            texts.append((node, node.value))
    return texts
