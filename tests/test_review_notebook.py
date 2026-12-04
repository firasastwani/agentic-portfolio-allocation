import asyncio
from dataclasses import replace
from pathlib import Path

from textual.widgets import Input, RichLog, Static

from tests.conftest import REPO_ROOT
from thesis_system.agents.thesis_parser import ThesisParse
from thesis_system.config import Settings
from thesis_system.replay import ReplayCase
from thesis_system.tui import DetailScreen, ThesisApp

QUESTIONS = [
    "Which reported segment should anchor the StoneX earnings recovery thesis?",
    "Which quarter provides the cleanest comparison for that segment?",
    "Which operating costs would you treat as nonrecurring?",
    "Which customer volume measure should drive the forecast?",
    "Which filing should anchor the baseline for interest income?",
    "What would make a recovery in clearing volumes insufficient?",
    "How long should the margin improvement persist?",
    "Which counterexample would change your view?",
]


def test_long_review_notebook(tmp_path: Path) -> None:
    config = REPO_ROOT / "config"
    case = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/snex_2026_q4.json").read_bytes()
    )
    case.raw_thesis = (
        "StoneX earnings may recover as clearing volumes normalize and the cost of "
        "integrating acquisitions falls. I want to test that against segment results."
    )
    case.parsed.claims = [
        case.parsed.claims[0].model_copy(
            update={
                "statement": f"{metric} should recover over the next two reporting periods as "
                "customer activity normalizes, subject to confirmation in segment disclosures."
            }
        )
        for metric in (
            "Clearing volumes",
            "Commission income",
            "Operating margin",
            "Customer balances",
            "Net interest income",
            "Trading revenue",
            "Operating leverage",
            "Retention",
            "Adjusted earnings",
        )
    ]
    case.provenance_note = None

    class Recorded:
        model_name = "fixture"

        def parse(self, text: str) -> ThesisParse:
            remaining = QUESTIONS[1:] if "Commercial segment" in text else QUESTIONS
            if "Fiscal Q4" in text:
                remaining = []
            return case.parsed.model_copy(update={"clarification_questions": remaining})

    async def interact() -> None:
        for width, height in ((100, 32), (60, 20)):
            app = ThesisApp(
                Settings(tmp_path / str(width), config / "risk.toml", config / "app.toml"),
                replay=case,
            )
            app.context = replace(app.context, thesis_parser=Recorded())
            async with app.run_test(size=(width, height)) as pilot:
                composer = app.query_one(Input)
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
                assert "QUESTION 1" in str(app.query_one("#action", Static).render())
                log = "\n".join(line.text for line in app.query_one(RichLog).lines)
                assert "THESIS REVIEW" in log and "confirm_if" not in log
                assert QUESTIONS[1] not in log
                app.save_screenshot(f"snex-{width}.svg", path=str(tmp_path))
                composer.value = "unfinished answer"
                await pilot.press("f2")
                assert isinstance(app.screen, DetailScreen)
                assert "2. Open" in app.screen.sections["Open questions"]
                detail = app.screen.query_one(RichLog)
                await pilot.pause()
                assert detail.scroll_y == 0
                app.save_screenshot(f"questions-{width}.svg", path=str(tmp_path))
                await pilot.press("tab", "end")
                await pilot.pause()
                if width == 60:
                    assert detail.scroll_y > 0
                await pilot.press("shift+tab", "down", "enter")
                assert detail.scroll_y == 0
                assert isinstance(app.screen, DetailScreen)
                assert "Supporting signals" in "\n".join(
                    line.text for line in app.screen.query_one(RichLog).lines
                )
                await pilot.press("escape")
                assert composer.has_focus and composer.value == "unfinished answer"
                for answer, expected in (
                    ("Commercial segment", "QUESTION 2"),
                    ("Fiscal Q4", "Ready for research"),
                ):
                    composer.value = answer
                    await pilot.press("enter")
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    assert expected in str(app.query_one("#action", Static).render())
                app.save_screenshot(f"ready-{width}.svg", path=str(tmp_path))
                await pilot.press("f2", "f3", "escape")
                assert app._can_confirm
                await pilot.press("f3")
                await app.workers.wait_for_complete()
                await pilot.pause()
                assert not app.check_action("confirm_thesis", ())

    asyncio.run(interact())
