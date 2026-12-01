import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from thesis_system.domain.ticket import Structure
from thesis_system.errors import ConfigError


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RiskLimits(_Frozen):
    max_loss_pct_equity: float = Field(gt=0, le=1)
    share_loss_fraction: float = Field(gt=0, le=1)
    share_stress_loss_fraction: float = Field(gt=0, le=1)
    allowed_structures: frozenset[Structure]


class ExecutionConfig(_Frozen):
    enabled: bool = False
    kill_switch: bool = True


class RiskConfig(_Frozen):
    version: int
    limits: RiskLimits
    execution: ExecutionConfig = ExecutionConfig()


def load_risk_config(path: Path) -> RiskConfig:
    try:
        with path.open("rb") as f:
            return RiskConfig.model_validate(tomllib.load(f))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as e:
        raise ConfigError(f"Invalid risk config at {path}: {e}") from e


@dataclass(frozen=True)
class Settings:
    workspace: Path
    risk_config_path: Path

    @property
    def state_db(self) -> Path:
        return self.workspace / "state.db"

    @property
    def checkpoint_db(self) -> Path:
        return self.workspace / "checkpoints.db"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            workspace=Path(os.environ.get("THESIS_WORKSPACE", "workspace")).resolve(),
            risk_config_path=Path(
                os.environ.get("THESIS_RISK_CONFIG", "config/risk.toml")
            ).resolve(),
        )
