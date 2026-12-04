import os
from pathlib import Path
from typing import get_args

import pytest

from tests.conftest import REPO_ROOT
from thesis_system.brokers.webull import WebullCredentials
from thesis_system.config import (
    AgentName,
    ModelsConfig,
    ModelSpec,
    QuantSandboxConfig,
    load_app_config,
    load_app_environment,
)
from thesis_system.errors import ConfigError
from thesis_system.models import chat_model, model_spec

ALL_AGENTS = dict.fromkeys(get_args(AgentName), "strong")
APP_CONFIG = REPO_ROOT / "config" / "app.toml"


def test_shipped_app_config_loads() -> None:
    cfg = load_app_config(APP_CONFIG)
    assert cfg.webull.region == "us"
    assert "@sha256:" in cfg.quant.sandbox.image
    assert set(cfg.models.agents) == set(get_args(AgentName))


@pytest.mark.parametrize(
    ("agent", "model_name"), [("decision", "gpt-6.2-sol"), ("quant", "gpt-5.3-codex")]
)
def test_shipped_models_build_on_responses_api(
    monkeypatch: pytest.MonkeyPatch, agent: AgentName, model_name: str
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    model = chat_model(agent, load_app_config(APP_CONFIG).models)
    assert getattr(model, "model_name", None) == model_name
    assert getattr(model, "use_responses_api", None) is True


def test_agent_without_tier_is_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "app.toml"
    bad.write_text('[models.tiers.strong]\nmodel = "openai:x"\n[models.agents]\nquant = "strong"\n')
    with pytest.raises(ConfigError, match="No tier assigned"):
        load_app_config(bad)


def test_undefined_tier_is_rejected() -> None:
    with pytest.raises(ValueError, match="undefined tiers"):
        ModelsConfig(tiers={}, agents=ALL_AGENTS)


def test_model_spec_resolves_through_tier() -> None:
    cfg = ModelsConfig(tiers={"strong": ModelSpec(model="openai:some-model")}, agents=ALL_AGENTS)
    assert model_spec("critic", cfg).model == "openai:some-model"


def test_unset_model_fails_with_clear_error() -> None:
    cfg = ModelsConfig(tiers={"strong": ModelSpec()}, agents=ALL_AGENTS)
    with pytest.raises(ConfigError, match="No model set"):
        model_spec("critic", cfg)


def test_mutable_quant_sandbox_image_is_rejected() -> None:
    with pytest.raises(ValueError, match="sha256"):
        QuantSandboxConfig(image="python:3.13-slim")


def test_webull_credentials_required_and_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEBULL_APP_KEY", raising=False)
    monkeypatch.delenv("WEBULL_APP_SECRET", raising=False)
    with pytest.raises(ConfigError):
        WebullCredentials.from_env()
    monkeypatch.setenv("WEBULL_APP_KEY", "key")
    monkeypatch.setenv("WEBULL_APP_SECRET", "s3cret")
    creds = WebullCredentials.from_env()
    assert "s3cret" not in repr(creds)


@pytest.mark.parametrize(
    ("local", "expected"),
    [
        ("fixture-project", "fixture-project"),
        ("", "fixture-shell"),
        ("   ", "fixture-shell"),
        (None, "fixture-shell"),
    ],
)
def test_app_environment_key_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, local: str | None, expected: str
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-shell")
    monkeypatch.setenv("THESIS_WORKSPACE", "shell-workspace")
    monkeypatch.delenv("THESIS_RISK_CONFIG", raising=False)
    if local is not None:
        (tmp_path / ".env").write_text(
            f'OPENAI_API_KEY="{local}"\nTHESIS_WORKSPACE=file-workspace\nTHESIS_RISK_CONFIG=file-risk\n'
        )
    load_app_environment(tmp_path)
    assert os.environ["OPENAI_API_KEY"] == expected
    assert os.environ["THESIS_WORKSPACE"] == "shell-workspace"
    assert os.getenv("THESIS_RISK_CONFIG") == ("file-risk" if local is not None else None)
