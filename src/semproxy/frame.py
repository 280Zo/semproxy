from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

from semproxy.schema import Element, IsomorphismMap, Process, State
from semproxy.validation import normalize_term

Side = Literal["source", "target"]
_LIVE = ("confirmed", "provisional")


class FrameRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    map_id: str
    version: int
    target_domain: str


@dataclass(frozen=True)
class Frame:
    """The session's active map plus any provisional entries added during the session.

    The lookup index is built once; treat the map as read-only after constructing a Frame.
    """

    map: IsomorphismMap
    provisional: tuple[Element | Process, ...] = ()
    _index: dict[Side, dict[str, Element | Process | State]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        index: dict[Side, dict[str, Element | Process | State]] = {"source": {}, "target": {}}
        entries = [*self.map.elements, *self.map.processes, *self.map.states, *self.provisional]
        live = [e for e in entries if e.status in _LIVE]
        # Primary names are indexed before aliases so an alias can never shadow another entry's name.
        for side in ("source", "target"):
            for names in ([getattr(e, side)] for e in live), (getattr(e, f"{side}_aliases", []) for e in live):
                for entry, terms in zip(live, names):
                    for term in terms:
                        key = normalize_term(term)
                        if key:
                            index[side].setdefault(key, entry)
        object.__setattr__(self, "_index", index)

    @property
    def ref(self) -> FrameRef:
        return FrameRef(map_id=self.map.map_id, version=self.map.version, target_domain=self.map.target_domain)

    def lookup(self, term: str, side: Side) -> Element | Process | State | None:
        return self._index[side].get(normalize_term(term))

    def terms(self, side: Side) -> set[str]:
        return set(self._index[side])

    def with_provisional(self, entry: Element | Process) -> "Frame":
        return Frame(self.map, (*self.provisional, entry))

    def is_provisional(self, entry_id: str) -> bool:
        if any(e.id == entry_id for e in self.provisional):
            return True
        entries = [*self.map.elements, *self.map.processes, *self.map.states]
        return any(e.id == entry_id and e.status == "provisional" for e in entries)
