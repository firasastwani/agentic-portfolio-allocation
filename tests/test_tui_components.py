import asyncio

from textual.app import App, ComposeResult

from thesis_system.tui_components import (
    MessageAction,
    MessageActionScreen,
    SessionPickerEntry,
    SessionPickerScreen,
)


class OverlayApp(App[None]):
    def compose(self) -> ComposeResult:
        return []


def test_session_picker_filters_and_returns_selected_id() -> None:
    selected: list[str | None] = []

    async def scenario() -> None:
        app = OverlayApp()
        async with app.run_test() as pilot:
            app.push_screen(
                SessionPickerScreen(
                    [
                        SessionPickerEntry("alpha", "Apple thesis", "Earnings downside"),
                        SessionPickerEntry("beta", "Microsoft thesis", "Cloud capex"),
                    ]
                ),
                selected.append,
            )
            await pilot.pause()
            await pilot.press("a", "p", "p", "enter")

    asyncio.run(scenario())
    assert selected == ["alpha"]


def test_message_action_returns_enabled_choice() -> None:
    selected: list[str | None] = []

    async def scenario() -> None:
        app = OverlayApp()
        async with app.run_test() as pilot:
            app.push_screen(
                MessageActionScreen(
                    [
                        MessageAction("fork", "Fork from here"),
                        MessageAction("edit", "Edit and rerun"),
                    ]
                ),
                selected.append,
            )
            await pilot.pause()
            await pilot.press("down", "enter")

    asyncio.run(scenario())
    assert selected == ["edit"]
