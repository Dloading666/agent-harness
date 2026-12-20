from __future__ import annotations

import ast
import operator

from harness.tools.registry import ToolContext, ToolSpec, object_schema

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _BINARY[type(node.op)](_eval(node.left), _eval(node.right))
    raise ValueError("只支持数字和 + - * / // % ** 运算")


def calculate(arguments: dict, _context: ToolContext) -> str:
    expression = str(arguments["expression"]).strip()
    try:
        value = _eval(ast.parse(expression, mode="eval"))
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError) as exc:
        return f"无法计算 {expression!r}: {exc}"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def calculator_tool() -> ToolSpec:
    return ToolSpec(
        name="calculator",
        description="计算一个算术表达式。只接受数字和 + - * / // % ** 以及括号。",
        parameters=object_schema(
            {"expression": {"type": "string", "description": "例如 (12+3)*4"}},
            ["expression"],
        ),
        retryable=False,
        handler=calculate,
    )
