import asyncio
from pathlib import Path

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

            await submit("SNEX overreacted after earnings")
            await submit("approve")
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    transcript = asyncio.run(scenario())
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
