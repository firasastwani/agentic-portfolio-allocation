import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT
from thesis_system import tui
from thesis_system.batch_review import BatchResult
from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.quant import ExitRules
from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.monitor import PriceObservation, check_position
from thesis_system.replay import ReplayCase
from thesis_system.storage import Store


def test_scheduled_review_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/supported_shares.json").read_bytes()
    )
    proposal = case.recorded_comparison
    assert proposal
    proposal.exit_rules = ExitRules(earnings_days=0)
    clock = case.observed_at
    store = Store(tmp_path / "state.db")
    quotes = tmp_path / "monitor-inputs"
    quotes.mkdir()
    for kind in ("eligible", "closed", "missing_data", "approval_only"):
        ticket = Ticket(
            id=kind,
            thesis_id="fixture",
            ticker=proposal.ticker,
            structure="shares",
            limit_price=proposal.limit_price,
            created_at=clock - timedelta(hours=1),
            decision=Decision(
                id="decision",
                outcome="proceed",
                objections=[],
                what_would_change_mind="test",
                model="fixture",
                prompt_version="test",
                share_comparison=proposal,
            ),
        )
        store.save_ticket(ticket)
        store.record_approval(ticket, "approved")
        if kind == "approval_only":
            continue
        obs = PriceObservation(
            ticket_id=kind,
            ticket_hash=ticket.content_hash(),
            opened_at=clock - timedelta(minutes=5),
            position_state="manual_open",
        )
        check_position(store, tmp_path / "journal", obs, clock, MarketDataValidationConfig())
        if kind == "closed":
            obs.position_state = "closed"
            obs.closed_at = clock
            check_position(store, tmp_path / "journal", obs, clock, MarketDataValidationConfig())
        if kind == "eligible":
            source = "https://example.org/investor-calendar"
            payload = {
                "snapshot": case.snapshot.model_dump(mode="json"),
                "earnings": {
                    "ticker": proposal.ticker,
                    "event_date": clock.date().isoformat(),
                    "as_of": clock.isoformat(),
                    "source_url": source,
                },
            }
            input_path = quotes / f"{ticket.content_hash()}.json"
            input_path.write_text(json.dumps(payload))

    class Clock:
        @staticmethod
        def now(tz: object) -> datetime:
            return clock

    monkeypatch.setattr(tui, "datetime", Clock)

    def run(mode: str = "--monitor-tick") -> BatchResult:
        monkeypatch.setattr(sys, "argv", ["thesis", mode, str(tmp_path)])
        tui.main()
        return BatchResult.model_validate_json(capsys.readouterr().out)

    clock -= timedelta(hours=2)
    assert run().status == "outside_regular_session"
    clock = case.observed_at
    first = run()
    assert set(first.results) == {"eligible", "missing_data"}
    assert first.results["missing_data"].status == "invalid"
    assert [n.rule for n in first.results["eligible"].notices] == ["days_to_earnings"]
    (note,) = (tmp_path / "journal/reviews").glob("*.md")
    (health,) = (tmp_path / "journal/monitor").glob("*.md")
    assert "missing_data: invalid" in health.read_text()
    note.unlink()
    health.unlink()
    clock += timedelta(minutes=14)
    assert run().status == "already_reviewed"
    assert note.exists() and health.exists()
    with store._connect() as conn:
        assert conn.execute(
            "SELECT count(*) FROM audit_event WHERE kind='monitor_batch'"
        ).fetchone() == (1,)
        assert conn.execute(
            "SELECT json_extract(payload,'$.earnings.source_url') FROM audit_event "
            "WHERE kind='monitor_health' AND "
            "json_extract(payload,'$.earnings') IS NOT NULL"
        ).fetchone() == (source,)
    clock += timedelta(minutes=1)
    assert run().results["eligible"].status == "invalid"
    clock = case.observed_at
    payload["earnings"]["ticker"] = "OTHER"
    input_path.write_text(json.dumps(payload))
    assert "invalid_earnings_source" in run("--review-open").results["eligible"].reasons
