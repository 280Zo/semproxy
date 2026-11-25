from pathlib import Path

import pytest

from semproxy.laws import TargetLibrary, load_libraries
from semproxy.roles import RoleVocabulary, load_role_vocabulary
from semproxy.schema import IsomorphismMap

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def vocab() -> RoleVocabulary:
    return load_role_vocabulary(ROOT / "config" / "roles.json")


@pytest.fixture
def libs() -> dict[str, TargetLibrary]:
    return load_libraries(ROOT / "config" / "libraries")


@pytest.fixture
def sample_map() -> IsomorphismMap:
    return IsomorphismMap.model_validate_json((ROOT / "examples" / "maps" / "data-capture-hydraulics.json").read_text())


@pytest.fixture
def sample_frame(sample_map):
    from semproxy.frame import Frame

    return Frame(sample_map)
