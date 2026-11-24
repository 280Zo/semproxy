import json
from pathlib import Path

import pytest

from semproxy.expr import ExprError
from semproxy.laws import load_libraries

ROOT = Path(__file__).resolve().parent.parent


def test_seed_libraries_load_with_required_mechanisms(libs):
    assert set(libs) == {"hydraulics", "structural", "electrical"}
    hyd = {m.name: m for m in libs["hydraulics"].mechanisms}
    assert hyd["overflow"].required_roles == ["storage", "threshold"]
    assert hyd["rupture"].required_roles == ["effort", "threshold"]
    assert hyd["water hammer"].required_roles == ["inertia", "flow"]
    st = {m.name: m for m in libs["structural"].mechanisms}
    assert st["progressive collapse"].required_roles == ["threshold", "junction"]
    assert st["yield"].required_roles == ["effort", "threshold"]


def _write(dir_: Path, name: str, data: dict) -> None:
    (dir_ / name).write_text(json.dumps(data))


def _lib(domain: str, expr: str | None = None) -> dict:
    return {"domain": domain, "framework": "bond_graph", "supported_roles": ["flow"],
            "laws": [{"id": "l1", "text": "t", "expr": expr, "roles": ["flow"]}], "mechanisms": []}


def test_duplicate_domain_raises(tmp_path):
    _write(tmp_path, "a.json", _lib("x"))
    _write(tmp_path, "b.json", _lib("x"))
    with pytest.raises(ValueError, match="duplicate"):
        load_libraries(tmp_path)


def test_bad_law_expression_raises(tmp_path):
    _write(tmp_path, "a.json", _lib("x", "__import__('os')"))
    with pytest.raises(ExprError):
        load_libraries(tmp_path)
