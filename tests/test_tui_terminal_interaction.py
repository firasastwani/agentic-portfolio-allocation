import asyncio
import base64
from pathlib import Path
from unittest.mock import Mock

import pytest
from textual._xterm_parser import XTermParser
from textual.events import Paste
from textual.widgets import Footer, Input, RichLog

from tests.conftest import REPO_ROOT
from thesis_system.config import Settings
from thesis_system.tui import ThesisApp


@pytest.mark.parametrize("width", [60, 100, 168])
def test_terminal_interaction(tmp_path: Path, width: int, monkeypatch: pytest.MonkeyPatch) -> None:
    config = REPO_ROOT / "config"
    app = ThesisApp(
        Settings(tmp_path, config / "risk.toml", config / "app.toml"), configure_market_data=False
    )
    monkeypatch.setenv("SSH_CONNECTION", "offline-test")
    native_copy = Mock()
    monkeypatch.setattr("thesis_system.tui.subprocess.run", native_copy)

    async def exercise() -> None:
        async with app.run_test(size=(width, 28)) as pilot:
            composer = app.query_one(Input)
            log = app.query_one(RichLog)
            assert all(
                widget.region.width == width for widget in (log, composer, app.query_one(Footer))
            )
            app._say("THESIS REVIEW\nCompare cash flow and operating margin next quarter.")
            (paste,) = XTermParser().feed("\x1b[200~First line\r\n\r\nSecond line\r\x1b[201~")
            assert isinstance(paste, Paste)
            composer.post_message(paste)
            await pilot.pause()
            assert composer.value == "First line\n\nSecond line\n"
            assert app._session is None
            driver = app._driver
            assert driver is not None
            terminal_write = Mock()
            monkeypatch.setattr(driver, "write", terminal_write)

            def expect_osc52(value: str) -> None:
                encoded = base64.b64encode(value.encode()).decode()
                terminal_write.assert_any_call(f"\x1b]52;c;{encoded}\a")
                assert app.clipboard == value

            native_copy.assert_not_called()
            await pilot.press("f4")
            expect_osc52(app._latest_answer)
            app.save_screenshot(f"terminal-{width}.svg", path=str(tmp_path))
            row = next(i for i, line in enumerate(log.lines) if "Compare cash" in line.text)
            offset = (log.content_region.x - log.region.x, row - int(log.scroll_y))
            await pilot.mouse_down(log, offset=offset)
            await pilot.hover(log, offset=(offset[0] + 6, offset[1]))
            await pilot.mouse_up(log, offset=(offset[0] + 6, offset[1]))
            await pilot.press("f4")
            assert app.screen.get_selected_text() == "Compare"
            expect_osc52("Compare")
            app._sections["Evidence"] = "Recorded observations."
            await pilot.press("f2", "f4")
            expect_osc52("Evidence\nRecorded observations.")
            monkeypatch.delenv("SSH_CONNECTION")
            monkeypatch.setattr("thesis_system.tui.sys.platform", "darwin")
            await pilot.press("f4")
            native_copy.assert_called_with(
                ["/usr/bin/pbcopy"],
                input=b"Evidence\nRecorded observations.",
                check=True,
                timeout=2,
            )
            await pilot.press("escape")
            composer.focus()
            start = Mock()
            monkeypatch.setattr(app, "_start", start)
            await pilot.press("enter")
            start.assert_called_once_with(
                {"raw_thesis": "First line\n\nSecond line\n", "intake_mode": "relaxed"},
                app._session,
            )

    asyncio.run(exercise())


def test_mode_review_and_reopen(tmp_path: Path) -> None:
    from dataclasses import replace

    from textual.pilot import Pilot
    from textual.widgets import Static

    from thesis_system.agents.thesis_parser import ThesisParse
    from thesis_system.domain.thesis import IntakeQuestion
    from thesis_system.replay import ReplayCase

    config = REPO_ROOT / "config"
    settings = Settings(tmp_path, config / "risk.toml", config / "app.toml")
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/snex_2026_q4.json").read_bytes()
    )
    case.raw_thesis = "Assess SNEX earnings over the next few quarters."

    class Recorded:
        model_name = "fixture"

        def parse(self, text: str) -> ThesisParse:
            if "ambiguous risk" in text:
                return case.parsed.model_copy(
                    update={
                        "question": IntakeQuestion(
                            key="risk_scope",
                            required=True,
                            prompt="Which position should be reviewed?",
                            choices=["Standalone", "Combined account"],
                        )
                    }
                )
            return case.parsed.model_copy(
                update={
                    "horizon": "next few quarters",
                    "question": IntakeQuestion(
                        key="claim",
                        required=False,
                        prompt="Which driver deserves a closer look?",
                        choices=["Earnings", "Acquisitions"],
                        suggested_default="Review both drivers.",
                    ),
                }
            )

    def open_app() -> ThesisApp:
        app = ThesisApp(settings, replay=case)
        app.context = replace(app.context, thesis_parser=Recorded())
        return app

    async def submit(app: ThesisApp, pilot: Pilot[None], value: str) -> None:
        app.query_one(Input).value = value
        await pilot.press("enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

    async def exercise() -> None:
        first = open_app()
        async with first.run_test(size=(100, 32)) as pilot:
            await submit(first, pilot, case.raw_thesis)
            assert "Ready for research" in str(first.query_one("#action", Static).render())
            assert first._sections["Working assumptions"] == "• Review both drivers."
            for mode in ("hands_on", "relaxed", "hands_on"):
                await submit(first, pilot, "/mode")
                assert first._mode == mode
                assert first._optional == (mode == "hands_on")
            assert "/skip" in str(first.query_one("#action", Static).render())
            assert "2. Acquisitions" in str(first.query_one("#action", Static).render())
            first.save_screenshot("hands-on-100.svg", path=str(tmp_path))
            session = first._session
        reopened = open_app()
        async with reopened.run_test(size=(100, 32)) as pilot:
            await pilot.press("ctrl+r", "enter")
            assert reopened._session == session and reopened._mode == "hands_on"
            await submit(reopened, pilot, "/skip")
            snapshot = reopened.graph.get_state({"configurable": {"thread_id": session}})
            assert snapshot.values["claims_confirmed"] and "approval" not in snapshot.values
            assert "Run interrupted" not in str(reopened.query_one("#action", Static).render())
            await pilot.press("ctrl+n")
            await submit(reopened, pilot, "Assess SNEX with ambiguous risk.")
            gated = reopened._session
            assert gated and gated != session
            for command in ("/skip", "/mode", "/continue", "confirm"):
                await submit(reopened, pilot, command)
                state = reopened.graph.get_state({"configurable": {"thread_id": gated}})
                assert state.interrupts[0].value["question"]["required"]
                assert not state.values.get("claims_confirmed") and "approval" not in state.values
            await submit(reopened, pilot, "2")
            state = reopened.graph.get_state({"configurable": {"thread_id": gated}})
            assert state.values["dialogue"][-1][1] == "Combined account"
            assert "Edit the thesis" in str(reopened.query_one("#action", Static).render())

    asyncio.run(exercise())
