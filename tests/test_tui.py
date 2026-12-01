import asyncio
from pathlib import Path

from textual.widgets import Input, RichLog

from tests.conftest import REPO_ROOT
from thesis_system.config import Settings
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
