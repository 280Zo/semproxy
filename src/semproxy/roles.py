from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict


class RoleDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    framework: Literal["bond_graph", "stock_flow", "common"]
    description: str


class RoleVocabulary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    roles: list[RoleDef]

    def has(self, role_id: str) -> bool:
        return any(r.id == role_id for r in self.roles)


def load_role_vocabulary(path: Path) -> RoleVocabulary:
    return RoleVocabulary.model_validate_json(Path(path).read_text(encoding="utf-8"))
