from pydantic import BaseModel, ConfigDict

from semproxy.encoder import _describe, _unmapped_terms
from semproxy.frame import Frame
from semproxy.llm.base import LocalModel, Message
from semproxy.relations import Extraction, Relation, extract, map_relations
from semproxy.store import Proposal
from semproxy.teacher import Teacher


class DecodedTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hosted_text: str
    target_extraction: Extraction
    source_relations: list[Relation]
    unmapped: list[str]
    source_text: str
    proposals: list[Proposal]


_EMPTY = Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[])


class Decoder:
    def __init__(self, model: LocalModel, teacher: Teacher):
        self.model = model
        self.teacher = teacher

    def decode(self, hosted_text: str, frame: Frame, session_id: str) -> tuple[DecodedTurn, Frame]:
        if not hosted_text.strip():
            empty = DecodedTurn(hosted_text=hosted_text, target_extraction=_EMPTY, source_relations=[],
                                unmapped=[], source_text="", proposals=[])
            return empty, frame

        extraction = extract(hosted_text, "target", frame, self.model)
        first = map_relations(extraction.relations, frame, to="source")
        proposals: list[Proposal] = []
        for term in _unmapped_terms(extraction.terms, first.unmapped_terms, frame, "target"):
            proposal = self.teacher.propose(term, "target", hosted_text, frame, session_id)
            if proposal is not None:
                frame = frame.with_provisional(proposal.entry)
                proposals.append(proposal)

        mapped = map_relations(extraction.relations, frame, to="source")
        unmapped = _unmapped_terms(extraction.terms, mapped.unmapped_terms, frame, "target")
        source_text = ""
        if mapped.mapped:
            source_text = self.model.complete_text([
                Message(
                    role="system",
                    content=f"Write the conclusions below as a short answer about {frame.map.source_domain}. "
                    "State exactly these relations, in plain sentences, and nothing else.",
                ),
                Message(role="user", content=f"Relations (subject | predicate | object):\n{_describe(mapped.mapped)}"),
            ]).strip()

        turn = DecodedTurn(
            hosted_text=hosted_text,
            target_extraction=extraction,
            source_relations=mapped.mapped,
            unmapped=unmapped,
            source_text=source_text,
            proposals=proposals,
        )
        return turn, frame
