"""Per-agent chat models, provider-agnostic through LangChain (plan section 14)."""

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel

from thesis_system.config import AgentName, ModelsConfig, ModelSpec
from thesis_system.errors import ConfigError


def model_spec(agent: AgentName, cfg: ModelsConfig) -> ModelSpec:
    tier = cfg.agents[agent]
    spec = cfg.tiers[tier]
    if not spec.model:
        raise ConfigError(f"No model set for tier {tier!r} (used by {agent}) in config/app.toml.")
    return spec


def chat_model(agent: AgentName, cfg: ModelsConfig) -> BaseChatModel:
    spec = model_spec(agent, cfg)
    model = init_chat_model(spec.model, **spec.params)
    if not isinstance(model, BaseChatModel):
        raise ConfigError(f"Model spec for {agent} must name a concrete model.")
    return model
