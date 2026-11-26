import os
import re
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from semproxy.laws import TargetLibrary
from semproxy.roles import RoleVocabulary
from semproxy.schema import IsomorphismMap, MapEntry
from semproxy.validation import validate_map

_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_VERSION_FILE = re.compile(r"^v([1-9]\d*)\.json$")
_REPLACED_SUFFIX = re.compile(r"@v\d+$")
_SLUG_CHARS = re.compile(r"[^a-z0-9_-]+")


class InvalidKeyError(ValueError):
    pass


def validate_domain_key(key: str) -> str:
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise InvalidKeyError(f"invalid key: {key!r}")
    return key


def target_slug(target_domain: str) -> str:
    slug = _SLUG_CHARS.sub("-", target_domain.strip().lower()).strip("-_")
    return validate_domain_key(slug)


def _write_tmp(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    return Path(name)


def _atomic_write(path: Path, text: str) -> None:
    os.replace(_write_tmp(path, text), path)


def _atomic_create(path: Path, text: str) -> None:
    """Publish a complete file at path; fail with FileExistsError if it exists."""
    tmp = _write_tmp(path, text)
    try:
        os.link(tmp, path)
    finally:
        tmp.unlink()


class MapStore:
    def __init__(self, root: Path, seed_libraries: dict[str, TargetLibrary] | None = None):
        self.root = Path(root)
        self._seed = dict(seed_libraries or {})

    def _dir(self, domain_key: str, target_domain: str) -> Path:
        return self.root / "maps" / validate_domain_key(domain_key) / target_slug(target_domain)

    def _versions(self, directory: Path) -> list[int]:
        if not directory.is_dir():
            return []
        found = (_VERSION_FILE.fullmatch(p.name) for p in directory.iterdir())
        return sorted(int(m.group(1)) for m in found if m)

    def save_map(self, m: IsomorphismMap) -> IsomorphismMap:
        directory = self._dir(m.domain_key, m.target_domain)
        directory.mkdir(parents=True, exist_ok=True)
        versions = self._versions(directory)
        saved = m.model_copy(deep=True, update={"version": (versions[-1] + 1) if versions else 1})
        _atomic_create(directory / f"v{saved.version}.json", saved.model_dump_json(indent=2))
        return saved

    def latest(self, domain_key: str, target_domain: str) -> IsomorphismMap | None:
        versions = self._versions(self._dir(domain_key, target_domain))
        return self.get(domain_key, target_domain, versions[-1]) if versions else None

    def get(self, domain_key: str, target_domain: str, version: int) -> IsomorphismMap:
        path = self._dir(domain_key, target_domain) / f"v{int(version)}.json"
        return IsomorphismMap.model_validate_json(path.read_text(encoding="utf-8"))

    def targets(self, domain_key: str) -> list[str]:
        directory = self.root / "maps" / validate_domain_key(domain_key)
        if not directory.is_dir():
            return []
        names = []
        for sub in directory.iterdir():
            versions = self._versions(sub)
            if versions:
                m = IsomorphismMap.model_validate_json((sub / f"v{versions[-1]}.json").read_text(encoding="utf-8"))
                names.append(m.target_domain)
        return sorted(names)

    def has_domain(self, domain_key: str) -> bool:
        return bool(self.targets(domain_key))

    def save_library(self, lib: TargetLibrary) -> None:
        """Store a new target library. Raises FileExistsError if one with the same slug exists."""
        _atomic_create(self.root / "libraries" / f"{target_slug(lib.domain)}.json", lib.model_dump_json(indent=2))

    def libraries(self) -> dict[str, TargetLibrary]:
        merged = dict(self._seed)
        directory = self.root / "libraries"
        if directory.is_dir():
            for path in sorted(directory.glob("*.json")):
                lib = TargetLibrary.model_validate_json(path.read_text(encoding="utf-8"))
                if lib.domain in merged:
                    raise ValueError(f"target library {lib.domain!r} is defined more than once")
                merged[lib.domain] = lib
        return merged


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    domain_key: str
    target_domain: str
    entry: MapEntry
    rationale: str
    session_id: str | None
    created_at: datetime
    status: Literal["pending", "confirmed", "rejected"] = "pending"
    curator_comment: str | None = None


class ProposalQueue:
    def __init__(self, root: Path):
        self.root = Path(root) / "proposals"

    def _path(self, domain_key: str) -> Path:
        return self.root / f"{validate_domain_key(domain_key)}.jsonl"

    def _load(self, domain_key: str) -> list[Proposal]:
        path = self._path(domain_key)
        if not path.exists():
            return []
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [Proposal.model_validate_json(line) for line in lines]

    def _save(self, domain_key: str, proposals: list[Proposal]) -> None:
        _atomic_write(self._path(domain_key), "".join(p.model_dump_json() + "\n" for p in proposals))

    def add(self, p: Proposal) -> None:
        proposals = self._load(p.domain_key)
        if any(existing.id == p.id for existing in proposals):
            raise ValueError(f"proposal id {p.id!r} already exists")
        self._save(p.domain_key, [*proposals, p])

    def all(self, domain_key: str) -> list[Proposal]:
        return self._load(domain_key)

    def pending(self, domain_key: str) -> list[Proposal]:
        return [p for p in self._load(domain_key) if p.status == "pending"]

    def _find(self, proposal_id: str) -> tuple[str, list[Proposal], int]:
        if self.root.is_dir():
            for path in sorted(self.root.glob("*.jsonl")):
                domain_key = path.stem
                proposals = self._load(domain_key)
                for index, p in enumerate(proposals):
                    if p.id == proposal_id:
                        return domain_key, proposals, index
        raise KeyError(proposal_id)

    def resolve(
        self,
        proposal_id: str,
        decision: Literal["confirm", "reject"],
        store: MapStore,
        edited: MapEntry | None = None,
        vocab: RoleVocabulary | None = None,
    ) -> IsomorphismMap | None:
        """Confirm or reject a proposal. With `vocab`, a confirmation that would make the map invalid is refused."""
        if decision not in ("confirm", "reject"):
            raise ValueError(f"unknown decision: {decision!r}")
        domain_key, proposals, index = self._find(proposal_id)
        proposal = proposals[index]
        if proposal.status != "pending":
            raise ValueError(f"proposal {proposal_id!r} is already {proposal.status}")

        if decision == "reject":
            proposals[index] = proposal.model_copy(update={"status": "rejected"})
            self._save(domain_key, proposals)
            return None

        latest = store.latest(proposal.domain_key, proposal.target_domain)
        if latest is None:
            raise ValueError(f"no map for {proposal.domain_key!r} / {proposal.target_domain!r}")
        new_version = latest.version + 1
        entry = (edited or proposal.entry).model_copy(deep=True)
        entry.status = "confirmed"
        entry.provenance = entry.provenance.model_copy(update={"confirmed_by": "user", "confirmed_at": date.today()})

        updated = latest.model_copy(deep=True)
        lists = {"element": updated.elements, "process": updated.processes, "state": updated.states}
        # An entry and all its earlier replacements share a base id ("e1", "e1@v2", ...).
        base = _REPLACED_SUFFIX.sub("", entry.id)
        lineage = [e for group in lists.values() for e in group if _REPLACED_SUFFIX.sub("", e.id) == base]
        if lineage:
            for old in lineage:
                if old.status == "confirmed":
                    old.status = "deprecated"
            entry.id = f"{base}@v{new_version}"
        lists[entry.kind].append(entry)

        if vocab is not None:
            issues = validate_map(updated, vocab, store.libraries().get(updated.target_domain))
            if issues:
                codes = ", ".join(sorted({i.code for i in issues}))
                raise ValueError(f"confirming {proposal_id!r} would make the map invalid ({codes})")

        saved = store.save_map(updated)
        proposals[index] = proposal.model_copy(update={"status": "confirmed"})
        self._save(domain_key, proposals)
        return saved
