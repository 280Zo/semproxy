import ast
import operator
from collections.abc import Mapping

MAX_LENGTH = 500
MAX_NODES = 100

# Allowed functions and their exact arity (None = one or more arguments).
_FUNCTIONS: dict[str, int | None] = {"ratio": 2, "min": None, "max": None, "abs": 1}

_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_COMPARE = {
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}
_UNARY = {ast.Not: operator.not_, ast.USub: operator.neg, ast.UAdd: operator.pos}


class ExprError(Exception):
    pass


class UnknownQuantity(ExprError):
    def __init__(self, name: str):
        super().__init__(f"unknown quantity: {name}")
        self.name = name


class ParsedExpr:
    __slots__ = ("source", "_body")

    def __init__(self, source: str, body: ast.expr):
        self.source = source
        self._body = body

    def __repr__(self) -> str:
        return f"ParsedExpr({self.source!r})"


def parse(source: str) -> ParsedExpr:
    if not isinstance(source, str):
        raise ExprError("expression must be a string")
    if len(source) > MAX_LENGTH:
        raise ExprError(f"expression longer than {MAX_LENGTH} characters")
    try:
        tree = ast.parse(source, mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ExprError(f"invalid expression: {exc}") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise ExprError(f"expression has more than {MAX_NODES} nodes")
    _validate(tree.body)
    return ParsedExpr(source, tree.body)


def names(expr: ParsedExpr) -> set[str]:
    if not isinstance(expr, ParsedExpr):
        raise ExprError("names() expects a ParsedExpr")
    found: set[str] = set()
    _collect_names(expr._body, found)
    return found


def evaluate(expr: ParsedExpr | str, env: Mapping[str, float]) -> float | bool:
    parsed = parse(expr) if isinstance(expr, str) else expr
    if not isinstance(parsed, ParsedExpr):
        raise ExprError("evaluate() expects a ParsedExpr or a string")
    try:
        return _eval(parsed._body, env)
    except ExprError:
        raise
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise ExprError(f"cannot evaluate expression: {exc}") from exc


def _dotted(node: ast.expr) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        raise ExprError("attribute access is only allowed on quantity names")
    parts.append(node.id)
    for part in parts:
        if part.startswith("_"):
            raise ExprError(f"name segment may not start with '_': {part}")
    return ".".join(reversed(parts))


def _validate(node: ast.expr) -> None:
    if isinstance(node, ast.Constant):
        if type(node.value) not in (int, float):
            raise ExprError("only numeric constants are allowed")
    elif isinstance(node, (ast.Name, ast.Attribute)):
        _dotted(node)
    elif isinstance(node, ast.BoolOp):
        if not isinstance(node.op, (ast.And, ast.Or)):
            raise ExprError("unsupported boolean operator")
        for value in node.values:
            _validate(value)
    elif isinstance(node, ast.UnaryOp):
        if type(node.op) not in _UNARY:
            raise ExprError("unsupported unary operator")
        _validate(node.operand)
    elif isinstance(node, ast.BinOp):
        if type(node.op) not in _BINARY:
            raise ExprError(f"unsupported operator: {type(node.op).__name__}")
        _validate(node.left)
        _validate(node.right)
    elif isinstance(node, ast.Compare):
        if any(type(op) not in _COMPARE for op in node.ops):
            raise ExprError("unsupported comparison operator")
        _validate(node.left)
        for comparator in node.comparators:
            _validate(comparator)
    elif isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise ExprError("only ratio, min, max and abs may be called")
        if node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
            raise ExprError("functions take positional arguments only")
        arity = _FUNCTIONS[node.func.id]
        if (arity is None and not node.args) or (arity is not None and len(node.args) != arity):
            raise ExprError(f"wrong number of arguments to {node.func.id}")
        for arg in node.args:
            _validate(arg)
    else:
        raise ExprError(f"unsupported syntax: {type(node).__name__}")


def _collect_names(node: ast.AST, found: set[str]) -> None:
    if isinstance(node, (ast.Name, ast.Attribute)):
        found.add(_dotted(node))
    elif isinstance(node, ast.Call):
        for arg in node.args:
            _collect_names(arg, found)
    else:
        for child in ast.iter_child_nodes(node):
            _collect_names(child, found)


def _eval(node: ast.expr, env: Mapping[str, float]) -> float | bool:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.Name, ast.Attribute)):
        key = _dotted(node)
        if key not in env:
            raise UnknownQuantity(key)
        value = env[key]
        if type(value) not in (int, float, bool):
            raise ExprError(f"quantity {key} is not a number")
        return value
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval(v, env) for v in node.values)
        return any(_eval(v, env) for v in node.values)
    if isinstance(node, ast.UnaryOp):
        return _UNARY[type(node.op)](_eval(node.operand, env))
    if isinstance(node, ast.BinOp):
        left, right = _eval(node.left, env), _eval(node.right, env)
        if isinstance(node.op, ast.Div) and right == 0:
            raise ExprError("division by zero")
        return _BINARY[type(node.op)](left, right)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval(comparator, env)
            if not _COMPARE[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        args = [_eval(a, env) for a in node.args]
        name = node.func.id
        if name == "ratio":
            if args[1] == 0:
                raise ExprError("division by zero in ratio")
            return args[0] / args[1]
        if name == "min":
            return min(args)
        if name == "max":
            return max(args)
        return abs(args[0])
    raise ExprError(f"unsupported syntax: {type(node).__name__}")
