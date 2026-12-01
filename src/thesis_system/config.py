import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from thesis_system.domain.ticket import Structure
from thesis_system.errors import ConfigError

AgentName = Literal[
    "orchestrator",
    "market_data",
    "research",
    "macro",
    "portfolio",
    "quant",
    "critic",
    "decision",
    "execution",
]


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


class ModelSpec(_Frozen):
    model: str = ""  # "provider:model"; empty means not chosen yet
    params: dict[str, Any] = Field(default_factory=dict)  # passed to the provider's chat model


class ModelsConfig(_Frozen):
    tiers: dict[str, ModelSpec]
    agents: dict[AgentName, str]  # agent -> tier name

    @model_validator(mode="after")
    def _every_agent_has_a_known_tier(self) -> Self:
        missing = set(get_args(AgentName)) - set(self.agents)
        if missing:
            raise ValueError(f"No tier assigned for agents: {sorted(missing)}")
        unknown = {tier for tier in self.agents.values() if tier not in self.tiers}
        if unknown:
            raise ValueError(f"Agents reference undefined tiers: {sorted(unknown)}")
        return self


class WebullConfig(_Frozen):
    region: str = "us"
    api_endpoint: str | None = None


class AppConfig(_Frozen):
    webull: WebullConfig = WebullConfig()
    models: ModelsConfig


def _load_toml[M: BaseModel](path: Path, model: type[M]) -> M:
    try:
        with path.open("rb") as f:
            return model.model_validate(tomllib.load(f))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as e:
        raise ConfigError(f"Invalid config at {path}: {e}") from e


def load_risk_config(path: Path) -> RiskConfig:
    return _load_toml(path, RiskConfig)


def load_app_config(path: Path) -> AppConfig:
    return _load_toml(path, AppConfig)


@dataclass(frozen=True)
class Settings:
    workspace: Path
    risk_config_path: Path
    app_config_path: Path

    @property
    def state_db(self) -> Path:
        return self.workspace / "state.db"

    @property
    def checkpoint_db(self) -> Path:
        return self.workspace / "checkpoints.db"

    @property
    def logs_dir(self) -> Path:
        return self.workspace / "logs"

    @classmethod
    def from_env(cls) -> "Settings":
        def path(var: str, default: str) -> Path:
            return Path(os.environ.get(var, default)).resolve()

        return cls(
            workspace=path("THESIS_WORKSPACE", "workspace"),
            risk_config_path=path("THESIS_RISK_CONFIG", "config/risk.toml"),
            app_config_path=path("THESIS_APP_CONFIG", "config/app.toml"),
        )
