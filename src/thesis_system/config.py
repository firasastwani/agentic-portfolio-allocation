import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self, get_args

from dotenv import dotenv_values, load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from thesis_system.domain.ladder import WalkPolicy
from thesis_system.domain.ticket import Structure
from thesis_system.errors import ConfigError


def load_app_environment(project_root: Path) -> None:
    """Load the project defaults and prefer its nonblank OpenAI key for this process."""
    env_file = project_root / ".env"
    if load_dotenv(env_file, override=False):
        key = dotenv_values(env_file).get("OPENAI_API_KEY")
        if key and key.strip():
            os.environ["OPENAI_API_KEY"] = key.strip()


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
    vertical_fee_per_leg: float = Field(default=1, gt=0, allow_inf_nan=False)
    portfolio_max_age_seconds: int = Field(default=120, gt=0)
    material_haircut_pct: int = Field(default=50, ge=1, le=100)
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
    manual_walk: WalkPolicy = WalkPolicy()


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


class MarketDataValidationConfig(_Frozen):
    """Initial thresholds for the deterministic market-data quality gate."""

    live_max_age_seconds: int = Field(default=120, gt=0)
    closed_analysis_max_age_seconds: int = Field(default=259_200, gt=0)
    max_chain_underlying_deviation_pct: float = Field(default=0.05, gt=0, le=1)
    max_option_spread_pct: float = Field(default=0.20, gt=0, le=1)
    min_option_open_interest: int = Field(default=10, ge=0)


class MarketDataConfig(_Frozen):
    validation: MarketDataValidationConfig = MarketDataValidationConfig()


class QuantSandboxConfig(_Frozen):
    """Non-secret, immutable runtime image and resource policy for generated tools."""

    image: str = ""
    cpus: float = Field(default=2, gt=0, le=8)
    memory_mb: int = Field(default=1024, ge=128, le=16_384)
    wall_time_s: int = Field(default=120, ge=1, le=900)

    @model_validator(mode="after")
    def _image_is_immutable_when_configured(self) -> Self:
        if self.image and "@sha256:" not in self.image:
            raise ValueError("Quant sandbox image must be pinned by sha256 digest")
        return self


class QuantConfig(_Frozen):
    sandbox: QuantSandboxConfig = QuantSandboxConfig()


class AppConfig(_Frozen):
    webull: WebullConfig = WebullConfig()
    market_data: MarketDataConfig = MarketDataConfig()
    quant: QuantConfig = QuantConfig()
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
