"""Safe AST-based real-time calculator for KeyDeck Launcher."""

from __future__ import annotations

import ast
import math
import operator
from typing import Any

_BIN_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}

_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Invert: operator.invert,
}

_FUNCS: dict[str, Any] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "int": int,
    "float": float,
    "hex": hex,
    "bin": bin,
    "oct": oct,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "log": math.log,
    "log2": math.log2,
    "log10": math.log10,
    "exp": math.exp,
    "pow": math.pow,
    "floor": math.floor,
    "ceil": math.ceil,
    "deg": math.degrees,
    "rad": math.radians,
}

_CONSTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}


def _eval_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id.lower() in _CONSTS:
        return _CONSTS[node.id.lower()]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(float(right)) > 1000:
            raise ValueError("exponent too large")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _FUNCS.get(node.func.id.lower())
        if fn is None:
            raise ValueError("unsupported function")
        args = [_eval_node(a) for a in node.args]
        return fn(*args)
    raise ValueError("unsupported expression")


def _looks_like_math(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return False
    low = s.lower()
    if low.startswith(("0x", "0b", "0o")):
        return True
    if any(ch in s for ch in "+-*/%^()&|<>"):
        return True
    if "(" in s and any(low.startswith(fn + "(") for fn in _FUNCS):
        return True
    return False


def evaluate_expression(raw: str) -> tuple[str, str] | None:
    """Evaluate a math expression. Returns ``(formatted_result, subtitle)`` or ``None``."""
    s = raw.strip()
    if s.startswith("="):
        s = s[1:].strip()
    elif not _looks_like_math(s):
        return None
    if not s:
        return None
    # Support common '^' as power if user types e.g. 2^10? Keep '^' as XOR only when bitwise;
    # actually allow '**' natively.
    try:
        tree = ast.parse(s, mode="eval")
        val = _eval_node(tree)
    except Exception:
        return None

    if isinstance(val, str):
        return (val, f"{s} = {val}  (按 Enter 复制结果)")
    if isinstance(val, bool):
        return None
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return None
        if abs(val - round(val)) < 1e-12 and abs(val) < 1e15:
            out = str(int(round(val)))
        else:
            out = f"{val:.10g}"
        return (out, f"{s} = {out}  (按 Enter 复制结果)")
    if isinstance(val, int):
        out = str(val)
        extra = f" · hex: {hex(val)}" if 0 <= val <= 0xFFFFFFFF else ""
        return (out, f"{s} = {out}{extra}  (按 Enter 复制结果)")
    return None
