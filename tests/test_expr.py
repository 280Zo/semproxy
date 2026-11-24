import pytest

from semproxy.expr import ExprError, UnknownQuantity, evaluate, names, parse


def test_evaluates_ratio_and_comparison():
    assert evaluate("ratio(e1.level, e1.capacity) >= 0.9", {"e1.level": 9, "e1.capacity": 10}) is True
    assert evaluate("min(a, b) + 1", {"a": 2, "b": 5}) == 3


def test_names_collects_dotted_quantities():
    assert names(parse("ratio(e1.level, e1.capacity) < 1 and not x")) == {"e1.level", "e1.capacity", "x"}


def test_unknown_quantity():
    with pytest.raises(UnknownQuantity) as ei:
        evaluate("a > 1", {})
    assert ei.value.name == "a"


@pytest.mark.parametrize("src", [
    "__import__('os').system('x')", "a.__class__", "(lambda: 1)()", "[1,2]",
    "open('f')", "a if b else c", "x ** 2", "1" + " + 1" * 300,
])
def test_rejects_hostile_expressions(src):
    with pytest.raises(ExprError):
        parse(src)


def test_division_by_zero_is_expr_error():
    with pytest.raises(ExprError):
        evaluate("ratio(a, b)", {"a": 1, "b": 0})


def test_chained_comparison_and_boolean_ops():
    env = {"a": 0.5}
    assert evaluate("0 < a <= 1", env) is True
    assert evaluate("a > 1 or a < 0.6", env) is True
    assert evaluate("not (a > 1) and -a < 0", env) is True


def test_node_limit_and_length_limit_are_separate():
    node_heavy = " + ".join(["1"] * 40)
    assert len(node_heavy) < 500
    with pytest.raises(ExprError, match="nodes"):
        parse(node_heavy)
    long_but_small = "a" * 501
    with pytest.raises(ExprError, match="longer"):
        parse(long_but_small)


@pytest.mark.parametrize("src", ["9" * 400 + " / 1", "ratio(" + "9" * 400 + ", 1)", "9" * 400 + " + 1.5"])
def test_overflow_is_expr_error(src):
    with pytest.raises(ExprError):
        evaluate(src, {})


@pytest.mark.parametrize("value", [None, "x", [1]])
def test_non_numeric_env_value_is_expr_error(value):
    with pytest.raises(ExprError):
        evaluate("a * 1000", {"a": value})


def test_rejects_syntax_errors_and_string_constants():
    for src in ["a <", "'text' == a", "f(a)", "ratio(a)"]:
        with pytest.raises(ExprError):
            parse(src)
