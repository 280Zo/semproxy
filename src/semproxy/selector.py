from semproxy.frame import Frame
from semproxy.laws import TargetLibrary
from semproxy.llm.base import LocalModel
from semproxy.relations import extract
from semproxy.store import MapStore
from semproxy.teacher import Teacher
from semproxy.validation import normalize_term


class UnknownDomainError(LookupError):
    pass


class NoAdequateAnalogyError(RuntimeError):
    def __init__(self, uncovered: list[str], best: float):
        super().__init__(f"no target domain covers enough of the problem (best coverage {best:.2f})")
        self.uncovered = uncovered
        self.best = best


def coverage(terms: list[str], frame: Frame, library: TargetLibrary, roles: dict[str, str]) -> float:
    if not terms:
        return 1.0
    covered = sum(
        1
        for t in terms
        if frame.lookup(t, "source") is not None or roles.get(t) in library.supported_roles
    )
    return covered / len(terms)


def _uncovered(terms: list[str], frame: Frame, library: TargetLibrary, roles: dict[str, str]) -> list[str]:
    return [t for t in terms if frame.lookup(t, "source") is None and roles.get(t) not in library.supported_roles]


class FrameSelector:
    def __init__(
        self,
        store: MapStore,
        libraries: dict[str, TargetLibrary],
        model: LocalModel,
        teacher: Teacher,
        min_coverage: float = 0.8,
    ):
        self.store = store
        self.libraries = libraries
        self.model = model
        self.teacher = teacher
        self.min_coverage = min_coverage

    def select(self, source_text: str, domain_key: str, exclude: set[str] = frozenset()) -> Frame:
        if not self.store.has_domain(domain_key):
            raise UnknownDomainError(domain_key)
        frames = [
            Frame(self.store.latest(domain_key, target))
            for target in sorted(self.store.targets(domain_key))
            if target not in exclude and target in self.libraries
        ]
        if not frames:
            raise NoAdequateAnalogyError(uncovered=[], best=0.0)

        # A failed extraction propagates as LocalModelError: without terms there is nothing to score.
        extracted = extract(source_text, "source", frames[0], self.model).terms
        seen: dict[str, str] = {}
        for term in extracted:
            key = normalize_term(term)
            if key:
                seen.setdefault(key, term)
        terms = list(seen.values())
        unknown_somewhere = [t for t in terms if any(f.lookup(t, "source") is None for f in frames)]
        roles = self.teacher.classify(unknown_somewhere, source_text) if unknown_somewhere else {}

        best_frame, best_score = frames[0], -1.0
        for frame in frames:
            score = coverage(terms, frame, self.libraries[frame.map.target_domain], roles)
            if score > best_score:
                best_frame, best_score = frame, score
        if best_score < self.min_coverage:
            library = self.libraries[best_frame.map.target_domain]
            raise NoAdequateAnalogyError(uncovered=_uncovered(terms, best_frame, library, roles), best=best_score)
        return best_frame
