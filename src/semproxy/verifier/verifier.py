from semproxy.decoder import DecodedTurn
from semproxy.encoder import EncodedTurn
from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import LocalModel
from semproxy.schema import Constraint
from semproxy.verifier.checks import (
    _element,
    check_mechanisms,
    check_quantitative,
    check_role_consistency,
    check_round_trip,
    check_unmapped,
    run_judge,
)
from semproxy.verifier.report import Flag, VerificationReport


class Verifier:
    def __init__(self, model: LocalModel):
        self.model = model

    def verify(
        self,
        encoded: EncodedTurn,
        decoded: DecodedTurn,
        frame: Frame,
        library: TargetLibrary,
        constraints: list[Constraint],
    ) -> VerificationReport:
        unmapped = check_unmapped(decoded, frame)
        x = decoded.target_extraction
        if not (x.relations or x.mechanisms or x.numeric_claims):
            # An answer the proxy could not read is unverified, never "ok".
            reason = "the answer is empty" if not decoded.hosted_text.strip() else "nothing in the answer could be read for checking"
            unmapped = unmapped.model_copy(update={
                "status": "flagged",
                "flags": [*unmapped.flags, Flag(check="unmapped", severity="error", claim="(whole answer)", reason=reason)],
            })
        results = [
            unmapped,
            check_mechanisms(decoded, frame, library, constraints),
            check_role_consistency(decoded, frame, constraints),
            check_quantitative(decoded, frame, constraints),
            check_round_trip(decoded, frame, self.model),
        ]

        items: list[str] = []
        touched = {
            e.id: e
            for r in decoded.target_extraction.relations
            for term in (r.subject, r.object)
            if (e := _element(frame, term)) is not None
        }
        for element in touched.values():
            items += [c.text for c in element.validity if c.judge_only and c.text]
        for result in results[1:3]:
            items += [f"{f.claim}: {f.reason}" for f in result.flags if f.severity == "warn"]
        results.append(run_judge(list(dict.fromkeys(items)), decoded.source_text or encoded.source_text, self.model))
        return VerificationReport(results=results)
