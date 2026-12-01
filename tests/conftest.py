from pathlib import Path

import pytest

from thesis_system.config import RiskConfig, load_risk_config
from thesis_system.storage import Store

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def risk() -> RiskConfig:
    return load_risk_config(REPO_ROOT / "config" / "risk.toml")


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "state.db")
