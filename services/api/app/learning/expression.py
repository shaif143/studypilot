"""The arithmetic language of an ``explore`` block, read on the server.

The app draws an ``explore`` block by parsing each curve's expression into a
closed tree and walking it (``packages/app/src/lib/expression.ts``). A block
whose expression the app would refuse is a figure the student never sees, so
the same language is read here, before a block is kept, and a model that
wrote something else is asked to write it again. This file is the same
grammar, the same functions and the same limits; nothing is ever handed to
Python as code.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable

Scope = dict[str, float]
Compiled = Callable[[Scope], float]

MAX_LENGTH = 1200
#: Each bracket costs five of these, so this is about thirty brackets deep. At 40 a
#: damped response written out with its cases, which is a correct formula, was refused.
MAX_DEPTH = 160

CONSTANTS = {"pi": math.pi, "e": math.e}


def _sinc(x: float) -> float:
    return 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)


def _sign(x: float) -> float:
    return float((x > 0) - (x < 0))


#: name -> (arity, function); arity None means one to six arguments.
FUNCTIONS: dict[str, tuple[int | None, Callable[..., float]]] = {
    "sin": (1, math.sin),
    "cos": (1, math.cos),
    "tan": (1, math.tan),
    "asin": (1, math.asin),
    "acos": (1, math.acos),
    "atan": (1, math.atan),
    "sinh": (1, math.sinh),
    "cosh": (1, math.cosh),
    "tanh": (1, math.tanh),
    "exp": (1, math.exp),
    "ln": (1, math.log),
    "log": (1, math.log),
    "log10": (1, math.log10),
    "log2": (1, math.log2),
    "sqrt": (1, math.sqrt),
    "abs": (1, abs),
    "floor": (1, math.floor),
    "ceil": (1, math.ceil),
    "round": (1, lambda x: math.floor(x + 0.5)),
    "sign": (1, _sign),
    "sinc": (1, _sinc),
    "rect": (1, lambda x: 1.0 if abs(x) <= 0.5 else 0.0),
    "step": (1, lambda x: 1.0 if x >= 0 else 0.0),
    "pow": (2, lambda a, b: a**b),
    "mod": (2, lambda a, b: a - b * math.floor(a / b)),
    "min": (None, min),
    "max": (None, max),
}

_NUMBER = re.compile(r"(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class _Invalid(Exception):
    pass


def _tokenise(source: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    index = 0
    while index < len(source):
        char = source[index]
        if char in " \t\n":
            index += 1
        elif char.isdigit() or char == ".":
            match = _NUMBER.match(source, index)
            if not match:
                raise _Invalid
            tokens.append(("number", match.group(0)))
            index = match.end()
        elif char.isascii() and (char.isalpha() or char == "_"):
            match = _NAME.match(source, index)
            if not match:
                raise _Invalid
            tokens.append(("name", match.group(0)))
            index = match.end()
        elif char in "+-*/^(),":
            tokens.append(("op", char))
            index += 1
        else:
            raise _Invalid
    return tokens


def compile_expression(source: str, variables: list[str]) -> Compiled | None:
    """``source`` as a function of ``variables``, or None if it is not in the language."""
    if not isinstance(source, str) or not source or len(source) > MAX_LENGTH:
        return None
    try:
        tokens = _tokenise(source)
    except _Invalid:
        return None
    if not tokens:
        return None
    allowed = set(variables)
    position = 0

    def is_op(value: str) -> bool:
        return position < len(tokens) and tokens[position] == ("op", value)

    def expression(depth: int) -> Compiled:
        nonlocal position
        if depth > MAX_DEPTH:
            raise _Invalid
        left = term(depth + 1)
        while is_op("+") or is_op("-"):
            op = tokens[position][1]
            position += 1
            right = term(depth + 1)
            left = (
                (lambda s, a=left, b=right: a(s) + b(s))
                if op == "+"
                else (lambda s, a=left, b=right: a(s) - b(s))
            )
        return left

    def term(depth: int) -> Compiled:
        nonlocal position
        left = unary(depth + 1)
        while is_op("*") or is_op("/"):
            op = tokens[position][1]
            position += 1
            right = unary(depth + 1)
            left = (
                (lambda s, a=left, b=right: a(s) * b(s))
                if op == "*"
                else (lambda s, a=left, b=right: a(s) / b(s))
            )
        return left

    def unary(depth: int) -> Compiled:
        nonlocal position
        if depth > MAX_DEPTH:
            raise _Invalid
        if is_op("-"):
            position += 1
            operand = unary(depth + 1)
            return lambda s: -operand(s)
        if is_op("+"):
            position += 1
            return unary(depth + 1)
        return power(depth + 1)

    def power(depth: int) -> Compiled:
        nonlocal position
        base = primary(depth + 1)
        if is_op("^"):
            position += 1
            exponent = unary(depth + 1)
            return lambda s: base(s) ** exponent(s)
        return base

    def primary(depth: int) -> Compiled:
        nonlocal position
        if depth > MAX_DEPTH or position >= len(tokens):
            raise _Invalid
        kind, value = tokens[position]
        if kind == "number":
            position += 1
            number = float(value)
            return lambda _s: number
        if kind == "name":
            position += 1
            if is_op("("):
                if value not in FUNCTIONS:
                    raise _Invalid
                arity, apply = FUNCTIONS[value]
                position += 1
                args: list[Compiled] = []
                if not is_op(")"):
                    args.append(expression(depth + 1))
                    while is_op(","):
                        position += 1
                        args.append(expression(depth + 1))
                if not is_op(")"):
                    raise _Invalid
                position += 1
                if (arity is None and not 1 <= len(args) <= 6) or (
                    arity is not None and len(args) != arity
                ):
                    raise _Invalid
                return lambda s: apply(*(arg(s) for arg in args))
            if value in allowed:
                return lambda s: s.get(value, math.nan)
            if value in CONSTANTS:
                constant = CONSTANTS[value]
                return lambda _s: constant
            raise _Invalid
        if (kind, value) == ("op", "("):
            position += 1
            inner = expression(depth + 1)
            if not is_op(")"):
                raise _Invalid
            position += 1
            return inner
        raise _Invalid

    try:
        compiled = expression(0)
    except (_Invalid, RecursionError):
        return None
    if position != len(tokens):
        return None
    return compiled


def evaluate(compiled: Compiled, scope: Scope) -> float:
    """The value at ``scope``; NaN where the expression has none (a pole, a log of zero)."""
    try:
        value = compiled(scope)
    except (ArithmeticError, ValueError, TypeError):
        return math.nan
    if isinstance(value, complex):
        return math.nan
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return math.nan
