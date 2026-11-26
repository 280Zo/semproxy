from semproxy.decoder import DecodedTurn
from semproxy.encoder import EncodedTurn
from semproxy.relations import Extraction, map_relations


def decoded_with(frame, relations=(), mechanisms=(), numeric_claims=(), unmapped=(), source_text="answer"):
    """A DecodedTurn built from target-side relations, with source relations mapped through the frame."""
    extraction = Extraction(relations=list(relations), terms=[], numeric_claims=list(numeric_claims),
                            mechanisms=list(mechanisms))
    back = map_relations(list(relations), frame, to="source")
    return DecodedTurn(hosted_text="hosted", target_extraction=extraction, source_relations=back.mapped,
                       unmapped=list(unmapped), source_text=source_text, proposals=[])


def encoded_stub():
    return EncodedTurn(source_text="question", source_extraction=Extraction(relations=[], terms=[], numeric_claims=[], mechanisms=[]),
                       target_relations=[], target_text="t", constraints=[], proposals=[], unmapped=[], leak_retries=0)
