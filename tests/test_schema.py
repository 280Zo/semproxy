import json

import pytest
from pydantic import TypeAdapter, ValidationError

from semproxy.schema import Condition, MapEntry, State, export_json_schema


def test_condition_requires_expr_or_text():
    with pytest.raises(ValidationError):
        Condition()
    assert Condition(text="no partial writes").judge_only is True
    assert Condition(expr="ratio(a, b) < 1").judge_only is False


def test_condition_rejects_contradictory_judge_only_and_extra_fields():
    with pytest.raises(ValidationError):
        Condition(expr="a < 1", judge_only=True)
    with pytest.raises(ValidationError):
        Condition(text="t", unexpected=1)


def test_map_entry_discriminates_kind():
    e = TypeAdapter(MapEntry).validate_python({"kind": "state", "id": "s1", "source": "saturated",
        "target": "tank full", "condition": {"expr": "e1.fill >= 1"}, "status": "confirmed",
        "provenance": {"proposed_by": "curator", "confirmed_by": "user",
                       "confirmed_at": "2026-11-23", "rationale": "r"}})
    assert isinstance(e, State)


def test_export_json_schema(tmp_path):
    p = tmp_path / "s.json"
    export_json_schema(p)
    assert json.loads(p.read_text())["title"] == "IsomorphismMap"
