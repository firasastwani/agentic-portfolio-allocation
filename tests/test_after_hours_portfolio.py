from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests.test_settled_close_graph import fixture_market
from thesis_system.brokers.portfolio import WebullPortfolio
from thesis_system.config import RiskConfig
from thesis_system.domain.quant import QuantResult
from thesis_system.graph.build import build_graph
from thesis_system.storage import Store


@pytest.mark.parametrize("closed", [True, False])
@pytest.mark.parametrize(
    ("fault", "status"),
    [
        ("absent", "unavailable"),
        ("failed", "unavailable"),
        ("malformed", "unavailable"),
        ("stale", "stale"),
        ("future", "stale"),
        ("overlap", "overlap"),
    ],
)
def test_portfolio_gate_depends_on_session(
    tmp_path: Path,
    store: Store,
    risk: RiskConfig,
    monkeypatch: pytest.MonkeyPatch,
    closed: bool,
    fault: str,
    status: str,
) -> None:
    instant = "2026-12-01T22:00" if closed else "2026-12-01T16:00"
    ctx, case, _, now = fixture_market(
        tmp_path, store, risk, monkeypatch, instant, "2026-12-01", ""
    )
    source = Mock(return_value=case.portfolio)
    if fault == "failed":
        source.side_effect = RuntimeError("synthetic account outage")
    elif fault == "malformed":
        source.return_value = {"equity": "invalid"}
    elif fault in ("future", "stale"):
        case.portfolio.retrieved_at = now + timedelta(days=1 if fault == "future" else -1)
    elif fault == "overlap":
        case.portfolio.has_overlap = True

    ctx = replace(ctx, portfolio_source=None if fault == "absent" else source)
    result = build_graph().invoke({"raw_thesis": case.raw_thesis}, context=ctx)
    assert source.call_count == (0 if fault == "absent" else 1)
    assert result["portfolio_status"] == status
    assert ("portfolio_snapshot_id" in result) == (fault == "overlap")
    ticket = store.get_ticket(result["ticket_id"])
    assert ticket and ticket.decision.outcome == "wait"
    assert ticket.quantity is None and ticket.structure is None and ticket.limit_price is None
    assert ticket.max_loss is None and ticket.equity_at_ticket is None
    assert "__interrupt__" not in result and "approval" not in result
    assert store.latest_approval(ticket.id, now=now) is None
    if closed:
        assert result["assessment_status"] == "complete" and not result["preflight_reason"]
        assert result["research_result_id"] and result["macro_result_id"]
        assert ticket.decision.evidence_ids
        assert any(
            o.target == "portfolio" and o.disposition == "unresolved"
            for o in ticket.decision.objections
        )
        scenario = store.get_record("quant_result", result["quant_result_ids"][0], QuantResult)
        assert scenario.outputs["underlying_sensitivity"]
        assert scenario.outputs["quote_status"] == "non_actionable"
    else:
        assert result["preflight_reason"]
        assert not result.get("research_result_id") and not result.get("quant_result_ids")


@pytest.mark.parametrize("fault", ["missing_history", "corrupt"])
def test_invalid_settled_close_blocks_before_portfolio(
    tmp_path: Path, store: Store, risk: RiskConfig, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    ctx, case, _, _ = fixture_market(
        tmp_path, store, risk, monkeypatch, "2026-12-01T22:00", "2026-12-01", fault
    )
    source = Mock(side_effect=RuntimeError("unavailable"))
    result = build_graph().invoke(
        {"raw_thesis": case.raw_thesis}, context=replace(ctx, portfolio_source=source)
    )
    assert result["assessment_status"] == "unavailable"
    assert "close unavailable" in result["preflight_reason"]
    assert not result.get("research_result_id") and not result.get("quant_result_ids")
    assert "approval" not in result
    source.assert_not_called()


def test_unidentified_position_cannot_clear_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    accounts = Mock()
    trade = Mock()
    trade.account_v2 = accounts
    monkeypatch.setattr("thesis_system.brokers.portfolio.TradeClient", lambda _: trade)
    accounts.get_account_list.return_value = Mock(status_code=200)
    accounts.get_account_list.return_value.json.return_value = [{"account_id": "fixture"}]
    accounts.get_account_balance.return_value = Mock(status_code=200)
    accounts.get_account_balance.return_value.json.return_value = {
        "total_asset_currency": "USD",
        "total_net_liquidation_value": "1000",
    }
    accounts.get_account_position.return_value = Mock(status_code=200)
    rows = accounts.get_account_position.return_value.json
    rows.return_value = [{"symbol": None}]
    source = WebullPortfolio(Mock())
    with pytest.raises(ValueError, match="position symbol"):
        source("SNEX")
    rows.return_value = [{"underlying_symbol": "snex", "symbol": "option"}]
    assert source("SNEX").has_overlap


def test_webull_portfolio_aggregates_visible_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    accounts = Mock()
    trade = Mock()
    trade.account_v2 = accounts
    monkeypatch.setattr("thesis_system.brokers.portfolio.TradeClient", lambda _: trade)
    accounts.get_account_list.return_value = Mock(status_code=200)
    accounts.get_account_list.return_value.json.return_value = [
        {"account_id": "cash"},
        {"account_id": "margin"},
    ]
    accounts.get_account_balance.side_effect = [
        Mock(
            status_code=200,
            json=lambda: {"total_asset_currency": "USD", "total_net_liquidation_value": "100"},
        ),
        Mock(
            status_code=200,
            json=lambda: {"total_asset_currency": "USD", "total_net_liquidation_value": "250"},
        ),
    ]
    accounts.get_account_position.side_effect = [
        Mock(status_code=200, json=lambda: [{"symbol": "MSFT"}]),
        Mock(status_code=200, json=lambda: [{"underlying_symbol": "aapl"}]),
    ]

    record = WebullPortfolio(Mock())("AAPL")

    assert record.equity == 350
    assert record.has_overlap
