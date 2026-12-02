import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from textual.widgets import Input, RichLog

from tests.conftest import REPO_ROOT
from thesis_system.config import Settings
from thesis_system.replay import ReplayCase
from thesis_system.tui import ThesisApp


def test_thesis_run_through_approval(tmp_path: Path) -> None:
    config = REPO_ROOT / "config"
    app = ThesisApp(
        Settings(tmp_path / "ws", config / "risk.toml", config / "app.toml"),
        configure_market_data=False,
    )

    async def scenario() -> str:
        async with app.run_test() as pilot:

            async def submit(text: str) -> None:
                app.query_one(Input).value = text
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()

            await submit("review")
            await submit("SNEX overreacted after earnings")
            await submit("approve")
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    transcript = asyncio.run(scenario())
    assert '"results": {}' in transcript
    assert "Outcome: wait" in transcript
    assert "Run finished: approved, placed: not_placed." in transcript


def test_replay_claim_revision_market_gate_and_journal(tmp_path: Path) -> None:
    config = REPO_ROOT / "config"
    fixture = REPO_ROOT / "tests/fixtures/replay/thin_chain.json"
    replay = ReplayCase.model_validate_json(fixture.read_bytes())
    workspace = tmp_path / "ws"
    app = ThesisApp(Settings(workspace, config / "risk.toml", config / "app.toml"), replay=replay)

    async def scenario() -> str:
        async with app.run_test() as pilot:

            async def submit(text: str) -> None:
                app.query_one(Input).value = text
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()

            await submit("unknown fixture text")
            await submit("confirm")
            assert not list((workspace / "journal").glob("*.md"))
            await submit("edit " + replay.raw_thesis)
            await submit("confirm")
            await submit("approve")
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    transcript = asyncio.run(scenario())
    assert "Outcome: wait" in transcript
    assert "Run finished: approved, placed: not_placed." in transcript
    (journal,) = (workspace / "journal").glob("*.md")
    body = journal.read_text()
    assert "fixture:earnings-q3" in body
    assert "placed: not_placed" in body
    assert "approved" in body
    (report,) = (workspace / "snapshots/market").glob("*.validation.json")
    assert "option_open_interest_too_low" in report.read_text()


@pytest.mark.parametrize(
    ("scenario", "outcome"),
    [
        ("supported", "proceed"),
        ("inverse", "wait"),
        ("over_cap", "wait"),
        ("wrong_quote", "wait"),
        ("overlap", "wait"),
        ("contrary", "wait"),
        ("mixed", "proceed_modified"),
        ("multiple", "proceed_modified"),
        ("duplicate", "proceed_modified"),
        ("future_evidence", "wait"),
        ("old_portfolio", "wait"),
        ("future_portfolio", "wait"),
        ("too_small", "wait"),
    ],
)
def test_share_draft_and_planted_flaws(tmp_path: Path, scenario: str, outcome: str) -> None:
    config = REPO_ROOT / "config"
    fixture = REPO_ROOT / "tests/fixtures/replay/supported_shares.json"
    replay = ReplayCase.model_validate_json(fixture.read_bytes())
    assert replay.recorded_comparison
    if scenario == "inverse":
        replay.parsed.direction = "bearish"
    elif scenario == "over_cap":
        replay.recorded_comparison.quantity = 50
    elif scenario == "wrong_quote":
        replay.recorded_comparison.limit_price = 98
    elif scenario == "overlap":
        replay.portfolio.has_overlap = True
    elif scenario == "contrary":
        replay.evidence[0].item.direction = "contradicts"
    elif scenario == "future_evidence":
        replay.evidence[0].item.retrieved_at += timedelta(seconds=1)
    elif scenario in {"old_portfolio", "future_portfolio"}:
        replay.portfolio.retrieved_at += timedelta(
            seconds=-121 if scenario == "old_portfolio" else 1
        )
    elif scenario in {"mixed", "multiple", "too_small", "duplicate"}:
        for index in range(2 if scenario == "multiple" else 1):
            item = replay.evidence[0].model_copy(deep=True)
            item.item.direction = "contradicts"
            item.item.statement = f"Synthetic counterevidence {index}."
            replay.evidence.append(item)
            if scenario == "duplicate":
                replay.evidence.append(item.model_copy(update={"agent": "macro"}))
        if scenario == "too_small":
            replay.recorded_comparison.quantity = 1
    replay.parsed.claims[0].invalidate_if[0].observe_by = replay.observed_at.date()
    app = ThesisApp(Settings(tmp_path, config / "risk.toml", config / "app.toml"), replay=replay)

    async def review() -> str:
        async with app.run_test() as pilot:
            for text in (replay.raw_thesis, "confirm", "approve", "review due", "review due"):
                app.query_one(Input).value = text
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    transcript = asyncio.run(review())
    assert f"Outcome: {outcome}" in transcript.splitlines()
    assert "placed: not_placed" in transcript
    assert "No new review reminders." in transcript
    assert len(list((tmp_path / "journal/reviews").glob("*.md"))) == 1
    with app.context.store._connect() as connection:
        assert connection.execute(
            "SELECT count(*) FROM audit_event WHERE kind='review_due'"
        ).fetchone() == (1,)
    if outcome == "proceed":
        assert "Max loss: 151" in transcript
        assert "5 shares at limit 100" in transcript
    if scenario in {"mixed", "duplicate"}:
        assert "2 shares at limit 100" in transcript
        assert "Max loss: 61" in transcript
    if scenario == "multiple":
        assert "1 shares at limit 100" in transcript
        assert "Max loss: 31" in transcript
