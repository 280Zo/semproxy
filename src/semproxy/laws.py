from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from semproxy.expr import parse


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Law(_Model):
    id: str
    text: str
    expr: str | None = None
    roles: list[str]


class Mechanism(_Model):
    name: str
    aliases: list[str] = []
    required_roles: list[str]


class TargetLibrary(_Model):
    domain: str
    framework: Literal["bond_graph", "stock_flow"]
    supported_roles: list[str]
    laws: list[Law]
    mechanisms: list[Mechanism]


def load_libraries(directory: Path) -> dict[str, TargetLibrary]:
    libraries: dict[str, TargetLibrary] = {}
    for path in sorted(Path(directory).glob("*.json")):
        library = TargetLibrary.model_validate_json(path.read_text(encoding="utf-8"))
        if library.domain in libraries:
            raise ValueError(f"duplicate target library domain: {library.domain}")
        for law in library.laws:
            if law.expr is not None:
                parse(law.expr)
        libraries[library.domain] = library
    return libraries
