"""Evaluation of ```calc blocks with a small safe expression evaluator.

External tools were considered: `qalc` (libqalculate) is the most capable
(units, currencies) but cannot keep variables across separate invocations and
is not available everywhere; `bc` lacks functions. A tiny AST-based evaluator
needs no dependency, is side-effect free and covers the common cases.
"""
from __future__ import annotations

import ast
import math
import operator
import re

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
        ast.Pow: operator.pow}
_UN = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {n: getattr(math, n) for n in (
    "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh", "exp",
    "log", "log2", "log10", "floor", "ceil", "factorial", "gcd", "hypot", "degrees", "radians")}
_FUNCS.update(abs=abs, round=round, min=min, max=max, sum=lambda *a: sum(a), ln=math.log)
_CONST = {"pi": math.pi, "e": math.e, "tau": math.tau}


class CalcError(Exception):
    pass


def _eval(node, env):
    if isinstance(node, ast.Expression):
        return _eval(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
            and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _CONST:
            return _CONST[node.id]
        raise CalcError(f"unknown name: {node.id}")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _eval(node.left, env), _eval(node.right, env)
        if isinstance(node.op, ast.Pow) and abs(b) > 10000:
            raise CalcError("exponent too large")
        return _BIN[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UN:
        return _UN[type(node.op)](_eval(node.operand, env))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS \
            and not node.keywords:
        return _FUNCS[node.func.id](*[_eval(a, env) for a in node.args])
    raise CalcError("unsupported expression")


def fmt(v) -> str:
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.14g}"
    return str(v)


def evaluate(source: str) -> list[tuple[str, str, str]]:
    """Return rows (kind, text, result); kind is 'blank', 'note', 'ok' or 'error'."""
    env: dict = {}
    rows = []
    for raw in source.rstrip().splitlines():
        line = raw.strip()
        if not line:
            rows.append(("blank", "", ""))
            continue
        if line.startswith("#") or line.startswith("//"):
            rows.append(("note", re.sub(r"^(#|//)\s?", "", line), ""))
            continue
        name = None
        expr = line
        m = re.match(r"^([A-Za-z_]\w*)\s*=(?!=)\s*(.+)$", line)
        if m:
            name, expr = m.groups()
        try:
            if len(expr) > 1000:
                raise CalcError("line too long")
            value = _eval(ast.parse(expr.replace("^", "**").replace(",", ", "), mode="eval"), env)
            env["ans"] = value
            if name:
                env[name] = value
            rows.append(("ok", line, fmt(value)))
        except CalcError as e:
            rows.append(("error", line, str(e)))
        except SyntaxError:
            rows.append(("error", line, "syntax error"))
        except (ArithmeticError, ValueError, TypeError) as e:
            rows.append(("error", line, str(e) or e.__class__.__name__))
    return rows


def to_markdown(source: str) -> str:
    def esc(s):
        return s.replace("|", "\\|")
    out = ["| calc | result |", "|:--|--:|"]
    for kind, text, res in evaluate(source):
        if kind == "blank":
            out.append("| &nbsp; | |")
        elif kind == "note":
            out.append(f"| *{esc(text)}* | |")
        elif kind == "ok":
            out.append(f"| `{esc(text)}` | **{esc(res)}** |")
        else:
            out.append(f"| `{esc(text)}` | ⚠ {esc(res)} |")
    return "\n".join(out)
