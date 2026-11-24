from pathlib import Path

from semproxy.roles import load_role_vocabulary


def test_vocabulary_loads_all_roles():
    v = load_role_vocabulary(Path("config/roles.json"))
    assert v.has("storage") and v.has("feedback_balancing") and v.has("threshold")
    assert not v.has("pressure")
    assert len(v.roles) == 17
