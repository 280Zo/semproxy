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


def electrical_variant(m: IsomorphismMap) -> IsomorphismMap:
    """The data-capture map retargeted to electrical, with every target term renamed."""
    e = m.model_copy(deep=True, update={"target_domain": "electrical", "map_id": "data-capture-electrical", "breakpoints": []})
    names = {"e1": "capacitor", "e2": "supply wire", "e3": "load", "e4": "breakdown voltage", "e5": "wire rating",
             "p1": "charges", "p2": "discharges", "s0": "capacitor below breakdown", "s1": "capacitor saturated"}
    for entry in [*e.elements, *e.processes, *e.states]:
        entry.target = names[entry.id]
        if hasattr(entry, "target_aliases"):
            entry.target_aliases = []
    return e


@pytest.fixture
def proxy_env_factory(tmp_path, sample_map, libs, vocab):
    from semproxy.llm import ScriptedHosted, ScriptedLocal
    from semproxy.proxy import SemanticProxy
    from semproxy.session import SessionStore
    from semproxy.store import MapStore, ProposalQueue

    def make(local_script=(), hosted_scripts=(), extra_maps=(), **overrides):
        store = MapStore(tmp_path, seed_libraries=libs)
        store.save_map(sample_map)
        for extra in extra_maps:
            store.save_map(extra)
        local = ScriptedLocal(list(local_script))
        pending = [list(s) for s in hosted_scripts]
        made = []

        def factory():
            hosted = ScriptedHosted(pending.pop(0) if pending else [])
            made.append(hosted)
            return hosted

        kwargs = dict(store=store, queue=ProposalQueue(tmp_path), sessions=SessionStore(tmp_path), libraries=libs,
                      vocab=vocab, local=local, hosted_factory=factory)
        kwargs.update(overrides)
        return SemanticProxy(**kwargs), local, made

    return make


@pytest.fixture
def sample_frame(sample_map):
    from semproxy.frame import Frame

    return Frame(sample_map)
