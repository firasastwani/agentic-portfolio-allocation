from pathlib import Path

import pytest

from thesis_system.config import ExecutionConfig, RiskConfig, load_risk_config
from thesis_system.errors import ConfigError, ExecutionDisabledError, RiskLimitError
from thesis_system.risk import check_ticket_limits, max_loss, require_execution_enabled


def test_shipped_config_matches_owner_decisions(risk: RiskConfig) -> None:
    assert risk.limits.max_loss_pct_equity == 0.10
    assert risk.limits.share_loss_fraction == 0.30
    assert risk.execution.enabled is False


def test_options_count_full_debit_plus_fees(risk: RiskConfig) -> None:
    assert max_loss("long_call", risk.limits, debit=900, fees=5) == 905


def test_shares_count_thirty_percent_of_notional(risk: RiskConfig) -> None:
    assert max_loss("shares", risk.limits, share_notional=10_000) == pytest.approx(3_000)


def test_loss_at_cap_passes_and_above_cap_fails(risk: RiskConfig) -> None:
    check_ticket_limits("long_call", 1_000, 10_000, risk.limits)
    with pytest.raises(RiskLimitError):
        check_ticket_limits("long_call", 1_000.01, 10_000, risk.limits)


def test_shares_can_reach_about_a_third_of_equity(risk: RiskConfig) -> None:
    loss = max_loss("shares", risk.limits, share_notional=3_333)
    check_ticket_limits("shares", loss, 10_000, risk.limits)


def test_disallowed_structure_is_rejected(risk: RiskConfig) -> None:
    limits = risk.limits.model_copy(update={"allowed_structures": frozenset({"shares"})})
    with pytest.raises(RiskLimitError):
        check_ticket_limits("long_call", 1, 10_000, limits)


@pytest.mark.parametrize(
    "execution", [ExecutionConfig(), ExecutionConfig(enabled=True, kill_switch=True)]
)
def test_execution_blocked_unless_enabled_and_kill_switch_off(execution: ExecutionConfig) -> None:
    with pytest.raises(ExecutionDisabledError):
        require_execution_enabled(execution)


def test_invalid_config_raises(tmp_path: Path) -> None:
    bad = tmp_path / "risk.toml"
    bad.write_text("version = 1\n[limits]\nmax_loss_pct_equity = 2\n")
    with pytest.raises(ConfigError):
        load_risk_config(bad)
